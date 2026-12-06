import type { IncomingMessage, ServerResponse } from "node:http";
import { LIMITS } from "./constants.js";
import { BridgeError, isBridgeError } from "./errors.js";
import type { Gateway } from "./gateway.js";
import { isRecord } from "./util.js";

/** Local owner dashboard. Plaintext is produced by this gateway, never by the relay. */
export function dashboardHtml(): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Project status</title>
  <style>
    :root { color-scheme: light; --ink: #1c1915; --muted: #5c564c; --line: #e4ddd2; --paper: #f7f4ee; --card: #fffdf9; }
    * { box-sizing: border-box; }
    body { margin: 0; font: 15px/1.45 "Iowan Old Style", Palatino, Georgia, serif; color: var(--ink); background: var(--paper); }
    header, main { width: min(1100px, calc(100% - 32px)); margin: 0 auto; }
    header { padding: 28px 0 8px; }
    h1 { font-size: 1.8rem; margin: 0 0 6px; }
    p.lede { margin: 0; color: var(--muted); max-width: 62ch; }
    form.add { display: grid; gap: 8px; grid-template-columns: 1.4fr 1.6fr 1fr auto; margin: 18px 0; }
    input, select, button, textarea { font: inherit; color: inherit; }
    input, select, textarea { border: 1px solid var(--line); background: white; border-radius: 8px; padding: 8px 10px; }
    button { border: 0; border-radius: 8px; padding: 8px 12px; background: #243124; color: #f7f4ee; cursor: pointer; }
    button.ghost { background: transparent; color: var(--ink); border: 1px solid var(--line); }
    .columns { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; align-items: start; }
    section { background: transparent; }
    section h2 { font-size: 0.95rem; margin: 0 0 8px; display: flex; gap: 8px; align-items: center; }
    .swatch { width: 0.75rem; height: 0.75rem; border-radius: 99px; display: inline-block; }
    .swatch.red { background: #c23b3b; } .swatch.yellow { background: #e0a100; } .swatch.green { background: #2f8f4e; }
    article { background: var(--card); border: 1px solid var(--line); border-left-width: 6px; border-radius: 12px; padding: 12px; margin: 0 0 10px; }
    article.red { border-left-color: #c23b3b; } article.yellow { border-left-color: #e0a100; } article.green { border-left-color: #2f8f4e; }
    article h3 { margin: 0 0 4px; font-size: 1.05rem; }
    .meta, .note { color: var(--muted); margin: 0 0 8px; }
    .badge { display: inline-block; font-size: 0.75rem; letter-spacing: 0.02em; text-transform: uppercase; border: 1px solid var(--line); border-radius: 99px; padding: 1px 7px; margin-left: 6px; }
    .row { display: flex; flex-wrap: wrap; gap: 6px; }
    .error { color: #8d1d1d; min-height: 1.2em; }
    footer { color: var(--muted); font-size: 0.85rem; padding: 8px 0 32px; }
    @media (max-width: 800px) {
      form.add, .columns { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <header>
    <h1>Project status</h1>
    <p class="lede" id="lede">Red is not started or blocked, yellow is in progress, and green is done. Notes are project-level and filtered before they leave this account.</p>
    <p class="error" id="error" role="status"></p>
    <form class="add" id="add">
      <input name="title" required maxlength="200" placeholder="Task title" aria-label="Task title">
      <input name="note" maxlength="2000" placeholder="Note" aria-label="Note">
      <select name="assigneeBotId" aria-label="Assign to"></select>
      <button type="submit">Propose task</button>
    </form>
  </header>
  <main class="columns">
    <section><h2><span class="swatch red"></span>Red</h2><div id="red"></div></section>
    <section><h2><span class="swatch yellow"></span>Yellow</h2><div id="yellow"></div></section>
    <section><h2><span class="swatch green"></span>Green</h2><div id="green"></div></section>
  </main>
  <footer id="foot"></footer>
  <script>
    const params = new URLSearchParams(location.search);
    let projectId = params.get("project");
    const errorNode = document.querySelector("#error");
    function showError(error) { errorNode.textContent = error ? String(error) : ""; }
    async function api(path, options) {
      const response = await fetch(path, options);
      const body = await response.json().catch(() => ({}));
      if (!response.ok || body.error) throw new Error(body.message || body.error || response.statusText);
      return body;
    }
    function render(board) {
      document.querySelector("#foot").textContent = board.taskAcceptance === "peer"
        ? "A task proposed by one owner stays red until the other owner accepts it. Decrypted on this gateway; the relay stores ciphertext only."
        : "This project accepts tasks immediately. Decrypted on this gateway; the relay stores ciphertext only.";
      const select = document.querySelector("select[name=assigneeBotId]");
      const chosen = select.value;
      select.replaceChildren();
      for (const member of board.members) {
        const option = document.createElement("option");
        option.value = member.botId;
        option.textContent = member.ownerId + " · " + member.botId.slice(0, 8);
        if (member.botId === (chosen || board.self.botId)) option.selected = true;
        select.appendChild(option);
      }
      for (const color of ["red", "yellow", "green"]) {
        const column = document.querySelector("#" + color);
        column.replaceChildren();
        for (const task of board.tasks.filter((item) => item.color === color)) {
          column.appendChild(card(board, task));
        }
      }
    }
    function card(board, task) {
      const article = document.createElement("article");
      article.className = task.color;
      const title = document.createElement("h3");
      title.textContent = task.title;
      if (task.acceptance === "pending") {
        const badge = document.createElement("span");
        badge.className = "badge";
        badge.textContent = "Awaiting acceptance";
        title.appendChild(badge);
      }
      const meta = document.createElement("p");
      meta.className = "meta";
      const when = new Date(task.updatedAt);
      meta.textContent = "Owner " + task.assigneeOwnerId + " · " + task.state.replaceAll("_", " ") + " · " + when.toLocaleString();
      const note = document.createElement("p");
      note.className = "note";
      note.textContent = task.note || "No note yet.";
      article.append(title, meta, note);
      const row = document.createElement("div");
      row.className = "row";
      const mine = task.assigneeOwnerId === board.self.ownerId;
      const canStatus = board.self.admin || board.self.capabilities.includes("manage_tasks") || mine;
      if (task.acceptance === "pending" && task.proposerOwnerId !== board.self.ownerId) {
        const accept = document.createElement("button");
        accept.type = "button";
        accept.textContent = "Accept";
        accept.addEventListener("click", () => run(() => api("/board/tasks/" + encodeURIComponent(task.taskId) + "/accept", {
          method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ projectId })
        })));
        row.appendChild(accept);
      }
      if (canStatus && task.acceptance === "accepted") {
        const status = document.createElement("select");
        status.setAttribute("aria-label", "Status for " + task.title);
        for (const value of ["not_started", "blocked", "in_progress", "done"]) {
          const option = document.createElement("option");
          option.value = value;
          option.textContent = value.replaceAll("_", " ");
          if (value === task.state) option.selected = true;
          status.appendChild(option);
        }
        const noteInput = document.createElement("input");
        noteInput.placeholder = "Update note";
        noteInput.setAttribute("aria-label", "Update note for " + task.title);
        noteInput.value = task.note;
        const save = document.createElement("button");
        save.type = "button";
        save.textContent = "Update";
        save.addEventListener("click", () => run(() => api("/board/tasks/" + encodeURIComponent(task.taskId) + "/status", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ projectId, status: status.value, note: noteInput.value })
        })));
        row.append(status, noteInput, save);
      }
      const assign = document.createElement("select");
      assign.setAttribute("aria-label", "Reassign " + task.title);
      for (const member of board.members) {
        const option = document.createElement("option");
        option.value = member.botId;
        option.textContent = member.ownerId;
        if (member.botId === task.assigneeBotId) option.selected = true;
        assign.appendChild(option);
      }
      const reassign = document.createElement("button");
      reassign.type = "button";
      reassign.className = "ghost";
      reassign.textContent = "Reassign";
      reassign.addEventListener("click", () => run(() => api("/board/tasks/" + encodeURIComponent(task.taskId), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ projectId, assigneeBotId: assign.value })
      })));
      row.append(assign, reassign);
      article.appendChild(row);
      return article;
    }
    async function run(work) {
      showError("");
      try { await work(); } catch (error) { showError(error.message || error); }
    }
    async function start() {
      if (!projectId) {
        const listing = await api("/board/tasks");
        const projects = listing.projects || [];
        if (projects.length === 0) {
          document.querySelector("#lede").textContent = "No shared projects on this gateway yet.";
          return;
        }
        location.search = "?project=" + encodeURIComponent(projects[0].projectId);
        return;
      }
      const source = new EventSource("/board/events?projectId=" + encodeURIComponent(projectId));
      source.onmessage = (event) => {
        render(JSON.parse(event.data));
        showError("");
      };
      source.onerror = () => showError("Live updates paused. Reload to reconnect.");
      document.querySelector("#add").addEventListener("submit", (event) => {
        event.preventDefault();
        const data = new FormData(event.target);
        run(async () => {
          await api("/board/tasks", {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({
              projectId,
              title: String(data.get("title") || ""),
              note: String(data.get("note") || ""),
              assigneeBotId: String(data.get("assigneeBotId") || "")
            })
          });
          event.target.reset();
        });
      });
    }
    start().catch((error) => showError(error.message || error));
  </script>
</body>
</html>`;
}

export async function handleBoardRequest(
  gateway: Gateway,
  req: IncomingMessage,
  res: ServerResponse,
  url: URL,
): Promise<boolean> {
  try {
    if (req.method === "GET" && (url.pathname === "/" || url.pathname === "/board")) {
      const html = dashboardHtml();
      res.writeHead(200, {
        "content-type": "text/html; charset=utf-8",
        "content-length": Buffer.byteLength(html),
        "x-content-type-options": "nosniff",
      });
      res.end(html);
      return true;
    }
    if (req.method === "GET" && url.pathname === "/board/tasks") {
      const projectId = url.searchParams.get("projectId");
      if (!projectId) {
        send(res, 200, { projects: await gateway.listProjects() });
        return true;
      }
      send(res, 200, await gateway.listProjectTasks(projectId));
      return true;
    }
    if (req.method === "GET" && url.pathname === "/board/events") {
      const projectId = url.searchParams.get("projectId");
      if (!projectId) throw new BridgeError("bad_request", "projectId is required");
      gateway.watchProject(projectId);
      res.writeHead(200, {
        "content-type": "text/event-stream",
        "cache-control": "no-cache",
        connection: "keep-alive",
      });
      const initial = await gateway.listProjectTasks(projectId);
      res.write(`data: ${JSON.stringify(initial)}\n\n`);
      const stop = gateway.onBoard((id, board) => {
        if (id === projectId) res.write(`data: ${JSON.stringify(board)}\n\n`);
      });
      const timer = setInterval(() => res.write(`: ping\n\n`), 15000);
      req.on("close", () => {
        clearInterval(timer);
        stop();
      });
      return true;
    }
    const accept = url.pathname.match(/^\/board\/tasks\/([^/]+)\/accept$/);
    const status = url.pathname.match(/^\/board\/tasks\/([^/]+)\/status$/);
    const edit = url.pathname.match(/^\/board\/tasks\/([^/]+)$/);
    if (req.method === "POST" && url.pathname === "/board/tasks") {
      const body = await readJson(req);
      send(res, 200, await gateway.createTask(asTaskCreate(body)));
      return true;
    }
    if (req.method === "POST" && accept) {
      const body = await readJson(req);
      send(res, 200, await gateway.acceptTask(need(body, "projectId"), decodeURIComponent(accept[1] ?? "")));
      return true;
    }
    if (req.method === "POST" && status) {
      const body = await readJson(req);
      send(res, 200, await gateway.updateTaskStatus({
        projectId: need(body, "projectId"),
        taskId: decodeURIComponent(status[1] ?? ""),
        status: need(body, "status"),
        note: typeof body.note === "string" ? body.note : undefined,
      }));
      return true;
    }
    if (req.method === "POST" && edit && edit[1] !== undefined) {
      const body = await readJson(req);
      send(res, 200, await gateway.editTask({
        projectId: need(body, "projectId"),
        taskId: decodeURIComponent(edit[1]),
        title: typeof body.title === "string" ? body.title : undefined,
        note: typeof body.note === "string" ? body.note : undefined,
        assigneeBotId: typeof body.assigneeBotId === "string" ? body.assigneeBotId : undefined,
      }));
      return true;
    }
    return false;
  } catch (error) {
    const coded = isBridgeError(error) ? error : new BridgeError("bad_request", error instanceof Error ? error.message : "request failed");
    send(res, coded.code === "not_found" ? 404 : 400, { error: coded.code, message: coded.message });
    return true;
  }
}

function asTaskCreate(body: Record<string, unknown>): {
  projectId: string;
  title: string;
  note?: string;
  assigneeBotId?: string;
} {
  return {
    projectId: need(body, "projectId"),
    title: need(body, "title"),
    note: typeof body.note === "string" ? body.note : undefined,
    assigneeBotId: typeof body.assigneeBotId === "string" && body.assigneeBotId.length > 0 ? body.assigneeBotId : undefined,
  };
}

function need(body: Record<string, unknown>, key: string): string {
  const value = body[key];
  if (typeof value !== "string" || value.length === 0) throw new BridgeError("bad_request", `${key} is required`);
  return value;
}

function send(res: ServerResponse, status: number, body: unknown): void {
  const data = JSON.stringify(body);
  res.writeHead(status, { "content-type": "application/json", "content-length": Buffer.byteLength(data) });
  res.end(data);
}

function readJson(req: IncomingMessage): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    let size = 0;
    req.on("data", (chunk: Buffer) => {
      size += chunk.length;
      if (size > LIMITS.httpBody) {
        reject(new BridgeError("too_large", "request body is too large"));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      try {
        const parsed = JSON.parse(Buffer.concat(chunks).toString("utf8"));
        if (!isRecord(parsed)) throw new BridgeError("bad_request", "body must be an object");
        resolve(parsed);
      } catch (error) {
        reject(error instanceof BridgeError ? error : new BridgeError("bad_request", "body must be JSON"));
      }
    });
    req.on("error", reject);
  });
}
