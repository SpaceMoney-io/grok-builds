"""xAI Responses API client.

Docs checked December 2026 (docs.x.ai):
- Preferred endpoint is POST {base}/responses (Chat Completions is documented as legacy).
- Model id used here: grok-4.7, which accepts text and image input.
- Vision parts are input_image + input_text. Detail "high" for schematics.
- Structured output uses text.format json_schema.
- store is false so manual pages are not kept on xAI servers for the 30-day response store.
- reasoning.effort defaults to low. grok-4.7 cannot disable reasoning.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx

from enterprise_librarian.redaction import redact_object

RESPONSES_PATH = "/responses"
DEFAULT_MODEL = "grok-4.7"

SCHEMATIC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["blocks", "components", "nets", "connectors"],
    "properties": {
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "description", "confidence"],
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "confidence": {"type": "number"},
                },
            },
        },
        "components": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["refdes", "part_number", "value", "description", "block", "confidence"],
                "properties": {
                    "refdes": {"type": "string"},
                    "part_number": {"type": "string"},
                    "value": {"type": "string"},
                    "description": {"type": "string"},
                    "block": {"type": "string"},
                    "confidence": {"type": "number"},
                },
            },
        },
        "nets": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "confidence"],
                "properties": {
                    "name": {"type": "string"},
                    "confidence": {"type": "number"},
                },
            },
        },
        "connectors": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["refdes", "description", "confidence"],
                "properties": {
                    "refdes": {"type": "string"},
                    "description": {"type": "string"},
                    "confidence": {"type": "number"},
                },
            },
        },
    },
}

OCR_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["text", "confidence"],
    "properties": {
        "text": {"type": "string"},
        "confidence": {"type": "number"},
    },
}

ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answer", "not_in_docs", "citations"],
    "properties": {
        "answer": {"type": "string"},
        "not_in_docs": {"type": "boolean"},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["document_id", "page"],
                "properties": {
                    "document_id": {"type": "string"},
                    "page": {"type": "integer"},
                },
            },
        },
    },
}


def output_text(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in payload.get("output") or []:
        if item.get("type") != "message":
            continue
        for chunk in item.get("content") or []:
            if chunk.get("type") == "output_text" and chunk.get("text"):
                parts.append(chunk["text"])
    if parts:
        return "".join(parts)
    # Some SDK shapes flatten text onto the top level.
    if isinstance(payload.get("output_text"), str):
        return payload["output_text"]
    raise ValueError("xAI response did not include output_text")


class GrokClient:
    """Thin Responses API wrapper. Pass an httpx transport in tests; do not point tests at api.x.ai."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.x.ai/v1",
        model: str = DEFAULT_MODEL,
        effort: str = "low",
        timeout: float = 180.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("XAI_API_KEY is empty")
        self.model = model
        self.effort = effort
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
            headers={"Authorization": f"Bearer {api_key}"},
        )

    def close(self) -> None:
        self._http.close()

    def complete_json(
        self,
        *,
        name: str,
        schema: dict[str, Any],
        instructions: str,
        user_text: str,
        images: list[bytes] | None = None,
        effort: str | None = None,
    ) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        for image in images or []:
            encoded = base64.b64encode(image).decode("ascii")
            content.append(
                {
                    "type": "input_image",
                    "image_url": f"data:image/png;base64,{encoded}",
                    "detail": "high",
                }
            )
        content.append({"type": "input_text", "text": user_text})
        body = redact_object({
            "model": self.model,
            "store": False,
            "reasoning": {"effort": effort or self.effort},
            "input": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": content},
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": name,
                    "strict": True,
                    "schema": schema,
                }
            },
        }, _preserve_images=True)
        response = self._http.post(RESPONSES_PATH, json=body)
        response.raise_for_status()
        text = output_text(response.json())
        return json.loads(text)
