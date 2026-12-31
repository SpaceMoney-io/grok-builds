import assert from "node:assert/strict";
import { test } from "node:test";
import { redactPii } from "../src/dlp.js";
import { evaluateEgress } from "../src/egress.js";

const j = (...parts: string[]) => parts.join("");

function fixtures() {
  const id = j("98765", "43210", "12345", "678");
  const token = j("Qv7_", "Lm2-", "Zp9x", "Rt4w");
  const second = j("Hk8/", "Ys3+", "Bn6=", "Xc5=");
  const account = j("store", "demo", "acct");
  const cases: Array<{ name: string; input: string; secrets: string[] }> = [];
  for (const host of [j("discord", ".com"), j("discord", "app.com")]) {
    for (const version of ["", "/v10"]) {
      cases.push({
        name: "webhook " + host + version,
        input: j("https://", host, "/api", version, "/webhooks/", id, "/", token),
        secrets: [id, token],
      });
    }
  }
  for (const scheme of [j("Shared", "Key"), j("Shared", "Key", "Lite")]) {
    cases.push({ name: scheme, input: j(scheme, " ", account, ":", second), secrets: [account, second] });
  }
  for (const scheme of ["Bearer", "bEaReR", "BEARER", "Basic", "bAsIc", "basic"]) {
    cases.push({ name: scheme, input: j(scheme, " ", second), secrets: [second, "Ys3+", "Bn6="] });
  }
  for (const marker of ["[redacted]", "[redacted]]", "[REDACTED]", "[REDACTED:api_key]"]) {
    cases.push({
      name: "marker " + marker,
      input: j("x/Bearer", " ", marker, " ", second, " next ", "BASIC", " ", token),
      secrets: [second, token],
    });
  }
  cases.push({
    name: "joined credentials",
    input: j("prefix", "Bearer", " ", second, " ", "basic", " ", token),
    secrets: [second, token],
  });
  return { cases, id, token, second, account };
}

function emit(body: string): string {
  return evaluateEgress({
    body,
    label: "PUBLIC",
    destination: { kind: "public" },
    denyTopics: [],
    vaultFacts: [],
    foreignProjectFacts: [],
  }).redactedBody;
}

test("egress and DLP redact webhooks and authorization credentials", () => {
  const { cases } = fixtures();
  for (const item of cases) {
    for (const output of [redactPii(j("before ", item.input, " after")).text, emit(j("before ", item.input, " after"))]) {
      for (const secret of item.secrets) {
        assert.equal(output.includes(secret), false, item.name + ": " + output);
      }
      assert.match(output, /^before /);
      assert.match(output, /\[REDACTED:api_key\]/);
    }
  }
});

test("webhook and shared-key redaction preserve public prefixes", () => {
  const { id, token, second, account } = fixtures();
  const prefix = j("https://", "discord", ".com/api/v10/webhooks/");
  assert.equal(redactPii(j(prefix, id, "/", token, "?wait=true")).text, j(prefix, "[REDACTED:api_key]?wait=true"));
  const shared = j("Shared", "Key");
  assert.equal(redactPii(j(shared, " ", account, ":", second)).text, j(shared, " [REDACTED:api_key]"));
  assert.equal(redactPii(j("Bearer ", second, " finished")).text, "[REDACTED:api_key] finished");
  assert.equal(redactPii("Nothing sensitive here.").text, "Nothing sensitive here.");
});

test("credential redaction continues after markers and preserves serialized JSON", () => {
  const { cases, second, token } = fixtures();
  const combined = cases.map((item) => item.input).join(" | ");
  const encoded = JSON.stringify({ combined, items: cases.map((item) => item.input), tail: "visible" });
  const output = redactPii(encoded).text;
  const parsed = JSON.parse(output) as { combined: string; items: string[]; tail: string };
  assert.equal(parsed.tail, "visible");
  assert.equal(parsed.items.length, cases.length);
  for (const item of cases) {
    for (const secret of item.secrets) assert.equal(output.includes(secret), false, item.name);
  }
  const lines = JSON.stringify({ text: j("first\n", "Bearer", "\t", second, "\n", "Basic ", token) });
  const lineOutput = redactPii(lines).text;
  JSON.parse(lineOutput);
  assert.equal(lineOutput.includes(second), false);
  assert.equal(lineOutput.includes(token), false);
});

test("overlapping existing matches do not leave partial credentials", () => {
  const { second, token } = fixtures();
  const inputs = [
    j("token=", token, token, "Bearer", "/", second),
    j("12 Main ", "Bearer ", second, " Street"),
    j("Bearer ", token, "@example.com/", second),
    j("account 123456789 ", "Basic ", second),
  ];
  for (const input of inputs) {
    const result = redactPii(input);
    assert.equal(result.text.includes(second), false, result.text);
    assert.equal(result.text.includes("Bn6="), false, result.text);
    for (const hit of result.redactions) {
      assert.ok(hit.start >= 0 && hit.end <= input.length && hit.start < hit.end);
    }
  }
});

test("credential scanning handles 64 KB adversarial inputs", (t) => {
  const patterns = [
    j("bear", "er "),
    j("ba", "sic "),
    j("discord", ".com/api/webhooks/"),
    j("discord", ".com/api/v123"),
    j("Shared", "Key "),
    j("Shared", "KeyLite ", "account", "/"),
    j("Bearer ", "[redacted] "),
    j("abc", "/", "def", "+"),
    "\\",
  ];
  for (const pattern of patterns) {
    const input = pattern.repeat(Math.ceil(65536 / pattern.length)).slice(0, 65536);
    const started = performance.now();
    redactPii(input);
    const elapsed = performance.now() - started;
    t.diagnostic("64 KB " + JSON.stringify(pattern) + ": " + elapsed.toFixed(2) + " ms");
    assert.ok(elapsed < 5000, JSON.stringify(pattern) + " took " + elapsed + " ms");
  }
  const prefix = j("Bearer ", "a");
  const slashes = prefix + "\\".repeat(65536 - prefix.length);
  const started = performance.now();
  redactPii(slashes);
  const elapsed = performance.now() - started;
  t.diagnostic("64 KB credential backslashes: " + elapsed.toFixed(2) + " ms");
  assert.ok(elapsed < 5000);
});
