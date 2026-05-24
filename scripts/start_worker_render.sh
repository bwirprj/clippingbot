#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export PYTHONPATH="$PWD/backend"
PYTHON_BIN="${PYTHON_BIN:-$PWD/venv/bin/python}"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi
"$PYTHON_BIN" -m celery -A app.celery_app.celery_app worker -Q render_queue -n render@%h --pool solo --concurrency "${RENDER_CONCURRENCY:-1}" --loglevel info
