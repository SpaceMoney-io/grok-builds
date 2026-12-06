#!/bin/sh
# Run the web app from this folder without Docker.
set -eu
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -U pip
  .venv/bin/pip install -e .
fi
exec .venv/bin/photo-to-print --serve --host "${HOST:-127.0.0.1}" --port "${PORT:-8080}"
