import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { appendAudit, verifyAudit, type AuditEntry } from "../src/audit.js";
import { redactObject, redactPii } from "../src/dlp.js";
import { lab, shareProject } from "./helpers.js";

const j = (...parts: string[]) => parts.join("");
const bs = String.fromCharCode(92);

function uniq(n: number, seed: number): string {
  const alphabet = "QZ9xK7vW3pM5tR8yB2nJ";
  let out = "";
  let x = seed;
  for (let i = 0; i < n; i++) {
    x = (x * 33 + 17) % 2147483647;
    out += alphabet[x % alphabet.length];
  }
  return out;
}

const tok = j(uniq(34, 11), uniq(34, 29));
const tok2 = uniq(32, 47);
const ident = j("987654", "321098", "765432");
const sig = j(uniq(19, 61), "/", uniq(8, 73), "+", uniq(10, 89), "=");
const acct = j("Qstore", "Zacct");
const pw = j("Pz9", "Qw7", "Kz3");
const discordHost = j("discord", ".com");
const url = j("https://", discordHost, "/api/v10/webhooks/", ident, "/", tok);

type Case = { name: string; value: string; secrets: string[] };
const cases: Case[] = [];
function add(name: string, value: string, secrets: string[] = [tok]): void {
  cases.push({ name, value, secrets });
}

const encodings = ["%2F", "%2f", "%252F", "%252f", bs + "u002F", bs + "u002f", bs + "/", "&#x2F;", "&#47;", "&sol;"];

add("discord", url, [ident, tok]);
add("discord trailing dot", url.replace(discordHost, discordHost + "."), [ident, tok]);
add("discord double percent", encodeURIComponent(encodeURIComponent(url)), [ident, tok]);
add("discord single percent", encodeURIComponent(url), [ident, tok]);
add("discord encoded query", "/redirect?dest=" + encodeURIComponent(url), [ident, tok]);
for (const encoding of encodings) add("discord " + encoding, url.split("/").join(encoding), [ident, tok]);

add("slack", j("https://hooks.", "slack.com/services/", tok2, "/", tok), [tok2, tok]);
add("teams", j("https://example.", "webhook.", "office.com/webhookb2/", tok2, "/", tok), [tok2, tok]);
add("teams outlook", j("https://outlook.", "office.com/webhook/", tok2, "/", ident, "/IncomingWebhook/", tok), [tok2, ident, tok]);

for (const scheme of [j("Shared", "Key"), j("Shared", "Key", "Lite")]) {
  add(scheme, j(scheme, " ", acct, ":", sig), [acct, sig]);
  add(scheme + " quoted", j(scheme, ' "', acct, '":', sig), [acct, sig]);
  add(scheme + " colon space", j(scheme, " ", acct, ": ", sig), [acct, sig]);
  add(scheme + " percent space", j(scheme, "%20", acct, ":", sig), [acct, sig]);
  add(scheme + " plus", j(scheme, "+", acct, ":", sig), [acct, sig]);
  add(scheme + " unicode colon", j(scheme, " ", acct, bs + "u003A", sig), [acct, sig]);
}

function mixed(s: string): string {
  return Array.from(s, (c, i) => i % 2 === 0 ? c.toLowerCase() : c.toUpperCase()).join("");
}

for (const scheme of ["Bearer", "Basic", "Digest", "Negotiate", "Token", "ApiKey"]) {
  if (scheme === "Digest") {
    add(scheme, j("Authorization: ", scheme, ' username="', pw, '", realm="service", nonce="', tok2, '", response="', tok, '"'), [pw, tok2, tok]);
  } else {
    add(scheme, j(scheme, " ", sig), [sig]);
  }
  add(scheme + " mixed", j("Authorization: ", mixed(scheme), " ", tok2), [tok2]);
}

for (const prefix of ["ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"]) {
  add(prefix, j(prefix.slice(0, 2), prefix.slice(2), tok.slice(0, 36)), [tok.slice(0, 36)]);
}
add("sk", j("s", "k-", tok2), [tok2]);
add("sk anthropic", j("s", "k-ant-", tok), [tok]);
for (const suffix of ["b-", "p-", "a-"]) add("slack token " + suffix, j("xo", "x", suffix, tok2), [tok2]);
for (const prefix of ["AK", "AS"]) {
  const value = j("QZ9X", "K7VW", "3PM5", "TR8Y");
  add("aws " + prefix, j(prefix, "IA", value), [value]);
}
add("google", j("AI", "za", tok.slice(0, 35)), [tok.slice(0, 35)]);
const pem1 = uniq(40, 101);
const pem2 = uniq(40, 131);
add("pem", j("-----BEGIN ", "RSA PRIVATE KEY-----\n", pem1, "\n", pem2, "\n-----END ", "RSA PRIVATE KEY-----"), [pem1, pem2]);
const aws = j(uniq(18, 151), "/", uniq(10, 173), "+", uniq(9, 191), "=");
add("aws bare", aws, [aws]);
add("azure sas", j("https://storage.example.invalid/c?sv=2024-01-01&", "si", "g=", tok2, "&se=2027"), [tok2]);
add("url userinfo", j("postgres://", "service:", pw, "@db.example.invalid/app"), [pw]);
for (const key of ["password", "passwd", "secret", "token", "x-api-key", "api_key", "apikey", "access_key", "private_key", "client_secret", "authorization"]) {
  add("label " + key, j(key, ": ", pw), [pw]);
}
const jwt = [uniq(18, 211), uniq(31, 223), uniq(37, 227)];
add("jwt", j("ey", "J", jwt[0]!, ".", "ey", "J", jwt[1]!, ".", jwt[2]!), jwt);
add("dotted token", j("gh", "p_", tok.slice(0, 30), ".", tok2), [tok.slice(0, 30), tok2]);
add("numeric sensitive", j('{"api_key":', "864209753", "}"), ["864209753"]);

function render(value: unknown): string {
  if (Array.isArray(value)) return value.map(render).join("\n");
  if (value !== null && typeof value === "object") {
    return Object.entries(value).map(([key, item]) => key + "\n" + render(item)).join("\n");
  }
  return value === null || value === undefined ? "" : String(value);
}

function decodeOne(value: string): string {
  return value
    .replace(/%([0-9a-fA-F]{2})/g, (_, hex: string) => String.fromCharCode(parseInt(hex, 16)))
    .split("+").join(" ");
}

function views(output: unknown): string[] {
  const initial = render(output);
  const result = [initial];
  let current = initial;
  for (let i = 0; i < 4; i++) {
    current = decodeOne(current).split(bs + "/").join("/").split(bs + '"').join('"');
    current = current.replace(new RegExp(bs + bs + "u([0-9a-fA-F]{4})", "g"), (_, hex: string) =>
      String.fromCharCode(parseInt(hex, 16)));
    current = current.split("&#x2F;").join("/").split("&#47;").join("/").split("&sol;").join("/");
    if (!result.includes(current)) result.push(current);
  }
  return result;
}

function publicPart(value: string, secrets: string[]): string {
  let out = value;
  for (const secret of secrets) {
    const forms = [secret];
    for (let i = 0; i < 3; i++) {
      const last = forms[forms.length - 1]!;
      forms.push(encodeURIComponent(last));
    }
    for (const form of forms.sort((a, b) => b.length - a.length)) out = out.split(form).join("\u0000");
  }
  return out;
}

function assertClean(output: unknown, secrets: string[], publicText = ""): void {
  const visible = views(publicText + " [REDACTED:api_key] [redacted]").join("\n");
  const actual = views(output);
  for (const secret of secrets) {
    for (let i = 0; i <= secret.length - 4; i++) {
      const fragment = secret.slice(i, i + 4);
      if (visible.includes(fragment)) continue;
      assert.equal(actual.some(view => view.includes(fragment)), false, fragment + " leaked: " + render(output));
    }
  }
}

test("Discord fixture uses a realistic 68-character token", () => {
  assert.equal(tok.length, 68);
  assert.equal(aws.length, 40);
});

for (const item of cases) {
  test("redaction matrix: " + item.name, () => {
    const v = item.value;
    const contexts: Array<[string, string, unknown]> = [
      ["plain", v, undefined],
      ["url query", "https://example.invalid/go?next=" + new URLSearchParams({ next: v }).toString().slice(5) + "&page=2", undefined],
      ["log line", "2026-12-31 09:00:00 ERROR worker request failed: " + v, undefined],
      ["json", JSON.stringify({ message: v, after: "visible" }), undefined],
      ["exception", new Error("request failed: " + v).message, undefined],
      ["traceback", "Traceback (most recent call last):\nValueError: " + v, undefined],
      ["dict key", JSON.stringify({ [v]: "visible", after: "visible" }), { [v]: "visible", after: "visible" }],
      ["dict value", JSON.stringify({ payload: [v], after: "visible" }), { payload: [v], after: "visible" }],
    ];
    for (const [context, input, object] of contexts) {
      const audit: AuditEntry[] = [];
      let output: string;
      if (object !== undefined) {
        output = JSON.stringify(redactObject(object));
      } else if (context === "log line" || context === "exception" || context === "traceback") {
        const entry = appendAudit(audit, {
          timestamp: "2026-12-31T09:00:00Z",
          ownerId: "owner",
          botId: "bot",
          direction: "egress",
          projectId: null,
          label: "PROJECT",
          payloadHash: "hash",
          detail: { message: input },
        });
        assert.equal(verifyAudit(audit).ok, true);
        output = String(entry.detail.message);
      } else {
        output = redactPii(input).text;
      }
      if (context === "json" || object !== undefined) {
        assert.equal((JSON.parse(output) as { after: string }).after, "visible", context);
      }
      assertClean(output, item.secrets, publicPart(input, item.secrets));
    }
  });
}

for (const encoding of encodings) {
  test("redacts Discord webhook with slash encoding " + JSON.stringify(encoding), () => {
    const encoded = url.split("/").join(encoding);
    for (const input of [encoded, JSON.stringify({ name: encoded, after: "visible" })]) {
      const output = redactPii(input).text;
      assertClean(output, [ident, tok], url.split(ident)[0]);
      assert.match(output, /\[REDACTED:api_key\]/);
    }
  });
}

test("ordinary prose and nonsensitive assignments remain unchanged", () => {
  const safe = [
    "Bearer of bad news",
    "Basic plan",
    "Basic authentication is disabled.",
    "Bearer authentication requires a credential.",
    "Digest the results before the meeting.",
    "Negotiate a delivery date.",
    "Token of appreciation",
    "ApiKey configuration",
    "monkey = 'banana'",
    "hockey = 'sport'",
    "sort_key = name",
    "primary_key = 12",
    '{"monkey": "banana", "hockey": "sport", "sort_key": "name", "primary_key": "id"}',
    "Authorization: Basic",
    "Nothing sensitive here.",
  ];
  for (const input of safe) assert.equal(redactPii(input).text, input);
});

test("object scrubbing matches whole sensitive keys and redacts secret keys", () => {
  for (const key of ["password", "passwd", "secret", "token", "api_key", "apikey", "access_key",
    "private_key", "client_secret", "authorization", "db_password", "X-API-Key", "clientSecret"]) {
    const output = redactObject({ [key]: { nested: [tok, 12345] }, safe: "visible" }) as Record<string, unknown>;
    assert.equal(output[key], "[REDACTED:api_key]", key);
    assert.equal(output.safe, "visible");
  }
  const safe = { monkey: "banana", hockey: "sport", sort_key: "name", primary_key: "id" };
  assert.deepEqual(redactObject(safe), safe);
  assertClean(redactObject({ [url]: [url] }), [ident, tok], url.split(ident)[0]);
});

test("published artifacts, approved artifacts, approvals, and audit records are redacted", async () => {
  const { owner } = await lab(["james", "riley"]);
  const james = owner("james");
  const riley = owner("riley");
  const { projectId } = await shareProject(james, riley, ["comment", "read_docs", "post_tasks", "propose_code"]);
  const github = j("gh", "p_", tok.slice(0, 30));

  const sent = await james.shareArtifact({
    projectId, kind: "doc", title: "Document " + github, body: "Public document", label: "PROJECT",
  });
  assert.equal(sent.status, "sent");

  const held = await james.shareArtifact({
    projectId, kind: "doc", title: "Held " + github, body: "Private " + url, label: "PRIVATE",
  });
  assert.equal(held.status, "pending_approval");
  if (held.status !== "pending_approval") return;

  const pending = await james.requestApproval();
  const single = await james.requestApproval({ approvalId: held.approvalId });
  assertClean(pending, [github, tok, ident]);
  assertClean(single, [github, tok, ident]);
  const approval = (single as { approval: { originalBody: string; title: string } }).approval;
  assert.match(approval.originalBody, /Private \[REDACTED:api_key\]|Private https:\/\/discord\.com/);
  assert.equal(approval.title, "Held [REDACTED:api_key]");

  const released = await james.requestApproval({ approvalId: held.approvalId, decision: "approve" });
  assert.equal((released as { status: string }).status, "sent");
  const inbox = await riley.readInbox(projectId);
  assert.equal(inbox.items.length, 2);
  assertClean(inbox, [github, tok, ident]);
  assert.deepEqual(inbox.items.map(item => item.title).sort(), ["Document [REDACTED:api_key]", "Held [REDACTED:api_key]"]);

  const legacy = await james.shareArtifact({
    projectId, kind: "doc", title: "Legacy document", body: "Legacy body", label: "PRIVATE",
  });
  assert.equal(legacy.status, "pending_approval");
  if (legacy.status !== "pending_approval") return;
  const state = (james as unknown as { state: { approvals: Array<{ id: string; title: string | null }> } }).state;
  const stored = state.approvals.find(item => item.id === legacy.approvalId)!;
  stored.title = "Legacy " + github;
  await james.requestApproval({ approvalId: legacy.approvalId, decision: "approve" });
  const after = await riley.readInbox(projectId);
  assert.equal(after.items.length, 3);
  assertClean(after, [github, tok, ident]);

  const project = await james.createProject("Project " + github);
  assert.ok(project.projectId);
  assertClean(james.auditEntries(), [github, tok, ident]);
  assert.equal(verifyAudit(james.auditEntries()).ok, true);
});

test("package source is unchanged by redaction", (t) => {
  const root = join(dirname(fileURLToPath(import.meta.url)), "..", "src");
  const files: string[] = [];
  const walk = (directory: string): void => {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const path = join(directory, entry.name);
      if (entry.isDirectory()) walk(path);
      else if (entry.isFile()) files.push(path);
    }
  };
  walk(root);
  assert.ok(files.length > 0);
  const changed: string[] = [];
  for (const path of files) {
    const content = readFileSync(path, "utf8");
    if (redactPii(content).text !== content) changed.push(relative(root, path));
  }
  t.diagnostic("source no-change: " + changed.length + "/" + files.length + " changed");
  assert.deepEqual(changed, []);
});

for (const pattern of ["bearer ", "SharedKey+account:", "password=", "password: [", "eyJ-", "abc/def+", bs, "%252F", "token@ "]) {
  test("redaction time grows linearly: " + JSON.stringify(pattern), (t) => {
    const measure = (value: string): number => {
      const start = performance.now();
      redactPii(value);
      return performance.now() - start;
    };
    redactPii(pattern.repeat(20));
    let previous = 0;
    let previousValue = "";
    const timings: number[] = [];
    for (const sizeKb of [8, 16, 32, 64, 128]) {
      const size = sizeKb * 1024;
      const value = pattern.repeat(Math.ceil(size / pattern.length)).slice(0, size);
      let elapsed = measure(value);
      if (previous && elapsed > previous * 3 + 100) {
        for (let retry = 0; retry < 2 && elapsed > previous * 3 + 100; retry++) {
          elapsed = Math.min(elapsed, measure(value));
          previous = Math.max(previous, measure(previousValue));
        }
      }
      timings.push(Number(elapsed.toFixed(2)));
      if (previous) assert.ok(elapsed <= previous * 3 + 100, JSON.stringify(timings));
      previous = Math.max(elapsed, 0.01);
      previousValue = value;
    }
    t.diagnostic("timing ms at 8/16/32/64/128 KB: " + JSON.stringify(timings));
  });
}
