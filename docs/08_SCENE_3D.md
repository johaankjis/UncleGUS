# 08 : The 3D dining room

Goal: a cozy low poly dining room where every machine state is visible. One room, one character, fixed camera with a slow sway. No walking around, no physics.

## Layout (top down)

```
   ┌──────────────────────────────────────────────────────────┐
   │  [WINDOW]  (envelopes fly out here)        [WALL CLOCK]   │
   │                                           (= uptime, runs │
   │                                            backward on    │
   │                                            rewind)        │
   │      ┌──────────────────────────────┐                     │
   │      │  ( )   ( )   ( )   ( )       │   [THERMOSTAT]      │
   │      │        DINING TABLE          │   (= CPU temper)    │
   │      │   [TURKEY]   [PIE]  [GRAVY]  │                     │
   │      │            (pie = stomach,   │                     │
   │      │             slices vanish as │                     │
   │      │             disk fills)      │                     │
   │      │  ( )  [GUS] ( )   ( )        │                     │
   │      └──────────────────────────────┘                     │
   │                                                           │
   │   [COUCH]  ───────────  [TV: football]                    │
   │   (food coma spot)                                        │
   │                                       [GUS'S NOTEBOOK]    │
   │                                       (= the soul, glows  │
   │                                        when it's used)    │
   └──────────────────────────────────────────────────────────┘
                         ▲
                     CAMERA (3/4 view, slight orbit sway)
```

## State to visual mapping

| State | Visual | Implementation (cheap) |
|---|---|---|
| CONTENT | Gus sits, gentle idle bob | sin wave on y |
| STUFFED | belly grows, plates pile up, belt pops | scale belly mesh by `1 + stomach*0.6`; toggle extra plate meshes |
| HEATED | face red, steam puffs, lights harsher | lerp face material color; sprite particles above head; raise light intensity, cooler tint |
| DROWSY | moves to couch, TV on, "Zzz" | tween Gus position to couch; TV screen emissive on; floating Z sprites |
| GROGGY | jolts up, stretches | quick scale squash and stretch; "?" sprite |
| SHOOK | room REWINDS, then Gus turns to camera | see rewind effect below |
| sending_invites | envelopes arc out the window | 1 envelope mesh per guest, tween along a bezier |
| writing | notebook glows, pen wiggles | emissive pulse |
| loosening_belt | belt pops off, belly shrinks | |

Vitals as props, not a dashboard:

* **Pie** = stomach. 8 slices; hide `round(stomach*8)` of them.
* **Thermostat** = temper. Needle angle from `temper`.
* **Wall clock** = uptime. Hands advance with real time; run backward during rewind.
* **Notebook** = soul. Glows on any soul write. Click to open a panel listing recent events and lessons.

## The rewind effect (the climax, spend time here)

Triggered when `rollback.detected` flips true.

```
 t=0.0s  freeze Gus
 t=0.0s  overlay: VHS scanlines + chromatic offset + "◄◄ REW" text (CSS layer
         over the canvas is fine, no postprocessing needed)
 t=0.0s  replay the object history BACKWARD: every prop that changed since the
 ..1.5s  last checkpoint tweens to its old state (food reappears on plates,
         envelopes fly back IN the window, clock hands spin back)
 t=1.5s  overlay off, snap
 t=1.8s  Gus slowly turns to camera
 t=2.2s  speech bubble: "I remember."
 t=2.5s  notebook glows, thought bubble lists lost items (from rollback.lost)
```

Keep a small `history` array in `main.js` of prop changes with timestamps so the reverse replay is easy. If history is empty (page loaded after restore), fake it: briefly show envelopes flying back in and the clock spinning, which is enough.

## Chat overlay

HTML over the canvas, bottom center. Input box + last 3 bubbles. Gus's speech also appears as a 3D billboard bubble above his head (CSS2DRenderer or a positioned div).

## Assets (CC0, do not model anything)

* Kenney: furniture kit, food kit (kenney.nl, CC0)
* Quaternius: low poly characters and props (quaternius.com, CC0)
* Poly Pizza: search "turkey", "pie", "couch" (check each license, prefer CC0)

Gus can be a simple capsule body + sphere head + mustache if a character model eats too much time. Charm beats fidelity.

## Look

* Warm palette: amber key light, soft orange fill, dark brown floor, cream walls.
* Low poly, flat shading, soft shadows from one directional light.
* Font for bubbles: something rounded and friendly.

## Tech

```html
<script type="importmap">
{ "imports": {
  "three": "https://cdn.jsdelivr.net/npm/three@0.170/build/three.module.js",
  "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.170/examples/jsm/"
}}
</script>
```

* GLTFLoader for models, CSS2DRenderer for bubbles.
* One `applyState(state)` function that diffs against the previous state and triggers tweens. Everything visual flows from that one function.
* Target 60fps on a laptop; it is a small scene.

## Time box

4 to 6 hours total. If over budget: drop the couch move (just dim lights + Zzz), drop the thermostat, keep the pie, the envelopes, and the rewind.
