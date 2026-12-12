#!/usr/bin/env bash
# Start the Soundseed API for local development. Binds APP_HOST (loopback only; the app refuses
# anything else) via `python -m app`, which disables proxy headers. Never pass --host 0.0.0.0.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${SOUNDSEED_PYTHON:-$ROOT/../../.venv/bin/python}"
[ -x "$PY" ] || PY="$ROOT/.venv/bin/python"
umask 077
cd "$ROOT"
export PYTHONPATH="$ROOT/apps/api:$ROOT/packages/contracts"
exec "$PY" -m app
