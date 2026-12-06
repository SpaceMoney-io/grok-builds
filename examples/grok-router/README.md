# Grok task router

A short Python program that mirrors the fleet: one call picks a specialist, the next call answers as that specialist. Both calls are `POST https://api.x.ai/v1/chat/completions`. The standard library is enough. There is no package to install.

From the repository root:

```bash
cp .env.example .env
```

Edit `.env` and set `XAI_API_KEY` to a key from the xAI console. Leave the value out of git. `.env` is gitignored. Optionally set `XAI_MODEL`. The default model is `grok-4.7`.

```bash
set -a && source .env && set +a
python3 examples/grok-router/router.py "What should a paper desk check before a simulated buy?"
```

The program prints the specialist id, then the answer. A missing key exits with status 2 and does not open a connection. An API error exits with status 1. The error text does not include the key.

xAI also documents a Responses API. This sample stays on chat completions so the whole client is one request function.

## Tests

The tests do not call xAI and do not need a key. One test runs the real HTTP client against a local server that speaks the chat completions shape.

```bash
python3 examples/grok-router/test_router.py
```
