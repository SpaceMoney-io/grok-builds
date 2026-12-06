import assert from "node:assert/strict";
import { test } from "node:test";
import { BridgeError } from "../src/errors.js";
import { colorFor } from "../src/tasks.js";
import { lab, shareProject } from "./helpers.js";

test("a shared board moves red, then yellow, then green, with one task owned by each side", async () => {
  const { relay, owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const shared = await shareProject(james, riley, ["comment", "post_tasks", "read_docs"], { taskAcceptance: "peer" });
  const jamesTask = await james.createTask({ projectId: shared.projectId, title: "Order cedar boards", note: "count the beds" });
  const rileyTask = await riley.createTask({ projectId: shared.projectId, title: "Confirm nursery hours", note: "call ahead" });
  assert.equal(jamesTask.status, "sent");
  assert.equal(rileyTask.status, "sent");
  if (jamesTask.status !== "sent" || rileyTask.status !== "sent" || !jamesTask.taskId || !rileyTask.taskId) return;

  let board = await riley.listProjectTasks(shared.projectId);
  assert.equal(board.tasks.length, 2);
  assert.equal(board.tasks.every((task) => task.color === "red" && task.acceptance === "pending"), true);
  await assert.rejects(
    james.updateTaskStatus({ projectId: shared.projectId, taskId: jamesTask.taskId, status: "in_progress" }),
    (error: unknown) => error instanceof BridgeError && error.code === "not_accepted",
  );
  await riley.acceptTask(shared.projectId, jamesTask.taskId);
  await james.acceptTask(shared.projectId, rileyTask.taskId);

  board = await james.listProjectTasks(shared.projectId);
  assert.deepEqual(board.tasks.map((task) => task.color), ["red", "red"]);
  assert.equal(board.tasks.every((task) => task.state === "not_started"), true);

  await james.updateTaskStatus({ projectId: shared.projectId, taskId: jamesTask.taskId, status: "in_progress", note: "calling the lumber yard" });
  await riley.updateTaskStatus({ projectId: shared.projectId, taskId: rileyTask.taskId, status: "blocked", note: "waiting on a callback" });
  board = await riley.listProjectTasks(shared.projectId);
  const cedar = board.tasks.find((task) => task.taskId === jamesTask.taskId)!;
  const nursery = board.tasks.find((task) => task.taskId === rileyTask.taskId)!;
  assert.equal(cedar.color, "yellow");
  assert.equal(cedar.assigneeOwnerId, "james");
  assert.equal(nursery.color, "red");
  assert.equal(nursery.state, "blocked");
  assert.equal(nursery.assigneeOwnerId, "riley");

  await james.updateTaskStatus({ projectId: shared.projectId, taskId: jamesTask.taskId, status: "done", note: "boards are stacked" });
  await riley.updateTaskStatus({ projectId: shared.projectId, taskId: rileyTask.taskId, status: "done", note: "they open at eight" });
  board = await james.listProjectTasks(shared.projectId);
  assert.equal(board.tasks.every((task) => task.color === "green" && task.state === "done"), true);
  assert.equal(colorFor("not_started"), "red");
  assert.equal(colorFor("blocked"), "red");
  assert.equal(colorFor("in_progress"), "yellow");
  assert.equal(colorFor("done"), "green");

  const dump = relay.debugDump();
  assert.equal(dump.includes("calling the lumber yard"), false);
  assert.equal(dump.includes("boards are stacked"), false);
  const actions = james.auditEntries().map((entry) => entry.detail.action);
  assert.ok(actions.includes("create_task"));
  assert.ok(actions.includes("update_task_status"));
  assert.ok(riley.auditEntries().some((entry) => entry.direction === "ingress" && entry.detail.kind === "status"));
});

test("a non-member cannot update the board, and a bot updates only its owner's tasks unless granted", async () => {
  const { owner } = await lab(["james", "riley", "sam"]);
  const james = owner("james");
  const riley = owner("riley");
  const sam = owner("sam");
  const shared = await shareProject(james, riley, ["post_tasks", "comment"], { taskAcceptance: "open" });
  const created = await james.createTask({ projectId: shared.projectId, title: "James owns this", note: "starter" });
  assert.equal(created.status, "sent");
  if (created.status !== "sent" || !created.taskId) return;
  await assert.rejects(
    sam.updateTaskStatus({ projectId: shared.projectId, taskId: created.taskId, status: "done" }),
    (error: unknown) => error instanceof BridgeError && error.code === "not_a_member",
  );
  await assert.rejects(
    riley.updateTaskStatus({ projectId: shared.projectId, taskId: created.taskId, status: "in_progress" }),
    (error: unknown) => error instanceof BridgeError && error.code === "forbidden",
  );
  await james.updateGrants(shared.projectId, shared.membershipId, ["post_tasks", "comment", "manage_tasks"]);
  const updated = await riley.updateTaskStatus({ projectId: shared.projectId, taskId: created.taskId, status: "in_progress", note: "covering for james" });
  assert.equal(updated.status, "sent");
  const board = await james.listProjectTasks(shared.projectId);
  assert.equal(board.tasks[0]?.color, "yellow");
});

test("status notes are filtered: PII is redacted and a private fact is not published", async () => {
  const { relay, owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const shared = await shareProject(james, riley, ["post_tasks"], { taskAcceptance: "open" });
  await james.remember({ text: "PEANUT-ALPHA medical note", label: "PRIVATE" });
  const created = await james.createTask({ projectId: shared.projectId, title: "Paint the gate", note: "weather looks fine" });
  if (created.status !== "sent" || !created.taskId) throw new Error("task was not created");
  const redacted = await james.updateTaskStatus({
    projectId: shared.projectId,
    taskId: created.taskId,
    status: "in_progress",
    note: "Reach me at james@example.com when the paint arrives",
  });
  assert.equal(redacted.status, "sent");
  let board = await riley.listProjectTasks(shared.projectId);
  assert.match(board.tasks[0]?.note ?? "", /\[REDACTED:email\]/);
  assert.doesNotMatch(board.tasks[0]?.note ?? "", /james@example\.com/);
  const held = await james.updateTaskStatus({
    projectId: shared.projectId,
    taskId: created.taskId,
    status: "done",
    note: "Also remember PEANUT-ALPHA medical note",
  });
  assert.equal(held.status, "pending_approval");
  board = await riley.listProjectTasks(shared.projectId);
  assert.equal(board.tasks[0]?.state, "in_progress");
  assert.equal(board.tasks.some((task) => task.note.includes("PEANUT-ALPHA")), false);
  const dump = relay.debugDump();
  assert.equal(dump.includes("james@example.com"), false);
  assert.equal(dump.includes("PEANUT-ALPHA"), false);
  const audit = JSON.stringify(james.auditEntries());
  assert.equal(audit.includes("PEANUT-ALPHA"), false);
  assert.equal(audit.includes("james@example.com"), false);
  assert.equal(james.readAudit().ok, true);
});

test("open acceptance lets the proposer move a task immediately", async () => {
  const { owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const shared = await shareProject(james, riley, ["post_tasks"], { taskAcceptance: "open" });
  const created = await riley.createTask({ projectId: shared.projectId, title: "Pick up mulch" });
  assert.equal(created.status, "sent");
  if (created.status !== "sent" || !created.taskId) return;
  const moved = await riley.updateTaskStatus({ projectId: shared.projectId, taskId: created.taskId, status: "done" });
  assert.equal(moved.status, "sent");
  const board = await james.listProjectTasks(shared.projectId);
  assert.equal(board.taskAcceptance, "open");
  assert.equal(board.tasks[0]?.color, "green");
});
