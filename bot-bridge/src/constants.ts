export const VERSION = "0.1.0";

export const LEVELS = ["SECRET", "PRIVATE", "PROJECT", "PUBLIC"] as const;

export const CAPABILITIES = ["read_docs", "post_tasks", "comment", "propose_code", "manage_tasks"] as const;

export const ARTIFACT_KINDS = ["doc", "task", "comment", "code"] as const;

export const ENVELOPE_KINDS = ["message", "doc", "task", "comment", "code", "status"] as const;

export const LIMITS = {
  body: 20_000,
  title: 200,
  name: 80,
  topics: 100,
  topicLength: 200,
  clockSkewMs: 5 * 60 * 1000,
  replayWindow: 32,
  maxSeq: 1_000_000_000,
  minFactLength: 8,
  httpBody: 1_000_000,
} as const;
