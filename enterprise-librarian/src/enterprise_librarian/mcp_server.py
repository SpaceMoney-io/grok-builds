"""MCP (2024-11-05) visitor interface. Identity is the allowlisted bot id and owner id.

This server does not require the bot-bridge adapter. A visiting Grok bot can call the tools
over HTTP POST /mcp or over stdio with Content-Length framing.
"""

from __future__ import annotations

import json
from typing import Any

from enterprise_librarian.redaction import redact_object, redact_pii

PROTOCOL = "2024-11-05"

TOOLS = [
    {
        "name": "ask_librarian",
        "description": "Ask a technical question about the tenant's manuals. Returns an answer, citations (document, revision, page), safety warnings, and capped page images. Does not return whole documents.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["question", "caller_bot_id", "owner_id"],
            "properties": {
                "question": {"type": "string"},
                "caller_bot_id": {"type": "string"},
                "owner_id": {"type": "string"},
            },
        },
    },
    {
        "name": "troubleshoot_equipment",
        "description": "Given an error code or symptom, return ranked causes, diagnostic steps, parts, and schematic locations from the manuals.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["question", "caller_bot_id", "owner_id"],
            "properties": {
                "question": {"type": "string"},
                "caller_bot_id": {"type": "string"},
                "owner_id": {"type": "string"},
            },
        },
    },
    {
        "name": "analyze_datacenter_logs",
        "description": "Parse IPMI SEL, Redfish JSON, syslog/dmesg, SMART, or BMC sensor text and localize the likely failing component using the uploaded service guides.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["text", "caller_bot_id", "owner_id"],
            "properties": {
                "text": {"type": "string"},
                "caller_bot_id": {"type": "string"},
                "owner_id": {"type": "string"},
            },
        },
    },
    {
        "name": "list_library",
        "description": "List manual titles, revisions, and index status. Metadata only, not document text.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["caller_bot_id", "owner_id"],
            "properties": {
                "caller_bot_id": {"type": "string"},
                "owner_id": {"type": "string"},
            },
        },
    },
]


def handle_rpc(library, message: dict[str, Any], headers: dict[str, str] | None = None) -> dict | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
        return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request")
    method = message["method"]
    has_id = "id" in message and message["id"] is not None
    params = message.get("params") or {}
    if method == "notifications/initialized" or not has_id:
        return None
    if method == "initialize":
        return _result(message["id"], {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "enterprise-librarian", "version": "0.1.0"},
            "instructions": "Pass caller_bot_id and owner_id. Answers are excerpts with citations, not bulk exports. Sharing label for this space is PROJECT.",
        })
    if method == "ping":
        return _result(message["id"], {})
    if method == "tools/list":
        return _result(message["id"], {"tools": TOOLS})
    if method == "tools/call":
        return _result(message["id"], _call_tool(library, params, headers or {}))
    return _error(message["id"], -32601, f"Unknown method {method}")


def _call_tool(library, params: dict, headers: dict) -> dict:
    name = params.get("name")
    arguments = dict(params.get("arguments") or {})
    bot_id = arguments.get("caller_bot_id") or headers.get("x-bot-id")
    owner_id = arguments.get("owner_id") or headers.get("x-owner-id")
    try:
        actor = library.resolve_actor(bearer=None, member_id=None, bot_id=bot_id, owner_id=owner_id)
        if name == "ask_librarian":
            outcome = library.ask(actor, str(arguments.get("question") or ""))
        elif name == "troubleshoot_equipment":
            outcome = library.ask(actor, str(arguments.get("question") or ""))
        elif name == "analyze_datacenter_logs":
            outcome = library.analyze_logs(actor, str(arguments.get("text") or ""))
            outcome["sharing"] = "PROJECT"
            outcome = library._apply_caps(outcome)
            library._audit(actor, "datacenter", str(arguments.get("text") or "")[:500], outcome)
        elif name == "list_library":
            library.require(actor, "list")
            library.consume(actor)
            docs = library.documents()
            outcome = {"documents": docs, "sharing": "PROJECT", "answer": f"{len(docs)} documents."}
        else:
            return {"content": [{"type": "text", "text": redact_pii(f"Unknown tool {name}")}], "isError": True}
    except Exception as exc:
        message = redact_pii(str(getattr(exc, "message", str(exc))))
        return {"content": [{"type": "text", "text": message}], "isError": True}
    return {"content": _content(outcome), "isError": False}


def _content(outcome: dict) -> list[dict]:
    public = {key: value for key, value in outcome.items() if key != "images"}
    blocks = [{"type": "text", "text": json.dumps(redact_object(public), ensure_ascii=False)}]
    for image in outcome.get("images") or []:
        blocks.append(
            {
                "type": "image",
                "data": image["png_base64"],
                "mimeType": image.get("media_type") or "image/png",
            }
        )
    return blocks


def _result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": redact_pii(message)}}


def serve_stdio(library) -> None:
    import sys

    while True:
        headers = {}
        while True:
            line = sys.stdin.buffer.readline()
            if not line:
                return
            if line in (b"\r\n", b"\n"):
                break
            decoded = line.decode("utf-8")
            if ":" not in decoded:
                continue
            key, value = decoded.split(":", 1)
            headers[key.strip().lower()] = value.strip()
        length = int(headers.get("content-length") or "0")
        if length <= 0:
            continue
        body = json.loads(sys.stdin.buffer.read(length).decode("utf-8"))
        reply = handle_rpc(library, body)
        if reply is None:
            continue
        data = json.dumps(reply).encode("utf-8")
        sys.stdout.buffer.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data)
        sys.stdout.buffer.flush()
