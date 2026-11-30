// web/scene/speakers.js — M6: where a family member's speech bubble is anchored.
// Pure and DOM-free. Positions come from the live movement snapshot
// (room.getMovementSnapshot(), web/scene/movement.js), in room pixels.

import { roomPointToViewport } from './geometry.js';

/** Room px from the hip (seated) or the feet (standing) up to just above the head. */
export const SEATED_SPEAKER_DY = -116;
export const STANDING_SPEAKER_DY = -208;

/** Is this character holding still (not walking, not half way onto a chair)? */
export function isSpeakerSteady(id, snapshot) {
  const c = snapshot && snapshot[id];
  if (!c || typeof c !== 'object') return false;
  if (c.moving) return false;
  if (c.phase === 'sit_down' || c.phase === 'stand_up' || c.phase === 'to_chair' || c.phase === 'to_tv') return false;
  return true;
}

/** Point right above a family member's head in room space, or null when unknown. */
export function familySpeakerAnchor(id, snapshot) {
  const c = snapshot && snapshot[id];
  if (!c || typeof c !== 'object') return null;
  const seated = c.pose === 'sit';
  const x = seated ? c.seatX : c.x;
  const y = seated ? c.seatY : c.y;
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  return { x: Math.round(x), y: Math.round(y + (seated ? SEATED_SPEAKER_DY : STANDING_SPEAKER_DY)) };
}

/**
 * Viewport placement for a speaker's bubble: the anchor in viewport px and whether the
 * speaker's head is on screen (a phone shows only a slice of the room).
 */
export function speakerViewportAnchor(id, snapshot, layout, panX = 0, panY = 0, { marginX = 28, marginTop = 56 } = {}) {
  const anchor = familySpeakerAnchor(id, snapshot);
  if (!anchor || !layout) return { x: 0, y: 0, onScreen: false };
  const pt = roomPointToViewport(anchor.x, anchor.y, layout, panX, panY);
  // The head itself (a little below the anchor) must be visible, with room for a bubble above.
  const onScreen =
    pt.x >= marginX && pt.x <= layout.viewportW - marginX && pt.y >= marginTop && pt.y <= layout.viewportH - 40;
  return { x: pt.x, y: pt.y, onScreen };
}

/** Can this family member speak right now (steady and visible)? */
export function isSpeakerAvailable(id, snapshot, layout, panX = 0, panY = 0) {
  return isSpeakerSteady(id, snapshot) && speakerViewportAnchor(id, snapshot, layout, panX, panY).onScreen;
}
