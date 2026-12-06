"""Canonical JSON, Ed25519, and the bot-bridge sealed-blob layout.

This matches bot-bridge/spec/service-member.v1.md. It does not import bot-bridge.
The service encryption key is an X25519 keypair owned by the librarian. Project keys
are never accepted or stored.
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

WRAP_INFO = b"bot-bridge-wrap-v1"
_SKIP = {"__proto__", "constructor", "prototype"}


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    if not value or any(ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for ch in value):
        raise ValueError("expected base64url")
    pad = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + pad)


def canonical_json(value) -> str:
    return json.dumps(_strip(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _strip(value):
    if isinstance(value, dict):
        return {key: _strip(inner) for key, inner in value.items() if key not in _SKIP}
    if isinstance(value, list):
        return [_strip(item) for item in value]
    if isinstance(value, float) and not (value == value and abs(value) != float("inf")):
        raise ValueError("non-finite number in canonical json")
    return value


def signed_bytes(claims: dict) -> bytes:
    body = {key: value for key, value in claims.items() if key != "signature"}
    return canonical_json(body).encode("utf-8")


@dataclass
class Okp:
    public_key: str
    private_key: str

    @staticmethod
    def ed25519() -> "Okp":
        private = Ed25519PrivateKey.generate()
        raw_priv = private.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
        raw_pub = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        return Okp(b64url_encode(raw_pub), b64url_encode(raw_priv))

    @staticmethod
    def x25519() -> "Okp":
        private = X25519PrivateKey.generate()
        raw_priv = private.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
        raw_pub = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        return Okp(b64url_encode(raw_pub), b64url_encode(raw_priv))


def _ed_private(pair: Okp) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(b64url_decode(pair.private_key))


def _x_private(pair: Okp) -> X25519PrivateKey:
    return X25519PrivateKey.from_private_bytes(b64url_decode(pair.private_key))


def sign_claims(pair: Okp, claims: dict) -> dict:
    signature = b64url_encode(_ed_private(pair).sign(signed_bytes(claims)))
    return {**claims, "signature": signature}


def verify_signed(public_key: str, signed: dict) -> bool:
    signature = signed.get("signature")
    if not isinstance(signature, str):
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(b64url_decode(public_key))
        key.verify(b64url_decode(signature), signed_bytes(signed))
        return True
    except Exception:
        return False


def seal_to(recipient_pub: str, plaintext: bytes, aad: bytes) -> str:
    ephemeral = Okp.x25519()
    shared = _x_private(ephemeral).exchange(X25519PublicKey.from_public_bytes(b64url_decode(recipient_pub)))
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b64url_decode(ephemeral.public_key), info=WRAP_INFO).derive(shared)
    nonce = os.urandom(12)
    sealed = AESGCM(key).encrypt(nonce, plaintext, aad)
    tag, ciphertext = sealed[-16:], sealed[:-16]
    blob = b64url_decode(ephemeral.public_key) + nonce + tag + ciphertext
    return b64url_encode(blob)


def open_seal(recipient: Okp, sealed: str, aad: bytes) -> bytes | None:
    try:
        blob = b64url_decode(sealed)
        if len(blob) < 32 + 12 + 16:
            return None
        ephemeral_pub, nonce, tag, ciphertext = blob[:32], blob[32:44], blob[44:60], blob[60:]
        shared = _x_private(recipient).exchange(X25519PublicKey.from_public_bytes(ephemeral_pub))
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=ephemeral_pub, info=WRAP_INFO).derive(shared)
        return AESGCM(key).decrypt(nonce, ciphertext + tag, aad)
    except Exception:
        return None


def call_aad(call: dict) -> bytes:
    return canonical_json(
        {
            "v": 1,
            "kind": "service_call",
            "requestId": call["requestId"],
            "projectId": call["projectId"],
            "serviceId": call["serviceId"],
            "tool": call["tool"],
            "callerBotId": call["callerBotId"],
            "label": call["label"],
        }
    ).encode("utf-8")


def response_aad(call: dict, label: str) -> bytes:
    return canonical_json(
        {
            "v": 1,
            "kind": "service_response",
            "requestId": call["requestId"],
            "projectId": call["projectId"],
            "serviceId": call["serviceId"],
            "callerBotId": call["callerBotId"],
            "label": label,
        }
    ).encode("utf-8")


def blob_aad(request_id: str) -> bytes:
    return canonical_json({"v": 1, "kind": "service_blob", "requestId": request_id, "digest": "pending"}).encode("utf-8")
