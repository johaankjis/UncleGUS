# 02 : Architecture

## Components

```
┌──────────────── SPRITE "uncle-gus" ───────────────────────────────────┐
│                                                                        │
│  ┌─────────────┐   every 2s    ┌─────────────┐                         │
│  │  body.py    │──────────────►│  state      │◄──── GET /api/state ────┼── 3D room
│  │  sensor     │   vitals,     │  (in memory)│                         │   (browser)
│  └─────────────┘   mood        └──────┬──────┘                         │
│         │ clock gap? => woke up       │                                │
│         ▼                             ▼                                │
│  ┌─────────────┐              ┌─────────────┐                          │
│  │ spritesoul  │◄────────────►│  brain.py   │◄──── POST /api/chat ─────┼── chat box
│  │  Soul       │  memories,   │  prompt +   │                          │
│  │  once()     │  lessons     │  LLM + tools│                          │
│  └──┬───────┬──┘              └──────┬──────┘                          │
│     │       │                        │ tool calls                      │
│     │       │                 ┌──────▼──────┐                          │
│     │       │                 │  tools.py   │ invites, dishes, notes   │
│     │       │                 └──────┬──────┘                          │
│     │       │   every side effect    │                                 │
│     │       └────── once(key) ◄──────┘                                 │
│     ▼                                                                  │
│  /home/sprite/.gus/journal.jsonl   (LOCAL, rolls back)                 │
│  /home/sprite/.gus/notes/*.md      (precious files, roll back)         │
└──────┬─────────────────────────────────────────────────────────────────┘
       │ https://api.sprites.dev/v1/gateway/<provider>/<conn>/...
       ▼
  Upstash Redis (SOUL)   Ollama Cloud (LLM)   Pushover   Resend   Exa
```

## Lifecycle: what happens when

Facts from the Sprites docs that drive this design:

* A checkpoint captures **only the filesystem**. Processes and memory are not captured.
* A restore replaces the filesystem and **restarts the environment**. Services come back like a cold boot.
* **Services do not keep a Sprite awake.** HTTP requests count as activity. A quiet service does not.
* **Warm wake** resumes the process where it left off (no restart). **Cold boot** starts services fresh.

```
 EVENT                 PROCESS SEES                 HOW GUS DETECTS IT
 ─────                 ────────────                 ──────────────────
 first ever boot       fresh start                  no local journal, no soul
 cold wake (long nap)  fresh start                  local seq == soul seq,
                                                     soul heartbeat is old
 restore (rollback)    fresh start                  local seq  <  soul seq
 body wiped / new      fresh start                  no local journal, soul exists
 warm wake (short nap) process RESUMES mid loop     wall clock jumped > 30s
                                                     between two sensor ticks
 normal operation      loop ticks every 2s          nothing
```

Every fresh start runs `Soul.reconcile()` before serving traffic. See `03_SPRITE_SOUL.md`.

## Startup sequence

```
 python process starts
        │
        ▼
 load config (env vars, gateway URLs)
        │
        ▼
 soul = Soul(name="gus")
 result = soul.reconcile()            ── classify: NEWBORN / COLD_WAKE /
        │                                ROLLED_BACK / REINCARNATED / RESYNC
        ▼
 if ROLLED_BACK:
     state.rollback = result          ── lost events listed
     brain.queue_reaction(result)     ── Gus speaks first next chat
     notify("Someone rolled me back") ── once() keyed by restore id
     soul.add_lesson(...)             ── LLM summarizes lost events
        │
        ▼
 start body sensor loop (async task)
        │
        ▼
 serve HTTP on 0.0.0.0:8080
```

## Data ownership

| Data | Lives in | Rolls back? | Why |
|---|---|---|---|
| Journal of events (seq numbered) | local file AND Redis | local yes, Redis no | The diff between them is the rollback signal |
| Action ledger (once keys) | Redis only | no | Must survive rollback to block duplicates |
| Lessons | Redis only | no | The whole point |
| Dinner plan (guests, dishes) | local file + mirrored in soul events | local yes | We want the plan to visibly roll back, then Gus restores from memory if asked |
| Notes / poems Gus writes | local files | yes | They are the "erased life" in the demo |
| Vitals history | memory only | n/a | Cheap, recomputed |

## Tech choices

* Python 3.11, FastAPI, uvicorn, httpx (async). `psutil` optional; reading `/proc` directly is fine.
* Frontend: `web/index.html` + `web/main.js`, three.js via import map from a CDN. The browser loads the CDN, not the Sprite, so egress policy does not matter for it.
* No database besides Redis. No queue. One process.

## Failure rules

* Redis unreachable at boot: run in **degraded mode**. Gus says he "can't quite remember things today," no rollback detection, and `once()` refuses real world actions (fail closed). Never send emails without the ledger.
* LLM unreachable: Gus answers from a small canned line table per mood. The 3D room still works.
* Pushover / Resend failure: log, mark the once() entry `failed`, show it in state. Do not retry silently in a loop.
