"""Optional Bot Bridge service-member endpoint.

Off unless BRIDGE_ADAPTER=1. Implements bot-bridge/spec/service-member.v1.md:
manifest, signed calls, sealed arguments, sealed results, and content-addressed
blobs. The librarian never receives a project key.
"""

from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from PIL import Image

from bridge.codec import (
    Okp,
    blob_aad,
    call_aad,
    canonical_json,
    open_seal,
    response_aad,
    seal_to,
    sign_claims,
    verify_signed,
)
from bridge.filter import deny_topics, redact_pii

SCHEMA_PATH = Path(__file__).resolve().parent / "schema" / "service-member.v1.schema.json"
CLOCK_SKEW_S = 5 * 60
PAYLOAD_LIMIT = 20_000
LABEL_RANK = {"SECRET": 0, "PRIVATE": 1, "PROJECT": 2, "PUBLIC": 3}

TOOLS = [
    {
        "name": "ask",
        "description": "Ask the enterprise librarian. The answer cites document, revision, and page. Page images are sealed blob refs, not the original file.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["question"],
            "properties": {"question": {"type": "string", "minLength": 1}},
        },
    },
    {
        "name": "troubleshoot",
        "description": "Rank likely causes, diagnostic steps, and schematic locations for an error code or symptom.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["question"],
            "properties": {"question": {"type": "string", "minLength": 1}},
        },
    },
    {
        "name": "analyze_logs",
        "description": "Correlate IPMI SEL, Redfish, syslog, SMART, or BMC text with the tenant service guides.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["text"],
            "properties": {"text": {"type": "string", "minLength": 1}},
        },
    },
    {
        "name": "list_documents",
        "description": "List titles, revisions, and index status. Document bodies are not included.",
        "inputSchema": {"type": "object", "additionalProperties": False, "properties": {}},
    },
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _fresh(timestamp: str) -> bool:
    if not isinstance(timestamp, str):
        return False
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        return False
    delta = abs((datetime.now(timezone.utc) - parsed).total_seconds())
    return delta <= CLOCK_SKEW_S


def _label_ok(label: str, receive: str) -> bool:
    ceiling = LABEL_RANK["PUBLIC"] if receive == "PUBLIC" else LABEL_RANK["PROJECT"]
    return LABEL_RANK.get(label, -1) >= ceiling


class BridgeAdapter:
    def __init__(self, *, library, org: str, deny_topics_list: list[str] | None = None) -> None:
        self.library = library
        self.org = org
        self.deny = list(deny_topics_list or [])
        self.max_blob_bytes = library.settings.blob_max_bytes
        self.sign = Okp.ed25519()
        self.enc = Okp.x25519()
        stored = library.settings.data_dir / "bridge_keys.json"
        if stored.exists():
            saved = json.loads(stored.read_text(encoding="utf-8"))
            self.sign = Okp(saved["signPub"], saved["signPriv"])
            self.enc = Okp(saved["encPub"], saved["encPriv"])
        else:
            stored.write_text(
                json.dumps(
                    {
                        "signPub": self.sign.public_key,
                        "signPriv": self.sign.private_key,
                        "encPub": self.enc.public_key,
                        "encPriv": self.enc.private_key,
                    }
                ),
                encoding="utf-8",
            )
            stored.chmod(0o600)
        self.service_id = "enterprise-librarian"
        self.manifest_body = sign_claims(
            self.sign,
            {
                "v": 1,
                "serviceId": self.service_id,
                "org": self.org,
                "signPub": self.sign.public_key,
                "encPub": self.enc.public_key,
                "tools": TOOLS,
                "maxBlobBytes": self.max_blob_bytes,
            },
        )
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self._validators = {}
        for name in ("ServiceManifest", "ServiceCall", "ServiceResponse", "ServiceGrant"):
            document = dict(schema)
            document["$ref"] = f"#/$defs/{name}"
            self._validators[name] = Draft202012Validator(document)

    def manifest(self) -> dict:
        return self.manifest_body

    def handle(self, payload) -> dict:
        if not isinstance(payload, dict) or payload.get("v") != 1 or payload.get("kind") != "service_call":
            return self._fail({}, "bad_request")
        try:
            self._validators["ServiceCall"].validate(payload)
        except ValidationError:
            return self._fail(payload, "bad_request")
        call = payload
        if call["serviceId"] != self.service_id:
            return self._fail(call, "bad_request")
        membership = call["membership"]
        if not isinstance(membership, dict) or not verify_signed(str(membership.get("subjectSignPub") or ""), call):
            return self._fail(call, "bad_signature")
        if not _fresh(call["timestamp"]) or len(call["nonce"]) < 16:
            return self._fail(call, "bad_request")
        if self.library.bridge_replayed(call["requestId"], call["nonce"]):
            return self._fail(call, "replay")
        if not self._membership_ok(call):
            return self._fail(call, "forbidden")
        if not self._grant_ok(call):
            return self._fail(call, "forbidden")
        tool_names = [tool["name"] for tool in TOOLS]
        if call["tool"] not in tool_names:
            return self._fail(call, "unknown_tool")
        if call["tool"] not in call["grant"]["allowedTools"]:
            return self._fail(call, "forbidden")
        if not _label_ok(call["label"], call["grant"]["receiveLabel"]):
            return self._fail(call, "bad_label")
        # Allowlist and rate limit run before the seal is opened.
        if self.library.bridge_access(call["callerOwnerId"], call["callerBotId"]):
            return self._fail(call, "not_allowed")
        if self.library.bridge_rate_limited(call["callerOwnerId"]):
            return self._fail(call, "rate_limited")
        opened = open_seal(self.enc, call["ciphertext"], call_aad(call))
        if opened is None:
            return self._fail(call, "bad_signature")
        if len(opened) > PAYLOAD_LIMIT:
            return self._fail(call, "payload_too_large")
        try:
            plaintext = json.loads(opened.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._fail(call, "bad_request")
        if not isinstance(plaintext, dict) or plaintext.get("v") != 1 or not isinstance(plaintext.get("args"), dict):
            return self._fail(call, "bad_request")
        if plaintext.get("label") != call["label"]:
            return self._fail(call, "bad_request")
        args = plaintext["args"]
        schema = next(tool["inputSchema"] for tool in TOOLS if tool["name"] == call["tool"])
        try:
            Draft202012Validator(schema).validate(args)
        except ValidationError:
            return self._fail(call, "bad_request")
        self.library.bridge_accept(call["requestId"], call["nonce"], call["callerOwnerId"])
        try:
            dispatched = self.library.dispatch_bridge(
                call["tool"], args, call["callerBotId"], call["callerOwnerId"], call["label"]
            )
        except Exception:
            return self._fail(call, "unavailable")
        return self._success(call, dispatched)

    def _success(self, call: dict, dispatched: dict) -> dict:
        receive = call["grant"]["receiveLabel"]
        label = "PUBLIC" if receive == "PUBLIC" else "PROJECT"
        if dispatched.get("confidential") and receive == "PUBLIC":
            return self._fail(call, "bad_label")
        result = dispatched["result"]
        encoded = canonical_json(result)
        if deny_topics(encoded, self.deny):
            return self._fail(call, "bad_label")
        redacted = redact_pii(encoded)
        try:
            result = json.loads(redacted)
        except json.JSONDecodeError:
            return self._fail(call, "unavailable")
        blobs = []
        for file in dispatched.get("files") or []:
            payload, media = _fit(file["bytes"], file.get("media_type") or "image/png", self.max_blob_bytes)
            sealed = seal_to(call["membership"]["subjectEncPub"], payload, blob_aad(call["requestId"]))
            stored = sealed.encode("utf-8")
            if len(stored) > self.max_blob_bytes:
                return self._fail(call, "blob_too_large")
            digest = "sha256:" + hashlib.sha256(stored).hexdigest()
            path = self.library.blob_dir / digest.split(":", 1)[1]
            path.write_bytes(stored)
            blobs.append({"digest": digest, "mediaType": media, "byteLength": len(stored)})
        ciphertext = seal_to(
            call["membership"]["subjectEncPub"],
            canonical_json({"v": 1, "label": label, "result": result}).encode("utf-8"),
            response_aad(call, label),
        )
        return sign_claims(
            self.sign,
            {
                "v": 1,
                "kind": "service_response",
                "requestId": call["requestId"],
                "serviceId": self.service_id,
                "projectId": call["projectId"],
                "callerBotId": call["callerBotId"],
                "label": label,
                "nonce": "b" + __import__("secrets").token_urlsafe(16),
                "timestamp": _now(),
                "ok": True,
                "error": None,
                "ciphertext": ciphertext,
                "blobs": blobs,
            },
        )

    def read_blob(self, digest: str) -> bytes | None:
        hex_digest = digest.removeprefix("sha256:")
        if len(hex_digest) != 64 or any(ch not in "0123456789abcdef" for ch in hex_digest):
            return None
        path = self.library.blob_dir / hex_digest
        if not path.exists():
            return None
        return path.read_bytes()

    def _fail(self, call: dict, code: str) -> dict:
        return sign_claims(
            self.sign,
            {
                "v": 1,
                "kind": "service_response",
                "requestId": str(call.get("requestId") or "unknown"),
                "serviceId": self.service_id,
                "projectId": str(call.get("projectId") or "unknown"),
                "callerBotId": str(call.get("callerBotId") or "unknown"),
                "label": "PUBLIC",
                "nonce": "b" + __import__("secrets").token_urlsafe(16),
                "timestamp": _now(),
                "ok": False,
                "error": code,
                "ciphertext": "",
                "blobs": [],
            },
        )

    def _membership_ok(self, call: dict) -> bool:
        membership = call["membership"]
        needed = (
            "subjectBotId",
            "subjectOwnerId",
            "subjectSignPub",
            "subjectEncPub",
            "projectId",
            "issuerSignPub",
            "signature",
        )
        if any(not isinstance(membership.get(key), str) or not membership.get(key) for key in needed):
            return False
        if membership["subjectBotId"] != call["callerBotId"]:
            return False
        if membership["subjectOwnerId"] != call["callerOwnerId"]:
            return False
        if membership["projectId"] != call["projectId"]:
            return False
        return verify_signed(membership["issuerSignPub"], membership)

    def _grant_ok(self, call: dict) -> bool:
        grant = call["grant"]
        membership = call["membership"]
        if not verify_signed(grant["issuerSignPub"], grant):
            return False
        return (
            grant["issuerSignPub"] == membership["issuerSignPub"]
            and grant["projectId"] == call["projectId"]
            and grant["serviceId"] == call["serviceId"]
            and grant["signPub"] == self.sign.public_key
            and grant["encPub"] == self.enc.public_key
            and grant["kind"] == "service_grant"
        )


def _fit(data: bytes, media: str, limit: int) -> tuple[bytes, str]:
    from enterprise_librarian.extract import fit_image_bytes

    # Leave room for the base64url seal overhead (ephemeral, nonce, tag, expansion).
    budget = max(1024, limit // 2)
    if len(data) <= budget and media.startswith("image/"):
        return data, media
    if not media.startswith("image/"):
        return data[:budget], media
    image = Image.open(io.BytesIO(data))
    fitted, fitted_media = fit_image_bytes(image, budget)
    return fitted, fitted_media
