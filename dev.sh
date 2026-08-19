#!/usr/bin/env bash
# Start the Reach Copilot web app: FastAPI backend (:8000) + Next.js dashboard (:3001).
# Ctrl-C stops both.  Usage: ./dev.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3001}"   # 3000 is often taken by another project

echo "→ backend  http://localhost:${API_PORT}"
( cd "$HERE/backend" && uvicorn main:app --reload --port "$API_PORT" ) &
BACK=$!

echo "→ frontend http://localhost:${WEB_PORT}"
( cd "$HERE/frontend" && npm run dev -- --port "$WEB_PORT" ) &
FRONT=$!

trap 'echo; echo "stopping…"; kill $BACK $FRONT 2>/dev/null || true' INT TERM
wait
