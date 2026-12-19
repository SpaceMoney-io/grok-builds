import assert from "node:assert/strict";
import { test } from "node:test";
import { openGateway } from "../src/gateway.js";
import { startMcpHttp } from "../src/mcp.js";
import { HttpRelayClient, startRelayHttp } from "../src/relayHttp.js";
import { shareProject } from "./helpers.js";

test("both owners see a live red yellow green board from their own gateway", { timeout: 15_000 }, async () => {
  const relay = await startRelayHttp(0);
  const james = await openGateway({ ownerId: "james", botName: "james-bot", relay: new HttpRelayClient(relay.url) });
  const riley = await openGateway({ ownerId: "riley", botName: "riley-bot", relay: new HttpRelayClient(relay.url) });
  const jamesHttp = await startMcpHttp(james, 0);
  const rileyHttp = await startMcpHttp(riley, 0);
  try {
    const shared = await shareProject(james, riley, ["post_tasks", "comment"], { taskAcceptance: "open" });
    const page = await fetch(`${jamesHttp.url}/`);
    const html = await page.text();
    assert.equal(page.status, 200);
    assert.match(html, /Project status/);
    assert.match(html, /EventSource/);
    assert.match(html, /#cfff7f/i);
    assert.match(html, /Not started/);
    assert.match(html, /snapshot/);

    const created = await james.createTask({ projectId: shared.projectId, title: "Stake the tomatoes", note: "use the cedar" });
    assert.equal(created.status, "sent");
    if (created.status !== "sent" || !created.taskId) return;

    const stream = await fetch(`${rileyHttp.url}/board/events?projectId=${encodeURIComponent(shared.projectId)}`);
    assert.equal(stream.headers.get("content-type"), "text/event-stream");
    const reader = stream.body!.getReader();
    const decoder = new TextDecoder();
    let buffered = "";
    const nextBoard = async () => {
      for (;;) {
        while (!buffered.includes("\n\n")) {
          const chunk = await reader.read();
          assert.equal(chunk.done, false);
          buffered += decoder.decode(chunk.value, { stream: true });
        }
        const split = buffered.indexOf("\n\n");
        const raw = buffered.slice(0, split);
        buffered = buffered.slice(split + 2);
        const data = raw.split("\n").find((line) => line.startsWith("data: "));
        if (!data) continue;
        return JSON.parse(data.slice("data: ".length)) as { tasks: Array<{ taskId: string; color: string; state: string }> };
      }
    };

    const initial = await nextBoard();
    assert.equal(initial.tasks.find((task) => task.taskId === created.taskId)?.color, "red");
    await james.updateTaskStatus({ projectId: shared.projectId, taskId: created.taskId, status: "in_progress", note: "tying the stems" });
    let sawYellow = false;
    for (let attempt = 0; attempt < 8 && !sawYellow; attempt += 1) {
      const board = await nextBoard();
      sawYellow = board.tasks.some((task) => task.taskId === created.taskId && task.color === "yellow");
    }
    assert.equal(sawYellow, true);

    const listed = await fetch(`${rileyHttp.url}/board/tasks?projectId=${encodeURIComponent(shared.projectId)}`);
    const json = (await listed.json()) as { tasks: Array<{ title: string; note: string }> };
    assert.equal(json.tasks[0]?.title, "Stake the tomatoes");
    assert.match(json.tasks[0]?.note ?? "", /tying the stems/);
    const visible = await (await fetch(`${relay.url}/v1/projects/${encodeURIComponent(shared.projectId)}`)).text();
    assert.equal(visible.includes("Stake the tomatoes"), false);
    assert.equal(visible.includes("tying the stems"), false);
  } finally {
    await jamesHttp.close();
    await rileyHttp.close();
    await relay.close();
  }
});
