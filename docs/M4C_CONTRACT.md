# M4C: natural character movement and scene polish (FROZEN contract)

The baseline is `m5/scene-polish` @ `ff2c9c6`, which is live on `uncle-gus-m3a`. The contract commit is the commit that adds this file.

The goal is a room that feels like a living family gathering. Characters walk, sit, lie down and get up, instead of
sprites pasted over the background. The work is presentation only:
* No backend changes.
* No new LLM calls.
* No dialogue scheduler.
* The six backend moods keep their meaning.

## 1. File ownership (disjoint; nobody edits outside their column)

| Owner | May create/modify |
|---|---|
| **Worker B: GLM 5.3 (assets)** | `scripts/art/**`, generated files in `web/assets/sprites/**` (PNGs + `atlas.json`), `docs/M4C_ASSETS.md` |
| **Worker A: Fable (movement)** | `web/room.js`, `web/scene/**` (new `web/scene/world.js`, `web/scene/movement.js` …), `web/tests/room.test.mjs`, `web/tests/scene*.test.mjs`, new `web/tests/movement*.test.mjs` |
| Manager | `docs/M4C_CONTRACT.md`, `web/tests/index.js` (registers new test files), integration merges |
| Read-only for all | `web/assets/source/**` (originals: never modified, only added by the manager), `gus/**`, `spritesoul/**`, `web/main.js`, `web/app/**`, `web/panels/**`, `web/api.js`, `web/mock.js`, `web/state_view.js`, `web/scheduler.js` |

## 2. World coordinates (shared)

* **World = room pixel space**: 1376×768, the same as `room.png` and every existing placement.
* A character's position is its **feet point** `(x, y)` on the floor. The exceptions are a seated character (the hip/seat point) and a lying character (the body's centre on the sofa cushion).
* **Depth = feet `y`**, so a larger y is drawn later. Furniture that must cover characters stays in `atlas.room.foreground` layers. These are always drawn after all characters, and may be split per object if needed.
* Scale is constant per character (no perspective scaling). Gus standing is `2.15` on `gus_standing` (106×104 frames).
  Everyone else is scaled so their height relative to Gus matches the art.

## 3. Asset contract (Worker B → Worker A)

Worker B adds to `atlas.json`, leaving every existing sheet and frame unchanged unless the sheet is listed here as replaced.
Each new or replaced sheet lists `frames[i].rect`, `frames[i].anchor` (the feet, seat or lying point as above), and a
`poses` map from a pose name to frame indices:

| Sheet key | Source | Poses (names are fixed) |
|---|---|---|
| `gus_sleep` (new) | `gus-sleeping.jpeg` (**pending upload**) | `lying` (breathing loop, horizontal on the sofa), `waking` (eyes open, stretch while lying), `sit_up` (lying → sitting transition), `recline` (any extra reclining frames) |
| `family_seated` (**replaced, same frame grid, chairs removed**) | `family-seated.jpeg` | `lisa_idle` 0..5, `ray_eat` 6..11, `june_idle` 12..17. Each frame also has `seat: [x, y]`, the hip point in frame pixels. |
| `family_standing` (unchanged frames, poses added) | `family-standing.jpeg` | `lisa_stand` 0..3, `ray_stand` 4..7, `june_stand` 8..11 |
| `room.png` (**replaced**) | `room.jpeg` + `scripts/art/clean_room.py` | Floor plates removed (under Ray, around the sofa, elsewhere on the floor) and the wood and rug texture reconstructed. **Dining-table plates and food stay.** `fg-*.png` are regenerated from the cleaned room. |

Worker B documents every frame range, anchor and seat point in `docs/M4C_ASSETS.md`. All extraction is deterministic: re-running the scripts reproduces the PNGs byte for byte.

Until `gus_sleep` exists, Worker A falls back to the existing `gus_rear` frames for the sofa. Worker A must not ship
an "upright seated" sleep: with no lying art, the sleep must still read as lying, or be flagged as blocked in the report.

## 4. Movement contract (Worker A)

### Shared world

`web/scene/world.js` is a pure, DOM-free module. It defines:
* Named **waypoints** and a **walk graph**, with edges that avoid the table, chairs, sofa, TV stand, plants and fireplace.
* **Seats**, one reserved per character: `gus_table`, `lisa`, `june`, `ray_table`, and `sofa` (Gus). Each seat lists its approach waypoint, facing, occluding foreground layer and pose.
* The idle spots `ray_tv` and `gus_sofa`.

### Gus: a presentation state machine driven by the backend mood

* **DROWSY:** walk to the sofa, lie down (`gus_sleep.lying`), and breathe gently with floating Zzz.
* **GROGGY:** `waking`, then `sit_up`, then stand up, then walk to `gus_table`, then sit or stand there.
* **CONTENT / STUFFED / HEATED / SHOOK:** at the table, with each mood's existing animation once he arrives.
* A mood change while he is mid-path re-targets from his current position. He never teleports.
* **Rewind has priority:** while the VHS rewind is active, the existing SHOOK override and the rewind playback win, and movement pauses.

### Cousin Ray

* Ray idles near the TV.
* At bounded random intervals (a seeded PRNG, so tests are deterministic) he walks to `ray_table`, sits, and eats or gestures (`ray_eat`). Then he stands and walks back.
* There are no LLM calls and no backend state.

### Coordination

* Every seat is reserved by exactly one character.
* Two characters never occupy the same walk segment at the same time: one waits.
* There are no walk-through-furniture edges.
* Facing flips only at waypoints or with direction changes over a threshold, never every frame.
* Speed is constant and the animation cadence is tied to distance, to avoid sliding.
* `getHotspotRects().gus` and `getGusHeadAnchor()` follow Gus's live position every frame. The scene polls them already.

### Reduced motion and dedicated art

* Under `prefers-reduced-motion`, there is no walking: characters appear at their destination with no lerp, and the idle loops sit on base frames.
* There is no dedicated walking art yet. Worker A uses existing standing frames with a small step bob, and keeps a `walk` pose hook so dedicated walk frames can drop in later.

## 5. Must keep working

These stay as they are:
* The CRT football (mapped inside the screen) and the fireplace (clipped to the opening).
* The notebook and pie animations and the clock.
* The VHS rewind's priority.
* All hotspots and books.
* `?mock=1`, with hotkeys 1-6 for moods.
* `node --test web/tests/` and `pytest` stay green, and every new behaviour has tests.

Do not deploy, push or merge.
