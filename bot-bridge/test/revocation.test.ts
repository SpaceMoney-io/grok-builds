import assert from "node:assert/strict";
import { test } from "node:test";
import { BridgeError } from "../src/errors.js";
import type { Gateway } from "../src/gateway.js";
import { lab, shareProject } from "./helpers.js";

test("revoking a member rotates keys and rejects later sends", async () => {
  const { relay, owner } = await lab(["james", "riley", "sam"]);
  const james = owner("james");
  const riley = owner("riley");
  const sam = owner("sam");
  const shared = await shareProject(james, riley, ["comment", "read_docs", "post_tasks", "propose_code"]);
  const samInvite = await james.invite({
    projectId: shared.projectId,
    ...publicSubject(sam),
    capabilities: ["comment"],
  });
  await sam.acceptInvite({ projectId: shared.projectId, issuerSignPub: james.exportIdentity().ownerSignPub });
  const before = await riley.sendToProject({ projectId: shared.projectId, label: "PROJECT", body: "beds go on the south fence" });
  assert.equal(before.status, "sent");
  await james.readInbox(shared.projectId);
  await james.revokeMembership(shared.projectId, samInvite.membershipId);
  await assert.rejects(sam.sendToProject({ projectId: shared.projectId, label: "PROJECT", body: "sam after revoke" }), (error: unknown) => {
    assert.ok(error instanceof BridgeError);
    assert.equal(error.code, "revoked");
    return true;
  });
  const after = await james.sendToProject({ projectId: shared.projectId, label: "PROJECT", body: "mulch delivery Tuesday" });
  assert.equal(after.status, "sent");
  const samInbox = await sam.readInbox(shared.projectId);
  assert.equal(samInbox.items.some((item) => item.body.includes("mulch delivery Tuesday")), false);
  assert.equal(samInbox.items.some((item) => item.body.includes("south fence")), true);
  const rileyInbox = await riley.readInbox(shared.projectId);
  assert.equal(rileyInbox.items.some((item) => item.body.includes("mulch delivery Tuesday")), true);
  const snapshot = await relay.snapshot(shared.projectId);
  assert.equal(snapshot.revocations.length, 1);
});

test("a narrowed grant replaces older capabilities and cannot be replayed", async () => {
  const { relay, owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const shared = await shareProject(james, riley, ["comment", "post_tasks"]);
  await james.updateGrants(shared.projectId, shared.membershipId, ["comment", "post_tasks"]);
  await james.updateGrants(shared.projectId, shared.membershipId, ["comment"]);
  await assert.rejects(
    riley.shareArtifact({ projectId: shared.projectId, kind: "task", title: "Buy boards", body: "cedar", label: "PROJECT" }),
    (error: unknown) => error instanceof BridgeError && error.code === "forbidden",
  );
  const comment = await riley.sendToProject({ projectId: shared.projectId, label: "PROJECT", body: "still commenting" });
  assert.equal(comment.status, "sent");
  const older = (await relay.snapshot(shared.projectId)).grants.find((grant) => grant.grantEpoch === 1);
  assert.ok(older);
  await assert.rejects(relay.publishGrant(older!), (error: unknown) => error instanceof BridgeError && error.code === "stale_grant");
  await assert.rejects(
    riley.shareArtifact({ projectId: shared.projectId, kind: "task", title: "Buy boards", body: "cedar", label: "PROJECT" }),
    (error: unknown) => error instanceof BridgeError && error.code === "forbidden",
  );
});

test("docs stay unreadable without read_docs, including after the grant is removed", async () => {
  const { owner } = await lab(["james", "riley", "sam"]);
  const james = owner("james");
  const riley = owner("riley");
  const sam = owner("sam");
  const shared = await shareProject(james, riley, ["read_docs", "comment"]);
  await james.invite({
    projectId: shared.projectId,
    ...publicSubject(sam),
    capabilities: ["comment"],
  });
  await sam.acceptInvite({ projectId: shared.projectId, issuerSignPub: james.exportIdentity().ownerSignPub });
  await james.shareArtifact({
    projectId: shared.projectId,
    kind: "doc",
    title: "Layout",
    body: "DOC-SECRET-PHRASE three cedar raised beds",
    label: "PROJECT",
  });
  const samView = await sam.readInbox(shared.projectId);
  const rileyView = await riley.readInbox(shared.projectId);
  assert.equal(samView.items.some((item) => item.body.includes("DOC-SECRET-PHRASE")), false);
  assert.equal(rileyView.items.some((item) => item.body.includes("DOC-SECRET-PHRASE")), true);
  assert.equal(sam.debugState().projects[0]?.keys.some((key) => key.channel === "docs"), false);
  await james.updateGrants(shared.projectId, shared.membershipId, ["comment"]);
  await james.shareArtifact({
    projectId: shared.projectId,
    kind: "doc",
    title: "Update",
    body: "NEW-DOC-SECRET after rotation",
    label: "PROJECT",
  });
  const after = await riley.readInbox(shared.projectId);
  assert.equal(after.items.some((item) => item.body.includes("DOC-SECRET-PHRASE")), false);
  assert.equal(after.items.some((item) => item.body.includes("NEW-DOC-SECRET")), false);
});

function publicSubject(gateway: Gateway) {
  const identity = gateway.exportIdentity();
  return {
    subjectOwnerId: identity.ownerId,
    subjectBotId: identity.botId,
    subjectSignPub: identity.botSignPub,
    subjectEncPub: identity.botEncPub,
  };
}
