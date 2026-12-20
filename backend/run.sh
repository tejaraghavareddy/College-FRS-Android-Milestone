#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
exec python -m uvicorn backend.app:app --host "${FRS_HOST:-0.0.0.0}" --port "${FRS_PORT:-8000}"
