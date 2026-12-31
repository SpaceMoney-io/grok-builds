"""xAI API client.

Vision and CAD use the Responses API:
  POST {base}/responses
  model grok-4.7 (override with XAI_VISION_MODEL)
  image input type input_image, text format json_schema

Multi-view images use Grok Imagine image edits:
  POST {base}/images/edits
  model grok-imagine-image-2.0 (override with XAI_IMAGE_MODEL)
  one source uses `image`; two to five sources use `images`

Documented at https://docs.x.ai/developers/model-capabilities/images/understanding
and https://docs.x.ai/developers/model-capabilities/images/generation
and https://docs.x.ai/developers/model-capabilities/images/editing
"""

from __future__ import annotations

import logging as _logging

import base64
import json
import re
from typing import Any

import httpx

from photo_to_print.config import Settings
from photo_to_print.errors import GrokError
from photo_to_print.prompts import CAD_SYSTEM, VISION_SYSTEM, imagine_prompt
from photo_to_print.spec import CAD_SCHEMA, VISION_SCHEMA

VIEW_ORDER = ("front", "side", "back", "three_quarter")


def parse_json_object(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GrokError(f"Grok did not return JSON ({exc.msg}).") from exc
    if not isinstance(value, dict):
        raise GrokError("Grok JSON was not an object.")
    return value


def output_text(payload: dict[str, Any]) -> str:
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct
    chunks: list[str] = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "output_text":
                chunks.append(str(content.get("text") or ""))
    text = "".join(chunks).strip()
    if not text:
        raise GrokError("The response had no output text.")
    return text


def strip_code_fence(source: str) -> str:
    text = source.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def data_url(image: bytes, mime: str) -> str:
    encoded = base64.b64encode(image).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def ensure_api_image(image: bytes) -> bytes:
    """Scale up tiny images so they meet the documented minimum (8 px sides, 512 px total)."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(image)) as opened:
        rgb = opened.convert("RGB")
        width, height = rgb.size
        if width >= 8 and height >= 8 and width * height >= 512:
            return image
        scale = max(8 / max(min(width, height), 1), (512 / max(width * height, 1)) ** 0.5, 1.0)
        resized = rgb.resize(
            (max(8, int(width * scale) + 1), max(8, int(height * scale) + 1)),
            Image.Resampling.LANCZOS,
        )
        buffer = io.BytesIO()
        resized.save(buffer, format="PNG")
        return buffer.getvalue()


def sniff_mime(image: bytes) -> str:
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image.startswith(b"RIFF") and image[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


_SENSITIVE_WORDS = (
    ("password",), ("passwords",), ("passwd",), ("pwd",), ("secret",), ("secrets",),
    ("token",), ("tokens",), ("apikey",), ("api", "key"), ("access", "key"),
    ("accesskey",), ("private", "key"), ("privatekey",), ("client", "secret"),
    ("authorization",), ("credential",), ("credentials",), ("secretkey",),
)

_SAFE_ASSIGNMENTS = {
    "", "none", "null", "true", "false", "undefined", "str", "string", "int", "float",
    "bool", "boolean", "bytes", "any", "object", "number", "unknown", "secret",
    "dict", "list", "optional", "[]", "{}",
}

_TOKEN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
_B64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="


def _key_words(key: str) -> list[str]:
    words = []
    current = []
    for i, c in enumerate(key):
        if c.isalnum():
            if current and c.isupper():
                prev = key[i - 1] if i else ""
                nxt = key[i + 1] if i + 1 < len(key) else ""
                if prev.islower() or (prev.isupper() and nxt.islower()):
                    words.append("".join(current).lower())
                    current = []
            current.append(c)
        elif current:
            words.append("".join(current).lower())
            current = []
    if current:
        words.append("".join(current).lower())
    return words


def _sensitive_key(key: str) -> bool:
    words = _key_words(key)
    if not words:
        return False
    for pattern in _SENSITIVE_WORDS:
        n = len(pattern)
        if len(words) >= n and tuple(words[-n:]) == pattern:
            return True
    return False


def _decode_view(text: str):
    starts = list(range(len(text)))
    ends = list(range(1, len(text) + 1))
    current = text
    hexdigits = "0123456789abcdefABCDEF"
    named = {
        "sol": "/", "equals": "=", "colon": ":", "quot": "'", "apos": "'",
        "amp": "&", "period": ".", "commat": "@", "plus": "+", "quest": "?",
        "nbsp": " ", "percnt": "%", "num": "#", "lsqb": "[", "rsqb": "]",
    }
    for _ in range(3):
        if "%" not in current and "\\" not in current and "&" not in current:
            break
        out = []
        ns = []
        ne = []
        i = 0
        n = len(current)
        changed = False
        while i < n:
            c = current[i]
            decoded = None
            end = i + 1
            if c == "%" and i + 2 < n and current[i + 1] in hexdigits and current[i + 2] in hexdigits:
                value = int(current[i + 1:i + 3], 16)
                if value < 128:
                    decoded = "'" if value == 34 else chr(value)
                    end = i + 3
            elif c == "\\" and i + 1 < n:
                k = i
                while k < n and current[k] == "\\":
                    k += 1
                if k < n:
                    d = current[k]
                    if d == "/":
                        decoded = "/"
                        end = k + 1
                    elif d == "u" and k + 4 < n and all(ch in hexdigits for ch in current[k + 1:k + 5]):
                        value = int(current[k + 1:k + 5], 16)
                        if value < 128:
                            decoded = "'" if value == 34 else chr(value)
                            end = k + 5
                    elif d == '"' and (k - i) % 2 == 1:
                        decoded = "'"
                        end = k + 1
                    elif d in ("n", "r", "t"):
                        decoded = "\n" if d == "n" else " "
                        end = k + 1
                if decoded is None:
                    for p in range(i, k):
                        out.append(current[p])
                        ns.append(starts[p])
                        ne.append(ends[p])
                    i = k
                    continue
            elif c == "&":
                k = i + 1
                limit = min(n, i + 12)
                while k < limit and current[k] != ";" and (current[k].isalnum() or current[k] == "#"):
                    k += 1
                if k < limit and current[k] == ";":
                    entity = current[i + 1:k]
                    value = None
                    if entity.startswith(("#x", "#X")):
                        digits = entity[2:]
                        if digits and all(ch in hexdigits for ch in digits):
                            value = int(digits, 16)
                    elif entity.startswith("#"):
                        digits = entity[1:]
                        if digits and all("0" <= ch <= "9" for ch in digits):
                            value = int(digits, 10)
                    if value is not None and value < 128:
                        decoded = "'" if value == 34 else chr(value)
                    elif entity in named:
                        decoded = named[entity]
                    if decoded is not None:
                        end = k + 1
            if decoded is None:
                out.append(c)
                ns.append(starts[i])
                ne.append(ends[i])
            else:
                out.append(decoded)
                ns.append(starts[i])
                ne.append(ends[end - 1])
                changed = True
            i = end
        current = "".join(out)
        starts, ends = ns, ne
        if not changed:
            break
    return current, starts, ends


def _credential_details(original: str, include_email: bool = False) -> list[tuple[int, int, str]]:
    text, starts, ends = _decode_view(original)
    n = len(text)
    lower = "".join(c.lower() if c.isascii() else c for c in text)
    found: list[tuple[int, int, str]] = []

    def at(i: int) -> str:
        return text[i] if 0 <= i < n else ""

    def ident(c: str) -> bool:
        return bool(c) and c.isascii() and (c.isalnum() or c in "_-")

    def match(i: int, word: str) -> bool:
        return lower.startswith(word, i)

    def dotted(i: int, alphabet: str = _TOKEN_ALPHABET) -> int:
        while i < n:
            c = text[i]
            if c in alphabet:
                i += 1
            elif c == "." and i + 1 < n and text[i + 1] in alphabet:
                i += 1
            else:
                break
        return i

    def marker(i: int) -> int:
        if match(i, "[redacted]"):
            return i + 10
        if match(i, "[redacted:"):
            k = i + 10
            while k < n and k < i + 30 and (text[k].isalnum() or text[k] == "_"):
                k += 1
            if k < n and text[k] == "]":
                return k + 1
        return -1

    credential_ends = [n] * (n + 1)
    url_ends = [n] * (n + 1)
    for p in range(n - 1, -1, -1):
        ch = text[p]
        if ch.isspace() or ch in "\"'<>(),;[]{}\\|&":
            credential_ends[p] = p
        else:
            credential_ends[p] = credential_ends[p + 1]
        if credential_ends[p] == p or ch in "?#":
            url_ends[p] = p
        else:
            url_ends[p] = url_ends[p + 1]
    authority_at = [-1] * (n + 1)
    next_at = -1
    for p in range(n - 1, -1, -1):
        ch = text[p]
        if ch.isspace() or ch in "\"'<>/?#":
            next_at = -1
        elif ch == "@" and next_at == -1:
            next_at = p
        authority_at[p] = next_at

    first_colon = [-1] * (n + 1)
    colon_at = -1
    for p in range(n - 1, -1, -1):
        ch = text[p]
        if ch.isspace() or ch in "\"'<>/?#":
            colon_at = -1
        elif ch == ":":
            colon_at = p
        first_colon[p] = colon_at

    trimmed_ends = [0] * (n + 1)
    last_nonpunct = 0
    for p in range(n):
        if text[p] not in ".!?:":
            last_nonpunct = p + 1
        trimmed_ends[p + 1] = last_nonpunct

    def credential(i: int) -> int:
        if i >= n:
            return n
        return max(i, trimmed_ends[credential_ends[i]])

    space_ends = [n] * (n + 1)
    plus_ends = [n] * (n + 1)
    all_space_ends = [n] * (n + 1)
    for p in range(n - 1, -1, -1):
        space_ends[p] = space_ends[p + 1] if text[p] in " \t" else p
        plus_ends[p] = plus_ends[p + 1] if text[p] in " \t+" else p
        all_space_ends[p] = all_space_ends[p + 1] if text[p].isspace() else p

    def horizontal(i: int, plus: bool = False) -> int:
        if i >= n:
            return n
        return plus_ends[i] if plus else space_ends[i]

    def shaped(value: str, strong: bool = False) -> bool:
        if not value or value.lower() in _SAFE_ASSIGNMENTS:
            return False
        if "{" in value or "}" in value or value.startswith("$"):
            return False
        if strong:
            return True
        has_digit = any(c.isdigit() for c in value)
        has_symbol = any(c in "/+_=.-~" for c in value)
        if len(value) >= 6 and (has_digit or has_symbol):
            return True
        if len(value) >= 12 and any(c.isupper() for c in value) and any(c.islower() for c in value):
            return True
        return len(value) >= 20

    def add(a: int, b: int, kind: str = "api_key") -> None:
        if b > a:
            found.append((a, b, kind))

    def auth_context(i: int) -> bool:
        k = i - 1
        limit = max(-1, i - 25)
        while k > limit and text[k] in " \t\"'=:$".replace("$", ""):
            k -= 1
        if k >= 0 and text[k] in "f$:":
            k -= 1
            while k > limit and text[k] in " \t\"'=:{":
                k -= 1
        end = k + 1
        begin = end
        while begin > 0 and end - begin < 24 and ident(text[begin - 1]):
            begin -= 1
        word = lower[begin:end]
        return word == "authorization" or word == "auth" or word.endswith("_authorization") or word.endswith("-authorization")

    def digest_end(i: int) -> int:
        k = i
        end = i
        while k < n:
            p = k
            while p < n and (text[p].isalnum() or text[p] in "_-"):
                p += 1
            if p == k or at(p) != "=":
                break
            p += 1
            if at(p) in ("'", '"') and at(p):
                qchar = at(p)
                p += 1
                while p < n and text[p] != qchar and text[p] != "\n":
                    p += 2 if text[p] == "\\" else 1
                p = min(p, n)
                if at(p) == qchar:
                    p += 1
            else:
                while p < n and not text[p].isspace() and text[p] not in ",\"'":
                    p += 1
            end = p
            q = horizontal(p, plus=True)
            if at(q) == ",":
                k = horizontal(q + 1, plus=True)
            else:
                break
        return end

    jwt_ends: list[int] = []

    def jwt_segment_end(start: int, alphabet: str) -> int:
        if not jwt_ends:
            jwt_ends.extend([n] * (n + 1))
            allowed = set(alphabet)
            for pos in range(n - 1, -1, -1):
                jwt_ends[pos] = jwt_ends[pos + 1] if text[pos] in allowed else pos
        return jwt_ends[start] if start < n else n

    i = 0
    consumed: dict[str, int] = {}
    while i < n:
        c = lower[i]

        if c == "-" and text.startswith("-----BEGIN ", i):
            k = i + 11
            limit = min(n, k + 60)
            while k < limit and not text.startswith("-----", k) and (text[k].isupper() or text[k] == " "):
                k += 1
            label = text[i + 11:k]
            if text.startswith("-----", k) and label.endswith("PRIVATE KEY"):
                p = k + 5
                finish = -1
                while p < n:
                    if text.startswith("-----END ", p):
                        q = p + 9
                        lim = min(n, q + 60)
                        while q < lim and not text.startswith("-----", q):
                            q += 1
                        if text.startswith("-----", q):
                            finish = q + 5
                        break
                    if text.startswith("-----BEGIN ", p) and p != k + 5:
                        break
                    p += 1
                if finish == -1:
                    body = k + 5
                    q = body
                    finish = body
                    while q < p and (text[q] in _B64_ALPHABET or text[q].isspace()):
                        q += 1
                        if not text[q - 1].isspace():
                            finish = q
                    add(i, finish)
                    i = max(i + 1, p)
                    continue
                add(i, finish)
                i = finish
                continue

        if c == "d" and (match(i, "discord.com") or match(i, "discordapp.com")):
            k = i + (11 if match(i, "discord.com") else 14)
            if at(k) == ".":
                k += 1
            if at(k) == ":":
                q = k + 1
                while q < n and q < k + 6 and text[q].isdigit():
                    q += 1
                if q > k + 1:
                    k = q
            if match(k, "/api/"):
                k += 5
                valid = True
                if at(k).lower() == "v" and at(k + 1).isdigit():
                    k += 2
                    while k < n and text[k].isdigit():
                        k += 1
                    if at(k) == "/":
                        k += 1
                    else:
                        valid = False
                if valid and match(k, "webhooks/"):
                    start = k + 9
                    k = start
                    while k < n and text[k].isascii() and text[k].isdigit():
                        k += 1
                    if k > start and at(k) == "/":
                        k += 1
                        end = dotted(k)
                        if end > k:
                            add(start, end)

        if c == "h" and match(i, "hooks.slack.com/"):
            k = i + len("hooks.slack.com/")
            for part in ("services/", "workflows/", "triggers/"):
                if match(k, part):
                    start = k + len(part)
                    end = url_ends[start] if start < n else n
                    if end > start and marker(start) == -1:
                        add(start, end)
                    break

        if c == "w" and match(i, "webhook.office.com/"):
            start = i + len("webhook.office.com/")
            end = url_ends[start] if start < n else n
            if end > start and marker(start) == -1:
                add(start, end)

        if c == "o" and (match(i, "outlook.office.com/webhook/") or match(i, "outlook.office365.com/webhook/")):
            start = i + (len("outlook.office.com/webhook/") if match(i, "outlook.office.com/webhook/") else len("outlook.office365.com/webhook/"))
            end = url_ends[start] if start < n else n
            if end > start and marker(start) == -1:
                add(start, end)

        if c == ":" and text.startswith("://", i):
            start = i + 3
            if start < n:
                ats = authority_at[start]
                colon = first_colon[start]
                if ats > start and colon != -1 and colon + 1 < ats and marker(colon + 1) == -1:
                    add(colon + 1, ats)

        if c == "s" and (match(i, "sharedkeylite") or match(i, "sharedkey")):
            if i == 0 or not (text[i - 1].isalnum()):
                k = i + (13 if match(i, "sharedkeylite") else 9)
                sep = horizontal(k, plus=True)
                if sep > k:
                    k = sep
                    quote = at(k) if at(k) in ("'", '"') and at(k) else ""
                    if quote:
                        k += 1
                    account = k
                    while k < n and ident(text[k]):
                        k += 1
                    account_end = k
                    if quote and at(k) == quote:
                        k += 1
                    colon = horizontal(k, plus=True)
                    if account_end > account and at(colon) == ":":
                        value = horizontal(colon + 1)
                        if at(value) in ("'", '"') and at(value):
                            value += 1
                        m = marker(value)
                        if m != -1:
                            while at(m) == "]":
                                m += 1
                            following = horizontal(m)
                            end = credential(following)
                            if following > m and shaped(text[following:end]):
                                add(account, end)
                        else:
                            end = credential(value)
                            if end > value:
                                add(account, end)
                    elif marker(sep) != -1:
                        m = marker(sep)
                        following = horizontal(m)
                        end = credential(following)
                        if following > m and shaped(text[following:end]):
                            add(sep, end)

        if c in ("a", "b", "d", "n", "t"):
            for scheme in ("bearer", "basic", "digest", "negotiate", "token", "apikey"):
                if scheme[0] != c or not match(i, scheme):
                    continue
                after = i + len(scheme)
                prefix_joined = i > 0 and text[i - 1].isalnum() and text[i].isupper() and scheme in ("bearer", "basic")
                if i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_") and not prefix_joined:
                    continue
                sep = all_space_ends[after] if after < n else n
                if sep == after:
                    if at(after) == "+":
                        sep = after + 1
                    else:
                        continue
                strong = auth_context(i)
                m = marker(sep)
                if m != -1:
                    while at(m) == "]":
                        m += 1
                    following = horizontal(m)
                    end = credential(following)
                    if following > m and shaped(text[following:end]):
                        add(i, end)
                    continue
                if scheme == "digest":
                    end = digest_end(sep)
                    if end > sep:
                        add(sep, end)
                        continue
                end = credential(sep)
                value = text[sep:end]
                if at(credential_ends[sep] if sep < n else n) in ("(", "[") :
                    continue
                if shaped(value, strong=strong):
                    add(i, end)

        boundary = i == 0 or not (text[i - 1].isascii() and (text[i - 1].isalnum() or text[i - 1] == "_"))
        if boundary and text[i].isascii() and text[i].isalnum():
            prefixes = (
                ("ghp_", 20), ("gho_", 20), ("ghu_", 20), ("ghs_", 20), ("ghr_", 20),
                ("github_pat_", 20), ("sk-", 16), ("xoxb-", 10), ("xoxp-", 10),
                ("xoxa-", 10), ("xoxr-", 10), ("xoxs-", 10), ("sk_live_", 8),
                ("sk_test_", 8), ("pk_live_", 8), ("pk_test_", 8),
            )
            if c in ("g", "s", "x", "p"):
                for prefix, minimum in prefixes:
                    if prefix[0] == c and match(i, prefix):
                        end = consumed.get("token", -1)
                        key = i + len(prefix)
                        if end <= key:
                            end = dotted(key)
                            consumed["token"] = end
                        if end - key >= minimum:
                            add(i, end)
                        break
            if c == "a" and (text.startswith("AKIA", i) or text.startswith("ASIA", i)):
                k = i + 4
                while k < n and k < i + 20 and (text[k].isdigit() or "A" <= text[k] <= "Z"):
                    k += 1
                if k == i + 20:
                    add(i, dotted(k) if at(k) == "." and dotted(k + 1) > k + 1 else k)
            if c == "a" and text.startswith("AIza", i):
                end = dotted(i + 4)
                if end - i - 4 >= 30:
                    add(i, end)
            if c == "e" and text.startswith("eyJ", i):
                alphabet = _TOKEN_ALPHABET + "="
                p = jwt_segment_end(i, alphabet)
                if at(p) == "." and p > i + 3:
                    q = jwt_segment_end(p + 1, alphabet)
                    if q > p + 1:
                        if at(q) == ".":
                            r = jwt_segment_end(q + 1, alphabet)
                            add(i, r)
                        else:
                            add(i, q)

        i += 1

    class _PairEnds:
        def get(self, start: int, default: int) -> int:
            depth = 0
            quote_char = ""
            p = start
            while p < n:
                ch = text[p]
                if quote_char:
                    if ch == "\\":
                        p += 2
                        continue
                    if ch == quote_char:
                        quote_char = ""
                elif ch in ("'", '"'):
                    quote_char = ch
                elif ch in "[{":
                    depth += 1
                elif ch in "]}":
                    depth -= 1
                    if depth == 0:
                        return p
                p += 1
            return default

    pair_ends = _PairEnds()

    assignment_ends = [n] * (n + 1)
    quote_ends: dict[str, list[int]] = {}
    for qch in ("'", '"'):
        arr = [n] * (n + 1)
        for p in range(n - 1, -1, -1):
            if text[p] == qch:
                arr[p] = p
            elif text[p] == "\\" and p + 1 < n:
                arr[p] = arr[p + 2] if p + 2 <= n else n
            else:
                arr[p] = arr[p + 1]
        quote_ends[qch] = arr
    for p in range(n - 1, -1, -1):
        ch = text[p]
        if ch.isspace() or ch in ",;&\"'<>{}[]()" or ch == chr(96):
            assignment_ends[p] = p
        else:
            assignment_ends[p] = assignment_ends[p + 1]

    i = 0
    while i < n:
        if not ident(text[i]):
            i += 1
            continue
        end = i + 1
        while end < n and ident(text[end]):
            end += 1
        key = text[i:end]
        sensitive = len(key) <= 128 and _sensitive_key(key)
        is_sig = lower[i:end] == "sig"
        if not sensitive and not is_sig:
            i = end
            continue
        k = horizontal(end)
        key_quoted = False
        if at(k) in ("'", '"') and at(k):
            key_quoted = True
            k = horizontal(k + 1)
        if at(k) not in (":", "=") or not at(k):
            i = end
            continue
        operator = at(k)
        k += 1
        if at(k) == "=" and operator in (":", "="):
            i = end
            continue
        if at(k) == ">" and operator == "=":
            i = end
            continue
        k = horizontal(k)

        if at(k) == "+":
            q = k
            while q < n and text[q] == "+":
                q += 1
            if at(q) and at(q) in "'\"{[":
                k = q
            elif q < n and not at(k - 1).isspace() and "%" in original:
                k = q

        if at(k) in ("|", ">") and at(k):
            q = k + 1
            if at(q) in ("-", "+") and at(q):
                q += 1
            q = horizontal(q)
            if at(q) == "\n":
                q += 1
                body = q
                while q < n:
                    line_end = text.find("\n", q)
                    if line_end == -1:
                        line_end = n
                    if q < n and text[q] in " \t":
                        q = min(n, line_end + 1)
                    else:
                        break
                finish = q
                while finish > body and text[finish - 1].isspace():
                    finish -= 1
                while body < finish and text[body].isspace():
                    body += 1
                add(body, finish)
                i = max(end, q)
                continue

        if at(k) in ("{", "[") and at(k):
            if marker(k) != -1:
                i = end
                continue
            finish = pair_ends.get(k, n)
            q = k + 1
            while q < finish:
                ch = text[q]
                if ch in ("'", '"'):
                    r = q + 1
                    while r < finish and text[r] != ch:
                        r += 2 if text[r] == "\\" else 1
                    r = min(r, finish)
                    add_marker = marker(q + 1)
                    if r > q + 1 and add_marker == -1:
                        add(q + 1, r)
                    q = r + 1
                elif ch.isdigit():
                    r = q + 1
                    while r < finish and (text[r].isdigit() or text[r] in ".eE+-"):
                        r += 1
                    add(q, r, "json")
                    q = r
                elif ch.isalpha():
                    r = q + 1
                    while r < finish and ident(text[r]):
                        r += 1
                    word = lower[q:r]
                    if word not in ("null", "none"):
                        add(q, r, "json")
                    q = r
                else:
                    q += 1
            i = max(end, finish)
            continue

        quote = ""
        if at(k) in ("'", '"') and at(k):
            quote = at(k)
            k += 1
        start = k
        if marker(start) != -1:
            i = end
            continue
        if quote:
            finish = quote_ends[quote][start] if start < n else n
        else:
            finish = start
            finish = assignment_ends[start] if start < n else n
        value = text[start:finish]
        skip = not value or (value.lower() in _SAFE_ASSIGNMENTS and not (is_sig and value))
        if is_sig and value.lower() in ("",):
            skip = True
        if not skip and not quote:
            following = at(finish)
            if following in ("(", "["):
                skip = True
            elif value in ("f", "rf", "fr") and following in ("'", '"'):
                skip = True
            elif value.startswith(("$", "{")):
                skip = True
            elif value.startswith(("self.", "this.", "settings.", "opts.", "input.", "os.", "process.env.", "req.", "request.", "args.", "kwargs.", "item.", "body.", "data.")):
                skip = True
            elif value.endswith(";") or value in ("str:",):
                pass
        if not skip and quote:
            after_quote = finish + 1
            if at(after_quote) == "." and at(after_quote + 1).isalpha():
                skip = True
            elif at(after_quote) == "[":
                skip = True
        if not skip and not quote and key_quoted and operator == ":":
            if value and (value[0].isalpha() or value[0] == "_") and all(ident(ch) or ch == "." for ch in value):
                skip = True
        if not skip and key == "SECRET" and value.isdigit():
            skip = True
        if not skip and not quote and operator == ":":
            if at(finish) == "<" and at(finish + 1) == "{" and value in (
                "Array", "ReadonlyArray", "Record", "Map", "Set", "Promise", "Partial", "Readonly"
            ):
                skip = True
            elif i > 0:
                before = i - 1
                while before >= 0 and text[before] in " \t":
                    before -= 1
                if before >= 0 and text[before] in "{," and "." in value:
                    parts = 0
                    segment = ""
                    reference = True
                    for ch in value + ".":
                        if ch == ".":
                            if not segment:
                                reference = False
                            parts += 1
                            segment = ""
                        elif ch.isascii() and (ch.islower() or ch == "_"):
                            segment += ch
                        else:
                            reference = False
                    after = horizontal(finish)
                    if reference and parts == 2 and at(after) in ("}", ",") and at(after):
                        skip = True
        if not skip and quote and start >= 2:
            before = text[start - 2]
            if before == "f" and (start < 3 or not ident(text[start - 3])) and "{" in value:
                skip = True

        if not skip and lower[i:end].endswith("authorization") and not quote:
            first = value.lower()
            if first in ("bearer", "basic", "digest", "negotiate", "token", "apikey", "sharedkey", "sharedkeylite"):
                q = horizontal(finish)
                if first == "digest":
                    finish = digest_end(q)
                    start = q
                elif first in ("sharedkey", "sharedkeylite"):
                    r = q
                    if at(r) in ("'", '"') and at(r):
                        qch = at(r)
                        r += 1
                        while r < n and text[r] != qch and not text[r].isspace():
                            r += 1
                        if at(r) == qch:
                            r += 1
                    else:
                        while r < n and ident(text[r]):
                            r += 1
                    r = horizontal(r)
                    if at(r) == ":":
                        finish = credential(horizontal(r + 1))
                        start = q
                    else:
                        skip = True
                else:
                    finish = credential(q)
                    start = q
                if finish <= start or marker(start) != -1 or at(start) in ("{", "$"):
                    skip = True

        if not skip:
            if quote:
                add(start, finish)
            else:
                while finish > start and text[finish - 1] == ".":
                    finish -= 1
                value = text[start:finish]
                numeric = bool(value) and all(ch in "0123456789.-" for ch in value)
                boolean = value.lower() in ("true", "false")
                if key_quoted and operator == ":" and (numeric or boolean):
                    add(start, finish, "json")
                else:
                    add(start, finish)
        i = max(end, finish) if not skip else end

    i = 0
    while i < n:
        if text[i] not in _B64_ALPHABET:
            i += 1
            continue
        end = i + 1
        while end < n and text[end] in _B64_ALPHABET:
            end += 1
        starts_here = [i]
        for p in range(i, end - 1):
            if text[p] in "/=":
                starts_here.append(p + 1)
        for a in starts_here:
            b = a + 40
            if b > end:
                break
            if b < end and text[b] != "/":
                continue
            if a > 0 and ident(text[a - 1]) and text[a - 1] != "/":
                continue
            if b < n and ident(text[b]):
                continue
            value = text[a:b]
            upper = sum(1 for ch in value if "A" <= ch <= "Z")
            low = sum(1 for ch in value if "a" <= ch <= "z")
            digits = sum(1 for ch in value if "0" <= ch <= "9")
            if upper >= 2 and low >= 2 and digits >= 2 and not value.startswith("/"):
                add(a, b)
        i = end

    if include_email:
        for p in range(n):
            if text[p] != "@":
                continue
            a = p
            while a > 0 and text[a - 1].isascii() and (text[a - 1].isalnum() or text[a - 1] in "._%+-"):
                a -= 1
            b = p + 1
            dot = -1
            while b < n and text[b].isascii() and (text[b].isalnum() or text[b] in ".-"):
                if text[b] == ".":
                    dot = b
                b += 1
            while b > p + 1 and text[b - 1] in ".-":
                b -= 1
            if a < p and dot > p + 1 and b - dot - 1 >= 2:
                add(a, b, "email")

    json_depth: dict[int, int] = {}
    if any(entry[2] == "json" for entry in found):
        wanted = {starts[a] for a, b, kind in found if kind == "json" and a < b}
        inside = False
        p = 0
        while p < len(original):
            if p in wanted:
                json_depth[p] = 1 if inside else 0
            ch = original[p]
            if inside and ch == "\\":
                p += 2
                continue
            if ch == '"':
                inside = not inside
            p += 1
    mapped = [
        (starts[a], ends[b - 1], ("json_escaped" if kind == "json" and json_depth.get(starts[a], 0) else kind))
        for a, b, kind in found if a < b
    ]
    mapped.sort(key=lambda x: (x[0], -x[1]))
    merged: list[tuple[int, int, str]] = []
    for a, b, kind in mapped:
        if merged and a < merged[-1][1]:
            old_a, old_b, old_kind = merged[-1]
            merged_kind = old_kind
            if old_kind == "email" and kind != "email":
                merged_kind = kind
            if old_kind == "json" and kind != "json":
                merged_kind = kind
            merged[-1] = (old_a, max(old_b, b), merged_kind)
        else:
            merged.append((a, b, kind))
    return merged


def _credential_spans(original: str) -> list[tuple[int, int]]:
    return [(a, b) for a, b, _ in _credential_details(original)]

def _redact_credentials(text: str) -> str:
    out: list[str] = []
    at = 0
    for start, end, kind in _credential_details(text, include_email=True):
        out.append(text[at:start])
        if kind == "json":
            out.append('"[redacted]"')
        elif kind == "json_escaped":
            out.append('\\"[redacted]\\"')
        else:
            out.append("[redacted]")
        at = end
    out.append(text[at:])
    return "".join(out)


class GrokClient:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        self.settings = settings
        self._owns_http = http is None
        self.http = http or httpx.Client(base_url=settings.base_url, timeout=settings.timeout_s)

    def close(self) -> None:
        if self._owns_http:
            self.http.close()

    def _headers(self) -> dict[str, str]:
        key = self.settings.api_key.strip()
        if not key:
            raise GrokError(
                "XAI_API_KEY is not set. Add it to the environment or to photo-to-print/.env "
                "(see .env.example). The offline samples still run without a key."
            )
        return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def _redact(self, text: str) -> str:
        key = self.settings.api_key
        if key:
            text = text.replace(key, "[redacted]")
        return _redact_credentials(text)

    def _scrub_output(self, value: Any) -> Any:
        return redact_object(value, self._redact)

    def _redact_output(self, value: Any) -> Any:
        if not isinstance(value, (dict, list)):
            return self._redact(value) if isinstance(value, str) else value
        result: Any = {} if isinstance(value, dict) else []
        stack: list[tuple[Any, Any]] = [(value, result)]
        while stack:
            source, target = stack.pop()
            items = source.items() if isinstance(source, dict) else enumerate(source)
            for key, item in items:
                if isinstance(item, (dict, list)):
                    child: Any = {} if isinstance(item, dict) else []
                    stack.append((item, child))
                elif isinstance(item, str):
                    child = self._redact(item)
                else:
                    child = item
                if isinstance(target, dict):
                    target[self._redact(key) if isinstance(key, str) else key] = child
                else:
                    target.append(child)
        return result

    def _redact_request(self, body: dict[str, Any]) -> dict[str, Any]:
        return redact_object(body, self._redact, _preserve_images=True)

    def _post_json(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self.http.post(path, headers=self._headers(), json=self._redact_request(body))
        except httpx.HTTPError as exc:
            raise GrokError(self._redact(f"Could not reach the xAI API at {self.settings.base_url}: {exc}")) from exc
        if response.status_code >= 400:
            detail = self._redact(response.text)[:500]
            raise GrokError(f"xAI API {response.status_code} on {path}: {detail}")
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise GrokError("xAI API returned a response that was not JSON.") from exc
        if not isinstance(payload, dict):
            raise GrokError("xAI API returned a JSON value that was not an object.")
        return payload

    def _response_json(
        self,
        *,
        system: str,
        user_content: list[dict[str, Any]] | str,
        schema_name: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        payload = self._post_json(
            "responses",
            {
                "model": self.settings.vision_model,
                "store": False,
                "reasoning": {"effort": self.settings.reasoning_effort},
                "input": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_content},
                ],
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": schema_name,
                        "schema": schema,
                        "strict": True,
                    }
                },
            },
        )
        return self._scrub_output(parse_json_object(output_text(payload)))

    def vision_spec(self, images: list[bytes], notes: str) -> dict[str, Any]:
        if not images:
            raise GrokError("Add at least one photo.")
        content: list[dict[str, Any]] = []
        for image in images[:8]:
            image = ensure_api_image(image)
            content.append(
                {
                    "type": "input_image",
                    "image_url": data_url(image, sniff_mime(image)),
                    "detail": "high",
                }
            )
        note = notes.strip() or "No extra notes."
        content.append(
            {
                "type": "input_text",
                "text": (
                    "Measure the object in these photos. "
                    f"Notes from the person: {note}"
                ),
            }
        )
        return self._response_json(
            system=VISION_SYSTEM,
            user_content=content,
            schema_name="part_spec",
            schema=VISION_SCHEMA,
        )

    def cad_program(
        self,
        spec: dict[str, Any],
        images: list[bytes],
        previous_source: str | None,
        error: str | None,
    ) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        for image in images[:4]:
            image = ensure_api_image(image)
            content.append(
                {
                    "type": "input_image",
                    "image_url": data_url(image, sniff_mime(image)),
                    "detail": "high",
                }
            )
        text = (
            "Write parametric CAD for this confirmed spec. Every size comes from dimensions[].value_mm "
            "via params[name].\n"
            + json.dumps(spec, indent=2)
        )
        if error:
            text += (
                "\n\nThe previous script failed. Fix it. Do not repeat the same mistake.\n"
                f"Error:\n{self._redact(error or '')[:4000]}\n"
            )
            if previous_source:
                text += f"\nPrevious source:\n{self._redact(previous_source)[:8000]}\n"
        content.append({"type": "input_text", "text": text})
        program = self._response_json(
            system=CAD_SYSTEM,
            user_content=content,
            schema_name="cad_program",
            schema=CAD_SCHEMA,
        )
        program["source"] = strip_code_fence(str(program.get("source") or ""))
        if program.get("language") not in ("cadquery", "openscad"):
            raise GrokError("CAD response used an unknown language.")
        if not program["source"].strip():
            raise GrokError("CAD response did not include source.")
        return program

    def _image_bytes(self, payload: dict[str, Any]) -> bytes:
        data = payload.get("data") or []
        if not data or not isinstance(data[0], dict):
            raise GrokError("Image response did not include data.")
        item = data[0]
        encoded = item.get("b64_json")
        if encoded:
            try:
                return base64.b64decode(encoded)
            except (ValueError, TypeError) as exc:
                raise GrokError("Image response base64 was invalid.") from exc
        url = item.get("url")
        if not url:
            raise GrokError("Image response had neither b64_json nor url.")
        try:
            downloaded = self.http.get(url, timeout=self.settings.timeout_s)
            downloaded.raise_for_status()
        except httpx.HTTPError as exc:
            raise GrokError(self._redact(f"Could not download the generated image: {exc}")) from exc
        return downloaded.content

    def _edit_image(self, body: dict[str, Any]) -> bytes:
        optional = ("response_format", "quality", "resolution")
        payload = self._post_image("images/edits", body, optional)
        return self._image_bytes(payload)

    def _post_image(self, path: str, body: dict[str, Any], optional: tuple[str, ...]) -> dict[str, Any]:
        try:
            response = self.http.post(path, headers=self._headers(), json=self._redact_request(body))
        except httpx.HTTPError as exc:
            raise GrokError(self._redact(f"Could not reach the xAI image API: {exc}")) from exc
        if response.status_code == 400 and any(key in body for key in optional):
            slim = {key: value for key, value in body.items() if key not in optional}
            return self._post_json(path, slim)
        if response.status_code >= 400:
            detail = self._redact(response.text)[:500]
            raise GrokError(f"xAI API {response.status_code} on {path}: {detail}")
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise GrokError("xAI image API returned a response that was not JSON.") from exc
        if not isinstance(payload, dict):
            raise GrokError("xAI image API returned a JSON value that was not an object.")
        return payload

    def imagine_views(self, images: list[bytes], description: str) -> dict[str, bytes]:
        """Ask Grok Imagine for front, side, back, and three-quarter views on white."""
        if not images:
            raise GrokError("Add at least one photo.")
        sources = [ensure_api_image(image) for image in images[:5]]
        urls = [data_url(image, sniff_mime(image)) for image in sources]
        views: dict[str, bytes] = {}
        for view in VIEW_ORDER:
            prompt = imagine_prompt(view, description, len(urls))
            body: dict[str, Any] = {
                "model": self.settings.image_model,
                "prompt": prompt,
                "aspect_ratio": "1:1",
                "resolution": self.settings.image_resolution,
                "quality": self.settings.image_quality,
                "response_format": "b64_json",
            }
            if len(urls) == 1:
                body["image"] = {"type": "image_url", "url": urls[0]}
            else:
                body["images"] = [{"type": "image_url", "url": url} for url in urls]
            views[view] = self._edit_image(body)
        return views

def redact_object(value, _redact=None, _preserve_images=False):
    clean = _redact or _redact_credentials
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            new_key = clean(key) if isinstance(key, str) else key
            if isinstance(key, str) and _sensitive_key(key):
                result[new_key] = "[redacted]"
            elif (
                _preserve_images
                and key in ("image_url", "url")
                and isinstance(item, str)
                and _image_data(item)
            ):
                result[new_key] = item
            else:
                result[new_key] = redact_object(item, clean, _preserve_images)
        return result
    if isinstance(value, (list, tuple)):
        return [redact_object(item, clean, _preserve_images) for item in value]
    if isinstance(value, BaseException):
        return clean(str(value))
    return value


def _image_data(value: str) -> bool:
    prefix, sep, data = value.partition(",")
    return bool(sep) and prefix in (
        "data:image/png;base64", "data:image/jpeg;base64",
        "data:image/jpg;base64", "data:image/webp;base64",
    ) and set(data) <= set(_B64_ALPHABET)


class RedactingLogFilter(_logging.Filter):
    def filter(self, record: _logging.LogRecord) -> bool:
        message = record.msg
        args = record.args
        try:
            if isinstance(message, (dict, list, tuple)) or isinstance(message, BaseException):
                message = redact_object(message)
            if isinstance(args, dict):
                args = {key: redact_object(item) for key, item in args.items()}
            elif isinstance(args, tuple):
                args = tuple(redact_object(item) for item in args)
            rendered = str(message)
            if args:
                rendered = rendered % args
        except Exception:
            rendered = str(message) + " " + str(args)
        record.msg = _redact_credentials(rendered)
        record.args = ()
        if record.exc_info:
            record.exc_text = _logging.Formatter().formatException(record.exc_info)
            record.exc_info = None
        if record.exc_text:
            record.exc_text = _redact_credentials(record.exc_text)
        if record.stack_info:
            record.stack_info = _redact_credentials(record.stack_info)
        return True
