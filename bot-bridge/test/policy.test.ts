import assert from "node:assert/strict";
import { test } from "node:test";
import { evaluateEgress } from "../src/egress.js";
import { redactPii } from "../src/dlp.js";
import { lab, shareProject } from "./helpers.js";

test("redacts emails, phones, addresses, account numbers, SSNs, API keys, and card numbers", () => {
  const input = [
    "See you Saturday.",
    "Mail james@example.com or call (415) 555-0134.",
    "Ship to 1847 Market Street.",
    "The account 123456789 stays here.",
    "SSN 123-45-6789.",
    "Key sk-test-EXAMPLEKEY1234567890.",
    "Card 4242424242424242.",
    "Not a card 4242424242424243.",
  ].join(" ");
  const { text } = redactPii(input);
  assert.match(text, /See you Saturday/);
  assert.doesNotMatch(text, /james@example\.com/);
  assert.doesNotMatch(text, /555-0134/);
  assert.doesNotMatch(text, /1847 Market Street/);
  assert.doesNotMatch(text, /123456789/);
  assert.doesNotMatch(text, /123-45-6789/);
  assert.doesNotMatch(text, /sk-test-EXAMPLEKEY1234567890/);
  assert.doesNotMatch(text, /4242424242424242/);
  assert.match(text, /4242424242424243/);
  for (const kind of ["email", "phone", "address", "account", "ssn", "api_key", "card"]) {
    assert.match(text, new RegExp(`\\[REDACTED:${kind}\\]`));
  }
});

test("a deny topic and a private vault fact are held instead of sent", () => {
  const decision = evaluateEgress({
    body: "The salary figure is 10 and the note is PEANUT-ALPHA medical note",
    label: "PROJECT",
    destination: { kind: "project", projectId: "p" },
    denyTopics: ["salary"],
    vaultFacts: [{ id: "v1", label: "PRIVATE", text: "PEANUT-ALPHA medical note" }],
    foreignProjectFacts: [],
  });
  assert.equal(decision.action, "queue");
  assert.deepEqual(decision.reasons.sort(), ["deny_topic", "label"]);
  assert.equal(decision.effectiveLabel, "PRIVATE");
});

test("approving a held project message still redacts PII", async () => {
  const { owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const { projectId } = await shareProject(james, riley, ["comment", "read_docs", "post_tasks", "propose_code"]);
  const held = await james.sendToProject({
    projectId,
    label: "PRIVATE",
    body: "Call me at james@example.com about the beds.",
  });
  assert.equal(held.status, "pending_approval");
  if (held.status !== "pending_approval") return;
  const released = await james.requestApproval({ approvalId: held.approvalId, decision: "approve" });
  assert.equal((released as { status: string }).status, "sent");
  assert.match((released as { body: string }).body, /\[REDACTED:email\]/);
  const inbox = await riley.readInbox(projectId);
  const text = inbox.items.map((item) => item.body).join("\n");
  assert.match(text, /\[REDACTED:email\]/);
  assert.doesNotMatch(text, /james@example\.com/);
});
