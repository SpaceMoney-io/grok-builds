import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { BridgeError } from "../src/errors.js";
import { startMockService } from "../src/serviceMember.js";
import { lab, shareProject } from "./helpers.js";

test("a visiting bot can call a granted service tool, and the relay cannot read the call", async () => {
  const manuals = await startMockService({ org: "example-manuals", allowOwners: ["james", "riley"] });
  try {
    const { relay, owner } = await lab(["james", "riley"]);
    const james = owner("james");
    const riley = owner("riley");
    const shared = await shareProject(james, riley, ["comment", "post_tasks"]);
    const added = await james.addServiceMember({ projectId: shared.projectId, endpoint: manuals.url, allowedTools: ["lookup_page"] });
    const result = await riley.callService({
      projectId: shared.projectId,
      serviceId: added.serviceId,
      tool: "lookup_page",
      label: "PROJECT",
      args: { query: "impeller clearance" },
    });
    assert.equal(result.status, "sent");
    if (result.status !== "sent" || !("result" in result)) return;
    assert.equal((result.result as { echo: string }).echo, "impeller clearance");
    assert.equal(result.blobs.length, 1);
    assert.match(result.blobs[0]!.digest, /^sha256:/);
    assert.equal(result.blobs[0]!.plaintextSha256.length, 64);
    const dump = relay.debugDump();
    assert.equal(dump.includes("impeller clearance"), false);
    const actions = riley.auditEntries().map((entry) => entry.detail.action);
    assert.ok(actions.includes("service_call"));
    assert.ok(actions.includes("service_response"));
    assert.equal(JSON.stringify(riley.auditEntries()).includes("impeller clearance"), false);
  } finally {
    await manuals.close();
  }
});

test("service calls keep private facts and raw PII off the service, and honor allowlists, rate limits, and replay", async () => {
  const manuals = await startMockService({
    allowOwners: ["james"],
    rateLimit: { limit: 1, windowMs: 60_000 },
  });
  const tiny = await startMockService({ maxBlobBytes: 32 });
  try {
    const { owner } = await lab(["james", "riley"]);
    const james = owner("james");
    const riley = owner("riley");
    const shared = await shareProject(james, riley, ["comment"]);
    await james.remember({ text: "PEANUT-ALPHA medical note", label: "PRIVATE" });
    const added = await james.addServiceMember({ projectId: shared.projectId, endpoint: manuals.url });
    const held = await james.callService({
      projectId: shared.projectId,
      serviceId: added.serviceId,
      tool: "lookup_page",
      label: "PRIVATE",
      args: { query: "anything" },
    });
    assert.equal(held.status, "pending_approval");
    const pasted = await james.callService({
      projectId: shared.projectId,
      serviceId: added.serviceId,
      tool: "lookup_page",
      label: "PROJECT",
      args: { query: "see PEANUT-ALPHA medical note" },
    });
    assert.equal(pasted.status, "pending_approval");
    const redacted = await james.callService({
      projectId: shared.projectId,
      serviceId: added.serviceId,
      tool: "lookup_page",
      label: "PROJECT",
      args: { query: "mail james@example.com" },
    });
    assert.equal(redacted.status, "sent");
    assert.equal(manuals.seenPlaintext.some((text) => text.includes("james@example.com")), false);
    assert.equal(manuals.seenPlaintext.some((text) => text.includes("[REDACTED:email]")), true);
    assert.equal(manuals.seenPlaintext.some((text) => text.includes("PEANUT-ALPHA")), false);

    await assert.rejects(
      riley.callService({
        projectId: shared.projectId,
        serviceId: added.serviceId,
        tool: "lookup_page",
        label: "PROJECT",
        args: { query: "riley should not pass the allowlist" },
      }),
      (error: unknown) => error instanceof BridgeError && error.code === "not_allowed",
    );
    assert.equal(manuals.seenPlaintext.some((text) => text.includes("allowlist")), false);

    await assert.rejects(
      james.callService({
        projectId: shared.projectId,
        serviceId: added.serviceId,
        tool: "lookup_page",
        label: "PROJECT",
        args: { query: "third call" },
      }),
      (error: unknown) => error instanceof BridgeError && error.code === "rate_limited",
    );

    const replay = await fetch(`${manuals.url}/v1/calls`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: manuals.requests[0],
    });
    const replayBody = (await replay.json()) as { error?: string };
    assert.equal(replayBody.error, "replay");

    const capped = await james.addServiceMember({ projectId: shared.projectId, endpoint: tiny.url, allowedTools: ["lookup_page"] });
    await assert.rejects(
      james.callService({
        projectId: shared.projectId,
        serviceId: capped.serviceId,
        tool: "lookup_page",
        label: "PROJECT",
        args: { query: "small cap" },
      }),
      (error: unknown) => error instanceof BridgeError && error.code === "blob_too_large",
    );
  } finally {
    await manuals.close();
    await tiny.close();
  }
});

test("the service-member contract document names the envelope fields and error codes", () => {
  const spec = readFileSync(new URL("../spec/service-member.v1.md", import.meta.url), "utf8");
  const schema = JSON.parse(readFileSync(new URL("../spec/service-member.v1.schema.json", import.meta.url), "utf8")) as {
    $defs: Record<string, { required?: string[] }>;
  };
  for (const phrase of ["requestId", "callerBotId", "callerOwnerId", "projectId", "label", "nonce", "signature", "sha256:", "rate_limited", "not_allowed", "blob_too_large"]) {
    assert.equal(spec.includes(phrase), true, phrase);
  }
  assert.ok(schema.$defs.ServiceManifest.required?.includes("signPub"));
  assert.ok(schema.$defs.ServiceCall.required?.includes("ciphertext"));
  assert.ok(schema.$defs.ServiceResponse.required?.includes("blobs"));
  assert.ok(schema.$defs.BlobRef.required?.includes("digest"));
});
