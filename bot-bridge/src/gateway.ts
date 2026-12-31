import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { dirname } from "node:path";
import { appendAudit, verifyAudit, type AuditEntry } from "./audit.js";
import { CAPABILITIES, LIMITS } from "./constants.js";
import {
  assertRawKey,
  decryptAes,
  encryptAes,
  envelopeAad,
  generateOkp,
  openSeal,
  randomProjectKey,
  sealTo,
  signClaims,
  verifySigned,
  wrapAad,
} from "./crypto.js";
import { buildDirectory, canReadDocs, expectedChannel, isAdmin, memberCanWrite, type MemberView } from "./directory.js";
import { evaluateEgress, type EgressDecision, type HoldReason } from "./egress.js";
import { BridgeError } from "./errors.js";
import { isLevel, maxLabelFor, parseLabel } from "./labels.js";
import { checkAndCommitReplay, checkFreshness, emptyReplay, replayKey, type ReplayState } from "./replay.js";
import type { Relay } from "./relay.js";
import type {
  Capability,
  Channel,
  Envelope,
  EnvelopeKind,
  Level,
  OkpKeyPair,
  PlaintextPayload,
  PublicIdentity,
  SignedPublicPost,
  SignedWrappedKey,
} from "./types.js";
import { redactPii } from "./dlp.js";
import {
  foldStatus,
  isTaskAcceptance,
  isWorkState,
  parseStatusRecord,
  type BoardTask,
  type BoardView,
  type StatusRecord,
  type TaskAcceptance,
  type TaskStatusRecord,
} from "./tasks.js";
import {
  fetchManifest,
  fetchServiceBlob,
  openBlob,
  openCallResult,
  postServiceCall,
  sealCallArgs,
  DEFAULT_MAX_BLOB_BYTES,
  type ServiceGrant,
} from "./serviceMember.js";
import { canonicalJson, isRecord, randomId, sha256Hex } from "./util.js";

export interface GatewayOptions {
  ownerId: string;
  botName?: string;
  relay: Relay;
  now?: () => number;
  clockSkewMs?: number;
  statePath?: string;
}

interface BotState {
  botId: string;
  name: string;
  sign: OkpKeyPair;
  enc: OkpKeyPair;
}

interface VaultFactState {
  id: string;
  label: Level;
  text: string;
}

interface MemoryItem {
  id: string;
  projectId: string;
  label: "PROJECT" | "PUBLIC";
  text: string;
  createdAt: string;
}

interface HeldKey {
  channel: Channel;
  epoch: number;
  key: string;
}

interface LocalProject {
  projectId: string;
  name: string;
  issuerOwnerId: string;
  issuerSignPub: string;
  membershipId: string;
  admin: boolean;
  keys: HeldKey[];
  currentEpoch: { general: number; docs: number };
  ourSeq: number;
}

interface ApprovalItem {
  id: string;
  createdAt: string;
  projectId: string | null;
  destination: "own_fleet" | "project" | "public";
  declaredLabel: Level;
  effectiveLabel: Level;
  reasons: HoldReason[];
  matchedTopics: string[];
  matchedFactIds: string[];
  matchedMemoryIds: string[];
  originalBody: string;
  redactedBody: string;
  redactionTypes: string[];
  kind: EnvelopeKind;
  title: string | null;
  status: "pending" | "approved" | "denied";
  fleetTargetBotId: string | null;
  fromBotId: string;
  statusDraft: { action: string; record: StatusRecord } | null;
  serviceDraft: { projectId: string; serviceId: string; tool: string; args: Record<string, unknown> } | null;
}

export interface InboxItem {
  id: string;
  projectId: string;
  fromOwnerId: string;
  fromBotId: string;
  kind: EnvelopeKind;
  label: Level;
  title: string | null;
  body: string;
  timestamp: string;
  releasedFrom: Level | null;
  approvalId: string | null;
}

interface FleetMessage {
  id: string;
  fromBotId: string;
  toBotId: string;
  label: Level;
  body: string;
  timestamp: string;
  releasedFrom: Level | null;
}

interface Persisted {
  v: 1;
  ownerId: string;
  ownerSign: OkpKeyPair;
  bots: BotState[];
  primaryBotId: string;
  denyTopics: string[];
  vault: VaultFactState[];
  memory: MemoryItem[];
  projects: LocalProject[];
  approvals: ApprovalItem[];
  audit: AuditEntry[];
  replay: ReplayState;
  processed: string[];
  inbox: InboxItem[];
  fleet: FleetMessage[];
  publicInbox: SignedPublicPost[];
  publicSeen: string[];
  lastClock: number;
  statusLog: Array<{ projectId: string; envelopeId: string; record: StatusRecord }>;
}

export interface ServiceCallOutcome {
  status: "sent";
  id: string;
  requestId: string;
  serviceId: string;
  tool: string;
  label: Level;
  body: string;
  result: unknown;
  blobs: Array<{ digest: string; mediaType: string; byteLength: number; plaintextSha256: string }>;
  redactions: string[];
  releasedFrom: Level | null;
}

export type SendResult =
  | {
      status: "sent";
      id: string;
      label: Level;
      body: string;
      redactions: string[];
      releasedFrom: Level | null;
    }
  | {
      status: "pending_approval";
      approvalId: string;
      declaredLabel: Level;
      effectiveLabel: Level;
      reasons: HoldReason[];
      preview: string;
    };

const ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;

export class Gateway {
  private readonly seen: Set<string>;
  private readonly runtime = new Map<string, { directory: MemberView[]; self: MemberView }>();
  private readonly boardListeners = new Set<(projectId: string, board: BoardView) => void>();
  private readonly boardWatches = new Map<string, () => void>();
  private readonly boardDigest = new Map<string, string>();

  private constructor(
    private readonly state: Persisted,
    private readonly relay: Relay,
    private readonly now: () => number,
    private readonly clockSkewMs: number,
    private readonly statePath: string | undefined,
  ) {
    if (!Array.isArray(state.statusLog)) state.statusLog = [];
    this.seen = new Set(state.processed);
  }

  static async open(opts: GatewayOptions): Promise<Gateway> {
    if (!ID.test(opts.ownerId)) throw new BridgeError("bad_request", "owner id is invalid");
    const now = opts.now ?? Date.now;
    const skew = opts.clockSkewMs ?? LIMITS.clockSkewMs;
    if (opts.statePath) {
      const loaded = await readState(opts.statePath);
      if (loaded) {
        if (loaded.v !== 1 || loaded.ownerId !== opts.ownerId) {
          throw new BridgeError("bad_request", "state file does not belong to this owner");
        }
        return new Gateway(loaded, opts.relay, now, skew, opts.statePath);
      }
    }
    const bot = makeBot(opts.botName ?? `${opts.ownerId}-bot`);
    const state: Persisted = {
      v: 1,
      ownerId: opts.ownerId,
      ownerSign: generateOkp("Ed25519"),
      bots: [bot],
      primaryBotId: bot.botId,
      denyTopics: [],
      vault: [],
      memory: [],
      projects: [],
      approvals: [],
      audit: [],
      replay: emptyReplay(),
      processed: [],
      inbox: [],
      fleet: [],
      publicInbox: [],
      publicSeen: [],
      lastClock: 0,
      statusLog: [],
    };
    const gateway = new Gateway(state, opts.relay, now, skew, opts.statePath);
    await gateway.persist();
    return gateway;
  }

  exportIdentity(): PublicIdentity {
    const bot = this.primary();
    return {
      ownerId: this.state.ownerId,
      ownerSignPub: this.state.ownerSign.publicKey,
      botId: bot.botId,
      botName: bot.name,
      botSignPub: bot.sign.publicKey,
      botEncPub: bot.enc.publicKey,
    };
  }

  async addBot(name: string): Promise<PublicIdentity> {
    const bot = makeBot(name);
    this.state.bots.push(bot);
    await this.persist();
    return {
      ownerId: this.state.ownerId,
      ownerSignPub: this.state.ownerSign.publicKey,
      botId: bot.botId,
      botName: bot.name,
      botSignPub: bot.sign.publicKey,
      botEncPub: bot.enc.publicKey,
    };
  }

  async createProject(
    name: string,
    taskAcceptance: TaskAcceptance = "peer",
  ): Promise<{ projectId: string; name: string; membershipId: string; taskAcceptance: TaskAcceptance }> {
    if (!isTaskAcceptance(taskAcceptance)) throw new BridgeError("bad_request", "task acceptance must be peer or open");
    const projectName = requireName(name);
    const projectId = randomId();
    const membershipId = randomId();
    const general = randomProjectKey();
    const docs = randomProjectKey();
    const bot = this.primary();
    const capabilities = normalizeCapabilities([...CAPABILITIES]);
    const membership = signClaims(this.ownerPair(), {
      v: 1 as const,
      membershipId,
      projectId,
      projectName,
      issuerOwnerId: this.state.ownerId,
      issuerSignPub: this.state.ownerSign.publicKey,
      subjectOwnerId: this.state.ownerId,
      subjectBotId: bot.botId,
      subjectSignPub: bot.sign.publicKey,
      subjectEncPub: bot.enc.publicKey,
      capabilities,
      issuedAt: this.stamp(),
    });
    const project: LocalProject = {
      projectId,
      name: projectName,
      issuerOwnerId: this.state.ownerId,
      issuerSignPub: this.state.ownerSign.publicKey,
      membershipId,
      admin: true,
      keys: [
        { channel: "general", epoch: 1, key: general },
        { channel: "docs", epoch: 1, key: docs },
      ],
      currentEpoch: { general: 1, docs: 1 },
      ourSeq: 0,
    };
    this.state.projects.push(project);
    await this.relay.publishMembership(membership);
    await this.publishWrap(project, "general", 1, general, bot.botId, bot.enc.publicKey);
    await this.publishWrap(project, "docs", 1, docs, bot.botId, bot.enc.publicKey);
    await this.writeStatus(project, {
      record: "config",
      taskAcceptance,
      updatedAt: this.stamp(),
    }, { action: "task_policy", originalBody: taskAcceptance, redactions: [] });
    this.record({
      direction: "membership",
      projectId,
      label: null,
      payloadHash: sha256Hex(projectId),
      detail: { action: "create_project", name: projectName, membershipId, taskAcceptance },
    });
    await this.persist();
    return { projectId, name: projectName, membershipId, taskAcceptance };
  }

  async invite(input: {
    projectId: string;
    subjectOwnerId: string;
    subjectBotId: string;
    subjectSignPub: string;
    subjectEncPub: string;
    capabilities: readonly string[];
  }): Promise<{
    projectId: string;
    projectName: string;
    issuerOwnerId: string;
    issuerSignPub: string;
    membershipId: string;
    capabilities: Capability[];
  }> {
    const project = this.requireLocal(input.projectId);
    await this.sync(project.projectId);
    if (!isAdmin(this.self(project.projectId))) {
      throw new BridgeError("forbidden", "only the project owner can invite members");
    }
    requireId(input.subjectOwnerId, "subjectOwnerId");
    requireId(input.subjectBotId, "subjectBotId");
    assertRawKey(input.subjectSignPub, "subjectSignPub");
    assertRawKey(input.subjectEncPub, "subjectEncPub");
    const capabilities = normalizeCapabilities(input.capabilities);
    if (capabilities.length === 0) throw new BridgeError("bad_capability", "invite needs at least one capability");
    const membershipId = randomId();
    const membership = signClaims(this.ownerPair(), {
      v: 1 as const,
      membershipId,
      projectId: project.projectId,
      projectName: project.name,
      issuerOwnerId: this.state.ownerId,
      issuerSignPub: this.state.ownerSign.publicKey,
      subjectOwnerId: input.subjectOwnerId,
      subjectBotId: input.subjectBotId,
      subjectSignPub: input.subjectSignPub,
      subjectEncPub: input.subjectEncPub,
      capabilities,
      issuedAt: this.stamp(),
    });
    await this.relay.publishMembership(membership);
    const generalEpoch = project.currentEpoch.general;
    await this.publishWrap(
      project,
      "general",
      generalEpoch,
      this.keyMaterial(project, "general", generalEpoch),
      input.subjectBotId,
      input.subjectEncPub,
    );
    if (capabilities.includes("read_docs")) {
      const docsEpoch = project.currentEpoch.docs;
      await this.publishWrap(
        project,
        "docs",
        docsEpoch,
        this.keyMaterial(project, "docs", docsEpoch),
        input.subjectBotId,
        input.subjectEncPub,
      );
    }
    this.record({
      direction: "membership",
      projectId: project.projectId,
      label: null,
      payloadHash: sha256Hex(membershipId),
      detail: { action: "invite", membershipId, subjectBotId: input.subjectBotId, capabilities },
    });
    await this.persist();
    return {
      projectId: project.projectId,
      projectName: project.name,
      issuerOwnerId: this.state.ownerId,
      issuerSignPub: this.state.ownerSign.publicKey,
      membershipId,
      capabilities,
    };
  }

  async acceptInvite(input: { projectId: string; issuerSignPub: string }): Promise<{
    projectId: string;
    name: string;
    capabilities: Capability[];
  }> {
    requireId(input.projectId, "projectId");
    assertRawKey(input.issuerSignPub, "issuerSignPub");
    if (this.state.projects.some((project) => project.projectId === input.projectId)) {
      throw new BridgeError("duplicate", "this gateway already joined that project");
    }
    const snap = await this.relay.snapshot(input.projectId);
    const built = buildDirectory({
      memberships: snap.memberships,
      grants: snap.grants,
      revocations: snap.revocations,
      pinnedIssuerSignPub: input.issuerSignPub,
    });
    const bot = this.primary();
    const self = built.members.find((member) => member.subjectBotId === bot.botId && !member.revoked);
    if (!self) throw new BridgeError("invite_not_found", "no membership for this bot is signed by that owner");
    const project: LocalProject = {
      projectId: input.projectId,
      name: self.projectName,
      issuerOwnerId: self.issuerOwnerId,
      issuerSignPub: input.issuerSignPub,
      membershipId: self.membershipId,
      admin: self.subjectOwnerId === self.issuerOwnerId,
      keys: [],
      currentEpoch: { general: 0, docs: 0 },
      ourSeq: 0,
    };
    this.absorb(project, snap.wrappedKeys);
    if (project.currentEpoch.general < 1) {
      throw new BridgeError("invite_not_found", "the project key was not wrapped to this bot");
    }
    this.state.projects.push(project);
    this.runtime.set(project.projectId, { directory: built.members, self });
    this.record({
      direction: "membership",
      projectId: project.projectId,
      label: null,
      payloadHash: sha256Hex(self.membershipId),
      detail: { action: "accept", capabilities: self.capabilities },
    });
    await this.persist();
    return { projectId: project.projectId, name: project.name, capabilities: [...self.capabilities] };
  }

  async listProjects(): Promise<
    Array<{
      projectId: string;
      name: string;
      admin: boolean;
      revoked: boolean;
      capabilities: Capability[];
      members: Array<{ ownerId: string; botId: string; capabilities: Capability[] }>;
    }>
  > {
    const listed = [];
    for (const project of this.state.projects) {
      await this.sync(project.projectId);
      const self = this.self(project.projectId);
      const directory = this.runtime.get(project.projectId)!.directory;
      listed.push({
        projectId: project.projectId,
        name: project.name,
        admin: isAdmin(self),
        revoked: self.revoked,
        capabilities: [...self.capabilities],
        members: directory
          .filter((member) => !member.revoked)
          .map((member) => ({
            ownerId: member.subjectOwnerId,
            botId: member.subjectBotId,
            capabilities: [...member.capabilities],
          })),
      });
    }
    return listed;
  }

  async sendToProject(input: { projectId: string; body: string; label?: unknown }): Promise<SendResult> {
    return this.share({
      projectId: input.projectId,
      body: input.body,
      label: input.label,
      kind: "message",
      title: null,
    });
  }

  async shareArtifact(input: {
    projectId: string;
    kind: ArtifactInput;
    title: string;
    body: string;
    label?: unknown;
  }): Promise<SendResult> {
    if (!isArtifact(input.kind)) throw new BridgeError("bad_request", "artifact kind is invalid");
    return this.share({
      projectId: input.projectId,
      body: input.body,
      label: input.label,
      kind: input.kind,
      title: requireTitle(input.title),
    });
  }

  async listProjectTasks(projectId: string): Promise<BoardView> {
    await this.ingestAll(projectId);
    const self = this.self(projectId);
    const directory = this.runtime.get(projectId)!.directory;
    const folded = foldStatus(
      this.state.statusLog.filter((entry) => entry.projectId === projectId).map((entry) => entry.record),
    );
    return {
      projectId,
      taskAcceptance: folded.taskAcceptance,
      self: {
        ownerId: self.subjectOwnerId,
        botId: self.subjectBotId,
        admin: isAdmin(self),
        capabilities: [...self.capabilities],
      },
      members: directory
        .filter((member) => !member.revoked)
        .map((member) => ({ ownerId: member.subjectOwnerId, botId: member.subjectBotId })),
      tasks: folded.tasks,
    };
  }

  async createTask(input: { projectId: string; title: string; note?: string; assigneeBotId?: string }): Promise<SendResult & { taskId?: string }> {
    const title = requireTitle(input.title);
    const note = input.note ?? "";
    if (note.length > LIMITS.body) throw new BridgeError("too_large", "note is too large");
    const project = this.requireLocal(input.projectId);
    const board = await this.listProjectTasks(project.projectId);
    const self = this.self(project.projectId);
    this.requireBoardWriter(self);
    if (!self.capabilities.includes("post_tasks") && !isAdmin(self)) {
      throw new BridgeError("forbidden", "post_tasks is required to propose a task");
    }
    const assignee = this.memberByBot(project.projectId, input.assigneeBotId ?? self.subjectBotId);
    const accepted = board.taskAcceptance === "open";
    const record: StatusRecord = {
      record: "task",
      taskId: randomId(),
      title,
      note,
      state: accepted ? "not_started" : "proposed",
      assigneeOwnerId: assignee.subjectOwnerId,
      assigneeBotId: assignee.subjectBotId,
      proposerOwnerId: self.subjectOwnerId,
      proposerBotId: self.subjectBotId,
      acceptedByOwnerId: accepted ? self.subjectOwnerId : null,
      revision: 1,
      updatedAt: this.stamp(),
    };
    const sent = await this.guardStatusText(project, self, `${title}\n${note}`, record, "create_task");
    return sent.status === "sent" ? { ...sent, taskId: record.taskId } : sent;
  }

  async acceptTask(projectId: string, taskId: string): Promise<SendResult & { taskId: string }> {
    const project = this.requireLocal(projectId);
    const board = await this.listProjectTasks(projectId);
    const self = this.self(projectId);
    this.requireBoardWriter(self);
    const task = requireTask(board, taskId);
    if (task.acceptance === "accepted") return { status: "sent", id: task.taskId, label: "PROJECT", body: task.note, redactions: [], releasedFrom: null, taskId };
    if (self.subjectOwnerId === task.proposerOwnerId) {
      throw new BridgeError("forbidden", "the other owner has to accept this task");
    }
    const record = this.nextTask(task, {
      state: "not_started",
      acceptedByOwnerId: self.subjectOwnerId,
    });
    const sent = await this.guardStatusText(project, self, `${record.title}\n${record.note}`, record, "accept_task");
    return { ...sent, taskId };
  }

  async updateTaskStatus(input: { projectId: string; taskId: string; status: string; note?: string }): Promise<SendResult & { taskId: string }> {
    if (!isWorkState(input.status)) throw new BridgeError("bad_request", "status must be not_started, blocked, in_progress, or done");
    const project = this.requireLocal(input.projectId);
    const board = await this.listProjectTasks(project.projectId);
    const self = this.self(project.projectId);
    this.requireBoardWriter(self);
    const task = requireTask(board, input.taskId);
    if (task.acceptance !== "accepted") throw new BridgeError("not_accepted", "the other owner has not accepted this task");
    if (!this.canChangeStatus(self, task)) {
      throw new BridgeError("forbidden", "this bot can only update tasks assigned to its owner");
    }
    const note = input.note ?? task.note;
    const record = this.nextTask(task, { state: input.status, note });
    const sent = await this.guardStatusText(project, self, `${record.title}\n${record.note}`, record, "update_task_status");
    return { ...sent, taskId: task.taskId };
  }

  async editTask(input: {
    projectId: string;
    taskId: string;
    title?: string;
    note?: string;
    assigneeBotId?: string;
  }): Promise<SendResult & { taskId: string }> {
    const project = this.requireLocal(input.projectId);
    const board = await this.listProjectTasks(project.projectId);
    const self = this.self(project.projectId);
    this.requireBoardWriter(self);
    const task = requireTask(board, input.taskId);
    if (!this.canEditTask(self, task)) throw new BridgeError("forbidden", "this bot cannot edit that task");
    const assignee = input.assigneeBotId ? this.memberByBot(project.projectId, input.assigneeBotId) : null;
    const record = this.nextTask(task, {
      title: input.title === undefined ? task.title : requireTitle(input.title),
      note: input.note ?? task.note,
      assigneeOwnerId: assignee ? assignee.subjectOwnerId : task.assigneeOwnerId,
      assigneeBotId: assignee ? assignee.subjectBotId : task.assigneeBotId,
    });
    const sent = await this.guardStatusText(project, self, `${record.title}\n${record.note}`, record, "edit_task");
    return { ...sent, taskId: task.taskId };
  }

  async setTaskAcceptance(projectId: string, taskAcceptance: TaskAcceptance): Promise<{ taskAcceptance: TaskAcceptance }> {
    if (!isTaskAcceptance(taskAcceptance)) throw new BridgeError("bad_request", "task acceptance must be peer or open");
    const project = this.requireLocal(projectId);
    await this.sync(projectId);
    if (!isAdmin(this.self(projectId))) throw new BridgeError("forbidden", "only the project owner can change task acceptance");
    await this.writeStatus(project, { record: "config", taskAcceptance, updatedAt: this.stamp() }, {
      action: "task_policy",
      originalBody: taskAcceptance,
      redactions: [],
    });
    return { taskAcceptance };
  }

  async addServiceMember(input: {
    projectId: string;
    endpoint: string;
    allowedTools?: string[];
    receiveLabel?: "PROJECT" | "PUBLIC";
  }): Promise<{ serviceId: string; org: string; allowedTools: string[]; receiveLabel: "PROJECT" | "PUBLIC" }> {
    await this.sync(input.projectId);
    if (!isAdmin(this.self(input.projectId))) throw new BridgeError("forbidden", "only the project owner can add a service member");
    const manifest = await fetchManifest(input.endpoint);
    const known = new Set(manifest.tools.map((tool) => tool.name));
    const allowedTools = [...(input.allowedTools ?? [...known])].sort();
    if (allowedTools.length === 0 || allowedTools.some((tool) => !known.has(tool))) {
      throw new BridgeError("unknown_tool", "a granted tool is not in the service manifest");
    }
    const receiveLabel = input.receiveLabel ?? "PROJECT";
    if (receiveLabel !== "PROJECT" && receiveLabel !== "PUBLIC") {
      throw new BridgeError("bad_label", "a service can receive PROJECT or PUBLIC text");
    }
    const grant = signClaims(this.ownerPair(), {
      v: 1 as const,
      kind: "service_grant" as const,
      projectId: input.projectId,
      serviceId: manifest.serviceId,
      org: manifest.org,
      endpoint: input.endpoint.replace(/\/$/, ""),
      signPub: manifest.signPub,
      encPub: manifest.encPub,
      allowedTools,
      receiveLabel,
      issuerOwnerId: this.state.ownerId,
      issuerSignPub: this.state.ownerSign.publicKey,
      issuedAt: this.stamp(),
    });
    await this.relay.publishServiceGrant(grant);
    this.record({
      direction: "membership",
      projectId: input.projectId,
      label: receiveLabel,
      payloadHash: sha256Hex(manifest.serviceId),
      detail: { action: "add_service", serviceId: manifest.serviceId, org: manifest.org, allowedTools },
    });
    await this.persist();
    return { serviceId: manifest.serviceId, org: manifest.org, allowedTools, receiveLabel };
  }

  async listServiceMembers(projectId: string): Promise<{
    services: Array<{ serviceId: string; org: string; endpoint: string; allowedTools: string[]; receiveLabel: "PROJECT" | "PUBLIC" }>;
  }> {
    await this.sync(projectId);
    const snapshot = await this.relay.snapshot(projectId);
    return {
      services: snapshot.serviceGrants.map((grant) => ({
        serviceId: grant.serviceId,
        org: grant.org,
        endpoint: grant.endpoint,
        allowedTools: [...grant.allowedTools],
        receiveLabel: grant.receiveLabel,
      })),
    };
  }

  async removeServiceMember(projectId: string, serviceId: string): Promise<{ serviceId: string }> {
    await this.sync(projectId);
    if (!isAdmin(this.self(projectId))) throw new BridgeError("forbidden", "only the project owner can remove a service member");
    const revocation = signClaims(this.ownerPair(), {
      v: 1 as const,
      kind: "service_revoke" as const,
      projectId,
      serviceId,
      issuerOwnerId: this.state.ownerId,
      issuerSignPub: this.state.ownerSign.publicKey,
      revokedAt: this.stamp(),
    });
    await this.relay.revokeServiceGrant(revocation);
    this.record({
      direction: "membership",
      projectId,
      label: null,
      payloadHash: sha256Hex(serviceId),
      detail: { action: "remove_service", serviceId },
    });
    await this.persist();
    return { serviceId };
  }

  async callService(input: {
    projectId: string;
    serviceId: string;
    tool: string;
    args: Record<string, unknown>;
    label?: unknown;
  }): Promise<SendResult | ServiceCallOutcome> {
    if (!isRecord(input.args)) throw new BridgeError("bad_request", "service arguments must be an object");
    await this.sync(input.projectId);
    const self = this.self(input.projectId);
    if (self.revoked) throw new BridgeError("revoked", "membership has been revoked");
    const snapshot = await this.relay.snapshot(input.projectId);
    const grant = snapshot.serviceGrants.find((item) => item.serviceId === input.serviceId);
    if (!grant) throw new BridgeError("not_found", "service member was not found");
    if (!grant.allowedTools.includes(input.tool)) throw new BridgeError("forbidden", "this tool is not granted");
    const argsText = canonicalJson(input.args);
    const destination = grant.receiveLabel === "PUBLIC" ? { kind: "public" as const } : { kind: "project" as const, projectId: input.projectId };
    const decision = evaluateEgress({
      body: argsText,
      label: input.label,
      destination,
      denyTopics: this.state.denyTopics,
      vaultFacts: this.state.vault,
      foreignProjectFacts: this.foreignFacts(input.projectId),
    });
    if (decision.action === "queue") {
      return this.hold({
        projectId: input.projectId,
        destination: grant.receiveLabel === "PUBLIC" ? "public" : "project",
        decision,
        originalBody: argsText,
        kind: "message",
        title: input.tool,
        fleetTargetBotId: null,
        fromBotId: this.primary().botId,
        serviceDraft: { projectId: input.projectId, serviceId: input.serviceId, tool: input.tool, args: input.args },
      });
    }
    const args = JSON.parse(decision.redactedBody) as Record<string, unknown>;
    return this.performServiceCall({
      grant,
      tool: input.tool,
      args,
      label: decision.effectiveLabel,
      redactions: decision.redactionTypes,
      originalText: argsText,
      releasedFrom: null,
      direction: "egress",
    });
  }

  onBoard(listener: (projectId: string, board: BoardView) => void): () => void {
    this.boardListeners.add(listener);
    return () => {
      this.boardListeners.delete(listener);
      if (this.boardListeners.size === 0) {
        for (const stop of this.boardWatches.values()) stop();
        this.boardWatches.clear();
      }
    };
  }

  watchProject(projectId: string): void {
    if (this.boardWatches.has(projectId)) return;
    const stopRelay = this.relay.subscribe(projectId, () => {
      void this.notify(projectId);
    });
    const timer = setInterval(() => {
      void this.notify(projectId);
    }, 400);
    timer.unref();
    this.boardWatches.set(projectId, () => {
      clearInterval(timer);
      stopRelay();
    });
  }

  async readInbox(projectId: string): Promise<{
    projectId: string;
    items: InboxItem[];
    rejected: Array<{ id: string; reason: string }>;
  }> {
    const rejected = await this.ingestAll(projectId);
    const self = this.self(projectId);
    const items = this.state.inbox.filter((item) => {
      if (item.projectId !== projectId) return false;
      if (item.kind === "doc" && !canReadDocs(self)) return false;
      return true;
    });
    return { projectId, items, rejected };
  }

  async requestApproval(input?: { approvalId?: string; decision?: "approve" | "deny" }): Promise<unknown> {
    if (!input?.approvalId) {
      return {
        pending: this.state.approvals.filter((item) => item.status === "pending").map((item) => presentApproval(item)),
      };
    }
    const item = this.state.approvals.find((entry) => entry.id === input.approvalId);
    if (!item) throw new BridgeError("not_found", "approval was not found");
    if (!input.decision) return { approval: presentApproval(item) };
    if (item.status !== "pending") throw new BridgeError("already_decided", "approval was already decided");
    if (input.decision === "deny") {
      item.status = "denied";
      this.record({
        direction: "denied",
        projectId: item.projectId,
        label: item.effectiveLabel,
        payloadHash: sha256Hex(item.originalBody),
        detail: { approvalId: item.id, reasons: item.reasons },
      });
      await this.persist();
      return { status: "denied", approvalId: item.id };
    }
    if (input.decision !== "approve") throw new BridgeError("bad_request", "decision must be approve or deny");
    return this.release(item);
  }

  async revokeMembership(projectId: string, membershipId: string): Promise<{
    projectId: string;
    membershipId: string;
    generalEpoch: number;
    docsEpoch: number;
  }> {
    const project = this.requireLocal(projectId);
    await this.sync(projectId);
    if (!isAdmin(this.self(projectId))) throw new BridgeError("forbidden", "only the project owner can revoke membership");
    const target = this.runtime.get(projectId)!.directory.find((member) => member.membershipId === membershipId);
    if (!target) throw new BridgeError("not_found", "membership was not found");
    if (target.subjectOwnerId === project.issuerOwnerId) {
      throw new BridgeError("forbidden", "the project owner membership cannot be revoked");
    }
    const generalEpoch = project.currentEpoch.general + 1;
    const docsEpoch = project.currentEpoch.docs + 1;
    const general = randomProjectKey();
    const docs = randomProjectKey();
    const revocation = signClaims(this.ownerPair(), {
      v: 1 as const,
      projectId,
      membershipId,
      issuerOwnerId: this.state.ownerId,
      issuerSignPub: this.state.ownerSign.publicKey,
      revokedAt: this.stamp(),
      generalEpoch,
      docsEpoch,
    });
    project.keys.push({ channel: "general", epoch: generalEpoch, key: general });
    project.keys.push({ channel: "docs", epoch: docsEpoch, key: docs });
    project.currentEpoch = { general: generalEpoch, docs: docsEpoch };
    await this.relay.publishRevocation(revocation);
    await this.distribute(project, "general", generalEpoch, general);
    await this.distribute(project, "docs", docsEpoch, docs);
    this.record({
      direction: "membership",
      projectId,
      label: null,
      payloadHash: sha256Hex(membershipId),
      detail: { action: "revoke", membershipId, generalEpoch, docsEpoch },
    });
    await this.persist();
    return { projectId, membershipId, generalEpoch, docsEpoch };
  }

  async updateGrants(
    projectId: string,
    membershipId: string,
    capabilities: readonly string[],
  ): Promise<{ membershipId: string; capabilities: Capability[]; grantEpoch: number }> {
    const project = this.requireLocal(projectId);
    await this.sync(projectId);
    if (!isAdmin(this.self(projectId))) throw new BridgeError("forbidden", "only the project owner can change grants");
    const target = this.runtime.get(projectId)!.directory.find((member) => member.membershipId === membershipId);
    if (!target || target.revoked) throw new BridgeError("not_found", "membership was not found");
    if (target.subjectOwnerId === project.issuerOwnerId) {
      throw new BridgeError("forbidden", "owner membership grants are fixed");
    }
    const caps = normalizeCapabilities(capabilities);
    const hadDocs = canReadDocs(target);
    const grantEpoch = target.grantEpoch + 1;
    const grant = signClaims(this.ownerPair(), {
      v: 1 as const,
      projectId,
      membershipId,
      issuerOwnerId: this.state.ownerId,
      issuerSignPub: this.state.ownerSign.publicKey,
      capabilities: caps,
      grantEpoch,
      issuedAt: this.stamp(),
    });
    await this.relay.publishGrant(grant);
    await this.sync(projectId);
    const refreshed = this.runtime.get(projectId)!.directory.find((member) => member.membershipId === membershipId);
    if (!refreshed) throw new BridgeError("not_found", "membership disappeared after the grant");
    if (hadDocs && !canReadDocs(refreshed)) {
      const epoch = project.currentEpoch.docs + 1;
      const key = randomProjectKey();
      project.keys.push({ channel: "docs", epoch, key });
      project.currentEpoch.docs = epoch;
      await this.distribute(project, "docs", epoch, key);
    } else if (!hadDocs && canReadDocs(refreshed)) {
      const epoch = project.currentEpoch.docs;
      await this.publishWrap(
        project,
        "docs",
        epoch,
        this.keyMaterial(project, "docs", epoch),
        refreshed.subjectBotId,
        refreshed.subjectEncPub,
      );
    }
    this.record({
      direction: "membership",
      projectId,
      label: null,
      payloadHash: sha256Hex(`${membershipId}:${grantEpoch}`),
      detail: { action: "grant", membershipId, capabilities: caps, grantEpoch },
    });
    await this.persist();
    return { membershipId, capabilities: caps, grantEpoch };
  }

  async setDenyTopics(topics: readonly string[]): Promise<{ denyTopics: string[] }> {
    if (!Array.isArray(topics) || topics.length > LIMITS.topics) {
      throw new BridgeError("bad_request", "too many deny topics");
    }
    const cleaned = topics.map((topic) => {
      if (typeof topic !== "string" || topic.trim().length < 3 || topic.length > LIMITS.topicLength) {
        throw new BridgeError("bad_request", "deny topics must be 3 to 200 characters");
      }
      return topic.trim();
    });
    this.state.denyTopics = cleaned;
    await this.persist();
    return { denyTopics: [...cleaned] };
  }

  async remember(input: { text: string; label?: unknown; projectId?: string | null }): Promise<{
    id: string;
    stored: "vault" | "project";
  }> {
    const text = requireBody(input.text);
    const label = parseLabel(input.label);
    if (label === "PROJECT" || label === "PUBLIC") {
      if (!input.projectId) throw new BridgeError("bad_request", "project memory needs a projectId");
      await this.sync(input.projectId);
      if (this.self(input.projectId).revoked) throw new BridgeError("revoked", "membership has been revoked");
      const item: MemoryItem = {
        id: randomId(),
        projectId: input.projectId,
        label,
        text,
        createdAt: this.stamp(),
      };
      this.state.memory.push(item);
      await this.persist();
      return { id: item.id, stored: "project" };
    }
    const fact: VaultFactState = { id: randomId(), label, text };
    this.state.vault.push(fact);
    await this.persist();
    return { id: fact.id, stored: "vault" };
  }

  async recallProject(projectId: string): Promise<{ projectId: string; items: MemoryItem[] }> {
    await this.sync(projectId);
    if (this.self(projectId).revoked) throw new BridgeError("revoked", "membership has been revoked");
    return {
      projectId,
      items: this.state.memory.filter((item) => item.projectId === projectId),
    };
  }

  async sendToFleet(input: { toBotId: string; body: string; label?: unknown; fromBotId?: string }): Promise<SendResult> {
    const from = this.botById(input.fromBotId ?? this.state.primaryBotId);
    const to = this.botById(input.toBotId);
    if (from.botId === to.botId) throw new BridgeError("bad_request", "choose a different bot in the fleet");
    const body = requireBody(input.body);
    const decision = evaluateEgress({
      body,
      label: input.label,
      destination: { kind: "own_fleet" },
      denyTopics: this.state.denyTopics,
      vaultFacts: this.state.vault,
      foreignProjectFacts: [],
    });
    if (decision.action === "queue") {
      return await this.hold({
        projectId: null,
        destination: "own_fleet",
        decision,
        originalBody: body,
        kind: "message",
        title: null,
        fleetTargetBotId: to.botId,
        fromBotId: from.botId,
      });
    }
    return this.deliverFleet({
      fromBotId: from.botId,
      toBotId: to.botId,
      label: decision.effectiveLabel,
      body: decision.redactedBody,
      originalBody: body,
      redactions: decision.redactionTypes,
      releasedFrom: null,
      approvalId: null,
      direction: "egress",
    });
  }

  readFleet(botId: string): FleetMessage[] {
    this.botById(botId);
    return this.state.fleet.filter((message) => message.toBotId === botId);
  }

  async postPublic(input: { body: string; label?: unknown }): Promise<SendResult> {
    const body = requireBody(input.body);
    const decision = evaluateEgress({
      body,
      label: input.label,
      destination: { kind: "public" },
      denyTopics: this.state.denyTopics,
      vaultFacts: this.state.vault,
      foreignProjectFacts: this.foreignFacts(null),
    });
    if (decision.action === "queue") {
      return await this.hold({
        projectId: null,
        destination: "public",
        decision,
        originalBody: body,
        kind: "message",
        title: null,
        fleetTargetBotId: null,
        fromBotId: this.primary().botId,
      });
    }
    return this.publishPublicBody({
      body: decision.redactedBody,
      originalBody: body,
      redactions: decision.redactionTypes,
      releasedFrom: null,
      approvalId: null,
    });
  }

  async readPublic(): Promise<{ posts: SignedPublicPost[] }> {
    const posts = await this.relay.listPublic();
    const accepted: SignedPublicPost[] = [];
    for (const post of posts) {
      if (this.state.publicSeen.includes(post.id)) {
        const known = this.state.publicInbox.find((item) => item.id === post.id);
        if (known) accepted.push(known);
        continue;
      }
      this.state.publicSeen.push(post.id);
      if (!verifySigned(post.ownerSignPub, post) || post.label !== "PUBLIC") {
        this.record({
          direction: "rejected",
          projectId: null,
          label: null,
          payloadHash: sha256Hex(post.id),
          detail: { publicId: post.id, reason: "bad_signature" },
        });
        continue;
      }
      this.state.publicInbox.push(post);
      this.record({
        direction: "ingress",
        projectId: null,
        label: "PUBLIC",
        payloadHash: sha256Hex(post.body),
        detail: { publicId: post.id, fromOwnerId: post.ownerId },
      });
      accepted.push(post);
    }
    await this.persist();
    return { posts: accepted };
  }

  readAudit(): { ok: true } | { ok: false; index: number; reason: string } {
    return verifyAudit(this.state.audit);
  }

  auditEntries(): readonly AuditEntry[] {
    return this.state.audit;
  }

  /** In-process test access. Not an MCP tool. */
  debugState(): {
    primary: BotState;
    owner: OkpKeyPair;
    audit: readonly AuditEntry[];
    projects: readonly LocalProject[];
  } {
    return {
      primary: this.primary(),
      owner: this.ownerPair(),
      audit: this.state.audit,
      projects: this.state.projects,
    };
  }

  private async share(input: {
    projectId: string;
    body: string;
    label: unknown;
    kind: EnvelopeKind;
    title: string | null;
  }): Promise<SendResult> {
    const body = requireBody(input.body);
    const project = this.requireLocal(input.projectId);
    await this.sync(project.projectId);
    const self = this.self(project.projectId);
    if (self.revoked) throw new BridgeError("revoked", "membership has been revoked");
    if (!memberCanWrite(self, input.kind)) throw new BridgeError("forbidden", `this bot cannot publish ${input.kind}`);
    const decision = evaluateEgress({
      body,
      label: input.label,
      destination: { kind: "project", projectId: project.projectId },
      denyTopics: this.state.denyTopics,
      vaultFacts: this.state.vault,
      foreignProjectFacts: this.foreignFacts(project.projectId),
    });
    if (decision.action === "queue") {
      return await this.hold({
        projectId: project.projectId,
        destination: "project",
        decision,
        originalBody: body,
        kind: input.kind,
        title: input.title,
        fleetTargetBotId: null,
        fromBotId: this.primary().botId,
      });
    }
    const id = await this.publishPayload(project, input.kind, {
      label: decision.effectiveLabel,
      body: decision.redactedBody,
      title: input.title === null ? null : redactPii(input.title).text,
      releasedFrom: null,
      approvalId: null,
    }, {
      direction: "egress",
      originalBody: body,
      redactions: decision.redactionTypes,
    });
    return {
      status: "sent",
      id,
      label: decision.effectiveLabel,
      body: decision.redactedBody,
      redactions: decision.redactionTypes,
      releasedFrom: null,
    };
  }

  private async release(item: ApprovalItem): Promise<SendResult> {
    if (item.serviceDraft) {
      const redacted = redactPii(canonicalJson(item.serviceDraft.args));
      const snapshot = await this.relay.snapshot(item.serviceDraft.projectId);
      const grant = snapshot.serviceGrants.find((entry) => entry.serviceId === item.serviceDraft?.serviceId);
      if (!grant) throw new BridgeError("not_found", "service member was not found");
      const result = await this.performServiceCall({
        grant,
        tool: item.serviceDraft.tool,
        args: JSON.parse(redacted.text) as Record<string, unknown>,
        label: "PROJECT",
        redactions: redacted.redactions.map((hit) => hit.type),
        originalText: canonicalJson(item.serviceDraft.args),
        releasedFrom: item.effectiveLabel,
        direction: "approved_egress",
      });
      item.status = "approved";
      item.redactedBody = redacted.text;
      await this.persist();
      return result;
    }
    if (item.kind === "status" && item.statusDraft && item.projectId) {
      const project = this.requireLocal(item.projectId);
      await this.sync(project.projectId);
      const self = this.self(project.projectId);
      if (self.revoked) throw new BridgeError("revoked", "membership has been revoked");
      this.requireBoardWriter(self);
      const draft = item.statusDraft.record;
      let record = draft;
      if (draft.record === "task") {
        const taskId = draft.taskId;
        const current = (await this.listProjectTasks(project.projectId)).tasks.find((task) => task.taskId === taskId);
        record = {
          ...draft,
          title: redactPii(draft.title).text,
          note: redactPii(draft.note).text,
          revision: current ? current.revision + 1 : draft.revision,
          updatedAt: this.stamp(),
        };
      }
      const redacted = redactPii(item.originalBody);
      const id = await this.writeStatus(project, record, {
        action: item.statusDraft.action,
        originalBody: item.originalBody,
        redactions: redacted.redactions.map((hit) => hit.type),
        direction: "approved_egress",
        approvalId: item.id,
        releasedFrom: item.effectiveLabel,
      });
      item.status = "approved";
      item.redactedBody = redacted.text;
      await this.persist();
      return {
        status: "sent",
        id,
        label: "PROJECT",
        body: redacted.text,
        redactions: redacted.redactions.map((hit) => hit.type),
        releasedFrom: item.effectiveLabel,
      };
    }
    const redacted = redactPii(item.originalBody);
    if (item.destination === "project") {
      if (!item.projectId) throw new BridgeError("bad_request", "approval is missing a project");
      const project = this.requireLocal(item.projectId);
      await this.sync(project.projectId);
      const self = this.self(project.projectId);
      if (self.revoked) throw new BridgeError("revoked", "membership has been revoked");
      if (!memberCanWrite(self, item.kind)) throw new BridgeError("forbidden", `this bot cannot publish ${item.kind}`);
      const onWire = maxLabelFor({ kind: "project", projectId: project.projectId });
      const id = await this.publishPayload(project, item.kind, {
        label: onWire,
        body: redacted.text,
        title: item.title === null ? null : redactPii(item.title).text,
        releasedFrom: item.effectiveLabel,
        approvalId: item.id,
      }, {
        direction: "approved_egress",
        originalBody: item.originalBody,
        redactions: redacted.redactions.map((hit) => hit.type),
      });
      item.status = "approved";
      item.redactedBody = redacted.text;
      await this.persist();
      return {
        status: "sent",
        id,
        label: onWire,
        body: redacted.text,
        redactions: redacted.redactions.map((hit) => hit.type),
        releasedFrom: item.effectiveLabel,
      };
    }
    if (item.destination === "own_fleet") {
      if (!item.fleetTargetBotId) throw new BridgeError("bad_request", "approval is missing a fleet target");
      const onWire = maxLabelFor({ kind: "own_fleet" });
      item.status = "approved";
      item.redactedBody = redacted.text;
      return this.deliverFleet({
        fromBotId: item.fromBotId,
        toBotId: item.fleetTargetBotId,
        label: onWire,
        body: redacted.text,
        originalBody: item.originalBody,
        redactions: redacted.redactions.map((hit) => hit.type),
        releasedFrom: item.effectiveLabel,
        approvalId: item.id,
        direction: "approved_egress",
      });
    }
    item.status = "approved";
    item.redactedBody = redacted.text;
    return this.publishPublicBody({
      body: redacted.text,
      originalBody: item.originalBody,
      redactions: redacted.redactions.map((hit) => hit.type),
      releasedFrom: item.effectiveLabel,
      approvalId: item.id,
    });
  }

  private async hold(input: {
    projectId: string | null;
    destination: ApprovalItem["destination"];
    decision: EgressDecision;
    originalBody: string;
    kind: EnvelopeKind;
    title: string | null;
    fleetTargetBotId: string | null;
    fromBotId: string;
    statusDraft?: { action: string; record: StatusRecord } | null;
    serviceDraft?: { projectId: string; serviceId: string; tool: string; args: Record<string, unknown> } | null;
  }): Promise<SendResult> {
    const item: ApprovalItem = {
      id: randomId(),
      createdAt: this.stamp(),
      projectId: input.projectId,
      destination: input.destination,
      declaredLabel: input.decision.declaredLabel,
      effectiveLabel: input.decision.effectiveLabel,
      reasons: input.decision.reasons,
      matchedTopics: input.decision.matchedTopics,
      matchedFactIds: input.decision.matchedFactIds,
      matchedMemoryIds: input.decision.matchedMemoryIds,
      originalBody: input.originalBody,
      redactedBody: input.decision.redactedBody,
      redactionTypes: input.decision.redactionTypes,
      kind: input.kind,
      title: input.title === null ? null : redactPii(input.title).text,
      status: "pending",
      fleetTargetBotId: input.fleetTargetBotId,
      fromBotId: input.fromBotId,
      statusDraft: input.statusDraft ?? null,
      serviceDraft: input.serviceDraft ?? null,
    };
    this.state.approvals.push(item);
    this.record({
      direction: "queued",
      projectId: input.projectId,
      label: input.decision.effectiveLabel,
      payloadHash: sha256Hex(input.originalBody),
      detail: {
        approvalId: item.id,
        reasons: item.reasons,
        declaredLabel: item.declaredLabel,
        destination: item.destination,
        redactions: item.redactionTypes,
        matchedTopics: item.matchedTopics,
      },
    });
    await this.persist();
    return {
      status: "pending_approval",
      approvalId: item.id,
      declaredLabel: item.declaredLabel,
      effectiveLabel: item.effectiveLabel,
      reasons: item.reasons,
      preview: item.redactedBody.slice(0, 240),
    };
  }

  private async publishPayload(
    project: LocalProject,
    kind: EnvelopeKind,
    payload: PlaintextPayload,
    meta: { direction: "egress" | "approved_egress"; originalBody: string; redactions: string[]; action?: string },
  ): Promise<string> {
    const channel = expectedChannel(kind);
    const epoch = project.currentEpoch[channel];
    const key = this.keyMaterial(project, channel, epoch);
    const bot = this.primary();
    project.ourSeq += 1;
    const seq = project.ourSeq;
    const timestamp = this.stamp();
    const id = randomId();
    const header = {
      v: 1 as const,
      projectId: project.projectId,
      senderBotId: bot.botId,
      channel,
      keyEpoch: epoch,
      seq,
      timestamp,
      kind,
    };
    const sealed = encryptAes(key, Buffer.from(JSON.stringify(payload)), envelopeAad(header));
    const envelope = signClaims(bot.sign, {
      ...header,
      id,
      senderSignPub: bot.sign.publicKey,
      nonce: sealed.nonce,
      ciphertext: sealed.ciphertext,
    });
    await this.persist();
    await this.relay.publishEnvelope(envelope);
    this.record({
      direction: meta.direction,
      projectId: project.projectId,
      label: payload.label,
      payloadHash: sha256Hex(meta.originalBody),
      detail: {
        kind,
        envelopeId: id,
        sentHash: sha256Hex(payload.body),
        redactions: meta.redactions,
        releasedFrom: payload.releasedFrom,
        approvalId: payload.approvalId,
        keyEpoch: epoch,
        action: meta.action ?? null,
      },
    });
    await this.persist();
    return id;
  }

  private async deliverFleet(input: {
    fromBotId: string;
    toBotId: string;
    label: Level;
    body: string;
    originalBody: string;
    redactions: string[];
    releasedFrom: Level | null;
    approvalId: string | null;
    direction: "egress" | "approved_egress";
  }): Promise<SendResult> {
    const message: FleetMessage = {
      id: randomId(),
      fromBotId: input.fromBotId,
      toBotId: input.toBotId,
      label: input.label,
      body: input.body,
      timestamp: this.stamp(),
      releasedFrom: input.releasedFrom,
    };
    this.state.fleet.push(message);
    this.record({
      direction: input.direction,
      projectId: null,
      label: input.label,
      payloadHash: sha256Hex(input.originalBody),
      detail: {
        fleet: true,
        toBotId: input.toBotId,
        redactions: input.redactions,
        approvalId: input.approvalId,
        messageId: message.id,
      },
    });
    this.record({
      direction: "ingress",
      projectId: null,
      label: input.label,
      payloadHash: sha256Hex(input.body),
      detail: { fleet: true, fromBotId: input.fromBotId, messageId: message.id },
    });
    await this.persist();
    return {
      status: "sent",
      id: message.id,
      label: input.label,
      body: input.body,
      redactions: input.redactions,
      releasedFrom: input.releasedFrom,
    };
  }

  private async publishPublicBody(input: {
    body: string;
    originalBody: string;
    redactions: string[];
    releasedFrom: Level | null;
    approvalId: string | null;
  }): Promise<SendResult> {
    const bot = this.primary();
    const post = signClaims(this.ownerPair(), {
      v: 1 as const,
      id: randomId(),
      ownerId: this.state.ownerId,
      ownerSignPub: this.state.ownerSign.publicKey,
      botId: bot.botId,
      timestamp: this.stamp(),
      label: "PUBLIC" as const,
      body: input.body,
    });
    await this.relay.publishPublic(post);
    this.record({
      direction: input.approvalId ? "approved_egress" : "egress",
      projectId: null,
      label: "PUBLIC",
      payloadHash: sha256Hex(input.originalBody),
      detail: {
        publicId: post.id,
        redactions: input.redactions,
        approvalId: input.approvalId,
        releasedFrom: input.releasedFrom,
      },
    });
    await this.persist();
    return {
      status: "sent",
      id: post.id,
      label: "PUBLIC",
      body: input.body,
      redactions: input.redactions,
      releasedFrom: input.releasedFrom,
    };
  }

  private tryIngest(project: LocalProject, envelope: Envelope): { status: "ok" } | { status: "skip" } | { status: "reject"; reason: string } {
    const runtime = this.runtime.get(project.projectId);
    if (!runtime) return { status: "reject", reason: "no_directory" };
    const sender = runtime.directory.find((member) => member.subjectBotId === envelope.senderBotId);
    if (!sender) return { status: "reject", reason: "unknown_sender" };
    if (sender.subjectSignPub !== envelope.senderSignPub || !verifySigned(envelope.senderSignPub, envelope)) {
      return { status: "reject", reason: "bad_signature" };
    }
    if (!checkFreshness(envelope.timestamp, this.now(), this.clockSkewMs)) {
      return { status: "reject", reason: "stale_timestamp" };
    }
    if (envelope.channel !== expectedChannel(envelope.kind)) return { status: "reject", reason: "bad_channel" };
    if (sender.revoked) {
      const cutoff = envelope.channel === "docs" ? sender.docsEpoch : sender.generalEpoch;
      const revokedAt = sender.revokedAt ? Date.parse(sender.revokedAt) : 0;
      if ((cutoff !== null && envelope.keyEpoch >= cutoff) || Date.parse(envelope.timestamp) >= revokedAt) {
        return { status: "reject", reason: "revoked" };
      }
    } else if (!memberCanWrite(sender, envelope.kind)) {
      return { status: "reject", reason: "forbidden" };
    }
    const key = project.keys.find((item) => item.channel === envelope.channel && item.epoch === envelope.keyEpoch)?.key;
    if (!key) return { status: "skip" };
    const replay = checkAndCommitReplay(
      this.state.replay,
      replayKey(project.projectId, envelope.senderBotId),
      envelope.seq,
    );
    if (!replay.ok) return { status: "reject", reason: replay.reason };
    const plaintext = decryptAes(
      key,
      envelope.nonce,
      envelope.ciphertext,
      envelopeAad({
        v: 1,
        projectId: envelope.projectId,
        senderBotId: envelope.senderBotId,
        channel: envelope.channel,
        keyEpoch: envelope.keyEpoch,
        seq: envelope.seq,
        timestamp: envelope.timestamp,
        kind: envelope.kind,
      }),
    );
    if (!plaintext) return { status: "reject", reason: "decrypt_failed" };
    let parsed: unknown;
    try {
      parsed = JSON.parse(plaintext.toString("utf8"));
    } catch {
      return { status: "reject", reason: "decrypt_failed" };
    }
    if (!isRecord(parsed) || typeof parsed.body !== "string" || typeof parsed.label !== "string" || !isLevel(parsed.label)) {
      return { status: "reject", reason: "decrypt_failed" };
    }
    if (envelope.kind === "status") {
      if (parsed.label !== "PROJECT" && parsed.label !== "PUBLIC") return { status: "reject", reason: "bad_label" };
      const record = parseStatusRecord(parsed.body);
      if (!record) return { status: "reject", reason: "decrypt_failed" };
      this.state.statusLog.push({ projectId: project.projectId, envelopeId: envelope.id, record });
      this.record({
        direction: "ingress",
        projectId: project.projectId,
        label: parsed.label,
        payloadHash: sha256Hex(parsed.body),
        detail: { envelopeId: envelope.id, kind: "status", statusRecord: record.record, fromBotId: sender.subjectBotId },
      });
      return { status: "ok" };
    }
    const releasedFrom = typeof parsed.releasedFrom === "string" && isLevel(parsed.releasedFrom) ? parsed.releasedFrom : null;
    this.state.inbox.push({
      id: envelope.id,
      projectId: project.projectId,
      fromOwnerId: sender.subjectOwnerId,
      fromBotId: sender.subjectBotId,
      kind: envelope.kind,
      label: parsed.label,
      title: typeof parsed.title === "string" ? parsed.title : null,
      body: parsed.body,
      timestamp: envelope.timestamp,
      releasedFrom,
      approvalId: typeof parsed.approvalId === "string" ? parsed.approvalId : null,
    });
    this.record({
      direction: "ingress",
      projectId: project.projectId,
      label: parsed.label,
      payloadHash: sha256Hex(parsed.body),
      detail: { envelopeId: envelope.id, kind: envelope.kind, fromBotId: sender.subjectBotId },
    });
    return { status: "ok" };
  }

  private async performServiceCall(input: {
    grant: ServiceGrant;
    tool: string;
    args: Record<string, unknown>;
    label: Level;
    redactions: string[];
    originalText: string;
    releasedFrom: Level | null;
    direction: "egress" | "approved_egress";
  }): Promise<ServiceCallOutcome> {
    const snapshot = await this.relay.snapshot(input.grant.projectId);
    const bot = this.primary();
    const membership = snapshot.memberships.find((item) => item.subjectBotId === bot.botId);
    if (!membership) throw new BridgeError("not_a_member", "local membership is not on the relay");
    const requestId = randomId();
    const partial = {
      requestId,
      projectId: input.grant.projectId,
      serviceId: input.grant.serviceId,
      tool: input.tool,
      callerBotId: bot.botId,
      label: input.label,
    };
    const envelope = signClaims(bot.sign, {
      v: 1 as const,
      kind: "service_call" as const,
      ...partial,
      callerOwnerId: this.state.ownerId,
      nonce: randomId(16),
      timestamp: this.stamp(),
      ciphertext: sealCallArgs(input.grant.encPub, partial, input.args),
      membership,
      grant: input.grant,
    });
    const response = await postServiceCall(input.grant.endpoint, envelope);
    if (!response.ok || response.error) {
      this.record({
        direction: "rejected",
        projectId: input.grant.projectId,
        label: input.label,
        payloadHash: sha256Hex(input.originalText),
        detail: { action: "service_call", serviceId: input.grant.serviceId, tool: input.tool, error: response.error },
      });
      await this.persist();
      throw new BridgeError(response.error ?? "unavailable", `service call failed: ${response.error ?? "unavailable"}`);
    }
    const result = openCallResult(bot.enc, envelope, response.label, response.ciphertext);
    const blobs = [];
    for (const ref of response.blobs) {
      const sealed = await fetchServiceBlob(input.grant.endpoint, ref.digest, DEFAULT_MAX_BLOB_BYTES);
      const plain = openBlob(bot.enc, requestId, sealed);
      blobs.push({ ...ref, plaintextSha256: sha256Hex(plain) });
    }
    this.record({
      direction: input.direction,
      projectId: input.grant.projectId,
      label: input.label,
      payloadHash: sha256Hex(input.originalText),
      detail: { action: "service_call", serviceId: input.grant.serviceId, tool: input.tool, requestId, redactions: input.redactions },
    });
    this.record({
      direction: "ingress",
      projectId: input.grant.projectId,
      label: response.label,
      payloadHash: sha256Hex(canonicalJson(result)),
      detail: { action: "service_response", serviceId: input.grant.serviceId, tool: input.tool, requestId, blobs: response.blobs.length },
    });
    await this.persist();
    return {
      status: "sent",
      id: requestId,
      requestId,
      serviceId: input.grant.serviceId,
      tool: input.tool,
      label: response.label,
      body: canonicalJson(result),
      result,
      blobs,
      redactions: input.redactions,
      releasedFrom: input.releasedFrom,
    };
  }

  private async ingestAll(projectId: string): Promise<Array<{ id: string; reason: string }>> {
    const project = this.requireLocal(projectId);
    await this.sync(project.projectId);
    const snap = await this.relay.snapshot(projectId);
    const rejected: Array<{ id: string; reason: string }> = [];
    for (const envelope of snap.envelopes) {
      if (this.seen.has(envelope.id)) continue;
      const result = this.tryIngest(project, envelope);
      if (result.status === "skip") continue;
      this.markProcessed(envelope.id);
      if (result.status === "reject") {
        rejected.push({ id: envelope.id, reason: result.reason });
        this.record({
          direction: "rejected",
          projectId,
          label: null,
          payloadHash: sha256Hex(envelope.id),
          detail: { envelopeId: envelope.id, reason: result.reason },
        });
      }
    }
    await this.persist();
    return rejected;
  }

  private async guardStatusText(
    project: LocalProject,
    self: MemberView,
    text: string,
    record: StatusRecord,
    action: string,
  ): Promise<SendResult> {
    if (self.revoked) throw new BridgeError("revoked", "membership has been revoked");
    const decision = evaluateEgress({
      body: text,
      label: "PROJECT",
      destination: { kind: "project", projectId: project.projectId },
      denyTopics: this.state.denyTopics,
      vaultFacts: this.state.vault,
      foreignProjectFacts: this.foreignFacts(project.projectId),
    });
    if (decision.action === "queue") {
      return this.hold({
        projectId: project.projectId,
        destination: "project",
        decision,
        originalBody: text,
        kind: "status",
        title: record.record === "task" ? record.title : null,
        fleetTargetBotId: null,
        fromBotId: this.primary().botId,
        statusDraft: { action, record },
      });
    }
    if (record.record === "task") {
      record = { ...record, title: redactPii(record.title).text, note: redactPii(record.note).text };
    }
    const id = await this.writeStatus(project, record, {
      action,
      originalBody: text,
      redactions: decision.redactionTypes,
    });
    return {
      status: "sent",
      id,
      label: "PROJECT",
      body: record.record === "task" ? record.note : text,
      redactions: decision.redactionTypes,
      releasedFrom: null,
    };
  }

  private async writeStatus(
    project: LocalProject,
    record: StatusRecord,
    meta: {
      action: string;
      originalBody: string;
      redactions: string[];
      direction?: "egress" | "approved_egress";
      approvalId?: string | null;
      releasedFrom?: Level | null;
    },
  ): Promise<string> {
    const id = await this.publishPayload(project, "status", {
      label: "PROJECT",
      body: JSON.stringify(record),
      title: null,
      releasedFrom: meta.releasedFrom ?? null,
      approvalId: meta.approvalId ?? null,
    }, {
      direction: meta.direction ?? "egress",
      originalBody: meta.originalBody,
      redactions: meta.redactions,
      action: meta.action,
    });
    await this.notify(project.projectId);
    return id;
  }

  private nextTask(
    task: BoardTask,
    patch: {
      title?: string;
      note?: string;
      state?: BoardTask["state"];
      assigneeOwnerId?: string;
      assigneeBotId?: string;
      acceptedByOwnerId?: string | null;
    },
  ): TaskStatusRecord {
    return {
      record: "task",
      taskId: task.taskId,
      title: patch.title ?? task.title,
      note: patch.note ?? task.note,
      state: patch.state ?? task.state,
      assigneeOwnerId: patch.assigneeOwnerId ?? task.assigneeOwnerId,
      assigneeBotId: patch.assigneeBotId ?? task.assigneeBotId,
      proposerOwnerId: task.proposerOwnerId,
      proposerBotId: task.proposerBotId,
      acceptedByOwnerId: patch.acceptedByOwnerId === undefined ? task.acceptedByOwnerId : patch.acceptedByOwnerId,
      revision: task.revision + 1,
      updatedAt: this.stamp(),
    };
  }

  private requireBoardWriter(self: MemberView): void {
    if (self.revoked) throw new BridgeError("revoked", "membership has been revoked");
    if (isAdmin(self) || self.capabilities.includes("post_tasks") || self.capabilities.includes("manage_tasks")) return;
    throw new BridgeError("forbidden", "this bot cannot update the status board");
  }

  private canChangeStatus(self: MemberView, task: BoardTask): boolean {
    if (isAdmin(self) || self.capabilities.includes("manage_tasks")) return true;
    return task.assigneeOwnerId === self.subjectOwnerId;
  }

  private canEditTask(self: MemberView, task: BoardTask): boolean {
    if (isAdmin(self) || self.capabilities.includes("manage_tasks")) return true;
    if (task.assigneeOwnerId === self.subjectOwnerId) return true;
    if (task.acceptance === "pending" && task.proposerOwnerId === self.subjectOwnerId) return true;
    return self.capabilities.includes("post_tasks");
  }

  private memberByBot(projectId: string, botId: string): MemberView {
    const member = this.runtime.get(projectId)?.directory.find((item) => item.subjectBotId === botId && !item.revoked);
    if (!member) throw new BridgeError("not_found", "assignee is not an active project member");
    return member;
  }

  private async notify(projectId: string): Promise<void> {
    try {
      const board = await this.listProjectTasks(projectId);
      const digest = JSON.stringify(board.tasks) + board.taskAcceptance;
      if (this.boardDigest.get(projectId) === digest) return;
      this.boardDigest.set(projectId, digest);
      for (const listener of this.boardListeners) listener(projectId, board);
    } catch {
      // A live board refresh should not fail the write that already landed.
    }
  }

  private async sync(projectId: string): Promise<void> {
    const project = this.requireLocal(projectId);
    const snap = await this.relay.snapshot(projectId);
    const built = buildDirectory({
      memberships: snap.memberships,
      grants: snap.grants,
      revocations: snap.revocations,
      pinnedIssuerSignPub: project.issuerSignPub,
    });
    const self = built.members.find((member) => member.membershipId === project.membershipId);
    if (!self) throw new BridgeError("not_a_member", "local membership is not on the relay");
    this.absorb(project, snap.wrappedKeys);
    this.runtime.set(projectId, { directory: built.members, self });
  }

  private absorb(project: LocalProject, wraps: readonly SignedWrappedKey[]): void {
    const bot = this.primary();
    for (const wrap of wraps) {
      if (wrap.recipientBotId !== bot.botId || wrap.issuerSignPub !== project.issuerSignPub) continue;
      if (!verifySigned(project.issuerSignPub, wrap)) continue;
      if (project.keys.some((item) => item.channel === wrap.channel && item.epoch === wrap.keyEpoch)) continue;
      const opened = openSeal(bot.enc, wrap.wrapped, wrapAad(project.projectId, wrap.channel, wrap.keyEpoch, bot.botId));
      if (!opened || opened.length !== 32) continue;
      project.keys.push({ channel: wrap.channel, epoch: wrap.keyEpoch, key: opened.toString("base64url") });
    }
    for (const channel of ["general", "docs"] as const) {
      const epochs = project.keys.filter((item) => item.channel === channel).map((item) => item.epoch);
      if (epochs.length > 0) project.currentEpoch[channel] = Math.max(...epochs);
    }
  }

  private async distribute(project: LocalProject, channel: Channel, epoch: number, key: string): Promise<void> {
    await this.sync(project.projectId);
    for (const member of this.runtime.get(project.projectId)!.directory) {
      if (member.revoked) continue;
      if (channel === "docs" && !canReadDocs(member)) continue;
      await this.publishWrap(project, channel, epoch, key, member.subjectBotId, member.subjectEncPub);
    }
  }

  private async publishWrap(
    project: LocalProject,
    channel: Channel,
    epoch: number,
    key: string,
    recipientBotId: string,
    recipientEncPub: string,
  ): Promise<void> {
    const wrapped = sealTo(
      recipientEncPub,
      Buffer.from(key, "base64url"),
      wrapAad(project.projectId, channel, epoch, recipientBotId),
    );
    const claims = signClaims(this.ownerPair(), {
      v: 1 as const,
      projectId: project.projectId,
      channel,
      keyEpoch: epoch,
      recipientBotId,
      issuerOwnerId: project.issuerOwnerId,
      issuerSignPub: project.issuerSignPub,
      wrapped,
      issuedAt: this.stamp(),
    });
    await this.relay.publishWrappedKey(claims);
  }

  private foreignFacts(projectId: string | null): Array<{ id: string; text: string; projectId: string }> {
    return this.state.memory
      .filter((item) => item.projectId !== projectId)
      .map((item) => ({ id: item.id, text: item.text, projectId: item.projectId }));
  }

  private keyMaterial(project: LocalProject, channel: Channel, epoch: number): string {
    const found = project.keys.find((item) => item.channel === channel && item.epoch === epoch);
    if (!found) throw new BridgeError("not_found", `missing ${channel} key for epoch ${epoch}`);
    return found.key;
  }

  private requireLocal(projectId: string): LocalProject {
    const project = this.state.projects.find((item) => item.projectId === projectId);
    if (!project) throw new BridgeError("not_a_member", "this gateway is not in that project");
    return project;
  }

  private self(projectId: string): MemberView {
    const runtime = this.runtime.get(projectId);
    if (!runtime) throw new BridgeError("not_a_member", "project directory is not loaded");
    return runtime.self;
  }

  private primary(): BotState {
    const bot = this.state.bots.find((item) => item.botId === this.state.primaryBotId);
    if (!bot) throw new BridgeError("bad_request", "primary bot is missing");
    return bot;
  }

  private botById(botId: string): BotState {
    const bot = this.state.bots.find((item) => item.botId === botId);
    if (!bot) throw new BridgeError("not_found", "bot was not found in this fleet");
    return bot;
  }

  private ownerPair(): OkpKeyPair {
    return this.state.ownerSign;
  }

  private stamp(): string {
    let ms = this.now();
    if (ms <= this.state.lastClock) ms = this.state.lastClock + 1;
    this.state.lastClock = ms;
    return new Date(ms).toISOString();
  }

  private markProcessed(id: string): void {
    if (this.seen.has(id)) return;
    this.seen.add(id);
    this.state.processed.push(id);
  }

  private record(input: {
    direction: AuditEntry["direction"];
    projectId: string | null;
    label: string | null;
    payloadHash: string;
    detail: Record<string, unknown>;
  }): void {
    appendAudit(this.state.audit, {
      timestamp: this.stamp(),
      ownerId: this.state.ownerId,
      botId: this.primary().botId,
      direction: input.direction,
      projectId: input.projectId,
      label: input.label,
      payloadHash: input.payloadHash,
      detail: input.detail,
    });
  }

  private async persist(): Promise<void> {
    if (!this.statePath) return;
    await mkdir(dirname(this.statePath), { recursive: true });
    const tmp = `${this.statePath}.tmp`;
    await writeFile(tmp, JSON.stringify(this.state), { mode: 0o600 });
    await rename(tmp, this.statePath);
  }
}

export async function openGateway(opts: GatewayOptions): Promise<Gateway> {
  return Gateway.open(opts);
}

type ArtifactInput = "doc" | "task" | "comment" | "code";

function isArtifact(value: string): value is ArtifactInput {
  return value === "doc" || value === "task" || value === "comment" || value === "code";
}

function presentApproval(item: ApprovalItem): Record<string, unknown> {
  return {
    approvalId: item.id,
    status: item.status,
    projectId: item.projectId,
    destination: item.destination,
    declaredLabel: item.declaredLabel,
    effectiveLabel: item.effectiveLabel,
    reasons: item.reasons,
    preview: item.redactedBody.slice(0, 240),
    originalBody: redactPii(item.originalBody).text,
    kind: item.kind,
    title: item.title === null ? null : redactPii(item.title).text,
    createdAt: item.createdAt,
  };
}

export function normalizeCapabilities(value: readonly string[]): Capability[] {
  const out = new Set<Capability>();
  for (const item of value) {
    if (!(CAPABILITIES as readonly string[]).includes(item)) {
      throw new BridgeError("bad_capability", `unknown capability ${item}`);
    }
    out.add(item as Capability);
  }
  return [...out].sort() as Capability[];
}

function requireTask(board: BoardView, taskId: string): BoardTask {
  const task = board.tasks.find((item) => item.taskId === taskId);
  if (!task) throw new BridgeError("not_found", "task was not found");
  return task;
}

function requireBody(value: string): string {
  if (typeof value !== "string" || value.trim().length === 0) throw new BridgeError("empty_body", "body is empty");
  if (value.length > LIMITS.body) throw new BridgeError("too_large", "body is too large");
  return value;
}

function requireTitle(value: string): string {
  if (typeof value !== "string" || value.trim().length === 0 || value.length > LIMITS.title) {
    throw new BridgeError("bad_request", "title is invalid");
  }
  return value.trim();
}

function requireName(value: string): string {
  if (typeof value !== "string" || value.trim().length === 0 || value.length > LIMITS.name || /[\r\n]/.test(value)) {
    throw new BridgeError("bad_request", "project name is invalid");
  }
  return value.trim();
}

function requireId(value: string, field: string): void {
  if (typeof value !== "string" || !ID.test(value)) throw new BridgeError("bad_request", `${field} is invalid`);
}

function makeBot(name: string): BotState {
  if (typeof name !== "string" || !ID.test(name)) throw new BridgeError("bad_request", "bot name is invalid");
  return {
    botId: randomId(),
    name,
    sign: generateOkp("Ed25519"),
    enc: generateOkp("X25519"),
  };
}

async function readState(statePath: string): Promise<Persisted | null> {
  try {
    const raw = await readFile(statePath, "utf8");
    const parsed = JSON.parse(raw) as Persisted;
    if (!isRecord(parsed) || parsed.v !== 1) throw new BridgeError("bad_request", "state file is unreadable");
    return parsed;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw error;
  }
}
