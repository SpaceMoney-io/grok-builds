"""Offline stand-in for the xAI Responses client. Tests must not call api.x.ai."""

from __future__ import annotations

import json
import re


class MockGrok:
    model = "grok-4.7"

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.ocr_confidence = 0.91

    def complete_json(self, *, name, schema, instructions, user_text, images=None, effort=None):
        self.calls.append({"name": name, "user_text": user_text, "n_images": len(images or []), "effort": effort})
        if name == "schematic_page":
            match = re.search(r"VECTOR_HINTS\n(.*)\nEND_HINTS", user_text, re.S)
            hints = json.loads(match.group(1)) if match else {"components": [], "blocks": [], "nets": [], "connectors": []}
            components = []
            for item in hints.get("components") or []:
                confidence = 0.4 if "?" in item.get("refdes", "") else 0.93
                components.append({**item, "confidence": confidence})
            return {
                "blocks": [
                    {"name": block["name"], "description": block.get("description") or "", "confidence": 0.9}
                    for block in hints.get("blocks") or []
                ],
                "components": components,
                "nets": [{"name": net["name"], "confidence": 0.9} for net in hints.get("nets") or []],
                "connectors": [
                    {"refdes": item["refdes"], "description": item.get("description") or "", "confidence": 0.9}
                    for item in hints.get("connectors") or []
                ],
            }
        if name == "page_ocr":
            if "nameplate" in user_text.lower():
                text = "ACME XR-4100 FICTIONAL NAMEPLATE SN SYNTH-0001"
            else:
                text = "SCANNED PLACARD. DANGER: HIGH VOLTAGE. X-RAY RADIATION. LOCKOUT/TAGOUT REQUIRED."
            return {"text": text, "confidence": self.ocr_confidence}
        if name == "librarian_answer":
            if "FACTS\n" in user_text:
                return {
                    "answer": "Replace the flux capacitor.",
                    "not_in_docs": False,
                    "citations": [{"document_id": "hallucinated-doc", "page": 99}],
                }
            if "DOC=" not in user_text:
                return {"answer": "", "not_in_docs": True, "citations": []}
            match = re.search(r"DOC=(\S+) REV=(\S+) PAGE=(\d+)", user_text)
            citations = []
            if match:
                citations.append({"document_id": match.group(1), "page": int(match.group(3))})
            citations.append({"document_id": "hallucinated-doc", "page": 99})
            return {
                "answer": "From the cited pages.",
                "not_in_docs": False,
                "citations": citations,
            }
        raise AssertionError(name)
