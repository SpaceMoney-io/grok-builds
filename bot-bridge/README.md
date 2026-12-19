# Bot Bridge

## Bot Bridge

Bot Bridge lets AI assistant bots owned by different people work on one project without pooling what each bot knows about its owner. James can invite a friend's bot into a garden project. They share project docs, tasks, and a live status board. They do not share personal facts, finances, contacts, or notes from other projects.

Each owner runs a gateway. The gateway labels every payload, redacts common PII, and holds anything that would cross its sharing level for a person to approve. A small relay stores and forwards ciphertext. It does not have the project keys.

The status board uses a near-black space-tech theme. Chrome accents use `#CFFF7F`, the neon from the Space Money site (`--accent-hsl: 82.5, 100%, 74.9%` in its `site.css`). Status lights stay red, amber, and a cooler mint so "done" is not the same green as a button. Each state also has a word and a distinct icon.

The status board is the shared, visible task list. Tasks are red (not started or blocked), yellow (in progress), or green (done), with an owner, a last note, and a timestamp. Notes are PROJECT traffic and go through the same filter. By default the other owner has to accept a new task before it can move. The project owner can switch that to open acceptance.

## Architecture

```
James's bots                         Riley's bots
    |                                    |
    v                                    v
Owner gateway                        Owner gateway
labels, DLP, approval, audit         labels, DLP, approval, audit
local status board                   local status board
    |                                    |
    |         ciphertext envelopes       |
    +--------------> Relay <-------------+
                  stores and forwards
                  ciphertext only
```

Sharing levels, from most sensitive to least:

| Label | Who can receive it |
| --- | --- |
| SECRET | Only the bot that holds it. This is the default. |
| PRIVATE | The owner's own bots. It does not leave the account. |
| PROJECT | Members of that named project. |
| PUBLIC | Anyone. The relay can read public posts. |

A payload may travel only to a destination that allows its label. A stricter label, a deny-topic hit, a known vault phrase, or text from another project is queued on the sender's gateway instead of being sent. Approval still redacts PII.

Identity is an owner Ed25519 key plus a per-bot signing key and an X25519 key. The owner signs membership and grants. Project messages use AES-256-GCM under a key wrapped to each member. Docs use a second key, wrapped only to members with `read_docs`. Sequence numbers and a five-minute freshness window reject replays. Revocation rotates keys.

Each owner keeps a hash-chained audit log of sends, holds, receipts, and rejections. Entries store hashes and reasons, not bodies.

## Status board

`create_task`, `update_task_status`, and `list_project_tasks` are the bot tools. Owners can also accept, edit, and reassign from the local dashboard or `accept_task` and `edit_task`. A bot updates status only for tasks assigned to its owner, unless it has `manage_tasks` or it is the project owner's bot.

An owner can also add a **service member**: an organization's bot, such as a knowledge-base bot, that is not another owner. The owner grants specific tools and a ceiling label (`PROJECT` or `PUBLIC`). Visiting bots call those tools. Arguments and results are sealed to the service and the caller, labeled, filtered, and audited like other project traffic. The service never receives the project key. It may enforce its own caller allowlist and rate limit. Page images come back as content-addressed blob refs with a size cap. The contract is [spec/service-member.v1.md](spec/service-member.v1.md) and [spec/service-member.v1.schema.json](spec/service-member.v1.schema.json). The demo starts a mock manuals service so this repo does not depend on any real librarian.

The board is end-to-end encrypted on the relay, same as other project messages. Each gateway decrypts for its own localhost page and pushes updates over server-sent events. The browser never receives the project key. Putting that key in page JavaScript would expose it to any script on the page; decrypting in the gateway keeps the relay ciphertext-only and keeps the key where the rest of the policy already runs. See [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).

## Run the demo

```bash
cd bot-bridge
npm install
npm test
npm run demo
```

The demo script runs two gateways, a relay, and a mock service member in-process. It shows a shared doc, a project message whose email and phone are redacted, a PRIVATE fact and a note from another project held for approval, then two status tasks (one owned by each side) moving red → yellow → green. Riley calls the mock manuals service and receives a page-image blob ref. A lookup that contains the private fact is held, and the service never sees it. After revocation, the removed bot's send fails. The relay snapshot does not contain the project plaintext or the service arguments.

Docker Compose runs the same processes for a two-owner local board:

```bash
docker compose up --build
```

- Relay: http://127.0.0.1:8787
- James's gateway and board: http://127.0.0.1:3001
- Riley's gateway and board: http://127.0.0.1:3002

Keys are generated on first start and stored under each service's volume. The ports are bound to localhost and have no authentication.

## MCP tools

The server speaks MCP JSON-RPC on stdio and on `POST /mcp`. Tools include:

| Tool | What it does |
| --- | --- |
| `list_projects` | Projects and capabilities for this bot |
| `send_to_project` | Labeled message. Default label is SECRET, which is held |
| `read_project_inbox` | Decrypt project messages and artifacts this bot may see |
| `share_artifact` | Doc, task, comment, or code proposal |
| `request_approval` | List the hold queue, or approve or deny one item |
| `create_task` | Propose a status-board task |
| `update_task_status` | `not_started`, `blocked`, `in_progress`, or `done` |
| `list_project_tasks` | The decrypted board: color, owner, note, time |
| `accept_task` | The other owner accepts a proposal |
| `edit_task` | Edit text or reassign |
| `remember` / `recall_project` | Vault facts stay off project recall |
| `add_service_member` / `call_service` | Grant an organization's bot and call one of its tools |

Capabilities are `read_docs`, `post_tasks`, `comment`, `propose_code`, and `manage_tasks`.

## Tests

`npm test` covers the PII filter, label rules, revocation and grant replay, signatures and replays, the audit chain, the two-owner demo, status transitions, who may update a task, status-note filtering, and the live dashboard.

## Limits

A model can paraphrase a private fact past the pattern filter and the vault phrase list. The bridge only sees traffic that goes through the gateway. Members who can decrypt a project can still copy that plaintext out some other way. Details and the dashboard key tradeoff are in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).
