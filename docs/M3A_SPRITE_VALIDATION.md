# M3A : Real Fly Sprite validation (runbook)

Goal: prove spritesoul on real infrastructure: Gus on a real Fly Sprite, external memory in
Upstash Redis through the Sprites connector gateway, a real `sprite checkpoint` + `sprite restore`.
The local rehearsal (`scripts/sprite/rehearsal/`) is NOT validation; it only tests our scripts.

Facts below were checked against docs.fly.io/sprites and upstash.com on 2026-11-28 (sources at the end).
Anything still unknown is marked **UNKNOWN** and is checked by the preflight step on the Sprite.

## 0. Approval gates (nothing below runs without explicit approval)

| Gate | Action | Creates / changes |
|---|---|---|
| G1 | Account setup (you): Fly Sprites access, Upstash DB, Upstash connector | Your accounts |
| G2 | `sprite create uncle-gus-m3a` | 1 Sprite (billed while active) |
| G3 | Preflight + `deploy.sh` | Code + service on that Sprite, keys under `soul:<name>:*` in Upstash |
| G4 | `validate_m3a.py --yes-real-restore` | 1 checkpoint + 1 restore of that Sprite (its disk only) |
| G5 | Commit evidence, push, merge | git remote |

## 1. Account actions (you, once)

1. **Fly.io account with Sprites.** Log in at fly.io. Free plan: $1 credit without a card,
   $5 of monthly usage once a card is on file (pricing page). Sprite-specific hourly rates are
   **UNKNOWN** (not published in the docs); billing is per second while active, free when idle.
2. **Install the CLI** on the machine that will run the commands:
   `curl -fsSL https://sprites.dev/install.sh | sh` (installs to `~/.local/bin`), then `sprite login`
   (browser). Headless alternative: create a token at sprites.dev/account and run
   `sprite auth setup --token "<org-slug>/<org-id>/<token-id>/<token-value>"`.
3. **Upstash Redis database (free tier).** console.upstash.com, Redis tab, **+ Create Database**,
   name `uncle-gus`, one region close to the Sprite, **Free** plan. On the database page copy the
   **REST URL** (`https://<name>.upstash.io`) and the **standard REST token** (NOT the Read Only token:
   spritesoul writes).
4. **Upstash connector in Fly.** Dashboard, your org, **Sprites → Connectors → Add connector**, choose
   **Upstash Redis**, paste REST URL + standard token. Access policy: turn **off "Allow all sprites"**, then set
   **Name prefix = `uncle-`** (deny by default otherwise). Saving runs a `PING` test. Note: the connector's URL is immutable (new DB means a
   new connector). The connector page shows a **usage snippet** with the gateway base URL; keep it.

Nothing secret ever goes onto the Sprite or into this repo: the gateway injects the token.

## 2. Expected costs

| Item | Expected | Basis |
|---|---|---|
| Sprite compute | Validation run is ~30-60 min of active time, then idle (free). Exact rate **UNKNOWN**; covered by the plan's monthly free usage for a short run is likely but not documented. Destroy the Sprite afterwards to stop storage billing. | docs: billed per second while active, storage billed for bytes written |
| Sprite storage + 1 checkpoint | ~200 MB written (venv + code), checkpoint is copy-on-write | docs: billed for blocks kept |
| Upstash | Free tier: 500K commands/month, 250 MB. Validation uses a few hundred commands; Gus's heartbeat adds ~360 commands/hour only while the Sprite is awake. | upstash.com/pricing |
| Connector | No charge documented for bring-your-own connectors | docs |

## 3. Commands (in order)

```bash
# G2: create the Sprite (approval required). Name must match the connector prefix "uncle-".
sprite create --skip-console uncle-gus-m3a
sprite use uncle-gus-m3a

# G3a: preflight the connector FROM INSIDE the Sprite (stdlib only, no deploy needed)
sprite file push -s uncle-gus-m3a scripts/sprite/preflight_gateway.py /home/sprite/preflight_gateway.py
sprite exec -s uncle-gus-m3a -- python3 /home/sprite/preflight_gateway.py
#   -> must end with {"ok": true, "gateway": "<URL>", "wire": "path", "cleanup_ok": true, "access_ok": true, ...}
#   STOP unless ok, cleanup_ok and access_ok are all true (access_ok requires every Upstash
#   connection's policy to be closed -- no allow_all -- and to name the uncle- prefix).
#   It checks: the Sprite can see the connector (and prints its access policy), then runs
#   every Redis command spritesoul sends on throwaway keys in the connector's path-style
#   wire (write + read, a JSON value must round-trip exactly), then deletes them.
#   HKEYS and /pipeline are reported for information only (the connector rejects both).
export REDIS_GATEWAY="<gateway URL printed above>"

# G3b: deploy one exact commit (no git push needed: git archive + sprite file push)
export SOUL_NAME="gus_m3a_$(date -u +%Y%m%d%H%M)"     # fresh soul per run
SPRITE=uncle-gus-m3a GUS_RESET=1 scripts/sprite/deploy.sh <M3A integration SHA>   # GUS_RESET: fresh local journal
#   -> prints "imports ok" and a state line with "backend": "upstash", "degraded": false

# G3c: plan-only validation (no checkpoint, no restore): proves P1 and P2
python3 scripts/sprite/validate_m3a.py --sprite uncle-gus-m3a --soul "$SOUL_NAME" --gateway "$REDIS_GATEWAY"

# G4: the real demonstration (approval required): checkpoint, chat, RESTORE, verify, restart, verify
python3 scripts/sprite/validate_m3a.py --sprite uncle-gus-m3a --soul "$SOUL_NAME" \
    --gateway "$REDIS_GATEWAY" --yes-real-restore
#   -> writes docs/evidence/m3a-uncle-gus-m3a-<timestamp>.md with PASS/FAIL per proof
```

What `validate_m3a.py --yes-real-restore` does and asserts:

| Proof | How |
|---|---|
| P1 real Sprite | `sprite info` shows a `*.sprites.app` URL; `sprite-env services list` shows `gus`; deployed SHA read from the Sprite |
| P2 Upstash via connector | `/api/state.memory.backend == "upstash"`, not degraded; a chat event's id is read back from `soul:<name>:events` through the gateway |
| P3 real checkpoint | `sprite checkpoint create --comment ...` returns a version that `sprite checkpoint list` shows |
| P4 more events | two chats after the checkpoint; both ids in the local journal and in Upstash |
| P5 restore removes them | `sprite restore <version>`; after Gus is back (new `awake_since`), neither id is in `~/.gus/journal.jsonl` |
| P6 detection | `memory.boot == ROLLED_BACK`, mood SHOOK, `rollback.lost` seqs == exactly the two erased seqs |
| P7 survives | both erased ids still in Upstash; a lesson exists (state + Upstash); `/api/history` flags both turns `lost`; one new `restores` record |
| P8 no duplicate | `sprite-env services restart gus`; `boot == COLD_WAKE`, `rollback.detected == false`, still one restores record, lessons unchanged |

## 4. Configuration (service env, set by install_on_sprite.sh)

| Var | Value on the Sprite |
|---|---|
| `MOCK_CONNECTORS` | `0` |
| `REDIS_GATEWAY` | Upstash connector gateway URL (from preflight / connector usage snippet) |
| `REDIS_WIRE` | `auto`: path-style commands for a `/v1/gateway/` URL (the Fly connector), the JSON wire for a direct Upstash URL. `path` / `json` force one |
| `REDIS_PIPELINE` | `auto`; JSON wire only (probes `/pipeline` once, falls back to one command per request). The path wire always sends one command per request |
| `SOUL_NAME` | fresh per run, e.g. `gus_m3a_202611281900` |
| `GUS_HOME` | `/home/sprite/.gus` (inside the checkpoint: this is what rolls back) |
| `OLLAMA_GATEWAY`, `GUS_MODEL` | optional; unset = canned replies (enough for M3A) |

Service: `sprite-env services create gus --cmd /home/sprite/uncle-gus/.venv/bin/python
--args "-m,uvicorn,gus.main:app,--host,0.0.0.0,--port,8080" --dir /home/sprite/uncle-gus --http-port 8080 --env ...`
Services restart after a restore and after a cold wake (docs). Logs: `/.sprite/logs/services/gus.log`.
The URL stays **private** (org auth, the default). M3A needs no public URL; `sprite url update --auth public`
is for the demo video later (M5).

## 5. Verification and troubleshooting

| Symptom | Check / recovery |
|---|---|
| preflight `list_status` 401 | Not inside a Sprite, or the Sprite cannot reach the gateway. Run via `sprite exec`. |
| preflight: no Upstash connector | Access policy prefix must match the Sprite name (`uncle-`). |
| preflight: writes fail, reads pass | Connector uses the Read Only token; replace with the standard token (new connector if needed). |
| preflight: 403 `endpoint is not supported by the Upstash Redis connector` | That command (or the JSON wire) is not on the connector's allow-list. Check the preflight ran with `wire: path`. If a command spritesoul needs is rejected, stop: it needs a client change. |
| preflight: `access policy` shows `allow_all: true` | Any Sprite in the org can use the database. Turn off "Allow all sprites" and set the `uncle-` name prefix in the connector settings. |
| `degraded: true` after deploy | `sprite exec -- tail -n 50 /.sprite/logs/services/gus.log` (the SoulUnavailable message carries the gateway's error text); rerun preflight. |
| restore wait times out | `sprite exec -- sprite-env services list`; `sprite-env services restart gus`; read the log. |
| a proof FAILs | Evidence file has the full transcript. Do NOT re-run on the same soul: redeploy with a new `SOUL_NAME` **and `GUS_RESET=1`** (wipes the Sprite's old local journal, so the new soul boots NEWBORN instead of resyncing the old run). |
| start over | `sprite restore <first checkpoint>` or destroy and recreate the Sprite; old souls in Upstash are harmless (`soul:<old name>:*`). |

Inspect at any time (read-only): `sprite exec -- python3 /home/sprite/soul_inspect.py --gateway "$REDIS_GATEWAY" --soul "$SOUL_NAME"`.

Cleanup after validation (approval required): `sprite destroy -s uncle-gus-m3a`; optionally delete the
`soul:gus_m3a_*` keys in the Upstash console.

## 6. Local rehearsal (tests the scripts only; NOT validation)

```bash
export FAKE_SPRITE_ROOT=$(mktemp -d)
SETUP=$(.venv/bin/python scripts/sprite/rehearsal/fake_sprite.py setup --connector)   # or --no-pipeline, or nothing
GW=$(echo "$SETUP" | python3 -c 'import json,sys;print(json.load(sys.stdin)["gateway"])')
.venv/bin/python scripts/sprite/validate_m3a.py --sprite-bin scripts/sprite/rehearsal/fake_sprite.py \
   --sprite rehearsal --soul "$(echo "$SETUP" | python3 -c 'import json,sys;print(json.load(sys.stdin)["soul"])')" \
   --gateway "$GW" --poll-s 0.5 --evidence "$FAKE_SPRITE_ROOT/evidence.md" --yes-real-restore
.venv/bin/python scripts/sprite/rehearsal/fake_sprite.py teardown
```

Expected: P1 **FAILS by design** (no `*.sprites.app` URL), P2-P8 pass. `--connector` emulates the real
Fly connector as observed on 2026-11-28 (path-style lowercase commands under a `/v1/gateway/` URL, the
POST body appended as the last argument, an allow-list without HKEYS, 403 for the JSON wire and
`/pipeline`). `--no-pipeline` is a direct Upstash that rejects `/pipeline`; no flag is direct Upstash.

## 7. Connector findings (real connector, 2026-11-28)

The first G3 preflight on `uncle-gus-m3a` failed: the connector answered HTTP 403
`endpoint is not supported by the Upstash Redis connector` to Upstash's JSON wire (`POST {gw}/`
with `["SET", ...]`) and to `/pipeline`. Read-only probes on missing keys then showed:

* Path-style works: `GET|POST {gw}/get/<key>` -> `{"result": null}`; the command must be lowercase.
* A POST body is appended as the last argument (`POST {gw}/hmget/<key>` body `1` = `HMGET key 1`).
* Allowed: get exists lrange hget hmget hlen hgetall hexists sismember smembers scard llen lindex
  mget ttl zrange ping. Rejected: hkeys hvals hscan hstrlen strlen type scan keys dbsize info.
* Writes, from the G3 preflight: set incr hset hdel del lpush rpush ltrim sadd work; **hsetnx is
  rejected (403)**. spritesoul's write-once events depend on HSETNX.
* `SET <key> <value> NX` works atomically (throwaway key: first claim `OK`, second `null`, value
  unchanged, deleted afterwards), with `NX` sent as the request body.
* **The gateway percent-decodes the path before splitting it**: `SET k a%2Fb NX` -> HTTP 400
  `ERR syntax error`. So a claim that carried the event JSON in the path failed live on the first
  value containing `/`. Values sent as the request body are byte-exact (JSON with `/`, quotes,
  spaces, `%`, unicode verified).
* The content-hash claim protocol below was walked live, step by step, on throwaway keys: winner
  stages + claims then "crashes" before HSET; a rival stages, loses the claim, repairs the field with
  the winner's bytes and deletes its own staged value; the winner's retry finds its own digest; a
  prune (HDEL, DEL claim, DEL value) leaves the seq claimable again; no keys left behind.

So spritesoul's `UpstashRedis` gained `wire="path"` (auto-selected for gateway URLs): keys and
arguments in the path, the last argument of 2+ in the body, one command per request, HKEYS
emulated with HGETALL, and HSETNX emulated with a content-hash claim:
`SET soul:<name>:events:val:<seq>:<sha256> <event>` (value in the body), then
`SET soul:<name>:events:claim:<seq> <sha256> NX` (only hex in the path), then HSET; a lost claim
repairs a missing field with the WINNER's staged bytes. Path segments are restricted to
`[A-Za-z0-9_.:-]`, so arbitrary content can never reach the URL. The JSON wire is unchanged for
direct Upstash URLs.

## Sources

docs.fly.io/sprites: quickstart, cli/installation, cli/authentication, cli/commands, concepts/services,
concepts/checkpoints, concepts/lifecycle, concepts/networking, concepts/connectors, about/pricing;
fly.io/sprites/ecosystem (Upstash connector notes); upstash.com/docs/redis/features/restapi,
upstash.com/pricing/redis, upstash.com/docs/redis/overall/getstarted.
