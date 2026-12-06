import base64
import io
import json

import httpx
from PIL import Image

from photo_to_print.grok_client import GrokClient, output_text, parse_json_object
from photo_to_print.spec import VISION_SCHEMA


def _png() -> bytes:
    image = Image.new("RGB", (32, 32), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _settings(settings):
    from dataclasses import replace

    return replace(
        settings,
        api_key="test-key",
        base_url="https://api.x.ai/v1",
        vision_model="grok-4.7",
        image_model="grok-imagine-image-2.0",
    )


def test_output_text_reads_the_responses_message():
    payload = {
        "output": [
            {"type": "reasoning", "content": []},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "{\"category\": \"mechanical\"}"}],
            },
        ]
    }
    assert parse_json_object(output_text(payload))["category"] == "mechanical"


def test_vision_and_imagine_use_the_documented_endpoints(settings):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        calls.append((request.method, request.url.path, body, request.headers.get("authorization")))
        if request.url.path.endswith("/responses"):
            text = json.dumps(
                {
                    "category": "mechanical",
                    "name": "peg",
                    "summary": "a peg",
                    "reference": {
                        "present": False,
                        "kind": "none",
                        "reference_pixels": 0,
                        "known_mm": 0,
                        "confidence": 0,
                        "notes": "",
                    },
                    "features": [],
                    "warnings": [],
                }
            )
            return httpx.Response(
                200,
                json={"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]},
            )
        encoded = base64.b64encode(_png()).decode()
        return httpx.Response(200, json={"data": [{"b64_json": encoded}]})

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.x.ai/v1")
    client = GrokClient(_settings(settings), http=http)
    client.vision_spec([_png()], "hole is 8 mm")
    views = client.imagine_views([_png()], "a small peg")
    assert set(views) == {"front", "side", "back", "three_quarter"}

    vision = calls[0]
    assert vision[0] == "POST"
    assert vision[1] == "/v1/responses"
    assert vision[2]["model"] == "grok-4.7"
    assert vision[2]["store"] is False
    assert vision[2]["text"]["format"]["type"] == "json_schema"
    assert vision[2]["text"]["format"]["schema"] == VISION_SCHEMA
    content = vision[2]["input"][1]["content"]
    assert content[0]["type"] == "input_image"
    assert content[0]["image_url"].startswith("data:image/png;base64,")
    assert content[0]["detail"] == "high"
    assert vision[3] == "Bearer test-key"

    assert len(calls) == 5
    for _method, path, body, _auth in calls[1:]:
        assert path == "/v1/images/edits"
        assert body["model"] == "grok-imagine-image-2.0"
        assert body["aspect_ratio"] == "1:1"
        assert body["response_format"] == "b64_json"
        assert body["image"]["type"] == "image_url"
