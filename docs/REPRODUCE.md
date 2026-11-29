# REPRODUCE : exact commands

Every command is runnable as-is; replace placeholders (`<upstash-gateway-url>`, `<ollama-gateway-url>`, `<sprite-name>`, `<stamp>`). Never commit real gateway URLs or Sprite names.

## 1. Local run (no credentials)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
MOCK_CONNECTORS=1 .venv/bin/uvicorn gus.main:app --host 0.0.0.0 --port 8080
```

Open <http://localhost:8080>. Offline rollback rehearsal:

```bash
scripts/demo_local_rollback.sh        # simulated checkpoint/restore with local files
```

## 2. Tests

```bash
.venv/bin/python -m pytest -q         # backend
node --test web/tests/                # frontend logic
node scripts/web_build.mjs --check    # web/build.json freshness
```

## 3. Offline rehearsal (fake Sprite, no network)

```bash
export FAKE_SPRITE_ROOT=$(mktemp -d)
scripts/sprite/rehearsal/fake_sprite.py setup --connector
python3 scripts/sprite/validate_m3a.py --sprite <any-name> --soul <soul-name> \
    --gateway <upstash-gateway-url> --sprite-bin scripts/sprite/rehearsal/fake_sprite.py --yes-real-restore
python3 scripts/sprite/demo_m5.py --sprite <any-name> --soul <soul-name> \
    --gus-home /home/sprite/.gus-demo --gateway <upstash-gateway-url> \
    --sprite-bin scripts/sprite/rehearsal/fake_sprite.py --allow-rest-fallback --yes-real-restore
scripts/sprite/rehearsal/fake_sprite.py teardown
```

The rehearsal exercises the scripts end to end on one machine; it is **not** Sprites validation.

## 4. Real infrastructure

Account and connector setup (Fly account, Upstash Redis DB, Upstash + Ollama connectors, Sprite creation) is in [`M3A_SPRITE_VALIDATION.md`](M3A_SPRITE_VALIDATION.md).

### Preflights (read-only, run inside the Sprite)

```bash
sprite file push -s <sprite-name> scripts/sprite/preflight_gateway.py /home/sprite/preflight_gateway.py
sprite exec -s <sprite-name> -- python3 /home/sprite/preflight_gateway.py
#    -> {"ok": true, "wire": "path", "cleanup_ok": true, "access_ok": true}
sprite file push -s <sprite-name> scripts/sprite/preflight_ollama.py /home/sprite/preflight_ollama.py
sprite exec -s <sprite-name> -- python3 /home/sprite/preflight_ollama.py            # lists models
sprite exec -s <sprite-name> -- python3 /home/sprite/preflight_ollama.py --model gpt-oss:20b
```

### Deploy (approval gate A1 switches the live service to the demo soul)

```bash
SPRITE=<sprite-name> REDIS_GATEWAY=<upstash-gateway-url> \
SOUL_NAME=gus_demo_<utc-stamp> GUS_HOME=/home/sprite/.gus-demo \
OLLAMA_GATEWAY=<ollama-gateway-url> GUS_MODEL=<model> GUS_LLM_TIMEOUT=25 \
scripts/sprite/deploy.sh <git-sha>
```

`deploy.sh` passes `GUS_HOME` through to `install_on_sprite.sh` when set (M5); it refuses `OLLAMA_GATEWAY` without `GUS_MODEL`. Switching back to the validated soul means redeploying the same SHA with `SOUL_NAME=gus_m3a_202611290452` and no `GUS_HOME` (gate A3).

### Demo run (approval gate A2)

```bash
python3 scripts/sprite/demo_m5.py --sprite <sprite-name> --soul gus_demo_<stamp> \
    --gus-home /home/sprite/.gus-demo --gateway <upstash-gateway-url> \
    --keep-home /home/sprite/.gus --evidence docs/evidence/m5-<stamp>.md \
    --yes-real-restore --sprite-bin sprite
```

* Without `--yes-real-restore` it prints the plan and runs only read-only checks.
* With `--yes-real-restore` it performs exactly one real `sprite checkpoint create`, chats through `POST /api/chat`, runs a real `sprite restore`, and asserts the D1–D12 proofs (rollback detection, recovered memory, `already_done` duplicate prevention).
* Evidence lands in `docs/evidence/m5-<stamp>.md` + `.json`, with gateway URLs, the `*.sprites.app` suffix and the org name redacted.

### M3A validation (unchanged reference)

```bash
python3 scripts/sprite/validate_m3a.py --sprite <sprite-name> --soul <soul-name> \
    --gateway <upstash-gateway-url> --yes-real-restore
```

## 5. Inspecting memory (read-only)

```bash
sprite exec -s <sprite-name> -- python3 /home/sprite/soul_inspect.py \
    --gateway <upstash-gateway-url> --soul <soul-name>
```

Dumps the local journal and the external store side by side, including the `actions` ledger and the `plan` / `outbox` documents.
