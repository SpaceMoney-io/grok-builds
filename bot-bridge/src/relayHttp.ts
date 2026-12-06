import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { LIMITS } from "./constants.js";
import { BridgeError, isBridgeError } from "./errors.js";
import { MemoryRelay, type Relay } from "./relay.js";
import type { ServiceGrant, ServiceGrantRevocation } from "./serviceMember.js";
import type { Envelope, ProjectSnapshot, SignedGrant, SignedMembership, SignedPublicPost, SignedRevocation, SignedWrappedKey } from "./types.js";

export interface RelayHttp {
  url: string;
  port: number;
  relay: MemoryRelay;
  close(): Promise<void>;
}

export function startRelayHttp(port = 0, relay = new MemoryRelay()): Promise<RelayHttp> {
  const server = createServer((req, res) => {
    void handle(relay, req, res);
  });
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", () => {
      const address = server.address() as AddressInfo;
      resolve({
        url: `http://127.0.0.1:${address.port}`,
        port: address.port,
        relay,
        close: () =>
          new Promise<void>((done, fail) => {
            server.closeAllConnections();
            server.close((error) => (error ? fail(error) : done()));
          }),
      });
    });
  });
}

export class HttpRelayClient implements Relay {
  constructor(private readonly baseUrl: string) {}

  publishMembership(membership: SignedMembership): Promise<void> {
    return this.post("/v1/memberships", membership);
  }

  publishGrant(grant: SignedGrant): Promise<void> {
    return this.post("/v1/grants", grant);
  }

  publishRevocation(revocation: SignedRevocation): Promise<void> {
    return this.post("/v1/revocations", revocation);
  }

  publishWrappedKey(wrapped: SignedWrappedKey): Promise<void> {
    return this.post("/v1/wrapped-keys", wrapped);
  }

  publishEnvelope(envelope: Envelope): Promise<void> {
    return this.post("/v1/envelopes", envelope);
  }

  publishPublic(post: SignedPublicPost): Promise<void> {
    return this.post("/v1/public", post);
  }

  publishServiceGrant(grant: ServiceGrant): Promise<void> {
    return this.post("/v1/service-grants", grant);
  }

  revokeServiceGrant(revocation: ServiceGrantRevocation): Promise<void> {
    return this.post("/v1/service-revocations", revocation);
  }

  snapshot(projectId: string): Promise<ProjectSnapshot> {
    return this.get(`/v1/projects/${encodeURIComponent(projectId)}`);
  }

  listPublic(): Promise<SignedPublicPost[]> {
    return this.get("/v1/public");
  }

  subscribe(projectId: string, listener: () => void): () => void {
    const controller = new AbortController();
    void this.pump(projectId, listener, controller.signal).catch(() => undefined);
    return () => controller.abort();
  }

  private async pump(projectId: string, listener: () => void, signal: AbortSignal): Promise<void> {
    const response = await fetch(`${this.baseUrl}/v1/projects/${encodeURIComponent(projectId)}/stream`, {
      headers: { accept: "text/event-stream" },
      signal,
    });
    if (!response.ok || !response.body) throw new BridgeError("relay", "status stream failed");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (!signal.aborted) {
      const { done, value } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true });
      let split = buffer.indexOf("\n\n");
      while (split >= 0) {
        const chunk = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        if (chunk.includes("data:")) listener();
        split = buffer.indexOf("\n\n");
      }
    }
  }

  private async post(path: string, body: unknown): Promise<void> {
    await this.request("POST", path, body);
  }

  private async get<T>(path: string): Promise<T> {
    return (await this.request("GET", path)) as T;
  }

  private async request(method: string, path: string, body?: unknown): Promise<unknown> {
    const response = await fetch(`${this.baseUrl}${path}`, {
      method,
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await response.text();
    const parsed = text.length > 0 ? (JSON.parse(text) as { error?: string; message?: string }) : {};
    if (!response.ok) {
      throw new BridgeError(parsed.error ?? "relay", parsed.message ?? response.statusText);
    }
    return parsed;
  }
}

async function handle(relay: MemoryRelay, req: IncomingMessage, res: ServerResponse): Promise<void> {
  try {
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    if (req.method === "GET" && url.pathname === "/health") {
      return send(res, 200, { ok: true });
    }
    if (req.method === "GET" && url.pathname === "/v1/public") {
      return send(res, 200, await relay.listPublic());
    }
    const stream = url.pathname.match(/^\/v1\/projects\/([^/]+)\/stream$/);
    if (req.method === "GET" && stream?.[1]) {
      const projectId = decodeURIComponent(stream[1]);
      res.writeHead(200, {
        "content-type": "text/event-stream",
        "cache-control": "no-cache",
        connection: "keep-alive",
      });
      res.write(": ok\n\n");
      const stop = relay.subscribe(projectId, () => {
        res.write(`data: {"type":"changed"}\n\n`);
      });
      const timer = setInterval(() => res.write(": ping\n\n"), 15000);
      req.on("close", () => {
        clearInterval(timer);
        stop();
      });
      return;
    }
    if (req.method === "GET" && url.pathname.startsWith("/v1/projects/")) {
      const projectId = decodeURIComponent(url.pathname.slice("/v1/projects/".length));
      return send(res, 200, await relay.snapshot(projectId));
    }
    if (req.method !== "POST") return send(res, 404, { error: "not_found", message: "not found" });
    const body = await readBody(req);
    if (url.pathname === "/v1/memberships") {
      await relay.publishMembership(body as SignedMembership);
    } else if (url.pathname === "/v1/grants") {
      await relay.publishGrant(body as SignedGrant);
    } else if (url.pathname === "/v1/revocations") {
      await relay.publishRevocation(body as SignedRevocation);
    } else if (url.pathname === "/v1/wrapped-keys") {
      await relay.publishWrappedKey(body as SignedWrappedKey);
    } else if (url.pathname === "/v1/envelopes") {
      await relay.publishEnvelope(body as Envelope);
    } else if (url.pathname === "/v1/public") {
      await relay.publishPublic(body as SignedPublicPost);
    } else if (url.pathname === "/v1/service-grants") {
      await relay.publishServiceGrant(body as ServiceGrant);
    } else if (url.pathname === "/v1/service-revocations") {
      await relay.revokeServiceGrant(body as ServiceGrantRevocation);
    } else {
      return send(res, 404, { error: "not_found", message: "not found" });
    }
    return send(res, 200, { ok: true });
  } catch (error) {
    if (isBridgeError(error)) return send(res, 400, { error: error.code, message: error.message });
    return send(res, 500, { error: "relay", message: "relay failed" });
  }
}

function send(res: ServerResponse, status: number, body: unknown): void {
  const data = JSON.stringify(body);
  res.writeHead(status, { "content-type": "application/json", "content-length": Buffer.byteLength(data) });
  res.end(data);
}

function readBody(req: IncomingMessage): Promise<unknown> {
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
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf8")));
      } catch {
        reject(new BridgeError("bad_request", "body must be JSON"));
      }
    });
    req.on("error", reject);
  });
}
