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
| `gus_sleep` (new) | `gus-sleeping.png` (uploaded original, 1376×768 PNG, 4×2 grid). Row 0: four lying breathing frames, frame 2 with the mouth open. Row 1: 4 lying with eyes open, 5 stretch with arms up, 6 rolling or lying, 7 sitting up. | `lying` 0..3, `waking` 4..5, `sit_up` 6..7, `recline` 4. The lying art runs head upper-left to feet lower-right. Mirrored, it lies along the sofa's long axis (lower-left → upper-right). |
| `gus_walk` (new) | `walk-cycles.png` (uploaded original, 1024×1024 PNG, 4×4 grid), row 0 = Gus walking toward the camera (3/4, facing right), row 1 = Gus walking away (3/4 back, facing right) | `walk_front` 0..3, `walk_back` 4..7. Mirror for leftward motion. |
| `ray_walk` (new) | `walk-cycles.png`, row 2 = Ray walking toward the camera (frames 0..2; frame 3 of that row is a back view, so exclude it from `walk_front`), row 3 = Ray walking away | `walk_front` 0..2, `walk_back` 4..7 (the frame-3 back view may be added to `walk_back`). Mirror for leftward motion. |
| `family_seated` (**replaced, same frame grid, chairs removed**) | `family-seated.jpeg` | `lisa_idle` 0..5, `ray_eat` 6..11, `june_idle` 12..17. Each frame also has `seat: [x, y]`, the hip point in frame pixels. |
| `family_standing` (unchanged frames, poses added) | `family-standing.jpeg` | `lisa_stand` 0..3, `ray_stand` 4..7, `june_stand` 8..11 |
| `room.png` (**replaced**) | `room.jpeg` + `scripts/art/clean_room.py` | Floor plates removed (under Ray, around the sofa, elsewhere on the floor) and the wood and rug texture reconstructed. **Dining-table plates and food stay.** `fg-*.png` are regenerated from the cleaned room. |

Worker B documents every frame range, anchor and seat point in `docs/M4C_ASSETS.md`. All extraction is deterministic: re-running the scripts reproduces the PNGs byte for byte.

The originals `gus-sleeping.png` and `walk-cycles.png` were uploaded mid-milestone and are committed unmodified. Before they were integrated, Worker A fell back to the existing `gus_rear` frames for the sofa. Worker A must not ship
an "upright seated" sleep: with no lying art, the sleep must still read as lying, or be flagged as blocked in the report.

## 4. Movement contract (Worker A)

### Shared world

`web/scene/world.js` is a pure, DOM-free module. It defines:
* Named **waypoints** and a **walk graph**, with edges that avoid the table, chairs, sofa, TV stand, plants and fireplace.
* **Seats**, one reserved per character: `gus_table`, `lisa`, `june`, `ray_table`, and `sofa` (Gus). Each seat lists its approach waypoint, facing, occluding foreground layer and pose.
* The idle spots `ray_tv` and `gus_sofa`.

### Gus: a presentation state machine driven by the backend mood

* **DROWSY:** walk to the sofa, lie down (`gus_sleep.lying`), and breathe gently with floating Zzz.
* **GROGGY:** `waking`, then `sit_up`, then stand up, then walk to `gus_table`, and only then sit down on his chair (he stretches in it now and then).
* **CONTENT / STUFFED:** seated on his dining chair (`SEATS.gus_table`, the cushion chair at the foreground-right end of the table). The chair's backrest is on the camera side and he faces the table, so he is drawn **from behind** with the rear-view frames of `gus_rear` (never his face), hip on the cushion, and the backrest (posts, rails and each slat: `OCCLUDERS.chair_e2_*`) is drawn over his back with the slat gaps left open.
* **HEATED / SHOOK:** standing beside that chair, with each mood's existing animation.
* Runtime occluders are depth-sorted with the characters (`OCCLUDER_DEPTH`, `buildDrawOrder`): the table bands cover the far-side sitters' legs but are drawn before Gus at his chair, so the table never covers him.
* A mood change while he is mid-path re-targets from his current position. He never teleports.
* **Rewind has priority:** while the VHS rewind is active, the existing SHOOK override and the rewind playback win, and movement pauses. A seated Gus stays in his chair for the tape (arms thrown up, still seen from behind).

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
* Walking uses `gus_walk` and `ray_walk`: `walk_front` when moving down the screen (+y), `walk_back` when moving up (−y), mirrored for −x. The cadence is tied to distance travelled. Lisa and June do not walk. Standing frames with a step bob remain only as a fallback.

## 5. Must keep working

These stay as they are:
* The CRT football (mapped inside the screen) and the fireplace (clipped to the opening).
* The notebook and pie animations and the clock.
* The VHS rewind's priority.
* All hotspots and books.
* `?mock=1`, with hotkeys 1-6 for moods.
* `node --test web/tests/` and `pytest` stay green, and every new behaviour has tests.

Do not deploy, push or merge.
