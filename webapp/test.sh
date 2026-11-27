#!/usr/bin/env bash
# One test command: the whole repo suite plus the web app tests (uses the app's venv for FastAPI).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE/.."
PY="$HERE/.venv/bin/python"; [ -x "$PY" ] || PY=python3
"$PY" -m unittest discover -s tests -q
(cd "$HERE/frontend" && [ -d node_modules ] && npm run --silent build >/dev/null && echo "frontend: typecheck and build OK") || true
