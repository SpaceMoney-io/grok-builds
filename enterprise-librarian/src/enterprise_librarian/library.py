"""Tenant library: ingest, index, answer, and access control. One data directory is one company space."""

from __future__ import annotations

import base64
import json
import re
import secrets
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from enterprise_librarian import extract as ex
from enterprise_librarian.datacenter import parse_logs, rank_hypotheses
from enterprise_librarian.extract import OCR_INSTRUCTIONS, SCHEMATIC_INSTRUCTIONS
from enterprise_librarian.grok_client import ANSWER_SCHEMA, OCR_SCHEMA, SCHEMATIC_SCHEMA
from enterprise_librarian.index import embed, exact_tokens, find_error_code, search
from enterprise_librarian.redaction import redact_pii
from enterprise_librarian.settings import Settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  role TEXT NOT NULL,
  owner_id TEXT,
  public_key TEXT,
  revoked INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  revision TEXT NOT NULL,
  doc_type TEXT NOT NULL,
  confidentiality TEXT NOT NULL,
  filename TEXT NOT NULL,
  media_type TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  status TEXT NOT NULL,
  page_count INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
  doc_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  text TEXT NOT NULL,
  image_path TEXT NOT NULL,
  width INTEGER NOT NULL,
  height INTEGER NOT NULL,
  kind TEXT NOT NULL,
  sheet_label TEXT,
  needs_review INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (doc_id, page_number)
);
CREATE TABLE IF NOT EXISTS error_codes (
  doc_id TEXT NOT NULL,
  code TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  meaning TEXT NOT NULL,
  likely_cause TEXT NOT NULL,
  fix_steps TEXT NOT NULL,
  PRIMARY KEY (doc_id, code)
);
CREATE TABLE IF NOT EXISTS sensor_map (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  log_token TEXT NOT NULL,
  component TEXT NOT NULL,
  location TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS blocks (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  name TEXT NOT NULL,
  description TEXT NOT NULL,
  sheet_label TEXT,
  confidence REAL NOT NULL,
  needs_review INTEGER NOT NULL,
  bbox_json TEXT NOT NULL,
  source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS components (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  refdes TEXT NOT NULL,
  part_number TEXT,
  value TEXT,
  description TEXT,
  block_name TEXT,
  sheet_label TEXT,
  confidence REAL NOT NULL,
  needs_review INTEGER NOT NULL,
  bbox_json TEXT NOT NULL,
  source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nets (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  name TEXT NOT NULL,
  block_name TEXT,
  confidence REAL NOT NULL,
  needs_review INTEGER NOT NULL,
  bbox_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS locations (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  name TEXT NOT NULL,
  bbox_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS safety_notices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  category TEXT NOT NULL,
  text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  kind TEXT NOT NULL,
  text TEXT NOT NULL,
  exact_json TEXT NOT NULL,
  vector_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  owner_id TEXT,
  role TEXT NOT NULL,
  action TEXT NOT NULL,
  question TEXT NOT NULL,
  doc_ids TEXT NOT NULL,
  pages TEXT NOT NULL,
  excerpt_chars INTEGER NOT NULL,
  sharing TEXT NOT NULL,
  result_summary TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rate_hits (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor_key TEXT NOT NULL,
  ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bridge_replays (
  token TEXT PRIMARY KEY
);
"""


class AccessError(Exception):
    def __init__(self, code: str, message: str, status: int = 403) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass
class Actor:
    actor_id: str
    role: str
    owner_id: str | None
    kind: str

    @property
    def rate_key(self) -> str:
        return self.actor_id or (self.owner_id or "anonymous")


REFUSAL = (
    "The uploaded documents do not cover this. "
    "No matching passage, error code, part number, or schematic item was found, so this answer is not a guess."
)

LOG_HINTS = ("Uncorrectable ECC", "@odata", "Reallocated_Sector", "EDAC", "ipmid", "dmesg")


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_compare(left: str, right: str) -> bool:
    if not left or not right or len(left) != len(right):
        return False
    return secrets.compare_digest(left, right)


def looks_like_logs(text: str) -> bool:
    if any(hint in text for hint in LOG_HINTS):
        return True
    if re.search(r"(?m)^\s*\d+\s*\|", text) and text.count("|") >= 4:
        return True
    return False


def cap_text(text: str, limit: int) -> tuple[str, bool]:
    suffix = "… [excerpt capped]"
    if len(text) <= limit:
        return text, False
    keep = max(0, limit - len(suffix))
    return text[:keep] + suffix, True


def _font(size: int):
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


class Library:
    def __init__(self, settings: Settings, grok=None) -> None:
        self.settings = settings
        self.grok = grok
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.files = self.settings.data_dir / "files"
        self.files.mkdir(exist_ok=True)
        self.blob_dir = self.settings.data_dir / "blobs"
        self.blob_dir.mkdir(exist_ok=True)
        self._db_path = self.settings.data_dir / "library.sqlite"
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)
        self.seed_members()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def seed_members(self) -> None:
        existing = {row["id"] for row in self._connect().execute("SELECT id FROM members")}
        specs = [
            ("tech-demo", "human", "technician", None, None),
            ("owner-ada", "owner", "visitor", None, None),
            ("bot-field-1", "bot", "visitor", "owner-ada", None),
        ]
        with self._lock, self._connect() as conn:
            for member_id, kind, role, owner_id, public_key in specs:
                if member_id in existing:
                    continue
                conn.execute(
                    "INSERT INTO members (id, kind, role, owner_id, public_key, revoked, created_at) VALUES (?,?,?,?,?,0,?)",
                    (member_id, kind, role, owner_id, public_key, now()),
                )

    def add_member(self, member_id: str, kind: str, role: str, owner_id: str | None = None, public_key: str | None = None) -> None:
        if role not in {"technician", "visitor", "admin"}:
            raise AccessError("invalid_envelope", "Unknown role.", 400)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO members (id, kind, role, owner_id, public_key, revoked, created_at)
                VALUES (?,?,?,?,?,0,?)
                ON CONFLICT(id) DO UPDATE SET
                  kind=excluded.kind, role=excluded.role, owner_id=excluded.owner_id,
                  public_key=COALESCE(excluded.public_key, members.public_key), revoked=0
                """,
                (member_id, kind, role, owner_id, public_key, now()),
            )

    def revoke_member(self, member_id: str) -> None:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE members SET revoked=1 WHERE id=?", (member_id,))
            if cur.rowcount == 0:
                raise AccessError("not_found", "No such member.", 404)

    def resolve_actor(self, *, bearer: str | None, member_id: str | None, bot_id: str | None, owner_id: str | None) -> Actor:
        if bearer and _safe_compare(bearer, self.settings.admin_token):
            return Actor("admin", "admin", None, "human")
        with self._connect() as conn:
            if member_id:
                row = conn.execute("SELECT * FROM members WHERE id=?", (member_id,)).fetchone()
                if row is None:
                    raise AccessError("unauthorized", "Unknown member.", 401)
                if row["revoked"]:
                    raise AccessError("revoked", "This member has been revoked.", 403)
                return Actor(row["id"], row["role"], row["owner_id"], row["kind"])
            if not bot_id and not owner_id:
                raise AccessError("unauthorized", "A visiting bot id or an allowlisted owner is required.", 401)
            bot = conn.execute("SELECT * FROM members WHERE id=?", (bot_id,)).fetchone() if bot_id else None
            owner = conn.execute("SELECT * FROM members WHERE id=?", (owner_id,)).fetchone() if owner_id else None
        if bot is not None and bot["revoked"]:
            raise AccessError("revoked", "This visiting bot has been revoked.", 403)
        if owner is not None and owner["revoked"]:
            raise AccessError("revoked", "This owner has been revoked.", 403)
        if bot is not None:
            if bot["owner_id"] and owner_id and bot["owner_id"] != owner_id:
                raise AccessError("unauthorized", "Bot owner does not match the allowlist.", 401)
            return Actor(bot["id"], bot["role"], bot["owner_id"] or owner_id, "bot")
        if owner is not None:
            return Actor(bot_id or owner["id"], owner["role"], owner["id"], "owner")
        raise AccessError("unauthorized", "The visiting bot is not on the allowlist.", 401)

    def require(self, actor: Actor, action: str) -> None:
        admin_only = {"upload", "review", "audit", "members", "export", "confidentiality"}
        if action in admin_only and actor.role != "admin":
            code = "export_denied" if action == "export" else "unauthorized"
            message = "Visitors receive answers and page excerpts, not bulk export." if action == "export" else "This action is limited to the tenant admin."
            raise AccessError(code, message, 403)
        if action in {"ask", "logs", "list"} and actor.role not in {"admin", "technician", "visitor"}:
            raise AccessError("unauthorized", "Role cannot read the library.", 403)

    def consume(self, actor: Actor) -> None:
        if actor.role == "admin":
            return
        window = self.settings.rate_window_s
        limit = self.settings.rate_limit
        stamp = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM rate_hits WHERE ts < ?", (stamp - window,))
            count = conn.execute("SELECT COUNT(*) AS c FROM rate_hits WHERE actor_key=?", (actor.rate_key,)).fetchone()["c"]
            if count >= limit:
                raise AccessError(
                    "rate_limited",
                    f"Rate limit is {limit} requests per {window} seconds for this visitor.",
                    429,
                )
            conn.execute("INSERT INTO rate_hits (actor_key, ts) VALUES (?,?)", (actor.rate_key, stamp))

    def bridge_access(self, owner_id: str, bot_id: str) -> str | None:
        """Service allowlist of owner ids. Empty (no owner rows) accepts any verified caller.

        A revoked owner or a revoked bot id is rejected with not_allowed before arguments are opened.
        This does not use a project key.
        """
        with self._connect() as conn:
            owners = conn.execute("SELECT id, revoked FROM members WHERE kind='owner'").fetchall()
            bot = conn.execute("SELECT revoked, owner_id FROM members WHERE id=?", (bot_id,)).fetchone()
        if bot is not None and bot["revoked"]:
            return "not_allowed"
        if not owners:
            return None
        active = {row["id"] for row in owners if not row["revoked"]}
        if owner_id not in active:
            return "not_allowed"
        if bot is not None and bot["owner_id"] and bot["owner_id"] != owner_id:
            return "not_allowed"
        return None

    def bridge_replayed(self, request_id: str, nonce: str) -> bool:
        row = self._connect().execute(
            "SELECT 1 FROM bridge_replays WHERE token IN (?, ?)",
            (f"req:{request_id}", f"nonce:{nonce}"),
        ).fetchone()
        return row is not None

    def bridge_rate_limited(self, owner_id: str) -> bool:
        stamp = time.time()
        window = self.settings.rate_window_s
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM rate_hits WHERE actor_key=? AND ts < ?", (f"bridge-owner:{owner_id}", stamp - window))
            count = conn.execute(
                "SELECT COUNT(*) AS c FROM rate_hits WHERE actor_key=?",
                (f"bridge-owner:{owner_id}",),
            ).fetchone()["c"]
        return count >= self.settings.rate_limit

    def bridge_accept(self, request_id: str, nonce: str, owner_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO bridge_replays (token) VALUES (?)", (f"req:{request_id}",))
            conn.execute("INSERT OR IGNORE INTO bridge_replays (token) VALUES (?)", (f"nonce:{nonce}",))
            conn.execute(
                "INSERT INTO rate_hits (actor_key, ts) VALUES (?, ?)",
                (f"bridge-owner:{owner_id}", time.time()),
            )

    # --- ingest ---

    def ingest_path(self, path: Path, *, title: str, revision: str, doc_type: str, confidentiality: str = "internal") -> str:
        path = Path(path)
        suffix = path.suffix.lower()
        doc_id = uuid.uuid4().hex
        folder = self.files / doc_id
        folder.mkdir(parents=True)
        stored = folder / f"original{suffix}"
        stored.write_bytes(path.read_bytes())
        media = {
            ".pdf": "application/pdf",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }.get(suffix, "application/octet-stream")
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO documents
                (id, title, revision, doc_type, confidentiality, filename, media_type, stored_path, status, page_count, error, created_at)
                VALUES (?,?,?,?,?,?,?,?, 'indexing', 0, NULL, ?)""",
                (doc_id, redact_pii(title), redact_pii(revision), doc_type, confidentiality, redact_pii(path.name), media, str(stored), now()),
            )
        try:
            if suffix == ".pdf":
                self._ingest_pdf(doc_id, stored, folder)
            elif suffix == ".docx":
                self._ingest_docx(doc_id, stored, folder)
            elif suffix in {".png", ".jpg", ".jpeg", ".webp"}:
                self._ingest_image(doc_id, stored, folder)
            else:
                raise ValueError(f"Unsupported file type {suffix}")
            self._reindex_document(doc_id)
            with self._lock, self._connect() as conn:
                count = conn.execute("SELECT COUNT(*) AS c FROM pages WHERE doc_id=?", (doc_id,)).fetchone()["c"]
                conn.execute("UPDATE documents SET status='ready', page_count=? WHERE id=?", (count, doc_id))
        except Exception as exc:
            with self._lock, self._connect() as conn:
                conn.execute("UPDATE documents SET status='failed', error=? WHERE id=?", (redact_pii(str(exc)), doc_id))
            raise
        return doc_id

    def _call_grok(self, **kwargs):
        if self.grok is None:
            return None
        try:
            return self.grok.complete_json(**kwargs)
        except Exception:
            return None

    def _ingest_pdf(self, doc_id: str, stored: Path, folder: Path) -> None:
        pages = ex.open_pdf_pages(str(stored))
        for page in pages:
            image = ex.render_pdf_page(str(stored), page["index"], self.settings.render_scale)
            image_path = folder / f"page-{page['index'] + 1}.png"
            image.save(image_path)
            sx = image.width / page["width"] if page["width"] else 1
            sy = image.height / page["height"] if page["height"] else 1
            schematic = ex.extract_schematic(page, image.size, self.settings.low_confidence)
            text = page["text"] or ""
            if schematic.components and self.grok is not None:
                vision = self._call_grok(
                    name="schematic_page",
                    schema=SCHEMATIC_SCHEMA,
                    instructions=SCHEMATIC_INSTRUCTIONS,
                    user_text=ex.schematic_prompt(stored.name, page["index"] + 1, text, schematic),
                    images=[ex.png_bytes(image)],
                )
                if vision:
                    schematic = ex.merge_schematic(schematic, vision, self.settings.low_confidence)
            needs_review = 0
            if not text.strip():
                needs_review = 1
                if self.grok is not None:
                    ocr = self._call_grok(
                        name="page_ocr",
                        schema=OCR_SCHEMA,
                        instructions=OCR_INSTRUCTIONS,
                        user_text=f"File: {stored.name}\nPage: {page['index'] + 1}\nTranscribe the scan.",
                        images=[ex.png_bytes(image)],
                    )
                    if ocr and ocr.get("text"):
                        text = str(ocr["text"])
                        try:
                            confidence = float(ocr.get("confidence") or 0)
                        except (TypeError, ValueError):
                            confidence = 0
                        needs_review = 1 if confidence < self.settings.low_confidence else 0
            kind = self._kind(text, schematic, page)
            sheet = ex.sheet_label(text)
            page_number = page["index"] + 1
            self._store_page(doc_id, page_number, text, image_path, image.size, kind, sheet, needs_review)
            self._store_tables(doc_id, page_number, page["tables"])
            self._store_schematic(doc_id, page_number, sheet, schematic)
            self._store_locations(doc_id, page_number, ex.location_labels(page["words"], sx, sy))
            self._store_safety(doc_id, page_number, text)

    def _kind(self, text: str, schematic: ex.Schematic, page: dict) -> str:
        if schematic.components:
            return "schematic"
        labels = [w.text for w in page["words"] if re.fullmatch(r"(?:DIMM_[A-Z]\d|PSU\d|FAN\d|CPU\d|NIC\d|DRIVE\d)", w.text)]
        if len(labels) >= 3:
            return "diagram"
        if any(ex.parse_error_table(table) for table in page["tables"]):
            return "table"
        if not text.strip():
            return "scan"
        if ex.safety_notices(text):
            return "safety"
        return "text"

    def _store_page(self, doc_id, page_number, text, image_path, size, kind, sheet, needs_review) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO pages
                (doc_id, page_number, text, image_path, width, height, kind, sheet_label, needs_review)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (doc_id, page_number, text, str(image_path), size[0], size[1], kind, sheet, needs_review),
            )

    def _store_tables(self, doc_id: str, page_number: int, tables: list) -> None:
        with self._lock, self._connect() as conn:
            for table in tables:
                for row in ex.parse_error_table(table):
                    conn.execute(
                        """INSERT OR REPLACE INTO error_codes
                        (doc_id, code, page_number, meaning, likely_cause, fix_steps) VALUES (?,?,?,?,?,?)""",
                        (doc_id, row["code"], page_number, row["meaning"], row["likely_cause"], row["fix_steps"]),
                    )
                for row in ex.parse_sensor_table(table):
                    conn.execute(
                        "INSERT INTO sensor_map (doc_id, page_number, log_token, component, location) VALUES (?,?,?,?,?)",
                        (doc_id, page_number, row["log_token"], row["component"], row["location"]),
                    )

    def _store_schematic(self, doc_id, page_number, sheet, schematic: ex.Schematic) -> None:
        with self._lock, self._connect() as conn:
            for block in schematic.blocks:
                conn.execute(
                    """INSERT INTO blocks
                    (id, doc_id, page_number, name, description, sheet_label, confidence, needs_review, bbox_json, source)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (uuid.uuid4().hex, doc_id, page_number, block.name, block.description, sheet, block.confidence, int(block.needs_review), json.dumps(block.bbox), block.source),
                )
            for comp in schematic.components:
                conn.execute(
                    """INSERT INTO components
                    (id, doc_id, page_number, refdes, part_number, value, description, block_name, sheet_label,
                     confidence, needs_review, bbox_json, source)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        uuid.uuid4().hex, doc_id, page_number, comp.refdes, comp.part_number, comp.value, comp.description,
                        comp.block_name, sheet, comp.confidence, int(comp.needs_review), json.dumps(comp.bbox), comp.source,
                    ),
                )
            for net in schematic.nets:
                conn.execute(
                    """INSERT INTO nets (id, doc_id, page_number, name, block_name, confidence, needs_review, bbox_json)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (uuid.uuid4().hex, doc_id, page_number, net.name, net.block_name, net.confidence, int(net.needs_review), json.dumps(net.bbox)),
                )

    def _store_locations(self, doc_id, page_number, labels: list[dict]) -> None:
        with self._lock, self._connect() as conn:
            for label in labels:
                conn.execute(
                    "INSERT INTO locations (id, doc_id, page_number, name, bbox_json) VALUES (?,?,?,?,?)",
                    (uuid.uuid4().hex, doc_id, page_number, label["name"], json.dumps(label["bbox"])),
                )

    def _store_safety(self, doc_id, page_number, text: str) -> None:
        with self._lock, self._connect() as conn:
            for category, sentence in ex.safety_notices(text):
                conn.execute(
                    "INSERT INTO safety_notices (doc_id, page_number, category, text) VALUES (?,?,?,?)",
                    (doc_id, page_number, category, sentence),
                )

    def _ingest_docx(self, doc_id: str, stored: Path, folder: Path) -> None:
        from docx import Document

        document = Document(str(stored))
        sections: list[list[str]] = [[]]
        for paragraph in document.paragraphs:
            style = paragraph.style.name if paragraph.style is not None else ""
            if style.startswith("Heading") and sections[-1]:
                sections.append([])
            if paragraph.text.strip():
                sections[-1].append(paragraph.text.strip())
        if not any(sections):
            sections = [["(empty document)"]]
        for index, lines in enumerate(sections, start=1):
            text = "\n".join(lines)
            image = self._render_text_page(text)
            image_path = folder / f"page-{index}.png"
            image.save(image_path)
            self._store_page(doc_id, index, text, image_path, image.size, "text", "", 0)
            self._store_safety(doc_id, index, text)

    def _ingest_image(self, doc_id: str, stored: Path, folder: Path) -> None:
        image = Image.open(stored).convert("RGB")
        image_path = folder / "page-1.png"
        image.save(image_path)
        text = ""
        needs_review = 1
        if self.grok is not None:
            ocr = self._call_grok(
                name="page_ocr",
                schema=OCR_SCHEMA,
                instructions=OCR_INSTRUCTIONS,
                user_text=f"File: {stored.name}\nThis is a nameplate or photo. Transcribe visible text.",
                images=[ex.png_bytes(image)],
            )
            if ocr and ocr.get("text"):
                text = str(ocr["text"])
                try:
                    confidence = float(ocr.get("confidence") or 0)
                except (TypeError, ValueError):
                    confidence = 0
                needs_review = 1 if confidence < self.settings.low_confidence else 0
        self._store_page(doc_id, 1, text, image_path, image.size, "image", "", needs_review)
        self._store_safety(doc_id, 1, text)

    def _render_text_page(self, text: str) -> Image.Image:
        image = Image.new("RGB", (1200, 1600), "white")
        draw = ImageDraw.Draw(image)
        font = _font(22)
        y = 40
        for paragraph in text.splitlines():
            words = paragraph.split()
            line = ""
            for word in words:
                trial = (line + " " + word).strip()
                if len(trial) > 70:
                    draw.text((40, y), line, fill="black", font=font)
                    y += 32
                    line = word
                else:
                    line = trial
            if line:
                draw.text((40, y), line, fill="black", font=font)
                y += 40
            if y > 1500:
                break
        return image

    def _reindex_document(self, doc_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
            doc = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
            pages = conn.execute("SELECT * FROM pages WHERE doc_id=? ORDER BY page_number", (doc_id,)).fetchall()
            errors = conn.execute("SELECT * FROM error_codes WHERE doc_id=?", (doc_id,)).fetchall()
            components = conn.execute("SELECT * FROM components WHERE doc_id=?", (doc_id,)).fetchall()
            sensors = conn.execute("SELECT * FROM sensor_map WHERE doc_id=?", (doc_id,)).fetchall()
        chunks = []
        for page in pages:
            if page["text"].strip():
                chunks.append((page["page_number"], "page", page["text"]))
        for row in errors:
            text = (
                f"Error code {row['code']} meaning {row['meaning']} "
                f"likely cause {row['likely_cause']} fix steps {row['fix_steps']}"
            )
            chunks.append((row["page_number"], "error", text))
        for row in components:
            text = (
                f"Component {row['refdes']} value {row['value']} part {row['part_number']} "
                f"{row['description']} in block {row['block_name']} {row['sheet_label'] or ''}"
            )
            chunks.append((row["page_number"], "component", text))
        for row in sensors:
            text = f"Log token {row['log_token']} maps to component {row['component']} at {row['location']}"
            chunks.append((row["page_number"], "sensor", text))
        with self._lock, self._connect() as conn:
            for page_number, kind, text in chunks:
                conn.execute(
                    "INSERT INTO chunks (id, doc_id, page_number, kind, text, exact_json, vector_json) VALUES (?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex, doc_id, page_number, kind, text, json.dumps(exact_tokens(text)), json.dumps(embed(text))),
                )
        _ = doc

    # --- reads ---

    def documents(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM documents ORDER BY created_at").fetchall()
            out = []
            for row in rows:
                low = conn.execute(
                    "SELECT COUNT(*) AS c FROM components WHERE doc_id=? AND needs_review=1", (row["id"],)
                ).fetchone()["c"]
                low += conn.execute(
                    "SELECT COUNT(*) AS c FROM pages WHERE doc_id=? AND needs_review=1", (row["id"],)
                ).fetchone()["c"]
                out.append(
                    {
                        "id": row["id"],
                        "title": redact_pii(row["title"]),
                        "revision": row["revision"],
                        "doc_type": row["doc_type"],
                        "confidentiality": row["confidentiality"],
                        "filename": redact_pii(row["filename"]),
                        "status": row["status"],
                        "page_count": row["page_count"],
                        "error": redact_pii(row["error"]) if row["error"] is not None else None,
                        "low_confidence_count": low,
                    }
                )
            return out

    def set_confidentiality(self, doc_id: str, label: str) -> None:
        if label not in {"internal", "confidential"}:
            raise AccessError("invalid_envelope", "Label must be internal or confidential.", 400)
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE documents SET confidentiality=? WHERE id=?", (label, doc_id))
            if cur.rowcount == 0:
                raise AccessError("not_found", "No such document.", 404)

    def original_bytes(self, actor: Actor, doc_id: str) -> tuple[bytes, str, str]:
        self.require(actor, "export")
        row = self._connect().execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if row is None:
            raise AccessError("not_found", "No such document.", 404)
        return Path(row["stored_path"]).read_bytes(), row["media_type"], row["filename"]

    def review_queue(self) -> dict:
        with self._connect() as conn:
            components = [self._component_dict(row) for row in conn.execute(
                "SELECT * FROM components WHERE needs_review=1 ORDER BY confidence"
            )]
            pages = [
                {"document_id": row["doc_id"], "page": row["page_number"], "kind": row["kind"], "reason": "Low-confidence or unscanned page"}
                for row in conn.execute("SELECT * FROM pages WHERE needs_review=1 ORDER BY doc_id, page_number")
            ]
        return {"components": components, "pages": pages}

    def verify_component(self, component_id: str, fields: dict) -> dict:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM components WHERE id=?", (component_id,)).fetchone()
            if row is None:
                raise AccessError("not_found", "No such component.", 404)
            refdes = fields.get("refdes") or row["refdes"]
            value = fields.get("value") if "value" in fields else row["value"]
            part = fields.get("part_number") if "part_number" in fields else row["part_number"]
            description = fields.get("description") if "description" in fields else row["description"]
            block = fields.get("block_name") if "block_name" in fields else row["block_name"]
            conn.execute(
                """UPDATE components SET refdes=?, value=?, part_number=?, description=?, block_name=?,
                   confidence=1, needs_review=0, source='human' WHERE id=?""",
                (refdes, value, part, description, block, component_id),
            )
            doc_id = row["doc_id"]
        self._reindex_document(doc_id)
        return self._component_dict(self._connect().execute("SELECT * FROM components WHERE id=?", (component_id,)).fetchone())

    def _component_dict(self, row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "document_id": row["doc_id"],
            "page": row["page_number"],
            "refdes": row["refdes"],
            "part_number": row["part_number"] or "",
            "value": row["value"] or "",
            "description": row["description"] or "",
            "block_name": row["block_name"] or "",
            "sheet_label": row["sheet_label"] or "",
            "confidence": row["confidence"],
            "needs_review": bool(row["needs_review"]),
            "bbox": json.loads(row["bbox_json"]),
            "source": row["source"],
        }

    def page_row(self, doc_id: str, page_number: int):
        return self._connect().execute(
            "SELECT * FROM pages WHERE doc_id=? AND page_number=?", (doc_id, page_number)
        ).fetchone()

    def document_row(self, doc_id: str):
        return self._connect().execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()

    # --- answering ---

    def ask(self, actor: Actor, question: str, *, meter: bool = True, sharing: str = "PROJECT") -> dict:
        self.require(actor, "ask")
        if meter:
            self.consume(actor)
        question = (question or "").strip()
        if not question:
            raise AccessError("invalid_envelope", "Question is empty.", 400)
        if looks_like_logs(question):
            result = self.analyze_logs(actor, question, meter=False)
        else:
            code = find_error_code(question)
            if code:
                row = self._connect().execute("SELECT * FROM error_codes WHERE code=?", (code,)).fetchone()
                if row is None:
                    result = self._refuse(f"Error {code} is not in the uploaded error-code tables.")
                else:
                    result = self._troubleshoot(code, question)
            else:
                block = self._match_block(question)
                if block:
                    result = self._answer_block(block, question)
                else:
                    result = self._answer_qa(question)
        result["sharing"] = self._label_sharing(sharing)
        result = self._apply_caps(result)
        self._audit(actor, result.get("mode") or "ask", question, result)
        return result

    def analyze_logs(self, actor: Actor, text: str, *, meter: bool = True) -> dict:
        self.require(actor, "logs")
        if meter:
            self.consume(actor)
        events = parse_logs(text)
        with self._connect() as conn:
            sensors = [
                {
                    "log_token": row["log_token"],
                    "component": row["component"],
                    "location": row["location"],
                    "page_number": row["page_number"],
                    "doc_id": row["doc_id"],
                }
                for row in conn.execute("SELECT * FROM sensor_map")
            ]
        hypotheses = rank_hypotheses(events, sensors)
        if not events:
            result = self._refuse("No IPMI SEL, Redfish, syslog, SMART, or BMC events were found in that paste.")
            result["mode"] = "datacenter"
            result["hypotheses"] = []
            return result
        if not hypotheses:
            result = self._refuse(
                "The uploaded service guides do not map these log events to a component, so no location is guessed."
            )
            result["mode"] = "datacenter"
            result["hypotheses"] = []
            result["events_parsed"] = len(events)
            return result
        top = hypotheses[0]
        sensor = next(row for row in sensors if row["component"] == top.component)
        doc = self.document_row(sensor["doc_id"])
        lines = [
            f"Most likely: {top.component} ({top.component_type}), {top.location}.",
            f"Source: {doc['title']}, revision {doc['revision']}.",
            "Ranked hypotheses:",
        ]
        public_hypotheses = []
        for index, item in enumerate(hypotheses, start=1):
            lines.append(f"{index}. {item.component} at {item.location} (score {item.score:.2f}).")
            for evidence in item.evidence:
                lines.append(f"   evidence: {evidence}")
            public_hypotheses.append(
                {
                    "rank": index,
                    "component": item.component,
                    "component_type": item.component_type,
                    "location": item.location,
                    "score": item.score,
                    "evidence": item.evidence,
                }
            )
        cited_pages = []
        for page in sorted(set(top.map_pages)):
            cited_pages.append((sensor["doc_id"], page))
        loc = self._connect().execute(
            """SELECT locations.* FROM locations
               JOIN pages ON pages.doc_id = locations.doc_id AND pages.page_number = locations.page_number
               WHERE locations.doc_id=? AND locations.name=?
               ORDER BY CASE WHEN pages.kind='diagram' THEN 0 ELSE 1 END, locations.page_number DESC
               LIMIT 1""",
            (sensor["doc_id"], top.component),
        ).fetchone()
        image_pages = []
        if loc is not None:
            cited_pages.append((loc["doc_id"], loc["page_number"]))
            image_pages.append({"doc_id": loc["doc_id"], "page": loc["page_number"], "boxes": [json.loads(loc["bbox_json"])], "block_boxes": []})
        # Replacement notes that mention the component.
        for page in self._connect().execute("SELECT * FROM pages WHERE doc_id=?", (sensor["doc_id"],)):
            if top.component in (page["text"] or "") and (sensor["doc_id"], page["page_number"]) not in cited_pages:
                cited_pages.append((sensor["doc_id"], page["page_number"]))
        citations = [self._cite(*pair) for pair in _unique(cited_pages)]
        warnings = self._warnings(citations, mode="datacenter")
        model_notes = None
        grok_used = False
        if self.grok is not None:
            grok_used = True
            narrative = self._call_grok(
                name="librarian_answer",
                schema=ANSWER_SCHEMA,
                instructions="Summarize only the ranked hypotheses and evidence. Do not add components.",
                user_text="FACTS\n" + "\n".join(lines),
            )
            if narrative and not narrative.get("not_in_docs"):
                model_notes = narrative.get("answer")
        result = {
            "mode": "datacenter",
            "answer": "\n".join(lines),
            "refused": False,
            "hypotheses": public_hypotheses,
            "citations": citations,
            "safety_warnings": warnings,
            "images": self._images(image_pages, confidential=doc["confidentiality"] == "confidential"),
            "model_notes": model_notes,
            "grok": {"used": grok_used, "model": getattr(self.grok, "model", "mock" if grok_used else None)},
            "low_confidence": [],
            "components": [],
            "causes": [],
            "events_parsed": len(events),
        }
        return result

    def _troubleshoot(self, code: str, question: str) -> dict:
        row = self._connect().execute("SELECT * FROM error_codes WHERE code=?", (code,)).fetchone()
        doc = self.document_row(row["doc_id"])
        causes = [part.strip() for part in re.split(r"\s+or\s+|;\s*", row["likely_cause"]) if part.strip()]
        cause_rows = [
            {"rank": index, "cause": cause, "likelihood": round(max(0.25, 1 - (index - 1) * 0.3), 2)}
            for index, cause in enumerate(causes, start=1)
        ]
        procedure = self._procedure_page(row["doc_id"], code)
        procedure_text = _procedure_section(procedure["text"], code) if procedure is not None else ""
        steps = []
        if procedure_text:
            for line in procedure_text.splitlines():
                match = re.match(r"\s*(\d+)\.\s+(.*)", line)
                if match:
                    steps.append(match.group(2).strip())
        if not steps and row["fix_steps"]:
            steps = [part.strip() for part in row["fix_steps"].split(",") if part.strip()]
        blob = " ".join([row["meaning"], row["likely_cause"], row["fix_steps"], procedure_text])
        part_tokens = exact_tokens(blob)
        located = []
        unlocated = []
        image_boxes: dict[tuple[str, int], list] = {}
        for token in part_tokens:
            comp = self._connect().execute(
                "SELECT * FROM components WHERE doc_id=? AND replace(upper(refdes), '?', '')=?",
                (row["doc_id"], token.upper()),
            ).fetchone()
            if comp is None and token.upper().startswith("PN-"):
                comp = self._connect().execute(
                    "SELECT * FROM components WHERE doc_id=? AND part_number=?",
                    (row["doc_id"], token.upper()),
                ).fetchone()
            if comp is not None:
                located.append(self._component_dict(comp))
                image_boxes.setdefault((comp["doc_id"], comp["page_number"]), []).append(json.loads(comp["bbox_json"]))
            elif token.upper().startswith("E-"):
                continue
            elif token.upper().startswith("PN-") or re.fullmatch(r"(?:DS|SW|FS|R|C|L|D|U|Q|J|T|P|F|K|M)\d{1,4}", token.upper()):
                unlocated.append(token.upper())
        lines = [
            f"Error {code} — {row['meaning']}",
            f"Document: {doc['title']}, revision {doc['revision']}, page {row['page_number']}.",
            "Likely causes, ranked from the error-code table:",
        ]
        for cause in cause_rows:
            lines.append(f"{cause['rank']}. {cause['cause']}")
        lines.append("Diagnostic steps from the manual:")
        for step in steps:
            lines.append(f"- {step}")
        if located:
            lines.append("Parts on the schematic:")
            for comp in located:
                lines.append(
                    f"- {comp['refdes']} {comp['value']} {comp['part_number']} on {comp['sheet_label'] or 'page ' + str(comp['page'])}"
                )
        if unlocated:
            lines.append("Named in the procedure and not drawn on the schematic sheets: " + ", ".join(sorted(set(unlocated))))
        citations = [self._cite(row["doc_id"], row["page_number"])]
        if procedure is not None and procedure["page_number"] != row["page_number"]:
            citations.append(self._cite(row["doc_id"], procedure["page_number"]))
        for key in image_boxes:
            if not any(c["document_id"] == key[0] and c["page"] == key[1] for c in citations):
                citations.append(self._cite(*key))
        warnings = self._warnings(citations, mode="troubleshoot")
        # Safety chapter pages are part of the citation set for a procedure.
        for notice_page in self._connect().execute(
            "SELECT DISTINCT page_number FROM safety_notices WHERE doc_id=?", (row["doc_id"],)
        ):
            if not any(c["page"] == notice_page["page_number"] and c["document_id"] == row["doc_id"] for c in citations):
                citations.append(self._cite(row["doc_id"], notice_page["page_number"]))
        warnings = self._warnings(citations, mode="troubleshoot")
        image_pages = [
            {"doc_id": key[0], "page": key[1], "boxes": boxes, "block_boxes": []}
            for key, boxes in image_boxes.items()
        ]
        # Prefer the highlighted schematic, then the error-code page.
        if not image_pages:
            image_pages.append({"doc_id": row["doc_id"], "page": row["page_number"], "boxes": [], "block_boxes": []})
        model_notes, grok_used = self._notes("\n".join(lines))
        return {
            "mode": "troubleshoot",
            "answer": "\n".join(lines),
            "refused": False,
            "causes": cause_rows,
            "steps": steps,
            "components": located,
            "parts_not_on_schematic": sorted(set(unlocated)),
            "citations": citations,
            "safety_warnings": warnings,
            "images": self._images(image_pages, confidential=doc["confidentiality"] == "confidential"),
            "model_notes": model_notes,
            "grok": {"used": grok_used, "model": getattr(self.grok, "model", "mock" if grok_used else None)},
            "low_confidence": [c for c in located if c["needs_review"]],
            "hypotheses": [],
        }

    def _procedure_page(self, doc_id: str, code: str):
        rows = self._connect().execute(
            "SELECT * FROM pages WHERE doc_id=? AND text LIKE ? ORDER BY page_number",
            (doc_id, f"%Procedure for {code}%"),
        ).fetchall()
        return rows[0] if rows else None

    def _answer_block(self, block_name: str, question: str) -> dict:
        with self._connect() as conn:
            blocks = conn.execute("SELECT * FROM blocks WHERE name=? ORDER BY page_number", (block_name,)).fetchall()
            components = conn.execute(
                "SELECT * FROM components WHERE block_name=? ORDER BY page_number, refdes", (block_name,)
            ).fetchall()
            nets = conn.execute("SELECT * FROM nets WHERE block_name=? ORDER BY name", (block_name,)).fetchall()
        if not components:
            return self._refuse(f"Block {block_name} is not in the uploaded schematics.")
        doc = self.document_row(components[0]["doc_id"])
        description = blocks[0]["description"] if blocks else ""
        sheet = components[0]["sheet_label"] or f"page {components[0]['page_number']}"
        lines = [
            f"Components in block {block_name} ({description}), {sheet}.",
            f"Document: {doc['title']}, revision {doc['revision']}, page {components[0]['page_number']}.",
        ]
        public = []
        roster = []
        boxes_by_page: dict[tuple[str, int], dict] = {}
        for row in components:
            item = self._component_dict(row)
            public.append(item)
            roster.append(f"{item['refdes']} {item['value']}".strip())
            flag = ", needs verification" if item["needs_review"] else ""
            lines.append(
                f"- {item['refdes']} — {item['value']} — {item['part_number']} — {item['description']} "
                f"(confidence {item['confidence']:.2f}{flag})"
            )
            slot = boxes_by_page.setdefault(
                (row["doc_id"], row["page_number"]),
                {"doc_id": row["doc_id"], "page": row["page_number"], "boxes": [], "block_boxes": []},
            )
            slot["boxes"].append(item["bbox"])
        lines.insert(2, "Roster: " + ", ".join(roster) + ".")
        for block in blocks:
            slot = boxes_by_page.setdefault(
                (block["doc_id"], block["page_number"]),
                {"doc_id": block["doc_id"], "page": block["page_number"], "boxes": [], "block_boxes": []},
            )
            slot["block_boxes"].append(json.loads(block["bbox_json"]))
        net_names = []
        for net in nets:
            if net["name"] not in net_names and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?V", net["name"]):
                net_names.append(net["name"])
            elif net["name"] not in net_names:
                net_names.append(net["name"])
        if net_names:
            lines.append("Nets: " + ", ".join(net_names))
        connectors = [item for item in public if item["refdes"].startswith("J")]
        citations = []
        for key in boxes_by_page:
            citations.append(self._cite(*key))
        warnings = self._warnings(citations, mode="schematic")
        model_notes, grok_used = self._notes("\n".join(lines))
        return {
            "mode": "schematic",
            "answer": "\n".join(lines),
            "refused": False,
            "components": public,
            "connectors": connectors,
            "nets": net_names,
            "citations": citations,
            "safety_warnings": warnings,
            "images": self._images(list(boxes_by_page.values()), confidential=doc["confidentiality"] == "confidential"),
            "model_notes": model_notes,
            "grok": {"used": grok_used, "model": getattr(self.grok, "model", "mock" if grok_used else None)},
            "low_confidence": [item for item in public if item["needs_review"]],
            "causes": [],
            "hypotheses": [],
        }

    def _match_block(self, question: str) -> str | None:
        if not re.search(r"component|circuit|block|schematic|what|which|list", question, re.I):
            return None
        names = [row["name"] for row in self._connect().execute("SELECT DISTINCT name FROM blocks")]
        for name in sorted(names, key=len, reverse=True):
            if re.search(rf"\b{re.escape(name)}\b", question, re.I):
                return name
        return None

    def _answer_qa(self, question: str) -> dict:
        hits = self._search(question)
        if not hits:
            return self._refuse(REFUSAL)
        context_lines = []
        for hit in hits[:4]:
            doc = self.document_row(hit.doc_id)
            context_lines.append(
                f"DOC={hit.doc_id} REV={doc['revision']} PAGE={hit.page_number} KIND={hit.kind}\n{hit.text[:900]}"
            )
        model = None
        grok_used = False
        if self.grok is not None:
            grok_used = True
            model = self._call_grok(
                name="librarian_answer",
                schema=ANSWER_SCHEMA,
                instructions=(
                    "Answer only from the retrieved manual excerpts. "
                    "If they do not contain the answer, set not_in_docs true. "
                    "Cite document_id and page values that appear in the excerpts. Do not invent pages."
                ),
                user_text="EXCERPTS\n" + "\n\n".join(context_lines) + f"\n\nQUESTION\n{question}",
            )
        if model and model.get("not_in_docs") and not any(hit.exact for hit in hits):
            return self._refuse(REFUSAL)
        allowed = {(hit.doc_id, hit.page_number) for hit in hits}
        chosen: list[tuple[str, int]] = []
        for cite in (model or {}).get("citations") or []:
            key = (str(cite.get("document_id")), int(cite.get("page") or 0))
            if key in allowed and key not in chosen:
                chosen.append(key)
        if not chosen:
            for hit in hits[:3]:
                key = (hit.doc_id, hit.page_number)
                if key not in chosen:
                    chosen.append(key)
        citations = [self._cite(*key) for key in chosen]
        quote_bits = []
        for cite in citations:
            if cite["excerpt"]:
                quote_bits.append(cite["excerpt"])
        quoted = "\n\n".join(quote_bits)
        if model and model.get("answer") and not model.get("not_in_docs"):
            answer = model["answer"].strip() + "\n\nCited passage:\n" + quoted
            model_notes = None
        else:
            answer = quoted
            model_notes = None
        warnings = self._warnings(citations, mode="qa")
        image_pages = [
            {"doc_id": key[0], "page": key[1], "boxes": [], "block_boxes": []}
            for key in chosen[: self.settings.max_images]
        ]
        confidential = any(c["confidentiality"] == "confidential" for c in citations)
        return {
            "mode": "qa",
            "answer": answer,
            "refused": False,
            "citations": citations,
            "safety_warnings": warnings,
            "images": self._images(image_pages, confidential=confidential),
            "model_notes": model_notes,
            "grok": {"used": grok_used, "model": getattr(self.grok, "model", "mock" if grok_used else None)},
            "low_confidence": [],
            "components": [],
            "causes": [],
            "hypotheses": [],
        }

    def _notes(self, facts: str) -> tuple[str | None, bool]:
        if self.grok is None:
            return None, False
        narrative = self._call_grok(
            name="librarian_answer",
            schema=ANSWER_SCHEMA,
            instructions=(
                "Comment on these extracted manual facts. Do not add causes, part numbers, or error codes "
                "that are not in the facts. The official answer is the fact list, not your comment."
            ),
            user_text="FACTS\n" + facts,
        )
        if not narrative or narrative.get("not_in_docs"):
            return None, True
        return narrative.get("answer"), True

    def _search(self, query: str):
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM chunks").fetchall()
        chunks = [
            {
                "id": row["id"],
                "doc_id": row["doc_id"],
                "page_number": row["page_number"],
                "kind": row["kind"],
                "text": row["text"],
                "exact": json.loads(row["exact_json"]),
                "vector": json.loads(row["vector_json"]),
            }
            for row in rows
        ]
        return search(chunks, query)

    def _cite(self, doc_id: str, page_number: int) -> dict:
        doc = self.document_row(doc_id)
        page = self.page_row(doc_id, page_number)
        limit = self._limit(doc["confidentiality"])
        excerpt, capped = cap_text(page["text"] if page else "", limit)
        return {
            "document_id": doc_id,
            "title": doc["title"],
            "revision": doc["revision"],
            "page": page_number,
            "excerpt": excerpt,
            "confidentiality": doc["confidentiality"],
            "excerpt_capped": capped,
        }

    def _limit(self, confidentiality: str) -> int:
        if confidentiality == "confidential":
            return self.settings.confidential_excerpt_cap
        return self.settings.excerpt_cap

    def _warnings(self, citations: list[dict], mode: str) -> list[dict]:
        doc_ids = sorted({c["document_id"] for c in citations})
        pages = {(c["document_id"], c["page"]) for c in citations}
        notices = []
        with self._connect() as conn:
            for doc_id in doc_ids:
                rows = conn.execute(
                    "SELECT * FROM safety_notices WHERE doc_id=? ORDER BY page_number, id", (doc_id,)
                ).fetchall()
                for row in rows:
                    if mode == "troubleshoot" or (row["doc_id"], row["page_number"]) in pages:
                        doc = self.document_row(doc_id)
                        notices.append(
                            {
                                "category": row["category"],
                                "text": row["text"],
                                "document_id": doc_id,
                                "title": doc["title"],
                                "revision": doc["revision"],
                                "page": row["page_number"],
                            }
                        )
        if mode != "troubleshoot":
            deduped = []
            seen = set()
            for notice in notices:
                key = (notice["category"], notice["page"], notice["text"])
                if key in seen:
                    continue
                seen.add(key)
                deduped.append(notice)
            return deduped
        best: dict[str, dict] = {}
        for notice in notices:
            key = (notice["category"], notice["document_id"])
            current = best.get(key)
            if current is None or _warning_strength(notice["text"]) > _warning_strength(current["text"]):
                best[key] = notice
        return list(best.values())

    def _images(self, pages: list[dict], confidential: bool) -> list[dict]:
        cap = self.settings.confidential_max_images if confidential else self.settings.max_images
        images = []
        for item in pages[:cap]:
            page = self.page_row(item["doc_id"], item["page"])
            if page is None:
                continue
            image = Image.open(page["image_path"]).convert("RGB")
            image = ex.highlight_image(image, item.get("boxes") or [], item.get("block_boxes") or [])
            cropped = False
            if confidential:
                image = ex.crop_excerpt(image, (item.get("boxes") or []) + (item.get("block_boxes") or []))
                cropped = True
            data = ex.png_bytes(image)
            images.append(
                {
                    "document_id": item["doc_id"],
                    "page": item["page"],
                    "media_type": "image/png",
                    "png_base64": base64.b64encode(data).decode("ascii"),
                    "excerpt": cropped,
                    "width": image.width,
                    "height": image.height,
                }
            )
        return images

    def _apply_caps(self, result: dict) -> dict:
        confidential = any(c.get("confidentiality") == "confidential" for c in result.get("citations") or [])
        limit = self.settings.confidential_excerpt_cap if confidential else self.settings.excerpt_cap
        answer, capped = cap_text(result.get("answer") or "", limit)
        result["answer"] = answer
        result["excerpt_capped"] = capped or any(c.get("excerpt_capped") for c in result.get("citations") or [])
        result["confidential"] = confidential
        # Image count already capped in _images. Drop extras if a caller prebuilt them.
        max_images = self.settings.confidential_max_images if confidential else self.settings.max_images
        result["images"] = (result.get("images") or [])[:max_images]
        return result

    def _label_sharing(self, sharing: str) -> str:
        label = (sharing or "PROJECT").upper()
        if label not in {"PUBLIC", "PROJECT", "PRIVATE", "SECRET"}:
            label = "PROJECT"
        if label in {"PRIVATE", "SECRET"}:
            return label
        return "PROJECT"

    def _refuse(self, message: str = REFUSAL) -> dict:
        return {
            "mode": "refuse",
            "answer": message,
            "refused": True,
            "citations": [],
            "safety_warnings": [],
            "images": [],
            "model_notes": None,
            "grok": {"used": False, "model": None},
            "low_confidence": [],
            "components": [],
            "causes": [],
            "hypotheses": [],
            "excerpt_capped": False,
            "confidential": False,
        }

    def _audit(self, actor: Actor, action: str, question: str, result: dict) -> None:
        doc_ids = sorted({c["document_id"] for c in result.get("citations") or []})
        pages = [f"{c['document_id']}:{c['page']}" for c in result.get("citations") or []]
        summary = redact_pii(str(result.get("answer") or ""))[:240]
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO audit
                (ts, actor_id, owner_id, role, action, question, doc_ids, pages, excerpt_chars, sharing, result_summary)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    now(), redact_pii(actor.actor_id) if actor.actor_id else actor.actor_id,
                    redact_pii(actor.owner_id) if actor.owner_id else actor.owner_id, actor.role, redact_pii(action),
                    redact_pii(question),
                    json.dumps(doc_ids), json.dumps(pages), len(result.get("answer") or ""),
                    result.get("sharing") or "PROJECT", summary,
                ),
            )

    def audit_log(self, limit: int = 100) -> list[dict]:
        rows = self._connect().execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                "id": row["id"],
                "ts": row["ts"],
                "actor_id": row["actor_id"],
                "owner_id": row["owner_id"],
                "role": row["role"],
                "action": row["action"],
                "question": row["question"],
                "doc_ids": json.loads(row["doc_ids"]),
                "pages": json.loads(row["pages"]),
                "excerpt_chars": row["excerpt_chars"],
                "sharing": row["sharing"],
                "result_summary": row["result_summary"],
            }
            for row in rows
        ]

    def dispatch_bridge(self, tool: str, arguments: dict, bot_id: str, owner_id: str, label: str = "PROJECT") -> dict:
        # The adapter already checked the grant, membership, allowlist, and rate limit.
        actor = Actor(bot_id, "visitor", owner_id, "bot")
        if tool == "ask":
            outcome = self.ask(actor, str(arguments.get("question") or ""), meter=False, sharing=label)
        elif tool == "troubleshoot":
            question = str(arguments.get("question") or arguments.get("error_code") or "")
            outcome = self.ask(actor, question, meter=False)
        elif tool == "analyze_logs":
            outcome = self.analyze_logs(actor, str(arguments.get("text") or ""), meter=False)
            outcome["sharing"] = "PROJECT"
            outcome = self._apply_caps(outcome)
            self._audit(actor, "datacenter", str(arguments.get("text") or "")[:500], outcome)
        elif tool == "list_documents":
            self.require(actor, "list")
            docs = self.documents()
            outcome = {
                "mode": "list",
                "answer": f"{len(docs)} documents in this space.",
                "documents": docs,
                "citations": [],
                "images": [],
                "refused": False,
                "sharing": "PROJECT",
                "confidential": False,
            }
        else:
            raise AccessError("tool_not_found", f"Unknown tool {tool}.", 404)
        files = []
        for image in outcome.get("images") or []:
            files.append(
                {
                    "bytes": base64.b64decode(image["png_base64"]),
                    "media_type": image.get("media_type") or "image/png",
                    "excerpt": bool(image.get("excerpt") or outcome.get("confidential")),
                }
            )
        result = {key: value for key, value in outcome.items() if key != "images"}
        result["image_count"] = len(files)
        return {"result": result, "files": files, "confidential": bool(outcome.get("confidential"))}


def _warning_strength(text: str) -> int:
    upper = text.upper()
    score = 0
    if "DANGER" in upper or "WARNING" in upper:
        score += 2
    if "LOCKOUT/TAGOUT" in upper:
        score += 2
    if "IS REQUIRED" in upper or "IS PRESENT" in upper or "IS PRODUCED" in upper:
        score += 1
    return score


def _procedure_section(text: str, code: str) -> str:
    match = re.search(rf"Procedure for {re.escape(code)}\b.*?(?=\nE-\d{{3}}:|\Z)", text or "", re.S)
    return match.group(0) if match else (text or "")


def _unique(pairs: list[tuple[str, int]]) -> list[tuple[str, int]]:
    seen = set()
    out = []
    for pair in pairs:
        if pair not in seen:
            seen.add(pair)
            out.append(pair)
    return out

