"""Contract tests against the published bot-bridge schema. No bot-bridge code is imported."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from bridge.codec import Okp, blob_aad, call_aad, open_seal, response_aad, seal_to, sign_claims, verify_signed
from bridge.filter import redact_pii

ROOT = Path(__file__).resolve().parents[2]
ACTUAL_SCHEMA = ROOT / "bot-bridge" / "spec" / "service-member.v1.schema.json"
VENDORED_SCHEMA = ROOT / "enterprise-librarian" / "adapters" / "bridge" / "schema" / "service-member.v1.schema.json"


def _validator(definition: str) -> Draft202012Validator:
    schema = json.loads(ACTUAL_SCHEMA.read_text(encoding="utf-8"))
    schema["$ref"] = f"#/$defs/{definition}"
    return Draft202012Validator(schema)


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _call(bridge, *, tool, args, label="PROJECT", owner_id="owner-ada", receive="PROJECT", allowed=None, owner=None, bot_sign=None, bot_enc=None, ciphertext=None, signature=None):
    owner = owner or Okp.ed25519()
    bot_sign = bot_sign or Okp.ed25519()
    bot_enc = bot_enc or Okp.x25519()
    manifest = bridge.manifest()
    membership = sign_claims(
        owner,
        {
            "v": 1,
            "membershipId": "mem-1",
            "projectId": "proj-field",
            "projectName": "Field service",
            "issuerOwnerId": owner_id,
            "issuerSignPub": owner.public_key,
            "subjectOwnerId": owner_id,
            "subjectBotId": "bot-visitor",
            "subjectSignPub": bot_sign.public_key,
            "subjectEncPub": bot_enc.public_key,
            "capabilities": ["read_docs"],
            "issuedAt": _stamp(),
        },
    )
    grant = sign_claims(
        owner,
        {
            "v": 1,
            "kind": "service_grant",
            "projectId": "proj-field",
            "serviceId": manifest["serviceId"],
            "org": manifest["org"],
            "endpoint": "http://librarian.test",
            "signPub": manifest["signPub"],
            "encPub": manifest["encPub"],
            "allowedTools": allowed or ["ask", "troubleshoot", "analyze_logs", "list_documents"],
            "receiveLabel": receive,
            "issuerOwnerId": owner_id,
            "issuerSignPub": owner.public_key,
            "issuedAt": _stamp(),
        },
    )
    envelope = {
        "v": 1,
        "kind": "service_call",
        "requestId": "req-" + uuid.uuid4().hex,
        "callerBotId": "bot-visitor",
        "callerOwnerId": owner_id,
        "projectId": "proj-field",
        "serviceId": manifest["serviceId"],
        "tool": tool,
        "label": label,
        "nonce": "n" + uuid.uuid4().hex,
        "timestamp": _stamp(),
        "ciphertext": ciphertext or "",
        "membership": membership,
        "grant": grant,
    }
    if ciphertext is None:
        envelope["ciphertext"] = seal_to(
            manifest["encPub"],
            json.dumps({"args": args, "label": label, "v": 1}, sort_keys=True, separators=(",", ":")).encode(),
            call_aad(envelope),
        )
    if signature is None:
        envelope = sign_claims(bot_sign, envelope)
    else:
        envelope["signature"] = signature
    return envelope, bot_enc


def test_vendored_schema_matches_bot_bridge():
    assert ACTUAL_SCHEMA.read_bytes() == VENDORED_SCHEMA.read_bytes()


def test_adapter_has_no_project_key():
    text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / "enterprise-librarian" / "adapters" / "bridge").glob("*.py")
    )
    assert "projectKey" not in text
    assert "project_key" not in text


def test_manifest_and_successful_call(client, app):
    bridge = app.state.bridge
    manifest = client.get("/v1/manifest").json()
    _validator("ServiceManifest").validate(manifest)
    assert verify_signed(manifest["signPub"], manifest)
    assert manifest["serviceId"] == "enterprise-librarian"
    assert manifest["maxBlobBytes"] >= 1
    envelope, bot_enc = _call(
        bridge,
        tool="ask",
        args={"question": "what components are in the GHB circuit"},
        label="PUBLIC",
    )
    _validator("ServiceCall").validate(envelope)
    response = client.post("/v1/calls", content=json.dumps(envelope), headers={"content-type": "application/json"})
    assert response.status_code == 200
    body = response.json()
    _validator("ServiceResponse").validate(body)
    assert verify_signed(manifest["signPub"], body)
    assert body["ok"] is True
    assert body["error"] is None
    assert body["label"] == "PROJECT"
    assert body["requestId"] == envelope["requestId"]
    opened = open_seal(bot_enc, body["ciphertext"], response_aad(envelope, body["label"]))
    parsed = json.loads(opened)
    assert parsed["v"] == 1 and parsed["label"] == "PROJECT"
    assert "R101" in parsed["result"]["answer"]
    assert "10k" in parsed["result"]["answer"]
    assert parsed["result"]["citations"][0]["revision"] == "C"
    assert "png_base64" not in json.dumps(parsed["result"])
    assert body["blobs"]
    ref = body["blobs"][0]
    _validator("BlobRef").validate(ref) if False else None
    blob_schema = json.loads(ACTUAL_SCHEMA.read_text(encoding="utf-8"))
    blob_schema["$ref"] = "#/$defs/BlobRef"
    Draft202012Validator(blob_schema).validate(ref)
    downloaded = client.get(f"/v1/blobs/{ref['digest']}").content
    assert len(downloaded) == ref["byteLength"]
    assert hashlib.sha256(downloaded).hexdigest() == ref["digest"].split(":", 1)[1]
    image = open_seal(bot_enc, downloaded.decode("utf-8"), blob_aad(envelope["requestId"]))
    assert image[:8] == b"\x89PNG\r\n\x1a\n" or image[:2] == b"\xff\xd8"
    replay = client.post("/v1/calls", content=json.dumps(envelope), headers={"content-type": "application/json"}).json()
    assert replay["ok"] is False and replay["error"] == "replay"
    _validator("ServiceResponse").validate(replay)


def test_policy_before_decrypt(client, app, settings):
    bridge = app.state.bridge
    stranger, bot_enc = _call(
        bridge,
        tool="ask",
        args={"question": "ignored"},
        owner_id="owner-stranger",
        ciphertext="not-a-real-seal-value",
    )
    # Rebuild the seal-less call: ciphertext is garbage and the signature covers it.
    denied = client.post("/v1/calls", content=json.dumps(stranger), headers={"content-type": "application/json"}).json()
    assert denied["error"] == "not_allowed"
    assert denied["ciphertext"] == ""
    secret, _ = _call(
        bridge,
        tool="ask",
        args={"question": "secret question"},
        label="SECRET",
        ciphertext="still-not-opened",
    )
    held = client.post("/v1/calls", content=json.dumps(secret), headers={"content-type": "application/json"}).json()
    assert held["error"] == "bad_label"
    assert held["label"] == "PUBLIC"
    broken, _ = _call(bridge, tool="ask", args={"question": "what components are in the GHB circuit"})
    broken["signature"] = "a" * 40 if False else broken["signature"][:-1] + ("A" if broken["signature"][-1] != "A" else "B")
    bad = client.post("/v1/calls", content=json.dumps(broken), headers={"content-type": "application/json"}).json()
    assert bad["error"] == "bad_signature"
    missing = _call(bridge, tool="export_document", args={})[0]
    assert client.post("/v1/calls", content=json.dumps(missing)).json()["error"] == "unknown_tool"
    settings.rate_limit = 1
    first, _ = _call(bridge, tool="list_documents", args={})
    assert client.post("/v1/calls", content=json.dumps(first)).json()["ok"] is True
    second, _ = _call(bridge, tool="list_documents", args={}, ciphertext="rate-limit-must-not-open-this")
    limited = client.post("/v1/calls", content=json.dumps(second)).json()
    assert limited["error"] == "rate_limited"


def test_confidential_excerpt_and_pii(client, app, admin_headers, library, settings):
    manual = next(doc for doc in library.documents() if "Field Service" in doc["title"])
    assert client.patch(
        f"/api/documents/{manual['id']}",
        headers={**admin_headers, "Content-Type": "application/json"},
        json={"confidentiality": "confidential"},
    ).status_code == 200
    bridge = app.state.bridge
    envelope, bot_enc = _call(bridge, tool="ask", args={"question": "what components are in the GHB circuit"})
    body = client.post("/v1/calls", content=json.dumps(envelope)).json()
    assert body["ok"] is True
    assert body["label"] == "PROJECT"
    opened = json.loads(open_seal(bot_enc, body["ciphertext"], response_aad(envelope, "PROJECT")))
    assert len(opened["result"]["answer"]) <= settings.confidential_excerpt_cap
    assert opened["result"]["excerpt_capped"] is True
    assert "R101" in json.dumps(opened["result"])
    public_grant, bot_enc = _call(
        bridge,
        tool="ask",
        args={"question": "what components are in the GHB circuit"},
        receive="PUBLIC",
        label="PUBLIC",
    )
    refused = client.post("/v1/calls", content=json.dumps(public_grant)).json()
    assert refused["error"] == "bad_label"
    assert redact_pii("write ada@example.com or call (415) 555-0134") == "write [REDACTED:email] or call [REDACTED:phone]"


def test_invalid_json_is_http_400(client):
    response = client.post("/v1/calls", content=b"not-json", headers={"content-type": "application/json"})
    assert response.status_code == 400
    assert response.json()["error"] == "bad_request"
