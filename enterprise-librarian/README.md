# Enterprise librarian

A company keeps a private space for its field-service manuals, schematics, wiring diagrams, parts lists, error-code tables, and product literature. One librarian answers detailed technical questions for a technician, or for that technician's own bot. Documents and the index stay in the tenant's data directory.

This package is standalone. It does not import [bot-bridge](../bot-bridge). Visiting bots can use the HTTP API or the MCP server with the bridge turned off. An optional adapter speaks the published service-member contract when `BRIDGE_ADAPTER=1`.

The sample library is fictional: an Acme XR-4100 X-ray inspection system and an Acme RackServer RS-1U. Nothing here is a real company's manual. A company has to authorize uploading its own documents.

## What it does

- **Ingest** PDFs (text and scanned), images, and DOCX. Text is kept by page. Error-code tables become rows of code, meaning, likely cause, and fix steps. Every page is rendered to an image so an answer can show the page.
- **Schematics.** Vector text supplies reference designators, values, part numbers, nets, and connectors, and the block names printed on the sheet (the sample has a block labelled GHB). Grok vision confirms the page when `XAI_API_KEY` is set. Each item has a confidence. Reads under 0.72, including an unclear `R?103` on the sample sheet, are flagged for a person to verify.
- **Answers with citations.** Retrieval is keyword overlap plus a local hashing vector, with exact match on error codes, part numbers, reference designators, and location names such as `DIMM_A1`. Every answer names the document, revision, and page, and returns the page image or a highlighted crop. If the library does not cover the question, the librarian says so and does not guess.
- **Safety.** Procedures surface manual warnings for high voltage, X-ray or radiation, and lockout/tagout.
- **Troubleshooting.** An error code returns ranked causes, the diagnostic steps, the parts, and where those parts sit on the schematic.
- **Data center mode.** Paste IPMI SEL, Redfish JSON, syslog or dmesg, SMART, or BMC sensor text. The librarian joins the lines to the uploaded service guide and ranks the likely part (DIMM slot, PSU, fan, drive bay, CPU, NIC) with the evidence and the chassis page highlighted.
- **Access.** One tenant per data directory, with an admin token, a technician, and an allowlist. Visitors get answers and page excerpts. They do not get the original file. A rate limit and a per-answer excerpt cap apply. Documents can be labelled `confidential`, which shortens the cap and crops the page image. An audit log records who asked what and which pages came back. An admin can revoke a visitor.
- **Two visitor doors.** `POST /mcp` is a normal MCP server (protocol `2024-11-05`). `POST /v1/calls` is the Bot Bridge service-member door and is off unless you enable it.

Grok is used for vision on schematic and scanned pages and for a commentary note. The component list, the error-code causes, and the log ranking come from the extracted documents. Commentary that adds a part or a cause is kept beside the answer, not written into the procedure. With no API key, the librarian still answers from the index and says that Grok did not run.

## Layout

```
enterprise-librarian/
  src/enterprise_librarian/    library, ingest, answers, MCP, web UI
  adapters/bridge/             optional service-member adapter and vendored schema
  tests/                       offline tests, xAI mocked
  docker-compose.yml
```

The xAI client calls `POST https://api.x.ai/v1/responses` with model `grok-4.7` (docs.x.ai, checked December 2026). Vision messages use `input_image` (detail `high`) and `input_text`. Structured extraction uses `text.format` `json_schema`. `store` is `false`, so manual pages are not kept in the 30-day response store. `reasoning.effort` defaults to `low`. Chat Completions is not used; the docs mark it as legacy.

The index does not call an embeddings API. Vectors are a local hashing embedding stored next to the documents.

## Demo

```bash
cd enterprise-librarian
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
# optional, for live Grok narration and scan transcription
export XAI_API_KEY=your-key
python -m enterprise_librarian
```

Or:

```bash
docker compose up --build
```

Open http://localhost:8080. The admin token in the demo is `demo-admin`. The technician id is `tech-demo`. A visiting bot can send `X-Bot-Id: bot-field-1` and `X-Owner-Id: owner-ada`.

The server generates the fictional library into the data volume on first start. Three walks:

1. Ask **what components are in the GHB circuit**. The answer lists the parts in the Grid Heater Bias block with reference designators and values (R101 is 10k, and so on), cites the Acme XR-4100 Field Service Manual revision C and the sheet, and returns that schematic page with the block and the parts boxed. `R?103` is flagged for verification. The sheet is marked high voltage, so that warning is included.
2. Ask **error E-217 on the Acme system**. The answer ranks the causes from the error-code table (door switch DS1, then cable PN-HV-44), gives the numbered diagnostic steps, locates DS1 on the interlock sheet, and says PN-HV-44 is named in the procedure but not drawn. High voltage, X-ray, and lockout/tagout warnings from the manual are included.
3. Paste the sample SEL (also under **Paste sample SEL** in the chat):

```
   1 | 12/06/2026 | 02:14:11 | Memory #0xa1 | Uncorrectable ECC | Asserted
   2 | 12/06/2026 | 02:14:12 | Memory #0xa1 | Memory Device Disabled | Asserted
```

The service guide maps `Memory #0xa1` to DIMM_A1. The answer ranks that slot first, cites the Acme RackServer RS-1U Service Guide revision B, and highlights DIMM_A1 on the chassis drawing. A PSU sample is in `samples` after generation (`sel-psu.txt` and `bmc-psu.txt`).

Ask something the manuals do not contain, such as a torque for a lunar antenna. The librarian says the documents do not cover it.

Admins upload PDFs, DOCX, and images, watch index status, and correct low-confidence schematic reads. Changing a document to `confidential` caps later answers.

## MCP

`POST /mcp` speaks JSON-RPC. Tools: `ask_librarian`, `troubleshoot_equipment`, `analyze_datacenter_logs`, `list_library`. Pass `caller_bot_id` and `owner_id`. `list_library` returns titles and revisions, not page text. Page images are MCP image blocks for the cited pages only. There is no export tool.

Stdio, with Content-Length framing:

```bash
python -m enterprise_librarian mcp
```

## Bot Bridge

The two projects run separately. This repo does not import the bridge.

Set `BRIDGE_ADAPTER=1` and read `GET /v1/manifest`. The manifest's `signPub` signs responses. `encPub` opens call arguments. The librarian never receives the project key.

A project owner signs a `service_grant` for `serviceId` `enterprise-librarian`, pins those keys, chooses `allowedTools`, and sets `receiveLabel` to `PROJECT` or `PUBLIC`. Member bots `POST /v1/calls` with a signed `service_call`. Arguments are sealed to `encPub`. Results and page images are sealed back to the caller's `subjectEncPub`. Images are blob refs (`GET /v1/blobs/{digest}`), size-capped, and the stored bytes are the UTF-8 of that seal.

The owner allowlist is this tenant's owner members. The demo includes `owner-ada`, so the list is not empty. The check and the per-owner rate limit run before the arguments are decrypted. Revoking an owner or a bot returns `not_allowed`. Success results are labelled `PROJECT` unless the grant ceiling is `PUBLIC`. Errors are labelled `PUBLIC`. A confidential document is never sent as more than a capped excerpt, and a `PUBLIC` grant cannot carry one (`bad_label`).

The vendored schema is `adapters/bridge/schema/service-member.v1.schema.json`, a copy of `bot-bridge/spec/service-member.v1.schema.json`. The contract test fails if the files differ. Details are in [adapters/bridge/README.md](adapters/bridge/README.md).

## Tests

```bash
python -m pytest
```

The suite is offline. It blocks any client that is not an `httpx.MockTransport` from calling `api.x.ai`. Covered: PDF, DOCX, and image ingest; error-code tables; schematic blocks and the GHB parts on the synthetic sheets; citation document, revision, and page; refusal when the manuals are silent; allowlist, revoke, rate limit, and export denial; confidential excerpt caps; DIMM and PSU localization; the MCP tools; the Responses API payload (`/v1/responses`, `grok-4.7`, `store: false`, `input_image`); and a mock service-member envelope checked against the schema shipped in `bot-bridge/spec/`.

No live xAI call is part of the suite.

## Limits

- Schematic reading from a scan is imperfect. Low-confidence and vision-only items are flagged for a person. Born-digital sheets in the sample are read from the PDF text layer, which is the reliable path.
- A company must authorize every document it uploads. The samples are synthetic and generated with reportlab.
- The librarian will not invent a cause, a part, or a citation when retrieval is empty. It also will not treat Grok's commentary as the procedure.
- DOCX files have no stable page geometry. Each heading section is rendered to an image.
- One data directory is one tenant. Isolation is the volume, not a shared multi-tenant index.
- Visitors can request cited pages until the rate limit. They cannot download the original file or a bulk export.
- The bridge adapter is off by default. Until you set `BRIDGE_ADAPTER=1`, only the librarian's own API and MCP server are mounted.
