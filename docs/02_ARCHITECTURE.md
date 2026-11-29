# 02 : Architecture (as shipped)

## Overview

```
                        browser
        (canvas room, chat box, memory book, planning book)
                            │ GET /api/state (2 s poll), POST /api/chat,
                            │ /api/plan*, /api/invites/send, /api/actions
┌───────────────────────────▼─────────────────────────────────────┐
│ SPRITE  — one FastAPI process (gus.main) on port 8080          │
│                                                                 │
│  body.py    BodySensor (CPU, mem, disk, pantry) ─► MoodEngine  │
│  brain.py   persona prompt + tool-call loop (≤3 calls/turn)    │
│  tools.py   add_guest, assign_dish, remove_guest,              │
│             show_plan, send_invites                            │
│  memory.py  SpriteSoul adapter (all Gus-specific code here)    │
│  invites.py every real side effect via soul.once()             │
│  plan.py    dinner plan document in the store (get_doc/put_doc)│
│                                                                 │
│  LOCAL (rolls back):                                            │
│    GUS_HOME/journal.jsonl  seq-numbered events                 │
│    GUS_HOME/notes          "erased life" files                 │
└───────────────┬─────────────────────────────────────────────────┘
                │ Sprites gateway URLs (keys injected, never on the Sprite)
       ┌────────┴─────────┐
       ▼                  ▼
  Upstash Redis      Ollama Cloud (POST {OLLAMA_GATEWAY}/api/chat)
  (the SOUL)         tool-call loop; canned fallback on any failure
```

## The body (local, rolls back with the Sprite)

`gus/body.py` reads real machine signals every `GUS_TICK_S` (default 2 s): CPU, memory, disk, and the pantry directory (`GUS_HOME/pantry`). The `MoodEngine` maps them to six moods — CONTENT, STUFFED (full stomach/disk), HEATED (high CPU), DROWSY (idle past `GUS_DROWSY_AFTER`), GROGGY (just woken), SHOOK (just detected a rollback). `gus/config.py` holds every env var and default.

## The soul (Upstash Redis via the Sprites connector gateway)

All external memory lives under one namespace per soul name (`SOUL_NAME`):

```
soul:<name>:seq         STR    last seq
soul:<name>:events      HASH   field seq -> event JSON (write-once, HSETNX)
soul:<name>:heartbeat   STR    ISO timestamp, refreshed every GUS_HEARTBEAT_S
soul:<name>:boot        STR    last boot id
soul:<name>:lessons     LIST   short text lessons, newest first, capped at 50
soul:<name>:actions     HASH   action ledger: action key -> ledger record
soul:<name>:docs        HASH   small JSON documents ("plan", "outbox")
soul:<name>:restores    LIST   rollback records
soul:<name>:restore_ids SET    dedupe of rollback handling
```

`gus/memory.py` adapts `spritesoul.Soul` for Gus: event labels, chat events, recovered memories. The store is `UpstashRedis(REDIS_GATEWAY, ...)` when `REDIS_GATEWAY` is set and `MOCK_CONNECTORS != 1`; locally it is `FakeRedis(path=...)` — a JSON file *next to*, never inside, `GUS_HOME`.

### Reconcile and rollback detection

On every process start `Soul.reconcile()` compares the local journal with the store:

* local seq == soul seq → `COLD_WAKE` (asleep since the last heartbeat)
* local seq < soul seq → `ROLLED_BACK` — the erased events are read back from the store, a `rollback_detected` event is written, and a record goes on `soul:<name>:restores`.
* store unreachable → `DEGRADED` (chat continues; `once()` fails closed).

After a rollback, Gus enters SHOOK for `GUS_SHOOK_S`, tells the user what was lost (`describe_loss`), asks the LLM for one lesson (`lesson_from_loss`, with a deterministic fallback), and stores it with `add_lesson`.

### Recovered-memory context

`memory.recovered_memories()` pulls the erased events back from the store and exposes them to the brain as bounded `recovered` context, so Gus can still recall what the rollback erased from his body.

## The brain (Ollama Cloud via the connector)

`gus/brain.py` builds the persona prompt (mood modifier + memory context: lessons, lost events, restore history, recovered memories) and calls `POST {OLLAMA_GATEWAY}/api/chat` (Ollama-compatible; model from `GUS_MODEL`, e.g. `gpt-oss:20b`). With `GUS_TOOLS` on (default) the model's tool calls run through `gus/tools.py` (max 3 tool calls / 2 rounds per turn). Any LLM failure (timeout, non-200, bad JSON) falls back to canned lines, so `/api/chat` never 5xxes.

## The action ledger (fail-closed idempotency)

`gus/invites.py` sends each guest's invite through `soul.once(f"invite:<guest_id>:<year>")`. The ledger lives only in the store (hash field in `soul:<name>:actions`), so a checkpoint restore can never erase it. Results: `sent`, `already_done`, `needs_human`, `failed`, `skipped`, `unavailable`. The outbox is a soul document (`MockMailer` appends `{to_masked, subject, at, message_id}` to the `outbox` doc, capped at 100; real email via Resend exists but stays disabled unless all five authorization variables are set).

## Frontend

`web/` is plain ES modules + Canvas 2D (no build step, no bundler). `room.js` renders the pixel-art room; `web/scene/world.js` holds the walk graph, `web/scene/movement.js` the movement state machines (walk, sit, lie down — presentation only, moods unchanged). Rollback detection in `/api/state` triggers the VHS rewind animation. `web/index.html` has an inline loader that fetches `web/build.json` with `cache: 'no-store'` and loads every module as `<module>?v=<build id>`, so a deploy never runs the previous deploy's cached modules (`scripts/web_build.mjs` stamps the manifest).

## Deploy path

```
git archive <SHA> → tarball + DEPLOYED_SHA → sprite file push → install_on_sprite.sh
  → pip install -r requirements.txt → sprite-env services create gus
    (env: REDIS_GATEWAY, SOUL_NAME, OLLAMA_GATEWAY, GUS_MODEL, GUS_LLM_TIMEOUT, ...)
```

`scripts/sprite/deploy.sh` refuses `OLLAMA_GATEWAY` without `GUS_MODEL`; M5 adds a `GUS_HOME` pass-through for the isolated demo soul.

## Sequence: checkpoint → restore → detection

```
  user                     Sprite                        Upstash
   │ sprite checkpoint create      │                         │
   │──────────────────────────────►│                         │
   │ chat: "Marigold … walnuts"   │  record() ────────────►│ e4, e5
   │ chat: "send the invitations"  │  once("invite:…") ────►│ ledger: done
   │ sprite restore <checkpoint>   │                         │
   │──────────────────────────────►│ disk back to checkpoint │
   │                               │ boot: reconcile()       │
   │                               │ local 3 < soul 5  ─────►│
   │                               │ ◄──────── lost = [e4, e5]
   │   mood SHOOK, "I lost 2 chats and 1 note. I remember."   │
   │ chat: "send the invitations again"                       │
   │                               │ once() reads ledger ───►│ already done
   │   "already_done" — no second send                        │
```
