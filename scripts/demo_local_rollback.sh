#!/usr/bin/env bash
# End-to-end SIMULATED rollback demo on this machine (no Sprite, no credentials):
# boot -> chat -> checkpoint -> chat more -> stop -> restore -> boot -> Gus is SHOOK
# and names what was erased -> restart again -> no duplicate report.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-18765}"
WORK="$(mktemp -d)"
export GUS_HOME="$WORK/gus-home" MOCK_CONNECTORS=1 GUS_GROGGY_S=0
PY="${PYTHON:-.venv/bin/python}"
URL="http://127.0.0.1:$PORT"
PID=""
start() { "$PY" -m uvicorn gus.main:app --port "$PORT" --log-level warning & PID=$!
          for _ in $(seq 50); do curl -sf "$URL/api/health" >/dev/null && return; sleep 0.2; done
          echo "server did not start" >&2; exit 1; }
stop()  { kill "$PID" 2>/dev/null || true; wait "$PID" 2>/dev/null || true; PID=""; }
trap 'stop; rm -rf "$WORK"' EXIT
chat()  { curl -sf -XPOST "$URL/api/chat" -H 'content-type: application/json' \
            -d "{\"message\":\"$1\"}" >/dev/null; echo "  you: $1"; }
show()  { "$PY" scripts/gus_state.py "$URL"; }

echo "== 1. first boot";                start; show
chat "Turkey or ham this year?";         stop
echo "== 2. checkpoint the disk";       scripts/sim_rollback.sh checkpoint
echo "== 3. boot, chat more";           start
chat "Write me a poem about gravy";      chat "Who is bringing the pie?"; stop
echo "== 4. restore the old disk";      scripts/sim_rollback.sh restore
echo "== 5. boot after restore";        start; sleep 0.5; show
echo "  history (lost = erased from disk, remembered):"
"$PY" scripts/gus_state.py "$URL" --history
stop
echo "== 6. restart again (must NOT re-report)"; start; show; stop
