import { LIMITS } from "./constants.js";

export interface ReplayState {
  senders: Record<string, { highest: number; seen: number[] }>;
}

export function emptyReplay(): ReplayState {
  return { senders: {} };
}

export function replayKey(projectId: string, senderBotId: string): string {
  return `${projectId}\n${senderBotId}`;
}

const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;

export function checkFreshness(timestamp: string, nowMs: number, skewMs: number): boolean {
  if (!ISO.test(timestamp)) return false;
  const parsed = Date.parse(timestamp);
  if (Number.isNaN(parsed)) return false;
  return Math.abs(nowMs - parsed) <= skewMs;
}

/**
 * Strictly increasing sequence numbers, plus a small window so a reordered
 * delivery still decrypts. Reusing a sequence number is a replay.
 */
export function checkAndCommitReplay(
  state: ReplayState,
  key: string,
  seq: number,
  window = LIMITS.replayWindow,
): { ok: true } | { ok: false; reason: string } {
  if (!Number.isInteger(seq) || seq < 1 || seq > LIMITS.maxSeq) {
    return { ok: false, reason: "bad_seq" };
  }
  const current = state.senders[key] ?? { highest: 0, seen: [] };
  if (current.seen.includes(seq) || seq <= current.highest - window) {
    return { ok: false, reason: "replay" };
  }
  const highest = Math.max(current.highest, seq);
  const seen = [...current.seen, seq].filter((item) => item > highest - window);
  state.senders[key] = { highest, seen };
  return { ok: true };
}
