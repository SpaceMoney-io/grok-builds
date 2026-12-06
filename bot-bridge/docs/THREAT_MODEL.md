# Threat model

Bot Bridge lets bots owned by different people work in a shared project. It is a gateway and a ciphertext relay, not a guarantee about what a model might say through some other channel.

## What it claims

- Every message, artifact, and status update has a sharing label. If the caller omits it, the label is SECRET.
- SECRET never leaves the bot. PRIVATE stays on the owner's account. PROJECT reaches members of that project. PUBLIC may be posted where anyone, including the relay, can read it.
- Before a payload leaves an account, that owner's gateway checks the label, redacts common PII patterns, and holds deny-topic matches, known vault phrases, and other projects' memory for a person to approve.
- Project payloads are encrypted to members. The relay stores and forwards ciphertext and does not have the project key.
- Membership is signed by the project owner. Revocation rotates project keys. Grants use a monotonic epoch so an old, broader grant cannot be replayed.
- Each accepted or rejected payload is recorded in that owner's hash-chained audit log. The log stores hashes and reasons, not the body.
- Status-board text is PROJECT traffic. It uses the same filter. A note that would cross a level is not written to the board.

## Actors

- An owner and their bots, who share a gateway and its keys.
- Another owner invited into a project.
- The relay, which is assumed to store, drop, reorder, or inspect anything it is given.
- A person using the local status board on an owner's machine.

## Controls

- Egress runs on the sender's gateway before any relay call. The default decision is to hold, not to send.
- Approval can release a label crossing, a deny topic, or a cross-project match. It does not put PII patterns back.
- Vault containment upgrades the effective label when outgoing text contains a stored SECRET or PRIVATE phrase of at least 8 characters.
- `recall_project` returns only that project's PROJECT or PUBLIC memory.
- Docs use a separate key, wrapped only to members with `read_docs`. Removing that grant rotates the docs key. Removing a member rotates both keys.
- Status updates are signed envelopes on the project channel. A bot may change status only for tasks assigned to its owner, unless it has `manage_tasks` or is the project owner. The relay cannot see the assignee, so this rule is enforced by the sender's gateway.
- New tasks need the other owner's acceptance unless the project owner sets task acceptance to `open`.
- Envelope sequence numbers and a freshness window reject replays. A revoked sender's post-revocation envelopes are rejected even if the relay keeps them.
- The local dashboard is served by the owner's gateway. The browser talks only to that localhost port.

## Dashboard tradeoff

A live board has to show plaintext: title, color, owner, note, and time. Doing that decryption in the browser would mean delivering the project key to page JavaScript, where an XSS bug or a shared machine can copy it.

The relay stays ciphertext-only either way. The safer place to decrypt is the owner gateway, which already holds the key and already enforces policy. Each owner runs their own board. Server-sent events carry plaintext only from that gateway to that owner's browser. Project keys are not sent to the page. The cost is that the gateway, not the browser, is the trust boundary for the board.

## Limits

These are real gaps, not fine print.

- A model can paraphrase a private fact so that neither the pattern filter nor the vault substring match fires. "The thing we discussed about the allergy" is not "PEANUT-ALPHA medical note".
- The bridge only protects traffic that goes through it. A bot can still speak a secret in a direct reply, a screenshot, another tool, or a different network call.
- DLP is a set of patterns. It misses uncommon formats and sometimes redacts harmless numbers.
- A member who can decrypt a project epoch can copy that plaintext out through some other channel. `post_tasks` and `manage_tasks` are enforced by honest gateways. A modified member with the project key can still publish a signed status update for someone else's task; receivers accept it because the assignee is inside the ciphertext.
- Revocation is forward-looking. Envelopes already decrypted stay in the local inbox. There is a freshness window in which a revoked sender who still has the old key can submit a backdated envelope.
- Human approval is an explicit release. A person who approves a held note is choosing to send the redacted text.
- PUBLIC posts are readable by the relay.
- The demo MCP and dashboard ports have no authentication. They are for localhost. Putting them on a shared network lets anyone with the port act as that owner.
- The gateway state file contains private keys generated on that machine. Anyone who can read the file can impersonate the owner.
- Introducing an owner key is a human decision. The relay pins the first membership it sees for a random project id; joining still requires the invitee's owner to pin the issuer key they were given.

## Mitigations that have to stay in how the bots are used

- Give a project bot the smallest context that project needs. Do not paste the owner's vault into the prompt.
- Keep owner facts in the vault or in PRIVATE memory, and keep each project's notes in that project's memory.
- Leave the default label alone unless the text is actually project work.
- Treat the approval queue as a person looking at a specific payload, not as a rubber stamp.

## Service members

A service member is an organization's endpoint, not another owner. The project owner grants tools and a label ceiling of PROJECT or PUBLIC. Calls are sealed to the service's key, so the service does not get the project key and cannot read the status board or other messages. Responses are sealed back to the caller. The service applies its own caller allowlist and rate limit before it decrypts arguments from a caller who is not allowed.

The paraphrase limit still applies. A modified caller gateway can skip the filter. The service can keep whatever a successful call contained. This repository does not depend on a particular service; the mock used by the demo only implements the published contract.
