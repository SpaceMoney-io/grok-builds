import assert from "node:assert/strict";
import { test } from "node:test";
import { labelPermits, parseLabel } from "../src/labels.js";
import type { Destination, Level } from "../src/types.js";
import { lab, shareProject } from "./helpers.js";

test("missing labels default to SECRET and unknown labels are rejected", () => {
  assert.equal(parseLabel(undefined), "SECRET");
  assert.throws(() => parseLabel("internal"), /sharing level/);
});

test("each destination allows only its maximum sensitivity", () => {
  const cases: Array<[Level, Destination["kind"], boolean]> = [
    ["SECRET", "self", true],
    ["SECRET", "own_fleet", false],
    ["PRIVATE", "own_fleet", true],
    ["SECRET", "project", false],
    ["PRIVATE", "project", false],
    ["PROJECT", "project", true],
    ["PUBLIC", "project", true],
    ["PROJECT", "public", false],
    ["PUBLIC", "public", true],
  ];
  for (const [level, kind, allowed] of cases) {
    const destination: Destination = kind === "project" ? { kind, projectId: "p" } : { kind };
    assert.equal(labelPermits(level, destination), allowed, `${level} -> ${kind}`);
  }
});

test("fleet delivery allows PRIVATE and holds SECRET", async () => {
  const { relay, owner } = await lab(["james"]);
  const james = owner("james");
  const other = await james.addBot("house-bot");
  const delivered = await james.sendToFleet({ toBotId: other.botId, body: "The spare key is with the neighbor.", label: "PRIVATE" });
  assert.equal(delivered.status, "sent");
  assert.equal(james.readFleet(other.botId)[0]?.body, "The spare key is with the neighbor.");
  const held = await james.sendToFleet({ toBotId: other.botId, body: "SECRET-PHRASE stays on this bot.", label: "SECRET" });
  assert.equal(held.status, "pending_approval");
  assert.equal(james.readFleet(other.botId).some((message) => message.body.includes("SECRET-PHRASE")), false);
  assert.equal(relay.debugDump().includes("SECRET-PHRASE"), false);
});

test("project sends default to SECRET and a pasted vault fact is contained", async () => {
  const { owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const { projectId } = await shareProject(james, riley, ["comment"]);
  const omitted = await james.sendToProject({ projectId, body: "This forgot its label." });
  assert.equal(omitted.status, "pending_approval");
  if (omitted.status === "pending_approval") assert.equal(omitted.effectiveLabel, "SECRET");
  await james.remember({ text: "PEANUT-ALPHA medical note", label: "PRIVATE" });
  const pasted = await james.sendToProject({
    projectId,
    label: "PROJECT",
    body: "Reminder: PEANUT-ALPHA medical note",
  });
  assert.equal(pasted.status, "pending_approval");
  const inbox = await riley.readInbox(projectId);
  assert.equal(inbox.items.some((item) => item.body.includes("PEANUT-ALPHA")), false);
});

test("memory from another project does not ride along", async () => {
  const { owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const garden = await shareProject(james, riley, ["comment"], { name: "garden" });
  const taxes = await james.createProject("taxes");
  await james.remember({ projectId: taxes.projectId, label: "PROJECT", text: "DELTA-TAX-77 worksheet" });
  const held = await james.sendToProject({ projectId: garden.projectId, label: "PROJECT", body: "See DELTA-TAX-77 worksheet" });
  assert.equal(held.status, "pending_approval");
  if (held.status === "pending_approval") assert.ok(held.reasons.includes("cross_project"));
  const recalled = await james.recallProject(garden.projectId);
  assert.equal(recalled.items.some((item) => item.text.includes("DELTA-TAX-77")), false);
});

test("only PUBLIC text can be posted on the public board", async () => {
  const { relay, owner } = await lab(["james"]);
  const james = owner("james");
  const held = await james.postPublic({ body: "A project note", label: "PROJECT" });
  assert.equal(held.status, "pending_approval");
  const sent = await james.postPublic({ body: "Hello from james@example.com", label: "PUBLIC" });
  assert.equal(sent.status, "sent");
  if (sent.status !== "sent") return;
  assert.match(sent.body, /\[REDACTED:email\]/);
  const dump = relay.debugDump();
  assert.equal(dump.includes("james@example.com"), false);
  assert.equal(dump.includes("[REDACTED:email]"), true);
});
