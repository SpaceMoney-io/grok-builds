import assert from "node:assert/strict";
import { test } from "node:test";
import { encryptAes, envelopeAad, signClaims } from "../src/crypto.js";
import { BridgeError } from "../src/errors.js";
import { checkAndCommitReplay, emptyReplay } from "../src/replay.js";
import { randomId } from "../src/util.js";
import { lab, shareProject } from "./helpers.js";

test("sequence numbers reject replays and very old gaps, and allow a small reorder", () => {
  const state = emptyReplay();
  assert.equal(checkAndCommitReplay(state, "p", 2).ok, true);
  assert.equal(checkAndCommitReplay(state, "p", 1).ok, true);
  assert.equal(checkAndCommitReplay(state, "p", 1).ok, false);
  assert.equal(checkAndCommitReplay(state, "p", 40).ok, true);
  const stale = checkAndCommitReplay(state, "p", 1);
  assert.equal(stale.ok, false);
});

test("tampered ciphertext, replays, and stale timestamps are rejected", async () => {
  const { relay, owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const { projectId } = await shareProject(james, riley, ["comment"]);
  const sent = await james.sendToProject({ projectId, label: "PROJECT", body: "SUNFLOWER PLAN for Saturday" });
  assert.equal(sent.status, "sent");
  const stored = relay.unsafeView().envelopes.find((envelope) => envelope.projectId === projectId && envelope.kind === "message");
  assert.ok(stored);
  await assert.rejects(relay.publishEnvelope(stored!), (error: unknown) => error instanceof BridgeError && (error.code === "replay" || error.code === "duplicate"));

  const tampered = structuredClone(stored!);
  tampered.id = randomId();
  tampered.ciphertext = `${tampered.ciphertext.slice(0, -2)}aa`;
  relay.unsafeView().envelopes.push(tampered);

  const bot = james.debugState().primary;
  const key = james.debugState().projects[0]!.keys.find((item) => item.channel === "general")!.key;
  const staleHeader = {
    v: 1 as const,
    projectId,
    senderBotId: bot.botId,
    channel: "general" as const,
    keyEpoch: 1,
    seq: 50,
    timestamp: new Date(Date.now() - 10 * 24 * 60 * 60 * 1000).toISOString(),
    kind: "message" as const,
  };
  const sealed = encryptAes(key, Buffer.from(JSON.stringify({ label: "PROJECT", body: "old", title: null, releasedFrom: null, approvalId: null })), envelopeAad(staleHeader));
  relay.unsafeView().envelopes.push(signClaims(bot.sign, {
    ...staleHeader,
    id: randomId(),
    senderSignPub: bot.sign.publicKey,
    nonce: sealed.nonce,
    ciphertext: sealed.ciphertext,
  }));

  const replayHeader = { ...staleHeader, seq: stored!.seq, timestamp: new Date().toISOString() };
  const replaySealed = encryptAes(key, Buffer.from(JSON.stringify({ label: "PROJECT", body: "replayed", title: null, releasedFrom: null, approvalId: null })), envelopeAad(replayHeader));
  relay.unsafeView().envelopes.push(signClaims(bot.sign, {
    ...replayHeader,
    id: randomId(),
    senderSignPub: bot.sign.publicKey,
    nonce: replaySealed.nonce,
    ciphertext: replaySealed.ciphertext,
  }));

  const inbox = await riley.readInbox(projectId);
  const reasons = inbox.rejected.map((item) => item.reason).sort();
  assert.ok(reasons.includes("bad_signature"));
  assert.ok(reasons.includes("stale_timestamp"));
  assert.ok(reasons.includes("replay"));
  assert.equal(inbox.items.filter((item) => item.body.includes("SUNFLOWER PLAN")).length, 1);
  assert.equal(inbox.items.some((item) => item.body === "replayed" || item.body === "old"), false);
});

test("a membership with a bad signature is refused, and a swapped project-key wrap does not unlock the project", async () => {
  const { relay, owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const project = await james.createProject("garden");
  const identity = riley.exportIdentity();
  await james.invite({
    projectId: project.projectId,
    subjectOwnerId: identity.ownerId,
    subjectBotId: identity.botId,
    subjectSignPub: identity.botSignPub,
    subjectEncPub: identity.botEncPub,
    capabilities: ["comment"],
  });
  const wrap = relay.unsafeView().wrappedKeys.find((item) => item.recipientBotId === identity.botId && item.channel === "general");
  assert.ok(wrap);
  wrap!.wrapped = `${wrap!.wrapped.slice(0, -4)}aaaa`;
  await assert.rejects(
    riley.acceptInvite({ projectId: project.projectId, issuerSignPub: james.exportIdentity().ownerSignPub }),
    (error: unknown) => error instanceof BridgeError && error.code === "invite_not_found",
  );
  const forged = structuredClone((await relay.snapshot(project.projectId)).memberships[0]!);
  forged.membershipId = randomId();
  forged.signature = `${forged.signature.slice(0, -2)}aa`;
  await assert.rejects(relay.publishMembership(forged), (error: unknown) => error instanceof BridgeError && error.code === "bad_signature");
});
