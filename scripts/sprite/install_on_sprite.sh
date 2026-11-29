#!/usr/bin/env bash
# Run INSIDE the Sprite (deploy.sh pushes and runs it). Installs one exact commit of
# Uncle Gus from /home/sprite/uncle-gus.tgz and (re)registers the `gus` service.
#
# Required env: REDIS_GATEWAY, SOUL_NAME
# Optional env: REDIS_WIRE (auto|path|json, default auto), REDIS_PIPELINE (auto|on|off, default auto), OLLAMA_GATEWAY, GUS_MODEL,
#               GUS_HOME (default /home/sprite/.gus), APP_DIR (default /home/sprite/uncle-gus),
#               GUS_EVENT_YEAR (invite keys, default 2026), GUS_TOOLS (auto|on|off, default auto),
#               GUS_RESET=1 to wipe GUS_HOME first (use with a NEW SOUL_NAME: a fresh body)
# Real email (GUS_EMAIL_MODE/GUS_EMAIL_AUTHORIZED/RESEND_GATEWAY/GUS_FROM_EMAIL/
# GUS_EMAIL_ALLOWLIST) is deliberately NOT wired here: it must never ride along
# with a routine deploy. See docs/M3B_PLANNING_AND_ACTIONS.md for the manual,
# explicitly-authorized steps.
set -euo pipefail
: "${REDIS_GATEWAY:?REDIS_GATEWAY is required (Upstash connector gateway URL)}"
: "${SOUL_NAME:?SOUL_NAME is required (fresh name per validation run)}"
APP_DIR="${APP_DIR:-/home/sprite/uncle-gus}"
GUS_HOME="${GUS_HOME:-/home/sprite/.gus}"
TARBALL="${TARBALL:-/home/sprite/uncle-gus.tgz}"
for v in "$REDIS_GATEWAY" "$SOUL_NAME" "$GUS_HOME" "${OLLAMA_GATEWAY:-}" "${GUS_MODEL:-}" "${GUS_LLM_TIMEOUT:-}" "${REDIS_WIRE:-}" "${REDIS_PIPELINE:-}" "${GUS_EVENT_YEAR:-}" "${GUS_TOOLS:-}"; do
  case "$v" in *,*) echo "env value contains a comma (sprite-env --env is comma-separated): $v" >&2; exit 2 ;; esac
done

echo "== unpack $(tar -xzOf "$TARBALL" DEPLOYED_SHA 2>/dev/null || echo '?') into $APP_DIR"
rm -rf "$APP_DIR.new" && mkdir -p "$APP_DIR.new"
tar -xzf "$TARBALL" -C "$APP_DIR.new"
if [ -d "$APP_DIR/.venv" ]; then mv "$APP_DIR/.venv" "$APP_DIR.new/.venv"; fi  # reuse deps
rm -rf "$APP_DIR" && mv "$APP_DIR.new" "$APP_DIR"
cd "$APP_DIR"

echo "== python deps"
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then   # missing or half-built venv
  rm -rf .venv
  if ! python3 -m venv .venv 2>/dev/null; then          # some images lack ensurepip
    rm -rf .venv && python3 -m venv --without-pip .venv
    curl -fsSL https://bootstrap.pypa.io/get-pip.py | .venv/bin/python - -q
  fi
fi
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements.txt
.venv/bin/python -c "import fastapi, httpx, uvicorn, spritesoul, gus.main; print('imports ok')"

echo "== service"
if [ "${GUS_RESET:-0}" = "1" ]; then
  echo "   GUS_RESET=1: wiping $GUS_HOME (local journal) for a fresh body"
  sprite-env services stop gus >/dev/null 2>&1 || true
  rm -rf "$GUS_HOME"
fi
mkdir -p "$GUS_HOME"
ENV="MOCK_CONNECTORS=0,REDIS_GATEWAY=${REDIS_GATEWAY},REDIS_WIRE=${REDIS_WIRE:-auto},REDIS_PIPELINE=${REDIS_PIPELINE:-auto}"
ENV="${ENV},SOUL_NAME=${SOUL_NAME},GUS_HOME=${GUS_HOME}"
if [ -n "${OLLAMA_GATEWAY:-}" ]; then
  : "${GUS_MODEL:?GUS_MODEL is required with OLLAMA_GATEWAY}"
  ENV="${ENV},OLLAMA_GATEWAY=${OLLAMA_GATEWAY},GUS_MODEL=${GUS_MODEL}"
fi
if [ -n "${GUS_LLM_TIMEOUT:-}" ]; then ENV="${ENV},GUS_LLM_TIMEOUT=${GUS_LLM_TIMEOUT}"; fi
# Passed through ONLY when set (defaults: event year 2026, tools auto).
if [ -n "${GUS_EVENT_YEAR:-}" ]; then ENV="${ENV},GUS_EVENT_YEAR=${GUS_EVENT_YEAR}"; fi
if [ -n "${GUS_TOOLS:-}" ]; then ENV="${ENV},GUS_TOOLS=${GUS_TOOLS}"; fi
sprite-env services delete gus >/dev/null 2>&1 || true
sprite-env services create gus \
  --cmd "$APP_DIR/.venv/bin/python" \
  --args "-m,uvicorn,gus.main:app,--host,0.0.0.0,--port,8080" \
  --dir "$APP_DIR" --http-port 8080 --env "$ENV" --no-stream

echo "== health"
for _ in $(seq 60); do
  if curl -sf http://127.0.0.1:8080/api/health >/dev/null; then
    curl -s http://127.0.0.1:8080/api/state | .venv/bin/python -c '
import json, sys
s = json.load(sys.stdin)
print("state:", json.dumps({k: s[k] for k in ("mood", "seq", "degraded", "memory")}))'
    exit 0
  fi
  sleep 1
done
echo "Gus did not become healthy; last log lines:" >&2
tail -n 50 /.sprite/logs/services/gus.log >&2 || true
exit 1
