// web/room.js
// Pure logic + Canvas 2D renderer for Uncle Gus M4 2.5D Pixel-Art Thanksgiving Room.
// Pure functions are exported at the top so `node --test web/tests/` can verify
// mood->animation mapping, stomach->pie stage, rollback->VHS trigger edge detection,
// and memory-recall notebook trigger without a DOM.

import { MOODS, clamp } from './state_view.js';

export const PIE_STAGES = 8; // Stages 0..7 (0 = full pie, 7 = empty crumbs)
// pie.jpeg is not drawn in eating order: frame 5 is the whole pie cut into slices and
// frame 4 already has two slices gone. Map consumption stage -> pie.png frame index.
export const PIE_FRAME_ORDER = Object.freeze([0, 5, 1, 2, 3, 4, 6, 7]);
export const VHS_DURATION_MS = 1800; // Duration of the active VHS rewind climax
export const VHS_REDUCED_DURATION_MS = 900; // Shorter, toned-down duration when prefers-reduced-motion
export const NOTEBOOK_RECALL_DURATION_MS = 2600; // Duration of notebook open/glow/flip sequence

/**
 * Pure mapping from Gus's state (`mood` and `activity`) to the sprite animation descriptor.
 * - DROWSY and GROGGY (or activity `on_couch` / `waking`) use `gus_seated` at `gus_couch`.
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
      sheet: 'gus_seated',
      row: 1,
      frames: [4, 5, 6, 7],
      fps: 2.0,
      placement: 'gus_couch',
      isSeated: true,
    };
  }

  if (rawMood === 'GROGGY' || activity === 'waking') {
    return {
      key: 'GROGGY',
      mood: rawMood,
      sheet: 'gus_seated',
      row: 2,
      frames: [8, 9, 10, 11],
      fps: 3.0,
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

// Default fallback atlas metadata if fetch('assets/sprites/atlas.json') has not resolved yet
export const DEFAULT_ATLAS = Object.freeze({
  room: {
    file: 'room.png',
    width: 1376,
    height: 768,
    placements: {
      fireplace: { x: 556, y: 286, scale: 0.90 },
      television: { x: 1054, y: 395, scale: 0.72, shear_y: 0.44 },
      pie: { x: 421, y: 369, scale: 0.88 },
      notebook: { x: 369, y: 291, scale: 0.72 },
      gus_table: { x: 790, y: 540, scale: 2.15 },
      gus_couch: { x: 995, y: 605, scale: 1.85 },
      wall_clock: { x: 1118, y: 157, radius: 44 },
    },
  },
  sheets: {
    gus_standing: { file: 'gus-standing.png', cols: 4, rows: 6, frame_size: [106, 104], anchor: [53, 102] },
    gus_seated: { file: 'gus-seated.png', cols: 4, rows: 3, frame_size: [120, 140], anchor: [60, 137] },
    fireplace: { file: 'fireplace.png', cols: 4, rows: 1, frame_size: [160, 120], anchor: [80, 118] },
    television: { file: 'television.png', cols: 4, rows: 1, frame_size: [160, 130], anchor: [80, 128] },
    pie: { file: 'pie.png', cols: 4, rows: 2, frame_size: [112, 90], anchor: [56, 87] },
    notebook: { file: 'notebook.png', cols: 3, rows: 2, frame_size: [128, 116], anchor: [64, 113] },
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

  const gusRect =
    gusPlacement === 'gus_couch'
      ? {
          x: Math.round(gp.x - 90),
          y: Math.round(gp.y - 223),
          w: 180,
          h: 226,
          placement: 'gus_couch',
          isSeated: true,
        }
      : {
          x: Math.round(gp.x - 88),
          y: Math.round(gp.y - 204),
          w: 176,
          h: 210,
          placement: 'gus_table',
          isSeated: false,
        };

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
} = {}) {
  if (!canvas || typeof canvas.getContext !== 'function') {
    return {
      applyState() {},
      triggerVhsRewind() {},
      triggerMemoryRecall() {},
      getAtlas: () => DEFAULT_ATLAS,
      getHotspotRects: () => getRoomHotspotRects({}, DEFAULT_ATLAS),
      getGusHeadAnchor: () => getGusHeadAnchor({}, DEFAULT_ATLAS),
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

  function loadImage(key, filename) {
    if (typeof Image === 'undefined') return;
    const img = new Image();
    img.decoding = 'async';
    img.src = `${spritesBaseUrl}/${filename}`;
    images[key] = img;
  }

  // Eagerly load room + all 6 sprite sheets
  loadImage('room', 'room.png');
  loadImage('gus_standing', 'gus-standing.png');
  loadImage('gus_seated', 'gus-seated.png');
  loadImage('fireplace', 'fireplace.png');
  loadImage('television', 'television.png');
  loadImage('pie', 'pie.png');
  loadImage('notebook', 'notebook.png');

  // Also fetch atlas.json in background to sync exact anchors
  if (typeof fetch === 'function') {
    fetch(`${spritesBaseUrl}/atlas.json`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!isDestroyed && data && data.room && data.sheets) {
          atlas = data;
          if (typeof onAtlasLoad === 'function') {
            try { onAtlasLoad(atlas); } catch {}
          }
        }
      })
      .catch(() => {});
  }

  function triggerVhsRewind(nowMs = Date.now()) {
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
      targetCtx.translate(Math.round(p.x), Math.round(p.y));
      targetCtx.transform(1, p.shear_y, 0, 1, 0, 0);
      const dx = Math.round(-ax * scale);
      const dy = Math.round(-ay * scale - (dw * p.shear_y) * 0.45);
      targetCtx.drawImage(img, sx, sy, sw, sh, dx, dy, dw, dh);
    } else {
      const dx = Math.round(p.x - ax * scale);
      const dy = Math.round(p.y - ay * scale);
      targetCtx.drawImage(img, sx, sy, sw, sh, dx, dy, dw, dh);
    }

    targetCtx.restore();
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
    }

    // 2. Continuous fireplace animation (4 frames @ 6.5 fps; plays backward during rewind)
    const fireFrame = computeAnimationFrame([0, 1, 2, 3], 6.5, nowMs, {
      loop: true,
      rewindActive: isRewinding,
    });
    drawSprite(ctx, 'fireplace', fireFrame, 'fireplace');

    // 3. Continuous football TV animation (4 frames @ 3.0 fps; plays backward during rewind)
    const tvFrame = computeAnimationFrame([0, 1, 2, 3], 3.0, nowMs, {
      loop: true,
      rewindActive: isRewinding,
    });
    drawSprite(ctx, 'television', tvFrame, 'television');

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

    // 7. Uncle Gus character sprite (standing at table or seated on couch)
    const activeAnim = isRewinding
      ? selectGusAnimation({ mood: 'SHOOK', activity: 'at_table' })
      : gusAnim;
    const gusFrame = computeAnimationFrame(activeAnim.frames, activeAnim.fps, nowMs, {
      loop: true,
      rewindActive: isRewinding,
    });
    drawSprite(ctx, activeAnim.sheet, gusFrame, activeAnim.placement);

    // 8. Atmospheric lighting & mood tint
    drawMoodAtmosphere(ctx, activeAnim.mood, nowMs, isRewinding, isNotebookGlowing);

    // 9. VHS Rewind scanlines & tracking glitch on canvas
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
    getHotspotRects: () => getRoomHotspotRects(currentState || {}, atlas),
    getGusHeadAnchor: () => getGusHeadAnchor(currentState || {}, atlas),
    getStateSummary() {
      return {
        gusAnim,
        pieStage,
        isRewinding: Date.now() < vhsUntilMs,
        isNotebookGlowing: Date.now() < notebookRecallUntilMs,
        notebookReasonLabel,
      };
    },
    destroy() {
      isDestroyed = true;
      if (rafId !== null) cancelAnimationFrame(rafId);
      canvas.removeEventListener('click', handleCanvasClick);
    },
  };
}
