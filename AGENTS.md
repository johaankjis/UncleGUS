# AGENTS.md : Uncle Gus

Read this first. It is the entry point for any coding agent (Claude Code, Codex, Cursor, Gemini CLI) working in this repo.

```
        _______________________________________
       /  "You can roll back the computer.     \
       |   You can't roll back Uncle Gus."     |
       \_______________________________________/
                 \
                  \     .-"""-.
                       /  o o  \      <- Uncle Gus
                       |   ^   |         lives on a Fly.io Sprite
                       |  \_/  |         remembers everything
                        \_____/
                     ___/|   |\___
                    |  _______   |
         ~~~~~~~~~~ | |TURKEY | | ~~~~~~~~~~
                    |_|_______|_|
```

## What we are building (one paragraph)

Uncle Gus is a personal Thanksgiving planning agent that runs on a Fly.io Sprite. He treats the Sprite as his body (disk = stomach, CPU = temper, idle pause = food coma) and keeps his memory outside the body in Upstash Redis. When someone restores his Sprite to an old checkpoint, the disk goes back in time but his memory does not, so he notices what was erased, keeps the lessons, and refuses to repeat real world actions he already did (like sending the dinner invites twice). The core memory code ships as a small reusable library called **spritesoul**. An animated 2.5D pixel-art Thanksgiving room on the Sprite's public URL shows all of it.

Tagline: **Roll back the machine, not the memory.**

## Hackathon constraints (hard)

* Event: Fly.io Hacksgiving. Deadline: **Sunday Nov 29, 2026, 11:59 PM PST** (2:59 AM ET Monday).
* Must run on a Sprite. Must use at least one Sprites connector. Shipped: Ollama Cloud and Upstash Redis. Email is mock (`MockMailer`; the Resend path is disabled by default). Pushover and Exa were planned and are not implemented.
* Submission needs: code link, demo video, one or two sentence description. See `docs/11_DEMO_AND_SUBMISSION.md`.

## Doc map

| File | Read it when |
|---|---|
| `docs/00_INDEX.md` | You want the big picture map of all docs |
| `docs/01_PRODUCT.md` | You need the why, the pitch, the judging angle |
| `docs/02_ARCHITECTURE.md` | You are touching more than one component |
| `docs/03_SPRITE_SOUL.md` | You touch memory, rollback detection, or idempotent actions |
| `docs/04_BODY_SENSOR.md` | You touch vitals, moods, thresholds, sleep detection |
| `docs/05_GUS_BRAIN.md` | You touch prompts, persona, tools, the LLM call |
| `docs/06_CONNECTORS.md` | You call any external API |
| `docs/07_STATE_API.md` | You touch the HTTP API or the frontend contract |
| `docs/08_SCENE_3D.md` | You touch the 2.5D pixel-art Thanksgiving room |
| `docs/09_FAMILY.md` | Stretch: other relative agents on other Sprites |
| `docs/10_SPRITES_OPS.md` | You deploy, checkpoint, restore, or run demo controls |
| `docs/11_DEMO_AND_SUBMISSION.md` | You prep the video or submit |
| `docs/12_ROADMAP.md` | You need to know what to build next |

## Priority order (do not reorder)

```
 [1] Gus core: sensor + brain + chat page      <- if only this works, we still submit
          |
 [2] spritesoul: memory + rollback detection   <- the actual invention, the demo climax
          |
 [3] idempotent actions (invites never twice)  <- the "oh that's useful" moment
          |
 [4] 2.5D pixel-art Thanksgiving room          <- what makes the video memorable
          |
 [5] Pushover + thankful note + polish
          |
 [6] STRETCH: family agents on other Sprites
```

Never start a lower number before the higher one works end to end.

## Repo layout (target)

```
uncle-gus/
├── AGENTS.md              <- you are here
├── CLAUDE.md              <- points here
├── README.md              <- human facing, judges read this
├── spritesoul/            <- reusable library (pure Python, no FastAPI)
│   ├── __init__.py
│   ├── soul.py            <- Soul class: journal, reconcile, lessons
│   ├── actions.py         <- once() idempotent action guard
│   └── redis_rest.py      <- tiny Upstash REST client over the gateway
├── gus/
│   ├── main.py            <- FastAPI app, serves API + static frontend
│   ├── body.py            <- vitals sensor + mood rules
│   ├── brain.py           <- prompt building + Ollama Cloud call + tools
│   ├── tools.py           <- dinner planning tools (invites, dishes, notes)
│   ├── notify.py          <- Pushover
│   ├── mailer.py          <- Resend
│   └── config.py          <- env vars, thresholds
├── web/
│   ├── index.html         <- 2.5D room stage + vitals & chat panels
│   ├── main.js            <- state polling + room/UI orchestration
│   ├── room.js            <- 2.5D Canvas pixel-art room renderer + VHS rewind
│   └── assets/sprites/    <- optimized PNG sprite sheets + atlas.json
├── scripts/
│   ├── art/extract_frames.py <- offline sprite extraction from source JPEGs
│   ├── feed_gus.sh        <- fill the stomach (disk)
│   ├── argue.sh           <- spike CPU
│   └── demo_rollback.sh   <- checkpoint, act, restore
└── docs/
```

## Rules for agents

1. **Python 3.11+, FastAPI, httpx.** No heavy frameworks. Frontend is plain HTML + ES modules + Canvas 2D pixel-art sprite sheets (`web/room.js` + `web/assets/sprites/`). No build step, no bundler, no CDN runtime deps.
2. **One HTTP service on the Sprite**, port 8080 (the Sprite URL default). It serves both `/api/*` and the static `web/` folder.
3. **Never put API keys in code or on the Sprite.** All external calls go through Sprites gateway URLs from env vars. See `docs/06_CONNECTORS.md`.
4. **Every real world side effect goes through `spritesoul.once()`.** Emails, notifications that matter, anything the outside world remembers. No exceptions.
5. **Write local first, then soul.** See the ordering rule in `docs/03_SPRITE_SOUL.md`. Getting this backwards creates false rollback alarms.
6. **Keep Gus family friendly.** Dramatic and grudge holding, never actually mean, never crude.
7. **Keep `spritesoul` free of Gus specific code.** It must be usable by any agent on any Sprite. Gus imports it, never the reverse.
8. **Demo first.** If a choice makes the 90 second video better and costs little, take it. If it adds a day, cut it.
9. **When a fact about Sprites is marked VERIFY in these docs, check the live docs before relying on it** (`https://docs.fly.io/sprites`, index at `https://docs.fly.io/llms.txt`).
10. **After any change under `web/` (code, CSS, sprites), run `node scripts/web_build.mjs` and commit `web/build.json`.** The page loads every module, stylesheet and sprite as `<url>?v=<build id>` so a deploy never runs the previous deploy's cached files. `node --test web/tests/` fails while the stamp is stale. Keep the inline loader in `web/index.html` stable.

## Commands (once code exists)

```bash
# local dev (outside a Sprite, connectors will not work; use MOCK_CONNECTORS=1)
MOCK_CONNECTORS=1 uvicorn gus.main:app --reload --port 8080

# on the Sprite: register as a service so it survives restore and cold wake
sprite-env services create gus --cmd python3 \
  --args "-m,uvicorn,gus.main:app,--host,0.0.0.0,--port,8080" \
  --dir /home/sprite/uncle-gus --http-port 8080
```

## Definition of done for the hackathon

* [ ] Chat with Gus at the public Sprite URL; his tone changes with disk and CPU
* [ ] Checkpoint, have Gus write a note and send invites, restore: Gus detects the rollback, names what was lost, and refuses to resend invites
* [ ] Lessons survive rollback and show up in his replies
* [ ] 2.5D pixel-art room reflects all states including the VHS rewind effect
* [ ] Pushover buzzes on wake from food coma and on rollback detection
* [ ] `spritesoul` has a README and works when imported by a second tiny agent
* [ ] Video recorded, posted on X tagging @flydotio, form submitted
