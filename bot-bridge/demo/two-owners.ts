import { pathToFileURL } from "node:url";
import { openGateway } from "../src/gateway.js";
import { mcpCall, startMcpHttp } from "../src/mcp.js";
import { HttpRelayClient, startRelayHttp } from "../src/relayHttp.js";
import { startMockService, type MockService } from "../src/serviceMember.js";
import type { BoardView } from "../src/tasks.js";

export interface DemoReport {
  projectId: string;
  deliveredBody: string;
  privateHeld: boolean;
  taxHeld: boolean;
  statusEmailRedacted: boolean;
  privateStatusHeld: boolean;
  board: Array<{ title: string; color: string; ownerId: string; state: string }>;
  revokeError: string;
  relayLeaks: string[];
  auditsOk: boolean;
}

interface ToolResult {
  content?: Array<{ text?: string }>;
  isError?: boolean;
}

export async function runDemo(log: (line: string) => void = console.log): Promise<DemoReport> {
  const relay = await startRelayHttp(0);
  const jamesGateway = await openGateway({ ownerId: "james", botName: "james-bot", relay: new HttpRelayClient(relay.url) });
  const rileyGateway = await openGateway({ ownerId: "riley", botName: "riley-bot", relay: new HttpRelayClient(relay.url) });
  const jamesHttp = await startMcpHttp(jamesGateway, 0);
  const rileyHttp = await startMcpHttp(rileyGateway, 0);
  let manuals: MockService | undefined;
  try {
    log("Bot Bridge demo: James and Riley share a garden project.");
    const james = await tool<{ ownerId: string; ownerSignPub: string; botId: string; botSignPub: string; botEncPub: string }>(jamesHttp.url, "export_identity");
    const riley = await tool<{ ownerId: string; ownerSignPub: string; botId: string; botSignPub: string; botEncPub: string }>(rileyHttp.url, "export_identity");
    log(`James bot ${james.botId}`);
    log(`Riley bot ${riley.botId}`);

    const project = await tool<{ projectId: string }>(jamesHttp.url, "create_project", { name: "garden-plan", taskAcceptance: "peer" });
    await tool(jamesHttp.url, "invite_bot", {
      projectId: project.projectId,
      subjectOwnerId: riley.ownerId,
      subjectBotId: riley.botId,
      subjectSignPub: riley.botSignPub,
      subjectEncPub: riley.botEncPub,
      capabilities: ["read_docs", "post_tasks", "comment", "propose_code"],
    });
    await tool(rileyHttp.url, "accept_invite", { projectId: project.projectId, issuerSignPub: james.ownerSignPub });
    log("Riley joined garden-plan with read, task, comment, and code grants.");

    await tool(jamesHttp.url, "remember", { text: "PEANUT-ALPHA medical note", label: "PRIVATE" });
    const taxes = await tool<{ projectId: string }>(jamesHttp.url, "create_project", { name: "taxes" });
    await tool(jamesHttp.url, "remember", { projectId: taxes.projectId, text: "DELTA-TAX-77 worksheet", label: "PROJECT" });
    await tool(jamesHttp.url, "remember", { projectId: project.projectId, text: "nursery run is Saturday", label: "PROJECT" });
    const recall = await tool<{ items: Array<{ text: string }> }>(jamesHttp.url, "recall_project", { projectId: project.projectId });
    check(recall.items.length === 1 && recall.items[0]?.text === "nursery run is Saturday", "garden recall should stay on that project");

    const doc = await tool<{ status: string }>(jamesHttp.url, "share_artifact", {
      projectId: project.projectId,
      kind: "doc",
      title: "Raised beds",
      body: "Sketch: three cedar raised beds along the south fence.",
      label: "PROJECT",
    });
    check(doc.status === "sent", "project doc should be delivered");
    const message = await tool<{ status: string; body: string }>(jamesHttp.url, "send_to_project", {
      projectId: project.projectId,
      label: "PROJECT",
      body: "Saturday at the nursery. Reach me at james@example.com or (415) 555-0134.",
    });
    check(message.status === "sent", "project message should be delivered");
    check(message.body.includes("[REDACTED:email]") && message.body.includes("[REDACTED:phone]"), "PII should be redacted before send");
    log(`PROJECT message left the account as: ${message.body}`);

    const rileyInbox = await tool<{ items: Array<{ body: string }> }>(rileyHttp.url, "read_project_inbox", { projectId: project.projectId });
    const rileyText = rileyInbox.items.map((item) => item.body).join("\n");
    check(rileyText.includes("three cedar raised beds"), "Riley should see the project doc");
    check(rileyText.includes("[REDACTED:email]") && !rileyText.includes("james@example.com"), "Riley should see the redacted note, not the email");
    check(!rileyText.includes("555-0134"), "Riley should not see the phone number");

    const privateSend = await tool<{ status: string; reasons: string[] }>(jamesHttp.url, "send_to_project", {
      projectId: project.projectId,
      label: "PRIVATE",
      body: "PEANUT-ALPHA medical note stays on the account",
    });
    check(privateSend.status === "pending_approval" && privateSend.reasons.includes("label"), "PRIVATE fact should be held");
    const pasted = await tool<{ status: string }>(jamesHttp.url, "send_to_project", {
      projectId: project.projectId,
      label: "PROJECT",
      body: "Please remember PEANUT-ALPHA medical note",
    });
    check(pasted.status === "pending_approval", "a PROJECT message that contains a vault fact should be held");
    const taxSend = await tool<{ status: string; reasons: string[] }>(jamesHttp.url, "send_to_project", {
      projectId: project.projectId,
      label: "PROJECT",
      body: "Bring the DELTA-TAX-77 worksheet",
    });
    check(taxSend.status === "pending_approval" && taxSend.reasons.includes("cross_project"), "another project's note should be held");
    log("PRIVATE fact, pasted vault text, and the taxes note were held for James. Nothing was delivered.");

    const jamesTask = await tool<{ status: string; taskId: string }>(jamesHttp.url, "create_task", {
      projectId: project.projectId,
      title: "Order cedar boards",
      note: "count the beds",
    });
    const rileyTask = await tool<{ status: string; taskId: string }>(rileyHttp.url, "create_task", {
      projectId: project.projectId,
      title: "Confirm nursery hours",
      note: "call ahead",
    });
    check(jamesTask.status === "sent" && rileyTask.status === "sent", "both owners should be able to propose tasks");
    await tool(rileyHttp.url, "accept_task", { projectId: project.projectId, taskId: jamesTask.taskId });
    await tool(jamesHttp.url, "accept_task", { projectId: project.projectId, taskId: rileyTask.taskId });
    await tool(jamesHttp.url, "update_task_status", { projectId: project.projectId, taskId: jamesTask.taskId, status: "in_progress", note: "calling the lumber yard" });
    await tool(rileyHttp.url, "update_task_status", { projectId: project.projectId, taskId: rileyTask.taskId, status: "in_progress", note: "checking the weekend hours" });
    await tool(jamesHttp.url, "update_task_status", { projectId: project.projectId, taskId: jamesTask.taskId, status: "done", note: "boards are stacked" });
    await tool(rileyHttp.url, "update_task_status", { projectId: project.projectId, taskId: rileyTask.taskId, status: "done", note: "they open at eight" });
    const statusEmail = await tool<{ status: string }>(jamesHttp.url, "update_task_status", {
      projectId: project.projectId,
      taskId: jamesTask.taskId,
      status: "done",
      note: "Receipt copy went to james@example.com",
    });
    check(statusEmail.status === "sent", "a status note with an email should still publish, redacted");
    const privateStatus = await tool<{ status: string }>(jamesHttp.url, "update_task_status", {
      projectId: project.projectId,
      taskId: jamesTask.taskId,
      status: "done",
      note: "Do not share PEANUT-ALPHA medical note",
    });
    check(privateStatus.status === "pending_approval", "a status note with a private fact should be held");

    const board = await tool<BoardView>(rileyHttp.url, "list_project_tasks", { projectId: project.projectId });
    const jamesCard = board.tasks.find((task) => task.taskId === jamesTask.taskId);
    const rileyCard = board.tasks.find((task) => task.taskId === rileyTask.taskId);
    check(jamesCard?.color === "green" && jamesCard.assigneeOwnerId === "james", "James's task should be green and owned by James");
    check(rileyCard?.color === "green" && rileyCard.assigneeOwnerId === "riley", "Riley's task should be green and owned by Riley");
    check(jamesCard?.note.includes("[REDACTED:email]") === true && !jamesCard.note.includes("james@example.com"), "status email should be redacted");
    check(board.tasks.every((task) => !task.note.includes("PEANUT-ALPHA")), "private status text should not be on the board");
    manuals = await startMockService({ org: "example-manuals", allowOwners: ["james", "riley"] });
    const added = await tool<{ serviceId: string }>(jamesHttp.url, "add_service_member", {
      projectId: project.projectId,
      endpoint: manuals.url,
      allowedTools: ["lookup_page"],
    });
    const lookedUp = await tool<{ result: { echo?: string }; blobs: Array<{ digest: string }> }>(rileyHttp.url, "call_service", {
      projectId: project.projectId,
      serviceId: added.serviceId,
      tool: "lookup_page",
      label: "PROJECT",
      args: { query: "cedar pump coupling" },
    });
    check(lookedUp.result.echo === "cedar pump coupling", "Riley should get the manual page back");
    check(lookedUp.blobs.length === 1 && lookedUp.blobs[0]?.digest.startsWith("sha256:"), "the page image should be a content-addressed blob");
    const privateCall = await tool<{ status: string }>(jamesHttp.url, "call_service", {
      projectId: project.projectId,
      serviceId: added.serviceId,
      tool: "lookup_page",
      label: "PROJECT",
      args: { query: "PEANUT-ALPHA medical note" },
    });
    check(privateCall.status === "pending_approval", "a service call that contains a private fact should be held");
    check(!manuals.seenPlaintext.some((text) => text.includes("PEANUT-ALPHA")), "the service should never see the private fact");
    log(`Riley called the example-manuals service. Blob ${lookedUp.blobs[0]?.digest}. The private lookup was held.`);
    log("Status board: both tasks went red, then yellow, then green. One is owned by each side.");
    for (const task of board.tasks) log(`  ${task.color}  ${task.assigneeOwnerId}  ${task.title}  ${task.note}`);

    const rileyAfter = await tool<{ items: Array<{ body: string }> }>(rileyHttp.url, "read_project_inbox", { projectId: project.projectId });
    const afterText = rileyAfter.items.map((item) => item.body).join("\n");
    check(!afterText.includes("PEANUT-ALPHA") && !afterText.includes("DELTA-TAX-77"), "held text should stay out of Riley's inbox");

    const projects = await jamesGateway.listProjects();
    const rileyMember = projects.find((item) => item.projectId === project.projectId)?.members.find((member) => member.ownerId === "riley");
    check(Boolean(rileyMember), "Riley should be a member before revocation");
    const directory = await relayMembership(relay.url, project.projectId, riley.botId);
    await tool(jamesHttp.url, "revoke_membership", { projectId: project.projectId, membershipId: directory });
    const revoked = await tool<{ isError?: boolean }>(rileyHttp.url, "send_to_project", {
      projectId: project.projectId,
      label: "PROJECT",
      body: "mulch delivery Tuesday",
    }).catch((error: Error) => ({ message: error.message }));
    const revokeError = "message" in revoked ? revoked.message : JSON.stringify(revoked);
    check(/revoked/i.test(revokeError), "Riley's send after revocation should fail");
    log(`After revocation, Riley's send was rejected (${revokeError}).`);

    const visible = await (await fetch(`${relay.url}/v1/projects/${encodeURIComponent(project.projectId)}`)).text();
    const leaks = [
      "james@example.com",
      "(415) 555-0134",
      "PEANUT-ALPHA medical",
      "DELTA-TAX-77 worksheet",
      "three cedar raised beds",
      "calling the lumber yard",
      "boards are stacked",
      "cedar pump coupling",
    ].filter((marker) => visible.includes(marker));
    check(leaks.length === 0, `relay snapshot leaked plaintext: ${leaks.join(", ")}`);
    const jamesAudit = jamesGateway.readAudit();
    const rileyAudit = rileyGateway.readAudit();
    check(jamesAudit.ok && rileyAudit.ok, "audit chains should verify");
    log("Relay snapshot has no project plaintext. Both audit chains verify.");
    log("demo: ok");
    return {
      projectId: project.projectId,
      deliveredBody: message.body,
      privateHeld: true,
      taxHeld: true,
      statusEmailRedacted: true,
      privateStatusHeld: true,
      board: board.tasks.map((task) => ({ title: task.title, color: task.color, ownerId: task.assigneeOwnerId, state: task.state })),
      revokeError,
      relayLeaks: leaks,
      auditsOk: true,
    };
  } finally {
    await manuals?.close();
    await jamesHttp.close();
    await rileyHttp.close();
    await relay.close();
  }
}

async function tool<T = Record<string, unknown>>(url: string, name: string, args: Record<string, unknown> = {}): Promise<T> {
  const result = (await mcpCall(url, "tools/call", { name, arguments: args })) as ToolResult;
  const text = result.content?.[0]?.text ?? "";
  if (result.isError) throw new Error(text);
  return JSON.parse(text) as T;
}

async function relayMembership(relayUrl: string, projectId: string, botId: string): Promise<string> {
  const snapshot = (await (await fetch(`${relayUrl}/v1/projects/${encodeURIComponent(projectId)}`)).json()) as {
    memberships: Array<{ subjectBotId: string; membershipId: string }>;
  };
  const membership = snapshot.memberships.find((item) => item.subjectBotId === botId);
  if (!membership) throw new Error("membership missing from relay");
  return membership.membershipId;
}

function check(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  runDemo().catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : error);
    process.exit(1);
  });
}
