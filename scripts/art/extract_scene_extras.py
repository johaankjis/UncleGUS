#!/usr/bin/env python3
"""Final scene polish assets: rear-facing Gus, the family, foreground occluders and the TV screen.

Reads three more unmodified source JPEGs from `web/assets/source/`:
  gus-seated-rear.jpeg  (4x3, mixed facing; only rear frames 0, 3, 11 are used on the sofa)
  family-seated.jpeg    (6x3, chairs included: row 0 Aunt Lisa, row 1 Cousin Ray, row 2 Grandma June)
  family-standing.jpeg  (4x3: row 0 Aunt Lisa, row 1 Cousin Ray, row 2 Grandma June)
and `web/assets/sprites/room.png` (for the foreground cut-outs). Writes
  gus-rear.png, family-seated.png, family-standing.png, fg-sofa.png, fg-table.png
into `web/assets/sprites/` and merges the new sheets / placements / layers into atlas.json
(existing keys other than `gus_couch` and `television` are left untouched).

Usage (any Python with Pillow + numpy):  python3 scripts/art/extract_scene_extras.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_frames as ef  # noqa: E402

OUT = ef.OUTPUT_DIR

# ---------------------------------------------------------------------------------------------
# Room-space geometry (1376x768), measured on room.png.

# The sofa is seen from behind: its backrest (with the plaid throw) faces the camera and the
# seat faces the TV. Everything of room.png inside this polygon is redrawn over Gus.
SOFA_BACK_POLY = [
    (902, 528), (918, 508), (950, 503), (990, 505), (1020, 500), (1060, 480), (1100, 463),
    (1150, 446), (1160, 420), (1175, 396), (1200, 392), (1215, 408), (1233, 411), (1258, 424),
    (1270, 440), (1272, 560), (1240, 600), (1150, 640), (1060, 672), (1010, 672), (930, 650),
    (906, 620),
]

# The far strip of the dining table's top, redrawn over the seated family so their shoes sit
# behind the table edge. x stays within 472..672: left of it the pie sprite is drawn, right of it
# standing Gus (gus_table) is drawn, and neither may be covered.
TABLE_TOP_POLY = [(472, 366), (530, 374), (612, 398), (672, 428), (672, 470), (472, 470)]

# The CRT screen: the exact opening of the TV in room.png (where the static is drawn).
TV_SCREEN_CLIP = [
    (1008, 300), (1010, 291), (1020, 289), (1040, 298), (1060, 306), (1076, 313), (1086, 320),
    (1092, 328), (1095, 340), (1095, 376), (1092, 388), (1086, 393), (1070, 391), (1050, 386),
    (1030, 380), (1015, 374), (1009, 367),
]
# The fireplace opening (inside the brick arch, down to the hearth lip). The flame sprite is
# clipped to it so its own dark rim never shows as a rectangle over the bricks.
FIRE_CLIP = [
    (513, 283), (513, 222), (518, 209), (530, 201), (548, 197), (570, 198), (588, 202),
    (599, 210), (601, 283),
]
# Parallelogram the football picture is mapped onto (top-left, top-right, bottom-left);
# it overscans the clip so no static survives at the rounded corners.
TV_SCREEN_QUAD = {"tl": [1006, 288], "tr": [1098, 322], "bl": [1006, 372]}
# Field area inside each television.png frame (drop the sprite's own rim).
TV_SOURCE_INNER = [16, 16, 128, 86]

PLACEMENTS = {
    # Gus on the sofa seat, behind the backrest, facing the TV (rear frames only).
    "gus_couch": {"x": 1098, "y": 532, "scale": 1.5, "sheet": "gus_rear",
                  "hotspot": [1040, 355, 125, 135], "head": [1098, 352]},
    "television": {"x": 1054, "y": 395, "scale": 0.72, "screen": True},
    # Family (ambient, not agents).
    "aunt_lisa": {"x": 586, "y": 414, "scale": 1.15, "flip": True},
    "grandma_june": {"x": 512, "y": 382, "scale": 1.12, "flip": True},
    "cousin_ray": {"x": 940, "y": 418, "scale": 1.55, "flip": True},
}


def keep_main_body(sheet_name: str, meta: dict) -> None:
    """Drop specks that bled in from a neighbouring grid cell: per frame, keep only the longest
    vertical run of non-empty rows (gaps of up to 3 empty rows are bridged)."""
    path = OUT / sheet_name
    im = Image.open(path).convert("RGBA")
    a = np.array(im)
    for f in meta["frames"]:
        x, y, w, h = f["rect"]
        alpha = a[y:y + h, x:x + w, 3] > 0
        rows = alpha.any(axis=1)
        runs, start, gap = [], None, 0
        for i, on in enumerate(list(rows) + [False] * 4):
            if on:
                if start is None:
                    start = i
                gap, end = 0, i
            elif start is not None:
                gap += 1
                if gap > 3:
                    runs.append((start, end))
                    start, gap = None, 0
        if len(runs) > 1:
            keep = max(runs, key=lambda r: r[1] - r[0])
            for r0, r1 in runs:
                if (r0, r1) != keep:
                    a[y + r0:y + r1 + 1, x:x + w, 3] = 0
    ef.save_optimized_png(Image.fromarray(a, "RGBA"), path)


def mask_layer(room: Image.Image, poly, name: str) -> dict:
    """Cut `poly` out of room.png into a tight RGBA PNG; returns its atlas layer entry."""
    m = Image.new("L", room.size, 0)
    ImageDraw.Draw(m).polygon(poly, fill=255)
    x0, y0, x1, y1 = m.getbbox()
    rgba = room.convert("RGBA")
    rgba.putalpha(m)
    tile = rgba.crop((x0, y0, x1, y1))
    tile.save(OUT / name, format="PNG", optimize=True)
    return {"file": name, "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}


def main() -> None:
    for f in ("gus-seated-rear.jpeg", "family-seated.jpeg", "family-standing.jpeg"):
        if not (ef.SOURCE_DIR / f).is_file():
            raise FileNotFoundError(ef.SOURCE_DIR / f)

    rear, _ = ef.build_grid_sheet("gus-seated-rear.jpeg", "gus-rear.png", cols=4, rows=3,
                                  frame_w=120, frame_h=140, scale_div=4, bottom_pad_out=3,
                                  is_character=True)
    seated, _ = ef.build_grid_sheet("family-seated.jpeg", "family-seated.png", cols=6, rows=3,
                                    frame_w=120, frame_h=150, scale_div=4, bottom_pad_out=3,
                                    is_character=True)
    standing, _ = ef.build_grid_sheet("family-standing.jpeg", "family-standing.png", cols=4, rows=3,
                                      frame_w=110, frame_h=140, scale_div=4, bottom_pad_out=3,
                                      is_character=True)

    keep_main_body("gus-rear.png", rear)
    keep_main_body("family-seated.png", seated)
    keep_main_body("family-standing.png", standing)

    room = Image.open(OUT / "room.png").convert("RGB")
    layers = {
        "sofa_back": mask_layer(room, SOFA_BACK_POLY, "fg-sofa.png"),
        "table_top": mask_layer(room, TABLE_TOP_POLY, "fg-table.png"),
    }

    atlas_path = OUT / "atlas.json"
    atlas = json.loads(atlas_path.read_text(encoding="utf-8"))
    atlas["sheets"].update({"gus_rear": rear, "family_seated": seated, "family_standing": standing})
    atlas["room"]["placements"].update(PLACEMENTS)
    atlas["room"]["foreground"] = layers
    atlas["room"]["fire_clip"] = [list(p) for p in FIRE_CLIP]
    atlas["room"]["tv_screen"] = {
        "clip": [list(p) for p in TV_SCREEN_CLIP],
        "quad": TV_SCREEN_QUAD,
        "source_inner": TV_SOURCE_INNER,
    }
    atlas_path.write_text(json.dumps(atlas, indent=2) + "\n", encoding="utf-8")
    for k in ("gus-rear.png", "family-seated.png", "family-standing.png", "fg-sofa.png", "fg-table.png"):
        print(k, (OUT / k).stat().st_size, "bytes")


if __name__ == "__main__":
    main()
