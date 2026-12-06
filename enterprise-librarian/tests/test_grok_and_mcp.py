import json

import httpx

from enterprise_librarian.grok_client import GrokClient, OCR_SCHEMA


def test_responses_payload_uses_documented_endpoint():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={
                "id": "resp_test",
                "output": [
                    {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "{\"text\":\"ok\",\"confidence\":0.8}"}]}
                ],
            },
        )

    client = GrokClient("test-key", transport=httpx.MockTransport(handler))
    parsed = client.complete_json(
        name="page_ocr",
        schema=OCR_SCHEMA,
        instructions="transcribe",
        user_text="read this",
        images=[b"\x89PNG\r\n"],
        effort="low",
    )
    assert parsed["text"] == "ok"
    assert seen["url"] == "https://api.x.ai/v1/responses"
    assert seen["body"]["model"] == "grok-4.7"
    assert seen["body"]["store"] is False
    assert seen["body"]["reasoning"]["effort"] == "low"
    content = seen["body"]["input"][1]["content"]
    assert content[0]["type"] == "input_image"
    assert content[0]["image_url"].startswith("data:image/png;base64,")
    assert content[0]["detail"] == "high"
    assert content[1]["type"] == "input_text"
    assert seen["body"]["text"]["format"]["type"] == "json_schema"
    client.close()


def test_mcp_tools_and_excerpt_answer(client, grok):
    init = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "enterprise-librarian"
    listed = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [tool["name"] for tool in listed.json()["result"]["tools"]]
    assert "ask_librarian" in names
    assert "export" not in " ".join(names)
    note = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert note.status_code == 202
    denied = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ask_librarian", "arguments": {"question": "GHB"}}},
    )
    assert denied.json()["result"]["isError"] is True
    answer = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "ask_librarian",
                "arguments": {
                    "question": "what components are in the GHB circuit",
                    "caller_bot_id": "bot-field-1",
                    "owner_id": "owner-ada",
                },
            },
        },
    )
    result = answer.json()["result"]
    assert result["isError"] is False
    text = result["content"][0]["text"]
    assert "R101" in text
    assert "png_base64" not in text
    assert result["content"][1]["type"] == "image"
    catalog = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "list_library",
                "arguments": {"caller_bot_id": "bot-field-1", "owner_id": "owner-ada"},
            },
        },
    )
    catalog_text = catalog.json()["result"]["content"][0]["text"]
    assert "Acme XR-4100 Field Service Manual" in catalog_text
    assert "Grid bleed" not in catalog_text
