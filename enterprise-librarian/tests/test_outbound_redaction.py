import json
from time import perf_counter

import pytest


from bridge.codec import open_seal, response_aad
from bridge.filter import _credential_spans, redact_pii
from tests.test_bridge import _call

def j(*parts):
    return "".join(parts)


def fixtures():
    ident = j("98765", "43210", "12345", "678")
    token = j("Qv7_", "Lm2-", "Zp9x", "Rt4w")
    second = j("Hk8/", "Ys3+", "Bn6=", "Xc5=")
    account = j("store", "demo", "acct")
    cases = []
    for host in (j("discord", ".com"), j("discord", "app.com")):
        for version in ("", "/v10"):
            cases.append((j("https://", host, "/api", version, "/webhooks/", ident, "/", token), [ident, token]))
    for scheme in (j("Shared", "Key"), j("Shared", "Key", "Lite")):
        cases.append((j(scheme, " ", account, ":", second), [account, second]))
    for scheme in ("Bearer", "bEaReR", "BEARER", "Basic", "bAsIc", "basic"):
        cases.append((j(scheme, " ", second), [second, "Ys3+", "Bn6="]))
    for marker in ("[redacted]", "[redacted]]", "[REDACTED]", "[REDACTED:api_key]"):
        cases.append((j("x/Bearer", " ", marker, " ", second, " next ", "BASIC", " ", token), [second, token]))
    cases.append((j("prefix", "Bearer", " ", second, " ", "basic", " ", token), [second, token]))
    return cases


def assert_clean(output, secrets=None):
    if secrets is None:
        secrets = [secret for _, values in fixtures() for secret in values]
    for secret in secrets:
        assert secret not in output, output


def check_timing(scan, label):
    patterns = [
        j("bear", "er "),
        j("ba", "sic "),
        j("discord", ".com/api/webhooks/"),
        j("discord", ".com/api/v123"),
        j("Shared", "Key "),
        j("Shared", "KeyLite ", "account", "/"),
        j("Bearer ", "[redacted] "),
        j("abc", "/", "def", "+"),
        "\\",
    ]
    inputs = [(pattern, (pattern * (65536 // len(pattern) + 1))[:65536]) for pattern in patterns]
    prefix = j("Bearer ", "a")
    inputs.append(("credential backslashes", prefix + "\\" * (65536 - len(prefix))))
    for pattern, value in inputs:
        started = perf_counter()
        scan(value)
        elapsed = (perf_counter() - started) * 1000
        print(f"{label} 64 KB {pattern!r}: {elapsed:.2f} ms")
        assert elapsed < 5000, (pattern, elapsed)


@pytest.mark.parametrize("value,secrets", fixtures())
def test_bridge_result_redacts_credentials(client, app, library, monkeypatch, value, secrets):
    monkeypatch.setattr(
        library,
        "dispatch_bridge",
        lambda *args, **kwargs: {"result": {"answer": j("before ", value, " after"), "tail": "visible"}},
    )
    envelope, bot_enc = _call(app.state.bridge, tool="ask", args={"question": "status"})
    response = client.post("/v1/calls", content=json.dumps(envelope), headers={"content-type": "application/json"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True, body
    opened = json.loads(open_seal(bot_enc, body["ciphertext"], response_aad(envelope, body["label"])))
    output = opened["result"]["answer"]
    assert_clean(output, secrets)
    assert "[REDACTED:api_key]" in output
    assert output.startswith("before ")
    assert opened["result"]["tail"] == "visible"
    assert_clean(redact_pii(value), secrets)


def test_bridge_filter_preserves_json_and_public_prefixes():
    cases = fixtures()
    prefix = j("https://", "discord", ".com/webhooks/")
    value = cases[0][0]
    assert redact_pii(value) == j("https://", "discord", ".com/api/webhooks/", "[REDACTED:api_key]")
    assert redact_pii(prefix) == prefix
    secrets = [secret for _, values in cases for secret in values]
    encoded = json.dumps({"items": [item for item, _ in cases], "lines": "\n".join(item for item, _ in cases)})
    output = redact_pii(encoded)
    assert_clean(output, secrets)
    parsed = json.loads(output)
    assert len(parsed["items"]) == len(cases)
    shared = cases[4][0].split(" ", 1)[0]
    assert redact_pii(cases[4][0]) == shared + " [REDACTED:api_key]"
    assert redact_pii("Nothing sensitive here.") == "Nothing sensitive here."


def test_bridge_overlapping_matches_do_not_leave_partial_credentials():
    token = j("Qv7_", "Lm2-", "Zp9x", "Rt4w")
    second = j("Hk8/", "Ys3+", "Bn6=", "Xc5=")
    for value in (
        j("token=", token, token, "Bearer", "/", second),
        j("12 Main ", "Bearer ", second, " Street"),
        j("Bearer ", token, "@example.com/", second),
    ):
        assert_clean(redact_pii(value), [second, "Bn6="])


def test_bridge_credential_scanning_64kb():
    check_timing(_credential_spans, "enterprise-librarian scanner")
    check_timing(redact_pii, "enterprise-librarian filter")
