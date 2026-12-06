export const TASK_STATES = ["proposed", "not_started", "blocked", "in_progress", "done"] as const;

export const WORK_STATES = ["not_started", "blocked", "in_progress", "done"] as const;

export type TaskState = (typeof TASK_STATES)[number];

export type WorkState = (typeof WORK_STATES)[number];

export type TaskColor = "red" | "yellow" | "green";

export type TaskAcceptance = "peer" | "open";

export interface TaskStatusRecord {
  record: "task";
  taskId: string;
  title: string;
  note: string;
  state: TaskState;
  assigneeOwnerId: string;
  assigneeBotId: string;
  proposerOwnerId: string;
  proposerBotId: string;
  acceptedByOwnerId: string | null;
  revision: number;
  updatedAt: string;
}

export type StatusRecord = { record: "config"; taskAcceptance: TaskAcceptance; updatedAt: string } | TaskStatusRecord;

export interface BoardTask {
  taskId: string;
  title: string;
  note: string;
  state: TaskState;
  color: TaskColor;
  assigneeOwnerId: string;
  assigneeBotId: string;
  proposerOwnerId: string;
  proposerBotId: string;
  acceptedByOwnerId: string | null;
  acceptance: "pending" | "accepted";
  revision: number;
  updatedAt: string;
}

export interface BoardView {
  projectId: string;
  taskAcceptance: TaskAcceptance;
  self: { ownerId: string; botId: string; admin: boolean; capabilities: string[] };
  members: Array<{ ownerId: string; botId: string }>;
  tasks: BoardTask[];
}

export function colorFor(state: TaskState): TaskColor {
  if (state === "in_progress") return "yellow";
  if (state === "done") return "green";
  return "red";
}

export function isTaskAcceptance(value: unknown): value is TaskAcceptance {
  return value === "peer" || value === "open";
}

export function isWorkState(value: unknown): value is WorkState {
  return (WORK_STATES as readonly string[]).includes(String(value));
}

export function parseStatusRecord(body: string): StatusRecord | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object") return null;
  const record = parsed as Partial<StatusRecord>;
  if (record.record === "config") {
    if (!isTaskAcceptance(record.taskAcceptance) || typeof record.updatedAt !== "string") return null;
    return { record: "config", taskAcceptance: record.taskAcceptance, updatedAt: record.updatedAt };
  }
  if (record.record !== "task") return null;
  if (typeof record.taskId !== "string" || typeof record.title !== "string" || typeof record.note !== "string") return null;
  if (typeof record.assigneeOwnerId !== "string" || typeof record.assigneeBotId !== "string") return null;
  if (typeof record.proposerOwnerId !== "string" || typeof record.proposerBotId !== "string") return null;
  if (!(record.acceptedByOwnerId === null || typeof record.acceptedByOwnerId === "string")) return null;
  const revision = record.revision;
  const state = record.state;
  if (typeof revision !== "number" || !Number.isInteger(revision) || typeof record.updatedAt !== "string") return null;
  if (typeof state !== "string" || !(TASK_STATES as readonly string[]).includes(state)) return null;
  return {
    record: "task",
    taskId: record.taskId,
    title: record.title,
    note: record.note,
    state,
    assigneeOwnerId: record.assigneeOwnerId,
    assigneeBotId: record.assigneeBotId,
    proposerOwnerId: record.proposerOwnerId,
    proposerBotId: record.proposerBotId,
    acceptedByOwnerId: record.acceptedByOwnerId ?? null,
    revision,
    updatedAt: record.updatedAt,
  };
}

export function foldStatus(records: readonly StatusRecord[]): { taskAcceptance: TaskAcceptance; tasks: BoardTask[] } {
  let taskAcceptance: TaskAcceptance = "peer";
  const tasks = new Map<string, BoardTask>();
  for (const record of records) {
    if (record.record === "config") {
      taskAcceptance = record.taskAcceptance;
      continue;
    }
    const current = tasks.get(record.taskId);
    if (current && record.revision < current.revision) continue;
    tasks.set(record.taskId, {
      taskId: record.taskId,
      title: record.title,
      note: record.note,
      state: record.state,
      color: colorFor(record.state),
      assigneeOwnerId: record.assigneeOwnerId,
      assigneeBotId: record.assigneeBotId,
      proposerOwnerId: record.proposerOwnerId,
      proposerBotId: record.proposerBotId,
      acceptedByOwnerId: record.acceptedByOwnerId,
      acceptance: record.acceptedByOwnerId ? "accepted" : "pending",
      revision: record.revision,
      updatedAt: record.updatedAt,
    });
  }
  return {
    taskAcceptance,
    tasks: [...tasks.values()].sort((a, b) => a.updatedAt.localeCompare(b.updatedAt) || a.taskId.localeCompare(b.taskId)),
  };
}
