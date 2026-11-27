#!/usr/bin/env bash
# One command for development:   webapp/dev.sh          (real mode: delayed data, scheduler on)
#                                webapp/dev.sh demo     (fixtures, no keys, no scheduler)
# Starts the API (127.0.0.1:8000), the scheduler worker, and the Vite UI (http://127.0.0.1:5173).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE/.."
[ "${1:-}" = "demo" ] && export DT_DEMO=1
if [ -f "$HERE/.env" ]; then set -a; . "$HERE/.env"; set +a; fi
PY="$HERE/.venv/bin/python"
if [ ! -x "$PY" ]; then python3 -m venv "$HERE/.venv"; "$HERE/.venv/bin/pip" install -q -r "$HERE/requirements.txt"; fi
[ -d "$HERE/frontend/node_modules" ] || (cd "$HERE/frontend" && npm install --no-audit --no-fund)
pids=()
trap 'kill "${pids[@]}" 2>/dev/null || true' EXIT INT TERM
(cd "$HERE/backend" && exec "$PY" -m uvicorn dtapp.api:build --factory --host "${DT_HOST:-127.0.0.1}" --port "${DT_PORT:-8000}") & pids+=($!)
if [ -z "${DT_DEMO:-}" ]; then (cd "$HERE/backend" && exec "$PY" -m dtapp.worker) & pids+=($!); fi
(cd "$HERE/frontend" && exec npm run dev) & pids+=($!)
echo "UI http://127.0.0.1:5173   API http://127.0.0.1:${DT_PORT:-8000}   (Ctrl-C stops all)"
wait
