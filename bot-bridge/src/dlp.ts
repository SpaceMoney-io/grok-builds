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
  candidates.sort((a, b) => a.start - b.start || b.end - b.start - (a.end - a.start) || priority(a.type) - priority(b.type));
  const chosen: Redaction[] = [];
  let cursor = 0;
  for (const candidate of candidates) {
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
