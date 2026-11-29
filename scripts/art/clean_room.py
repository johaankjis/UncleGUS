#!/usr/bin/env python3
"""Room cleanup for M4C: remove the white/cream plates that lie on the FLOOR of room.png.

The dining-table plates/food, pumpkins, gourds and wall art are left intact; only the
loose floor plates/cups listed below are removed and the floorboard / rug texture is
reconstructed underneath by copying real adjacent clean texture (no blur), along the
board direction, with a short feathered blend so the patch edges do not seam.

Input:  web/assets/sprites/room.png  (as produced by scripts/art/extract_frames.py)
Output: web/assets/sprites/room.png  (cleaned, deterministic, byte-identical on rerun)

Usage:  python3 scripts/art/clean_room.py          (after extract_frames.py)

Deterministic: fixed polygons + fixed source offsets; no randomness, no time.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_frames as ef  # noqa: E402

REPO_ROOT = ef.REPO_ROOT
ROOM_PATH = ef.OUTPUT_DIR / "room.png"

# -------------------------------------------------------------------------------------------
# Floor items to remove. Each entry:
#   name    – what it is (reported + asserted)
#   rect    – [x0, y0, x1, y1] removal rectangle in room pixels (inclusive-exclusive)
#   ellipse – optional (cx, cy, rx, ry): restrict the mask to this ellipse (rug pie plate)
#   src     – (dx, dy) offset: texture is copied from (x+dx, y+dy), a verified clean strip
#             of the same floor / rug, so the wood & board seams continue realistically.
# Items are applied in order; later items may source from earlier cleaned areas.
# The tabletop (fg-table strip x 472..672 plus its surrounds), the pumpkin/gourd group and
# the wall pictures are NOT touched.
FLOOR_ITEMS = [
    # two plates near the TV stand / plant, under where Cousin Ray stands (940,418)
    {"name": "plate_tv_1",  "rect": [862, 377, 929, 417], "src": (-72, 0)},
    {"name": "plate_tv_2",  "rect": [897, 402, 979, 446], "src": (0, 55)},
    # stack of plates right of the front table leg, left of the sofa
    {"name": "plate_stack", "rect": [909, 645, 987, 696], "src": (0, 55)},
    # plate on the floor in front of the dining table
    {"name": "plate_table_front_1", "rect": [342, 620, 410, 658], "src": (0, 45)},
    # plate on the floor in front of the table, bottom of the room
    {"name": "plate_table_front_2", "rect": [521, 709, 598, 756], "src": (0, -52)},
    # mug left of the fireplace, on the floor
    {"name": "mug_left",   "rect": [148, 488, 186, 522], "src": (0, 35)},
    # small pie plate on the rug in front of the sofa arm (rug texture, elliptical)
    {"name": "pie_plate_rug", "rect": [824, 601, 852, 626],
     "ellipse": (838, 613, 14, 13), "src": (0, 35)},
]

FEATHER = 0  # unused: hard mask; kept for documentation of the blending decision


EXPAND = 2  # px: the removal rect is expanded by this so the plate's outer halo is fully
            # covered and the patch boundary sits on real floor / rug on all sides


def build_mask(item, w: int, h: int) -> np.ndarray:
    """ boolean mask (True = repaint) for one floor item, expanded by EXPAND px """
    x0, y0, x1, y1 = item["rect"]
    x0, y0 = max(0, x0 - EXPAND), max(0, y0 - EXPAND)
    x1, y1 = min(w, x1 + EXPAND), min(h, y1 + EXPAND)
    m = np.zeros((h, w), dtype=bool)
    m[y0:y1, x0:x1] = True
    if "ellipse" in item:
        cx, cy, rx, ry = item["ellipse"]
        ys, xs = np.mgrid[y0:y1, x0:x1]
        outside = ((xs + x0 - cx) / rx) ** 2 + ((ys + y0 - cy) / ry) ** 2 > 1.0
        m[y0:y1, x0:x1] &= ~outside
    return m


def fill_from(arr: np.ndarray, item: dict, mask: np.ndarray) -> np.ndarray:
    """ copy real floor/rug texture from (x+dx, y+dy) over the masked area (hard edges;
    the mask is expanded so the boundary never touches plate pixels) """
    x0, y0, x1, y1 = item["rect"]
    dx, dy = item["src"]
    h, w, _ = arr.shape
    # source rect tracks the expanded mask rect
    sx0, sy0 = max(0, x0 - EXPAND) + dx, max(0, y0 - EXPAND) + dy
    sx1, sy1 = min(w, x1 + EXPAND) + dx, min(h, y1 + EXPAND) + dy
    assert 0 <= sx0 and sx1 <= w and 0 <= sy0 and sy1 <= h, f"source out of bounds: {item['name']}"
    src = arr[sy0:sy1, sx0:sx1]
    out = arr.copy()
    ys0, ys1 = max(0, y0 - EXPAND), min(h, y1 + EXPAND)
    xs0, xs1 = max(0, x0 - EXPAND), min(w, x1 + EXPAND)
    reg = mask[ys0:ys1, xs0:xs1]
    out[ys0:ys1, xs0:xs1] = np.where(reg[..., None], src, out[ys0:ys1, xs0:xs1])
    return out


def assert_no_plates(arr: np.ndarray, item: dict) -> None:
    """ the masked region must no longer contain near-white (lum>200) low-saturation pixels """
    x0, y0, x1, y1 = item["rect"]
    reg = arr[y0:y1, x0:x1]
    lum = reg.mean(axis=2)
    sat = reg.max(axis=2) - reg.min(axis=2)
    near_white = (lum > 200) & (sat < 70)
    n = int(near_white.sum())
    assert n == 0, f"{item['name']}: {n} near-white pixels remain in ({x0},{y0})-({x1},{y1})"


def main() -> None:
    if not ROOM_PATH.is_file():
        raise FileNotFoundError(f"run scripts/art/extract_frames.py first: missing {ROOM_PATH}")
    im = Image.open(ROOM_PATH).convert("RGB")
    before = np.array(im).astype(np.float32)
    h, w, _ = before.shape

    after = before.copy()
    for item in FLOOR_ITEMS:
        mask = build_mask(item, w, h)
        after = fill_from(after, item, mask)
        assert_no_plates(after, item)
        print(f"removed {item['name']}: rect={item['rect']} src_offset={item['src']}")

    # before/after comparison sheet for eyeballing (scratch, not part of the repo assets)
    cmp_im = Image.new("RGB", (w, h * 2 + 4))
    cmp_im.paste(Image.fromarray(before.astype(np.uint8)), (0, 0))
    cmp_im.paste(Image.fromarray(after.astype(np.uint8)), (0, h + 4))
    scratch = Path("/tmp/opencode/room_before_after.png")
    scratch.parent.mkdir(parents=True, exist_ok=True)
    cmp_im.save(scratch, format="PNG")

    ef.save_optimized_png(Image.fromarray(after.astype(np.uint8)), ROOM_PATH, colors=256)
    print(f"room.png cleaned -> {ROOM_PATH} ({ROOM_PATH.stat().st_size} bytes)")
    print(f"before/after comparison -> {scratch}")


if __name__ == "__main__":
    main()