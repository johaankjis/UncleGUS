# M4B contract: immersive pixel-art interface (FROZEN)

Base: `release/hacksgiving` @ `93dd522`. Contract commit: the commit that adds this file.
Goal: the animated Thanksgiving room **is** the app. No dashboard cards. Objects in the room
open leather-bound book overlays; the room stays visible behind them.

## Shared interface: `web/app/contract.js` (manager, frozen)

`web/main.js` creates three objects and passes them to both workers' factories:

```js
createScene ({ root: #scene-root, store, panels, actions })  // Worker A: web/scene/scene.js
createPanels({ root: #panel-root, store, panels, actions })  // Worker B: web/panels/panels.js
```

* `panels`: `createPanelController()`. Exactly one overlay is open at a time:
  `open(id, {page, source})`, `close()`, `toggle()`, `setPage()`, `getOpen()`, `subscribe(fn)`.
  Panel ids are `chat`, `memory`, `body` (pages `stomach`, `temper`, `heartbeat`), `clock` and `planning`.
* `store`: `createAppStore()` (read-only for workers). It provides `getState()` (raw `/api/state`),
  `getViewModel()` (`mapStateToViewModel`), `getHistory()`, `getConnection()`, `isSending()` and `subscribe(fn)`.
  Events are `state`, `history`, `connection`, `sending` and `fx` (`rewind` / `recall` from the mock controls).
* `actions`:
  * `sendChat(text)` returns `{ok, reply}` or `{ok:false, error, text}`.
  * `wake()` and `recordInput()`.
  * `mock`, which is `null` live; in `?mock=1` it has `moods`, `setMood`, `cycleStomach`, `recallMemory` and `triggerRollback`.
  * Mock hotkeys `0-6 P M R` and Escape (closes the open overlay) are handled in `main.js`.
* `HOTSPOTS` maps each room object to the overlay it opens:

  | Object | Opens |
  |---|---|
  | `gus` | chat |
  | `notebook` | memory |
  | `pie` | body/stomach |
  | `fireplace` | body/temper |
  | `clock` | clock |
  | `table` | planning |

* Layering: `Z` / `--z-*` in `web/styles/base.css`, in this order: scene, hotspot, hud, bubble, book, vhs, toast.
* `window.__gus = { store, panels, actions }` is exposed for debugging and browser checks.

## File ownership (disjoint)

| Owner | Files (may create/modify) | Must not touch |
|---|---|---|
| Manager | `web/app/**`, `web/main.js`, `web/index.html`, `web/styles/base.css`, `docs/M4B_CONTRACT.md`, `web/tests/contract.test.mjs`, `web/tests/index.js`, `gus/**`, backend | n/a |
| **Worker A** (Antigravity Neon) | `web/scene/**` (scene.js, scene.css, any new modules), `web/room.js`, `web/assets/ui/**` (new, CSS/SVG/PNG derived from existing art only), `web/tests/scene*.test.mjs`, `web/tests/room.test.mjs` | everything else |
| **Worker B** (OpenCode GLM 5.3) | `web/panels/**` (panels.js, panels.css, any new modules), `web/tests/panels*.test.mjs` | everything else |
| Shared, read-only | `web/api.js`, `web/scheduler.js`, `web/state_view.js`, `web/mock.js`, `web/assets/sprites/**`, `web/assets/source/**` | All |
| Legacy (unused after M4B, manager removes after integration) | `web/ui.js`, `web/style.css` | All |

To register a new test file, ask the manager. The workers' tests run with `node --test web/tests/*.test.mjs`.

## Rules

* Use only what the current API supports: `/api/state`, `/api/chat`, `/api/history`.
  * Never fabricate data.
  * `plan.guests` and `family` are currently empty arrays, so the planning book must show an honest empty state.
* Preserve all art and animations: six moods, seated drowsy/groggy, the fireplace, the TV, pie stages, the notebook recall, the VHS rewind, and reduced motion.
* Offline demo (`?mock=1`) must keep working, with demo controls visible only in mock mode.
* Responsive layouts to support: desktop 1440×900 and 1280×720, plus phone 375×812 portrait. Every hotspot and every overlay must be usable.
* Plain HTML, ES modules and CSS. No build step, no npm runtime deps, no webfonts, no external network.
* Accessibility:
  * Hotspots are real `<button>`s with labels.
  * Overlays are `role="dialog"` with focus moved in and restored on close.
  * Escape closes, and the close button is visible.
