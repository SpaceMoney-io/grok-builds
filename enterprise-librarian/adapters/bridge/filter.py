"""Result filter used before a service response is sealed.

Same redaction tokens as the bridge egress filter: emails, phone numbers, street
addresses, account numbers, SSNs, API keys, and card numbers become
[REDACTED:<type>]. A deny-topic hit refuses the result. This module does not
import bot-bridge.
"""

from __future__ import annotations

import re

PII = [
    ("api_key", re.compile(
        r"\b(?:(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9-]{16,}|ghp_[A-Za-z0-9]{20,}|"
        r"github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|"
        r"AIza[0-9A-Za-z\-_]{30,}|(?:api[_-]?key|secret|token)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{12,})\b",
        re.I,
    ), None),
    ("email", re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I), None),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), None),
    ("card", re.compile(r"\b(?:\d[ -]?){13,19}\b"), "luhn"),
    ("account", re.compile(r"\b(?:account|acct|routing|iban)(?:\s+number)?\s*[#:=-]?\s*[0-9][0-9 -]{4,30}[0-9]\b", re.I), None),
    ("phone", re.compile(r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\d)"), None),
    ("address", re.compile(
        r"\b\d{1,6}\s+(?:[A-Z0-9][A-Za-z0-9.'-]*\s+){1,5}"
        r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|Place|Pl|Terrace|Ter)\b\.?",
        re.I,
    ), None),
]


def _luhn(digits: str) -> bool:
    total = 0
    alternate = False
    for char in reversed(digits):
        if not char.isdigit():
            return False
        number = ord(char) - 48
        if alternate:
            number *= 2
            if number > 9:
                number -= 9
        total += number
        alternate = not alternate
    return total % 10 == 0 and total > 0


def _credential_spans(text: str) -> list[tuple[int, int]]:
    size = len(text)

    def matches(at: int, word: str) -> bool:
        if at + len(word) > size:
            return False
        part = text[at:at + len(word)]
        return part == word or (part.isascii() and part.lower() == word)

    def digit(at: int) -> bool:
        return at < size and "0" <= text[at] <= "9"

    def escaped_space(at: int) -> int:
        if at + 1 < size and text[at] == "\\" and text[at + 1] in "nrt":
            return 2
        return 0

    def token_end(at: int) -> int:
        while at < size:
            char = text[at]
            if char.isspace() or char == '"':
                break
            if char == "\\":
                following = at
                while following < size and text[following] == "\\":
                    following += 1
                if following < size and (text[following] == '"' or text[following] in "nrt"):
                    break
                at = following
                continue
            at += 1
        return at

    def boundary(at: int) -> bool:
        if at >= size:
            return True
        char = text[at]
        if char.isspace() or char == '"':
            return True
        if char == "\\":
            following = at
            while following < size and text[following] == "\\":
                following += 1
            return following < size and (text[following] == '"' or text[following] in "nrt")
        return False

    def skip_space(at: int) -> int:
        while at < size:
            if text[at].isspace():
                at += 1
            elif escaped_space(at):
                at += 2
            else:
                break
        return at

    def marker_end(at: int) -> int:
        if matches(at, "[redacted]"):
            return at + len("[redacted]")
        if matches(at, "[redacted:"):
            cursor = at + len("[redacted:")
            for kind in ("api_key", "email", "phone", "address", "account", "ssn", "card"):
                if matches(cursor, kind + "]"):
                    return cursor + len(kind) + 1
        return -1

    spans: list[tuple[int, int]] = []
    i = 0
    while i < size:
        char = text[i]
        lower = char.lower() if char.isascii() else char
        if lower == "d" and (matches(i, "discord.com") or matches(i, "discordapp.com")):
            cursor = i + (len("discord.com") if matches(i, "discord.com") else len("discordapp.com"))
            if matches(cursor, "/api/"):
                cursor += len("/api/")
                valid = True
                if matches(cursor, "v") and digit(cursor + 1):
                    cursor += 2
                    while digit(cursor):
                        cursor += 1
                    if cursor < size and text[cursor] == "/":
                        cursor += 1
                    else:
                        valid = False
                if valid and matches(cursor, "webhooks/"):
                    start = cursor + len("webhooks/")
                    cursor = start
                    while digit(cursor):
                        cursor += 1
                    if cursor > start and cursor < size and text[cursor] == "/":
                        cursor += 1
                        token = cursor
                        while cursor < size:
                            c = text[cursor]
                            if ("a" <= c <= "z") or ("A" <= c <= "Z") or ("0" <= c <= "9") or c in "_-":
                                cursor += 1
                            else:
                                break
                        if cursor > token:
                            spans.append((start, cursor))
                            i = cursor
                            continue
                    if cursor > i:
                        i = cursor
                        continue
        if lower == "s":
            scheme = 0
            if matches(i, "sharedkeylite"):
                scheme = len("sharedkeylite")
            elif matches(i, "sharedkey"):
                scheme = len("sharedkey")
            if scheme:
                start = skip_space(i + scheme)
                if start > i + scheme:
                    cursor = start
                    while cursor < size:
                        c = text[cursor]
                        if ("a" <= c <= "z") or ("A" <= c <= "Z") or ("0" <= c <= "9") or c in "_-":
                            cursor += 1
                        else:
                            break
                    end = -1
                    if cursor > start and cursor < size and text[cursor] == ":":
                        signature = token_end(cursor + 1)
                        if signature > cursor + 1:
                            end = signature
                    elif marker_end(start) != -1:
                        cursor = marker_end(start)
                        while cursor < size and text[cursor] == "]":
                            cursor += 1
                        following = skip_space(cursor)
                        if following > cursor and not boundary(following):
                            end = token_end(following)
                    if end != -1:
                        spans.append((start, end))
                        i = end
                        continue
        if lower == "b":
            scheme = 0
            if matches(i, "bearer"):
                scheme = len("bearer")
            elif matches(i, "basic"):
                scheme = len("basic")
            if scheme:
                start = skip_space(i + scheme)
                if not boundary(start):
                    end = token_end(start)
                    cursor = start
                    while True:
                        marked = marker_end(cursor)
                        if marked == -1:
                            break
                        while marked < end and text[marked] == "]":
                            marked += 1
                        if marked < end:
                            break
                        following = skip_space(end)
                        if boundary(following):
                            break
                        cursor = following
                        end = token_end(following)
                    spans.append((i, end))
                    i = end
                    continue
        i += 1
    return spans


def _protect_credentials(spans: list, credentials: list[tuple[int, int]]) -> list:
    if not credentials:
        return spans
    tagged = [(start, end, kind, False) for start, end, kind in spans]
    tagged.extend((start, end, "api_key", True) for start, end in credentials)
    tagged.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    result = []
    cluster = []
    cluster_end = -1

    def flush() -> None:
        if any(item[3] for item in cluster):
            result.append((cluster[0][0], cluster_end, "api_key"))
        else:
            result.extend((start, end, kind) for start, end, kind, _ in cluster)

    for item in tagged:
        if cluster and item[0] >= cluster_end:
            flush()
            cluster = []
        cluster_end = item[1] if not cluster else max(cluster_end, item[1])
        cluster.append(item)
    if cluster:
        flush()
    return result


def redact_pii(text: str) -> str:
    spans = []
    for kind, pattern, validate in PII:
        for match in pattern.finditer(text):
            raw = match.group(0)
            if validate == "luhn":
                digits = re.sub(r"\D", "", raw)
                if not (13 <= len(digits) <= 19 and _luhn(digits)):
                    continue
            spans.append((match.start(), match.end(), kind))
    spans = _protect_credentials(spans, _credential_spans(text))
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    chosen = []
    cursor = 0
    for start, end, kind in spans:
        if start < cursor:
            continue
        chosen.append((start, end, kind))
        cursor = end
    out = []
    at = 0
    for start, end, kind in chosen:
        out.append(text[at:start])
        out.append(f"[REDACTED:{kind}]")
        at = end
    out.append(text[at:])
    return "".join(out)


def deny_topics(body: str, topics: list[str]) -> list[str]:
    lowered = body.lower()
    return [topic for topic in topics if len(topic) >= 3 and topic.lower() in lowered]
