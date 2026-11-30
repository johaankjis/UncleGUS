<div align="center">

# 🦃 Uncle Gus

### Roll back the machine, not the memory.

**The machine can forget. The agent doesn't have to.**

[![Fly.io Sprites](https://img.shields.io/badge/Fly.io-Sprites-8b5cf6?logo=flydotio&logoColor=white)](https://fly.io/sprites)
[![Upstash Redis](https://img.shields.io/badge/Upstash-Redis-00e9a3?logo=upstash&logoColor=white)](https://upstash.com)
[![Ollama Cloud](https://img.shields.io/badge/Ollama_Cloud-gpt--oss%3A20b-black?logo=ollama&logoColor=white)](https://ollama.com)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776ab?logo=python&logoColor=white)](https://www.python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Vanilla JS](https://img.shields.io/badge/Canvas_2D-vanilla_JS-f7df1e?logo=javascript&logoColor=black)](web/)
[![Hacksgiving 2026](https://img.shields.io/badge/Fly.io-Hacksgiving_2026-c2410c)](#-hacksgiving-submission)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

<img src="docs/images/hero-room.jpg" alt="Uncle Gus's pixel-art Thanksgiving dining room: Grandma June and Aunt Lisa at the table, Cousin Ray by the TV, Gus in his chair, and a status bar reading 'rolled back · memory intact'" width="100%">

</div>

## In 30 seconds

Uncle Gus is a Thanksgiving-planning AI agent who lives on a **[Fly.io Sprite](https://fly.io/sprites)**. The Sprite is his *body*. His *memory* lives **outside** it, in Upstash Redis.

**Restore the Sprite to an old checkpoint** and the disk forgets the last hour. Gus doesn't:
* he wakes up knowing he was **rolled back**;
* he lists **exactly what was erased** and still recalls it;
* he **refuses to send the dinner invitations a second time**, because the action ledger survived the rewind.

The memory layer is a small reusable Python library, [`spritesoul`](spritesoul/), that any agent on a Sprite can use.

## 🎬 Demo video

<a href="https://youtu.be/XksJAykiFkk"><img src="docs/images/demo-video-thumbnail.jpg" alt="Watch the Uncle Gus demo on YouTube (2:38)" width="100%"></a>

**[▶ Watch on YouTube: Uncle Gus — Roll Back the Machine, Not the Memory](https://youtu.be/XksJAykiFkk)** (2 min 38 s)

The video was recorded on real infrastructure: a Fly Sprite, a real checkpoint and `sprite restore`, Upstash and Ollama Cloud. Email delivery is the one mocked service (see [Real vs. simulated](#-real-vs-simulated)).

## Why this exists

Sprite checkpoints are an *undo button* for agents. But undo gives an agent amnesia:
* it forgets what you told it;
* it repeats the mistake it just learned from;
* worst of all, it can **perform a real-world action twice**: send the same email or charge the same card.

Uncle Gus is a playful proof that you can roll back the machine **without** rolling back the agent.

```
 DISK (body)   e1 ── e2 ── e3 ── [checkpoint] ── e4 ── e5     restore ──►  e1 ── e2 ── e3
 REDIS (soul)  e1 ── e2 ── e3 ── e4 ── e5                     (never rewinds)
                                                      => "I remember e4 and e5."
```

## ✨ Features

| | |
|---|---|
| **Rollback detection** | On every boot, [`Soul.reconcile()`](spritesoul/soul.py) compares the local journal with external memory. The result is `NEWBORN`, `COLD_WAKE`, `ROLLED_BACK`, `RESYNC`, `REINCARNATED` or `DEGRADED`. |
| **Recovered memory** | Events erased from the disk are still in Upstash. Gus names them and answers questions about them. |
| **Durable invitation ledger** | Every real-world side effect goes through `soul.once(key)`, so an invitation is claimed exactly once, even across a restore. |
| **A body with moods** | CPU load, disk use, idle time and wake-ups drive six moods: `CONTENT`, `STUFFED`, `HEATED`, `DROWSY`, `GROGGY` and `SHOOK` (right after a rollback). |
| **LLM brain with tools** | `gpt-oss:20b` on Ollama Cloud calls `add_guest`, `assign_dish`, `remove_guest`, `show_plan` and `send_invites`. He never claims an action without a tool result. |
| **A living pixel-art room** | A Canvas 2D scene: characters walk, sit and lie on the sofa, with a VHS **rewind** effect on rollback, an RPG-style dialogue box, and story-book panels for chat, memory, body, clock and plan. |
| **Ambient family** | Grandma June, Aunt Lisa and Cousin Ray react to state changes with **scripted** lines. |

## 📸 Screenshots

These are genuine screenshots of the deployed app on the private demo Sprite, taken read-only after the recorded demo takes. Nothing is mocked up.

| | |
|---|---|
| <img src="docs/images/rollback-rewind.jpg" alt="VHS rewind overlay over the room with the caption 'REWIND — restoring checkpoint'"><br>**Gus detects a rollback.** The page loads after a real `sprite restore`, and the VHS rewind plays because `/api/state` reports `ROLLED_BACK`. | <img src="docs/images/dialogue-box.jpg" alt="RPG-style dialogue box with Gus's portrait, his latest reply about invitations, suggested questions and a text input"><br>**Game-style dialogue.** Click Gus to talk. The suggested questions follow his mood, the plan and the rollback state. |
| <img src="docs/images/dinner-plan.jpg" alt="The Dinner Plan book: four guests with dishes, each marked SENT with a timestamp, under a 'Mock mail — nothing really sent' badge"><br>**Dinner plan and invitation status.** Each guest's invitation shows the time it was *first* sent. The badge is honest: mail is mocked. | <img src="docs/images/recovered-history.jpg" alt="The Table Talk chat book: struck-through messages marked 'lost in the rewind' and 'recovered after rewind', followed by Gus correctly recalling the oat-milk fact"><br>**Recovered conversation.** Turns erased from the disk are flagged *lost in the rewind · recovered after rewind*, and Gus still recalls them. |
| <img src="docs/images/memory-notebook.jpg" alt="Gus's Notebook: memory backend Upstash Redis (external), boot 'Rolled back', and a Rollback History listing each rewind and the erased events"><br>**Memory notebook.** External memory, the boot kind, and a rollback history of every restore and what it erased. | <img src="docs/images/family-dialogue.jpg" alt="Grandma June's speech bubble above the table: 'Wait… didn't we just do this part?'"><br>**Family dialogue.** After a rewind, Grandma June gets a scripted line. Family lines are client-side only and never sent to the model. |

## 🏗 Architecture

```mermaid
flowchart LR
    subgraph Browser["Browser: Canvas 2D room (vanilla ES modules)"]
        UI["Room scene, dialogue box,<br/>books, VHS rewind,<br/>scripted family lines"]
    end

    subgraph Sprite["Fly.io Sprite: Gus's BODY (checkpoint / restore)"]
        API["FastAPI · gus.main"]
        Body["body.py<br/>CPU / disk / uptime → mood"]
        Brain["brain.py<br/>prompt + tool loop"]
        Tools["tools.py · invites.py<br/>add_guest, assign_dish,<br/>send_invites …"]
        Soul["spritesoul<br/>reconcile · record · once()"]
        Journal[("Local journal<br/>journal.jsonl<br/>rolls back with the disk")]
        API --> Body
        API --> Brain
        Brain --> Tools
        Tools --> Soul
        Soul -- "1. write locally first" --> Journal
    end

    GW{{"Sprites connector gateway<br/>(API keys live here,<br/>never on the Sprite)"}}
    Redis[("Upstash Redis<br/>Gus's SOUL<br/>events · lessons · action ledger<br/>never rolls back")]
    Ollama["Ollama Cloud<br/>gpt-oss:20b"]
    Mail["MockMailer<br/>mock outbox (no real email)"]

    UI -- "GET /api/state · POST /api/chat" --> API
    Soul -- "2. then write to the soul" --> GW
    Brain --> GW
    GW --> Redis
    GW --> Ollama
    Tools -. "inside soul.once()" .-> Mail
```

More detail: [`docs/02_ARCHITECTURE.md`](docs/02_ARCHITECTURE.md) (system) and [`docs/03_SPRITE_SOUL.md`](docs/03_SPRITE_SOUL.md) (the library).

## 🧠 How persistent memory and rollback detection work

1. **Write locally first, then externally.** Every event (a chat turn, a plan change, an action) is appended to the local journal on the Sprite's disk first. Then the same event, with its sequence number, goes to Upstash Redis.
2. **The disk rolls back; the soul does not.** A `sprite restore` resets the whole disk, including the journal. Upstash is outside the machine and keeps every event.
3. **Reconcile on boot.** `Soul.reconcile()` compares the last local sequence number with the external one:
   * equal: a normal `COLD_WAKE`;
   * the soul is **ahead** of the disk: `ROLLED_BACK`, and the missing events are the ones the restore erased.

   It also recognises a brand-new body (`NEWBORN`/`REINCARNATED`), a local journal that is ahead (`RESYNC`), and a memory that is unreachable (`DEGRADED`).
4. **Recover and remember.** The erased events are reported once per restore. They are returned to the UI as *lost · recovered* history and fed into the prompt as **RECOVERED MEMORIES**, so Gus can answer "What did I tell you about Bartholomew?" after the disk has forgotten.

## 📬 The durable invitation ledger

Rollback detection protects memory; the ledger protects **the outside world**.

```python
with soul.once("invite:bartholomew-finch:2026") as act:
    if act.should_run:                 # write-once claim in Upstash (atomic)
        mailer.send(...)               # the side effect happens at most once
        act.done({"message_id": ...})  # status=done, done_at, attempt=1
    # otherwise: already_done, so Gus says "already sent earlier — no second mail"
```

* **The claim lives in Upstash, not on the disk**, so restoring the disk cannot "un-send" an invitation. It is write-once and atomic: `HSETNX` on Redis, or a `SET … NX` content-hash claim through the Sprites connector gateway, which does not allow `HSETNX`.
* **`once()` fails closed.** If external memory is unreachable, the action does not run.
* The second `send_invites` after a restore returns `already_done`, with the *original* `done_at`, `attempt` still 1, and no new outbox entry.

## 🔬 The verified checkpoint-and-restore experiment

`scripts/sprite/demo_m5.py` ran the whole story against the real Sprite `uncle-gus-m3a` and checked every step against **state**, not model wording. All twelve proofs passed; the full report, with every model reply and tool call verbatim, is [`docs/evidence/m5-uncle-gus-m3a-20261129T225849Z.md`](docs/evidence/m5-uncle-gus-m3a-20261129T225849Z.md).

| Step | What happened (real infrastructure) | Result |
|---|---|---|
| D2 | The LLM adds the fictional guest *Marigold Pemberton* via an `add_guest` tool call | PASS |
| D3 | `sprite checkpoint create`: checkpoint `v26` | PASS |
| D4–D5 | "Remember: Marigold is allergic to walnuts"; then `send_invites` → `sent`, `delivery: mock` | PASS |
| D6 | The ledger shows `invite:marigold-pemberton:2026` with `status done`, `attempt 1`, and one outbox entry | PASS |
| D7 | `sprite restore v26`: the 3 post-checkpoint events are erased from the disk; the 2 checkpoint events are kept | PASS |
| D8 | `boot = ROLLED_BACK`, `mood = SHOOK`, lost seqs `[3, 4, 5]` | PASS |
| D9 | The erased events are still in Upstash; Gus recalls the walnut allergy | PASS |
| D10–D11 | The second send returns `already_done`; `done_at` is unchanged, `attempt` is 1, and there is 1 outbox entry | PASS |
| D12 | A plain service restart is a clean `COLD_WAKE` with no duplicate rollback report | PASS |

Earlier Sprite validation runs are kept in [`docs/evidence/`](docs/evidence/). The demo video repeats the same story live, with a different fictional guest.

## ✅ Real vs. simulated

| Real | Simulated |
|---|---|
| **Fly.io Sprite** infrastructure: Gus runs as a service on a private Sprite | **Email delivery**: `MockMailer` writes to a *mock outbox* document in external memory. **No real emails are delivered.** The guests are fictional `@example.com` addresses. |
| **Fly.io checkpoints and restores**: real `sprite checkpoint create` / `sprite restore` | **Ambient family dialogue**: Grandma June, Aunt Lisa and Cousin Ray are **scripted, client-side** characters. They are not LLM-driven and not separately deployed agents, and their lines never reach the model or memory. |
| **Ollama Cloud** inference and tool calling (`gpt-oss:20b`) through the Sprites connector gateway | |
| **Upstash Redis** persistent memory through the Sprites connector gateway | |
| **The durable action ledger** (`soul.once()`, atomic claims in Upstash) | |

When the LLM is unreachable, Gus falls back to canned in-character lines. The local quick start uses those lines plus a local file store instead of Upstash, and the chat book labels each reply `LLM` or `Canned`. The Pushover and Exa connectors from the early design docs were **not implemented**.

## 🧰 Technology stack

| Layer | Technology |
|---|---|
| Body (compute) | Fly.io Sprites: a persistent VM with checkpoint/restore; Gus runs as a Sprite service |
| Soul (memory) | Upstash Redis REST through the Sprites connector gateway (path wire, one command per request) |
| Brain | Ollama Cloud `gpt-oss:20b` with native tool calling, through the Sprites connector gateway |
| Backend | Python 3.11+, FastAPI, Uvicorn, httpx |
| Memory library | [`spritesoul`](spritesoul/): pure Python, no Gus code, with fake/REST/gateway stores |
| Frontend | Vanilla ES modules and Canvas 2D pixel art; no framework and no bundler (`web/build.json` versions the modules) |
| Tests | pytest + pytest-asyncio, and `node --test` |

## 🚀 Run it locally (no credentials)

Requires Python 3.11+ (and Node 18+ for the frontend tests).

```bash
python3 -m venv .venv               # Debian/Ubuntu without ensurepip: sudo apt install python3-venv
.venv/bin/pip install -r requirements.txt
MOCK_CONNECTORS=1 .venv/bin/uvicorn gus.main:app --host 0.0.0.0 --port 8080
```

Open <http://localhost:8080>. Offline, Gus answers with canned lines, and memory uses a local file **outside** `GUS_HOME`. That means the rollback story also works without a Sprite:

```bash
scripts/demo_local_rollback.sh      # boot → chat → checkpoint → chat → restore → Gus is SHOOK and names what was erased
```

To try the UI with everything mocked client-side, use `http://localhost:8080/?mock=1`: keys `1`–`6` switch moods and `r` triggers a rewind.

## ☁️ Deploy to a Fly.io Sprite

The full command list is in [`docs/REPRODUCE.md`](docs/REPRODUCE.md). In short:

1. Create a Sprite and grant it the **Upstash Redis** and **Ollama Cloud** connectors.
2. Run the preflights in `scripts/sprite/` against the connector gateway URLs. The gateway URLs come from environment variables; API keys are never stored on the Sprite.
3. Deploy one exact commit:
   ```bash
   SPRITE=<sprite-name> SOUL_NAME=<soul> \
   REDIS_GATEWAY=<upstash-gateway-url> OLLAMA_GATEWAY=<ollama-gateway-url> GUS_MODEL=gpt-oss:20b \
   scripts/sprite/deploy.sh <commit-sha>
   ```
4. Keep the Sprite private and open it through `sprite proxy -s <sprite-name> 8080:8080`.
5. Run the end-to-end proof: `scripts/sprite/demo_m5.py --help`, or the read-only plan without `--yes-real-restore`.

To record your own demo, follow [`docs/DEMO_RECORDING_RUNBOOK.md`](docs/DEMO_RECORDING_RUNBOOK.md).

## 🧪 Tests

```bash
.venv/bin/pip install -r requirements-dev.txt   # pytest + pytest-asyncio
.venv/bin/python -m pytest -q                   # backend: spritesoul, gus, scripts, repo hygiene
node --test web/tests/                          # frontend logic: scene, movement, dialogue, loader…
node scripts/web_build.mjs --check              # web/build.json module versions are current
```

At the release commit: **443 Python tests** and **230 frontend tests** pass. `tests/test_repo_hygiene.py` scans every tracked file for credentials, gateway IDs and private identifiers.

## 📚 Use `spritesoul` in your own agent

```python
from spritesoul import FakeRedis, Soul

soul = Soul("my-agent", "/home/sprite/.my-agent", FakeRedis())   # use the Upstash store in production
result = soul.reconcile()        # NEWBORN / COLD_WAKE / ROLLED_BACK / RESYNC / REINCARNATED / DEGRADED
if result.kind == "ROLLED_BACK":
    print("lost:", [e.kind for e in result.lost_events])
with soul.once("invite:guest:2026") as act:
    if act.should_run:
        send_email(...)
        act.done({"message_id": "..."})   # the ledger lives in the store: never sends twice
```

The API, store key layout and failure semantics are in [`docs/03_SPRITE_SOUL.md`](docs/03_SPRITE_SOUL.md).

## 🗺 Repository map

| Path | What it is |
|---|---|
| [`spritesoul/`](spritesoul/) | The reusable memory library (pure Python, no Gus code) |
| [`gus/`](gus/) | The FastAPI app: body sensor, brain, tools, plan, invites, mailer, memory adapter |
| [`web/`](web/) | The pixel-art room, dialogue box, family scheduler and books (plain ES modules) |
| [`scripts/sprite/`](scripts/sprite/) | Deploy, preflights, offline rehearsal, validation and demo scripts |
| [`scripts/art/`](scripts/art/) | Deterministic sprite-sheet extraction from the source art |
| [`docs/`](docs/) | Architecture, milestone contracts, runbooks, [evidence](docs/evidence/) and [images](docs/images/) |

## 🏆 Hacksgiving submission

| | |
|---|---|
| **Event** | Fly.io Hacksgiving 2026 |
| **Project** | Uncle Gus — Roll Back the Machine, Not the Memory |
| **Demo video** | <https://youtu.be/XksJAykiFkk> |
| **Repository** | <https://github.com/johaankjis/UncleGUS> |
| **Fly.io products used** | Sprites (service, checkpoint, restore, connector gateway) |
| **Connectors** | Upstash Redis (memory) and Ollama Cloud (brain) |
| **Description** | Uncle Gus is a Thanksgiving planning agent on a Fly.io Sprite. He treats the machine as his body and keeps his memory outside it in Upstash Redis. When you restore a checkpoint, he knows exactly what was erased, still remembers it, and never repeats a real-world action such as sending the invitations twice. The memory layer ships as `spritesoul`, a small library any Sprite agent can use. |

The live demo Sprite is private (Sprites authentication). Judges can run everything locally with the quick start above, or deploy to their own Sprite.

## 🛣 Roadmap

* Publish `spritesoul` as a standalone package, and add a JavaScript port.
* Generate a "lesson" automatically from the commands that ran just before a restore.
* Real email delivery behind the same `once()` ledger: the Resend path exists but stays disabled.
* The family as real agents, each on its own Sprite with its own soul. Today they are scripted.

## 🙏 Credits and attribution

* **Infrastructure:** [Fly.io Sprites](https://fly.io/sprites), [Upstash Redis](https://upstash.com), [Ollama Cloud](https://ollama.com) (model `gpt-oss:20b`).
* **Python dependencies:** [FastAPI](https://fastapi.tiangolo.com) (MIT), [Uvicorn](https://github.com/encode/uvicorn) (BSD-3-Clause), [HTTPX](https://www.python-httpx.org) (BSD-3-Clause), [pytest](https://pytest.org) and [pytest-asyncio](https://github.com/pytest-dev/pytest-asyncio) (MIT; development only).
* **Frontend:** no third-party runtime dependencies.
* **Art:** the pixel-art source images in [`web/assets/source/`](web/assets/source/) were supplied by the project author. Sprite sheets are cut from them deterministically by [`scripts/art/`](scripts/art/); see [`docs/M4C_ASSETS.md`](docs/M4C_ASSETS.md).

## License

[MIT](LICENSE) © 2026 the Uncle Gus contributors.
