# Uncle Gus 🦃

**Roll back the machine, not the memory.**

Uncle Gus is a Thanksgiving planning agent on [Fly.io Sprites](https://fly.io/sprites) who treats his computer as his body and keeps his memory outside it. Restore his Sprite to an old checkpoint and he wakes up knowing exactly what you erased. He keeps the lesson, and he won't send Grandma the invite twice.

```
 DISK (body)   e1 ── e2 ── e3 ── [checkpoint] ── e4 ── e5     restore ──►  e1 ── e2 ── e3
 REDIS (soul)  e1 ── e2 ── e3 ── e4 ── e5                     (never rewinds)
                                                     => "I remember e4 and e5."
```

> GIF of the rewind moment goes here.

Built for Fly.io Hacksgiving 2026. Connectors: Ollama Cloud, Upstash Redis, Pushover, Resend.

* Project docs for humans and coding agents: [`AGENTS.md`](AGENTS.md) and [`docs/`](docs/00_INDEX.md)
* The reusable memory library: [`spritesoul`](docs/03_SPRITE_SOUL.md)

## Run it locally (M1)

No credentials or network services needed. Python 3.11+.

```bash
python3 -m venv .venv            # if ensurepip is missing: python3 -m venv --without-pip .venv
                                 #   && curl -sS https://bootstrap.pypa.io/get-pip.py | .venv/bin/python -
.venv/bin/pip install -r requirements.txt
MOCK_CONNECTORS=1 .venv/bin/uvicorn gus.main:app --host 0.0.0.0 --port 8080
```

Open <http://localhost:8080>. Gus answers with canned lines in his current mood.

**Real LLM (optional):** point Gus at any Ollama-compatible server:

```bash
OLLAMA_GATEWAY=http://localhost:11434 GUS_MODEL=llama3.2 .venv/bin/uvicorn gus.main:app --port 8080
```

On a Sprite, `OLLAMA_GATEWAY` is the Sprites gateway URL for the Ollama Cloud connector (no keys on the machine). If the LLM is down or slow, Gus falls back to canned lines.

**Make his mood change** (real machine signals, from another terminal):

```bash
scripts/argue.sh                  # pegs every core for 40s  -> HEATED (temper)
DISH_SIZE=400M scripts/feed_gus.sh  # fills ~/.gus/pantry      -> STUFFED (stomach)
scripts/burp.sh                   # empties the pantry
```

Leave him alone for 4 minutes and he gets DROWSY; say anything to wake him. Tunables (`GUS_DROWSY_AFTER`, `GUS_STOMACH_BYTES`, ...) are listed in [`docs/M1_CONTRACT.md`](docs/M1_CONTRACT.md).

UI without a backend: serve `web/` statically and open `index.html?mock=1`.

**Tests:**

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q     # backend
node --test web/tests/            # frontend logic
```

## Memory that survives rollback (M2)

Gus keeps a seq-numbered journal on his disk (`GUS_HOME/journal.jsonl`) **and** in external memory, via the
reusable [`spritesoul`](spritesoul/README.md) library. On every boot he reconciles the two: if his disk is
behind his memory, someone restored a checkpoint, and he knows exactly which events were erased. He gets
SHOOK, names what was lost, writes himself a lesson, and still remembers the erased conversations.

External memory backend:

* **Local (default, no credentials):** a JSON file next to, never inside, `GUS_HOME`
  (`~/.gus-external-memory.json`). Restoring `GUS_HOME` doesn't touch it.
* **On a Sprite:** set `REDIS_GATEWAY` to the Upstash connector's Sprites gateway URL (and `MOCK_CONNECTORS=0`).

If external memory is unreachable, Gus runs **degraded**: he keeps chatting, journals locally, says he
can't quite remember, and resyncs automatically when the store comes back.

**Reproduce a rollback locally (simulated):**

```bash
scripts/demo_local_rollback.sh       # boot, chat, checkpoint, chat, restore, reboot, reboot
```

or by hand against a running Gus:

```bash
scripts/sim_rollback.sh checkpoint   # copy GUS_HOME aside        (~ sprite checkpoint create)
#   ... chat with Gus ...
#   stop Gus
scripts/sim_rollback.sh restore      # put the old disk back       (~ sprite restore <id>)
#   start Gus: he is SHOOK and the memory panel lists what was erased
```

**On a real Fly Sprite (M3A):** follow [`docs/M3A_SPRITE_VALIDATION.md`](docs/M3A_SPRITE_VALIDATION.md) (preflight, `scripts/sprite/deploy.sh`, `scripts/sprite/validate_m3a.py`).

> **Simulated vs real.** The local demo copies a directory; it validates reconciliation logic, not Fly
> infrastructure. The real check is `sprite checkpoint create` / `sprite restore` on a Sprite with
> `REDIS_GATEWAY` pointing at Upstash (see `docs/10_SPRITES_OPS.md`), which has not been run yet.
