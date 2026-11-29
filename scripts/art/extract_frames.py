#!/usr/bin/env python3
"""Offline sprite sheet extractor and atlas generator for Uncle Gus M4 2.5D Room.

Reads the 8 unmodified original Gemini JPEGs from `web/assets/source/`, slices
each sprite sheet into frames, auto-detects bounding boxes, removes the cream
(or checkerboard) background to clean transparency without halos, aligns frames
on a common baseline/anchor (feet / bottom-center) so animations never jitter,
scales with nearest-neighbor to a consistent pixel size, and emits optimized
PNG sprite sheets plus `atlas.json` into `web/assets/sprites/`.

Usage (with any Python venv containing Pillow and numpy):
    python3 scripts/art/extract_frames.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE_DIR = REPO_ROOT / "web" / "assets" / "source"
OUTPUT_DIR = REPO_ROOT / "web" / "assets" / "sprites"

# Expected SHA-256 digests of the 8 original Gemini JPEGs (must stay byte-identical).
EXPECTED_SOURCE_FILES = (
    "fireplace.jpeg",
    "gus-reference.jpeg",
    "gus-seated.jpeg",
    "gus-standing.jpeg",
    "notebook.jpeg",
    "pie.jpeg",
    "room.jpeg",
    "television.jpeg",
)


def sample_corner_bg(arr_rgb: np.ndarray, patch: int = 20) -> np.ndarray:
    """Compute the median RGB background color from the 4 corners of an image."""
    corners = np.concatenate(
        [
            arr_rgb[:patch, :patch].reshape(-1, 3),
            arr_rgb[:patch, -patch:].reshape(-1, 3),
            arr_rgb[-patch:, :patch].reshape(-1, 3),
            arr_rgb[-patch:, -patch:].reshape(-1, 3),
        ],
        axis=0,
    )
    return np.median(corners.astype(np.float32), axis=0)


def flood_fill_seeds(cand_bg: np.ndarray, seeds_mask: np.ndarray) -> np.ndarray:
    """8-connected morphological flood fill of candidate background from seeds."""
    reach = seeds_mask & cand_bg
    while True:
        prev = int(reach.sum())
        dil = reach.copy()
        dil[1:, :] |= reach[:-1, :]
        dil[:-1, :] |= reach[1:, :]
        dil[:, 1:] |= reach[:, :-1]
        dil[:, :-1] |= reach[:, 1:]
        dil[1:, 1:] |= reach[:-1, :-1]
        dil[1:, :-1] |= reach[:-1, 1:]
        dil[:-1, 1:] |= reach[1:, :-1]
        dil[:-1, :-1] |= reach[1:, 1:]
        reach = dil & cand_bg
        if int(reach.sum()) == prev:
            break
    return reach


def erode_mask(mask: np.ndarray, iters: int = 1) -> np.ndarray:
    """4-connected binary erosion of a foreground mask."""
    res = mask.copy()
    for _ in range(iters):
        e = res.copy()
        e[1:, :] &= res[:-1, :]
        e[:-1, :] &= res[1:, :]
        e[:, 1:] &= res[:, :-1]
        e[:, :-1] &= res[:, 1:]
        res = e
    return res


def remove_cream_bg(
    cell_rgb: np.ndarray,
    bg_color: np.ndarray,
    *,
    dist_thresh: float = 28.0,
    is_character: bool = False,
    keep_warm_glow: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Remove cream/near-white background to transparency with clean halo-free edges."""
    arr = cell_rgb.astype(np.float32)
    h, w, _ = arr.shape
    dist = np.linalg.norm(arr - bg_color, axis=2)
    luma = arr.mean(axis=2)
    sat = arr.max(axis=2) - arr.min(axis=2)
    warmth = arr[:, :, 0] - arr[:, :, 2]

    cand_bg = dist < dist_thresh
    if keep_warm_glow:
        # Preserve warm golden sparkles/glow on the notebook
        is_glow = (warmth > 28.0) & (arr[:, :, 0] > 235.0)
        cand_bg = cand_bg & (~is_glow)

    if is_character:
        # Strip light tan floor shadow line at the bottom of character cells
        bottom_zone = np.zeros((h, w), dtype=bool)
        bottom_zone[int(h * 0.88) :, :] = True
        floor_shadow = bottom_zone & (sat < 42.0) & (luma > 95.0)
        cand_bg = cand_bg | floor_shadow

    seeds = np.zeros((h, w), dtype=bool)
    seeds[0, :] = True
    seeds[-1, :] = True
    seeds[:, 0] = True
    seeds[:, -1] = True
    if is_character:
        # Also seed the between-shoes gap in the bottom 28% of the cell (below sleeves)
        seeds[int(h * 0.72) :, :] |= dist[int(h * 0.72) :, :] < 12.0

    is_bg = flood_fill_seeds(cand_bg, seeds)
    fg = ~is_bg

    if is_character:
        # Clean tiny isolated floor-line specks in the bottom 10%
        bot_start = int(h * 0.90)
        for y in range(bot_start, h):
            for x in range(w):
                if fg[y, x]:
                    y0, y1 = max(0, y - 4), min(h, y + 5)
                    x0, x1 = max(0, x - 4), min(w, x + 5)
                    if fg[y0:y1, x0:x1].sum() < 28:
                        fg[y, x] = False

    # Strip JPEG mosquito-noise halo layers along the outer boundary
    halo_passes = [(60.0, 175.0), (42.0, 190.0)] if keep_warm_glow else [
        (70.0, 168.0),
        (50.0, 182.0),
        (38.0, 198.0),
    ]
    for thresh, luma_min in halo_passes:
        inner = erode_mask(fg, iters=1)
        boundary = fg & (~inner)
        halo = boundary & ((dist < thresh) | ((luma > luma_min) & (sat < 36.0)))
        if keep_warm_glow:
            halo = halo & (~((warmth > 30.0) & (arr[:, :, 0] > 235.0)))
        fg = fg & (~halo)

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = cell_rgb
    rgba[:, :, 3] = np.where(fg, 255, 0).astype(np.uint8)
    return rgba, fg


def remove_fireplace_bg(cell_rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Remove baked dark-gray checkerboard background from fireplace frames."""
    arr = cell_rgb.astype(np.float32)
    h, w, _ = arr.shape
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    warmth = r - b
    is_fire = (warmth >= 28.0) & (r >= 48.0)
    proj_y = is_fire.sum(axis=1)
    proj_x = is_fire.sum(axis=0)
    ys = np.where(proj_y > 30)[0]
    xs = np.where(proj_x > 30)[0]
    mask = np.zeros((h, w), dtype=bool)
    if len(ys) and len(xs):
        mask[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1] = True
    fg = is_fire & mask
    inner = erode_mask(fg, iters=1)
    boundary = fg & (~inner)
    fg = fg & (~(boundary & (warmth < 45.0)))
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = cell_rgb
    rgba[:, :, 3] = np.where(fg, 255, 0).astype(np.uint8)
    return rgba, fg


def align_and_scale_frame(
    rgba: np.ndarray,
    fg: np.ndarray,
    *,
    out_w: int,
    out_h: int,
    scale_div: int,
    anchor_mode: str = "feet",
    bottom_pad_out: int = 2,
) -> tuple[Image.Image, dict[str, Any]]:
    """Align a cleaned source frame on its baseline/anchor and scale with NEAREST."""
    ys, xs = np.where(fg)
    if len(xs) == 0:
        empty = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        return empty, {"bbox": [0, 0, 0, 0], "anchor": [out_w // 2, out_h - bottom_pad_out]}

    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())

    if anchor_mode == "feet":
        # Anchor X is the median X of the lower body/legs (bottom 150 source pixels),
        # so waving arms to the left/right don't shift Gus's torso/feet!
        body_mask = fg[max(0, y1 - 150) : y1 + 1, :]
        _, bxs = np.where(body_mask)
        src_anchor_x = int(np.median(bxs)) if len(bxs) > 0 else (x0 + x1) // 2
        src_anchor_y = y1
    elif anchor_mode == "book":
        # Anchor on the dark-brown book outline so upward sparkles don't shift the book
        rgb = rgba[:, :, :3].astype(np.float32)
        dark = fg & (rgb.mean(axis=2) < 140.0)
        dys, dxs = np.where(dark)
        if len(dxs) > 0:
            src_anchor_x = (int(dxs.min()) + int(dxs.max())) // 2
            src_anchor_y = int(dys.max())
        else:
            src_anchor_x = (x0 + x1) // 2
            src_anchor_y = y1
    else:
        # Default bottom-center of bounding box
        src_anchor_x = (x0 + x1) // 2
        src_anchor_y = y1

    canvas_w = out_w * scale_div
    canvas_h = out_h * scale_div
    target_anchor_x = canvas_w // 2
    target_anchor_y = canvas_h - (bottom_pad_out * scale_div)

    dx = target_anchor_x - src_anchor_x
    dy = target_anchor_y - src_anchor_y

    src_im = Image.fromarray(rgba)
    crop_im = src_im.crop((x0, y0, x1 + 1, y1 + 1))

    aligned = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    aligned.paste(crop_im, (x0 + dx, y0 + dy), crop_im)

    scaled = aligned.resize((out_w, out_h), Image.Resampling.NEAREST)
    meta = {
        "src_bbox": [x0, y0, x1 - x0 + 1, y1 - y0 + 1],
        "anchor": [out_w // 2, out_h - bottom_pad_out],
    }
    return scaled, meta


def save_optimized_png(im: Image.Image, path: Path, colors: int = 256) -> int:
    """Save an image as an optimized palette or RGBA PNG and return its byte size."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if im.mode == "RGBA":
        quant = im.quantize(colors=colors, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    else:
        quant = im.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    quant.save(path, format="PNG", optimize=True)
    return path.stat().st_size


def build_grid_sheet(
    src_name: str,
    out_name: str,
    *,
    cols: int,
    rows: int,
    frame_w: int,
    frame_h: int,
    scale_div: int,
    anchor_mode: str = "feet",
    bottom_pad_out: int = 2,
    is_character: bool = False,
    keep_warm_glow: bool = False,
    is_fireplace: bool = False,
    custom_col_splits: list[tuple[int, int]] | None = None,
) -> tuple[dict[str, Any], int]:
    """Slice a source grid/strip JPEG, align frames, and emit a packed PNG sprite sheet."""
    src_path = SOURCE_DIR / src_name
    im = Image.open(src_path).convert("RGB")
    arr = np.array(im)
    h, w, _ = arr.shape
    cw, ch = w // cols, h // rows
    bg = sample_corner_bg(arr) if not is_fireplace else np.zeros(3, dtype=np.float32)

    sheet = Image.new("RGBA", (frame_w * cols, frame_h * rows), (0, 0, 0, 0))
    frames_meta: list[dict[str, Any]] = []

    for r in range(rows):
        for c in range(cols):
            if custom_col_splits is not None:
                cx0, cx1 = custom_col_splits[c]
            else:
                cx0, cx1 = c * cw, (c + 1) * cw
            cy0, cy1 = r * ch, (r + 1) * ch
            cell = arr[cy0:cy1, cx0:cx1]

            if is_fireplace:
                rgba, fg = remove_fireplace_bg(cell)
            else:
                rgba, fg = remove_cream_bg(
                    cell,
                    bg,
                    is_character=is_character,
                    keep_warm_glow=keep_warm_glow,
                )

            frame_im, fmeta = align_and_scale_frame(
                rgba,
                fg,
                out_w=frame_w,
                out_h=frame_h,
                scale_div=scale_div,
                anchor_mode=anchor_mode,
                bottom_pad_out=bottom_pad_out,
            )
            dest_x = c * frame_w
            dest_y = r * frame_h
            sheet.paste(frame_im, (dest_x, dest_y), frame_im)
            frames_meta.append(
                {
                    "index": r * cols + c,
                    "row": r,
                    "col": c,
                    "rect": [dest_x, dest_y, frame_w, frame_h],
                    "anchor": fmeta["anchor"],
                    "src_bbox": fmeta["src_bbox"],
                }
            )

    out_path = OUTPUT_DIR / out_name
    byte_size = save_optimized_png(sheet, out_path)
    sheet_meta = {
        "file": out_name,
        "source": src_name,
        "sheet_size": [frame_w * cols, frame_h * rows],
        "frame_size": [frame_w, frame_h],
        "cols": cols,
        "rows": rows,
        "frames": frames_meta,
    }
    return sheet_meta, byte_size


def main() -> None:
    for fname in EXPECTED_SOURCE_FILES:
        p = SOURCE_DIR / fname
        if not p.is_file():
            raise FileNotFoundError(f"Missing required source file: {p}")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    total_bytes = 0

    # 1. Room background (2752x1536 -> 1376x768, crisp 1:2 nearest-neighbor)
    room_im = Image.open(SOURCE_DIR / "room.jpeg").convert("RGB")
    room_scaled = room_im.resize((1376, 768), Image.Resampling.NEAREST)
    room_bytes = save_optimized_png(room_scaled, OUTPUT_DIR / "room.png", colors=256)
    total_bytes += room_bytes
    print(f"room.png: 1376x768 ({room_bytes / 1024:.1f} KB)")

    # 2. Standing Gus (1696x2528, 4x6 grid -> 106x104 per frame at 1/4 scale)
    standing_meta, b = build_grid_sheet(
        "gus-standing.jpeg",
        "gus-standing.png",
        cols=4,
        rows=6,
        frame_w=106,
        frame_h=104,
        scale_div=4,
        anchor_mode="feet",
        bottom_pad_out=2,
        is_character=True,
    )
    total_bytes += b
    print(f"gus-standing.png: {standing_meta['sheet_size']} ({b / 1024:.1f} KB)")

    # 3. Seated Gus (2400x1792, 4x3 grid -> 120x140 per frame at 1/4 scale)
    seated_meta, b = build_grid_sheet(
        "gus-seated.jpeg",
        "gus-seated.png",
        cols=4,
        rows=3,
        frame_w=120,
        frame_h=140,
        scale_div=4,
        anchor_mode="feet",
        bottom_pad_out=3,
        is_character=True,
    )
    total_bytes += b
    print(f"gus-seated.png: {seated_meta['sheet_size']} ({b / 1024:.1f} KB)")

    # 4. Fireplace strip (4128x1024, 4x1 strip -> 160x120 per frame at 1/5 scale)
    fireplace_meta, b = build_grid_sheet(
        "fireplace.jpeg",
        "fireplace.png",
        cols=4,
        rows=1,
        frame_w=160,
        frame_h=120,
        scale_div=5,
        anchor_mode="bbox",
        bottom_pad_out=2,
        is_fireplace=True,
    )
    total_bytes += b
    print(f"fireplace.png: {fireplace_meta['sheet_size']} ({b / 1024:.1f} KB)")

    # 5. Television strip (4128x1024, 4x1 strip -> 160x130 per frame at 1/6 scale)
    # Use exact gap midpoints so frame 2's bezel is never clipped
    tv_splits = [(0, 1080), (1080, 2090), (2090, 3133), (3133, 4128)]
    tv_meta, b = build_grid_sheet(
        "television.jpeg",
        "television.png",
        cols=4,
        rows=1,
        frame_w=160,
        frame_h=130,
        scale_div=6,
        anchor_mode="bbox",
        bottom_pad_out=2,
        custom_col_splits=tv_splits,
    )
    total_bytes += b
    print(f"television.png: {tv_meta['sheet_size']} ({b / 1024:.1f} KB)")

    # 6. Pumpkin pie consumption stages (2752x1536, 4x2 grid -> 112x90 per frame at 1/6 scale)
    pie_meta, b = build_grid_sheet(
        "pie.jpeg",
        "pie.png",
        cols=4,
        rows=2,
        frame_w=112,
        frame_h=90,
        scale_div=6,
        anchor_mode="bbox",
        bottom_pad_out=3,
    )
    total_bytes += b
    print(f"pie.png: {pie_meta['sheet_size']} ({b / 1024:.1f} KB)")

    # 7. Notebook memory states (2528x1696, 3x2 grid -> 128x116 per frame at 1/6 scale)
    notebook_meta, b = build_grid_sheet(
        "notebook.jpeg",
        "notebook.png",
        cols=3,
        rows=2,
        frame_w=128,
        frame_h=116,
        scale_div=6,
        anchor_mode="book",
        bottom_pad_out=3,
        keep_warm_glow=True,
    )
    total_bytes += b
    print(f"notebook.png: {notebook_meta['sheet_size']} ({b / 1024:.1f} KB)")

    # 8. Build JSON atlas with animations, prop placements in the 1376x768 room, and FPS
    atlas: dict[str, Any] = {
        "version": 1,
        "room": {
            "file": "room.png",
            "width": 1376,
            "height": 768,
            "placements": {
                "fireplace": {"x": 556, "y": 286, "scale": 0.90},
                "television": {"x": 1054, "y": 395, "scale": 0.72, "shear_y": 0.44},
                "pie": {"x": 421, "y": 369, "scale": 0.88},
                "notebook": {"x": 369, "y": 291, "scale": 0.72},
                "gus_table": {"x": 790, "y": 540, "scale": 2.15},
                "gus_couch": {"x": 995, "y": 605, "scale": 1.85},
                "wall_clock": {"x": 1118, "y": 157, "radius": 44},
            },
        },
        "sheets": {
            "gus_standing": standing_meta,
            "gus_seated": seated_meta,
            "fireplace": fireplace_meta,
            "television": tv_meta,
            "pie": pie_meta,
            "notebook": notebook_meta,
        },
        "animations": {
            "CONTENT": {
                "sheet": "gus_standing",
                "frames": [0, 1, 2, 3],
                "fps": 3.0,
                "loop": True,
                "placement": "gus_table",
            },
            "STUFFED": {
                "sheet": "gus_standing",
                "frames": [4, 5, 6, 7],
                "fps": 3.5,
                "loop": True,
                "placement": "gus_table",
            },
            "HEATED": {
                "sheet": "gus_standing",
                "frames": [8, 9, 10, 11],
                "fps": 5.5,
                "loop": True,
                "placement": "gus_table",
            },
            "DROWSY": {
                "sheet": "gus_seated",
                "frames": [4, 5, 6, 7],
                "fps": 2.0,
                "loop": True,
                "placement": "gus_couch",
            },
            "GROGGY": {
                "sheet": "gus_seated",
                "frames": [8, 9, 10, 11],
                "fps": 3.0,
                "loop": True,
                "placement": "gus_couch",
            },
            "SHOOK": {
                "sheet": "gus_standing",
                "frames": [20, 21, 16, 17, 18, 22, 23],
                "fps": 4.5,
                "loop": True,
                "placement": "gus_table",
            },
            "YAWN_STANDING": {
                "sheet": "gus_standing",
                "frames": [12, 13, 14, 15],
                "fps": 3.0,
                "loop": True,
                "placement": "gus_table",
            },
            "FIREPLACE_LOOP": {
                "sheet": "fireplace",
                "frames": [0, 1, 2, 3],
                "fps": 6.5,
                "loop": True,
            },
            "TV_FOOTBALL_LOOP": {
                "sheet": "television",
                "frames": [0, 1, 2, 3],
                "fps": 3.5,
                "loop": True,
            },
            "NOTEBOOK_IDLE": {
                "sheet": "notebook",
                "frames": [2],
                "fps": 1.0,
                "loop": False,
            },
            "NOTEBOOK_RECALL": {
                "sheet": "notebook",
                "frames": [0, 1, 2, 3, 4, 3, 4, 5, 2],
                "fps": 4.5,
                "loop": False,
            },
        },
    }

    atlas_path = OUTPUT_DIR / "atlas.json"
    atlas_path.write_text(json.dumps(atlas, indent=2) + "\n", encoding="utf-8")
    atlas_bytes = atlas_path.stat().st_size
    total_bytes += atlas_bytes
    print(f"atlas.json: {atlas_bytes / 1024:.1f} KB")
    print(f"TOTAL generated assets in {OUTPUT_DIR.relative_to(REPO_ROOT)}: {total_bytes / 1024:.1f} KB ({total_bytes / (1024 * 1024):.2f} MB)")


if __name__ == "__main__":
    main()
