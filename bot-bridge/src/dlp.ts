export type PiiType = "email" | "phone" | "address" | "account" | "ssn" | "api_key" | "card";

export interface Redaction {
  type: PiiType;
  start: number;
  end: number;
}

interface Pattern {
  type: PiiType;
  priority: number;
  source: RegExp;
  validate?: (match: string) => boolean;
}

const PATTERNS: Pattern[] = [
  {
    type: "api_key",
    priority: 1,
    source:
      /\b(?:(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z\-_]{30,}|(?:api[_-]?key|secret|token)\s*[:=]\s*['"]?[A-Za-z0-9_\-]{12,})\b/gi,
  },
  {
    type: "email",
    priority: 2,
    source: /\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/gi,
  },
  {
    type: "ssn",
    priority: 3,
    source: /\b\d{3}-\d{2}-\d{4}\b/g,
  },
  {
    type: "card",
    priority: 4,
    source: /\b(?:\d[ -]?){13,19}\b/g,
    validate: (match) => {
      const digits = match.replace(/\D/g, "");
      return digits.length >= 13 && digits.length <= 19 && luhn(digits);
    },
  },
  {
    type: "account",
    priority: 5,
    source: /\b(?:account|acct|routing|iban)(?:\s+number)?\s*[#:=-]?\s*[0-9][0-9 -]{4,30}[0-9]\b/gi,
  },
  {
    type: "phone",
    priority: 6,
    source: /(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\d)/g,
  },
  {
    type: "address",
    priority: 7,
    source:
      /\b\d{1,6}\s+(?:[A-Z0-9][A-Za-z0-9.'-]*\s+){1,5}(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|Place|Pl|Terrace|Ter)\b\.?/gi,
  },
];

function credentialSpans(text: string): Array<{ start: number; end: number }> {
  const size = text.length;
  const matches = (at: number, word: string): boolean => {
    if (at + word.length > size) return false;
    for (let k = 0; k < word.length; k += 1) {
      let code = text.charCodeAt(at + k);
      if (code >= 65 && code <= 90) code += 32;
      if (code !== word.charCodeAt(k)) return false;
    }
    return true;
  };
  const digit = (at: number): boolean => at < size && text[at] >= "0" && text[at] <= "9";
  const space = (at: number): boolean => /\s/.test(text[at]);
  const escapedSpace = (at: number): boolean =>
    at + 1 < size && text[at] === "\\" && (text[at + 1] === "n" || text[at + 1] === "r" || text[at + 1] === "t");
  const alnum = (c: string): boolean =>
    (c >= "a" && c <= "z") || (c >= "A" && c <= "Z") || (c >= "0" && c <= "9") || c === "_" || c === "-";
  const tokenEnd = (at: number): number => {
    while (at < size) {
      const char = text[at];
      if (space(at) || char === '"') break;
      if (char === "\\") {
        let following = at;
        while (following < size && text[following] === "\\") following += 1;
        if (following < size && (text[following] === '"' || text[following] === "n" || text[following] === "r" || text[following] === "t")) break;
        at = following;
        continue;
      }
      at += 1;
    }
    return at;
  };
  const boundary = (at: number): boolean => {
    if (at >= size) return true;
    const char = text[at];
    if (space(at) || char === '"') return true;
    if (char === "\\") {
      let following = at;
      while (following < size && text[following] === "\\") following += 1;
      return following < size && (text[following] === '"' || text[following] === "n" || text[following] === "r" || text[following] === "t");
    }
    return false;
  };
  const skipSpace = (at: number): number => {
    while (at < size) {
      if (space(at)) at += 1;
      else if (escapedSpace(at)) at += 2;
      else break;
    }
    return at;
  };
  const markerEnd = (at: number): number => {
    if (matches(at, "[redacted]")) return at + 10;
    if (matches(at, "[redacted:")) {
      const cursor = at + 10;
      for (const kind of ["api_key", "email", "phone", "address", "account", "ssn", "card"]) {
        if (matches(cursor, kind + "]")) return cursor + kind.length + 1;
      }
    }
    return -1;
  };

  const spans: Array<{ start: number; end: number }> = [];
  let i = 0;
  while (i < size) {
    let code = text.charCodeAt(i);
    if (code >= 65 && code <= 90) code += 32;
    if (code === 100 && (matches(i, "discord.com") || matches(i, "discordapp.com"))) {
      let cursor = i + (matches(i, "discord.com") ? 11 : 14);
      if (matches(cursor, "/api/")) {
        cursor += 5;
        let valid = true;
        if (matches(cursor, "v") && digit(cursor + 1)) {
          cursor += 2;
          while (digit(cursor)) cursor += 1;
          if (cursor < size && text[cursor] === "/") cursor += 1;
          else valid = false;
        }
        if (valid && matches(cursor, "webhooks/")) {
          const start = cursor + 9;
          cursor = start;
          while (digit(cursor)) cursor += 1;
          if (cursor > start && cursor < size && text[cursor] === "/") {
            cursor += 1;
            const token = cursor;
            while (cursor < size && alnum(text[cursor])) cursor += 1;
            if (cursor > token) {
              spans.push({ start, end: cursor });
              i = cursor;
              continue;
            }
          }
          if (cursor > i) {
            i = cursor;
            continue;
          }
        }
      }
    }
    if (code === 115) {
      const scheme = matches(i, "sharedkeylite") ? 13 : matches(i, "sharedkey") ? 9 : 0;
      if (scheme) {
        const start = skipSpace(i + scheme);
        if (start > i + scheme) {
          let cursor = start;
          while (cursor < size && alnum(text[cursor])) cursor += 1;
          let end = -1;
          if (cursor > start && cursor < size && text[cursor] === ":") {
            const signature = tokenEnd(cursor + 1);
            if (signature > cursor + 1) end = signature;
          } else if (markerEnd(start) !== -1) {
            cursor = markerEnd(start);
            while (cursor < size && text[cursor] === "]") cursor += 1;
            const following = skipSpace(cursor);
            if (following > cursor && !boundary(following)) end = tokenEnd(following);
          }
          if (end !== -1) {
            spans.push({ start, end });
            i = end;
            continue;
          }
        }
      }
    }
    if (code === 98) {
      const scheme = matches(i, "bearer") ? 6 : matches(i, "basic") ? 5 : 0;
      if (scheme) {
        const start = skipSpace(i + scheme);
        if (!boundary(start)) {
          let end = tokenEnd(start);
          let cursor = start;
          while (true) {
            let marked = markerEnd(cursor);
            if (marked === -1) break;
            while (marked < end && text[marked] === "]") marked += 1;
            if (marked < end) break;
            const following = skipSpace(end);
            if (boundary(following)) break;
            cursor = following;
            end = tokenEnd(following);
          }
          spans.push({ start: i, end });
          i = end;
          continue;
        }
      }
    }
    i += 1;
  }
  return spans;
}

function protectCredentialSpans(candidates: Redaction[], credentials: Array<{ start: number; end: number }>): Redaction[] {
  if (credentials.length === 0) return candidates;
  const credentialItems = new Set<Redaction>();
  const all = candidates.slice();
  for (const credential of credentials) {
    const item: Redaction = { type: "api_key", start: credential.start, end: credential.end };
    credentialItems.add(item);
    all.push(item);
  }
  all.sort((a, b) => a.start - b.start || b.end - b.start - (a.end - a.start) || priority(a.type) - priority(b.type));
  const result: Redaction[] = [];
  let cluster: Redaction[] = [];
  let end = -1;
  let protectedCluster = false;
  const flush = (): void => {
    if (protectedCluster) result.push({ type: "api_key", start: cluster[0].start, end });
    else for (const item of cluster) result.push(item);
    cluster = [];
    protectedCluster = false;
  };
  for (const item of all) {
    if (cluster.length > 0 && item.start >= end) flush();
    if (cluster.length === 0) end = item.end;
    else end = Math.max(end, item.end);
    cluster.push(item);
    if (credentialItems.has(item)) protectedCluster = true;
  }
  if (cluster.length > 0) flush();
  return result;
}

export function redactPii(text: string): { text: string; redactions: Redaction[] } {
  const candidates: Redaction[] = [];
  for (const pattern of PATTERNS) {
    const re = new RegExp(pattern.source.source, pattern.source.flags);
    for (const match of text.matchAll(re)) {
      const raw = match[0];
      if (!raw || match.index === undefined) continue;
      if (pattern.validate && !pattern.validate(raw)) continue;
      candidates.push({
        type: pattern.type,
        start: match.index,
        end: match.index + raw.length,
      });
    }
  }
  const combined = protectCredentialSpans(candidates, credentialSpans(text));
  combined.sort((a, b) => a.start - b.start || b.end - b.start - (a.end - a.start) || priority(a.type) - priority(b.type));
  const chosen: Redaction[] = [];
  let cursor = 0;
  for (const candidate of combined) {
    if (candidate.start < cursor) continue;
    chosen.push(candidate);
    cursor = candidate.end;
  }
  let out = "";
  let at = 0;
  for (const hit of chosen) {
    out += text.slice(at, hit.start);
    out += `[REDACTED:${hit.type}]`;
    at = hit.end;
  }
  out += text.slice(at);
  return { text: out, redactions: chosen };
}

function priority(type: PiiType): number {
  return PATTERNS.find((item) => item.type === type)?.priority ?? 99;
}

function luhn(digits: string): boolean {
  let sum = 0;
  let alternate = false;
  for (let i = digits.length - 1; i >= 0; i -= 1) {
    let n = digits.charCodeAt(i) - 48;
    if (n < 0 || n > 9) return false;
    if (alternate) {
      n *= 2;
      if (n > 9) n -= 9;
    }
    sum += n;
    alternate = !alternate;
  }
  return sum % 10 === 0 && sum > 0;
}
