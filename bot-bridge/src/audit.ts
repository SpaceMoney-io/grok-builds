import { canonicalJson, sha256Hex } from "./util.js";
import { redactObject } from "./dlp.js";

export type AuditDirection =
  | "egress"
  | "ingress"
  | "queued"
  | "approved_egress"
  | "denied"
  | "rejected"
  | "membership";

export interface AuditEntry {
  index: number;
  prevHash: string;
  timestamp: string;
  ownerId: string;
  botId: string;
  direction: AuditDirection;
  projectId: string | null;
  label: string | null;
  payloadHash: string;
  detail: Record<string, unknown>;
  hash: string;
}

const GENESIS = "0".repeat(64);

export function appendAudit(
  log: AuditEntry[],
  partial: Omit<AuditEntry, "index" | "prevHash" | "hash">,
): AuditEntry {
  const prevHash = log.length === 0 ? GENESIS : log[log.length - 1]!.hash;
  const index = log.length;
  const detail = redactObject(JSON.parse(canonicalJson(partial.detail))) as Record<string, unknown>;
  const body = {
    index,
    prevHash,
    timestamp: partial.timestamp,
    ownerId: partial.ownerId,
    botId: partial.botId,
    direction: partial.direction,
    projectId: partial.projectId,
    label: partial.label,
    payloadHash: partial.payloadHash,
    detail,
  };
  const entry: AuditEntry = { ...body, hash: sha256Hex(canonicalJson(body)) };
  log.push(entry);
  return entry;
}

export function verifyAudit(log: readonly AuditEntry[]): { ok: true } | { ok: false; index: number; reason: string } {
  let prev = GENESIS;
  for (let i = 0; i < log.length; i += 1) {
    const entry = log[i]!;
    if (entry.index !== i) return { ok: false, index: i, reason: "index" };
    if (entry.prevHash !== prev) return { ok: false, index: i, reason: "prev" };
    const { hash, ...body } = entry;
    if (sha256Hex(canonicalJson(body)) !== hash) return { ok: false, index: i, reason: "hash" };
    prev = hash;
  }
  return { ok: true };
}
