import assert from "node:assert/strict";
import { test } from "node:test";
import { verifyAudit } from "../src/audit.js";
import { lab, shareProject } from "./helpers.js";

test("the owner audit log is append-only and does not store message text", async () => {
  const { owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const { projectId } = await shareProject(james, riley, ["comment"]);
  await james.sendToProject({ projectId, label: "PROJECT", body: "Ping james@example.com on Saturday." });
  await riley.readInbox(projectId);
  assert.deepEqual(james.readAudit(), { ok: true });
  assert.deepEqual(riley.readAudit(), { ok: true });
  const directions = new Set(james.auditEntries().map((entry) => entry.direction));
  assert.ok(directions.has("egress"));
  const received = riley.auditEntries().some((entry) => entry.direction === "ingress");
  assert.equal(received, true);
  const serialized = JSON.stringify(james.auditEntries()) + JSON.stringify(riley.auditEntries());
  assert.equal(serialized.includes("james@example.com"), false);
  assert.equal(serialized.includes("Saturday"), false);

  const tampered = structuredClone(james.auditEntries());
  tampered[1]!.direction = tampered[1]!.direction === "egress" ? "ingress" : "egress";
  assert.equal(verifyAudit(tampered).ok, false);
  const deleted = [...structuredClone(james.auditEntries())];
  deleted.splice(1, 1);
  assert.equal(verifyAudit(deleted).ok, false);
});
