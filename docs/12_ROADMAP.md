# 12 : Roadmap (Saturday Nov 28 to Sunday Nov 29)

Time left at writing: about 40 hours to the deadline. Check boxes as you go so any agent can pick up the next item.

```
 SAT  11am ──────── 3pm ──────── 7pm ──────── 11pm
      [ P0 setup ][ P1 core     ][ P2 soul      ]
 SUN  9am ───────── 1pm ──────── 5pm ──────── 9pm ── 2:59am (deadline)
      [ P3 3D room    ][ P4 polish ][ P5 video+submit ]  buffer
```

## P0 : Setup (about 1 hour)

* [ ] Fly account, `sprite` CLI installed and logged in
* [ ] Sprite `uncle-gus` created
* [ ] Upstash Redis DB created
* [ ] Connectors: Ollama Cloud, Upstash Redis, Pushover, Resend, granted to prefix `uncle-`
* [ ] From inside the Sprite: `curl https://api.sprites.dev/v1/gateway/list` shows them
* [ ] One test call per connector returns 200
* [ ] GitHub repo created, these docs committed

## P1 : Gus core (about 3 hours)

* [ ] `gus/config.py` env loading, MOCK_CONNECTORS
* [ ] `gus/body.py` sensor loop, moods with hysteresis, tick gap wake detection
* [ ] `gus/brain.py` prompt builder, Ollama call, canned fallbacks
* [ ] `gus/main.py` FastAPI: `/api/state`, `/api/chat`, static `web/`
* [ ] Plain `web/index.html` chat + raw state JSON (no 3D yet)
* [ ] Running as a Sprite service on 8080, URL public
* [ ] **Checkpoint:** tone changes after `feed_gus.sh` and `argue.sh`

## P2 : spritesoul + rollback + once (about 4 hours)

* [ ] `spritesoul/redis_rest.py` (command + pipeline)
* [ ] `Soul.record` with local first ordering
* [ ] `Soul.reconcile` table from `03_SPRITE_SOUL.md`, including fork check
* [ ] `once()` with HSETNX, statuses, fail closed
* [ ] lessons: add, list, LLM summary of lost events
* [ ] offline tests (fake Redis, temp dir rollback)
* [ ] `gus/tools.py`: add_guest, assign_dish, write_note, send_invites (once), loosen_belt
* [ ] Resend + Pushover wired, both through once()
* [ ] **Checkpoint:** real `sprite restore` → Gus SHOOK, names lost note + invites, refuses resend

**If P2 is not done by Sunday 10am, skip 3D and polish the plain page instead.**

## P3 : 3D room (about 5 hours, time boxed)

* [ ] Scene, camera, lights, warm palette
* [ ] Table, turkey, pie (8 slices), couch, TV, window, clock, notebook
* [ ] Gus (simple primitive build is fine)
* [ ] `applyState()` diff + tweens for all moods
* [ ] Envelopes out the window
* [ ] Rewind effect (scanlines, reverse replay, "I remember.")
* [ ] Chat overlay + speech bubbles
* [ ] Polling rules (stop when drowsy / hidden)

## P4 : Polish (about 2 hours)

* [ ] Pushover: nap, wake, rollback, invites
* [ ] Thankful note
* [ ] Notebook panel (events + lessons)
* [ ] `spritesoul` README; second tiny script imports it to prove reuse
* [ ] Repo README with GIF
* [ ] STRETCH ONLY: `09_FAMILY.md`

## P5 : Video and submit (about 3 hours)

* [ ] Rehearse script 3 times (`11_DEMO_AND_SUBMISSION.md`)
* [ ] Record beats, edit to about 90s
* [ ] Post on X tagging @flydotio
* [ ] Submit form (code link, demo link, description)
* [ ] Screenshot the confirmation
