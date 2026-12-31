import html
import json
import logging
import re
import sys
from pathlib import Path
from time import perf_counter
from urllib.parse import quote, quote_plus, unquote_plus

import pytest
from bridge.filter import RedactingLogFilter, redact_object as scrub, redact_pii as redact

def j(*p): return "".join(p)

def uniq(n, seed):
    alphabet = "QZ9xK7vW3pM5tR8yB2nJ"
    out = []
    x = seed
    for _ in range(n):
        x = (x * 1103515245 + 12345) % 2147483648
        out.append(alphabet[(x >> 8) % len(alphabet)])
    return "".join(out)

tok = j(uniq(34, 11), uniq(34, 29))
tok2 = uniq(32, 47)
ident = j("987654", "321098", "765432")
sig = j(uniq(19, 61), "/", uniq(8, 73), "+", uniq(10, 89), "=")
acct = j("Qstore", "Zacct")
pw = j("Pz9", "Qw7", "Kz3")

cases = []
def add(name, value, secrets=None):
    cases.append({"name": name, "value": value, "secrets": secrets or [tok]})

url = j("https://", "discord", ".com/api/v10/webhooks/", ident, "/", tok)
add("discord", url, [ident, tok])
add("discordapp", j("https://", "discord", "app.com/api/webhooks/", ident, "/", tok), [ident, tok])
add("discord trailing dot", url.replace(j("discord", ".com"), j("discord", ".com.")), [ident, tok])
add("discord percent", quote(url, safe=""), [ident, tok])
add("discord double percent", quote(quote(url, safe=""), safe=""), [ident, tok])
add("discord encoded query", "/redirect?dest=" + quote(url, safe=""), [ident, tok])
add("discord unicode slash", url.replace("/", "\\u002F"), [ident, tok])
add("discord escaped slash", url.replace("/", "\\/"), [ident, tok])
add("discord hex entity", url.replace("/", "&#x2F;"), [ident, tok])
add("discord decimal entity", url.replace("/", "&#47;"), [ident, tok])
add("discord named entity", url.replace("/", "&sol;"), [ident, tok])

add("slack webhook", j("https://hooks.", "slack.com/services/", "T" + tok2[:9], "/", "B" + tok2[9:18], "/", tok), [tok, tok2[9:18]])
add("teams webhook", j("https://", "example.", "webhook.", "office.com/webhookb2/", tok2, "@", tok), [tok, tok2])
add("teams outlook", j("https://", "outlook.", "office.com/webhook/", tok2, "/", ident, "/IncomingWebhook/", tok), [tok, tok2])
add("slack encoded", quote(j("https://hooks.", "slack.com/services/", tok2, "/", tok), safe=""), [tok, tok2])

for scheme in ("SharedKey", "SharedKeyLite"):
    add(scheme, j(scheme, " ", acct, ":", sig), [acct, sig])
    add(scheme + " quoted", j(scheme, ' "', acct, '":', sig), [acct, sig])
    add(scheme + " colon space", j(scheme, " ", acct, ": ", sig), [acct, sig])
    add(scheme + " percent space", j(scheme, "%20", acct, ":", sig), [acct, sig])
    add(scheme + " plus", j(scheme, "+", acct, ":", sig), [acct, sig])
    add(scheme + " unicode colon", j(scheme, " ", acct, "\\u003A", sig), [acct, sig])

for scheme in ("Bearer", "Basic", "Digest", "Negotiate", "Token", "ApiKey"):
    if scheme == "Digest":
        credential = j('username="', pw, '", realm="service", nonce="', tok2, '", response="', tok, '"')
        add("auth " + scheme, "Authorization: " + scheme + " " + credential, [tok, tok2, pw])
        add("auth " + scheme + " token", scheme + " " + tok)
    else:
        add("auth " + scheme, j(scheme, " ", sig if scheme in ("Bearer", "Basic") else tok), [sig if scheme in ("Bearer", "Basic") else tok])
    add("auth " + scheme + " mixed", j("Authorization: ", scheme.swapcase(), " ", tok2), [tok2])

for prefix in ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"):
    add("github " + prefix, j(prefix[:2], prefix[2:], tok[:36]), [tok[:36]])
add("sk", j("s", "k-", tok2), [tok2])
add("sk project", j("s", "k-proj-", tok), [tok])
add("sk ant", j("s", "k-ant-", "api03-", tok), [tok])
for prefix in ("xoxb-", "xoxp-", "xoxa-"):
    add("slack " + prefix, j(prefix[:2], prefix[2:], tok2), [tok2])
for prefix in ("AKIA", "ASIA"):
    value = j("QZ9X", "K7VW", "3PM5", "TR8Y")
    add("aws " + prefix, j(prefix[:2], prefix[2:], value), [value])
add("google", j("AI", "za", tok[:35]), [tok[:35]])
body1, body2 = uniq(40, 101), uniq(40, 131)
pem = j("-----BEGIN ", "RSA PRIVATE KEY-----\n", body1, "\n", body2, "\n-----END ", "RSA PRIVATE KEY-----")
add("pem", pem, [body1, body2])
aws = j(uniq(18, 151), "/", uniq(10, 173), "+", uniq(9, 191), "=")
assert len(aws) == 40, len(aws)
add("aws bare", aws, [aws])
add("aws bare url path", "https://example.invalid/files/" + tok2[:8] + aws[:32] + "/next", [tok2[:8] + aws[:32]])
add("aws bare alphanumeric", tok[:40], [tok[:40]])
sas = j("Ab9", "%2B", "Zq7", "%2F", tok2, "%3D")
add("azure sas", j("https://", acct, ".blob.core.windows.net/c?sv=2024-01-01&", "si", "g=", tok2, "&se=2027"), [tok2])
add("url userinfo", j("postgres://", "service:", pw, "@db.example.invalid/app"), [pw])
add("url userinfo encoded", j("https://", "service:", pw, "%40", tok2[:6], "@db.example.invalid/app"), [pw, tok2[:6]])
for key in ("password", "passwd", "secret", "token", "x-api-key", "api_key", "apikey", "access_key", "private_key", "client_secret", "authorization", "Authorization"):
    add("label " + key, j(key, ": ", pw), [pw])
add("yaml quoted", j("db_password: '", pw, " ", tok2[:5], "'"), [pw, tok2[:5]])
add("nested sensitive", j('{"password": {"first": "', pw, '"}, "ok": true}'), [pw])
add("numeric sensitive", j('{"api_key": ', "864209753", '}'), ["864209753"])
add("encoded label", j("pass", "word%3D", pw), [pw])


jwt_parts = [uniq(18, 211), uniq(31, 223), uniq(37, 227)]
add("jwt", j("ey", "J") + jwt_parts[0] + "." + "ey" + "J" + jwt_parts[1] + "." + jwt_parts[2], jwt_parts)
add("dotted provider token", j("gh", "p_", tok[:30], ".", tok2[:12], ".", tok[40:52]), [tok[:30], tok2[:12], tok[40:52]])
add("discord lowercase unicode", url.replace("/", "\\u002f"), [ident, tok])
add("discord lowercase percent", url.replace("/", "%2f"), [ident, tok])
add("discord uppercase percent", url.replace("/", "%2F"), [ident, tok])

contexts = ["plain", "url_query", "log_line", "json", "exception", "traceback", "dict_key", "dict_value"]


def render(v):
    if isinstance(v, dict):
        return "\n".join(render(k) + "\n" + render(x) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return "\n".join(render(x) for x in v)
    return "" if v is None else str(v)


def decode_views(output):
    views = [output]
    current = output
    for _ in range(4):
        current = html.unescape(unquote_plus(current))
        current = current.replace("\\/", "/").replace('\\"', '"')
        current = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), current)
        if current not in views:
            views.append(current)
    try:
        parsed = json.loads(output)
        views.append(render(parsed))
    except Exception:
        pass
    return views


def assert_no_fragments(output, secrets, public=""):
    if not isinstance(output, str):
        output = render(output)
    public += " [REDACTED:api_key] [redacted]"
    public_views = "\n".join(decode_views(public))
    views = decode_views(output)
    for secret in secrets:
        for i in range(len(secret) - 3):
            fragment = secret[i:i + 4]
            if fragment in public_views:
                continue
            assert not any(fragment in view for view in views), (fragment, output)


def public_part(value, secrets):
    for secret in secrets:
        forms = [secret]
        for _ in range(3):
            forms += [quote(forms[-1], safe=""), quote_plus(forms[-1], safe="")]
        for form in sorted(set(forms), key=len, reverse=True):
            value = value.replace(form, "\x00")
    return value


def context_input(value, context):
    if context == "plain":
        return value, None
    if context == "url_query":
        return "https://example.invalid/go?next=" + quote_plus(value, safe="") + "&page=2", None
    if context == "log_line":
        return "2026-12-31 09:00:00 ERROR worker request failed: " + value, None
    if context == "json":
        return json.dumps({"message": value, "after": "visible"}), None
    if context == "exception":
        return str(ValueError("request failed: " + value)), None
    if context == "traceback":
        return "Traceback (most recent call last):\n  File \"worker.py\", line 2, in run\nValueError: " + value + "\n", None
    if context == "dict_key":
        obj = {value: "visible", "after": "visible"}
    elif context == "dict_value":
        obj = {"payload": [value], "after": "visible"}
    else:
        raise AssertionError(context)
    return json.dumps(obj), obj


def logging_output(record):
    assert RedactingLogFilter().filter(record)
    return logging.Formatter("%(levelname)s %(message)s").format(record)


def make_record(message, args=(), exc_info=None):
    return logging.LogRecord("redaction", logging.ERROR, __file__, 1, message, args, exc_info)


def render_for_check(output):
    return output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = ["src", "adapters"]
MARKER = "[REDACTED:api_key]"


def test_discord_token_fixture_is_realistic():
    assert len(tok) == 68


@pytest.mark.parametrize("case_index", range(len(cases)), ids=[case["name"] for case in cases])
def test_secret_probe_matrix(case_index):
    case = cases[case_index]
    for context in contexts:
        text, obj = context_input(case["value"], context)
        if context in ("dict_key", "dict_value"):
            output = scrub(obj)
        elif context in ("log_line", "exception"):
            message = ValueError(text) if context == "exception" else text
            output = logging_output(make_record(message))
        elif context == "traceback":
            try:
                raise ValueError(case["value"])
            except ValueError:
                info = sys.exc_info()
            output = logging_output(make_record("failed", exc_info=info))
        else:
            output = redact(text)
        serialized = render_for_check(output)
        if context in ("json", "dict_key", "dict_value"):
            parsed = json.loads(serialized)
            assert parsed["after"] == "visible", (case["name"], context, serialized)
        assert_no_fragments(serialized, case["secrets"], public_part(text, case["secrets"]))


@pytest.mark.parametrize("encoding", ["%2F", "%2f", "%252F", "%252f", "\\u002F", "\\u002f", "\\/", "&#x2F;", "&#47;", "&sol;"])
def test_encoded_discord_slash_forms(encoding):
    encoded = url.replace("/", encoding)
    for value in (encoded, json.dumps({"name": encoded, "after": "visible"})):
        output = redact(value)
        assert_no_fragments(output, [ident, tok], url.split(ident)[0])
        assert "redacted" in output.lower()


SAFE = [
    "Bearer of bad news",
    "Basic plan",
    "Basic authentication is disabled.",
    "Bearer authentication requires a credential.",
    "The bearer of this note is welcome.",
    "Basic information about the plan.",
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
]


@pytest.mark.parametrize("value", SAFE)
def test_ordinary_text_and_nonsensitive_keys_are_unchanged(value):
    assert redact(value) == value


def test_object_scrubbing_uses_whole_sensitive_key_names():
    keys = ["password", "passwd", "secret", "token", "api_key", "apikey", "access_key",
            "private_key", "client_secret", "authorization", "db_password", "X-API-Key", "clientSecret"]
    for key in keys:
        result = scrub({key: {"nested": [tok, 12345]}, "safe": "visible"})
        assert result[key] == MARKER, key
        assert result["safe"] == "visible"
    safe = {"monkey": "banana", "hockey": "sport", "sort_key": "name", "primary_key": "id"}
    assert scrub(safe) == safe
    result = scrub({url: "visible", "nested": [{url: url}]})
    assert_no_fragments(result, [ident, tok], url.split(ident)[0])


def test_logging_filter_redacts_objects_tracebacks_and_stacks():
    payload = {url: [url, {"value": url}]}
    for message, args in [
        (ValueError(url), ()),
        (payload, ()),
        ([url], ()),
        ("request %s", (ValueError(url),)),
        ("request %s", (payload,)),
        ("request %(payload)s", ({"payload": payload},)),
        ("password=%(password)s", ({"password": pw},)),
    ]:
        output = logging_output(make_record(message, args))
        assert_no_fragments(output, [ident, tok, pw], url.split(ident)[0])

    try:
        raise RuntimeError(url)
    except RuntimeError:
        info = sys.exc_info()
    record = make_record("failed", exc_info=info)
    record.stack_info = "stack: " + url
    output = logging_output(record)
    assert "RuntimeError" in output
    assert_no_fragments(output, [ident, tok], url.split(ident)[0])

    record = make_record("failed")
    record.exc_text = "previous traceback: " + url
    record.stack_info = url
    assert_no_fragments(logging_output(record), [ident, tok], url.split(ident)[0])


def source_files():
    result = []
    for directory in SOURCE_DIRS:
        for path in sorted((PACKAGE_ROOT / directory).rglob("*")):
            if not path.is_file() or any(part in ("__pycache__", "node_modules", "vendor") for part in path.parts):
                continue
            try:
                result.append((path, path.read_text(encoding="utf-8")))
            except UnicodeDecodeError:
                continue
    return result


def test_package_source_is_unchanged_by_redaction():
    files = source_files()
    assert files
    changed = [str(path.relative_to(PACKAGE_ROOT)) for path, content in files if redact(content) != content]
    print(f"source no-change: {len(changed)}/{len(files)} changed")
    assert changed == []


TIMING_PATTERNS = [
    "bearer ", "SharedKey+account:", "password=", "password: [",
    "eyJ-", "abc/def+", "\\", "%252F", "token@ ",
]


@pytest.mark.parametrize("pattern", TIMING_PATTERNS)
def test_redaction_time_grows_linearly(pattern):
    def measure(value):
        start = perf_counter()
        redact(value)
        return (perf_counter() - start) * 1000

    redact(pattern * 20)
    previous = None
    previous_value = ""
    timings = []
    for size_kb in (8, 16, 32, 64, 128):
        size = size_kb * 1024
        value = (pattern * (size // len(pattern) + 1))[:size]
        elapsed = measure(value)
        if previous is not None and elapsed > previous * 3 + 100:
            for _ in range(2):
                elapsed = min(elapsed, measure(value))
                previous = max(previous, measure(previous_value))
                if elapsed <= previous * 3 + 100:
                    break
        timings.append(round(elapsed, 2))
        if previous is not None:
            assert elapsed <= previous * 3 + 100, (pattern, timings)
        previous = max(elapsed, 0.01)
        previous_value = value
    print(f"timing {pattern!r} ms at 8/16/32/64/128 KB: {timings}")

def test_stored_documents_errors_audit_and_mcp_are_redacted(library, settings, tmp_path):
    
    from enterprise_librarian.library import AccessError, Actor
    from enterprise_librarian.mcp_server import handle_rpc

    actor = Actor(actor_id=url, role="admin", owner_id=url, kind="human")
    library._audit(actor, "ask", url, {"answer": url + " " + "x" * 300})
    audit = library.audit_log()
    assert_no_fragments(audit, [ident, tok], url.split(ident)[0])

    path = tmp_path / (j("gh", "p_", tok[:36]) + ".png")
    path.write_bytes(b"not an image")
    try:
        library.ingest_path(path, title=url, revision=url, doc_type="image")
    except Exception:
        pass
    docs = library.documents()
    assert_no_fragments(docs, [ident, tok, tok[:36]], url.split(ident)[0])

    reply = handle_rpc(library, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {
            "name": url,
            "arguments": {"caller_bot_id": "bot-field-1", "owner_id": "owner-ada"},
        },
    })
    assert_no_fragments(reply, [ident, tok], url.split(ident)[0])

    def raise_error(*args, **kwargs):
        raise AccessError("bad_request", url, 400)

    library.resolve_actor = raise_error
    reply = handle_rpc(library, {
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "list_library", "arguments": {}},
    })
    assert reply["result"]["isError"] is True
    assert_no_fragments(reply, [ident, tok], url.split(ident)[0])


def test_library_model_requests_and_web_errors_are_redacted(client, library):
    import httpx
    from enterprise_librarian.grok_client import GrokClient
    from enterprise_librarian.library import AccessError

    sent = []

    def handler(request):
        sent.append((json.loads(request.content), request.headers["authorization"]))
        return httpx.Response(200, json={"output_text": "{}"})

    model = GrokClient("test-model-key", base_url="https://example.invalid", transport=httpx.MockTransport(handler))
    try:
        model.complete_json(name="test", schema={"type": "object"}, instructions=url, user_text=url, images=[b"image bytes"])
    finally:
        model.close()
    body, authorization = sent[0]
    assert authorization == "Bearer test-model-key"
    assert_no_fragments(body, [ident, tok], url.split(ident)[0])
    content = body["input"][1]["content"]
    assert content[0]["image_url"] == "data:image/png;base64,aW1hZ2UgYnl0ZXM="

    def fail(*args, **kwargs):
        raise AccessError("bad_request", url, 400)

    library.require = fail
    response = client.get("/api/documents", headers={"Authorization": "Bearer test-admin"})
    assert response.status_code == 400
    assert_no_fragments(response.text, [ident, tok], url.split(ident)[0])
