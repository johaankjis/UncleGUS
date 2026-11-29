# 08 : The 2.5D pixel-art Thanksgiving room (M4)

> **M4 architecture note:** The original Three.js low-poly 3D plan was replaced in M4 with an animated **2.5D pixel-art Thanksgiving room** rendered on an HTML5 `<canvas>` (`1376×768` logical resolution, `image-rendering: pixelated`) plus CSS overlays in `web/room.js`. No build step, no bundler, and zero external CDN or npm dependencies are required.

Goal: a cozy isometric 2.5D pixel-art dining/living room where every machine state is visible at a glance. One room, one character, crisp pixel-art sprites, continuous background animations, and a full VHS rewind sequence on rollback.

## Layout (`1376×768` logical canvas)

```
   ┌──────────────────────────────────────────────────────────┐
   │  [TV CABINET]                      [FIREPLACE HEARTH]    │
   │   x≈148, y≈382                      x≈990, y≈322         │
   │   (4-frame football strip,          (4-frame flickering  │
   │    isometric shear_y=0.44)           fire + warm glow)   │
   │                                                          │
   │  [COUCH]                                                 │
   │   x≈350, y≈445 (foot anchor)                             │
   │   (Gus sleeps here in DROWSY        [DINING TABLE]       │
   │    and jolts awake in GROGGY)        ├─ [PUMPKIN PIE]    │
   │                                      │   x≈695, y≈438    │
   │        [GUS AT TABLE]                │   (8 stages 0..7) │
   │         x≈550, y≈565 (foot anchor)   └─ [SOUL NOTEBOOK]  │
   │         (CONTENT, STUFFED,               x≈808, y≈495    │
   │          HEATED, SHOOK)                  (6 frames 0..5) │
   └──────────────────────────────────────────────────────────┘
```

## State to visual mapping (`web/room.js`)

| State / Signal | Visual | Sprite Sheet & Frames |
|---|---|---|
| `CONTENT` (`at_table`) | Standing at table, warm idle gestures | `gus-standing.png` row 0 (`[0, 1, 2, 3]`, 3.5 fps) |
| `STUFFED` (`at_table`) | Holding belly, loosening belt, turkey platter | `gus-standing.png` row 1 (`[4, 5, 6, 7]`, 4.0 fps) |
| `HEATED` (`at_table`) | Red-faced, fists clenched, steam & sweat + HUD steam plumes | `gus-standing.png` row 2 (`[8, 9, 10, 11]`, 6.5 fps) |
| `DROWSY` (`on_couch`) | Seated on couch, head back, sleeping + floating `Zzz` | `gus-seated.png` rows 0-1 (`[3, 4, 5]`, 2.0 fps) |
| `GROGGY` (`waking`) | Seated on couch, rubbing eyes, coffee, startled jolt | `gus-seated.png` rows 1-2 (`[6, 7, 8, 9, 10, 11]`, 4.5 fps) |
| `SHOOK` (`at_table`) | Startled/crying after rollback rewind (`[20..23, 16..19]`) | `gus-standing.png` rows 4-5 (6.0 fps) |
| Fireplace | Continuous flickering hearth fire + radial amber glow | `fireplace.png` (`[0, 1, 2, 3]`, 6.0 fps) |
| Football TV | Continuous Thanksgiving football play on screen | `television.png` (`[0, 1, 2, 3]`, 4.0 fps) |
| Pumpkin pie (`vitals.stomach`) | 8 stages (`0..7`): whole pie (`0.0`) down to empty crumbs (`1.0`) | `pie.png` (`Math.round(clamp(stomach, 0, 1) * 7)`) |
| Soul notebook (`memory` / `lessons` / `rollback`) | Closed idle (`frame 0`); opens, glows, and flips pages (`[1, 2, 3, 4, 5, 4, 3, 2]`) for ~3.4s on memory recall | `notebook.png` (6 frames, 6.0 fps when active) |

## The VHS rewind effect

Triggered automatically when `detectRollbackEdge(prevState, nextState)` observes `rollback.detected` (or `rollback.active`) transitioning to `true`, or when the page first loads directly into an active `SHOOK` rollback state:

1. **OSD & scanline overlay (`#vhs-overlay`)**: Displays `◀◀ REWIND`, tracking noise bars, scanlines, chromatic aberration shift (`vhs-chromatic` on `#room-canvas`), and a live lost-count readout.
2. **Reverse frame playback**: While the VHS rewind timer is active (`2.6s` normal, `0.9s` under `prefers-reduced-motion: reduce`), `computeAnimationFrame()` runs sprite frames backward at 2× speed.
3. **Snap to `SHOOK` + Soul notebook glow**: As the rewind completes, Gus snaps into his `SHOOK` animation (`startled` + `crying` frames) and the Soul notebook on the table opens and glows while the UI highlights what the disk forgot vs. what Redis kept.

## Artwork & reproducible extraction pipeline

* **Untouched source artwork (`web/assets/source/`)**: 8 original Gemini JPEGs (`room.jpeg`, `gus-standing.jpeg`, `gus-seated.jpeg`, `gus-reference.jpeg`, `fireplace.jpeg`, `television.jpeg`, `pie.jpeg`, `notebook.jpeg`). These files stay byte-identical and are excluded from the Sprite deployment tarball by `scripts/sprite/deploy.sh`.
* **Offline extraction script (`scripts/art/extract_frames.py`)**:
  * Slices each sheet according to its grid layout.
  * Removes cream/near-white backgrounds (and the dark checkerboard on `fireplace.jpeg`) with soft edge feathering to prevent halos.
  * Aligns character frames to a common bottom-center foot anchor (`[0.5, 0.96]`) or seat anchor (`[0.5, 0.92]`) so frames never jitter.
  * Resizes with `Image.Resampling.NEAREST` and quantizes to optimized 256-color PNGs in `web/assets/sprites/` alongside `web/assets/sprites/atlas.json` (~789 KB total, well under the 3 MB budget).

## Demo controls (`?mock=1`)

When running in mock mode (`?mock=1`), the demo toolbar and keyboard shortcuts drive every room behaviour without a backend:
* `1`–`6`: Set mood (`CONTENT`, `STUFFED`, `HEATED`, `DROWSY`, `GROGGY`, `SHOOK`)
* `P` (or **Pie 🥧** button): Cycle stomach fullness (`0% → 15% → 30% → 45% → 60% → 75% → 90% → 100%`) and watch the pumpkin pie slices vanish
* `M` (or **Memory 📖** button): Simulate a memory-grounded reply + new lesson to trigger the Soul notebook page-flip and golden glow
* `R` (or **Rewind ⏪** button): Trigger a simulated checkpoint rollback (`rollback.detected = true`, `SHOOK` mood, lost items, and full VHS rewind overlay)
