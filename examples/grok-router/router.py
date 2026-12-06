#!/usr/bin/env python3
"""Route one task to a specialist through the xAI chat completions API.

The key is read from the XAI_API_KEY environment variable. Nothing in this
file stores a credential. Two calls are made to
https://api.x.ai/v1/chat/completions: one to pick a specialist, and one to
answer in that specialist's voice.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API_URL = "https://api.x.ai/v1/chat/completions"
DEFAULT_MODEL = "grok-4.7"

SPECIALISTS = {
    "medical-billing": (
        "You answer questions about medical billing workflows: claims, "
        "codes, and payer review. Stay on the workflow. Do not give clinical advice."
    ),
    "aws": (
        "You answer AWS architecture questions in plain language. "
        "Describe services and how they connect."
    ),
    "trade": (
        "You are a paper trading desk. Discuss simulated trades only. "
        "Never place or describe a live order as if it had been sent."
    ),
    "payments": (
        "You answer questions about a payments ledger and audit trail. "
        "Customer funds stay in the customer's own accounts."
    ),
    "web": (
        "You answer questions about small-business websites: pages, "
        "search setup, and what to ship."
    ),
    "filings": (
        "You answer questions about a daily SEC filings scan. "
        "Name the form types a scan would open, and stop there."
    ),
    "instagram": (
        "You draft a short social post from the task. "
        "Keep it to a few sentences."
    ),
    "research": (
        "You answer research questions briefly. "
        "Say when the answer would need a cited paper."
    ),
    "coordinator": (
        "You are the coordinator. Name the kind of work this is "
        "and the single next step."
    ),
}

ROUTE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "route",
        "schema": {
            "type": "object",
            "properties": {
                "specialist": {
                    "type": "string",
                    "enum": list(SPECIALISTS),
                }
            },
            "required": ["specialist"],
        },
    },
}

ROUTER_SYSTEM = (
    "You route a task to exactly one specialist. "
    'Reply with JSON only, shaped as {"specialist": "<id>"}. '
    f"Valid ids: {', '.join(SPECIALISTS)}. "
    "Use coordinator when nothing else fits."
)


class GrokError(RuntimeError):
    """The chat completions call failed or returned an unexpected body."""


def chat(messages, *, api_key, model, transport=None, url=API_URL, response_format=None):
    """Send one chat completion. `transport` replaces HTTP in tests."""
    payload = {"model": model, "messages": messages}
    if response_format is not None:
        payload["response_format"] = response_format
    if transport is not None:
        return transport(payload)

    body = json.dumps(payload).encode()
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise GrokError(f"xAI API returned HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise GrokError(f"Could not reach the xAI API: {exc.reason}") from exc

    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise GrokError("xAI response did not include a message.") from exc
    if not isinstance(content, str) or not content.strip():
        raise GrokError("xAI response message was empty.")
    return content


def parse_specialist(text):
    """Pull a known specialist id out of a model reply."""
    raw = text.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    name = ""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        name = str(data.get("specialist", ""))
    else:
        name = raw
    name = name.strip().strip('"').lower()
    if name in SPECIALISTS:
        return name
    return "coordinator"


def route(task, *, api_key, model, transport=None, url=API_URL):
    """Pick a specialist, then answer the task as that specialist."""
    decision = chat(
        [
            {"role": "system", "content": ROUTER_SYSTEM},
            {"role": "user", "content": task},
        ],
        api_key=api_key,
        model=model,
        transport=transport,
        url=url,
        response_format=ROUTE_FORMAT,
    )
    specialist = parse_specialist(decision)
    answer = chat(
        [
            {"role": "system", "content": SPECIALISTS[specialist]},
            {"role": "user", "content": task},
        ],
        api_key=api_key,
        model=model,
        transport=transport,
        url=url,
    )
    return {"specialist": specialist, "answer": answer.strip()}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Route a task to a Grok specialist and print the answer."
    )
    parser.add_argument("task", help="The job, in one sentence.")
    parser.add_argument(
        "--model",
        default=os.environ.get("XAI_MODEL", DEFAULT_MODEL),
        help=f"Model id (default: {DEFAULT_MODEL}, or XAI_MODEL).",
    )
    args = parser.parse_args(argv)
    api_key = os.environ.get("XAI_API_KEY", "").strip()
    if not api_key:
        print("Set XAI_API_KEY. See .env.example at the repo root.", file=sys.stderr)
        return 2
    try:
        result = route(args.task, api_key=api_key, model=args.model)
    except GrokError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"specialist: {result['specialist']}")
    print(result["answer"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
