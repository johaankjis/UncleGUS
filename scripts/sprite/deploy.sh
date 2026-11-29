#!/usr/bin/env bash
# Deploy one exact commit of Uncle Gus to an EXISTING Fly Sprite (run on your machine).
#
#   SPRITE=uncle-gus-m3a REDIS_GATEWAY=https://api.sprites.dev/v1/gateway/... \
#   SOUL_NAME=gus_m3a_$(date -u +%Y%m%d%H%M) scripts/sprite/deploy.sh [GIT_SHA]
#
# Does NOT create the Sprite (do that explicitly: `sprite create --skip-console <name>`).
# Ships the code with `git archive` + `sprite file push` (no git push needed); the
# tarball carries DEPLOYED_SHA so the Sprite can report exactly what runs.
# Optional env: REDIS_WIRE (auto|path|json), REDIS_PIPELINE (auto|on|off), SPRITE_BIN,
#               GUS_HOME (passed to install_on_sprite.sh ONLY when set; default /home/sprite/.gus),
#               OLLAMA_GATEWAY + GUS_MODEL (both, or neither: Gus's LLM brain via the Ollama connector;
#               run preflight_ollama.py on the Sprite first), GUS_LLM_TIMEOUT (seconds),
#               GUS_EVENT_YEAR (invite keys default 2026), GUS_TOOLS (auto|on|off, default auto),
#               GUS_RESET=1 (wipe the Sprite's local journal first; pair with a NEW SOUL_NAME).
# Real email is NEVER enabled by this script. To ever authorize it, the five
# GUS_EMAIL_* / RESEND_* variables from docs/M3B_PLANNING_AND_ACTIONS.md must be
# set on the Sprite by a human (sprite-env services ... --env), deliberately.
set -euo pipefail
cd "$(dirname "$0")/../.."
SPRITE_BIN="${SPRITE_BIN:-sprite}"
: "${SPRITE:?SPRITE (the Sprite name) is required}"
: "${REDIS_GATEWAY:?REDIS_GATEWAY (Upstash connector gateway URL) is required}"
: "${SOUL_NAME:?SOUL_NAME is required, e.g. gus_m3a_<timestamp>}"
if [ -n "${OLLAMA_GATEWAY:-}" ] && [ -z "${GUS_MODEL:-}" ]; then
  echo "OLLAMA_GATEWAY is set but GUS_MODEL is not: pick a model from preflight_ollama.py (GET /api/tags)" >&2; exit 2
fi
SHA="$(git rev-parse "${1:-HEAD}")"
command -v "$SPRITE_BIN" >/dev/null || { echo "sprite CLI not found (curl -fsSL https://sprites.dev/install.sh | sh)" >&2; exit 1; }

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
echo "== package $SHA"
git archive --format=tar -o "$WORK/app.tar" "$SHA" -- . ':(exclude)web/assets/source'
echo "$SHA" > "$WORK/DEPLOYED_SHA"
tar -rf "$WORK/app.tar" -C "$WORK" DEPLOYED_SHA
gzip -9 "$WORK/app.tar"
ls -l "$WORK/app.tar.gz"

for v in "$REDIS_GATEWAY" "$SOUL_NAME" "${GUS_HOME:-}" "${OLLAMA_GATEWAY:-}" "${GUS_MODEL:-}" "${GUS_LLM_TIMEOUT:-}" "${REDIS_WIRE:-}" "${REDIS_PIPELINE:-}" "${GUS_EVENT_YEAR:-}" "${GUS_TOOLS:-}"; do
  case "$v" in *,*) echo "env value contains a comma (sprite exec --env is comma-separated): $v" >&2; exit 2 ;; esac
done
# Helper scripts come from the same commit as the app, not from the working tree.
mkdir -p "$WORK/helpers"
for f in install_on_sprite.sh preflight_gateway.py soul_inspect.py; do
  git show "$SHA:scripts/sprite/$f" > "$WORK/helpers/$f"
done
# Optional helper (absent from commits before M4B).
git show "$SHA:scripts/sprite/preflight_ollama.py" > "$WORK/helpers/preflight_ollama.py" 2>/dev/null || rm -f "$WORK/helpers/preflight_ollama.py"

echo "== check the Sprite exists (this script never creates one)"
"$SPRITE_BIN" exec -s "$SPRITE" --no-stdin -- true

echo "== push"
"$SPRITE_BIN" file push -s "$SPRITE" "$WORK/app.tar.gz" /home/sprite/uncle-gus.tgz
"$SPRITE_BIN" file push -s "$SPRITE" "$WORK/helpers/install_on_sprite.sh" /home/sprite/install_on_sprite.sh
"$SPRITE_BIN" file push -s "$SPRITE" "$WORK/helpers/preflight_gateway.py" /home/sprite/preflight_gateway.py
"$SPRITE_BIN" file push -s "$SPRITE" "$WORK/helpers/soul_inspect.py" /home/sprite/soul_inspect.py
if [ -f "$WORK/helpers/preflight_ollama.py" ]; then
  "$SPRITE_BIN" file push -s "$SPRITE" "$WORK/helpers/preflight_ollama.py" /home/sprite/preflight_ollama.py
fi

echo "== install + register service"
ENVS="REDIS_GATEWAY=${REDIS_GATEWAY},SOUL_NAME=${SOUL_NAME},REDIS_WIRE=${REDIS_WIRE:-auto},REDIS_PIPELINE=${REDIS_PIPELINE:-auto},GUS_RESET=${GUS_RESET:-0}"
if [ -n "${OLLAMA_GATEWAY:-}" ]; then ENVS="${ENVS},OLLAMA_GATEWAY=${OLLAMA_GATEWAY},GUS_MODEL=${GUS_MODEL}"; fi
if [ -n "${GUS_LLM_TIMEOUT:-}" ]; then ENVS="${ENVS},GUS_LLM_TIMEOUT=${GUS_LLM_TIMEOUT}"; fi
# Passed through ONLY when set (defaults: event year 2026, tools auto, GUS_HOME /home/sprite/.gus).
if [ -n "${GUS_EVENT_YEAR:-}" ]; then ENVS="${ENVS},GUS_EVENT_YEAR=${GUS_EVENT_YEAR}"; fi
if [ -n "${GUS_TOOLS:-}" ]; then ENVS="${ENVS},GUS_TOOLS=${GUS_TOOLS}"; fi
if [ -n "${GUS_HOME:-}" ]; then ENVS="${ENVS},GUS_HOME=${GUS_HOME}"; fi
"$SPRITE_BIN" exec -s "$SPRITE" --no-stdin --env "$ENVS" -- bash /home/sprite/install_on_sprite.sh
echo "deployed $SHA to $SPRITE (soul: $SOUL_NAME)"
