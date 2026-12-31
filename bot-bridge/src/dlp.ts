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
      /\b(?:(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z\-_]{30,})\b/gi,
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


function pyT(v: any): boolean {
  if (Array.isArray(v)) return v.length > 0;
  if (v instanceof Map || v instanceof Set) return v.size > 0;
  return Boolean(v);
}
function pyLen(v: any): number { return v instanceof Map || v instanceof Set ? v.size : v.length; }
function pyGet(v: any, k: any): any {
  if (v instanceof Map) return v.has(k) ? v.get(k) : undefined;
  if (k < 0) k += v.length;
  const value = v[k];
  if (value === undefined) throw new RangeError("index out of range");
  return value;
}
function pySetIndex(v: any, k: any, value: any): void {
  if (v instanceof Map) { v.set(k, value); return; }
  if (k < 0) k += v.length;
  v[k] = value;
}
function pyOr(a: () => any, b: () => any): any { const v = a(); return pyT(v) ? v : b(); }

function pySlice(v: any, a: number, b?: number): any { return v.slice(a, b); }
function pyIter(v: any): any { return v; }
function pyRange(a: number, b?: number, step: number = 1): number[] {
  let start = 0, end = a;
  if (b !== undefined) { start = a; end = b; }
  const out: number[] = [];
  if (step > 0) for (let i = start; i < end; i += step) out.push(i);
  else for (let i = start; i > end; i += step) out.push(i);
  return out;
}
function pyList(v: any): any[] { return Array.from(v ?? []); }
function pySet(v?: any): Set<any> { return new Set(v ?? []); }
function pyEnumerate(v: any): any[] { return Array.from(v).map((x: any, i: number) => [i, x]); }
function pyInt(v: any, base: number = 10): number { return parseInt(v, base); }
function pyChr(v: number): string { return String.fromCharCode(v); }
function pyAll(v: any): boolean { for (const x of v) if (!pyT(x)) return false; return true; }
function pyAny(v: any): boolean { for (const x of v) if (pyT(x)) return true; return false; }
function pySum(v: any): number { let n = 0; for (const x of v) n += Number(x); return n; }
function pyAdd(a: any, b: any): any { return Array.isArray(a) ? a.concat(b) : a + b; }
function pyMul(a: any, b: any): any { return Array.isArray(a) ? Array.from({ length: b }, () => a).flat() : typeof a === "string" ? a.repeat(b) : a * b; }
function pyEq(a: any, b: any): boolean {
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => pyEq(x, b[i]));
  return a === b;
}
function pyIn(container: any, value: any): boolean {
  if (typeof container === "string") return container.includes(value);
  if (container instanceof Map || container instanceof Set) return container.has(value);
  return container.some((x: any) => pyEq(x, value));
}
function pyCompare(a: any, b: any): number {
  if (Array.isArray(a) && Array.isArray(b)) {
    for (let i = 0; i < Math.min(a.length, b.length); i += 1) {
      const c = pyCompare(a[i], b[i]);
      if (c !== 0) return c;
    }
    return a.length - b.length;
  }
  return a < b ? -1 : a > b ? 1 : 0;
}
function pySort(v: any[], key: any): void {
  v.sort((a, b) => pyCompare(key ? key(a) : a, key ? key(b) : b));
}
function py_startswith(v: string, p: any, start: number = 0): boolean {
  return Array.isArray(p) ? p.some((x: string) => v.startsWith(x, start)) : v.startsWith(p, start);
}
function py_endswith(v: string, p: any): boolean {
  return Array.isArray(p) ? p.some((x: string) => v.endsWith(x)) : v.endsWith(p);
}
function py_append(v: any[], x: any): void { v.push(x); }
function py_extend(v: any[], x: any): void { for (const item of x) v.push(item); }
function py_isalnum(v: string): boolean { return v.length > 0 && /^[\p{L}\p{N}]+$/u.test(v); }
function py_isalpha(v: string): boolean { return v.length > 0 && /^\p{L}+$/u.test(v); }
function py_isdigit(v: string): boolean { return v.length > 0 && /^[0-9]+$/.test(v); }
function py_isspace(v: string): boolean { return v.length > 0 && /^\s+$/.test(v); }
function py_isascii(v: string): boolean { for (let i = 0; i < v.length; i += 1) if (v.charCodeAt(i) > 127) return false; return true; }
function py_lower(v: string): string { return v.toLowerCase(); }
function py_isupper(v: string): boolean { return v !== v.toLowerCase() && v === v.toUpperCase(); }
function py_islower(v: string): boolean { return v !== v.toUpperCase() && v === v.toLowerCase(); }
function py_join(sep: string, v: any): string { return Array.from(v).join(sep); }
function py_get(v: any, k: any, d: any = null): any { return v instanceof Map ? (v.has(k) ? v.get(k) : d) : v.get(k, d); }
function py_replace(v: string, a: string, b: string): string { return v.split(a).join(b); }
function py_find(v: string, sub: string, start: number = 0): number { return v.indexOf(sub, start); }

let _SENSITIVE_WORDS = [["password"], ["passwords"], ["passwd"], ["pwd"], ["secret"], ["secrets"], ["token"], ["tokens"], ["apikey"], ["api", "key"], ["access", "key"], ["accesskey"], ["private", "key"], ["privatekey"], ["client", "secret"], ["authorization"], ["credential"], ["credentials"], ["secretkey"]];
let _SAFE_ASSIGNMENTS = new Set(["", "none", "null", "true", "false", "undefined", "str", "string", "int", "float", "bool", "boolean", "bytes", "any", "object", "number", "unknown", "secret", "dict", "list", "optional", "[]", "{}"]);
let _TOKEN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-";
let _B64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=";
function _key_words(key: any): any {
  let c: any, current: any, i: any, nxt: any, prev: any, words: any;
  words = [];
  current = [];
  for (const __loop1 of pyIter(pyEnumerate(key))) {
    [i, c] = __loop1;
    if (py_isalnum(c)) {
      if ((pyT(current) && py_isupper(c))) {
        prev = (pyT(i) ? pyGet(key, (i - 1)) : "");
        nxt = (((pyAdd(i, 1) < pyLen(key))) ? pyGet(key, pyAdd(i, 1)) : "");
        if ((py_islower(prev) || (py_isupper(prev) && py_islower(nxt)))) {
          py_append(words, py_lower(py_join("", current)));
          current = [];
        }
      }
      py_append(current, c);
    } else {
      if (pyT(current)) {
        py_append(words, py_lower(py_join("", current)));
        current = [];
      }
    }
  }
  if (pyT(current)) {
    py_append(words, py_lower(py_join("", current)));
  }
  return words;
}
function _sensitive_key(key: any): any {
  let n: any, pattern: any, words: any;
  words = _key_words(key);
  if ((!pyT(words))) {
    return false;
  }
  for (const __loop2 of pyIter(_SENSITIVE_WORDS)) {
    pattern = __loop2;
    n = pyLen(pattern);
    if ((((pyLen(words) >= n)) && (pyEq(pyList(pySlice(words, (-n), undefined)), pattern)))) {
      return true;
    }
  }
  return false;
}
function _decode_view(text: any): any {
  let c: any, changed: any, current: any, d: any, decoded: any, digits: any, end: any, ends: any, entity: any, hexdigits: any, i: any, k: any, limit: any, n: any, named: any, ne: any, ns: any, out: any, p: any, starts: any, value: any;
  starts = pyList(pyRange(pyLen(text)));
  ends = pyList(pyRange(1, pyAdd(pyLen(text), 1)));
  current = text;
  hexdigits = "0123456789abcdefABCDEF";
  named = new Map<any, any>([["sol", "/"], ["equals", "="], ["colon", ":"], ["quot", "'"], ["apos", "'"], ["amp", "&"], ["period", "."], ["commat", "@"], ["plus", "+"], ["quest", "?"], ["nbsp", " "], ["percnt", "%"], ["num", "#"], ["lsqb", "["], ["rsqb", "]"]]);
  for (const __loop3 of pyIter(pyRange(3))) {

    if ((((!pyIn(current, "%"))) && ((!pyIn(current, "\\"))) && ((!pyIn(current, "&"))))) {
      break;
    }
    out = [];
    ns = [];
    ne = [];
    i = 0;
    n = pyLen(current);
    changed = false;
    while (((i < n))) {
      c = pyGet(current, i);
      decoded = null;
      end = pyAdd(i, 1);
      if (((pyEq(c, "%")) && ((pyAdd(i, 2) < n)) && (pyIn(hexdigits, pyGet(current, pyAdd(i, 1)))) && (pyIn(hexdigits, pyGet(current, pyAdd(i, 2)))))) {
        value = pyInt(pySlice(current, pyAdd(i, 1), pyAdd(i, 3)), 16);
        if (((value < 128))) {
          decoded = ((pyEq(value, 34)) ? "'" : pyChr(value));
          end = pyAdd(i, 3);
        }
      } else {
        if (((pyEq(c, "\\")) && ((pyAdd(i, 1) < n)))) {
          k = i;
          while ((((k < n)) && (pyEq(pyGet(current, k), "\\")))) {
            k = pyAdd(k, 1);
          }
          if (((k < n))) {
            d = pyGet(current, k);
            if ((pyEq(d, "/"))) {
              decoded = "/";
              end = pyAdd(k, 1);
            } else {
              if (((pyEq(d, "u")) && ((pyAdd(k, 4) < n)) && pyT(pyAll((() => {
const __c4: any[] = [];
  for (const __it5 of pyIter(pySlice(current, pyAdd(k, 1), pyAdd(k, 5)))) {
    let ch = __it5;
    __c4.push((pyIn(hexdigits, ch)));
  }
  return __c4;
})())))) {
                value = pyInt(pySlice(current, pyAdd(k, 1), pyAdd(k, 5)), 16);
                if (((value < 128))) {
                  decoded = ((pyEq(value, 34)) ? "'" : pyChr(value));
                  end = pyAdd(k, 5);
                }
              } else {
                if (((pyEq(d, "\"")) && (pyEq(((k - i) % 2), 1)))) {
                  decoded = "'";
                  end = pyAdd(k, 1);
                } else {
                  if ((pyIn(["n", "r", "t"], d))) {
                    decoded = ((pyEq(d, "n")) ? "\n" : " ");
                    end = pyAdd(k, 1);
                  }
                }
              }
            }
          }
          if (((decoded === null))) {
            for (const __loop6 of pyIter(pyRange(i, k))) {
              p = __loop6;
              py_append(out, pyGet(current, p));
              py_append(ns, pyGet(starts, p));
              py_append(ne, pyGet(ends, p));
            }
            i = k;
            continue;
          }
        } else {
          if ((pyEq(c, "&"))) {
            k = pyAdd(i, 1);
            limit = Math.min(n, pyAdd(i, 12));
            while ((((k < limit)) && ((!pyEq(pyGet(current, k), ";"))) && (py_isalnum(pyGet(current, k)) || (pyEq(pyGet(current, k), "#"))))) {
              k = pyAdd(k, 1);
            }
            if ((((k < limit)) && (pyEq(pyGet(current, k), ";")))) {
              entity = pySlice(current, pyAdd(i, 1), k);
              value = null;
              if (py_startswith(entity, ["#x", "#X"])) {
                digits = pySlice(entity, 2, undefined);
                if ((pyT(digits) && pyT(pyAll((() => {
const __c7: any[] = [];
  for (const __it8 of pyIter(digits)) {
    let ch = __it8;
    __c7.push((pyIn(hexdigits, ch)));
  }
  return __c7;
})())))) {
                  value = pyInt(digits, 16);
                }
              } else {
                if (py_startswith(entity, "#")) {
                  digits = pySlice(entity, 1, undefined);
                  if ((pyT(digits) && pyT(pyAll((() => {
const __c9: any[] = [];
  for (const __it10 of pyIter(digits)) {
    let ch = __it10;
    __c9.push((("0" <= ch) && (ch <= "9")));
  }
  return __c9;
})())))) {
                    value = pyInt(digits, 10);
                  }
                }
              }
              if ((((value !== null)) && ((value < 128)))) {
                decoded = ((pyEq(value, 34)) ? "'" : pyChr(value));
              } else {
                if ((pyIn(named, entity))) {
                  decoded = pyGet(named, entity);
                }
              }
              if (((decoded !== null))) {
                end = pyAdd(k, 1);
              }
            }
          }
        }
      }
      if (((decoded === null))) {
        py_append(out, c);
        py_append(ns, pyGet(starts, i));
        py_append(ne, pyGet(ends, i));
      } else {
        py_append(out, decoded);
        py_append(ns, pyGet(starts, i));
        py_append(ne, pyGet(ends, (end - 1)));
        changed = true;
      }
      i = end;
    }
    current = py_join("", out);
    [starts, ends] = [ns, ne];
    if ((!pyT(changed))) {
      break;
    }
  }
  return [current, starts, ends];
}
function _credential_details(original: any, include_email: any = false): any {
  let a: any, account: any, account_end: any, add_marker: any, after: any, after_quote: any, all_space_ends: any, alphabet: any, arr: any, assignment_ends: any, ats: any, authority_at: any, b: any, before: any, body: any, boolean: any, boundary: any, c: any, ch: any, colon: any, colon_at: any, consumed: any, credential_ends: any, digits: any, dot: any, end: any, ends: any, finish: any, first: any, first_colon: any, following: any, found: any, i: any, inside: any, is_sig: any, json_depth: any, jwt_ends: any, k: any, key: any, key_quoted: any, kind: any, label: any, last_nonpunct: any, lim: any, limit: any, line_end: any, low: any, lower: any, m: any, mapped: any, merged: any, merged_kind: any, minimum: any, n: any, next_at: any, numeric: any, old_a: any, old_b: any, old_kind: any, operator: any, p: any, pair_ends: any, part: any, parts: any, plus_ends: any, prefix: any, prefix_joined: any, prefixes: any, q: any, qch: any, quote: any, quote_ends: any, r: any, reference: any, scheme: any, segment: any, sensitive: any, sep: any, skip: any, space_ends: any, start: any, starts: any, starts_here: any, strong: any, text: any, trimmed_ends: any, upper: any, url_ends: any, valid: any, value: any, wanted: any, word: any;
  [text, starts, ends] = _decode_view(original);
  n = pyLen(text);
  lower = py_join("", (() => {
const __c11: any[] = [];
  for (const __it12 of pyIter(text)) {
    let c = __it12;
    __c11.push((py_isascii(c) ? py_lower(c) : c));
  }
  return __c11;
})());
  found = [];
  function at(i: any): any {
    return (((0 <= i) && (i < n)) ? pyGet(text, i) : "");
  }
  function ident(c: any): any {
    return (pyT(pyT(c)) && pyT(py_isascii(c)) && (pyOr(() => py_isalnum(c), () => (pyIn("_-", c)))));
  }
  function match(i: any, word: any): any {
    return py_startswith(lower, word, i);
  }
  function dotted(i: any, alphabet: any = _TOKEN_ALPHABET): any {
    let c: any;
    while (((i < n))) {
      c = pyGet(text, i);
      if ((pyIn(alphabet, c))) {
        i = pyAdd(i, 1);
      } else {
        if (((pyEq(c, ".")) && ((pyAdd(i, 1) < n)) && (pyIn(alphabet, pyGet(text, pyAdd(i, 1)))))) {
          i = pyAdd(i, 1);
        } else {
          break;
        }
      }
    }
    return i;
  }
  function marker(i: any): any {
    let k: any;
    if (pyT(match(i, "[redacted]"))) {
      return pyAdd(i, 10);
    }
    if (pyT(match(i, "[redacted:"))) {
      k = pyAdd(i, 10);
      while ((((k < n)) && ((k < pyAdd(i, 30))) && (py_isalnum(pyGet(text, k)) || (pyEq(pyGet(text, k), "_"))))) {
        k = pyAdd(k, 1);
      }
      if ((((k < n)) && (pyEq(pyGet(text, k), "]")))) {
        return pyAdd(k, 1);
      }
    }
    return (-1);
  }
  credential_ends = pyMul([n], pyAdd(n, 1));
  url_ends = pyMul([n], pyAdd(n, 1));
  for (const __loop13 of pyIter(pyRange((n - 1), (-1), (-1)))) {
    p = __loop13;
    ch = pyGet(text, p);
    if ((py_isspace(ch) || (pyIn("\"'<>(),;[]{}\\|&", ch)))) {
      pySetIndex(credential_ends, p, p);
    } else {
      pySetIndex(credential_ends, p, pyGet(credential_ends, pyAdd(p, 1)));
    }
    if (((pyEq(pyGet(credential_ends, p), p)) || (pyIn("?#", ch)))) {
      pySetIndex(url_ends, p, p);
    } else {
      pySetIndex(url_ends, p, pyGet(url_ends, pyAdd(p, 1)));
    }
  }
  authority_at = pyMul([(-1)], pyAdd(n, 1));
  next_at = (-1);
  for (const __loop14 of pyIter(pyRange((n - 1), (-1), (-1)))) {
    p = __loop14;
    ch = pyGet(text, p);
    if ((py_isspace(ch) || (pyIn("\"'<>/?#", ch)))) {
      next_at = (-1);
    } else {
      if (((pyEq(ch, "@")) && (pyEq(next_at, (-1))))) {
        next_at = p;
      }
    }
    pySetIndex(authority_at, p, next_at);
  }
  first_colon = pyMul([(-1)], pyAdd(n, 1));
  colon_at = (-1);
  for (const __loop15 of pyIter(pyRange((n - 1), (-1), (-1)))) {
    p = __loop15;
    ch = pyGet(text, p);
    if ((py_isspace(ch) || (pyIn("\"'<>/?#", ch)))) {
      colon_at = (-1);
    } else {
      if ((pyEq(ch, ":"))) {
        colon_at = p;
      }
    }
    pySetIndex(first_colon, p, colon_at);
  }
  trimmed_ends = pyMul([0], pyAdd(n, 1));
  last_nonpunct = 0;
  for (const __loop16 of pyIter(pyRange(n))) {
    p = __loop16;
    if (((!pyIn(".!?:", pyGet(text, p))))) {
      last_nonpunct = pyAdd(p, 1);
    }
    pySetIndex(trimmed_ends, pyAdd(p, 1), last_nonpunct);
  }
  function credential(i: any): any {
    if (((i >= n))) {
      return n;
    }
    return Math.max(i, pyGet(trimmed_ends, pyGet(credential_ends, i)));
  }
  space_ends = pyMul([n], pyAdd(n, 1));
  plus_ends = pyMul([n], pyAdd(n, 1));
  all_space_ends = pyMul([n], pyAdd(n, 1));
  for (const __loop17 of pyIter(pyRange((n - 1), (-1), (-1)))) {
    p = __loop17;
    pySetIndex(space_ends, p, ((pyIn(" \t", pyGet(text, p))) ? pyGet(space_ends, pyAdd(p, 1)) : p));
    pySetIndex(plus_ends, p, ((pyIn(" \t+", pyGet(text, p))) ? pyGet(plus_ends, pyAdd(p, 1)) : p));
    pySetIndex(all_space_ends, p, (py_isspace(pyGet(text, p)) ? pyGet(all_space_ends, pyAdd(p, 1)) : p));
  }
  function horizontal(i: any, plus: any = false): any {
    if (((i >= n))) {
      return n;
    }
    return (pyT(plus) ? pyGet(plus_ends, i) : pyGet(space_ends, i));
  }
  function shaped(value: any, strong: any = false): any {
    let has_digit: any, has_symbol: any;
    if (((!pyT(value)) || (pyIn(_SAFE_ASSIGNMENTS, py_lower(value))))) {
      return false;
    }
    if (((pyIn(value, "{")) || (pyIn(value, "}")) || py_startswith(value, "$"))) {
      return false;
    }
    if (pyT(strong)) {
      return true;
    }
    has_digit = pyAny((() => {
const __c18: any[] = [];
  for (const __it19 of pyIter(value)) {
    let c = __it19;
    __c18.push(py_isdigit(c));
  }
  return __c18;
})());
    has_symbol = pyAny((() => {
const __c20: any[] = [];
  for (const __it21 of pyIter(value)) {
    let c = __it21;
    __c20.push((pyIn("/+_=.-~", c)));
  }
  return __c20;
})());
    if ((((pyLen(value) >= 6)) && (pyT(has_digit) || pyT(has_symbol)))) {
      return true;
    }
    if ((((pyLen(value) >= 12)) && pyT(pyAny((() => {
const __c22: any[] = [];
  for (const __it23 of pyIter(value)) {
    let c = __it23;
    __c22.push(py_isupper(c));
  }
  return __c22;
})())) && pyT(pyAny((() => {
const __c24: any[] = [];
  for (const __it25 of pyIter(value)) {
    let c = __it25;
    __c24.push(py_islower(c));
  }
  return __c24;
})())))) {
      return true;
    }
    return ((pyLen(value) >= 20));
  }
  function add(a: any, b: any, kind: any = "api_key"): any {
    if (((b > a))) {
      py_append(found, [a, b, kind]);
    }
  }
  function auth_context(i: any): any {
    let begin: any, end: any, k: any, limit: any, word: any;
    k = (i - 1);
    limit = Math.max((-1), (i - 25));
    while ((((k > limit)) && (pyIn(py_replace(" \t\"'=:$", "$", ""), pyGet(text, k))))) {
      k = (k - 1);
    }
    if ((((k >= 0)) && (pyIn("f$:", pyGet(text, k))))) {
      k = (k - 1);
      while ((((k > limit)) && (pyIn(" \t\"'=:{", pyGet(text, k))))) {
        k = (k - 1);
      }
    }
    end = pyAdd(k, 1);
    begin = end;
    while ((((begin > 0)) && (((end - begin) < 24)) && pyT(ident(pyGet(text, (begin - 1)))))) {
      begin = (begin - 1);
    }
    word = pySlice(lower, begin, end);
    return (((pyEq(word, "authorization")) || ((pyEq(word, "auth")) || pyOr(() => py_endswith(word, "_authorization"), () => py_endswith(word, "-authorization")))));
  }
  function digest_end(i: any): any {
    let end: any, k: any, p: any, q: any, qchar: any;
    k = i;
    end = i;
    while (((k < n))) {
      p = k;
      while ((((p < n)) && (py_isalnum(pyGet(text, p)) || (pyIn("_-", pyGet(text, p)))))) {
        p = pyAdd(p, 1);
      }
      if (((pyEq(p, k)) || ((!pyEq(at(p), "="))))) {
        break;
      }
      p = pyAdd(p, 1);
      if (((pyIn(["'", "\""], at(p))) && pyT(at(p)))) {
        qchar = at(p);
        p = pyAdd(p, 1);
        while ((((p < n)) && ((!pyEq(pyGet(text, p), qchar))) && ((!pyEq(pyGet(text, p), "\n"))))) {
          p = pyAdd(p, ((pyEq(pyGet(text, p), "\\")) ? 2 : 1));
        }
        p = Math.min(p, n);
        if ((pyEq(at(p), qchar))) {
          p = pyAdd(p, 1);
        }
      } else {
        while ((((p < n)) && (!py_isspace(pyGet(text, p))) && ((!pyIn(",\"'", pyGet(text, p)))))) {
          p = pyAdd(p, 1);
        }
      }
      end = p;
      q = horizontal(p, true);
      if ((pyEq(at(q), ","))) {
        k = horizontal(pyAdd(q, 1), true);
      } else {
        break;
      }
    }
    return end;
  }
  jwt_ends = [];
  function jwt_segment_end(start: any, alphabet: any): any {
    let allowed: any, pos: any;
    if ((!pyT(jwt_ends))) {
      py_extend(jwt_ends, pyMul([n], pyAdd(n, 1)));
      allowed = pySet(alphabet);
      for (const __loop26 of pyIter(pyRange((n - 1), (-1), (-1)))) {
        pos = __loop26;
        pySetIndex(jwt_ends, pos, ((pyIn(allowed, pyGet(text, pos))) ? pyGet(jwt_ends, pyAdd(pos, 1)) : pos));
      }
    }
    return (((start < n)) ? pyGet(jwt_ends, start) : n);
  }
  i = 0;
  consumed = new Map<any, any>([]);
  while (((i < n))) {
    c = pyGet(lower, i);
    if (((pyEq(c, "-")) && py_startswith(text, "-----BEGIN ", i))) {
      k = pyAdd(i, 11);
      limit = Math.min(n, pyAdd(k, 60));
      while ((((k < limit)) && (!py_startswith(text, "-----", k)) && (py_isupper(pyGet(text, k)) || (pyEq(pyGet(text, k), " "))))) {
        k = pyAdd(k, 1);
      }
      label = pySlice(text, pyAdd(i, 11), k);
      if ((py_startswith(text, "-----", k) && py_endswith(label, "PRIVATE KEY"))) {
        p = pyAdd(k, 5);
        finish = (-1);
        while (((p < n))) {
          if (py_startswith(text, "-----END ", p)) {
            q = pyAdd(p, 9);
            lim = Math.min(n, pyAdd(q, 60));
            while ((((q < lim)) && (!py_startswith(text, "-----", q)))) {
              q = pyAdd(q, 1);
            }
            if (py_startswith(text, "-----", q)) {
              finish = pyAdd(q, 5);
            }
            break;
          }
          if ((py_startswith(text, "-----BEGIN ", p) && ((!pyEq(p, pyAdd(k, 5)))))) {
            break;
          }
          p = pyAdd(p, 1);
        }
        if ((pyEq(finish, (-1)))) {
          body = pyAdd(k, 5);
          q = body;
          finish = body;
          while ((((q < p)) && ((pyIn(_B64_ALPHABET, pyGet(text, q))) || py_isspace(pyGet(text, q))))) {
            q = pyAdd(q, 1);
            if ((!py_isspace(pyGet(text, (q - 1))))) {
              finish = q;
            }
          }
          add(i, finish);
          i = Math.max(pyAdd(i, 1), p);
          continue;
        }
        add(i, finish);
        i = finish;
        continue;
      }
    }
    if (((pyEq(c, "d")) && (pyT(match(i, "discord.com")) || pyT(match(i, "discordapp.com"))))) {
      k = pyAdd(i, (pyT(match(i, "discord.com")) ? 11 : 14));
      if ((pyEq(at(k), "."))) {
        k = pyAdd(k, 1);
      }
      if ((pyEq(at(k), ":"))) {
        q = pyAdd(k, 1);
        while ((((q < n)) && ((q < pyAdd(k, 6))) && py_isdigit(pyGet(text, q)))) {
          q = pyAdd(q, 1);
        }
        if (((q > pyAdd(k, 1)))) {
          k = q;
        }
      }
      if (pyT(match(k, "/api/"))) {
        k = pyAdd(k, 5);
        valid = true;
        if (((pyEq(py_lower(at(k)), "v")) && py_isdigit(at(pyAdd(k, 1))))) {
          k = pyAdd(k, 2);
          while ((((k < n)) && py_isdigit(pyGet(text, k)))) {
            k = pyAdd(k, 1);
          }
          if ((pyEq(at(k), "/"))) {
            k = pyAdd(k, 1);
          } else {
            valid = false;
          }
        }
        if ((pyT(valid) && pyT(match(k, "webhooks/")))) {
          start = pyAdd(k, 9);
          k = start;
          while ((((k < n)) && py_isascii(pyGet(text, k)) && py_isdigit(pyGet(text, k)))) {
            k = pyAdd(k, 1);
          }
          if ((((k > start)) && (pyEq(at(k), "/")))) {
            k = pyAdd(k, 1);
            end = dotted(k);
            if (((end > k))) {
              add(start, end);
            }
          }
        }
      }
    }
    if (((pyEq(c, "h")) && pyT(match(i, "hooks.slack.com/")))) {
      k = pyAdd(i, pyLen("hooks.slack.com/"));
      for (const __loop27 of pyIter(["services/", "workflows/", "triggers/"])) {
        part = __loop27;
        if (pyT(match(k, part))) {
          start = pyAdd(k, pyLen(part));
          end = (((start < n)) ? pyGet(url_ends, start) : n);
          if ((((end > start)) && (pyEq(marker(start), (-1))))) {
            add(start, end);
          }
          break;
        }
      }
    }
    if (((pyEq(c, "w")) && pyT(match(i, "webhook.office.com/")))) {
      start = pyAdd(i, pyLen("webhook.office.com/"));
      end = (((start < n)) ? pyGet(url_ends, start) : n);
      if ((((end > start)) && (pyEq(marker(start), (-1))))) {
        add(start, end);
      }
    }
    if (((pyEq(c, "o")) && (pyT(match(i, "outlook.office.com/webhook/")) || pyT(match(i, "outlook.office365.com/webhook/"))))) {
      start = pyAdd(i, (pyT(match(i, "outlook.office.com/webhook/")) ? pyLen("outlook.office.com/webhook/") : pyLen("outlook.office365.com/webhook/")));
      end = (((start < n)) ? pyGet(url_ends, start) : n);
      if ((((end > start)) && (pyEq(marker(start), (-1))))) {
        add(start, end);
      }
    }
    if (((pyEq(c, ":")) && py_startswith(text, "://", i))) {
      start = pyAdd(i, 3);
      if (((start < n))) {
        ats = pyGet(authority_at, start);
        colon = pyGet(first_colon, start);
        if ((((ats > start)) && ((!pyEq(colon, (-1)))) && ((pyAdd(colon, 1) < ats)) && (pyEq(marker(pyAdd(colon, 1)), (-1))))) {
          add(pyAdd(colon, 1), ats);
        }
      }
    }
    if (((pyEq(c, "s")) && (pyT(match(i, "sharedkeylite")) || pyT(match(i, "sharedkey"))))) {
      if (((pyEq(i, 0)) || (!py_isalnum(pyGet(text, (i - 1)))))) {
        k = pyAdd(i, (pyT(match(i, "sharedkeylite")) ? 13 : 9));
        sep = horizontal(k, true);
        if (((sep > k))) {
          k = sep;
          quote = (((pyIn(["'", "\""], at(k))) && pyT(at(k))) ? at(k) : "");
          if (pyT(quote)) {
            k = pyAdd(k, 1);
          }
          account = k;
          while ((((k < n)) && pyT(ident(pyGet(text, k))))) {
            k = pyAdd(k, 1);
          }
          account_end = k;
          if ((pyT(quote) && (pyEq(at(k), quote)))) {
            k = pyAdd(k, 1);
          }
          colon = horizontal(k, true);
          if ((((account_end > account)) && (pyEq(at(colon), ":")))) {
            value = horizontal(pyAdd(colon, 1));
            if (((pyIn(["'", "\""], at(value))) && pyT(at(value)))) {
              value = pyAdd(value, 1);
            }
            m = marker(value);
            if (((!pyEq(m, (-1))))) {
              while ((pyEq(at(m), "]"))) {
                m = pyAdd(m, 1);
              }
              following = horizontal(m);
              end = credential(following);
              if ((((following > m)) && pyT(shaped(pySlice(text, following, end))))) {
                add(account, end);
              }
            } else {
              end = credential(value);
              if (((end > value))) {
                add(account, end);
              }
            }
          } else {
            if (((!pyEq(marker(sep), (-1))))) {
              m = marker(sep);
              following = horizontal(m);
              end = credential(following);
              if ((((following > m)) && pyT(shaped(pySlice(text, following, end))))) {
                add(sep, end);
              }
            }
          }
        }
      }
    }
    if ((pyIn(["a", "b", "d", "n", "t"], c))) {
      for (const __loop28 of pyIter(["bearer", "basic", "digest", "negotiate", "token", "apikey"])) {
        scheme = __loop28;
        if ((((!pyEq(pyGet(scheme, 0), c))) || (!pyT(match(i, scheme))))) {
          continue;
        }
        after = pyAdd(i, pyLen(scheme));
        prefix_joined = (pyT(((i > 0))) && pyT(py_isalnum(pyGet(text, (i - 1)))) && pyT(py_isupper(pyGet(text, i))) && (pyIn(["bearer", "basic"], scheme)));
        if ((((i > 0)) && (py_isalnum(pyGet(text, (i - 1))) || (pyEq(pyGet(text, (i - 1)), "_"))) && (!pyT(prefix_joined)))) {
          continue;
        }
        sep = (((after < n)) ? pyGet(all_space_ends, after) : n);
        if ((pyEq(sep, after))) {
          if ((pyEq(at(after), "+"))) {
            sep = pyAdd(after, 1);
          } else {
            continue;
          }
        }
        strong = auth_context(i);
        m = marker(sep);
        if (((!pyEq(m, (-1))))) {
          while ((pyEq(at(m), "]"))) {
            m = pyAdd(m, 1);
          }
          following = horizontal(m);
          end = credential(following);
          if ((((following > m)) && pyT(shaped(pySlice(text, following, end))))) {
            add(i, end);
          }
          continue;
        }
        if ((pyEq(scheme, "digest"))) {
          end = digest_end(sep);
          if (((end > sep))) {
            add(sep, end);
            continue;
          }
        }
        end = credential(sep);
        value = pySlice(text, sep, end);
        if ((pyIn(["(", "["], at((((sep < n)) ? pyGet(credential_ends, sep) : n))))) {
          continue;
        }
        if (pyT(shaped(value, strong))) {
          add(i, end);
        }
      }
    }
    boundary = (((pyEq(i, 0)) || (!pyT((pyT(py_isascii(pyGet(text, (i - 1)))) && (pyOr(() => py_isalnum(pyGet(text, (i - 1))), () => (pyEq(pyGet(text, (i - 1)), "_")))))))));
    if ((pyT(boundary) && py_isascii(pyGet(text, i)) && py_isalnum(pyGet(text, i)))) {
      prefixes = [["ghp_", 20], ["gho_", 20], ["ghu_", 20], ["ghs_", 20], ["ghr_", 20], ["github_pat_", 20], ["sk-", 16], ["xoxb-", 10], ["xoxp-", 10], ["xoxa-", 10], ["xoxr-", 10], ["xoxs-", 10], ["sk_live_", 8], ["sk_test_", 8], ["pk_live_", 8], ["pk_test_", 8]];
      if ((pyIn(["g", "s", "x", "p"], c))) {
        for (const __loop29 of pyIter(prefixes)) {
          [prefix, minimum] = __loop29;
          if (((pyEq(pyGet(prefix, 0), c)) && pyT(match(i, prefix)))) {
            end = py_get(consumed, "token", (-1));
            key = pyAdd(i, pyLen(prefix));
            if (((end <= key))) {
              end = dotted(key);
              pySetIndex(consumed, "token", end);
            }
            if ((((end - key) >= minimum))) {
              add(i, end);
            }
            break;
          }
        }
      }
      if (((pyEq(c, "a")) && (py_startswith(text, "AKIA", i) || py_startswith(text, "ASIA", i)))) {
        k = pyAdd(i, 4);
        while ((((k < n)) && ((k < pyAdd(i, 20))) && (py_isdigit(pyGet(text, k)) || (("A" <= pyGet(text, k)) && (pyGet(text, k) <= "Z"))))) {
          k = pyAdd(k, 1);
        }
        if ((pyEq(k, pyAdd(i, 20)))) {
          add(i, (((pyEq(at(k), ".")) && ((dotted(pyAdd(k, 1)) > pyAdd(k, 1)))) ? dotted(k) : k));
        }
      }
      if (((pyEq(c, "a")) && py_startswith(text, "AIza", i))) {
        end = dotted(pyAdd(i, 4));
        if (((((end - i) - 4) >= 30))) {
          add(i, end);
        }
      }
      if (((pyEq(c, "e")) && py_startswith(text, "eyJ", i))) {
        alphabet = pyAdd(_TOKEN_ALPHABET, "=");
        p = jwt_segment_end(i, alphabet);
        if (((pyEq(at(p), ".")) && ((p > pyAdd(i, 3))))) {
          q = jwt_segment_end(pyAdd(p, 1), alphabet);
          if (((q > pyAdd(p, 1)))) {
            if ((pyEq(at(q), "."))) {
              r = jwt_segment_end(pyAdd(q, 1), alphabet);
              add(i, r);
            } else {
              add(i, q);
            }
          }
        }
      }
    }
    i = pyAdd(i, 1);
  }
  function pairGet(start: any, defaultValue: any): any {
    let ch: any, depth: any, p: any, quote_char: any;
    depth = 0;
    quote_char = "";
    p = start;
    while (((p < n))) {
      ch = pyGet(text, p);
      if (pyT(quote_char)) {
        if ((pyEq(ch, "\\"))) {
          p = pyAdd(p, 2);
          continue;
        }
        if ((pyEq(ch, quote_char))) {
          quote_char = "";
        }
      } else {
        if ((pyIn(["'", "\""], ch))) {
          quote_char = ch;
        } else {
          if ((pyIn("[{", ch))) {
            depth = pyAdd(depth, 1);
          } else {
            if ((pyIn("]}", ch))) {
              depth = (depth - 1);
              if ((pyEq(depth, 0))) {
                return p;
              }
            }
          }
        }
      }
      p = pyAdd(p, 1);
    }
    return defaultValue;
  }
  const pairObject = { get: pairGet };
  pair_ends = pairObject;
  assignment_ends = pyMul([n], pyAdd(n, 1));
  quote_ends = new Map<any, any>([]);
  for (const __loop30 of pyIter(["'", "\""])) {
    qch = __loop30;
    arr = pyMul([n], pyAdd(n, 1));
    for (const __loop31 of pyIter(pyRange((n - 1), (-1), (-1)))) {
      p = __loop31;
      if ((pyEq(pyGet(text, p), qch))) {
        pySetIndex(arr, p, p);
      } else {
        if (((pyEq(pyGet(text, p), "\\")) && ((pyAdd(p, 1) < n)))) {
          pySetIndex(arr, p, (((pyAdd(p, 2) <= n)) ? pyGet(arr, pyAdd(p, 2)) : n));
        } else {
          pySetIndex(arr, p, pyGet(arr, pyAdd(p, 1)));
        }
      }
    }
    pySetIndex(quote_ends, qch, arr);
  }
  for (const __loop32 of pyIter(pyRange((n - 1), (-1), (-1)))) {
    p = __loop32;
    ch = pyGet(text, p);
    if ((py_isspace(ch) || (pyIn(",;&\"'<>{}[]()", ch)) || (pyEq(ch, pyChr(96))))) {
      pySetIndex(assignment_ends, p, p);
    } else {
      pySetIndex(assignment_ends, p, pyGet(assignment_ends, pyAdd(p, 1)));
    }
  }
  i = 0;
  while (((i < n))) {
    if ((!pyT(ident(pyGet(text, i))))) {
      i = pyAdd(i, 1);
      continue;
    }
    end = pyAdd(i, 1);
    while ((((end < n)) && pyT(ident(pyGet(text, end))))) {
      end = pyAdd(end, 1);
    }
    key = pySlice(text, i, end);
    sensitive = (pyT(((pyLen(key) <= 128))) && _sensitive_key(key));
    is_sig = (pyEq(pySlice(lower, i, end), "sig"));
    if (((!pyT(sensitive)) && (!pyT(is_sig)))) {
      i = end;
      continue;
    }
    k = horizontal(end);
    key_quoted = false;
    if (((pyIn(["'", "\""], at(k))) && pyT(at(k)))) {
      key_quoted = true;
      k = horizontal(pyAdd(k, 1));
    }
    if ((((!pyIn([":", "="], at(k)))) || (!pyT(at(k))))) {
      i = end;
      continue;
    }
    operator = at(k);
    k = pyAdd(k, 1);
    if (((pyEq(at(k), "=")) && (pyIn([":", "="], operator)))) {
      i = end;
      continue;
    }
    if (((pyEq(at(k), ">")) && (pyEq(operator, "=")))) {
      i = end;
      continue;
    }
    k = horizontal(k);
    if ((pyEq(at(k), "+"))) {
      q = k;
      while ((((q < n)) && (pyEq(pyGet(text, q), "+")))) {
        q = pyAdd(q, 1);
      }
      if ((pyT(at(q)) && (pyIn("'\"{[", at(q))))) {
        k = q;
      } else {
        if ((((q < n)) && (!py_isspace(at((k - 1)))) && (pyIn(original, "%")))) {
          k = q;
        }
      }
    }
    if (((pyIn(["|", ">"], at(k))) && pyT(at(k)))) {
      q = pyAdd(k, 1);
      if (((pyIn(["-", "+"], at(q))) && pyT(at(q)))) {
        q = pyAdd(q, 1);
      }
      q = horizontal(q);
      if ((pyEq(at(q), "\n"))) {
        q = pyAdd(q, 1);
        body = q;
        while (((q < n))) {
          line_end = py_find(text, "\n", q);
          if ((pyEq(line_end, (-1)))) {
            line_end = n;
          }
          if ((((q < n)) && (pyIn(" \t", pyGet(text, q))))) {
            q = Math.min(n, pyAdd(line_end, 1));
          } else {
            break;
          }
        }
        finish = q;
        while ((((finish > body)) && py_isspace(pyGet(text, (finish - 1))))) {
          finish = (finish - 1);
        }
        while ((((body < finish)) && py_isspace(pyGet(text, body)))) {
          body = pyAdd(body, 1);
        }
        add(body, finish);
        i = Math.max(end, q);
        continue;
      }
    }
    if (((pyIn(["{", "["], at(k))) && pyT(at(k)))) {
      if (((!pyEq(marker(k), (-1))))) {
        i = end;
        continue;
      }
      finish = py_get(pair_ends, k, n);
      q = pyAdd(k, 1);
      while (((q < finish))) {
        ch = pyGet(text, q);
        if ((pyIn(["'", "\""], ch))) {
          r = pyAdd(q, 1);
          while ((((r < finish)) && ((!pyEq(pyGet(text, r), ch))))) {
            r = pyAdd(r, ((pyEq(pyGet(text, r), "\\")) ? 2 : 1));
          }
          r = Math.min(r, finish);
          add_marker = marker(pyAdd(q, 1));
          if ((((r > pyAdd(q, 1))) && (pyEq(add_marker, (-1))))) {
            add(pyAdd(q, 1), r);
          }
          q = pyAdd(r, 1);
        } else {
          if (py_isdigit(ch)) {
            r = pyAdd(q, 1);
            while ((((r < finish)) && (py_isdigit(pyGet(text, r)) || (pyIn(".eE+-", pyGet(text, r)))))) {
              r = pyAdd(r, 1);
            }
            add(q, r, "json");
            q = r;
          } else {
            if (py_isalpha(ch)) {
              r = pyAdd(q, 1);
              while ((((r < finish)) && pyT(ident(pyGet(text, r))))) {
                r = pyAdd(r, 1);
              }
              word = pySlice(lower, q, r);
              if (((!pyIn(["null", "none"], word)))) {
                add(q, r, "json");
              }
              q = r;
            } else {
              q = pyAdd(q, 1);
            }
          }
        }
      }
      i = Math.max(end, finish);
      continue;
    }
    quote = "";
    if (((pyIn(["'", "\""], at(k))) && pyT(at(k)))) {
      quote = at(k);
      k = pyAdd(k, 1);
    }
    start = k;
    if (((!pyEq(marker(start), (-1))))) {
      i = end;
      continue;
    }
    if (pyT(quote)) {
      finish = (((start < n)) ? pyGet(pyGet(quote_ends, quote), start) : n);
    } else {
      finish = start;
      finish = (((start < n)) ? pyGet(assignment_ends, start) : n);
    }
    value = pySlice(text, start, finish);
    skip = (((!pyT(value)) || (pyT((pyIn(_SAFE_ASSIGNMENTS, py_lower(value)))) && (!pyT((pyT(is_sig) && value))))));
    if ((pyT(is_sig) && (pyIn([""], py_lower(value))))) {
      skip = true;
    }
    if (((!pyT(skip)) && (!pyT(quote)))) {
      following = at(finish);
      if ((pyIn(["(", "["], following))) {
        skip = true;
      } else {
        if (((pyIn(["f", "rf", "fr"], value)) && (pyIn(["'", "\""], following)))) {
          skip = true;
        } else {
          if (py_startswith(value, ["$", "{"])) {
            skip = true;
          } else {
            if (py_startswith(value, ["self.", "this.", "settings.", "opts.", "input.", "os.", "process.env.", "req.", "request.", "args.", "kwargs.", "item.", "body.", "data."])) {
              skip = true;
            } else {
              if ((py_endswith(value, ";") || (pyIn(["str:"], value)))) {
              }
            }
          }
        }
      }
    }
    if (((!pyT(skip)) && pyT(quote))) {
      after_quote = pyAdd(finish, 1);
      if (((pyEq(at(after_quote), ".")) && py_isalpha(at(pyAdd(after_quote, 1))))) {
        skip = true;
      } else {
        if ((pyEq(at(after_quote), "["))) {
          skip = true;
        }
      }
    }
    if (((!pyT(skip)) && (!pyT(quote)) && pyT(key_quoted) && (pyEq(operator, ":")))) {
      if ((pyT(value) && (py_isalpha(pyGet(value, 0)) || (pyEq(pyGet(value, 0), "_"))) && pyT(pyAll((() => {
const __c33: any[] = [];
  for (const __it34 of pyIter(value)) {
    let ch = __it34;
    __c33.push((pyOr(() => ident(ch), () => (pyEq(ch, ".")))));
  }
  return __c33;
})())))) {
        skip = true;
      }
    }
    if (((!pyT(skip)) && (pyEq(key, "SECRET")) && py_isdigit(value))) {
      skip = true;
    }
    if (((!pyT(skip)) && (!pyT(quote)) && (pyEq(operator, ":")))) {
      if (((pyEq(at(finish), "<")) && (pyEq(at(pyAdd(finish, 1)), "{")) && (pyIn(["Array", "ReadonlyArray", "Record", "Map", "Set", "Promise", "Partial", "Readonly"], value)))) {
        skip = true;
      } else {
        if (((i > 0))) {
          before = (i - 1);
          while ((((before >= 0)) && (pyIn(" \t", pyGet(text, before))))) {
            before = (before - 1);
          }
          if ((((before >= 0)) && (pyIn("{,", pyGet(text, before))) && (pyIn(value, ".")))) {
            parts = 0;
            segment = "";
            reference = true;
            for (const __loop35 of pyIter(pyAdd(value, "."))) {
              ch = __loop35;
              if ((pyEq(ch, "."))) {
                if ((!pyT(segment))) {
                  reference = false;
                }
                parts = pyAdd(parts, 1);
                segment = "";
              } else {
                if ((py_isascii(ch) && (py_islower(ch) || (pyEq(ch, "_"))))) {
                  segment = pyAdd(segment, ch);
                } else {
                  reference = false;
                }
              }
            }
            after = horizontal(finish);
            if ((pyT(reference) && (pyEq(parts, 2)) && (pyIn(["}", ","], at(after))) && pyT(at(after)))) {
              skip = true;
            }
          }
        }
      }
    }
    if (((!pyT(skip)) && pyT(quote) && ((start >= 2)))) {
      before = pyGet(text, (start - 2));
      if (((pyEq(before, "f")) && (((start < 3)) || (!pyT(ident(pyGet(text, (start - 3)))))) && (pyIn(value, "{")))) {
        skip = true;
      }
    }
    if (((!pyT(skip)) && py_endswith(pySlice(lower, i, end), "authorization") && (!pyT(quote)))) {
      first = py_lower(value);
      if ((pyIn(["bearer", "basic", "digest", "negotiate", "token", "apikey", "sharedkey", "sharedkeylite"], first))) {
        q = horizontal(finish);
        if ((pyEq(first, "digest"))) {
          finish = digest_end(q);
          start = q;
        } else {
          if ((pyIn(["sharedkey", "sharedkeylite"], first))) {
            r = q;
            if (((pyIn(["'", "\""], at(r))) && pyT(at(r)))) {
              qch = at(r);
              r = pyAdd(r, 1);
              while ((((r < n)) && ((!pyEq(pyGet(text, r), qch))) && (!py_isspace(pyGet(text, r))))) {
                r = pyAdd(r, 1);
              }
              if ((pyEq(at(r), qch))) {
                r = pyAdd(r, 1);
              }
            } else {
              while ((((r < n)) && pyT(ident(pyGet(text, r))))) {
                r = pyAdd(r, 1);
              }
            }
            r = horizontal(r);
            if ((pyEq(at(r), ":"))) {
              finish = credential(horizontal(pyAdd(r, 1)));
              start = q;
            } else {
              skip = true;
            }
          } else {
            finish = credential(q);
            start = q;
          }
        }
        if ((((finish <= start)) || ((!pyEq(marker(start), (-1)))) || (pyIn(["{", "$"], at(start))))) {
          skip = true;
        }
      }
    }
    if ((!pyT(skip))) {
      if (pyT(quote)) {
        add(start, finish);
      } else {
        while ((((finish > start)) && (pyEq(pyGet(text, (finish - 1)), ".")))) {
          finish = (finish - 1);
        }
        value = pySlice(text, start, finish);
        numeric = (pyT(pyT(value)) && pyAll((() => {
const __c36: any[] = [];
  for (const __it37 of pyIter(value)) {
    let ch = __it37;
    __c36.push((pyIn("0123456789.-", ch)));
  }
  return __c36;
})()));
        boolean = (pyIn(["true", "false"], py_lower(value)));
        if ((pyT(key_quoted) && (pyEq(operator, ":")) && (pyT(numeric) || pyT(boolean)))) {
          add(start, finish, "json");
        } else {
          add(start, finish);
        }
      }
    }
    i = ((!pyT(skip)) ? Math.max(end, finish) : end);
  }
  i = 0;
  while (((i < n))) {
    if (((!pyIn(_B64_ALPHABET, pyGet(text, i))))) {
      i = pyAdd(i, 1);
      continue;
    }
    end = pyAdd(i, 1);
    while ((((end < n)) && (pyIn(_B64_ALPHABET, pyGet(text, end))))) {
      end = pyAdd(end, 1);
    }
    starts_here = [i];
    for (const __loop38 of pyIter(pyRange(i, (end - 1)))) {
      p = __loop38;
      if ((pyIn("/=", pyGet(text, p)))) {
        py_append(starts_here, pyAdd(p, 1));
      }
    }
    for (const __loop39 of pyIter(starts_here)) {
      a = __loop39;
      b = pyAdd(a, 40);
      if (((b > end))) {
        break;
      }
      if ((((b < end)) && ((!pyEq(pyGet(text, b), "/"))))) {
        continue;
      }
      if ((((a > 0)) && pyT(ident(pyGet(text, (a - 1)))) && ((!pyEq(pyGet(text, (a - 1)), "/"))))) {
        continue;
      }
      if ((((b < n)) && pyT(ident(pyGet(text, b))))) {
        continue;
      }
      value = pySlice(text, a, b);
      upper = pySum((() => {
const __c40: any[] = [];
  for (const __it41 of pyIter(value)) {
    let ch = __it41;
    if (!pyT((("A" <= ch) && (ch <= "Z")))) continue;
    __c40.push(1);
  }
  return __c40;
})());
      low = pySum((() => {
const __c42: any[] = [];
  for (const __it43 of pyIter(value)) {
    let ch = __it43;
    if (!pyT((("a" <= ch) && (ch <= "z")))) continue;
    __c42.push(1);
  }
  return __c42;
})());
      digits = pySum((() => {
const __c44: any[] = [];
  for (const __it45 of pyIter(value)) {
    let ch = __it45;
    if (!pyT((("0" <= ch) && (ch <= "9")))) continue;
    __c44.push(1);
  }
  return __c44;
})());
      if ((((upper >= 2)) && ((low >= 2)) && ((digits >= 2)) && (!py_startswith(value, "/")))) {
        add(a, b);
      }
    }
    i = end;
  }
  if (pyT(include_email)) {
    for (const __loop46 of pyIter(pyRange(n))) {
      p = __loop46;
      if (((!pyEq(pyGet(text, p), "@")))) {
        continue;
      }
      a = p;
      while ((((a > 0)) && py_isascii(pyGet(text, (a - 1))) && (py_isalnum(pyGet(text, (a - 1))) || (pyIn("._%+-", pyGet(text, (a - 1))))))) {
        a = (a - 1);
      }
      b = pyAdd(p, 1);
      dot = (-1);
      while ((((b < n)) && py_isascii(pyGet(text, b)) && (py_isalnum(pyGet(text, b)) || (pyIn(".-", pyGet(text, b)))))) {
        if ((pyEq(pyGet(text, b), "."))) {
          dot = b;
        }
        b = pyAdd(b, 1);
      }
      while ((((b > pyAdd(p, 1))) && (pyIn(".-", pyGet(text, (b - 1)))))) {
        b = (b - 1);
      }
      if ((((a < p)) && ((dot > pyAdd(p, 1))) && ((((b - dot) - 1) >= 2)))) {
        add(a, b, "email");
      }
    }
  }
  json_depth = new Map<any, any>([]);
  if (pyT(pyAny((() => {
const __c47: any[] = [];
  for (const __it48 of pyIter(found)) {
    let entry = __it48;
    __c47.push((pyEq(pyGet(entry, 2), "json")));
  }
  return __c47;
})()))) {
    wanted = (() => {
const __c49: any[] = [];
  for (const __it50 of pyIter(found)) {
    let [a, b, kind] = __it50;
    if (!pyT((pyT((pyEq(kind, "json"))) && ((a < b))))) continue;
    __c49.push(pyGet(starts, a));
  }
  return new Set(__c49);
})();
    inside = false;
    p = 0;
    while (((p < pyLen(original)))) {
      if ((pyIn(wanted, p))) {
        pySetIndex(json_depth, p, (pyT(inside) ? 1 : 0));
      }
      ch = pyGet(original, p);
      if ((pyT(inside) && (pyEq(ch, "\\")))) {
        p = pyAdd(p, 2);
        continue;
      }
      if ((pyEq(ch, "\""))) {
        inside = (!pyT(inside));
      }
      p = pyAdd(p, 1);
    }
  }
  mapped = (() => {
const __c51: any[] = [];
  for (const __it52 of pyIter(found)) {
    let [a, b, kind] = __it52;
    if (!pyT(((a < b)))) continue;
    __c51.push([pyGet(starts, a), pyGet(ends, (b - 1)), (((pyEq(kind, "json")) && pyT(py_get(json_depth, pyGet(starts, a), 0))) ? "json_escaped" : kind)]);
  }
  return __c51;
})();
  pySort(mapped, ((x: any) => [pyGet(x, 0), (-pyGet(x, 1))]));
  merged = [];
  for (const __loop53 of pyIter(mapped)) {
    [a, b, kind] = __loop53;
    if ((pyT(merged) && ((a < pyGet(pyGet(merged, (-1)), 1))))) {
      [old_a, old_b, old_kind] = pyGet(merged, (-1));
      merged_kind = old_kind;
      if (((pyEq(old_kind, "email")) && ((!pyEq(kind, "email"))))) {
        merged_kind = kind;
      }
      if (((pyEq(old_kind, "json")) && ((!pyEq(kind, "json"))))) {
        merged_kind = kind;
      }
      pySetIndex(merged, (-1), [old_a, Math.max(old_b, b), merged_kind]);
    } else {
      py_append(merged, [a, b, kind]);
    }
  }
  return merged;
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


function linearEmailMatches(re: RegExp, text: string): Array<{ 0: string; index: number }> {
  const result: Array<{ 0: string; index: number }> = [];
  const local = (c: string): boolean => /[A-Z0-9._%+-]/i.test(c);
  const word = (c: string): boolean => /[A-Z0-9_]/i.test(c);
  const sticky = new RegExp(re.source, re.flags.replace("g", "") + "y");
  let lastEnd = 0;
  let p = text.indexOf("@");
  while (p !== -1) {
    let start = p;
    while (start > lastEnd && local(text[start - 1]!)) start--;
    let matched: RegExpExecArray | null = null;
    while (start < p) {
      const previous = start > 0 ? text[start - 1]! : "";
      if (word(previous) !== word(text[start]!)) {
        sticky.lastIndex = start;
        matched = sticky.exec(text);
        break;
      }
      start++;
    }
    if (matched) {
      result.push(matched as RegExpMatchArray as { 0: string; index: number });
      lastEnd = matched.index + matched[0].length;
      p = text.indexOf("@", lastEnd);
    } else {
      p = text.indexOf("@", p + 1);
    }
  }
  return result;
}

export function redactPii(text: string): { text: string; redactions: Redaction[] } {
  const candidates: Redaction[] = [];
  for (const pattern of PATTERNS) {
    const re = new RegExp(pattern.source.source, pattern.source.flags);
    for (const match of (pattern.type === "email" ? linearEmailMatches(re, text) : text.matchAll(re))) {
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
  const details: Array<[number, number, string]> = _credential_details(text);
  const jsonKinds = new Map<number, string>();
  for (const [start, , kind] of details) {
    if (kind === "json" || kind === "json_escaped") jsonKinds.set(start, kind);
  }
  const combined = protectCredentialSpans(candidates, details.map(([start, end]) => ({ start, end })));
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
    if (jsonKinds.get(hit.start) === "json") out += '"[REDACTED:api_key]"';
    else if (jsonKinds.get(hit.start) === "json_escaped") out += "\\\"[REDACTED:api_key]\\\"";
    else out += `[REDACTED:${hit.type}]`;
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

export function redactObject(value: unknown): unknown {
  if (typeof value === "string") return redactPii(value).text;
  if (Array.isArray(value)) return value.map((item) => redactObject(item));
  if (value !== null && typeof value === "object") {
    const entries = Object.entries(value).map(([key, item]) => [
      redactPii(key).text,
      _sensitive_key(key) ? "[REDACTED:api_key]" : redactObject(item),
    ] as [string, unknown]);
    return Object.fromEntries(entries);
  }
  return value;
}
