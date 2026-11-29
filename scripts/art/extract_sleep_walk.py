#!/usr/bin/env python3
"""M4C movement assets: chairless seated family, sleep sheet, walk sheets.

Runs AFTER scripts/art/extract_frames.py, scripts/art/clean_room.py and
scripts/art/extract_scene_extras.py (this script rewrites family-seated.png and
merges the new sheets into atlas.json; every other existing atlas key is left as is).

Outputs into web/assets/sprites/:
  family-seated.png   REPLACED: same 6x3 frame grid and frame order as before, but the
                      wooden chair is removed from every cell (the characters sit on the
                      room's own chairs). Each frame keeps its feet anchor and gains
                      "seat": the hip/seat contact point in frame pixels.
  gus-sleeping.png -> gus-sleeping.png (new sheet gus_sleep, 4x2 grid, 86x96 frames)
  walk-cycles.png  -> gus-walking.png (new sheet gus_walk, rows 0-1, 8 frames 64x64)
                  -> ray-walking.png  (new sheet ray_walk, rows 2-3, 8 frames 64x64)

Poses added to atlas.json:
  family_seated:  lisa_idle 0..5, ray_eat 6..11, june_idle 12..17
  family_standing: lisa_stand 0..3, ray_stand 4..7, june_stand 8..11 (frames unchanged)
  gus_sleep:      lying 0..3, waking 4..5, sit_up 6..7, recline [4]
  gus_walk:       walk_front 0..3, walk_back 4..7
  ray_walk:       walk_front [0,1,2] (row2 col3 is a back view -> not in walk_front),
                  walk_back 4..7

Chair separation: the character palette is learned from the SAME row of
family-standing.jpeg (no chairs there); seated foreground pixels that match the
palette within a small tolerance are the character, everything else is chair wood.
Small holes fully surrounded by character pixels are kept (shading), and stray
specks are dropped by the longest-vertical-run cleanup.

Deterministic: fixed thresholds and offsets, no randomness.
Usage: python3 scripts/art/extract_sleep_walk.py
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_frames as ef  # noqa: E402

OUT = ef.OUTPUT_DIR
SRC = ef.SOURCE_DIR

PAL_TOL = 16          # per-channel palette match tolerance (tight: the pale chair is
                      # already erased by the cream-bg flood fill; this removes the
                      # chair/dither remnants without eating clothing shading)
PAL_MIN_COUNT = 300   # ignore rare standing buckets (noise)
COMP_MIN_FRAC = 0.15  # connected components smaller than 15% of the body are dropped
SEAT_MIN_RUN = 60     # chair-seat plank detection: min horizontal run of chair pixels

# ----------------------------------------------------------------------------------------------


def cell_fg(cell_rgb: np.ndarray, bg: np.ndarray, is_character: bool = True):
    return ef.remove_cream_bg(cell_rgb, bg, is_character=is_character)


def standing_palette(row: int) -> np.ndarray:
    """Character palette (quantized-16 bucket centres) from family-standing.jpeg row."""
    im = Image.open(SRC / "family-standing.jpeg").convert("RGB")
    arr = np.array(im)
    h, w, _ = arr.shape
    cw, ch = w // 4, h // 3
    bg = ef.sample_corner_bg(arr)
    pal = Counter()
    for c in range(4):
        cell = arr[row * ch:(row + 1) * ch, c * cw:(c + 1) * cw]
        _, fg = cell_fg(cell, bg)
        px = cell.astype(np.float32)[fg]
        q = (px // 16).astype(np.int64)
        pal.update(map(tuple, q.tolist()))
    centres = np.array(
        [[r * 16 + 8, g * 16 + 8, b * 16 + 8] for (r, g, b), n in pal.items() if n >= PAL_MIN_COUNT],
        dtype=np.float32)
    return centres


def match_palette(px: np.ndarray, palette: np.ndarray) -> np.ndarray:
    """px: (N,3); True where within PAL_TOL per channel of some palette colour."""
    hit = np.zeros(len(px), dtype=bool)
    for i in range(0, len(px), 8192):
        chunk = px[i:i + 8192]
        d = np.abs(chunk[:, None, :] - palette[None, :, :]).max(axis=2)  # (n, pal)
        hit[i:i + 8192] = (d <= PAL_TOL).any(axis=1)
    return hit


def majority_filter(kept: np.ndarray, iters: int = 2) -> np.ndarray:
    """3x3 majority vote: removes 1-2px dither specks, fills 1-2px holes. Deterministic."""
    h, w = kept.shape
    out = kept.copy()
    for _ in range(iters):
        pad = np.zeros((h + 2, w + 2), dtype=np.int32)
        pad[1:-1, 1:-1] = out.astype(np.int32)
        n9 = (pad[:-2, :-2] + pad[:-2, 1:-1] + pad[:-2, 2:] +
              pad[1:-1, :-2] + pad[1:-1, 1:-1] + pad[1:-1, 2:] +
              pad[2:, :-2] + pad[2:, 1:-1] + pad[2:, 2:])
        out = (n9 >= 5) & kept  # majority vote, never growing past the original fg
    return out


def keep_big_components(kept: np.ndarray, min_frac: float = COMP_MIN_FRAC) -> np.ndarray:
    """Keep only connected components >= min_frac * (largest component area).
    Drops stray slivers (leftover chair-leg sticks) disconnected from the body."""
    from collections import deque
    h, w = kept.shape
    visited = np.zeros((h, w), dtype=bool)
    sizes = []
    labels = np.zeros((h, w), dtype=np.int32)
    ys, xs = np.where(kept)
    for y0, x0 in zip(ys, xs):
        if visited[y0, x0]:
            continue
        lbl = len(sizes) + 1
        q = deque([(y0, x0)])
        visited[y0, x0] = True
        n = 0
        while q:
            y, x = q.popleft()
            labels[y, x] = lbl
            n += 1
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and kept[ny, nx]:
                        visited[ny, nx] = True
                        q.append((ny, nx))
        sizes.append(n)
    if not sizes:
        return kept
    biggest = max(sizes)
    keep_ids = {i + 1 for i, s in enumerate(sizes) if s >= biggest * min_frac}
    return np.isin(labels, list(keep_ids))


def remove_chair(cell_rgb: np.ndarray, bg: np.ndarray, palette: np.ndarray):
    """Return (rgba, kept_mask, chair_mask, seat_src) for one seated cell.

    The pale wooden chair is already erased by the cream-background flood fill, so the
    surviving foreground is character + chair/dither remnants: pixels that do not match
    the character's own palette (learned from the chairless family-standing.jpeg row)
    within PAL_TOL are dropped, then the mask is de-speckled and small disconnected
    components (chair-leg slivers) are removed."""
    rgba, fg = cell_fg(cell_rgb, bg)
    h, w, _ = cell_rgb.shape
    px = cell_rgb.astype(np.float32)[fg]
    match = match_palette(px, palette)
    kept = np.zeros((h, w), dtype=bool)
    kept[fg] = match
    chair = fg & ~kept

    kept = majority_filter(kept) & fg
    kept = keep_big_components(kept) & fg
    chair = chair & ~kept

    rgba = rgba.copy()
    rgba[:, :, 3] = np.where(kept, 255, 0).astype(np.uint8)

    # --- seat point (source cell coords): top of the chair seat plank under the hips,
    # --- falling back to the hip band (body centre at 68% of the fg height)
    ys, xs = np.where(kept)
    seat_src = None
    if len(xs):
        top, bot = int(ys.min()), int(ys.max())
        mid0, mid1 = top + (bot - top) * 45 // 100, top + (bot - top) * 85 // 100
        best_y, best_run = -1, 0
        for y in range(max(mid0, top), min(mid1, bot) + 1):
            row = chair[y]
            run = best = 0
            for v in row:
                run = run + 1 if v else 0
                best = max(best, run)
            if best > best_run:
                best_run, best_y = best, y
        if best_run >= SEAT_MIN_RUN:
            hip_band = kept[max(0, best_y - 50):best_y + 10]
            hy, hx = np.where(hip_band)
            if len(hx):
                seat_src = (int(np.median(hx)), int(best_y))
    if seat_src is None:
        # no chair plank survives: hips = body centre at 68% of the seated figure height
        hip_band = kept[top + (bot - top) * 60 // 100: top + (bot - top) * 76 // 100]
        hy, hx = np.where(hip_band)
        seat_src = (int(np.median(hx)) if len(hx) else int(np.median(xs)),
                   top + (bot - top) * 68 // 100)
    return rgba, kept, chair, seat_src


def frame_point(src_pt, dx, dy, scale_div):
    """src cell coords -> frame px: the aligner pastes src at src+(dx,dy) then NEAREST /scale_div"""
    return [(src_pt[0] + dx) // scale_div, (src_pt[1] + dy) // scale_div]


def build_seated_sheet() -> dict:
    im = Image.open(SRC / "family-seated.jpeg").convert("RGB")
    arr = np.array(im)
    h, w, _ = arr.shape
    cw, ch = w // 6, h // 3
    bg = ef.sample_corner_bg(arr)

    frame_w, frame_h, scale_div, bottom_pad = 120, 150, 4, 3
    sheet = Image.new("RGBA", (frame_w * 6, frame_h * 3), (0, 0, 0, 0))
    frames = []
    for row in range(3):
        palette = standing_palette(row)
        for col in range(6):
            cell = arr[row * ch:(row + 1) * ch, col * cw:(col + 1) * cw]
            rgba, kept, chair, seat_src = remove_chair(cell, bg, palette)
            frame_im, fmeta = ef.align_and_scale_frame(
                rgba, kept, out_w=frame_w, out_h=frame_h,
                scale_div=scale_div, anchor_mode="feet", bottom_pad_out=bottom_pad)
            dest_x, dest_y = col * frame_w, row * frame_h
            sheet.paste(frame_im, (dest_x, dest_y), frame_im)

            # redo the alignment maths to translate the seat point into frame pixels
            kys, kxs = np.where(kept)
            x0, x1 = int(kxs.min()), int(kxs.max())
            y0, y1 = int(kys.min()), int(kys.max())
            body = kept[max(0, y1 - 150):y1 + 1]
            bys, bxs = np.where(body)
            src_ax = int(np.median(bxs)) if len(bxs) else (x0 + x1) // 2
            src_ay = y1
            canvas_w, canvas_h = frame_w * scale_div, frame_h * scale_div
            dx = canvas_w // 2 - src_ax
            dy = (canvas_h - bottom_pad * scale_div) - src_ay
            seat = frame_point(seat_src, dx, dy, scale_div)
            assert fmeta["anchor"] == [frame_w // 2, frame_h - bottom_pad]
            frames.append({
                "index": row * 6 + col, "row": row, "col": col,
                "rect": [dest_x, dest_y, frame_w, frame_h],
                "anchor": fmeta["anchor"], "seat": seat, "src_bbox": fmeta["src_bbox"],
            })
            print(f"  seated r{row}c{col}: kept={int(kept.sum())} chair={int(chair.sum())} "
                  f"seat_src={seat_src} seat_frame={seat}")
    path = OUT / "family-seated.png"
    ef.save_optimized_png(sheet, path)
    return {
        "file": "family-seated.png", "source": "family-seated.jpeg",
        "sheet_size": [frame_w * 6, frame_h * 3], "frame_size": [frame_w, frame_h],
        "cols": 6, "rows": 3, "frames": frames,
        "poses": {
            "lisa_idle": list(range(0, 6)), "ray_eat": list(range(6, 12)),
            "june_idle": list(range(12, 18)),
        },
    }


def keep_main_body(sheet_name: str, meta: dict) -> None:
    """same speck cleanup as extract_scene_extras.keep_main_body"""
    import extract_scene_extras as ex
    ex.keep_main_body(sheet_name, meta)


# ----------------------------------------------------------------------------------------------


def build_grid_from_rows(src_name: str, out_name: str, *, rows, grid_rows, frame_w, frame_h,
                         scale_div, bottom_pad_out=3, anchor_mode="feet",
                         centre_bottom_anchor=False) -> dict:
    """Slice the given rows (list, in order) of a 4-col source image into a sheet."""
    im = Image.open(SRC / src_name).convert("RGB")
    arr = np.array(im)
    h, w, _ = arr.shape
    cw, ch = w // 4, h // grid_rows
    bg = ef.sample_corner_bg(arr)

    sheet = Image.new("RGBA", (frame_w * 4, frame_h * len(rows)), (0, 0, 0, 0))
    frames = []
    canvas_w, canvas_h = frame_w * scale_div, frame_h * scale_div
    for ri, row in enumerate(rows):
        for col in range(4):
            cell = arr[row * ch:(row + 1) * ch, col * cw:(col + 1) * cw]
            rgba, fg = cell_fg(cell, bg)
            if centre_bottom_anchor:
                ys, xs = np.where(fg)
                src_ax = int(np.median(xs))
                src_ay = int(ys.max()) if len(ys) else canvas_h - 1
                x0, x1 = int(xs.min()), int(xs.max())
                y0, y1 = int(ys.min()), int(ys.max())
                dx = canvas_w // 2 - src_ax
                dy = (canvas_h - bottom_pad_out * scale_div) - src_ay
                src_im = Image.fromarray(rgba)
                crop = src_im.crop((x0, y0, x1 + 1, y1 + 1))
                aligned = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
                aligned.paste(crop, (x0 + dx, y0 + dy), crop)
                frame_im = aligned.resize((frame_w, frame_h), Image.Resampling.NEAREST)
                anchor = [canvas_w // 2 // scale_div, (canvas_h - bottom_pad_out * scale_div) // scale_div]
            else:
                frame_im, fmeta = ef.align_and_scale_frame(
                    rgba, fg, out_w=frame_w, out_h=frame_h, scale_div=scale_div,
                    anchor_mode=anchor_mode, bottom_pad_out=bottom_pad_out)
                anchor = fmeta["anchor"]
            dest_x, dest_y = col * frame_w, ri * frame_h
            sheet.paste(frame_im, (dest_x, dest_y), frame_im)
            frames.append({"index": ri * 4 + col, "rect": [dest_x, dest_y, frame_w, frame_h],
                           "anchor": anchor})
    path = OUT / out_name
    ef.save_optimized_png(sheet, path)
    print(f"{out_name}: {path.stat().st_size} bytes")
    return {"file": out_name, "source": src_name,
            "sheet_size": [frame_w * 4, frame_h * len(rows)],
            "frame_size": [frame_w, frame_h], "cols": 4, "rows": len(rows),
            "frames": frames}


def visible_heights(meta: dict) -> list:
    """per-frame visible fg heights in frame pixels"""
    im = np.array(Image.open(OUT / meta["file"]).convert("RGBA"))
    out = []
    for f in meta["frames"]:
        x, y, w, h = f["rect"]
        alpha = im[y:y + h, x:x + w, 3] > 0
        rows = np.where(alpha.any(axis=1))[0]
        out.append(int(rows[-1] - rows[0] + 1) if len(rows) else 0)
    return out


def main() -> None:
    missing = [f for f in ("family-seated.jpeg", "family-standing.jpeg", "gus-sleeping.png", "walk-cycles.png")
               if not (SRC / f).is_file()]
    if "gus-sleeping.png" in missing:
        print("PENDING: web/assets/source/gus-sleeping.png not uploaded yet; gus_sleep sheet SKIPPED")
    for f in ("family-seated.jpeg", "family-standing.jpeg", "walk-cycles.png"):
        if f in missing:
            raise FileNotFoundError(SRC / f)

    atlas_path = OUT / "atlas.json"
    atlas = json.loads(atlas_path.read_text(encoding="utf-8"))

    # 1. chairless seated family (replaces the sheet built by extract_scene_extras.py)
    print("building chairless family-seated.png ...")
    seated = build_seated_sheet()
    keep_main_body("family-seated.png", seated)
    # keep_main_body may drop alpha specks; the stored rects/anchors/seat points are unaffected
    atlas["sheets"]["family_seated"] = seated

    # 2. poses for family_standing (frames untouched)
    atlas["sheets"]["family_standing"]["poses"] = {
        "lisa_stand": [0, 1, 2, 3], "ray_stand": [4, 5, 6, 7], "june_stand": [8, 9, 10, 11],
    }

    # 3. gus_sleep (guarded: skip with a clear message if the original is missing)
    if "gus-sleeping.png" not in missing:
        print("building gus-sleeping.png ...")
        sleep = build_grid_from_rows(
            "gus-sleeping.png", "gus-sleeping.png", rows=[0, 1], grid_rows=2,
            frame_w=86, frame_h=96, scale_div=4, bottom_pad_out=3,
            centre_bottom_anchor=True)
        sleep["poses"] = {"lying": [0, 1, 2, 3], "waking": [4, 5],
                          "sit_up": [6, 7], "recline": [4]}
        keep_main_body("gus-sleeping.png", sleep)
        atlas["sheets"]["gus_sleep"] = sleep

    # 4. walk sheets from walk-cycles.png (row 0-1 Gus, row 2-3 Ray)
    print("building walk sheets ...")
    gus_walk = build_grid_from_rows("walk-cycles.png", "gus-walking.png", rows=[0, 1], grid_rows=4,
                                    frame_w=64, frame_h=64, scale_div=4, bottom_pad_out=2)
    gus_walk["poses"] = {"walk_front": [0, 1, 2, 3], "walk_back": [4, 5, 6, 7]}
    keep_main_body("gus-walking.png", gus_walk)
    atlas["sheets"]["gus_walk"] = gus_walk

    ray_walk = build_grid_from_rows("walk-cycles.png", "ray-walking.png", rows=[2, 3], grid_rows=4,
                                    frame_w=64, frame_h=64, scale_div=4, bottom_pad_out=2)
    # row 2 col 3 (frame index 3) is a back view: excluded from walk_front, spare for walk_back
    ray_walk["poses"] = {"walk_front": [0, 1, 2], "walk_back": [4, 5, 6, 7]}
    keep_main_body("ray-walking.png", ray_walk)
    atlas["sheets"]["ray_walk"] = ray_walk

    atlas_path.write_text(json.dumps(atlas, indent=2) + "\n", encoding="utf-8")
    print("atlas.json updated:", atlas_path.stat().st_size, "bytes")

    # report visible character heights (frame px) for the handoff doc
    for key in ("family_seated", "family_standing", "gus_sleep", "gus_walk", "ray_walk"):
        if key in atlas["sheets"]:
            print(f"visible heights {key}: {visible_heights(atlas['sheets'][key])}")


if __name__ == "__main__":
    main()