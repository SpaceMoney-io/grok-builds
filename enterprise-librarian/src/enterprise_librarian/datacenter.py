"""Parse field logs and rank the component the uploaded service guide points at."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

SEL_LINE = re.compile(
    r"^\s*\d+\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\s*$"
)
BMC_LINE = re.compile(
    r"^\s*([A-Za-z0-9_#.-]+)\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*([A-Za-z]+)\s*$"
)
SMART_LINE = re.compile(
    r"^\s*\d+\s+([A-Za-z0-9_]+)\s+\S+\s+\d+\s+\d+\s+\d+\s+\S+\s+\S+\s+\S+\s+(\d+)\s*$"
)
BAD_SENSOR = {"nr", "cr", "nc", "unr", "ucr", "lnr", "lcr", "lc", "uc"}


@dataclass
class LogEvent:
    source: str
    text: str
    severity: str = "warning"


@dataclass
class Hypothesis:
    component: str
    component_type: str
    score: float
    location: str
    evidence: list[str] = field(default_factory=list)
    map_pages: list[int] = field(default_factory=list)


def parse_logs(text: str) -> list[LogEvent]:
    events: list[LogEvent] = []
    stripped = text.strip()
    if not stripped:
        return events
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            payload = None
        if payload is not None:
            events.extend(_redfish(payload))
            if events:
                return events
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("===") or raw.startswith("ID#") or raw.startswith("Device Model") or raw.startswith("Serial"):
            continue
        sel = SEL_LINE.match(raw)
        if sel:
            sensor = sel.group(3).strip()
            message = sel.group(4).strip()
            events.append(LogEvent("ipmi_sel", f"{sensor} | {message} | {raw}", "critical" if "uncorrect" in message.lower() or "fail" in message.lower() else "warning"))
            continue
        smart = SMART_LINE.match(raw)
        if smart:
            name, raw_value = smart.group(1), int(smart.group(2))
            if raw_value > 0 and any(key in name for key in ("Reallocated", "Pending", "Offline")):
                events.append(LogEvent("smart", f"{name} raw {raw_value}", "warning"))
            continue
        bmc = BMC_LINE.match(raw)
        if bmc:
            name, value, _unit, status = (bmc.group(i).strip() for i in range(1, 5))
            if status.lower() in BAD_SENSOR or (value in {"0", "0.00", "failure"} and status.lower() != "ok"):
                events.append(LogEvent("bmc", f"{name} | {value} | {status} | {raw}", "critical" if status.lower() in {"nr", "cr"} else "warning"))
            continue
        if any(token in raw for token in ("EDAC", "dmesg", "kernel:", "ipmid")):
            severity = "critical" if "UE" in raw or "uncorrect" in raw.lower() else "warning"
            events.append(LogEvent("syslog", raw, severity))
    return events


def _redfish(payload) -> list[LogEvent]:
    events: list[LogEvent] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if "Message" in node or "MessageId" in node:
                message = str(node.get("Message") or "")
                message_id = str(node.get("MessageId") or "")
                severity = str(node.get("Severity") or "Warning")
                events.append(LogEvent("redfish", f"{message_id} {message}".strip(), severity.lower()))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    return events


def component_type(name: str) -> str:
    upper = name.upper()
    if upper.startswith("DIMM"):
        return "DIMM"
    if upper.startswith("PSU"):
        return "PSU"
    if upper.startswith("FAN"):
        return "fan"
    if upper.startswith("CPU"):
        return "CPU"
    if upper.startswith("NIC"):
        return "NIC"
    if upper.startswith("DRIVE"):
        return "drive bay"
    return "component"


def rank_hypotheses(events: list[LogEvent], sensor_rows: list[dict]) -> list[Hypothesis]:
    """Join log text to the service guide's sensor map. Score is corroborating events."""
    if not events or not sensor_rows:
        return []
    ranked: dict[str, Hypothesis] = {}
    for event in events:
        haystack = event.text.lower()
        matched = []
        for row in sensor_rows:
            token = row["log_token"].lower()
            if token and token in haystack:
                matched.append(row)
        # Prefer the longest token so "Memory #0xa1" wins over a shorter fragment.
        matched.sort(key=lambda row: len(row["log_token"]), reverse=True)
        seen_components = set()
        for row in matched:
            if row["component"] in seen_components:
                continue
            seen_components.add(row["component"])
            item = ranked.get(row["component"])
            if item is None:
                item = Hypothesis(
                    component=row["component"],
                    component_type=component_type(row["component"]),
                    score=0.0,
                    location=row["location"],
                )
                ranked[row["component"]] = item
            item.score += 1.0
            if "critical" in event.severity:
                item.score += 0.25
            evidence = f"{event.source}: {event.text}"
            if evidence not in item.evidence:
                item.evidence.append(evidence)
            if row["page_number"] not in item.map_pages:
                item.map_pages.append(row["page_number"])
    ordered = sorted(ranked.values(), key=lambda item: (-item.score, item.component))
    return ordered
