"""Hybrid retrieval: exact tokens, keyword overlap, and a local hashing vector.

Vectors are computed locally so the index stays in tenant storage and tests run
without an embeddings API. xAI is used for reasoning and vision, not for the index.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

DIM = 256

STOP = {
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "is", "are", "was",
    "what", "which", "who", "how", "does", "do", "with", "this", "that", "from", "by",
    "be", "it", "as", "at", "if", "into", "about", "please", "me", "when", "where",
}

ERROR_FIND = re.compile(r"\b(E-\d{2,4})\b", re.I)
REF_FIND = re.compile(r"\b((?:DS|SW|FS|R|C|L|D|U|Q|J|T|P|F|K|M)\d{1,4})\b")
PN_FIND = re.compile(r"\b(PN-[A-Z0-9-]+)\b", re.I)
LOC_FIND = re.compile(r"\b(DIMM_[A-Z]\d|PSU\d|FAN\d|CPU\d|NIC\d|DRIVE\d)\b", re.I)
REF_TOKEN = re.compile(r"^(?:DS|SW|FS|R|C|L|D|U|Q|J|T|P|F|K|M)\d{1,4}$")
QREF_TOKEN = re.compile(r"^[A-Z]{1,3}\?\d{1,4}$")


def stem(token: str) -> str:
    token = token.lower()
    return token[:6] if len(token) > 6 else token


def tokens(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9][a-z0-9_+#./?-]{1,}", text.lower())
    out = []
    for token in raw:
        if token in STOP:
            continue
        out.append(stem(token))
    return out


def embed(text: str) -> list[float]:
    vec = [0.0] * DIM
    toks = tokens(text)
    grams = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
    for token in grams:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % DIM
        sign = 1.0 if digest[4] & 1 else -1.0
        vec[bucket] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def exact_tokens(text: str) -> list[str]:
    found: list[str] = []
    found.extend(ERROR_FIND.findall(text))
    found.extend(REF_FIND.findall(text))
    found.extend(PN_FIND.findall(text))
    found.extend(LOC_FIND.findall(text))
    return sorted({item.upper() for item in found})


def query_exact(text: str) -> set[str]:
    return set(exact_tokens(text))


def find_error_code(text: str) -> str | None:
    match = ERROR_FIND.search(text or "")
    return match.group(1).upper() if match else None


@dataclass
class Hit:
    chunk_id: str
    doc_id: str
    page_number: int
    kind: str
    text: str
    score: float
    exact: bool


def search(chunks: list[dict], query: str, limit: int = 8) -> list[Hit]:
    """Rank chunks. Exact error codes, part numbers, refdes, and locations dominate."""
    if not chunks or not query.strip():
        return []
    wanted = query_exact(query)
    q_tokens = tokens(query)
    q_vec = embed(query) if q_tokens else None

    df: dict[str, int] = {}
    prepared = []
    for chunk in chunks:
        toks = tokens(chunk["text"])
        prepared.append(toks)
        for token in set(toks):
            df[token] = df.get(token, 0) + 1
    total = len(chunks)

    keyword_scores: dict[str, float] = {}
    vector_scores: dict[str, float] = {}
    exact_ids: list[str] = []
    for chunk, toks in zip(chunks, prepared):
        exacts = set(chunk.get("exact") or [])
        if wanted and wanted & exacts:
            exact_ids.append(chunk["id"])
        if q_tokens:
            overlap = 0.0
            for token in set(q_tokens):
                if token in toks:
                    overlap += math.log((total + 1) / (df.get(token, 0) + 1)) + 1.0
            if overlap > 0:
                keyword_scores[chunk["id"]] = overlap
        if q_vec is not None and q_tokens:
            score = cosine(q_vec, chunk["vector"])
            # Vector only re-ranks chunks that already share a term, plus a high bar
            # so hash collisions cannot invent a match.
            if chunk["id"] in keyword_scores or score >= 0.72:
                vector_scores[chunk["id"]] = score

    keyword_rank = [cid for cid, _ in sorted(keyword_scores.items(), key=lambda kv: kv[1], reverse=True)]
    vector_rank = [cid for cid, _ in sorted(vector_scores.items(), key=lambda kv: kv[1], reverse=True) if _ >= 0.15]

    fused: dict[str, float] = {}
    for cid in exact_ids:
        fused[cid] = fused.get(cid, 0.0) + 100.0
    for rank, cid in enumerate(keyword_rank):
        fused[cid] = fused.get(cid, 0.0) + 1.0 / (60.0 + rank + 1)
    for rank, cid in enumerate(vector_rank):
        fused[cid] = fused.get(cid, 0.0) + 1.0 / (60.0 + rank + 1)

    if not fused:
        return []
    by_id = {chunk["id"]: chunk for chunk in chunks}
    ordered = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    hits: list[Hit] = []
    for cid, score in ordered:
        chunk = by_id[cid]
        hits.append(
            Hit(
                chunk_id=cid,
                doc_id=chunk["doc_id"],
                page_number=chunk["page_number"],
                kind=chunk["kind"],
                text=chunk["text"],
                score=score,
                exact=cid in exact_ids,
            )
        )
    return hits
