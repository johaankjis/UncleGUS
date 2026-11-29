# M4B: Ollama Cloud brain (prepared, not enabled)

Gus already speaks the Ollama chat API (`gus/brain.py`: `POST {OLLAMA_GATEWAY}/api/chat` with
`stream: false`, reply in `message.content`). Any failure or timeout falls back to the canned lines,
so chat never breaks. The rollback lesson also uses the LLM when it is on (`lesson_from_loss`), with a
deterministic fallback.

The Sprites gateway lists an **`ollama`** provider ("Cloud-hosted open models via Ollama"). As of
2026-11-29 it is available but not connected on the account. Upstash is the only configured connector.

## Steps (each needs approval)

1. **Account action (you):** in the Sprites dashboard, go to Connectors, then Ollama. Connect it with your
   Ollama Cloud API key and set access to **Name Prefix `uncle-`** with "Allow all sprites" **off**.
   The key stays in the gateway and never reaches the Sprite.
2. **Preflight inside the Sprite.** This is read-only plus one tiny fixed prompt:
   ```bash
   sprite exec -s uncle-gus-m3a -- python3 /home/sprite/preflight_ollama.py               # lists models, checks access
   sprite exec -s uncle-gus-m3a -- python3 /home/sprite/preflight_ollama.py --model <name> # + one /api/chat, latency
   ```
   The helper is pushed by `deploy.sh` from commits that contain it. The check must end with
   `"ok": true` and `"access_ok": true`. Pick a model that answers in a few seconds; the latency is printed.
3. **Redeploy with the brain.** Keep the existing soul and do **not** set `GUS_RESET`, so memory is preserved:
   ```bash
   SPRITE=uncle-gus-m3a SOUL_NAME=gus_m3a_202611290452 REDIS_GATEWAY=<upstash gw> \
   OLLAMA_GATEWAY=<gateway printed by the preflight> GUS_MODEL=<model> GUS_LLM_TIMEOUT=25 \
   scripts/sprite/deploy.sh <release SHA>
   ```
   `deploy.sh` refuses `OLLAMA_GATEWAY` without `GUS_MODEL`; there is no silent default model any more.
   The frontend chat timeout is 35 s, so keep `GUS_LLM_TIMEOUT` below about 30.
4. **Verify:**
   * `/api/state.brain` is `{"mode": "llm", "model": "<model>"}`.
   * A chat reply has `"source": "llm"`.
   * Memory is unchanged (`soul_inspect.py`).

## What changed for this

* `scripts/sprite/preflight_ollama.py` is new and uses the standard library only.
  * It discovers the connector and checks that the access policy is closed and names `uncle-`.
  * It calls `GET /api/tags` to list models.
  * With `--model`, it sends one `/api/chat` shaped exactly like the brain's request and reports latency.
  * It prints no credentials.
* `deploy.sh` and `install_on_sprite.sh` now require `GUS_MODEL` with `OLLAMA_GATEWAY`, pass `GUS_LLM_TIMEOUT` through,
  and push the new helper.
* `tests/test_preflight_ollama.py` runs the preflight against a local fake Ollama gateway.
