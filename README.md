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
