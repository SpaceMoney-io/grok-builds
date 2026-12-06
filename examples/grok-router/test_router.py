#!/usr/bin/env python3
"""Tests for the router. They use a fake transport or a local HTTP server.

Nothing in this file calls api.x.ai, and no API key is required.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from io import StringIO
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import router


class ParseSpecialistTests(unittest.TestCase):
    def test_json_object(self):
        self.assertEqual(
            router.parse_specialist('{"specialist": "research"}'), "research"
        )

    def test_fenced_json(self):
        text = '```json\n{"specialist": "aws"}\n```'
        self.assertEqual(router.parse_specialist(text), "aws")

    def test_unknown_id_falls_back(self):
        self.assertEqual(
            router.parse_specialist('{"specialist": "payroll"}'), "coordinator"
        )

    def test_prose_falls_back(self):
        self.assertEqual(router.parse_specialist("I think research."), "coordinator")


class RouteTests(unittest.TestCase):
    def test_two_calls_and_specialist_prompt(self):
        calls = []

        def transport(payload):
            calls.append(payload)
            if len(calls) == 1:
                return json.dumps({"specialist": "trade"})
            return "Paper only. Check the level, then log a simulated buy."

        result = router.route(
            "What should a paper desk check before a simulated buy?",
            api_key="test-key",
            model="grok-4.7",
            transport=transport,
        )

        self.assertEqual(result["specialist"], "trade")
        self.assertIn("simulated", result["answer"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["model"], "grok-4.7")
        self.assertIn("response_format", calls[0])
        self.assertNotIn("response_format", calls[1])
        self.assertIn("paper trading", calls[1]["messages"][0]["content"])
        self.assertNotIn("test-key", json.dumps(calls))

    def test_unknown_route_uses_coordinator(self):
        calls = []

        def transport(payload):
            calls.append(payload)
            if len(calls) == 1:
                return "not-a-bot"
            return "Next step: hand this to a person."

        result = router.route(
            "hello", api_key="k", model="m", transport=transport
        )
        self.assertEqual(result["specialist"], "coordinator")
        self.assertIn("coordinator", calls[1]["messages"][0]["content"])


class HttpClientTests(unittest.TestCase):
    def test_real_client_against_local_chat_completions(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                seen.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "body": body,
                    }
                )
                if self.headers.get("Authorization") != "Bearer test-key":
                    payload = b'{"error":"unauthorized"}'
                    self.send_response(401)
                elif len(seen) == 1:
                    content = json.dumps({"specialist": "filings"})
                    payload = json.dumps(
                        {"choices": [{"message": {"content": content}}]}
                    ).encode()
                    self.send_response(200)
                else:
                    payload = json.dumps(
                        {
                            "choices": [
                                {
                                    "message": {
                                        "content": "Open the 8-K and the 10-Q."
                                    }
                                }
                            ]
                        }
                    ).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, fmt, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            url = f"http://127.0.0.1:{port}/v1/chat/completions"
            result = router.route(
                "Scan today's filings",
                api_key="test-key",
                model="grok-4.7",
                url=url,
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual(result["specialist"], "filings")
        self.assertIn("8-K", result["answer"])
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0]["path"], "/v1/chat/completions")
        self.assertEqual(seen[0]["auth"], "Bearer test-key")
        self.assertEqual(seen[0]["body"]["model"], "grok-4.7")
        self.assertEqual(seen[0]["body"]["response_format"]["type"], "json_schema")
        self.assertNotIn("response_format", seen[1]["body"])
        self.assertNotIn("test-key", json.dumps(seen[0]["body"]))
        self.assertNotIn("test-key", json.dumps(seen[1]["body"]))

    def test_http_error_hides_the_key(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                payload = b'{"error":"nope"}'
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, fmt, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        secret = "super-secret-key-value"
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"
            with self.assertRaises(router.GrokError) as caught:
                router.chat(
                    [{"role": "user", "content": "hi"}],
                    api_key=secret,
                    model="grok-4.7",
                    url=url,
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertIn("403", str(caught.exception))
        self.assertNotIn(secret, str(caught.exception))


class CliTests(unittest.TestCase):
    def test_missing_key_exits_before_network(self):
        previous = os.environ.pop("XAI_API_KEY", None)
        try:
            with redirect_stderr(StringIO()):
                code = router.main(["Say hello"])
        finally:
            if previous is None:
                os.environ.pop("XAI_API_KEY", None)
            else:
                os.environ["XAI_API_KEY"] = previous
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
