import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { runDemo } from "../demo/two-owners.js";
import { startRelayHttp } from "../src/relayHttp.js";

const root = fileURLToPath(new URL("..", import.meta.url));

test("two owners collaborate, a private fact is blocked, and PII is redacted", async () => {
  const report = await runDemo(() => undefined);
  assert.match(report.deliveredBody, /\[REDACTED:email\]/);
  assert.match(report.deliveredBody, /\[REDACTED:phone\]/);
  assert.equal(report.privateHeld, true);
  assert.equal(report.taxHeld, true);
  assert.equal(report.statusEmailRedacted, true);
  assert.equal(report.privateStatusHeld, true);
  assert.equal(report.relayLeaks.length, 0);
  assert.equal(report.auditsOk, true);
  assert.equal(report.board.filter((task) => task.color === "green").length, 2);
  assert.deepEqual(report.board.map((task) => task.ownerId).sort(), ["james", "riley"]);
  assert.match(report.revokeError, /revoked/i);
});

test("the stdio MCP server lists the collaboration and status tools", async () => {
  const relay = await startRelayHttp(0);
  const child = spawn(process.execPath, ["--import", "tsx", "src/cli/mcp.ts", "--owner", "stdio-owner", "--bot", "stdio-bot", "--relay", relay.url], {
    cwd: root,
    stdio: ["pipe", "pipe", "pipe"],
  });
  const lines = createInterface({ input: child.stdout });
  const pending = new Map<number, (value: unknown) => void>();
  lines.on("line", (line) => {
    const message = JSON.parse(line) as { id?: number; result?: unknown; error?: unknown };
    if (typeof message.id === "number" && pending.has(message.id)) {
      pending.get(message.id)!(message);
      pending.delete(message.id);
    }
  });
  const call = (id: number, method: string, params?: unknown) => {
    const response = new Promise((resolve) => pending.set(id, resolve));
    child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
    return response;
  };
  try {
    const init = (await call(1, "initialize", { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "test", version: "0" } })) as {
      result?: { serverInfo?: { name?: string } };
    };
    assert.equal(init.result?.serverInfo?.name, "bot-bridge");
    const listed = (await call(2, "tools/list")) as { result?: { tools?: Array<{ name: string }> } };
    const names = (listed.result?.tools ?? []).map((tool) => tool.name);
    for (const name of ["list_projects", "send_to_project", "read_project_inbox", "share_artifact", "request_approval", "create_task", "update_task_status", "list_project_tasks"]) {
      assert.ok(names.includes(name), name);
    }
    const identity = (await call(3, "tools/call", { name: "export_identity", arguments: {} })) as { result?: { isError?: boolean; content?: Array<{ text: string }> } };
    assert.equal(identity.result?.isError, undefined);
    assert.match(identity.result?.content?.[0]?.text ?? "", /stdio-owner/);
  } finally {
    child.kill();
    await once(child, "exit").catch(() => undefined);
    lines.close();
    await relay.close();
  }
});
