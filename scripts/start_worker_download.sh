#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export PYTHONPATH="$PWD/backend"
PYTHON_BIN="${PYTHON_BIN:-$PWD/venv/bin/python}"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi
"$PYTHON_BIN" -m celery -A app.celery_app.celery_app worker -Q download_queue -n download@%h --concurrency "${DOWNLOAD_CONCURRENCY:-1}" --loglevel info
