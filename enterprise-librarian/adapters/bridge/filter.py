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
