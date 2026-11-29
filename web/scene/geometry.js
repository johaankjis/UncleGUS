// web/scene/geometry.js
// Pure, DOM-free layout math for the immersive room scene. Everything here is
// unit-testable: how the 1376x768 room canvas covers the viewport, how room
// coordinates map to viewport coordinates, panning (phone), and HUD status text.

import { ROOM_WIDTH, ROOM_HEIGHT } from '../room.js';

/**
 * Cover-fit layout of the 1376x768 room inside a viewport.
 * scale = max(vw/rw, vh/rh) guarantees drawnW >= vw AND drawnH >= vh
 * (no letterbox bars ever).
 */
export function computeStageLayout(viewportW, viewportH, roomW = ROOM_WIDTH, roomH = ROOM_HEIGHT) {
  const vw = Math.max(1, Number(viewportW) || 1);
  const vh = Math.max(1, Number(viewportH) || 1);
  const scale = Math.max(vw / roomW, vh / roomH);
  const drawnW = roomW * scale;
  const drawnH = roomH * scale;
  const baseOffsetX = (vw - drawnW) / 2;
  const baseOffsetY = (vh - drawnH) / 2;
  return {
    viewportW: vw,
    viewportH: vh,
    roomW,
    roomH,
    scale,
    drawnW,
    drawnH,
    baseOffsetX,
    baseOffsetY,
    maxPanX: Math.max(0, (drawnW - vw) / 2),
    maxPanY: Math.max(0, (drawnH - vh) / 2),
  };
}

/** Clamp pan offsets to what the cover layout actually allows. */
export function clampPan(panX, panY, layout) {
  const maxX = layout.maxPanX;
  const maxY = layout.maxPanY;
  // Normalize -0 to 0 so strict comparisons and JSON snapshots stay clean.
  const norm = (v) => (Object.is(v, -0) ? 0 : v);
  return {
    x: norm(Math.min(maxX, Math.max(-maxX, Number(panX) || 0))),
    y: norm(Math.min(maxY, Math.max(-maxY, Number(panY) || 0))),
  };
}

/** Map a room-space point to viewport coordinates for a given pan. */
export function roomPointToViewport(roomX, roomY, layout, panX = 0, panY = 0) {
  return {
    x: layout.baseOffsetX + panX + roomX * layout.scale,
    y: layout.baseOffsetY + panY + roomY * layout.scale,
  };
}

/** Map a room-space rect to a viewport rect (CSS left/top/width/height). */
export function roomRectToViewport(rect, layout, panX = 0, panY = 0) {
  const tl = roomPointToViewport(rect.x, rect.y, layout, panX, panY);
  return {
    left: tl.x,
    top: tl.y,
    width: rect.w * layout.scale,
    height: rect.h * layout.scale,
  };
}

/** Pan (clamped) so that a room point lands at the viewport center. */
export function panToRoomPoint(roomX, roomY, layout) {
  return clampPan(
    layout.viewportW / 2 - layout.baseOffsetX - roomX * layout.scale,
    layout.viewportH / 2 - layout.baseOffsetY - roomY * layout.scale,
    layout
  );
}

/**
 * Minimal pan (clamped) that makes `rect` fully visible in the viewport,
 * starting from the current pan. Each axis keeps the current pan when the
 * rect is already visible and otherwise shifts by the minimum needed amount.
 */
export function panForRect(rect, layout, curPanX = 0, curPanY = 0) {
  const left = layout.baseOffsetX + curPanX + rect.x * layout.scale;
  const right = left + rect.w * layout.scale;
  const top = layout.baseOffsetY + curPanY + rect.y * layout.scale;
  const bottom = top + rect.h * layout.scale;

  let panX = curPanX;
  let panY = curPanY;
  if (left < 0) panX = curPanX - left;
  else if (right > layout.viewportW) panX = curPanX + (layout.viewportW - right);
  if (top < 0) panY = curPanY - top;
  else if (bottom > layout.viewportH) panY = curPanY + (layout.viewportH - bottom);

  return clampPan(panX, panY, layout);
}

/** Check whether a rect is fully visible under the given pan. */
export function rectVisibleWithPan(rect, layout, panX, panY) {
  const r = roomRectToViewport(rect, layout, panX, panY);
  return (
    r.left >= -0.5 &&
    r.top >= -0.5 &&
    r.left + r.width <= layout.viewportW + 0.5 &&
    r.top + r.height <= layout.viewportH + 0.5
  );
}

/** Truncate long speech text gracefully at a word boundary. */
export function truncateSpeech(text, maxChars = 150) {
  const t = String(text || '').trim();
  if (t.length <= maxChars) return t;
  const cut = t.slice(0, maxChars);
  const lastSpace = cut.lastIndexOf(' ');
  return `${(lastSpace > maxChars * 0.6 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`;
}

/**
 * Pure HUD status derivation from the view model + connection snapshot.
 * kind: 'live' | 'connecting' | 'getting_up' | 'wake'
 */
export function computeHudStatus(vm, connection) {
  const conn = connection || { state: 'connecting' };
  const pollMode = conn.pollMode || null;
  const isDrowsy = Boolean(vm && vm.isDrowsy);

  if (conn.state === 'getting_up') {
    return { kind: 'getting_up', text: 'Gus is getting up...', dim: true, wake: false };
  }
  if (pollMode === 'drowsy_paused' || pollMode === 'idle_stopped' || isDrowsy) {
    return { kind: 'wake', text: 'Zzz — click to wake', dim: true, wake: true };
  }
  if (conn.state === 'connecting') {
    return { kind: 'connecting', text: 'Waking the Sprite...', dim: true, wake: false };
  }
  return {
    kind: 'live',
    text: conn.isMock ? 'Offline demo' : 'Live',
    dim: false,
    wake: false,
  };
}
