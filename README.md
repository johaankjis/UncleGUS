# Uncle Gus

**Roll back the machine, not the memory.**

Uncle Gus is a Thanksgiving planning agent that runs on a [Fly.io Sprite](https://fly.io/sprites). He treats the Sprite as his body (disk = stomach, CPU = temper) and keeps his memory **outside** the body in Upstash Redis through the reusable [`spritesoul`](spritesoul/) library. Restore his Sprite to an old checkpoint and he wakes up knowing exactly what was erased — he keeps the lessons and never repeats a real-world action (the dinner invite is sent exactly once, even across a rollback).

```
 DISK (body)   e1 ── e2 ── e3 ── [checkpoint] ── e4 ── e5     restore ──►  e1 ── e2 ── e3
 REDIS (soul)  e1 ── e2 ── e3 ── e4 ── e5                     (never rewinds)
                                                      => "I remember e4 and e5."
```

Built for Fly.io Hacksgiving 2026. Sprites connectors used: **Upstash Redis** (memory) and **Ollama Cloud** (the brain). *No screen recording is embedded here — the exact recording procedure is in [`docs/DEMO_RECORDING_RUNBOOK.md`](docs/DEMO_RECORDING_RUNBOOK.md).*

## Architecture

```
        browser (canvas room, chat, memory & planning books)
            │  GET /api/state, POST /api/chat, /api/plan*, /api/invites/send, /api/actions
┌───────────▼──────────────── SPRITE ────────────────────────┐
│  FastAPI app (gus.main)                                    │
│   body.py     vitals (CPU/disk/pantry) -> mood             │
│   brain.py    Ollama chat API call + tool loop             │
│   tools.py    add_guest / assign_dish / remove_guest /     │
│               show_plan / send_invites                     │
│   memory.py   spritesoul adapter  ──► Upstash via gateway  │
│   invites.py  every side effect through soul.once()        │
│   journal     /home/sprite/.gus/journal.jsonl (rolls back) │
└────────────────────────┬───────────────────────────────────┘
                         │ Sprites gateway (keys live here, never on the Sprite)
              ┌──────────┴──────────┐
              ▼                     ▼
       Upstash Redis          Ollama Cloud
       (the SOUL, never       (the brain, gpt-oss:20b
        rolls back)            via GUS_MODEL)
```

* Memory that survives rollback: [`spritesoul/`](spritesoul/) — library docs in [`docs/03_SPRITE_SOUL.md`](docs/03_SPRITE_SOUL.md).
* Full system: [`docs/02_ARCHITECTURE.md`](docs/02_ARCHITECTURE.md).

## Quick start (local, no credentials)

Python 3.11+:

```bash
python3 -m venv .venv               # if ensurepip is missing (Debian/Ubuntu): sudo apt install python3-venv
.venv/bin/pip install -r requirements.txt
MOCK_CONNECTORS=1 .venv/bin/uvicorn gus.main:app --host 0.0.0.0 --port 8080
```

Open <http://localhost:8080>. Gus answers with canned lines in his current mood; memory runs on a local JSON file outside `GUS_HOME`, so the rollback demo also works offline (`scripts/demo_local_rollback.sh`). Point `OLLAMA_GATEWAY` at any Ollama-compatible server to get the LLM brain (see [`docs/REPRODUCE.md`](docs/REPRODUCE.md) for the full command list).

## Real-infrastructure demo

Follow [`docs/REPRODUCE.md`](docs/REPRODUCE.md): preflight the Upstash and Ollama connectors, deploy one exact commit with `scripts/sprite/deploy.sh`, then run the demo script against the real Sprite — `scripts/sprite/demo_m5.py` walks the full story: checkpoint → chat → real `sprite restore` → rollback detection → duplicate-invite prevention (D1–D12 proofs).

## SpriteSoul as a library

```python
from spritesoul import FakeRedis, Soul

soul = Soul("my-agent", "/home/sprite/.my-agent", FakeRedis())
result = soul.reconcile()          # NEWBORN / COLD_WAKE / ROLLED_BACK / RESYNC / REINCARNATED / DEGRADED
if result.kind == "ROLLED_BACK":
    print("lost:", [e.kind for e in result.lost_events])
with soul.once("invite:guest:2026") as act:
    if act.should_run:
        send_email(...)
        act.done({"message_id": "..."})   # ledger in the store: never sends twice
```

See [`docs/03_SPRITE_SOUL.md`](docs/03_SPRITE_SOUL.md) for the full API.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt   # pytest + pytest-asyncio
.venv/bin/python -m pytest -q          # backend (spritesoul + gus)
node --test web/tests/                 # frontend logic
node scripts/web_build.mjs --check     # web/build.json freshness
```

## Repo map

| Path | What it is |
|---|---|
| `spritesoul/` | The reusable memory library (pure Python, no Gus code) |
| `gus/` | FastAPI app: body sensor, brain, tools, invites, memory adapter |
| `web/` | Canvas 2D pixel-art room + books UI (plain ES modules, no build) |
| `scripts/sprite/` | deploy, preflights, rehearsal, validation & demo scripts |
| `docs/` | Contracts, runbooks, evidence |

## What is real vs. mocked

| Component | Status |
|---|---|
| Sprite checkpoint/restore, Upstash memory, rollback detection | **Real** (live Fly Sprite, real Upstash via the Sprites gateway) |
| LLM brain | **Real** Ollama Cloud connector (canned fallback when down) |
| Email | **Mock** (`MockMailer` writes a "mock outbox" document in the soul; the Resend path exists but is disabled unless all five `GUS_EMAIL_*`/`RESEND_*` variables are set deliberately) |
| Pushover / Exa | **Not implemented** (named in the early design docs; no code ships) |

## License

MIT. See [`LICENSE`](LICENSE).
