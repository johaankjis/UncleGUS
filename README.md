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
