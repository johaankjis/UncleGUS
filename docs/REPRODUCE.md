# REPRODUCE : exact commands

Every command is runnable as-is; replace placeholders (`<upstash-gateway-url>`, `<ollama-gateway-url>`, `<sprite-name>`, `<stamp>`). Never commit real gateway or connector URLs, the `*.sprites.app` URL suffix, the Fly org name, or credentials (`tests/test_repo_hygiene.py` scans tracked files for the pattern-detectable ones).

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

Stop the §1 dev server first: the fake Gus also listens on 127.0.0.1:8080. Each rehearsal gets its own fake Sprite (one fake Gus, one journal directory). `setup` prints
`{"soul": ..., "gateway": ...}` for the fake Upstash; the commands below read them from it.

M3A proofs (`validate_m3a.py`; P1 fails by design offline, because there is no `*.sprites.app` URL):

```bash
export FAKE_SPRITE_ROOT=$(mktemp -d)
SETUP=$(scripts/sprite/rehearsal/fake_sprite.py setup --connector)
SOUL=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["soul"])' <<<"$SETUP")
GW=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["gateway"])' <<<"$SETUP")
python3 scripts/sprite/validate_m3a.py --sprite rehearsal --soul "$SOUL" --gateway "$GW" \
    --sprite-bin scripts/sprite/rehearsal/fake_sprite.py --yes-real-restore \
    --evidence "$FAKE_SPRITE_ROOT/m3a-rehearsal.md"
scripts/sprite/rehearsal/fake_sprite.py teardown
unset FAKE_SPRITE_ROOT
```

M5 demo (`demo_m5.py`, D1-D12). Mirror the real layout: the demo soul's journal lives in
`/home/sprite/.gus-demo` (`FAKE_GUS_HOME`, a host path inside `$FAKE_SPRITE_ROOT/home`), and the validated soul's journal must exist in
`/home/sprite/.gus` (D1 aborts without it). The rehearsal brain is canned, so tool steps use
`--allow-rest-fallback` and are labelled "REST FALLBACK (not the LLM)"; D9b (wording) WARNs.

```bash
export FAKE_SPRITE_ROOT=$(mktemp -d)
export FAKE_GUS_HOME="$FAKE_SPRITE_ROOT/home/.gus-demo"   # = /home/sprite/.gus-demo on the fake Sprite
SETUP=$(scripts/sprite/rehearsal/fake_sprite.py setup --connector)
SOUL=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["soul"])' <<<"$SETUP")
GW=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["gateway"])' <<<"$SETUP")
mkdir -p "$FAKE_SPRITE_ROOT/home/.gus"     # the fake Sprite's /home/sprite is $FAKE_SPRITE_ROOT/home
echo '{"seq": 1, "id": "validated-1", "kind": "chat"}' > "$FAKE_SPRITE_ROOT/home/.gus/journal.jsonl"
python3 scripts/sprite/demo_m5.py --sprite rehearsal --soul "$SOUL" \
    --gus-home /home/sprite/.gus-demo --keep-home /home/sprite/.gus --gateway "$GW" \
    --sprite-bin scripts/sprite/rehearsal/fake_sprite.py --allow-rest-fallback --yes-real-restore \
    --evidence "$FAKE_SPRITE_ROOT/m5-rehearsal.md"
scripts/sprite/rehearsal/fake_sprite.py teardown
unset FAKE_SPRITE_ROOT FAKE_GUS_HOME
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
* Only the `--evidence` files (`.md` + `.json`) are redacted (gateway URLs, the `*.sprites.app`
  suffix and the org name). The live terminal output is **not**: never `tee` it into the repo,
  and read the evidence files before committing them.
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
