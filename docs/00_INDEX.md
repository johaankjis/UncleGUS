# 00 : Index and big picture

> **Design vs shipped:** the picture below is the original design. What ships is described in [`02_ARCHITECTURE.md`](02_ARCHITECTURE.md) and the [`README`](../README.md): Upstash Redis and Ollama Cloud are the connectors in use, email is mock-only, Pushover/Exa are not implemented, and the demo Sprite's `*.sprites.app` URL requires Sprites authentication (`Auth: sprite`, not public): the demo video uses only a local `sprite proxy`, never the public URL. Docs 04, 06, 09, 10, 11 and 12 are planning documents.

## The whole thing on one screen

```
                         THE INTERNET
                              │
              https://<gus>.sprites.app  (public URL, port 8080)
                              │
┌─────────────────────────────┼──────────────────────────────────┐
│  SPRITE  "uncle-gus"        │            = Gus's BODY          │
│                             ▼                                  │
│   ┌──────────────────────────────────────────────┐             │
│   │  FastAPI service  (gus.main)                  │             │
│   │                                               │             │
│   │   body.py ──► vitals ──► mood                 │             │
│   │      │                     │                  │             │
│   │      ▼                     ▼                  │             │
│   │   brain.py ◄── chat ── /api/chat ◄── 3D room  │             │
│   │      │                                        │             │
│   │      ▼                                        │             │
│   │   tools.py ──► spritesoul.once(...) ──┐       │             │
│   │                                       │       │             │
│   │   local journal  /home/sprite/.gus/   │       │             │
│   │   (rolls back with checkpoints)       │       │             │
│   └───────────────────────────────────────┼───────┘             │
│                                           │                     │
└───────────────────────────────────────────┼─────────────────────┘
                                            │ Sprites gateway
                                            │ (keys injected here,
                                            │  never on the Sprite)
            ┌───────────────┬───────────────┼───────────────┬──────────────┐
            ▼               ▼               ▼               ▼              ▼
      Ollama Cloud    Upstash Redis     Pushover         Resend          Exa
       (the brain)     (the SOUL)     (phone buzz)    (invites)     (stretch:
                     never rolls back                               Grandma)
```

## The key insight, drawn

```
 time ─────────────────────────────────────────────────────────►

 DISK (body)    e1 ── e2 ── e3 ── [checkpoint] ── e4 ── e5 ──┐
                                        ▲                     │ restore
                                        └─────────────────────┘
                after restore:  e1 ── e2 ── e3          (e4, e5 gone)

 REDIS (soul)   e1 ── e2 ── e3 ── e4 ── e5     (never rewinds)

 reconcile:     soul has e4, e5 that disk does not
                => "I was rolled back. I lost: e4, e5."
                => if e5 was "sent invites": do NOT send again
```

## Reading order for a brand new agent

1. `../AGENTS.md`
2. `01_PRODUCT.md` (5 minutes, so you know what matters)
3. `02_ARCHITECTURE.md`
4. The component doc for your task
5. `12_ROADMAP.md` to pick the next unchecked item

## Release documentation (M5)

* [`REPRODUCE.md`](REPRODUCE.md) — exact commands: local run, tests, offline rehearsal, real Sprite deploy, demo
* [`DEMO_RECORDING_RUNBOOK.md`](DEMO_RECORDING_RUNBOOK.md) — shot list for the screen recording
* [`M5_CONTRACT.md`](M5_CONTRACT.md) — the frozen M5 contract (demo soul isolation, `demo_m5.py` proofs D1–D12)

## Submission (M7)

* [`README`](../README.md): the judge-facing overview, with the demo video (<https://youtu.be/XksJAykiFkk>), screenshots, architecture, and real vs. simulated
* [`images/`](images/): README screenshots, captured read-only from the deployed app on the private demo Sprite
* [`evidence/`](evidence/): the verified Sprite validation (M3A) and checkpoint/restore demo (M5) reports
