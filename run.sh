#!/usr/bin/env bash
# One command: ./run.sh   (needs Python 3.11+ and a free GEMINI_API_KEY in .env)
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] && set -a && . ./.env && set +a
if [ ! -d .venv ]; then python3 -m venv .venv; fi
. .venv/bin/activate
pip install -q -r requirements.txt
PIDS=()
cleanup() { kill "${PIDS[@]}" 2>/dev/null || true; }
trap cleanup EXIT INT TERM
(cd task1_brain && uvicorn brain.api:app --port 8001) & PIDS+=($!)
(cd task2_inbox && BRAIN_URL=http://localhost:8001 uvicorn inbox.api:app --port 8002) & PIDS+=($!)
(cd task3_scope && BRAIN_URL=http://localhost:8001 uvicorn scope.api:app --port 8003) & PIDS+=($!)
echo
echo "Knowledge Brain chat : http://localhost:8001"
echo "Inbox Agent          : http://localhost:8002"
echo "Meeting to Scope     : http://localhost:8003"
echo "First time? Fill the memory:  (cd task1_brain && python -m brain.cli crawl --limit 30)"
wait
