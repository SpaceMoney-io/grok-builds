import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { LIMITS } from "./constants.js";
import { generateOkp, openSeal, sealTo, signClaims, verifySigned } from "./crypto.js";
import { evaluateEgress } from "./egress.js";
import { BridgeError } from "./errors.js";
import { labelPermits, parseLabel } from "./labels.js";
import type { Level, OkpKeyPair, SignedMembership } from "./types.js";
import { canonicalJson, isRecord, randomId, sha256Hex } from "./util.js";

export const SERVICE_ERROR_CODES = [
  "bad_request",
  "bad_signature",
  "unknown_tool",
  "forbidden",
  "not_allowed",
  "rate_limited",
  "replay",
  "bad_label",
  "payload_too_large",
  "blob_too_large",
  "unavailable",
] as const;

export type ServiceErrorCode = (typeof SERVICE_ERROR_CODES)[number];

export const DEFAULT_MAX_BLOB_BYTES = 262_144;

export interface ServiceToolManifest {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
}

export interface ServiceManifest {
  v: 1;
  serviceId: string;
  org: string;
  signPub: string;
  encPub: string;
  tools: ServiceToolManifest[];
  maxBlobBytes: number;
  signature: string;
}

export interface ServiceGrantRevocation {
  v: 1;
  kind: "service_revoke";
  projectId: string;
  serviceId: string;
  issuerOwnerId: string;
  issuerSignPub: string;
  revokedAt: string;
  signature: string;
}

export interface ServiceGrant {
  v: 1;
  kind: "service_grant";
  projectId: string;
  serviceId: string;
  org: string;
  endpoint: string;
  signPub: string;
  encPub: string;
  allowedTools: string[];
  receiveLabel: "PROJECT" | "PUBLIC";
  issuerOwnerId: string;
  issuerSignPub: string;
  issuedAt: string;
  signature: string;
}

export interface ServiceCallEnvelope {
  v: 1;
  kind: "service_call";
  requestId: string;
  callerBotId: string;
  callerOwnerId: string;
  projectId: string;
  serviceId: string;
  tool: string;
  label: Level;
  nonce: string;
  timestamp: string;
  ciphertext: string;
  membership: SignedMembership;
  grant: ServiceGrant;
  signature: string;
}

export interface BlobRef {
  digest: string;
  mediaType: string;
  byteLength: number;
}

export interface ServiceResponseEnvelope {
  v: 1;
  kind: "service_response";
  requestId: string;
  serviceId: string;
  projectId: string;
  callerBotId: string;
  label: Level;
  nonce: string;
  timestamp: string;
  ok: boolean;
  error: ServiceErrorCode | null;
  ciphertext: string;
  blobs: BlobRef[];
  signature: string;
}

export interface MockService {
  url: string;
  manifest: ServiceManifest;
  seenPlaintext: string[];
  requests: string[];
  close(): Promise<void>;
}

const ONE_PIXEL_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

export function startMockService(options?: {
  org?: string;
  allowOwners?: readonly string[];
  rateLimit?: { limit: number; windowMs: number };
  maxBlobBytes?: number;
  denyTopics?: readonly string[];
}): Promise<MockService> {
  const sign = generateOkp("Ed25519");
  const enc = generateOkp("X25519");
  const allowOwners = [...(options?.allowOwners ?? [])];
  const rate = options?.rateLimit ?? { limit: 60, windowMs: 60_000 };
  const maxBlobBytes = options?.maxBlobBytes ?? DEFAULT_MAX_BLOB_BYTES;
  const denyTopics = [...(options?.denyTopics ?? [])];
  const seen = new Set<string>();
  const hits = new Map<string, number[]>();
  const blobs = new Map<string, Buffer>();
  const seenPlaintext: string[] = [];
  const requests: string[] = [];
  const manifest = signClaims(sign, {
    v: 1 as const,
    serviceId: `svc_${randomId(8)}`,
    org: options?.org ?? "example-manuals",
    signPub: sign.publicKey,
    encPub: enc.publicKey,
    tools: [
      {
        name: "lookup_page",
        description: "Look up a page in the organization's manuals and return a short note plus a page image.",
        inputSchema: {
          type: "object",
          properties: { query: { type: "string" } },
          required: ["query"],
          additionalProperties: false,
        },
      },
    ],
    maxBlobBytes,
  });

  function fail(request: Partial<ServiceCallEnvelope>, code: ServiceErrorCode): ServiceResponseEnvelope {
    return signClaims(sign, {
      v: 1 as const,
      kind: "service_response" as const,
      requestId: request.requestId ?? "unknown",
      serviceId: manifest.serviceId,
      projectId: request.projectId ?? "unknown",
      callerBotId: request.callerBotId ?? "unknown",
      label: "PUBLIC" as const,
      nonce: randomId(16),
      timestamp: new Date().toISOString(),
      ok: false,
      error: code,
      ciphertext: "",
      blobs: [],
    });
  }

  function acceptCall(input: unknown): ServiceResponseEnvelope {
    const call = readCall(input);
    if (!call || call.serviceId !== manifest.serviceId) return fail(call ?? {}, "bad_request");
    if (!verifySigned(call.membership.subjectSignPub, call)) return fail(call, "bad_signature");
    if (!fresh(call.timestamp) || call.nonce.length < 16) return fail(call, "bad_request");
    if (seen.has(call.requestId) || seen.has(call.nonce)) return fail(call, "replay");
    if (
      call.membership.subjectBotId !== call.callerBotId ||
      call.membership.subjectOwnerId !== call.callerOwnerId ||
      call.membership.projectId !== call.projectId ||
      !verifySigned(call.membership.issuerSignPub, call.membership)
    ) {
      return fail(call, "forbidden");
    }
    if (
      !verifySigned(call.grant.issuerSignPub, call.grant) ||
      call.grant.issuerSignPub !== call.membership.issuerSignPub ||
      call.grant.projectId !== call.projectId ||
      call.grant.serviceId !== call.serviceId ||
      call.grant.signPub !== manifest.signPub
    ) {
      return fail(call, "forbidden");
    }
    if (!manifest.tools.some((tool) => tool.name === call.tool)) return fail(call, "unknown_tool");
    if (!call.grant.allowedTools.includes(call.tool)) return fail(call, "forbidden");
    const ceiling = call.grant.receiveLabel === "PUBLIC" ? { kind: "public" as const } : { kind: "project" as const, projectId: call.projectId };
    if (!labelPermits(call.label, ceiling)) return fail(call, "bad_label");
    if (allowOwners.length > 0 && !allowOwners.includes(call.callerOwnerId)) return fail(call, "not_allowed");
    const now = Date.now();
    const recent = (hits.get(call.callerOwnerId) ?? []).filter((at) => now - at < rate.windowMs);
    if (recent.length >= rate.limit) return fail(call, "rate_limited");

    const opened = openSeal(enc, call.ciphertext, callAad(call));
    if (!opened) return fail(call, "bad_signature");
    seenPlaintext.push(opened.toString("utf8"));
    let args: unknown;
    try {
      args = (JSON.parse(opened.toString("utf8")) as { args?: unknown }).args;
    } catch {
      return fail(call, "bad_request");
    }
    if (!isRecord(args) || typeof args.query !== "string") return fail(call, "bad_request");
    recent.push(now);
    hits.set(call.callerOwnerId, recent);
    seen.add(call.requestId);
    seen.add(call.nonce);

    const outgoing = { title: "Pump manual", page: 12, echo: args.query };
    const decision = evaluateEgress({
      body: canonicalJson(outgoing),
      label: "PROJECT",
      destination: { kind: "project", projectId: call.projectId },
      denyTopics,
      vaultFacts: [],
      foreignProjectFacts: [],
    });
    if (decision.action === "queue") return fail(call, "bad_label");
    const redacted = JSON.parse(decision.redactedBody) as typeof outgoing;
    const sealedBlob = sealTo(
      call.membership.subjectEncPub,
      ONE_PIXEL_PNG,
      Buffer.from(canonicalJson({ v: 1, kind: "service_blob", requestId: call.requestId, digest: "pending" })),
    );
    if (Buffer.byteLength(sealedBlob) > maxBlobBytes) return fail(call, "blob_too_large");
    const digest = `sha256:${sha256Hex(sealedBlob)}`;
    blobs.set(digest, Buffer.from(sealedBlob));
    const ciphertext = sealTo(
      call.membership.subjectEncPub,
      Buffer.from(canonicalJson({ v: 1, label: "PROJECT", result: redacted })),
      responseAad(call, "PROJECT"),
    );
    return signClaims(sign, {
      v: 1 as const,
      kind: "service_response" as const,
      requestId: call.requestId,
      serviceId: manifest.serviceId,
      projectId: call.projectId,
      callerBotId: call.callerBotId,
      label: "PROJECT" as const,
      nonce: randomId(16),
      timestamp: new Date().toISOString(),
      ok: true,
      error: null,
      ciphertext,
      blobs: [{ digest, mediaType: "image/png", byteLength: Buffer.byteLength(sealedBlob) }],
    });
  }

  const server = createServer((req, res) => {
    void handle(req, res).catch(() => sendJson(res, 500, { error: "unavailable" }));
  });

  async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    if (req.method === "GET" && url.pathname === "/v1/manifest") {
      sendJson(res, 200, manifest);
      return;
    }
    if (req.method === "GET" && url.pathname.startsWith("/v1/blobs/")) {
      const digest = decodeURIComponent(url.pathname.slice("/v1/blobs/".length));
      const blob = blobs.get(digest);
      if (!blob) {
        sendJson(res, 404, { error: "bad_request" });
        return;
      }
      res.writeHead(200, {
        "content-type": "application/octet-stream",
        "content-length": blob.length,
        "x-content-digest": digest,
      });
      res.end(blob);
      return;
    }
    if (req.method !== "POST" || url.pathname !== "/v1/calls") {
      sendJson(res, 404, { error: "bad_request" });
      return;
    }
    const raw = await readBody(req);
    requests.push(raw);
    let parsed: unknown;
    try {
      parsed = JSON.parse(raw);
    } catch {
      sendJson(res, 400, { error: "bad_request" });
      return;
    }
    sendJson(res, 200, acceptCall(parsed));
  }

  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address() as AddressInfo;
      resolve({
        url: `http://127.0.0.1:${address.port}`,
        manifest,
        seenPlaintext,
        requests,
        close: () =>
          new Promise<void>((done, failClose) => {
            server.closeAllConnections();
            server.close((error) => (error ? failClose(error) : done()));
          }),
      });
    });
  });
}

export async function fetchManifest(endpoint: string): Promise<ServiceManifest> {
  const response = await fetch(`${endpoint.replace(/\/$/, "")}/v1/manifest`);
  if (!response.ok) throw new BridgeError("unavailable", "service manifest was not available");
  const body = (await response.json()) as ServiceManifest;
  if (!body || body.v !== 1 || typeof body.signPub !== "string" || !verifySigned(body.signPub, body)) {
    throw new BridgeError("bad_signature", "service manifest signature did not verify");
  }
  return body;
}

export async function postServiceCall(endpoint: string, envelope: ServiceCallEnvelope): Promise<ServiceResponseEnvelope> {
  const response = await fetch(`${endpoint.replace(/\/$/, "")}/v1/calls`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(envelope),
  });
  const text = await response.text();
  const parsed = text ? (JSON.parse(text) as ServiceResponseEnvelope & { error?: string }) : undefined;
  if (!response.ok) {
    throw new BridgeError(typeof parsed?.error === "string" ? parsed.error : "unavailable", "service call failed");
  }
  if (!parsed || parsed.kind !== "service_response" || !verifySigned(envelope.grant.signPub, parsed)) {
    throw new BridgeError("bad_signature", "service response signature did not verify");
  }
  return parsed;
}

export async function fetchServiceBlob(endpoint: string, digest: string, maxBytes: number): Promise<Buffer> {
  const response = await fetch(`${endpoint.replace(/\/$/, "")}/v1/blobs/${encodeURIComponent(digest)}`);
  if (!response.ok) throw new BridgeError("bad_request", "service blob was not found");
  const bytes = Buffer.from(await response.arrayBuffer());
  if (bytes.length > maxBytes) throw new BridgeError("blob_too_large", "service blob exceeds the size cap");
  if (`sha256:${sha256Hex(bytes)}` !== digest) throw new BridgeError("bad_request", "service blob digest did not match");
  return bytes;
}

export function sealCallArgs(
  serviceEncPub: string,
  call: Pick<ServiceCallEnvelope, "requestId" | "projectId" | "serviceId" | "tool" | "callerBotId" | "label">,
  args: unknown,
): string {
  return sealTo(serviceEncPub, Buffer.from(canonicalJson({ v: 1, label: call.label, args })), callAad(call));
}

export function openCallResult(
  caller: OkpKeyPair,
  call: Pick<ServiceCallEnvelope, "requestId" | "projectId" | "serviceId" | "callerBotId">,
  label: Level,
  ciphertext: string,
): unknown {
  const opened = openSeal(caller, ciphertext, responseAad(call, label));
  if (!opened) throw new BridgeError("bad_signature", "service response could not be opened");
  const parsed = JSON.parse(opened.toString("utf8")) as { result?: unknown };
  return parsed.result;
}

export function openBlob(caller: OkpKeyPair, requestId: string, sealed: Buffer): Buffer {
  const opened = openSeal(
    caller,
    sealed.toString("utf8"),
    Buffer.from(canonicalJson({ v: 1, kind: "service_blob", requestId, digest: "pending" })),
  );
  if (!opened) throw new BridgeError("bad_signature", "service blob could not be opened");
  return opened;
}

function callAad(call: Pick<ServiceCallEnvelope, "requestId" | "projectId" | "serviceId" | "tool" | "callerBotId" | "label">): Buffer {
  return Buffer.from(canonicalJson({
    v: 1,
    kind: "service_call",
    requestId: call.requestId,
    projectId: call.projectId,
    serviceId: call.serviceId,
    tool: call.tool,
    callerBotId: call.callerBotId,
    label: call.label,
  }));
}

function responseAad(
  call: Pick<ServiceCallEnvelope, "requestId" | "projectId" | "serviceId" | "callerBotId">,
  label: Level,
): Buffer {
  return Buffer.from(canonicalJson({
    v: 1,
    kind: "service_response",
    requestId: call.requestId,
    projectId: call.projectId,
    serviceId: call.serviceId,
    callerBotId: call.callerBotId,
    label,
  }));
}

function readCall(value: unknown): ServiceCallEnvelope | null {
  if (!isRecord(value) || value.v !== 1 || value.kind !== "service_call") return null;
  try {
    parseLabel(value.label);
  } catch {
    return null;
  }
  if (typeof value.ciphertext !== "string" || typeof value.tool !== "string" || typeof value.requestId !== "string") return null;
  if (!isRecord(value.membership) || !isRecord(value.grant)) return null;
  return value as unknown as ServiceCallEnvelope;
}

function fresh(timestamp: string): boolean {
  const parsed = Date.parse(timestamp);
  return Number.isFinite(parsed) && Math.abs(Date.now() - parsed) <= LIMITS.clockSkewMs;
}

function sendJson(res: ServerResponse, status: number, body: unknown): void {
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
