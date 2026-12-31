import json
from time import perf_counter

import pytest


import io
import httpx
from PIL import Image
from photo_to_print.errors import GrokError
from photo_to_print.grok_client import GrokClient, _credential_spans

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


def _combined():
    return " | ".join(value for value, _ in fixtures())


def _png():
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _client(settings, handler):
    return GrokClient(settings, http=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://example.invalid/v1"))


@pytest.mark.parametrize("path", ["responses", "images"])
@pytest.mark.parametrize("value,secrets", fixtures())
def test_client_http_errors_redact_credentials(settings, caplog, capsys, path, value, secrets):
    body = j(settings.api_key, " before ", value, " after")
    client = _client(settings, lambda request: httpx.Response(500, text=body))
    with pytest.raises(GrokError) as caught:
        if path == "responses":
            client.vision_spec([_png()], "measure")
        else:
            client._post_image("images/edits", {}, ())
    message = str(caught.value)
    assert_clean(message, secrets)
    assert settings.api_key not in message
    assert "[redacted]" in message
    captured = capsys.readouterr()
    assert_clean(captured.out + captured.err + caplog.text, secrets)


@pytest.mark.parametrize("path", ["responses", "images", "download"])
def test_client_transport_errors_redact_credentials(settings, path):
    def handler(request):
        raise httpx.ConnectError(_combined() + " " + settings.api_key, request=request)

    client = _client(settings, handler)
    with pytest.raises(GrokError) as caught:
        if path == "responses":
            client.vision_spec([_png()], "measure")
        elif path == "images":
            client._post_image("images/edits", {}, ())
        else:
            client._image_bytes({"data": [{"url": "https://example.invalid/image.png"}]})
    assert_clean(str(caught.value))
    assert settings.api_key not in str(caught.value)


def test_client_image_fallback_error_redacts_credentials(settings):
    def handler(request):
        if request.content and json.loads(request.content).get("quality"):
            return httpx.Response(400, text="unsupported")
        return httpx.Response(500, text=_combined())

    client = _client(settings, handler)
    with pytest.raises(GrokError) as caught:
        client._post_image("images/edits", {"quality": "high"}, ("quality",))
    assert_clean(str(caught.value))


def test_client_redacts_before_truncating_error(settings):
    value, secrets = fixtures()[0]
    client = _client(settings, lambda request: httpx.Response(500, text="x" * 480 + " " + value))
    with pytest.raises(GrokError) as caught:
        client._post_json("responses", {})
    message = str(caught.value)
    assert_clean(message, secrets)
    assert secrets[0][:8] not in message


def test_client_successful_output_and_cad_retry_redact_credentials(settings):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        output = {
            "summary": _combined(),
            "nested": [{"note": _combined(), "count": 3, "plain": "unchanged"}],
            "language": "cadquery",
            "source": "result = None  ",
        }
        return httpx.Response(200, json={"output_text": json.dumps(output)})

    client = _client(settings, handler)
    result = client.vision_spec([_png()], "measure")
    assert_clean(json.dumps(result))
    assert result["nested"][0]["count"] == 3
    assert result["nested"][0]["plain"] == "unchanged"
    program = client.cad_program({}, [_png()], _combined(), _combined())
    assert program["source"] == "result = None"
    prompt = json.dumps(sent[-1])
    assert_clean(prompt)
    assert prompt.count("[redacted]") >= 2 * len(fixtures())


def test_client_credential_scanning_64kb():
    from photo_to_print.grok_client import _redact_credentials

    check_timing(_credential_spans, "photo-to-print scanner")
    check_timing(_redact_credentials, "photo-to-print output")
