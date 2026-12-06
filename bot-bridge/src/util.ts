import { createHash, randomBytes, timingSafeEqual } from "node:crypto";

export function base64urlEncode(buf: Buffer): string {
  return buf.toString("base64url");
}

export function base64urlDecode(value: string): Buffer {
  if (!/^[A-Za-z0-9_-]+$/.test(value)) {
    throw new Error("expected base64url");
  }
  return Buffer.from(value, "base64url");
}

export function randomId(bytes = 16): string {
  return `b${base64urlEncode(randomBytes(bytes))}`;
}

export function sha256Hex(data: Buffer | string): string {
  return createHash("sha256").update(data).digest("hex");
}

export function canonicalJson(value: unknown): string {
  return JSON.stringify(canonicalize(value));
}

function canonicalize(value: unknown): unknown {
  if (value === null) return null;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new Error("non-finite number in canonical json");
    return value;
  }
  if (typeof value === "string" || typeof value === "boolean") return value;
  if (typeof value !== "object") throw new Error("unsupported canonical json value");
  if (Array.isArray(value)) return value.map((item) => canonicalize(item));
  const out: Record<string, unknown> = {};
  for (const key of Object.keys(value).sort()) {
    if (key === "__proto__" || key === "constructor" || key === "prototype") continue;
    const inner = (value as Record<string, unknown>)[key];
    if (inner !== undefined) out[key] = canonicalize(inner);
  }
  return out;
}

export function safeEqualString(a: string, b: string): boolean {
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  if (left.length !== right.length) return false;
  return timingSafeEqual(left, right);
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isoFromMs(ms: number): string {
  return new Date(ms).toISOString();
}
