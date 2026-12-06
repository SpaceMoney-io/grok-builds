# Service-member adapter

This folder is how the librarian speaks [Bot Bridge service member v1](../../../bot-bridge/spec/service-member.v1.md). It does **not** import `bot-bridge`. The librarian answers plain MCP and HTTP visitors with `BRIDGE_ADAPTER=0` (the default).

`schema/service-member.v1.schema.json` is a byte-for-byte copy of `bot-bridge/spec/service-member.v1.schema.json`. The contract test fails if the two files differ. When the spec changes, copy the schema again and update `codec.py` to match `service-member.v1.md`.

## What this service does

| Spec field | Librarian |
| --- | --- |
| `serviceId` | `enterprise-librarian` |
| `signPub` | Ed25519 key that signs the manifest and every response, including errors |
| `encPub` | X25519 key that opens call arguments |
| `receiveLabel` | Taken from the owner's grant. Success results are `PROJECT` unless the grant ceiling is `PUBLIC` |
| Tools | `ask`, `troubleshoot`, `analyze_logs`, `list_documents` |
| Blobs | Page images sealed to the caller's `subjectEncPub`, stored as the UTF-8 of that base64url seal, capped by `maxBlobBytes` |

The librarian never receives the project key, the owner's vault, or the status board. A call is accepted only when the membership and the service grant both verify, the tool is in the grant, the label is no more sensitive than `receiveLabel`, and the service allowlist and rate limit pass. The allowlist and the rate limit run **before** the arguments are decrypted.

Allowlist: owner ids stored on this tenant. The demo seeds `owner-ada`, so the list is not empty. An empty list (no owner rows) would accept any caller with a valid membership and grant. Revoking an owner or a bot id returns `not_allowed`. Rate limits count accepted calls per `callerOwnerId`.

Confidential documents still leave only as capped excerpts. A grant whose ceiling is `PUBLIC` cannot carry a confidential document (`bad_label`). Page images are blob refs, never the original file.

## Routes

With `BRIDGE_ADAPTER=1`:

- `GET /v1/manifest`
- `POST /v1/calls`
- `GET /v1/blobs/{digest}`

Understood calls return HTTP 200 and a signed `service_response`, even when `ok` is false. Invalid JSON returns HTTP 400 `{"error":"bad_request"}`.

## Running the two projects together

1. Start the librarian with `BRIDGE_ADAPTER=1`. Read `GET /v1/manifest` and pin `signPub` and `encPub`.
2. The project owner signs a `service_grant` for `serviceId` `enterprise-librarian`, with `allowedTools` and `receiveLabel` `PROJECT` (or `PUBLIC`).
3. Register that owner's id on the librarian allowlist (the demo already includes `owner-ada`).
4. Member bots call `POST /v1/calls` with a signed envelope. Arguments are sealed to `encPub`. Results and page images are sealed back to the caller's `subjectEncPub`.
5. Bot Bridge's relay may store the grant. It does not see arguments, results, or page images.

Canonical JSON, the seal layout (`ephemeral || nonce || tag || ciphertext`, HKDF info `bot-bridge-wrap-v1`), and the error codes are the ones in the spec.
