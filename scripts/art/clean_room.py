#!/usr/bin/env python3
"""Room cleanup for M4C: remove the white/cream plates that lie on the FLOOR of room.png.

The dining-table plates/food, pumpkins, gourds and wall art are left intact; only the
loose floor plates/cups listed below are removed and the floorboard / rug texture is
reconstructed underneath by directional inpainting: each masked pixel mixes the nearest clean
floor pixels on both sides along the floorboard direction, so seams continue and no patch
rectangle is visible. Masks follow each item's own pixels plus its shadow.

Input:  web/assets/sprites/room.png  (as produced by scripts/art/extract_frames.py)
Output: web/assets/sprites/room.png  (cleaned, deterministic, byte-identical on rerun)

Usage:  python3 scripts/art/clean_room.py          (after extract_frames.py)

Deterministic: fixed rects/directions; no randomness, no time.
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
# Each item: rect to search for the item's pixels, inpaint direction along the floorboards
# (dx, dy) and optional full mask ('rect' or an ellipse (cx, cy, rx, ry)) for items that are
# not light-coloured (mug, pie). Masks follow the item's own pixels (lum > 115), are dilated
# by 4 px and extended by the item's cast shadow (+3, +4), so no rectangle edges remain.
FLOOR_ITEMS = [
    {"name": "plate_tv_1",          "rect": [855, 372, 935, 420], "dir": (1, -0.5)},
    {"name": "plate_tv_2_under_ray", "rect": [893, 398, 985, 450], "dir": (1, -0.5)},
    {"name": "plate_stack_by_sofa", "rect": [905, 640, 992, 700], "dir": (1, 0.5)},
    {"name": "plate_table_front_1", "rect": [338, 615, 415, 662], "dir": (1, 0.5)},
    {"name": "plate_table_front_2", "rect": [516, 704, 604, 760], "dir": (1, -0.5)},
    {"name": "mug_left",            "rect": [148, 488, 186, 522], "dir": (1, -0.5), "full": "rect"},
    {"name": "pie_on_rug",          "rect": [816, 584, 878, 625], "dir": (1, 0.5), "full": (847, 604, 30, 20)},
]
LUM_ITEM = 115    # item pixels inside the rect
GROW = 4          # mask dilation, px
SAMPLE_MAX_LUM = 100  # only floor-dark pixels are used as inpainting samples


def _dilate(m: np.ndarray, r: int) -> np.ndarray:
    o = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            o |= np.roll(np.roll(m, dy, 0), dx, 1)
    return o


def build_mask(arr: np.ndarray, item: dict) -> np.ndarray:
    h, w, _ = arr.shape
    x0, y0, x1, y1 = item["rect"]
    lum = arr.mean(axis=2)
    m = np.zeros((h, w), dtype=bool)
    m[y0:y1, x0:x1] = lum[y0:y1, x0:x1] > LUM_ITEM
    full = item.get("full")
    if full == "rect":
        m[y0:y1, x0:x1] = True
    elif full:
        cx, cy, rx, ry = full
        yy, xx = np.mgrid[0:h, 0:w]
        m |= ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1
    for y in range(y0, y1):  # fill the item's interior row-wise
        xs = np.where(m[y, x0:x1])[0]
        if len(xs) > 1:
            m[y, x0 + xs.min(): x0 + xs.max() + 1] = True
    m = _dilate(m, GROW)
    shadow = np.zeros_like(m)
    shadow[4:, 3:] = m[:-4, :-3]
    return m | shadow


def inpaint(arr: np.ndarray, m: np.ndarray, d) -> np.ndarray:
    """Each masked pixel = distance-weighted mix of the nearest clean floor pixel in both
    directions along the board direction d, so board seams continue through the patch."""
    h, w, _ = arr.shape
    dx, dy = d
    out = arr.copy()
    for y, x in zip(*np.where(m)):
        hits = []
        for sgn in (1, -1):
            for k in range(1, 200):
                xx, yy = int(round(x + sgn * dx * k)), int(round(y + sgn * dy * k))
                if not (0 <= xx < w and 0 <= yy < h):
                    break
                if not m[yy, xx] and arr[yy, xx].mean() < SAMPLE_MAX_LUM:
                    hits.append((k, arr[yy, xx]))
                    break
        if len(hits) == 2:
            (k1, c1), (k2, c2) = hits
            out[y, x] = (c1 * k2 + c2 * k1) // (k1 + k2)
        elif hits:
            out[y, x] = hits[0][1]
    return out


def assert_no_plates(arr: np.ndarray, item: dict) -> None:
    """ the masked region must no longer contain near-white (lum>200) low-saturation pixels """
    x0, y0, x1, y1 = item["rect"]
    reg = arr[y0:y1, x0:x1]
    lum = reg.mean(axis=2)
    sat = reg.max(axis=2) - reg.min(axis=2)
    n = int(((lum > 200) & (sat < 70)).sum())
    assert n == 0, f"{item['name']}: {n} near-white pixels remain"


def main() -> None:
    if not ROOM_PATH.is_file():
        raise FileNotFoundError(f"run scripts/art/extract_frames.py first: missing {ROOM_PATH}")
    im = Image.open(ROOM_PATH).convert("RGB")
    before = np.array(im).astype(np.int32)
    h, w, _ = before.shape

    after = before.copy()
    for item in FLOOR_ITEMS:
        mask = build_mask(after, item)
        after = inpaint(after, mask, item["dir"])
        assert_no_plates(after, item)
        print(f"removed {item['name']}: rect={item['rect']} dir={item['dir']} masked_px={int(mask.sum())}")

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