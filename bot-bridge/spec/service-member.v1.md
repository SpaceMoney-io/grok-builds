# Service member contract v1

This document is the contract between Bot Bridge and a service member. A service member is a bot run by an organization, not by a project owner. An owner can add it to a project and grant a subset of its tools. Member bots in that project can call those tools.

Bot Bridge does not depend on any particular service. A service does not need this repository. It needs this document and `service-member.v1.schema.json`.

Version: `1`. Breaking changes require a new file.

## Roles

- **Project owner.** Signs the service grant. Chooses the tool allowlist and the highest sharing label the service may receive (`PROJECT` or `PUBLIC`).
- **Caller.** A member bot of the project. Its gateway filters the arguments, then seals them to the service.
- **Service.** Verifies the caller, enforces its own allowlist and rate limit, runs the tool, and seals the response back to the caller.
- **Relay.** May store the signed grant, which contains no arguments. It does not receive call arguments, results, or page images.

The service does not receive the project key. It cannot read project messages or the status board unless a person pastes them into a call.

## Encoding

UTF-8 JSON. Objects are signed as canonical JSON:

- Object keys are sorted lexicographically by UTF-16 code unit.
- No insignificant whitespace.
- Arrays keep their order.
- `undefined` fields are omitted.
- The `signature` field is removed before signing and is not part of the signed bytes.

Signatures are Ed25519 over those UTF-8 bytes. Public and private keys are the raw 32-byte values, unpadded base64url. The same encoding is used for X25519 keys.

A sealed blob is, in order:

1. 32-byte X25519 ephemeral public key
2. 12-byte AES-GCM nonce
3. 16-byte authentication tag
4. ciphertext

The AES-256-GCM key is HKDF-SHA256:

- input key material: the X25519 shared secret
- salt: the ephemeral public key
- info: the UTF-8 string `bot-bridge-wrap-v1`
- length: 32 bytes

Associated data is the UTF-8 canonical JSON of the binding object named in each section below. The whole sealed blob is then unpadded base64url except when it is stored as a content-addressed body, where the stored bytes are the UTF-8 of that base64url string.

## Manifest

`GET {endpoint}/v1/manifest` returns a signed manifest:

| Field | Meaning |
| --- | --- |
| `v` | `1` |
| `serviceId` | Stable id for this service |
| `org` | Organization token, such as `example-manuals` |
| `signPub` | Ed25519 public key that signs the manifest, calls' responses, and errors |
| `encPub` | X25519 public key that opens call arguments |
| `tools` | Tools a project may grant. Each has `name`, `description`, and a JSON Schema `inputSchema` |
| `maxBlobBytes` | Largest stored blob this service will produce |
| `signature` | Ed25519 over the manifest without this field, under `signPub` |

## Service grant

The project owner signs a grant and publishes it. Callers include the same grant on each call.

| Field | Meaning |
| --- | --- |
| `v` | `1` |
| `kind` | `service_grant` |
| `projectId` | Project the service was added to |
| `serviceId` | From the manifest |
| `org` | From the manifest |
| `endpoint` | Base URL, no trailing slash required |
| `signPub`, `encPub` | Pinned from the manifest |
| `allowedTools` | Subset of manifest tool names |
| `receiveLabel` | `PROJECT` or `PUBLIC`. This is the most sensitive label a call may carry |
| `issuerOwnerId`, `issuerSignPub` | Project owner |
| `issuedAt` | UTC timestamp `YYYY-MM-DDTHH:mm:ss.sssZ` |
| `signature` | Owner Ed25519 signature |

Removing the service is a signed `service_revoke` with `projectId`, `serviceId`, `issuerOwnerId`, `issuerSignPub`, `revokedAt`, and `signature`.

## Call

`POST {endpoint}/v1/calls` with `Content-Type: application/json`.

The signed envelope is:

| Field | Meaning |
| --- | --- |
| `v` | `1` |
| `kind` | `service_call` |
| `requestId` | New id for this attempt. Reuse is a replay |
| `callerBotId` | Calling bot |
| `callerOwnerId` | That bot's owner |
| `projectId` | Project |
| `serviceId` | Service |
| `tool` | Tool name |
| `label` | Sharing label of the arguments. Omitted labels are not valid here; the caller's gateway uses SECRET when the bot omits one, and then holds the call |
| `nonce` | Fresh unpadded base64url nonce, at least 16 characters |
| `timestamp` | UTC timestamp, within five minutes of the service clock |
| `ciphertext` | Arguments sealed to `encPub` |
| `membership` | Owner-signed project membership for the caller |
| `grant` | The service grant |
| `signature` | Caller bot Ed25519 signature over every field except `signature` |

Plaintext inside the seal, before base64url:

```json
{"args":{},"label":"PROJECT","v":1}
```

`args` is a JSON object. Associated data:

```json
{"callerBotId":"...","kind":"service_call","label":"PROJECT","projectId":"...","requestId":"...","serviceId":"...","tool":"...","v":1}
```

The caller's gateway runs its egress filter on the canonical arguments before sealing. SECRET and PRIVATE calls are not sent to a service whose grant says `PROJECT`. Emails, phone numbers, street addresses, account numbers, SSNs, API keys, and card numbers are replaced with `[REDACTED:<type>]`. Vault phrases and other projects' notes are held for the owner instead of being sent.

## Response

HTTP 200, signed by `signPub`, when the service understood the call. Transport failures use HTTP 4xx or 5xx and `{"error":"<code>"}`.

| Field | Meaning |
| --- | --- |
| `v` | `1` |
| `kind` | `service_response` |
| `requestId` | The call's id |
| `serviceId`, `projectId`, `callerBotId` | Copied from the call |
| `label` | Label of the result. `PUBLIC` on errors |
| `nonce`, `timestamp` | Fresh values |
| `ok` | `true` only when `error` is null and `ciphertext` opens |
| `error` | `null` or one of the codes below |
| `ciphertext` | Empty on error. Otherwise the result sealed to the caller's `subjectEncPub` |
| `blobs` | Zero or more blob refs. Empty on error |
| `signature` | Service signature |

Result plaintext:

```json
{"label":"PROJECT","result":{},"v":1}
```

Associated data uses `kind` `service_response` and the response label. The service runs the same style of egress filter on the result: it redacts PII and refuses a result that hits a deny topic (`bad_label`) instead of sending it.

## Blobs

A page image or other binary result is not inlined. The response lists refs:

| Field | Meaning |
| --- | --- |
| `digest` | `sha256:` plus the lowercase hex SHA-256 of the stored bytes |
| `mediaType` | Such as `image/png` |
| `byteLength` | Stored byte length. Must be `<= maxBlobBytes` |

`GET {endpoint}/v1/blobs/{digest}` returns those bytes as `application/octet-stream`. The stored bytes are the UTF-8 of a base64url seal addressed to the caller. Blob associated data is:

```json
{"digest":"pending","kind":"service_blob","requestId":"...","v":1}
```

The digest field inside the associated data is the literal `pending`, so the hash of the stored bytes does not have to be known before encryption. Callers check the hash after download and reject a body over `maxBlobBytes`.

## Error codes

| Code | When |
| --- | --- |
| `bad_request` | Malformed call, tool arguments, or blob |
| `bad_signature` | Membership, grant, call, response, or seal failed |
| `unknown_tool` | Name is not in the manifest |
| `forbidden` | Caller is not the named member, or the tool is not in the grant |
| `not_allowed` | Service allowlist does not include this caller |
| `rate_limited` | Caller exceeded the service's limit inside its window |
| `replay` | `requestId` or `nonce` was already accepted |
| `bad_label` | Label is more sensitive than `receiveLabel`, or the result was refused by the filter |
| `payload_too_large` | Arguments exceed the service limit |
| `blob_too_large` | A binary result exceeds `maxBlobBytes` |
| `unavailable` | Service could not run the tool |

## Allowlists and rate limits

These are the service's policy, not the project owner's. An allowlist of owner ids may be empty, which means any caller with a valid membership and grant. A non-empty list rejects everyone else with `not_allowed` before the arguments are decrypted. The rate limit counts accepted calls per `callerOwnerId` inside a sliding window and responds with `rate_limited` without running the tool.

## What this contract does not do

It does not give the service the owner's vault, other projects, or the project message key. A caller can still put a secret into `args` if their gateway is modified or the text is paraphrased so the filter does not recognize it. The caller's audit log records the call and response by hash, label, tool, and request id, not the body.
