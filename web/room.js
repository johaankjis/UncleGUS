// web/room.js
// Pure logic + Canvas 2D renderer for Uncle Gus M4 2.5D Pixel-Art Thanksgiving Room.
// Pure functions are exported at the top so `node --test web/tests/` can verify
// mood->animation mapping, stomach->pie stage, rollback->VHS trigger edge detection,
// and memory-recall notebook trigger without a DOM.

import { MOODS, clamp } from './state_view.js';
import { SEATS, OCCLUDERS, SCALES, TARGET_HEIGHT, buildDrawOrder } from './scene/world.js';
import {
  createMovement,
  walkFrame,
  walkBob,
  GUS_STRIDE,
  GUS_SIT_SWITCH,
  RAY_STRIDE,
  WAKING_MS,
} from './scene/movement.js';
import { ASSET_RETRY, assetRetryDelay, createAssetLoader } from './asset_loader.js';

export const PIE_STAGES = 8; // Stages 0..7 (0 = full pie, 7 = empty crumbs)
// pie.jpeg is not drawn in eating order: frame 5 is the whole pie cut into slices and
// frame 4 already has two slices gone. Map consumption stage -> pie.png frame index.
export const PIE_FRAME_ORDER = Object.freeze([0, 5, 1, 2, 3, 4, 6, 7]);
export const VHS_DURATION_MS = 1800; // Duration of the active VHS rewind climax
export const VHS_REDUCED_DURATION_MS = 900; // Shorter, toned-down duration when prefers-reduced-motion
export const NOTEBOOK_RECALL_DURATION_MS = 2600; // Duration of notebook open/glow/flip sequence

/**
 * Pure mapping from Gus's state (`mood` and `activity`) to the sprite animation descriptor.
 * - DROWSY and GROGGY (or activity `on_couch` / `waking`) sit on the couch (`gus_couch`).
 *   The sofa is seen from BEHIND (the backrest faces the camera, the seat faces the TV),
 *   so they use ONLY the rear-facing frames of `gus_rear`: 0 (back view), 3 (back view,
 *   head turn), 11 (back view, arms up cheering). Front-facing frames (1,2,4-10) must
 *   never appear on the couch, and `gus_seated` is never mixed into couch animations.
 * - CONTENT, STUFFED, HEATED, SHOOK use distinct rows of `gus_standing` at `gus_table`.
 */
export function selectGusAnimation(state = {}) {
  const s = state && typeof state === 'object' ? state : {};
  const rawMood = typeof s.mood === 'string' && MOODS.includes(s.mood) ? s.mood : 'CONTENT';
  const activity = typeof s.activity === 'string' ? s.activity : '';

  if (rawMood === 'DROWSY' || activity === 'on_couch') {
    return {
      key: 'DROWSY',
      mood: rawMood,
      sheet: 'gus_rear',
      row: 0,
      // Asleep on the sofa, seen from behind: single back-view frame. The slow 1-room-pixel
      // breathing bob (~3 s period) and the drifting pixel "Z" glyphs are drawn by the renderer.
      frames: [0],
      fps: 2.0,
      placement: 'gus_couch',
      isSeated: true,
    };
  }

  if (rawMood === 'GROGGY' || activity === 'waking') {
    return {
      key: 'GROGGY',
      mood: rawMood,
      sheet: 'gus_rear',
      row: 0,
      // "Watching TV" from behind: mostly back view (frame 0), a head turn (frame 3),
      // then arms up cheering (frame 11) — 2 fps loop, rear-facing frames only.
      frames: [0, 0, 0, 0, 3, 0, 0, 0, 11, 11],
      fps: 2.0,
      placement: 'gus_couch',
      isSeated: true,
    };
  }

  switch (rawMood) {
    case 'STUFFED':
      return {
        key: 'STUFFED',
        mood: 'STUFFED',
        sheet: 'gus_standing',
        row: 1,
        frames: [4, 5, 6, 7],
        fps: 3.5,
        placement: 'gus_table',
        isSeated: false,
      };
    case 'HEATED':
      return {
        key: 'HEATED',
        mood: 'HEATED',
        sheet: 'gus_standing',
        row: 2,
        frames: [8, 9, 10, 11],
        fps: 5.5,
        placement: 'gus_table',
        isSeated: false,
      };
    case 'SHOOK':
      return {
        key: 'SHOOK',
        mood: 'SHOOK',
        sheet: 'gus_standing',
        row: 5,
        // Combines startled/gasping (row 5: 20,21) and crying/wiping tears (row 4: 16,17,18) + realization (22,23)
        frames: [20, 21, 16, 17, 18, 22, 23],
        fps: 4.5,
        placement: 'gus_table',
        isSeated: false,
      };
    case 'CONTENT':
    default:
      return {
        key: 'CONTENT',
        mood: 'CONTENT',
        sheet: 'gus_standing',
        row: 0,
        frames: [0, 1, 2, 3],
        fps: 3.0,
        placement: 'gus_table',
        isSeated: false,
      };
  }
}

/**
 * Pure per-mood animation for Gus STANDING AT THE TABLE (M4C). The four table moods
 * keep their existing animations; GROGGY (just back from the sofa) and a DROWSY Gus
 * who has not left yet use the standing yawn row instead of any couch frames.
 */
/**
 * Pure per-mood animation for Gus SEATED on his dining chair (CONTENT, STUFFED, GROGGY).
 * The chair's backrest is on the camera side and he faces the table, so only his BACK is
 * ever shown: `frames` are pose keys of SEATS.gus_table.frames on the `gus_rear` sheet
 * ('sit' = back view, 'stretch' = back view with both arms thrown up), never a front
 * frame. The mood reads through the breathing (`breatheMs` period, `breathePx` depth):
 * CONTENT breathes easily, STUFFED slow and heavy, GROGGY stretches every few seconds.
 * During the VHS rewind he stays in the chair and throws his arms up (startled).
 */
export const GUS_DINE_SHEET = 'gus_rear';
export const GUS_DINE_REWIND_POSE = 'stretch'; // startled in his chair, seen from behind
export function selectGusDineAnimation(mood) {
  const base = { mood, sheet: GUS_DINE_SHEET, view: 'back', placement: 'gus_table', isSeated: true };
  if (mood === 'STUFFED') {
    return { ...base, key: 'STUFFED', frames: ['sit'], fps: 1, breatheMs: 5200, breathePx: 2 };
  }
  if (mood === 'GROGGY') {
    return {
      ...base,
      key: 'GROGGY',
      frames: ['sit', 'sit', 'sit', 'sit', 'sit', 'stretch', 'stretch', 'sit'],
      fps: 1.1,
      breatheMs: 4200,
      breathePx: 1,
    };
  }
  return { ...base, key: 'CONTENT', frames: ['sit'], fps: 1, breatheMs: 3200, breathePx: 1 };
}

/** Pure seated breathing offset (room px, 0 or negative = chest rises) for a dine animation. */
export function gusDineBreathe(anim, nowMs) {
  const period = anim?.breatheMs > 0 ? anim.breatheMs : 3200;
  const depth = anim?.breathePx > 0 ? anim.breathePx : 1;
  const lift = Math.round(((1 - Math.cos((nowMs * Math.PI * 2) / period)) / 2) * depth);
  return lift === 0 ? 0 : -lift;
}

export function selectGusTableAnimation(mood) {
  if (mood === 'GROGGY' || mood === 'DROWSY') {
    return {
      key: mood,
      mood,
      sheet: 'gus_standing',
      row: 3,
      frames: [12, 13, 14, 15],
      fps: 2.5,
      placement: 'gus_table',
      isSeated: false,
    };
  }
  return selectGusAnimation({ mood, activity: 'at_table' });
}

/**
 * M4D cache-busting: the `?v=<build id>` query this module was loaded with (see
 * web/index.html), reused for the sprite sheets and atlas.json so code and art always
 * come from the same deploy. Empty when the module was loaded without a version.
 */
export function assetVersionQuery(moduleUrl = import.meta.url) {
  try {
    const v = new URL(moduleUrl).searchParams.get('v');
    return v ? `?v=${encodeURIComponent(v)}` : '';
  } catch {
    return '';
  }
}

// M4C sheets delivered by Worker B. Until a sheet is listed in atlas.json the renderer
// uses the fallbacks documented next to each draw call.
export const OPTIONAL_SHEETS = Object.freeze(['gus_sleep', 'gus_walk', 'ray_walk']);
export const DEFAULT_POSES = Object.freeze({
  gus_sleep: { lying: [0, 1, 2, 3], waking: [4, 5], sit_up: [6, 7], recline: [4] },
  gus_walk: { walk_front: [0, 1, 2, 3], walk_back: [4, 5, 6, 7] },
  ray_walk: { walk_front: [0, 1, 2], walk_back: [4, 5, 6, 7] },
  family_seated: {
    lisa_idle: [0, 1, 2, 3, 4, 5],
    ray_eat: [6, 7, 8, 9, 10, 11],
    june_idle: [12, 13, 14, 15, 16, 17],
  },
  family_standing: { lisa_stand: [0, 1, 2, 3], ray_stand: [4, 5, 6, 7], june_stand: [8, 9, 10, 11] },
});

/**
 * Pure pose lookup: `atlas.sheets[sheet].poses[pose]` as a list of frame indices
 * (a list, or a {start,end} / {from,to} range), falling back to DEFAULT_POSES.
 */
export function resolvePoseFrames(atlas, sheetKey, pose) {
  const raw = atlas?.sheets?.[sheetKey]?.poses?.[pose];
  let frames = null;
  if (Array.isArray(raw)) frames = raw;
  else if (raw && Array.isArray(raw.frames)) frames = raw.frames;
  else if (raw && typeof raw === 'object') {
    const a = Number(raw.start ?? raw.from);
    const b = Number(raw.end ?? raw.to);
    if (Number.isInteger(a) && Number.isInteger(b) && b >= a) {
      frames = Array.from({ length: b - a + 1 }, (_, i) => a + i);
    }
  }
  frames = (frames || []).filter((f) => Number.isInteger(f) && f >= 0);
  if (frames.length > 0) return frames;
  return [...(DEFAULT_POSES[sheetKey]?.[pose] || [0])];
}

// Legacy family_seated sheet (chairs baked in, no per-frame `seat`): hip points in frame
// pixels and the source column range that drops the baked chair post + stray slivers.
export const LEGACY_SEAT_POINTS = Object.freeze({ lisa: [64, 104], june: [64, 106], ray_table: [68, 99] });
export const LEGACY_SEAT_CLIP_X = Object.freeze([10, 92]);

/** Pure seat (hip) point of a seated frame: `frame.seat` when present, else the legacy point. */
export function seatPointForFrame(frameMeta, seatKey) {
  const seat = frameMeta?.seat;
  if (Array.isArray(seat) && seat.length === 2 && seat.every((v) => Number.isFinite(Number(v)))) {
    return { point: [Number(seat[0]), Number(seat[1])], legacy: false };
  }
  return { point: [...(LEGACY_SEAT_POINTS[seatKey] || [60, 104])], legacy: true };
}

// Ray's eating loop on family_seated row 1 (indices into the `ray_eat` pose frames).
export const RAY_EAT_SEQUENCE = Object.freeze([0, 1, 2, 3, 2, 3, 1, 0, 0, 4, 5, 4, 5, 0]);
export const RAY_EAT_FPS = 2.2;
// Fallback when gus_sleep is missing: a standing frame rotated to lie along the sofa.
export const FALLBACK_LIE_ANGLE = 1.15; // radians clockwise: head toward the upper right

/**
 * Pure mapping from stomach fullness (`vitals.stomach` in 0..1, or `raw.stomach_pct` in 0..100)
 * to pumpkin pie stage index in `0..7` (`pie.png`).
 * Fuller stomach = more pie eaten (stage 0 is full pie, stage 7 is empty plate with crumbs).
 */
export function mapStomachToPieStage(stomachInput) {
  let ratio = 0;
  if (stomachInput && typeof stomachInput === 'object') {
    const v = stomachInput.vitals?.stomach;
    const pct = stomachInput.raw?.stomach_pct;
    if (v !== undefined && Number.isFinite(Number(v))) {
      ratio = Number(v);
    } else if (pct !== undefined && Number.isFinite(Number(pct))) {
      ratio = Number(pct) / 100;
    }
  } else {
    const num = Number(stomachInput);
    if (Number.isFinite(num)) {
      // If caller passed a percentage > 1 (e.g. 85), normalize it; values in 0..1 stay as ratio
      ratio = num > 1 ? num / 100 : num;
    }
  }
  const clamped = clamp(ratio, 0, 1);
  // Map 0..1 across 8 stages (0..7). At >= 0.88 (STUFFED range), reach stage 7 (all eaten).
  return Math.min(PIE_STAGES - 1, Math.max(0, Math.round(clamped * (PIE_STAGES - 1))));
}

/**
 * Pure edge detector for rollback -> VHS rewind effect.
 * Triggers when:
 * - `rollback.detected` transitions from false to true, OR
 * - `rollback.active` transitions from false to true, OR
 * - `rollback.detected_at` or `rollback.restore_id` changes to a new non-null value, OR
 * - `mood` transitions into `SHOOK` from a non-SHOOK mood, OR
 * - on the very first state snapshot (`prevSnapshot == null`) if `rollback.active` or `mood === 'SHOOK'`.
 */
export function detectRollbackEdge(prevSnapshot, nextState) {
  const s = nextState && typeof nextState === 'object' ? nextState : {};
  const rb = s.rollback && typeof s.rollback === 'object' ? s.rollback : {};

  const nextDetected = Boolean(rb.detected) || s.mood === 'SHOOK';
  const nextActive = Boolean(rb.active) || s.mood === 'SHOOK';
  const nextDetectedAt = typeof rb.detected_at === 'string' && rb.detected_at ? rb.detected_at : null;
  const nextRestoreId = typeof rb.restore_id === 'string' && rb.restore_id ? rb.restore_id : null;
  const nextMood = typeof s.mood === 'string' ? s.mood : 'CONTENT';

  const nextSnap = {
    detected: nextDetected,
    active: nextActive,
    detected_at: nextDetectedAt,
    restore_id: nextRestoreId,
    mood: nextMood,
  };

  if (!prevSnapshot || typeof prevSnapshot !== 'object') {
    // First snapshot on page load: trigger rewind if actively in SHOOK / active rollback
    const shouldTrigger = nextActive || nextDetected;
    return {
      trigger: shouldTrigger,
      reason: shouldTrigger ? 'initial_rollback_active' : null,
      snapshot: nextSnap,
    };
  }

  const risingDetected = !prevSnapshot.detected && nextDetected;
  const risingActive = !prevSnapshot.active && nextActive;
  const risingMoodShook = prevSnapshot.mood !== 'SHOOK' && nextMood === 'SHOOK';
  const newDetectedAt =
    nextDetected && nextDetectedAt !== null && nextDetectedAt !== prevSnapshot.detected_at;
  const newRestoreId =
    nextDetected && nextRestoreId !== null && nextRestoreId !== prevSnapshot.restore_id;

  let reason = null;
  if (risingDetected) reason = 'rollback_detected_rising';
  else if (risingActive) reason = 'rollback_active_rising';
  else if (risingMoodShook) reason = 'mood_entered_shook';
  else if (newDetectedAt) reason = 'new_detected_at';
  else if (newRestoreId) reason = 'new_restore_id';

  return {
    trigger: reason !== null,
    reason,
    snapshot: nextSnap,
  };
}

const MEMORY_SPEECH_PATTERN =
  /\b(remember|remembered|2019|rollback|rewound|checkpoint|lesson|notebook|ledger|soul|erased|forgot)\b/i;

/**
 * Pure detector for when Gus's notebook (soul memory) is recalled or written to.
 * Triggers when:
 * - `activity === 'writing'`
 * - after initial load (`prevSnapshot != null`):
 *   - `seq` increases (a new chat/note/event was recorded in spritesoul)
 *   - `lessons.length` increases or lesson contents change
 *   - `rollback.lost.length` increases or `rollback.detected` flips true
 *   - `memory.boot` transitions to `ROLLED_BACK` or `REINCARNATED`
 *   - `last_chat_at` or `speech` changes AND the reply references memory/lessons/2019/rollback
 */
export function detectMemoryRecall(prevSnapshot, nextState) {
  const s = nextState && typeof nextState === 'object' ? nextState : {};
  const rb = s.rollback && typeof s.rollback === 'object' ? s.rollback : {};
  const mem = s.memory && typeof s.memory === 'object' ? s.memory : {};

  const seq = Number.isFinite(Number(s.seq)) ? Number(s.seq) : 0;
  const lessons = Array.isArray(s.lessons) ? s.lessons.filter((x) => typeof x === 'string') : [];
  const lessonsKey = JSON.stringify(lessons);
  const lostCount = Array.isArray(rb.lost) ? rb.lost.length : 0;
  const boot = typeof mem.boot === 'string' ? mem.boot : null;
  const activity = typeof s.activity === 'string' ? s.activity : 'at_table';
  const speech = typeof s.speech === 'string' ? s.speech.trim() : '';
  const lastChatAt = typeof s.last_chat_at === 'string' ? s.last_chat_at : null;
  const rollbackDetected = Boolean(rb.detected) || s.mood === 'SHOOK';

  const nextSnap = {
    seq,
    lessonsCount: lessons.length,
    lessonsKey,
    lostCount,
    boot,
    activity,
    speech,
    lastChatAt,
    rollbackDetected,
  };

  if (activity === 'writing') {
    return { trigger: true, reason: 'activity_writing', snapshot: nextSnap };
  }

  if (!prevSnapshot || typeof prevSnapshot !== 'object') {
    // On initial load, pulse the notebook if lessons or rollback are already present
    const initialRecall = rollbackDetected || lessons.length > 0;
    return {
      trigger: initialRecall,
      reason: initialRecall ? 'initial_memory_present' : null,
      snapshot: nextSnap,
    };
  }

  if ( lessons.length > prevSnapshot.lessonsCount || lessonsKey !== prevSnapshot.lessonsKey) {
    return { trigger: true, reason: 'lessons_updated', snapshot: nextSnap };
  }

  if (!prevSnapshot.rollbackDetected && rollbackDetected) {
    return { trigger: true, reason: 'rollback_detected', snapshot: nextSnap };
  }

  if (lostCount > prevSnapshot.lostCount) {
    return { trigger: true, reason: 'rollback_lost_items', snapshot: nextSnap };
  }

  if (
    boot !== prevSnapshot.boot &&
    (boot === 'ROLLED_BACK' || boot === 'REINCARNATED' || boot === 'RESYNC')
  ) {
    return { trigger: true, reason: 'memory_boot_reconciled', snapshot: nextSnap };
  }

  const speechChanged = speech.length > 0 && speech !== prevSnapshot.speech;
  const chatChanged = lastChatAt !== null && lastChatAt !== prevSnapshot.lastChatAt;
  if ((speechChanged || chatChanged) && MEMORY_SPEECH_PATTERN.test(speech)) {
    return { trigger: true, reason: 'speech_grounds_memory', snapshot: nextSnap };
  }

  if (seq > prevSnapshot.seq && prevSnapshot.seq > 0) {
    return { trigger: true, reason: 'soul_seq_recorded', snapshot: nextSnap };
  }

  return { trigger: false, reason: null, snapshot: nextSnap };
}

/**
 * Pure helper to compute frame index for an animation at a given timestamp `nowMs`.
 * When `rewindActive` is true, frames play backward at 2x speed.
 */
export function computeAnimationFrame(frames, fps, nowMs, { loop = true, startMs = 0, rewindActive = false } = {}) {
  if (!Array.isArray(frames) || frames.length === 0) return 0;
  if (frames.length === 1) return frames[0];
  const safeFps = Number.isFinite(fps) && fps > 0 ? fps : 3;
  const elapsedSec = Math.max(0, (nowMs - startMs) / 1000);
  const rawSteps = Math.floor(elapsedSec * safeFps * (rewindActive ? 2.0 : 1.0));

  if (!loop && !rewindActive) {
    const idx = Math.min(frames.length - 1, rawSteps);
    return frames[idx];
  }

  const mod = rawSteps % frames.length;
  const idx = rewindActive ? (frames.length - 1 - mod) : mod;
  return frames[idx];
}

// Ambient family characters (no AI, no state coupling, not clickable): each holds its
// base frame most of the time and occasionally plays a short gesture. Periods and
// phases are all different (7 s / 9 s / 11 s) so they never animate in lock-step.
export const FAMILY_IDLE = Object.freeze({
  aunt_lisa: {
    sheet: 'family_seated',
    placement: 'aunt_lisa',
    base: 0,
    frames: [0, 1, 2, 3, 4, 5], // family_seated row 0 = Aunt Lisa frames 0-5
    periodMs: 7000,
    phaseMs: 1500,
    gesture: [1, 2, 3, 2],
  },
  grandma_june: {
    sheet: 'family_seated',
    placement: 'grandma_june',
    base: 12,
    frames: [12, 13, 14, 15, 16, 17], // family_seated row 2 = Grandma June frames 12-17
    periodMs: 9000,
    phaseMs: 4300,
    gesture: [14, 15, 16],
  },
  cousin_ray: {
    sheet: 'family_standing',
    placement: 'cousin_ray',
    base: 4,
    frames: [4, 5, 6, 7], // family_standing row 1 = Cousin Ray frames 4-7
    periodMs: 11000,
    phaseMs: 7800,
    gesture: [6, 7, 6],
  },
});
export const FAMILY_IDLE_GESTURE_MS = 1400; // short gesture window inside each period

/**
 * Pure per-character ambient idle frame for the family, deterministic from `nowMs`.
 * Holds the base frame except during a short gesture window once per character period.
 * `opts.reducedMotion` (also used during VHS rewind) freezes everyone on the base frame.
 */
export function familyIdleFrame(name, nowMs, { reducedMotion = false } = {}) {
  const cfg = FAMILY_IDLE[name];
  if (!cfg) return null;
  if (reducedMotion) return cfg.base;
  const period = cfg.periodMs > 0 ? cfg.periodMs : 7000;
  const t = ((nowMs + cfg.phaseMs) % period + period) % period;
  if (t >= FAMILY_IDLE_GESTURE_MS || !Array.isArray(cfg.gesture) || cfg.gesture.length === 0) {
    return cfg.base;
  }
  const step = Math.floor((t / FAMILY_IDLE_GESTURE_MS) * cfg.gesture.length);
  return cfg.gesture[Math.min(cfg.gesture.length - 1, step)];
}

/**
 * Pure affine transform mapping a television frame's `source_inner` rect [ix,iy,w,h]
 * onto the on-screen parallelogram given by `quad` {tl,tr,bl} (room space):
 * a=(tr.x-tl.x)/w, b=(tr.y-tl.y)/w, c=(bl.x-tl.x)/h, d=(bl.y-tl.y)/h, e=tl.x, f=tl.y.
 * The same quad is used for every frame so the picture never jitters.
 */
export function computeTvScreenTransform(quad, sourceInner) {
  const tl = quad?.tl;
  const tr = quad?.tr;
  const bl = quad?.bl;
  const [ix, iy, w, h] = sourceInner;
  if (!tl || !tr || !bl || !(w > 0) || !(h > 0)) return null;
  return {
    a: (tr[0] - tl[0]) / w,
    b: (tr[1] - tl[1]) / w,
    c: (bl[0] - tl[0]) / h,
    d: (bl[1] - tl[1]) / h,
    e: tl[0],
    f: tl[1],
    source: [ix, iy, w, h],
  };
}

// Pixel-art "Z" glyph drawn with fillRect only (no fonts): 5x5 grid.
const ZZZ_PATTERN = ['11111', '00010', '00100', '01000', '11111'];

// Default fallback atlas metadata if fetch('assets/sprites/atlas.json') has not resolved yet
// (kept consistent with web/assets/sprites/atlas.json so the fallback matches the live art).
export const DEFAULT_ATLAS = Object.freeze({
  room: {
    file: 'room.png',
    width: 1376,
    height: 768,
    placements: {
      fireplace: { x: 556, y: 286, scale: 0.90 },
      television: { x: 1054, y: 395, scale: 0.72, screen: true },
      pie: { x: 421, y: 369, scale: 0.88 },
      notebook: { x: 369, y: 291, scale: 0.72 },
      gus_table: { x: 790, y: 540, scale: 2.15 },
      gus_couch: {
        x: 1098,
        y: 532,
        scale: 1.5,
        sheet: 'gus_rear',
        hotspot: [1040, 355, 125, 135],
        head: [1098, 352],
      },
      wall_clock: { x: 1118, y: 157, radius: 44 },
      aunt_lisa: { x: 586, y: 414, scale: 1.15, flip: true },
      grandma_june: { x: 512, y: 382, scale: 1.12, flip: true },
      cousin_ray: { x: 940, y: 418, scale: 1.55, flip: true },
    },
    // Room cut-out occluders drawn after the characters: the sofa backrest hides
    // seated Gus's lower body, the table top hides the seated family's shoes.
    foreground: {
      sofa_back: { file: 'fg-sofa.png', x: 902, y: 392, w: 371, h: 281 },
      table_top: { file: 'fg-table.png', x: 472, y: 366, w: 201, h: 105 },
    },
    tv_screen: {
      clip: [
        [1008, 300], [1010, 291], [1020, 289], [1040, 298], [1060, 306], [1076, 313],
        [1086, 320], [1092, 328], [1095, 340], [1095, 376], [1092, 388], [1086, 393],
        [1070, 391], [1050, 386], [1030, 380], [1015, 374], [1009, 367],
      ],
      quad: { tl: [1006, 288], tr: [1098, 322], bl: [1006, 372] },
      source_inner: [16, 16, 128, 86],
    },
    fire_clip: [
      [513, 283], [513, 222], [518, 209], [530, 201], [548, 197], [570, 198],
      [588, 202], [599, 210], [601, 283],
    ],
  },
  sheets: {
    gus_standing: { file: 'gus-standing.png', cols: 4, rows: 6, frame_size: [106, 104], anchor: [53, 102] },
    gus_seated: { file: 'gus-seated.png', cols: 4, rows: 3, frame_size: [120, 140], anchor: [60, 137] },
    fireplace: { file: 'fireplace.png', cols: 4, rows: 1, frame_size: [160, 120], anchor: [80, 118] },
    television: { file: 'television.png', cols: 4, rows: 1, frame_size: [160, 130], anchor: [80, 128] },
    pie: { file: 'pie.png', cols: 4, rows: 2, frame_size: [112, 90], anchor: [56, 87] },
    notebook: { file: 'notebook.png', cols: 3, rows: 2, frame_size: [128, 116], anchor: [64, 113] },
    gus_rear: { file: 'gus-rear.png', cols: 4, rows: 3, frame_size: [120, 140], anchor: [60, 137] },
    family_seated: { file: 'family-seated.png', cols: 6, rows: 3, frame_size: [120, 150], anchor: [60, 147] },
    family_standing: { file: 'family-standing.png', cols: 4, rows: 3, frame_size: [110, 140], anchor: [55, 137] },
  },
});

export const ROOM_WIDTH = 1376;
export const ROOM_HEIGHT = 768;

/**
 * Pure hotspot bounding boxes in room coordinates (1376x768) for the 6 contract objects:
 * gus, notebook, pie, fireplace, clock, table.
 * Gus's rect dynamically follows `selectGusAnimation(state).placement` (gus_table vs gus_couch).
 */
export function getRoomHotspotRects(state = {}, atlas = DEFAULT_ATLAS) {
  const placements = atlas?.room?.placements || DEFAULT_ATLAS.room.placements;
  const fallback = DEFAULT_ATLAS.room.placements;
  const p = (key) => placements[key] || fallback[key];

  const gusAnim = selectGusAnimation(state);
  const gusPlacement = gusAnim.placement === 'gus_couch' ? 'gus_couch' : 'gus_table';
  const gp = p(gusPlacement);

  let gusRect;
  if (gusPlacement === 'gus_couch') {
    // Prefer the atlas-provided absolute hotspot [x,y,w,h] when present; the
    // old arithmetic is only a fallback for stale-atlas snapshots.
    if (Array.isArray(gp.hotspot) && gp.hotspot.length === 4) {
      const [hx, hy, hw, hh] = gp.hotspot.map(Math.round);
      gusRect = { x: hx, y: hy, w: hw, h: hh, placement: 'gus_couch', isSeated: true };
    } else {
      gusRect = {
        x: Math.round(gp.x - 90),
        y: Math.round(gp.y - 223),
        w: 180,
        h: 226,
        placement: 'gus_couch',
        isSeated: true,
      };
    }
  } else {
    gusRect = {
      x: Math.round(gp.x - 88),
      y: Math.round(gp.y - 204),
      w: 176,
      h: 210,
      placement: 'gus_table',
      isSeated: false,
    };
  }

  const nb = p('notebook');
  const pie = p('pie');
  const fire = p('fireplace');
  const clk = p('wall_clock');
  const clkR = (clk.radius || 44) + 10;

  return {
    gus: gusRect,
    notebook: {
      x: Math.round(nb.x - 53),
      y: Math.round(nb.y - 87),
      w: 108,
      h: 90,
      placement: 'notebook',
    },
    pie: {
      x: Math.round(pie.x - 55),
      y: Math.round(pie.y - 73),
      w: 110,
      h: 79,
      placement: 'pie',
    },
    fireplace: {
      x: Math.round(fire.x - 84),
      y: Math.round(fire.y - 124),
      w: 168,
      h: 136,
      placement: 'fireplace',
    },
    clock: {
      x: Math.round(clk.x - clkR),
      y: Math.round(clk.y - clkR),
      w: clkR * 2,
      h: clkR * 2,
      placement: 'wall_clock',
    },
    // Main dining table feast centerpiece (turkey, mashed potatoes, candles, settings),
    // kept clear of pie (top-left) and standing Gus (right) so clicks never collide.
    table: {
      x: 410,
      y: 392,
      w: 268,
      h: 174,
      placement: 'table',
    },
  };
}

/**
 * Pure anchor point right above Uncle Gus's head in room coordinates (1376x768)
 * for positioning the pixel-art speech bubble.
 */
export function getGusHeadAnchor(state = {}, atlas = DEFAULT_ATLAS) {
  const gusAnim = selectGusAnimation(state);
  const placement = gusAnim.placement === 'gus_couch' ? 'gus_couch' : 'gus_table';
  const p =
    atlas?.room?.placements?.[placement] ||
    DEFAULT_ATLAS.room.placements[placement];

  if (placement === 'gus_couch') {
    // Prefer the atlas-provided head anchor [x,y] when present.
    if (Array.isArray(p.head) && p.head.length === 2) {
      return {
        x: Math.round(p.head[0]),
        y: Math.round(p.head[1]),
        placement,
        isSeated: true,
      };
    }
    return {
      x: Math.round(p.x),
      y: Math.round(p.y - 232),
      placement,
      isSeated: true,
    };
  }
  return {
    x: Math.round(p.x),
    y: Math.round(p.y - 214),
    placement,
    isSeated: false,
  };
}

/**
 * Create the interactive 2.5D Pixel-Art Thanksgiving Room controller bound to `<canvas id="room-canvas">`.
 */
export function createRoomRenderer({
  canvas,
  vhsOverlayEl = null,
  notebookIndicatorEl = null,
  pieStageIndicatorEl = null,
  onNotebookClick = null,
  onAtlasLoad = null,
  onEffectChange = null,
  spritesBaseUrl = 'assets/sprites',
  movementSeed = null,
  onAssetStatus = null,
  // Injectable for tests; in the browser these are Image and the window timers.
  createImage = typeof Image !== 'undefined' ? () => new Image() : null,
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = (id) => clearTimeout(id),
} = {}) {
  if (!canvas || typeof canvas.getContext !== 'function') {
    return {
      applyState() {},
      triggerVhsRewind() {},
      triggerMemoryRecall() {},
      getAtlas: () => DEFAULT_ATLAS,
      getHotspotRects: () => getRoomHotspotRects({}, DEFAULT_ATLAS),
      getGusHeadAnchor: () => getGusHeadAnchor({}, DEFAULT_ATLAS),
      getAssetStatus: () => ({ ready: true, gated: false, phase: 'ready', attempts: 0, lastError: null, rewindPending: false, assets: {} }),
      destroy() {},
    };
  }

  const ctx = canvas.getContext('2d');
  let atlas = DEFAULT_ATLAS;
  const images = {};
  let isDestroyed = false;
  let rafId = null;

  // Live visual state driven by applyState(state)
  let currentState = null;
  let gusAnim = selectGusAnimation({ mood: 'CONTENT', activity: 'at_table' });
  let pieStage = 2;
  let stateAppliedMs = Date.now();
  let prevRollbackSnap = null;
  let prevMemorySnap = null;
  let lastEffectRewinding = false;
  let lastEffectNotebook = false;

  // M4C: live character movement (pure simulation, advanced once per frame).
  let lastSnapshot = null;
  const movement = createMovement({
    seed: Number.isFinite(movementSeed) ? movementSeed : Date.now() % 2147483647,
    now: Date.now(),
  });

  // Prop history ring buffer for backward replay during VHS rewind (per docs/08)
  const propHistory = [];
  const MAX_HISTORY = 24;

  // Effect timers
  let vhsUntilMs = 0;
  let vhsStartedMs = 0;
  let notebookRecallUntilMs = 0;
  let notebookRecallStartedMs = 0;
  let notebookReasonLabel = '';

  const reducedMotionQuery =
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)')
      : null;

  function prefersReducedMotion() {
    return Boolean(reducedMotionQuery && reducedMotionQuery.matches);
  }

  // M4D: sprites and the atlas are fetched under the same build id as this module.
  const assetQuery = assetVersionQuery();

  // M6 hotfix: every sprite goes through the retrying loader. `images[key]` is only set
  // once the image has really decoded, so the existing `complete && naturalWidth` guards
  // skip a sprite that is still loading or retrying.
  //
  // Loading gate: until room.png is ready NOTHING is drawn over the blank fill (no
  // floating characters / props / occluders), the scene shows its loading screen, and a
  // rollback rewind or notebook recall that arrives meanwhile is deferred, not lost.
  const gated = typeof createImage === 'function';
  let pendingRewind = false;
  let pendingRecallReason = null;

  function isRoomReady() {
    return !gated || loader.isReady('room');
  }

  function getAssetStatus() {
    const roomEntry = loader ? loader.entry('room') : null;
    const ready = isRoomReady();
    let phase = 'ready';
    if (!ready) {
      if (roomEntry && roomEntry.phase === 'slow') phase = 'stalled';
      else phase = roomEntry && (roomEntry.attempts > 1 || roomEntry.lastError) ? 'retrying' : 'loading';
    }
    return {
      ready,
      gated,
      phase, // 'loading' | 'retrying' | 'stalled' (slow periodic retry) | 'ready'
      attempts: roomEntry ? roomEntry.attempts : 0,
      lastError: roomEntry ? roomEntry.lastError : null,
      rewindPending: pendingRewind,
      assets: loader ? loader.status() : {},
    };
  }

  function emitAssetStatus() {
    if (typeof onAssetStatus !== 'function') return;
    try { onAssetStatus(getAssetStatus()); } catch {}
  }

  function onRoomReady() {
    // Play what was held back while the loading screen covered the room.
    if (pendingRewind) {
      pendingRewind = false;
      triggerVhsRewind(Date.now());
    }
    if (pendingRecallReason) {
      const reason = pendingRecallReason;
      pendingRecallReason = null;
      triggerMemoryRecall(reason, Date.now());
    }
  }

  const loader = gated
    ? createAssetLoader({
        createImage,
        setTimer,
        clearTimer,
        onChange(key, entry) {
          if (isDestroyed) return;
          if (entry.state === 'ready') images[key] = loader.get(key);
          if (key !== 'room') return;
          if (entry.state === 'ready') onRoomReady();
          emitAssetStatus();
        },
      })
    : null;

  function loadImage(key, filename) {
    if (!loader) return;
    loader.load(key, `${spritesBaseUrl}/${filename}${assetQuery}`);
  }

  // Eagerly load room + all sprite sheets (incl. rear Gus, family sheets, foreground cut-outs)
  loadImage('room', 'room.png');
  loadImage('gus_standing', 'gus-standing.png');
  loadImage('gus_seated', 'gus-seated.png');
  loadImage('gus_rear', 'gus-rear.png');
  loadImage('family_seated', 'family-seated.png');
  loadImage('family_standing', 'family-standing.png');
  loadImage('fireplace', 'fireplace.png');
  loadImage('television', 'television.png');
  loadImage('pie', 'pie.png');
  loadImage('notebook', 'notebook.png');
  for (const [key, fg] of Object.entries(DEFAULT_ATLAS.room.foreground || {})) {
    loadImage(`fg:${key}`, fg.file);
  }

  // Also fetch atlas.json in background to sync exact anchors. Same failure mode as the
  // images (a failed fetch left the optional walk/sleep sheets unloaded forever), so it
  // retries on the same schedule. DEFAULT_ATLAS covers the room until it arrives.
  let atlasAttempts = 0;
  let atlasTimer = null;
  function fetchAtlas() {
    if (isDestroyed) return;
    atlasAttempts += 1;
    const retry = () => {
      if (isDestroyed) return;
      atlasTimer = setTimer(fetchAtlas, assetRetryDelay(atlasAttempts).delayMs);
    };
    const ctl = typeof AbortController === 'function' ? new AbortController() : null;
    const abortTimer = ctl ? setTimer(() => ctl.abort(), ASSET_RETRY.loadTimeoutMs) : null;
    fetch(`${spritesBaseUrl}/atlas.json${assetQuery}`, ctl ? { signal: ctl.signal } : undefined)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`atlas ${r.status}`))))
      .then((data) => {
        if (isDestroyed) return;
        if (!(data && data.room && data.sheets)) return retry();
        atlas = data;
        // M4C optional sheets (gus_sleep, gus_walk, ray_walk) load once the atlas lists them.
        for (const key of OPTIONAL_SHEETS) {
          const file = data.sheets[key]?.file;
          if (typeof file === 'string' && file) loadImage(key, file);
        }
        if (typeof onAtlasLoad === 'function') {
          try { onAtlasLoad(atlas); } catch {}
        }
      })
      .catch(retry)
      .finally(() => { if (abortTimer !== null) clearTimer(abortTimer); });
  }
  if (typeof fetch === 'function' && gated) fetchAtlas();

  function triggerVhsRewind(nowMs = Date.now()) {
    if (!isRoomReady()) {
      // The loading screen is up: hold the rewind and play it once the room is drawn.
      pendingRewind = true;
      emitAssetStatus();
      return;
    }
    const duration = prefersReducedMotion() ? VHS_REDUCED_DURATION_MS : VHS_DURATION_MS;
    vhsStartedMs = nowMs;
    vhsUntilMs = nowMs + duration;
    if (vhsOverlayEl) {
      vhsOverlayEl.hidden = false;
      vhsOverlayEl.classList.add('is-rewinding');
      vhsOverlayEl.classList.toggle('is-reduced-motion', prefersReducedMotion());
    }
  }

  function triggerMemoryRecall(reason = 'memory_recalled', nowMs = Date.now()) {
    if (!isRoomReady()) {
      pendingRecallReason = reason;
      return;
    }
    notebookRecallStartedMs = nowMs;
    notebookRecallUntilMs = nowMs + NOTEBOOK_RECALL_DURATION_MS;
    notebookReasonLabel = reason;
    if (notebookIndicatorEl) {
      notebookIndicatorEl.hidden = false;
      notebookIndicatorEl.classList.add('is-glowing');
    }
  }

  function applyState(state, nowMs = Date.now()) {
    if (!state || typeof state !== 'object') return;
    currentState = state;
    stateAppliedMs = nowMs;

    gusAnim = selectGusAnimation(state);
    pieStage = mapStomachToPieStage(state);
    // The presentation mood (activity on_couch/waking folded in) drives Gus's movement.
    movement.setMood(gusAnim.key);

    if (pieStageIndicatorEl) {
      const slicesLeft = Math.max(0, PIE_STAGES - 1 - pieStage);
      pieStageIndicatorEl.textContent =
        slicesLeft === 0 ? 'Pie: crumbs left' : `Pie: ${slicesLeft}/${PIE_STAGES - 1} slices`;
    }

    // Record into history ring buffer so VHS rewind can play recent pie/character states backward
    propHistory.push({
      ts: nowMs,
      pieStage,
      gusAnim,
      uptimeS: Number(state.raw?.uptime_s) || 0,
    });
    if (propHistory.length > MAX_HISTORY) {
      propHistory.shift();
    }

    // Check rollback edge -> trigger VHS rewind effect
    const rbEdge = detectRollbackEdge(prevRollbackSnap, state);
    prevRollbackSnap = rbEdge.snapshot;
    if (rbEdge.trigger) {
      triggerVhsRewind(nowMs);
    }

    // Check memory recall -> trigger notebook open/glow/flip animation
    const memEdge = detectMemoryRecall(prevMemorySnap, state);
    prevMemorySnap = memEdge.snapshot;
    if (memEdge.trigger) {
      triggerMemoryRecall(memEdge.reason || 'memory_recalled', nowMs);
    }
  }

  function getFrameMeta(sheetKey, frameIndex) {
    const s = atlas.sheets[sheetKey] || DEFAULT_ATLAS.sheets[sheetKey];
    if (!s) return null;
    if (Array.isArray(s.frames) && s.frames[frameIndex]) {
      return s.frames[frameIndex];
    }
    const [fw, fh] = s.frame_size;
    const cols = s.cols || 4;
    const col = frameIndex % cols;
    const row = Math.floor(frameIndex / cols);
    const anchor = s.anchor || [Math.floor(fw / 2), fh - 2];
    return {
      rect: [col * fw, row * fh, fw, fh],
      anchor,
    };
  }

  function drawSprite(targetCtx, sheetKey, frameIndex, placementKey, overridePlacement = null) {
    const img = images[sheetKey];
    if (!img || !img.complete || img.naturalWidth === 0) return;

    const fmeta = getFrameMeta(sheetKey, frameIndex);
    if (!fmeta) return;

    const p =
      overridePlacement ||
      atlas.room?.placements?.[placementKey] ||
      DEFAULT_ATLAS.room.placements[placementKey];
    if (!p) return;

    const [sx, sy, sw, sh] = fmeta.rect;
    const [ax, ay] = fmeta.anchor;
    const scale = p.scale || 1.0;
    const dw = Math.round(sw * scale);
    const dh = Math.round(sh * scale);

    targetCtx.save();
    targetCtx.imageSmoothingEnabled = false;

    if (p.shear_y) {
      // Isometric vertical shear for the CRT TV screen so it fits the angled cabinet bezel
      // (legacy fallback only: replaced by atlas.room.tv_screen quad mapping when present)
      targetCtx.translate(Math.round(p.x), Math.round(p.y));
      targetCtx.transform(1, p.shear_y, 0, 1, 0, 0);
      const dx = Math.round(-ax * scale);
      const dy = Math.round(-ay * scale - (dw * p.shear_y) * 0.45);
      targetCtx.drawImage(img, sx, sy, sw, sh, dx, dy, dw, dh);
    } else if (p.flip) {
      // Mirror horizontally around the anchor x: translate to p.x, flip, draw at -ax*scale.
      const dy = Math.round(p.y - ay * scale);
      targetCtx.translate(Math.round(p.x), 0);
      targetCtx.scale(-1, 1);
      targetCtx.drawImage(img, sx, sy, sw, sh, Math.round(-ax * scale), dy, dw, dh);
    } else {
      const dx = Math.round(p.x - ax * scale);
      const dy = Math.round(p.y - ay * scale);
      targetCtx.drawImage(img, sx, sy, sw, sh, dx, dy, dw, dh);
    }

    targetCtx.restore();
  }

  function sheetReady(sheetKey) {
    const img = images[sheetKey];
    return Boolean(img && img.complete && img.naturalWidth > 0);
  }

  // An M4C optional sheet is usable once the atlas lists it and its image has loaded.
  function optionalSheetReady(sheetKey) {
    return Boolean(atlas.sheets?.[sheetKey]) && sheetReady(sheetKey);
  }

  /**
   * Draw one frame with its anchor at room point (x, y). Options: `scale`, `flip`
   * (mirror around the anchor), `anchor` (override, frame px), `rotate` (radians,
   * around the anchor), `srcClipX` ([x0, x1) source columns to keep) and `srcClipY`
   * ([y0, y1) source rows to keep).
   */
  function drawFrame(targetCtx, sheetKey, frameIndex, x, y, opts = {}) {
    if (!sheetReady(sheetKey)) return false;
    const fmeta = getFrameMeta(sheetKey, frameIndex);
    if (!fmeta) return false;
    const { scale = 1, flip = false, anchor = null, rotate = 0, srcClipX = null, srcClipY = null } = opts;
    let [sx, sy, sw, sh] = fmeta.rect;
    let [ax, ay] = anchor || fmeta.anchor;
    if (Array.isArray(srcClipX)) {
      const c0 = Math.max(0, Math.min(sw, srcClipX[0]));
      const c1 = Math.max(c0, Math.min(sw, srcClipX[1]));
      sx += c0;
      sw = c1 - c0;
      ax -= c0;
    }
    if (Array.isArray(srcClipY)) {
      const r0 = Math.max(0, Math.min(sh, srcClipY[0]));
      const r1 = Math.max(r0, Math.min(sh, srcClipY[1]));
      sy += r0;
      sh = r1 - r0;
      ay -= r0;
    }
    if (!(sw > 0) || !(sh > 0)) return false;
    targetCtx.save();
    targetCtx.imageSmoothingEnabled = false;
    targetCtx.translate(Math.round(x), Math.round(y));
    if (rotate) targetCtx.rotate(rotate);
    if (flip) targetCtx.scale(-1, 1);
    targetCtx.drawImage(
      images[sheetKey], sx, sy, sw, sh,
      Math.round(-ax * scale), Math.round(-ay * scale), Math.round(sw * scale), Math.round(sh * scale)
    );
    targetCtx.restore();
    return true;
  }

  // Scale for sheets whose frame resolution is not known in advance: `sheet.scale`
  // from the atlas when present, else fit the opaque bounding box of a reference
  // frame ('height' or bounding-box 'diag') to a target size in room px.
  const fitCache = {};
  function fitScale(sheetKey, frameIndex, target, mode) {
    const declared = Number(atlas.sheets?.[sheetKey]?.scale);
    if (Number.isFinite(declared) && declared > 0) return declared;
    const cacheKey = `${sheetKey}:${frameIndex}:${mode}`;
    if (fitCache[cacheKey]) return fitCache[cacheKey];
    let scale = 1;
    try {
      const [sx, sy, sw, sh] = getFrameMeta(sheetKey, frameIndex).rect;
      const c = canvas.ownerDocument.createElement('canvas');
      c.width = sw;
      c.height = sh;
      const g = c.getContext('2d', { willReadFrequently: true });
      g.drawImage(images[sheetKey], sx, sy, sw, sh, 0, 0, sw, sh);
      const data = g.getImageData(0, 0, sw, sh).data;
      let x0 = sw, y0 = sh, x1 = -1, y1 = -1;
      for (let py = 0; py < sh; py += 1) {
        for (let px = 0; px < sw; px += 1) {
          if (data[(py * sw + px) * 4 + 3] > 40) {
            if (px < x0) x0 = px;
            if (px > x1) x1 = px;
            if (py < y0) y0 = py;
            if (py > y1) y1 = py;
          }
        }
      }
      const bw = x1 - x0 + 1;
      const bh = y1 - y0 + 1;
      const measure = mode === 'diag' ? Math.hypot(bw, bh) : bh;
      if (x1 >= x0 && measure > 0) scale = target / measure;
    } catch {
      scale = 1;
    }
    fitCache[cacheKey] = scale;
    return scale;
  }

  function tracePolygon(targetCtx, polygon) {
    targetCtx.beginPath();
    for (let i = 0; i < polygon.length; i += 1) {
      const [px, py] = polygon[i];
      if (i === 0) targetCtx.moveTo(px, py);
      else targetCtx.lineTo(px, py);
    }
    targetCtx.closePath();
  }

  // Fireplace sprite clipped to atlas.room.fire_clip so its rectangular rim never shows.
  function drawFireplace(targetCtx, frameIndex) {
    const fireClip = atlas.room?.fire_clip;
    if (!Array.isArray(fireClip) || fireClip.length < 3) {
      drawSprite(targetCtx, 'fireplace', frameIndex, 'fireplace');
      return;
    }
    targetCtx.save();
    tracePolygon(targetCtx, fireClip);
    targetCtx.clip();
    drawSprite(targetCtx, 'fireplace', frameIndex, 'fireplace');
    targetCtx.restore();
  }

  // Television picture mapped onto the atlas quad (dark fill hides the static in room.png).
  function drawTvScreen(targetCtx, frameIndex) {
    const tv = atlas.room?.tv_screen;
    if (
      !tv ||
      !Array.isArray(tv.clip) ||
      tv.clip.length < 3 ||
      !tv.quad ||
      !Array.isArray(tv.source_inner)
    ) {
      // Legacy fallback (pre tv_screen atlases): old placement draw incl. shear hack.
      drawSprite(targetCtx, 'television', frameIndex, 'television');
      return;
    }
    const m = computeTvScreenTransform(tv.quad, tv.source_inner);
    if (!m) {
      drawSprite(targetCtx, 'television', frameIndex, 'television');
      return;
    }
    const img = images.television;
    if (!img || !img.complete || img.naturalWidth === 0) return;
    const fmeta = getFrameMeta('television', frameIndex);
    if (!fmeta) return;
    const [sx, sy] = fmeta.rect;
    const [ix, iy, w, h] = m.source;

    targetCtx.save();
    tracePolygon(targetCtx, tv.clip);
    targetCtx.clip();
    // Opaque dark green-black so the static painted into room.png cannot bleed through.
    targetCtx.fillStyle = '#141a14';
    targetCtx.fill();
    // Compose with the (identity) room-space transform; same quad every frame -> no jitter.
    targetCtx.transform(m.a, m.b, m.c, m.d, m.e, m.f);
    targetCtx.imageSmoothingEnabled = false;
    targetCtx.drawImage(img, sx + ix, sy + iy, w, h, 0, 0, w, h);
    targetCtx.restore();
  }

  // Room cut-out occluders (sofa backrest, table top) drawn on top of the characters.
  function drawForeground(targetCtx) {
    const fg = atlas.room?.foreground;
    if (!fg || typeof fg !== 'object') return;
    for (const [key, f] of Object.entries(fg)) {
      if (!f || typeof f !== 'object') continue;
      const img = images[`fg:${key}`];
      if (!img || !img.complete || img.naturalWidth === 0) continue;
      targetCtx.drawImage(img, Math.round(f.x), Math.round(f.y));
    }
  }

  // Runtime occluders (world.OCCLUDERS): the room image re-drawn inside a room-space
  // polygon on top of the characters behind it (world.OCCLUDER_DEPTH), so the table top
  // covers the legs of whoever sits on the far-side chairs and the backrest of Gus's
  // chair covers his back. Cut from whatever room.png is loaded; no extra asset.
  function drawRuntimeOccluder(targetCtx, key) {
    const polygon = OCCLUDERS[key];
    const roomImg = images.room;
    if (!polygon || !roomImg || !roomImg.complete || roomImg.naturalWidth === 0) return;
    targetCtx.save();
    tracePolygon(targetCtx, polygon);
    targetCtx.clip();
    targetCtx.drawImage(roomImg, 0, 0, canvas.width, canvas.height);
    targetCtx.restore();
  }

  // A seated family frame placed by its hip point on a room chair. With the chairless
  // sheet the hip is `frame.seat`; the legacy sheet uses LEGACY_SEAT_POINTS and drops
  // the baked chair post via LEGACY_SEAT_CLIP_X (temporary until the sheet is replaced).
  function drawSeatedFrame(targetCtx, frameIndex, seatKey, hipX, hipY) {
    const seat = SEATS[seatKey];
    const { point, legacy } = seatPointForFrame(getFrameMeta('family_seated', frameIndex), seatKey);
    drawFrame(targetCtx, 'family_seated', frameIndex, hipX, hipY, {
      scale: seat.scale || SCALES.family_seated,
      flip: Boolean(seat.flip),
      anchor: point,
      srcClipX: legacy ? LEGACY_SEAT_CLIP_X : null,
    });
  }

  function drawSeatedLady(targetCtx, familyKey, snap, nowMs, frozen) {
    const frame = familyIdleFrame(familyKey, nowMs, { reducedMotion: frozen });
    drawSeatedFrame(targetCtx, frame, snap.seat, snap.seatX, snap.seatY);
  }

  function drawRay(targetCtx, ray, nowMs, frozen) {
    const standScale = SCALES.family_standing;
    if (ray.pose === 'sit') {
      const eatFrames = resolvePoseFrames(atlas, 'family_seated', 'ray_eat');
      let idx = 0;
      if (!frozen && ray.phase === 'eat') {
        idx = RAY_EAT_SEQUENCE[Math.floor((ray.phaseMs / 1000) * RAY_EAT_FPS) % RAY_EAT_SEQUENCE.length];
      }
      // Settling onto the seat: the hip eases down the last few px of the transition.
      const rise = ray.sitT < 1 ? -Math.round((1 - ray.sitT) * 20) : 0;
      drawSeatedFrame(targetCtx, eatFrames[idx % eatFrames.length], 'ray_table', ray.seatX, ray.seatY + rise);
      return;
    }
    if (ray.pose === 'walk') {
      if (optionalSheetReady('ray_walk')) {
        const frames = resolvePoseFrames(atlas, 'ray_walk', ray.dir === 'back' ? 'walk_back' : 'walk_front');
        const ref = resolvePoseFrames(atlas, 'ray_walk', 'walk_front')[0];
        drawFrame(targetCtx, 'ray_walk', walkFrame(frames, ray.dist, RAY_STRIDE), ray.x, ray.y, {
          scale: fitScale('ray_walk', ref, TARGET_HEIGHT.ray_walk, 'height'),
          flip: ray.facingLeft, // walk art faces right
        });
        return;
      }
      // Fallback (no ray_walk sheet): standing frame with a step bob tied to distance.
      drawFrame(targetCtx, 'family_standing', 4, ray.x, ray.y + walkBob(ray.dist, RAY_STRIDE), {
        scale: standScale,
        flip: !ray.facingLeft, // standing art faces left
      });
      return;
    }
    // Standing: idle by the TV (occasional gesture), or lowering onto / rising from the chair.
    const transition = ray.phase === 'sit_down' || ray.phase === 'stand_up';
    const frame = ray.phase === 'idle' ? familyIdleFrame('cousin_ray', nowMs, { reducedMotion: frozen }) : 4;
    const sink = transition ? Math.round(ray.sitT * 2 * 12) : 0;
    const flip = ray.phase === 'idle' ? ray.idleFlip : transition ? false : !ray.facingLeft;
    drawFrame(targetCtx, 'family_standing', frame, ray.x, ray.y + sink, { scale: standScale, flip });
  }

  function drawGus(targetCtx, gus, nowMs, isRewinding, frozen) {
    const standScale = SCALES.gus_standing;
    const onSofaPose = gus.pose === 'lying' || gus.pose === 'waking' || gus.pose === 'sit_up';

    // Dining chair (CONTENT / STUFFED / GROGGY): he faces the table with his back to the
    // camera, hip on the cushion: rear-view frames only (no face). The backrest in front
    // of him is drawn afterwards by the chair occluders.
    if (gus.pose === 'dine') {
      const seat = SEATS.gus_table;
      const anim = selectGusDineAnimation(gus.mood);
      let poseKey = anim.frames[0];
      let breathe = 0;
      if (isRewinding) poseKey = GUS_DINE_REWIND_POSE; // startled in his chair; no jump to standing
      else if (!frozen) {
        poseKey = computeAnimationFrame(anim.frames, anim.fps, nowMs, { loop: true });
        breathe = gusDineBreathe(anim, nowMs);
      }
      const spec = seat.frames[poseKey] || seat.frames.sit;
      // Settling: the last part of the transition lowers the hip onto the cushion from
      // where he stood with his back turned.
      const k = Math.min(1, Math.max(0, (gus.dineT - GUS_SIT_SWITCH) / (1 - GUS_SIT_SWITCH)));
      const ease = 1 - k * k * (3 - 2 * k);
      drawFrame(targetCtx, seat.sheet, spec.frame, gus.seatX + Math.round(ease * 16), gus.seatY - Math.round(ease * 12) + breathe, {
        scale: seat.scale || SCALES.gus_seated,
        flip: Boolean(spec.flip),
        anchor: spec.hip,
        srcClipY: spec.clipY,
      });
      return;
    }
    if (gus.pose === 'sit_turn') {
      // First part of sitting down / last part of standing up: he turns his back to the
      // camera and steps from beside the chair to the seat's edge.
      const seat = SEATS.gus_table;
      const k = Math.min(1, gus.dineT / GUS_SIT_SWITCH);
      const e = k * k * (3 - 2 * k);
      const fx = gus.standX + (seat.stepPoint[0] - gus.standX) * e;
      const fy = gus.standY + (seat.stepPoint[1] - gus.standY) * e;
      if (isRewinding) {
        // Rewind has priority: the SHOOK playback where he stands, mid-step.
        const shook = selectGusAnimation({ mood: 'SHOOK', activity: 'at_table' });
        const f = computeAnimationFrame(shook.frames, shook.fps, nowMs, { loop: true, rewindActive: true });
        drawFrame(targetCtx, shook.sheet, f, fx, fy, { scale: standScale });
        return;
      }
      if (optionalSheetReady('gus_walk')) {
        const frames = resolvePoseFrames(atlas, 'gus_walk', 'walk_back');
        const ref = resolvePoseFrames(atlas, 'gus_walk', 'walk_front')[0];
        const travelled = Math.hypot(fx - gus.standX, fy - gus.standY);
        drawFrame(targetCtx, 'gus_walk', walkFrame(frames, travelled, GUS_STRIDE), fx, fy, {
          scale: fitScale('gus_walk', ref, TARGET_HEIGHT.gus_walk, 'height'),
          flip: true, // walk art faces right; the seat is to his left
        });
        return;
      }
      drawFrame(targetCtx, 'gus_standing', 0, fx, fy, { scale: standScale, flip: true });
      return;
    }

    if (!onSofaPose) {
      if (isRewinding) {
        // Rewind has priority: the existing SHOOK playback, backward, where he stands.
        const shook = selectGusAnimation({ mood: 'SHOOK', activity: 'at_table' });
        const f = computeAnimationFrame(shook.frames, shook.fps, nowMs, { loop: true, rewindActive: true });
        drawFrame(targetCtx, shook.sheet, f, gus.x, gus.y, { scale: standScale });
        return;
      }
      if (gus.pose === 'mood') {
        const anim = selectGusTableAnimation(gus.mood);
        const f = frozen ? anim.frames[0] : computeAnimationFrame(anim.frames, anim.fps, nowMs, { loop: true });
        drawFrame(targetCtx, anim.sheet, f, gus.x, gus.y, { scale: standScale });
        return;
      }
      if (gus.pose === 'walk') {
        if (optionalSheetReady('gus_walk')) {
          const frames = resolvePoseFrames(atlas, 'gus_walk', gus.dir === 'back' ? 'walk_back' : 'walk_front');
          const ref = resolvePoseFrames(atlas, 'gus_walk', 'walk_front')[0];
          drawFrame(targetCtx, 'gus_walk', walkFrame(frames, gus.dist, GUS_STRIDE), gus.x, gus.y, {
            scale: fitScale('gus_walk', ref, TARGET_HEIGHT.gus_walk, 'height'),
            flip: gus.facingLeft, // walk art faces right
          });
          return;
        }
        // Fallback (no gus_walk sheet): standing frames with a step bob tied to distance.
        drawFrame(targetCtx, 'gus_standing', walkFrame([1, 3], gus.dist, GUS_STRIDE * 2), gus.x, gus.y + walkBob(gus.dist, GUS_STRIDE), {
          scale: standScale,
          flip: gus.facingLeft,
        });
        return;
      }
      // Standing still: waiting for a segment, or the upright part of the sofa transition.
      drawFrame(targetCtx, 'gus_standing', 0, gus.x, gus.y, { scale: standScale });
      return;
    }

    const seat = SEATS.sofa;
    const breathe = gus.pose === 'lying' && !frozen ? Math.round(Math.sin((nowMs * (Math.PI * 2)) / 3200)) : 0;
    if (optionalSheetReady('gus_sleep')) {
      const lying = resolvePoseFrames(atlas, 'gus_sleep', 'lying');
      const waking = resolvePoseFrames(atlas, 'gus_sleep', 'waking');
      const sitUp = resolvePoseFrames(atlas, 'gus_sleep', 'sit_up');
      let frame = lying[0];
      if (isRewinding) {
        frame = waking[0]; // startled awake (eyes open) while the tape rewinds
      } else if (gus.pose === 'lying') {
        frame = frozen ? lying[0] : computeAnimationFrame(lying, 1.1, nowMs, { loop: true });
      } else if (gus.pose === 'waking') {
        // eyes open -> stretch -> eyes open, spread over the waking window
        const k = Math.min(0.999, gus.phaseMs / WAKING_MS);
        frame = k < 0.3 || k > 0.82 ? waking[0] : waking[waking.length - 1];
      } else {
        // sit_up: first frame = turning (almost lying), last frame = sitting upright
        frame = gus.sitUpT > 0.5 ? sitUp[0] : sitUp[sitUp.length - 1];
      }
      drawFrame(targetCtx, 'gus_sleep', frame, gus.x, gus.y + breathe, {
        scale: fitScale('gus_sleep', lying[0], TARGET_HEIGHT.gus_sleep, 'diag'),
        flip: Boolean(seat.flip), // mirrored: feet lower-left, head upper-right along the sofa
      });
      return;
    }
    // TEMPORARY fallback (no gus_sleep sheet): a standing frame rotated to lie along the
    // sofa's long axis, so sleep reads as lying and never as upright sitting.
    const lieK = gus.pose === 'sit_up' ? gus.sitUpT * gus.sitUpT * (3 - 2 * gus.sitUpT) : 1;
    let frame = 2;
    if (isRewinding) frame = 20;
    else if (gus.pose === 'waking') frame = gus.phaseMs % 700 < 350 ? 12 : 13;
    else if (gus.pose === 'sit_up') frame = 13;
    drawFrame(targetCtx, 'gus_standing', frame, gus.x, gus.y + breathe, {
      scale: standScale,
      rotate: FALLBACK_LIE_ANGLE * lieK,
      anchor: [53, Math.round(102 - 44 * lieK)], // pivot slides from the feet to the body centre
    });
  }

  function drawPixelZ(targetCtx, x, y, cell, alpha) {
    if (!(alpha > 0)) return;
    targetCtx.save();
    targetCtx.fillStyle = `rgba(224, 236, 255, ${alpha.toFixed(3)})`;
    for (let ry = 0; ry < ZZZ_PATTERN.length; ry += 1) {
      const row = ZZZ_PATTERN[ry];
      for (let rx = 0; rx < row.length; rx += 1) {
        if (row[rx] === '1') {
          targetCtx.fillRect(x + rx * cell, y + ry * cell, cell, cell);
        }
      }
    }
    targetCtx.restore();
  }

  // Drifting pixel-art "Z" glyphs above sleeping Gus's head (fillRect only, no fonts).
  function drawZzz(targetCtx, headAnchor, nowMs) {
    if (!headAnchor) return;
    const hx = Math.round(headAnchor.x);
    const hy = Math.round(headAnchor.y);
    if (prefersReducedMotion()) {
      // Static "z z" glyphs, no drift, no bob.
      drawPixelZ(targetCtx, hx + 16, hy - 38, 3, 0.75);
      drawPixelZ(targetCtx, hx + 32, hy - 56, 3, 0.55);
      return;
    }
    const DRIFT_SEC = 4.5;
    for (let i = 0; i < 3; i += 1) {
      const t = ((nowMs / 1000 + i * 1.5) % DRIFT_SEC + DRIFT_SEC) % DRIFT_SEC;
      const progress = t / DRIFT_SEC;
      const alpha = Math.max(0, 0.9 * (1 - progress));
      const cell = i === 0 ? 4 : 3;
      const zx = hx + 14 + i * 13;
      const zy = hy - 26 - Math.round(progress * 52) - i * 6;
      drawPixelZ(targetCtx, zx, zy, cell, alpha);
    }
  }

  function drawWallClockHands(targetCtx, nowMs, isRewinding) {
    const clockP =
      atlas.room?.placements?.wall_clock || DEFAULT_ATLAS.room.placements.wall_clock;
    if (!clockP) return;

    const uptimeS = Number(currentState?.raw?.uptime_s) || 0;
    const effectiveSec = isRewinding
      ? uptimeS - ((nowMs - vhsStartedMs) / 1000) * 900 // Spin rapidly backward during VHS rewind!
      : uptimeS + Math.max(0, nowMs - stateAppliedMs) / 1000;

    const minuteAngle = ((effectiveSec / 60) % 60) * ((Math.PI * 2) / 60) - Math.PI / 2;
    const hourAngle = ((effectiveSec / 720) % 12) * ((Math.PI * 2) / 12) - Math.PI / 2;

    targetCtx.save();
    targetCtx.strokeStyle = '#2a160c';
    targetCtx.lineCap = 'square';

    // Hour hand
    targetCtx.lineWidth = 4;
    targetCtx.beginPath();
    targetCtx.moveTo(clockP.x, clockP.y);
    targetCtx.lineTo(
      clockP.x + Math.cos(hourAngle) * (clockP.radius * 0.45),
      clockP.y + Math.sin(hourAngle) * (clockP.radius * 0.45)
    );
    targetCtx.stroke();

    // Minute hand
    targetCtx.lineWidth = 3;
    targetCtx.beginPath();
    targetCtx.moveTo(clockP.x, clockP.y);
    targetCtx.lineTo(
      clockP.x + Math.cos(minuteAngle) * (clockP.radius * 0.68),
      clockP.y + Math.sin(minuteAngle) * (clockP.radius * 0.68)
    );
    targetCtx.stroke();
    targetCtx.restore();
  }

  function drawMoodAtmosphere(targetCtx, mood, nowMs, isRewinding, isNotebookGlowing) {
    const w = canvas.width;
    const h = canvas.height;
    targetCtx.save();

    // Warm fireplace flicker light pool
    const flicker = 0.06 + Math.sin(nowMs * 0.009) * 0.025;
    const fireGrad = targetCtx.createRadialGradient(556, 305, 20, 556, 340, 290);
    fireGrad.addColorStop(0, `rgba(255, 165, 55, ${flicker})`);
    fireGrad.addColorStop(1, 'rgba(255, 120, 20, 0)');
    targetCtx.fillStyle = fireGrad;
    targetCtx.fillRect(250, 80, 620, 480);

    // Notebook golden aura when memory is recalled
    if (isNotebookGlowing) {
      const pulse = 0.32 + Math.sin(nowMs * 0.015) * 0.14;
      const nbP = atlas.room?.placements?.notebook || DEFAULT_ATLAS.room.placements.notebook;
      const nbGrad = targetCtx.createRadialGradient(nbP.x, nbP.y - 38, 8, nbP.x, nbP.y - 38, 125);
      nbGrad.addColorStop(0, `rgba(255, 230, 125, ${pulse})`);
      nbGrad.addColorStop(0.6, `rgba(245, 175, 55, ${pulse * 0.45})`);
      nbGrad.addColorStop(1, 'rgba(245, 175, 55, 0)');
      targetCtx.fillStyle = nbGrad;
      targetCtx.fillRect(nbP.x - 140, nbP.y - 170, 280, 260);
    }

    // Mood-specific room tint
    if (mood === 'HEATED') {
      targetCtx.fillStyle = 'rgba(185, 28, 18, 0.14)';
      targetCtx.fillRect(0, 0, w, h);
    } else if (mood === 'DROWSY') {
      targetCtx.fillStyle = 'rgba(18, 28, 58, 0.28)';
      targetCtx.fillRect(0, 0, w, h);
    } else if (mood === 'SHOOK' || isRewinding) {
      targetCtx.fillStyle = 'rgba(88, 28, 135, 0.16)';
      targetCtx.fillRect(0, 0, w, h);
    }

    targetCtx.restore();
  }

  function drawVhsCanvasEffects(targetCtx, nowMs) {
    const w = canvas.width;
    const h = canvas.height;
    const reduced = prefersReducedMotion();

    targetCtx.save();

    // 1. Scanlines across the room canvas
    targetCtx.fillStyle = 'rgba(10, 4, 18, 0.28)';
    for (let y = 0; y < h; y += 4) {
      targetCtx.fillRect(0, y, w, 2);
    }

    if (!reduced) {
      // 2. Horizontal tracking noise bars & chromatic shift slices
      const barY = ((nowMs * 0.45) % (h + 120)) - 60;
      targetCtx.fillStyle = 'rgba(235, 210, 255, 0.22)';
      targetCtx.fillRect(0, barY, w, 18);
      targetCtx.fillStyle = 'rgba(0, 255, 240, 0.12)';
      targetCtx.fillRect(0, barY + 6, w, 4);
      targetCtx.fillStyle = 'rgba(255, 40, 120, 0.14)';
      targetCtx.fillRect(0, barY - 4, w, 4);

      // Static snow specks in tracking band
      for (let i = 0; i < 28; i++) {
        const sx = ((nowMs * 13 + i * 97) % w);
        const sy = (barY + ((i * 19) % 36) + h) % h;
        targetCtx.fillStyle = i % 2 === 0 ? 'rgba(255,255,255,0.65)' : 'rgba(180,120,255,0.5)';
        targetCtx.fillRect(sx, sy, 14 + (i % 18), 2);
      }
    }

    targetCtx.restore();
  }

  // requestAnimationFrame passes a page-load-relative timestamp, but every effect deadline
  // (vhsUntilMs, notebookRecallUntilMs, propHistory) is epoch ms from Date.now(). Ignore
  // the rAF argument so both sides use one clock; otherwise effects never end.
  function renderFrame() {
    if (isDestroyed) return;
    const nowMs = Date.now();

    const isRewinding = nowMs < vhsUntilMs;
    const isNotebookGlowing =
      nowMs < notebookRecallUntilMs ||
      currentState?.activity === 'writing' ||
      currentState?.mood === 'SHOOK';

    if (vhsOverlayEl && !vhsOverlayEl.hidden && !isRewinding) {
      vhsOverlayEl.hidden = true;
      vhsOverlayEl.classList.remove('is-rewinding');
    }

    if (canvas.classList && typeof canvas.classList.toggle === 'function') {
      canvas.classList.toggle('is-rewinding', isRewinding);
    }

    if (notebookIndicatorEl && !notebookIndicatorEl.hidden && nowMs >= notebookRecallUntilMs) {
      notebookIndicatorEl.classList.remove('is-glowing');
      if (currentState?.mood !== 'SHOOK') {
        notebookIndicatorEl.hidden = true;
      }
    }

    if (isRewinding !== lastEffectRewinding || isNotebookGlowing !== lastEffectNotebook) {
      lastEffectRewinding = isRewinding;
      lastEffectNotebook = isNotebookGlowing;
      if (typeof onEffectChange === 'function') {
        try {
          onEffectChange({ isRewinding, isNotebookGlowing, notebookReasonLabel });
        } catch {}
      }
    }

    ctx.save();
    ctx.imageSmoothingEnabled = false;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // 1. Room background
    const roomImg = images.room;
    if (roomImg && roomImg.complete && roomImg.naturalWidth > 0) {
      ctx.drawImage(roomImg, 0, 0, canvas.width, canvas.height);
    } else {
      ctx.fillStyle = '#2c180c';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      if (gated) {
        // Loading gate: room.png is not ready, so draw NOTHING else. No props, characters,
        // occluders or tints over a blank room, and the movement simulation stays put.
        ctx.restore();
        rafId = requestAnimationFrame(renderFrame);
        return;
      }
    }

    // 2. Continuous fireplace animation (4 frames @ 6.5 fps; plays backward during rewind),
    //    clipped to atlas.room.fire_clip so the sprite's rectangular rim never shows.
    const fireFrame = computeAnimationFrame([0, 1, 2, 3], 6.5, nowMs, {
      loop: true,
      rewindActive: isRewinding,
    });
    drawFireplace(ctx, fireFrame);

    // 3. Continuous football TV animation (4 frames @ 3 fps; plays backward during rewind),
    //    mapped onto the atlas tv_screen quad; same quad every frame -> no jitter.
    const tvFrame = computeAnimationFrame([0, 1, 2, 3], 3.0, nowMs, {
      loop: true,
      rewindActive: isRewinding,
    });
    drawTvScreen(ctx, tvFrame);

    // 4. Pumpkin pie consumption stage (0..7 mapped from vitals.stomach)
    // During VHS rewind, tween the pie backward toward whole pie (stage 0) as food reappears!
    let displayPieStage = pieStage;
    if (isRewinding) {
      const progress = clamp((nowMs - vhsStartedMs) / Math.max(1, vhsUntilMs - vhsStartedMs), 0, 1);
      displayPieStage = Math.max(0, Math.round(pieStage * (1 - progress)));
    }
    drawSprite(ctx, 'pie', PIE_FRAME_ORDER[displayPieStage] ?? displayPieStage, 'pie');

    // 5. Notebook (soul memory) prop
    // Idle = open book (frame 2); during memory recall / rollback = flips and glows (0->1->2->3->4->3->4->5->2)
    let notebookFrame = 2;
    if (nowMs < notebookRecallUntilMs) {
      const recallSeq = [0, 1, 2, 3, 4, 3, 4, 4, 5, 2];
      notebookFrame = computeAnimationFrame(recallSeq, 4.2, nowMs, {
        loop: false,
        startMs: notebookRecallStartedMs,
        rewindActive: isRewinding,
      });
    } else if (currentState?.mood === 'SHOOK' || currentState?.rollback?.detected) {
      // Gently pulse between glowing frames 3 and 4 while SHOOK
      notebookFrame = computeAnimationFrame([3, 4], 2.0, nowMs, { loop: true });
    }
    drawSprite(ctx, 'notebook', notebookFrame, 'notebook');

    // 6. Wall clock hands (advance with uptime, spin backward during VHS rewind)
    drawWallClockHands(ctx, nowMs, isRewinding);

    // 7. Characters — advance the movement simulation (paused during the VHS rewind,
    //    jumping to destinations under reduced motion), then depth-sort everyone by
    //    feet y so whoever stands further forward is drawn on top.
    const reduced = prefersReducedMotion();
    const frozen = reduced || isRewinding;
    const snap = movement.update(nowMs, { rewinding: isRewinding, reducedMotion: reduced });
    lastSnapshot = snap;
    const draws = {
      lisa: () => drawSeatedLady(ctx, 'aunt_lisa', snap.lisa, nowMs, frozen),
      june: () => drawSeatedLady(ctx, 'grandma_june', snap.june, nowMs, frozen),
      ray: () => drawRay(ctx, snap.ray, nowMs, frozen),
      gus: () => drawGus(ctx, snap.gus, nowMs, isRewinding, frozen),
    };
    // 8. Runtime occluders are depth-sorted WITH the characters: the table bands cover
    //    the far-side sitters' legs but never Gus at his chair in front of the table;
    //    the backrest of his chair (posts, rails, slats) is drawn over him.
    const order = buildDrawOrder(['lisa', 'june', 'ray', 'gus'].map((id) => ({ id, depthY: snap[id].depthY })));
    for (const item of order) {
      if (item.kind === 'character') draws[item.id]();
      else drawRuntimeOccluder(ctx, item.id);
    }
    // Atlas cut-outs (sofa backrest, table top) stay on top of everybody.
    drawForeground(ctx);

    // 9. Pixel "Z" glyphs drifting up from sleeping Gus's head (lying on the sofa).
    if (snap.gus.phase === 'sleep' && !isRewinding) {
      drawZzz(ctx, movement.getGusHeadAnchor(), nowMs);
    }
    const activeAnim = { mood: isRewinding ? 'SHOOK' : gusAnim.mood };

    // 10. Atmospheric lighting & mood tint
    drawMoodAtmosphere(ctx, activeAnim.mood, nowMs, isRewinding, isNotebookGlowing);

    // 11. VHS Rewind scanlines & tracking glitch on canvas
    if (isRewinding) {
      drawVhsCanvasEffects(ctx, nowMs);
    }

    ctx.restore();
    rafId = requestAnimationFrame(renderFrame);
  }

  // Click handler on canvas: clicking near the notebook scrolls/highlights the memory panel
  function handleCanvasClick(event) {
    if (typeof onNotebookClick !== 'function') return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const cx = (event.clientX - rect.left) * scaleX;
    const cy = (event.clientY - rect.top) * scaleY;
    const nbP = atlas.room?.placements?.notebook || DEFAULT_ATLAS.room.placements.notebook;
    if (Math.abs(cx - nbP.x) < 110 && Math.abs(cy - (nbP.y - 40)) < 95) {
      triggerMemoryRecall('notebook_clicked', Date.now());
      onNotebookClick();
    }
  }

  canvas.addEventListener('click', handleCanvasClick);
  rafId = requestAnimationFrame(renderFrame);

  return {
    applyState,
    triggerVhsRewind,
    triggerMemoryRecall,
    getAtlas: () => atlas,
    // Gus's rect and head anchor follow his LIVE position (walking, lying, getting up).
    getHotspotRects: () => ({
      ...getRoomHotspotRects(currentState || {}, atlas),
      gus: movement.getGusHotspot(),
    }),
    getGusHeadAnchor: () => movement.getGusHeadAnchor(),
    getMovementSnapshot: () => lastSnapshot || movement.getSnapshot(),
    triggerRayTrip: () => movement.triggerRayTrip(),
    getAssetStatus,
    getStateSummary() {
      return {
        isLoading: !isRoomReady(),
        rewindPending: pendingRewind,
        gusAnim,
        movement: lastSnapshot || movement.getSnapshot(),
        pieStage,
        isRewinding: Date.now() < vhsUntilMs,
        isNotebookGlowing: Date.now() < notebookRecallUntilMs,
        notebookReasonLabel,
      };
    },
    destroy() {
      isDestroyed = true;
      if (loader) loader.destroy();
      if (atlasTimer !== null) clearTimer(atlasTimer);
      if (rafId !== null) cancelAnimationFrame(rafId);
      canvas.removeEventListener('click', handleCanvasClick);
    },
  };
}
