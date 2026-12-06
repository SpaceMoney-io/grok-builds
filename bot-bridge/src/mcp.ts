import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { createInterface } from "node:readline";
import { LEVELS, LIMITS, VERSION } from "./constants.js";
import { handleBoardRequest } from "./dashboard.js";
import { isBridgeError } from "./errors.js";
import { Gateway } from "./gateway.js";
import { isRecord } from "./util.js";

const PROTOCOL_VERSIONS = ["2025-03-26", "2024-11-05"];

interface ToolSpec {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
  required: string[];
  optional: string[];
}

const levelSchema = { type: "string", enum: [...LEVELS] };

const TOOLS: ToolSpec[] = [
  {
    name: "list_projects",
    description: "List shared projects this bot belongs to, including capabilities. Does not return vault facts or other projects' private memory.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    required: [],
    optional: [],
  },
  {
    name: "send_to_project",
    description:
      "Send a message into a shared project. The owner gateway checks the sharing label, redacts PII, and holds anything that would leave its allowed level for human approval. The label defaults to SECRET, the most restrictive level, which is held instead of sent. Use PROJECT for ordinary project work.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        body: { type: "string" },
        label: levelSchema,
      },
      required: ["projectId", "body"],
      additionalProperties: false,
    },
    required: ["projectId", "body"],
    optional: ["label"],
  },
  {
    name: "read_project_inbox",
    description:
      "Decrypt and return project messages and artifacts this bot is allowed to see. Docs require read_docs. Revoked members do not receive new project epochs.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" } },
      required: ["projectId"],
      additionalProperties: false,
    },
    required: ["projectId"],
    optional: [],
  },
  {
    name: "share_artifact",
    description:
      "Share a project doc, task, comment, or code proposal. Requires the matching capability (docs are published by the project owner). Label defaults to SECRET and is held for approval unless it is PROJECT or PUBLIC.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        kind: { type: "string", enum: ["doc", "task", "comment", "code"] },
        title: { type: "string" },
        body: { type: "string" },
        label: levelSchema,
      },
      required: ["projectId", "kind", "title", "body"],
      additionalProperties: false,
    },
    required: ["projectId", "kind", "title", "body"],
    optional: ["label"],
  },
  {
    name: "request_approval",
    description:
      "List messages the gateway refused to send, or approve or deny one. Approval is a human decision on this owner's gateway. PII is still redacted if an item is released. Nothing in the queue has been sent.",
    inputSchema: {
      type: "object",
      properties: {
        approvalId: { type: "string" },
        decision: { type: "string", enum: ["approve", "deny"] },
      },
      additionalProperties: false,
    },
    required: [],
    optional: ["approvalId", "decision"],
  },
  {
    name: "export_identity",
    description: "Return this bot's public membership identity. Private keys are never included.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    required: [],
    optional: [],
  },
  {
    name: "create_project",
    description:
      "Create a project owned by this account. taskAcceptance is peer (the other owner must accept each new task) or open (tasks start immediately). The default is peer.",
    inputSchema: {
      type: "object",
      properties: { name: { type: "string" }, taskAcceptance: { type: "string", enum: ["peer", "open"] } },
      required: ["name"],
      additionalProperties: false,
    },
    required: ["name"],
    optional: ["taskAcceptance"],
  },
  {
    name: "create_task",
    description:
      "Propose a project status-board task. Status lives at the PROJECT level. The title and note go through the egress filter, so private facts and denied topics are held for approval and PII is redacted. With peer acceptance, the task stays unaccepted until the other owner accepts it.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        title: { type: "string" },
        note: { type: "string" },
        assigneeBotId: { type: "string" },
      },
      required: ["projectId", "title"],
      additionalProperties: false,
    },
    required: ["projectId", "title"],
    optional: ["note", "assigneeBotId"],
  },
  {
    name: "update_task_status",
    description:
      "Move a task between not_started (red), blocked (red), in_progress (yellow), and done (green). A bot can update tasks assigned to its owner. manage_tasks or the project owner can update any task. The note is filtered like any other project message.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        taskId: { type: "string" },
        status: { type: "string", enum: ["not_started", "blocked", "in_progress", "done"] },
        note: { type: "string" },
      },
      required: ["projectId", "taskId", "status"],
      additionalProperties: false,
    },
    required: ["projectId", "taskId", "status"],
    optional: ["note"],
  },
  {
    name: "list_project_tasks",
    description: "List the shared status board for a project: color, owner, last note, and timestamp. Decrypts on this gateway.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" } },
      required: ["projectId"],
      additionalProperties: false,
    },
    required: ["projectId"],
    optional: [],
  },
  {
    name: "accept_task",
    description: "Accept a task proposed by the other owner so it can move from red to yellow and green.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" }, taskId: { type: "string" } },
      required: ["projectId", "taskId"],
      additionalProperties: false,
    },
    required: ["projectId", "taskId"],
    optional: [],
  },
  {
    name: "edit_task",
    description: "Edit a task title or note, or reassign it to another member bot. Text is filtered before it leaves the account.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        taskId: { type: "string" },
        title: { type: "string" },
        note: { type: "string" },
        assigneeBotId: { type: "string" },
      },
      required: ["projectId", "taskId"],
      additionalProperties: false,
    },
    required: ["projectId", "taskId"],
    optional: ["title", "note", "assigneeBotId"],
  },
  {
    name: "set_task_acceptance",
    description: "Project owner only. peer requires the other owner to accept new tasks. open starts them immediately.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" }, taskAcceptance: { type: "string", enum: ["peer", "open"] } },
      required: ["projectId", "taskAcceptance"],
      additionalProperties: false,
    },
    required: ["projectId", "taskAcceptance"],
    optional: [],
  },
  {
    name: "add_service_member",
    description:
      "Register an organizational service endpoint in a project. The owner grants which of its tools visiting bots may call, and the maximum sharing label those calls may carry. The service is not an owner and does not receive the project key.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        endpoint: { type: "string" },
        allowedTools: { type: "array", items: { type: "string" } },
        receiveLabel: { type: "string", enum: ["PROJECT", "PUBLIC"] },
      },
      required: ["projectId", "endpoint"],
      additionalProperties: false,
    },
    required: ["projectId", "endpoint"],
    optional: ["allowedTools", "receiveLabel"],
  },
  {
    name: "list_service_members",
    description: "List service members granted on a project.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" } },
      required: ["projectId"],
      additionalProperties: false,
    },
    required: ["projectId"],
    optional: [],
  },
  {
    name: "remove_service_member",
    description: "Remove a service member from a project. Later calls are rejected.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" }, serviceId: { type: "string" } },
      required: ["projectId", "serviceId"],
      additionalProperties: false,
    },
    required: ["projectId", "serviceId"],
    optional: [],
  },
  {
    name: "call_service",
    description:
      "Call a tool on a service member. Arguments are labeled, filtered, and sealed to the service. The default label is SECRET, which is held for approval instead of sent. Use PROJECT for project work. Responses are audited. Page images come back as content-addressed blob refs.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        serviceId: { type: "string" },
        tool: { type: "string" },
        args: { type: "object" },
        label: levelSchema,
      },
      required: ["projectId", "serviceId", "tool", "args"],
      additionalProperties: false,
    },
    required: ["projectId", "serviceId", "tool", "args"],
    optional: ["label"],
  },
  {
    name: "invite_bot",
    description:
      "Invite another owner's bot into a project you own and grant capabilities: read_docs, post_tasks, comment, propose_code. Membership is signed by this owner.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        subjectOwnerId: { type: "string" },
        subjectBotId: { type: "string" },
        subjectSignPub: { type: "string" },
        subjectEncPub: { type: "string" },
        capabilities: { type: "array", items: { type: "string" } },
      },
      required: ["projectId", "subjectOwnerId", "subjectBotId", "subjectSignPub", "subjectEncPub", "capabilities"],
      additionalProperties: false,
    },
    required: ["projectId", "subjectOwnerId", "subjectBotId", "subjectSignPub", "subjectEncPub", "capabilities"],
    optional: [],
  },
  {
    name: "accept_invite",
    description:
      "Join a project after a person has checked the inviting owner's public key. The gateway pins that key and unwraps project keys addressed to this bot.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" }, issuerSignPub: { type: "string" } },
      required: ["projectId", "issuerSignPub"],
      additionalProperties: false,
    },
    required: ["projectId", "issuerSignPub"],
    optional: [],
  },
  {
    name: "revoke_membership",
    description: "Revoke a member. Their future project messages are rejected and the project keys rotate.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" }, membershipId: { type: "string" } },
      required: ["projectId", "membershipId"],
      additionalProperties: false,
    },
    required: ["projectId", "membershipId"],
    optional: [],
  },
  {
    name: "update_grants",
    description: "Replace a member's capabilities. Removing read_docs rotates the docs key. Replaying an older grant does not restore access.",
    inputSchema: {
      type: "object",
      properties: {
        projectId: { type: "string" },
        membershipId: { type: "string" },
        capabilities: { type: "array", items: { type: "string" } },
      },
      required: ["projectId", "membershipId", "capabilities"],
      additionalProperties: false,
    },
    required: ["projectId", "membershipId", "capabilities"],
    optional: [],
  },
  {
    name: "set_deny_topics",
    description: "Replace this owner's deny-topic list. A project or public message that mentions one is held for approval.",
    inputSchema: {
      type: "object",
      properties: { topics: { type: "array", items: { type: "string" } } },
      required: ["topics"],
      additionalProperties: false,
    },
    required: ["topics"],
    optional: [],
  },
  {
    name: "remember",
    description:
      "Store a fact. SECRET and PRIVATE go to the owner vault and never into project recall. PROJECT and PUBLIC are stored only on the named project. Outbound project messages that contain a vault fact or another project's memory are held.",
    inputSchema: {
      type: "object",
      properties: {
        text: { type: "string" },
        label: levelSchema,
        projectId: { type: "string" },
      },
      required: ["text"],
      additionalProperties: false,
    },
    required: ["text"],
    optional: ["label", "projectId"],
  },
  {
    name: "recall_project",
    description: "Return PROJECT and PUBLIC memory for one project. Vault facts and other projects are not included.",
    inputSchema: {
      type: "object",
      properties: { projectId: { type: "string" } },
      required: ["projectId"],
      additionalProperties: false,
    },
    required: ["projectId"],
    optional: [],
  },
  {
    name: "read_audit_log",
    description: "Return this owner's append-only audit log and whether its hash chain verifies. Entries store hashes, not message bodies.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    required: [],
    optional: [],
  },
  {
    name: "send_to_fleet",
    description:
      "Send to another bot on this same owner account. PRIVATE may cross. SECRET is held. Nothing is sent to the relay.",
    inputSchema: {
      type: "object",
      properties: {
        toBotId: { type: "string" },
        body: { type: "string" },
        label: levelSchema,
        fromBotId: { type: "string" },
      },
      required: ["toBotId", "body"],
      additionalProperties: false,
    },
    required: ["toBotId", "body"],
    optional: ["label", "fromBotId"],
  },
  {
    name: "read_fleet",
    description: "Read messages delivered to one bot in this owner's fleet.",
    inputSchema: {
      type: "object",
      properties: { botId: { type: "string" } },
      required: ["botId"],
      additionalProperties: false,
    },
    required: ["botId"],
    optional: [],
  },
  {
    name: "post_public",
    description:
      "Post to the public board. Only a PUBLIC label is delivered. The relay can read public posts. PII is still redacted.",
    inputSchema: {
      type: "object",
      properties: { body: { type: "string" }, label: levelSchema },
      required: ["body"],
      additionalProperties: false,
    },
    required: ["body"],
    optional: ["label"],
  },
  {
    name: "read_public",
    description: "Read signature-checked public posts. These are not end-to-end encrypted.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    required: [],
    optional: [],
  },
];

export async function dispatchTool(gateway: Gateway, name: string, args: Record<string, unknown>): Promise<unknown> {
  switch (name) {
    case "list_projects":
      return gateway.listProjects();
    case "send_to_project":
      return gateway.sendToProject({
        projectId: needString(args, "projectId"),
        body: needString(args, "body"),
        label: args.label,
      });
    case "read_project_inbox":
      return gateway.readInbox(needString(args, "projectId"));
    case "share_artifact":
      return gateway.shareArtifact({
        projectId: needString(args, "projectId"),
        kind: needString(args, "kind") as "doc" | "task" | "comment" | "code",
        title: needString(args, "title"),
        body: needString(args, "body"),
        label: args.label,
      });
    case "request_approval":
      return gateway.requestApproval({
        approvalId: optionalString(args, "approvalId"),
        decision: optionalDecision(args),
      });
    case "export_identity":
      return gateway.exportIdentity();
    case "create_project": {
      if (args.taskAcceptance !== undefined && args.taskAcceptance !== "peer" && args.taskAcceptance !== "open") {
        throw new Error("bad_request: taskAcceptance must be peer or open");
      }
      return gateway.createProject(needString(args, "name"), args.taskAcceptance === "open" ? "open" : "peer");
    }
    case "create_task":
      return gateway.createTask({
        projectId: needString(args, "projectId"),
        title: needString(args, "title"),
        note: optionalString(args, "note"),
        assigneeBotId: optionalString(args, "assigneeBotId"),
      });
    case "update_task_status":
      return gateway.updateTaskStatus({
        projectId: needString(args, "projectId"),
        taskId: needString(args, "taskId"),
        status: needString(args, "status"),
        note: optionalString(args, "note"),
      });
    case "list_project_tasks":
      return gateway.listProjectTasks(needString(args, "projectId"));
    case "accept_task":
      return gateway.acceptTask(needString(args, "projectId"), needString(args, "taskId"));
    case "edit_task":
      return gateway.editTask({
        projectId: needString(args, "projectId"),
        taskId: needString(args, "taskId"),
        title: optionalString(args, "title"),
        note: optionalString(args, "note"),
        assigneeBotId: optionalString(args, "assigneeBotId"),
      });
    case "set_task_acceptance": {
      const policy = needString(args, "taskAcceptance");
      if (policy !== "peer" && policy !== "open") throw new Error("bad_request: taskAcceptance must be peer or open");
      return gateway.setTaskAcceptance(needString(args, "projectId"), policy);
    }
    case "add_service_member": {
      if (args.receiveLabel !== undefined && args.receiveLabel !== "PROJECT" && args.receiveLabel !== "PUBLIC") {
        throw new Error("bad_request: receiveLabel must be PROJECT or PUBLIC");
      }
      return gateway.addServiceMember({
        projectId: needString(args, "projectId"),
        endpoint: needString(args, "endpoint"),
        allowedTools: args.allowedTools === undefined ? undefined : needStringArray(args, "allowedTools"),
        receiveLabel: args.receiveLabel === "PUBLIC" ? "PUBLIC" : args.receiveLabel === "PROJECT" ? "PROJECT" : undefined,
      });
    }
    case "list_service_members":
      return gateway.listServiceMembers(needString(args, "projectId"));
    case "remove_service_member":
      return gateway.removeServiceMember(needString(args, "projectId"), needString(args, "serviceId"));
    case "call_service": {
      const serviceArgs = args.args;
      if (!isRecord(serviceArgs)) throw new Error("bad_request: args must be an object");
      return gateway.callService({
        projectId: needString(args, "projectId"),
        serviceId: needString(args, "serviceId"),
        tool: needString(args, "tool"),
        args: serviceArgs,
        label: args.label,
      });
    }
    case "invite_bot":
      return gateway.invite({
        projectId: needString(args, "projectId"),
        subjectOwnerId: needString(args, "subjectOwnerId"),
        subjectBotId: needString(args, "subjectBotId"),
        subjectSignPub: needString(args, "subjectSignPub"),
        subjectEncPub: needString(args, "subjectEncPub"),
        capabilities: needStringArray(args, "capabilities"),
      });
    case "accept_invite":
      return gateway.acceptInvite({
        projectId: needString(args, "projectId"),
        issuerSignPub: needString(args, "issuerSignPub"),
      });
    case "revoke_membership":
      return gateway.revokeMembership(needString(args, "projectId"), needString(args, "membershipId"));
    case "update_grants":
      return gateway.updateGrants(
        needString(args, "projectId"),
        needString(args, "membershipId"),
        needStringArray(args, "capabilities"),
      );
    case "set_deny_topics":
      return gateway.setDenyTopics(needStringArray(args, "topics"));
    case "remember":
      return gateway.remember({
        text: needString(args, "text"),
        label: args.label,
        projectId: optionalString(args, "projectId") ?? null,
      });
    case "recall_project":
      return gateway.recallProject(needString(args, "projectId"));
    case "read_audit_log":
      return { verification: gateway.readAudit(), entries: gateway.auditEntries() };
    case "send_to_fleet":
      return gateway.sendToFleet({
        toBotId: needString(args, "toBotId"),
        body: needString(args, "body"),
        label: args.label,
        fromBotId: optionalString(args, "fromBotId"),
      });
    case "read_fleet":
      return { messages: gateway.readFleet(needString(args, "botId")) };
    case "post_public":
      return gateway.postPublic({ body: needString(args, "body"), label: args.label });
    case "read_public":
      return gateway.readPublic();
    default:
      throw new Error(`unknown tool ${name}`);
  }
}

export async function handleMcpMessage(gateway: Gateway, message: unknown): Promise<Record<string, unknown> | null> {
  if (!isRecord(message)) {
    return { jsonrpc: "2.0", id: null, error: { code: -32700, message: "parse error" } };
  }
  const id = "id" in message ? message.id : undefined;
  const method = message.method;
  if (typeof method !== "string") {
    return rpcError(id, -32600, "invalid request");
  }
  if (id === undefined) return null;
  try {
    if (method === "initialize") {
      const params = isRecord(message.params) ? message.params : {};
      const requested = typeof params.protocolVersion === "string" ? params.protocolVersion : PROTOCOL_VERSIONS[0];
      const protocolVersion = PROTOCOL_VERSIONS.includes(requested) ? requested : PROTOCOL_VERSIONS[0];
      return rpcResult(id, {
        protocolVersion,
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: "bot-bridge", version: VERSION },
      });
    }
    if (method === "ping") return rpcResult(id, {});
    if (method === "tools/list") {
      return rpcResult(id, {
        tools: TOOLS.map((tool) => ({
          name: tool.name,
          description: tool.description,
          inputSchema: tool.inputSchema,
        })),
      });
    }
    if (method === "resources/list") return rpcResult(id, { resources: [] });
    if (method === "prompts/list") return rpcResult(id, { prompts: [] });
    if (method === "tools/call") {
      const params = isRecord(message.params) ? message.params : {};
      const name = params.name;
      if (typeof name !== "string") return rpcError(id, -32602, "tool name is required");
      const spec = TOOLS.find((tool) => tool.name === name);
      if (!spec) {
        return rpcResult(id, { content: [{ type: "text", text: `unknown tool ${name}` }], isError: true });
      }
      const args = params.arguments === undefined ? {} : params.arguments;
      if (!isRecord(args)) return rpcError(id, -32602, "tool arguments must be an object");
      const unknown = Object.keys(args).filter((key) => !spec.required.includes(key) && !spec.optional.includes(key));
      if (unknown.length > 0) {
        return rpcResult(id, {
          content: [{ type: "text", text: `unexpected arguments: ${unknown.join(", ")}` }],
          isError: true,
        });
      }
      const result = await dispatchTool(gateway, name, args);
      return rpcResult(id, { content: [{ type: "text", text: JSON.stringify(result) }] });
    }
    return rpcError(id, -32601, `method not found: ${method}`);
  } catch (error) {
    const text = isBridgeError(error) ? `${error.code}: ${error.message}` : "tool failed";
    return rpcResult(id, { content: [{ type: "text", text }], isError: true });
  }
}

export function startStdioMcp(gateway: Gateway): void {
  const lines = createInterface({ input: process.stdin });
  lines.on("line", (line) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    void (async () => {
      let message: unknown;
      try {
        message = JSON.parse(trimmed);
      } catch {
        writeStdout({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "parse error" } });
        return;
      }
      const response = await handleMcpMessage(gateway, message);
      if (response) writeStdout(response);
    })();
  });
}

export interface McpHttp {
  url: string;
  port: number;
  close(): Promise<void>;
}

export function startMcpHttp(gateway: Gateway, port = 0): Promise<McpHttp> {
  const server = createServer((req, res) => {
    void handleHttp(gateway, req, res);
  });
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", () => {
      const address = server.address() as AddressInfo;
      resolve({
        url: `http://127.0.0.1:${address.port}`,
        port: address.port,
        close: () =>
          new Promise<void>((done, fail) => {
            server.closeAllConnections();
            server.close((error) => (error ? fail(error) : done()));
          }),
      });
    });
  });
}

export async function mcpCall(url: string, method: string, params?: unknown, id = 1): Promise<unknown> {
  const response = await fetch(`${url}/mcp`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
  });
  const body = (await response.json()) as { result?: unknown; error?: { message: string } };
  if (body.error) throw new Error(body.error.message);
  return body.result;
}

async function handleHttp(gateway: Gateway, req: IncomingMessage, res: ServerResponse): Promise<void> {
  const url = new URL(req.url ?? "/", "http://127.0.0.1");
  if (await handleBoardRequest(gateway, req, res, url)) return;
  if (req.method === "GET" && url.pathname === "/health") {
    return send(res, 200, { ok: true, server: "bot-bridge", version: VERSION });
  }
  if (req.method === "GET" && url.pathname === "/identity") {
    return send(res, 200, gateway.exportIdentity());
  }
  if (req.method === "POST" && url.pathname === "/mcp") {
    const raw = await readBody(req);
    let message: unknown;
    try {
      message = JSON.parse(raw);
    } catch {
      return send(res, 400, { jsonrpc: "2.0", id: null, error: { code: -32700, message: "parse error" } });
    }
    const response = await handleMcpMessage(gateway, message);
    return send(res, 200, response ?? { jsonrpc: "2.0" });
  }
  return send(res, 404, { error: "not_found" });
}

function rpcResult(id: unknown, result: unknown): Record<string, unknown> {
  return { jsonrpc: "2.0", id: id ?? null, result };
}

function rpcError(id: unknown, code: number, message: string): Record<string, unknown> {
  return { jsonrpc: "2.0", id: id ?? null, error: { code, message } };
}

function writeStdout(message: unknown): void {
  process.stdout.write(`${JSON.stringify(message)}\n`);
}

function needString(args: Record<string, unknown>, key: string): string {
  const value = args[key];
  if (typeof value !== "string" || value.length === 0) {
    throw new Error(`bad_request: ${key} must be a string`);
  }
  return value;
}

function optionalString(args: Record<string, unknown>, key: string): string | undefined {
  if (args[key] === undefined) return undefined;
  return needString(args, key);
}

function optionalDecision(args: Record<string, unknown>): "approve" | "deny" | undefined {
  if (args.decision === undefined) return undefined;
  if (args.decision === "approve" || args.decision === "deny") return args.decision;
  throw new Error("bad_request: decision must be approve or deny");
}

function needStringArray(args: Record<string, unknown>, key: string): string[] {
  const value = args[key];
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) {
    throw new Error(`bad_request: ${key} must be a list of strings`);
  }
  return value as string[];
}

function send(res: ServerResponse, status: number, body: unknown): void {
  const data = JSON.stringify(body);
  res.writeHead(status, { "content-type": "application/json", "content-length": Buffer.byteLength(data) });
  res.end(data);
}

function readBody(req: IncomingMessage): Promise<string> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    let size = 0;
    req.on("data", (chunk: Buffer) => {
      size += chunk.length;
      if (size > LIMITS.httpBody) {
        reject(new Error("too_large"));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}
