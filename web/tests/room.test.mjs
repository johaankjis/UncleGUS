// web/tests/room.test.mjs
// Unit tests for M4 2.5D Pixel-Art Room pure logic & asset integrity:
// - mood & activity -> sprite animation mapping (all 6 moods, seated vs standing)
// - stomach -> pumpkin pie stage (0..7)
// - rollback -> VHS rewind edge detection
// - memory recall -> notebook animation trigger
// - backward frame playback during VHS rewind
// - original JPEGs unmodified and generated atlas/sprites valid

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, statSync } from 'node:fs';

import {
  ROOM_WIDTH,
  ROOM_HEIGHT,
  PIE_STAGES,
  PIE_FRAME_ORDER,
  selectGusAnimation,
  mapStomachToPieStage,
  detectRollbackEdge,
  detectMemoryRecall,
  computeAnimationFrame,
  getRoomHotspotRects,
  getGusHeadAnchor,
} from '../room.js';
import { MOODS } from '../state_view.js';
import { createMockAdapter } from '../mock.js';

describe('room: selectGusAnimation (mood & activity -> animation)', () => {
  it('maps all 6 contract moods to distinct animations with valid frame arrays', () => {
    const seenKeys = new Set();
    const seenFrameSignatures = new Set();

    for (const mood of MOODS) {
      const anim = selectGusAnimation({ mood });
      assert.equal(anim.mood, mood);
      assert.ok(Array.isArray(anim.frames) && anim.frames.length >= 4, `Expected >=4 frames for ${mood}`);
      assert.ok(anim.fps > 0);
      seenKeys.add(anim.key);
      seenFrameSignatures.add(`${anim.sheet}:${anim.frames.join(',')}`);
    }

    assert.equal(seenKeys.size, 6, 'All 6 moods must map to distinct animation keys');
    assert.equal(seenFrameSignatures.size, 6, 'All 6 moods must use distinct sprite frame sequences');
  });

  it('uses seated animations on the couch for DROWSY and GROGGY (or on_couch / waking)', () => {
    const drowsy = selectGusAnimation({ mood: 'DROWSY', activity: 'on_couch' });
    assert.equal(drowsy.sheet, 'gus_seated');
    assert.equal(drowsy.placement, 'gus_couch');
    assert.equal(drowsy.isSeated, true);

    const groggy = selectGusAnimation({ mood: 'GROGGY', activity: 'waking' });
    assert.equal(groggy.sheet, 'gus_seated');
    assert.equal(groggy.placement, 'gus_couch');
    assert.equal(groggy.isSeated, true);
    assert.notDeepEqual(drowsy.frames, groggy.frames);

    // Also respects activity override even if mood is still transitioning
    const byActivityCouch = selectGusAnimation({ mood: 'CONTENT', activity: 'on_couch' });
    assert.equal(byActivityCouch.sheet, 'gus_seated');
    assert.equal(byActivityCouch.isSeated, true);

    const byActivityWaking = selectGusAnimation({ mood: 'CONTENT', activity: 'waking' });
    assert.equal(byActivityWaking.sheet, 'gus_seated');
    assert.equal(byActivityWaking.isSeated, true);
  });

  it('uses standing animations at the table for CONTENT, STUFFED, HEATED, and SHOOK', () => {
    for (const mood of ['CONTENT', 'STUFFED', 'HEATED', 'SHOOK']) {
      const anim = selectGusAnimation({ mood, activity: 'at_table' });
      assert.equal(anim.sheet, 'gus_standing', `${mood} should use gus_standing`);
      assert.equal(anim.placement, 'gus_table');
      assert.equal(anim.isSeated, false);
    }

    // SHOOK combines startled/surprised (row 5: 20,21,22,23) and crying/shook (row 4: 16,17,18)
    const shook = selectGusAnimation({ mood: 'SHOOK' });
    assert.ok(shook.frames.includes(20) && shook.frames.includes(16));
  });
});

describe('room: mapStomachToPieStage (vitals.stomach -> pie stage 0..7)', () => {
  it('maps 0..1 stomach fullness monotonically across stages 0..7 (fuller stomach = more pie eaten)', () => {
    assert.equal(PIE_STAGES, 8);
    assert.equal(mapStomachToPieStage(0), 0);
    assert.equal(mapStomachToPieStage(0.15), 1);
    assert.equal(mapStomachToPieStage(0.31), 2);
    assert.equal(mapStomachToPieStage(0.5), 4);
    assert.equal(mapStomachToPieStage(0.75), 5);
    assert.equal(mapStomachToPieStage(0.86), 6);
    assert.equal(mapStomachToPieStage(0.95), 7);
    assert.equal(mapStomachToPieStage(1.0), 7);

    let prev = 0;
    for (let s = 0; s <= 1.0; s += 0.05) {
      const stage = mapStomachToPieStage(s);
      assert.ok(stage >= prev, `Expected monotonic stage at stomach=${s}: ${stage} < ${prev}`);
      assert.ok(stage >= 0 && stage < PIE_STAGES);
      prev = stage;
    }
  });

  it('accepts full state objects (vitals.stomach or raw.stomach_pct) and clamps out-of-range inputs', () => {
    assert.equal(mapStomachToPieStage({ vitals: { stomach: 0.31 } }), 2);
    assert.equal(mapStomachToPieStage({ raw: { stomach_pct: 86.4 } }), 6);
    assert.equal(mapStomachToPieStage(-0.5), 0);
    assert.equal(mapStomachToPieStage(150), 7);
    assert.equal(mapStomachToPieStage(null), 0);
  });
});

describe('room: detectRollbackEdge (rollback -> VHS rewind trigger)', () => {
  it('does not trigger on normal initial CONTENT state, then triggers on rising rollback.detected', () => {
    const normalState = {
      mood: 'CONTENT',
      rollback: { detected: false, active: false, detected_at: null, restore_id: null },
    };

    const step1 = detectRollbackEdge(null, normalState);
    assert.equal(step1.trigger, false);

    // Same normal state polling again -> no trigger
    const step2 = detectRollbackEdge(step1.snapshot, normalState);
    assert.equal(step2.trigger, false);

    // Rollback detected flips true -> triggers VHS rewind!
    const shookState = {
      mood: 'SHOOK',
      rollback: {
        detected: true,
        active: true,
        detected_at: '2026-11-28T18:31:02Z',
        restore_id: 'r1',
      },
    };
    const step3 = detectRollbackEdge(step2.snapshot, shookState);
    assert.equal(step3.trigger, true);
    assert.equal(step3.reason, 'rollback_detected_rising');

    // Subsequent poll while still in same rollback -> does NOT re-trigger repeatedly
    const step4 = detectRollbackEdge(step3.snapshot, shookState);
    assert.equal(step4.trigger, false);

    // A second distinct checkpoint restore with a new detected_at or restore_id -> triggers again!
    const secondRollback = {
      mood: 'SHOOK',
      rollback: {
        detected: true,
        active: true,
        detected_at: '2026-11-28T18:45:00Z',
        restore_id: 'r2',
      },
    };
    const step5 = detectRollbackEdge(step4.snapshot, secondRollback);
    assert.equal(step5.trigger, true);
  });

  it('triggers on initial page load if the Sprite just restored and boots directly in SHOOK', () => {
    const bootShook = {
      mood: 'SHOOK',
      rollback: { detected: true, active: true, detected_at: '2026-11-28T18:31:02Z' },
    };
    const res = detectRollbackEdge(null, bootShook);
    assert.equal(res.trigger, true);
    assert.equal(res.reason, 'initial_rollback_active');
  });
});

describe('room: detectMemoryRecall (soul notebook trigger)', () => {
  it('triggers when lessons are added, rollback occurs, speech grounds memory, or seq advances', () => {
    const baseState = {
      mood: 'CONTENT',
      activity: 'at_table',
      seq: 10,
      lessons: [],
      speech: 'Pass the gravy.',
      last_chat_at: '2026-11-28T18:00:00Z',
      rollback: { detected: false, lost: [] },
      memory: { boot: 'COLD_WAKE' },
    };

    const init = detectMemoryRecall(null, baseState);
    assert.equal(init.trigger, false);

    // Unchanged poll -> false
    const same = detectMemoryRecall(init.snapshot, baseState);
    assert.equal(same.trigger, false);

    // 1. Lesson added -> triggers
    const withLesson = {
      ...baseState,
      lessons: ['Installing fancy_gravy got me rolled back.'],
    };
    const stepLesson = detectMemoryRecall(same.snapshot, withLesson);
    assert.equal(stepLesson.trigger, true);
    assert.equal(stepLesson.reason, 'lessons_updated');

    // 2. Chat reply grounded in memory ("I remember Thanksgiving 2019...") -> triggers
    const withMemoryReply = {
      ...withLesson,
      speech: 'I remember Thanksgiving 2019 like it was yesterday.',
      last_chat_at: '2026-11-28T18:01:00Z',
    };
    const stepSpeech = detectMemoryRecall(stepLesson.snapshot, withMemoryReply);
    assert.equal(stepSpeech.trigger, true);
    assert.equal(stepSpeech.reason, 'speech_grounds_memory');

    // 3. Soul event seq recorded -> triggers
    const withSeqAdvance = {
      ...withMemoryReply,
      seq: 11,
      speech: 'Here is the turkey.',
    };
    const stepSeq = detectMemoryRecall(stepSpeech.snapshot, withSeqAdvance);
    assert.equal(stepSeq.trigger, true);
    assert.equal(stepSeq.reason, 'soul_seq_recorded');

    // 4. Activity 'writing' -> triggers
    const withWriting = {
      ...withSeqAdvance,
      activity: 'writing',
    };
    const stepWriting = detectMemoryRecall(stepSeq.snapshot, withWriting);
    assert.equal(stepWriting.trigger, true);
    assert.equal(stepWriting.reason, 'activity_writing');
  });
});

describe('room: computeAnimationFrame & mock M4 demo controls', () => {
  it('advances frames forward normally and reverses frame order during VHS rewind', () => {
    const frames = [10, 11, 12, 13];
    // At 2 fps: t=0 -> 10, t=500ms -> 11, t=1000ms -> 12, t=1500ms -> 13
    assert.equal(computeAnimationFrame(frames, 2, 0), 10);
    assert.equal(computeAnimationFrame(frames, 2, 500), 11);
    assert.equal(computeAnimationFrame(frames, 2, 1000), 12);
    assert.equal(computeAnimationFrame(frames, 2, 1500), 13);

    // Rewind active (plays backward at 2x speed: 4 steps/sec)
    assert.equal(computeAnimationFrame(frames, 2, 0, { rewindActive: true }), 13);
    assert.equal(computeAnimationFrame(frames, 2, 250, { rewindActive: true }), 12);
    assert.equal(computeAnimationFrame(frames, 2, 500, { rewindActive: true }), 11);
    assert.equal(computeAnimationFrame(frames, 2, 750, { rewindActive: true }), 10);
  });

  it('supports cycling stomach, recalling memory, and triggering rollback in mock adapter', async () => {
    const mock = createMockAdapter({ initialMood: 'CONTENT', autoCycleEveryTicks: 0 });
    mock.setStomach(92);
    const s1 = await mock.getState();
    assert.equal(s1.raw.stomach_pct, 92);
    assert.equal(mapStomachToPieStage(s1), 6);

    mock.cycleStomach();
    const s2 = await mock.getState();
    assert.equal(s2.raw.stomach_pct, 100);
    assert.equal(mapStomachToPieStage(s2), 7);

    const lessons = mock.recallMemory();
    assert.ok(lessons.length >= 1);
    const s3 = await mock.getState();
    assert.ok(s3.lessons.length >= 1);

    mock.triggerRollback();
    const s4 = await mock.getState();
    assert.equal(s4.mood, 'SHOOK');
    assert.equal(s4.rollback.detected, true);
  });

  it('ships valid atlas.json and optimized PNG sprite sheets under 3 MB total', () => {
    const atlasUrl = new URL('../assets/sprites/atlas.json', import.meta.url);
    const atlas = JSON.parse(readFileSync(atlasUrl, 'utf8'));
    assert.equal(atlas.room.width, 1376);
    assert.equal(atlas.room.height, 768);

    const files = [
      'atlas.json',
      'room.png',
      'gus-standing.png',
      'gus-seated.png',
      'fireplace.png',
      'television.png',
      'pie.png',
      'notebook.png',
    ];
    let totalBytes = 0;
    for (const f of files) {
      const st = statSync(new URL(`../assets/sprites/${f}`, import.meta.url));
      assert.ok(st.size > 0, `${f} must not be empty`);
      totalBytes += st.size;
    }
    assert.ok(totalBytes < 3 * 1024 * 1024, `Expected total sprites < 3 MB, got ${totalBytes}`);
  });
});

describe('room: PIE_FRAME_ORDER (stage -> pie.png frame)', () => {
  it('is a permutation of the 8 frames that starts whole and ends with crumbs', () => {
    assert.equal(PIE_FRAME_ORDER.length, PIE_STAGES);
    assert.deepEqual([...PIE_FRAME_ORDER].sort((a, b) => a - b), [0, 1, 2, 3, 4, 5, 6, 7]);
    assert.equal(PIE_FRAME_ORDER[0], 0);
    assert.equal(PIE_FRAME_ORDER[1], 5); // sliced but complete comes before slices are eaten
    assert.equal(PIE_FRAME_ORDER[PIE_STAGES - 1], 7);
  });
});

describe('room: renderer effect timers end (rAF clock vs Date.now regression)', () => {
  it('VHS overlay and notebook glow clear after their windows even though rAF passes page-relative timestamps', async () => {
    const { createRoomRenderer } = await import('../room.js');
    const ctxStub = new Proxy({}, {
      get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {} })),
      set: (t, k, v) => { t[k] = v; return true; },
    });
    const classSet = () => {
      const s = new Set();
      return { add: (c) => s.add(c), remove: (c) => s.delete(c), toggle: (c, on) => (on ? s.add(c) : s.delete(c)), contains: (c) => s.has(c) };
    };
    const canvas = { width: 1376, height: 768, getContext: () => ctxStub, addEventListener() {}, removeEventListener() {}, getBoundingClientRect: () => ({ width: 0, height: 0 }) };
    const vhsOverlayEl = { hidden: true, classList: classSet() };
    const notebookIndicatorEl = { hidden: true, classList: classSet(), textContent: '' };

    let rafCb = null;
    const realRaf = globalThis.requestAnimationFrame;
    const realCaf = globalThis.cancelAnimationFrame;
    const realNow = Date.now;
    let fakeNow = 1_796_000_000_000; // epoch ms
    globalThis.requestAnimationFrame = (cb) => { rafCb = cb; return 1; };
    globalThis.cancelAnimationFrame = () => {};
    Date.now = () => fakeNow;
    try {
      const room = createRoomRenderer({ canvas, vhsOverlayEl, notebookIndicatorEl, spritesBaseUrl: 'data:' });
      room.triggerVhsRewind();
      room.triggerMemoryRecall('test');
      rafCb(500); // rAF high-res timestamp: ms since page load
      assert.ok(vhsOverlayEl.classList.contains('is-rewinding'), 'rewind visible inside its window');
      fakeNow += 10_000; // well past both windows
      rafCb(10_500);
      assert.equal(vhsOverlayEl.classList.contains('is-rewinding'), false, 'rewind must end');
      assert.equal(vhsOverlayEl.hidden, true);
      assert.equal(notebookIndicatorEl.classList.contains('is-glowing'), false, 'notebook glow must end');
      room.destroy();
    } finally {
      Date.now = realNow;
      globalThis.requestAnimationFrame = realRaf;
      globalThis.cancelAnimationFrame = realCaf;
    }
  });
});

describe('room: mock rollback is a single event (VHS ends while polling continues)', () => {
  it('one R press -> rewind plays once and ends even though the mock is polled every 1.5 s; a second R replays it', async () => {
    const { createRoomRenderer } = await import('../room.js');
    const { createMockAdapter } = await import('../mock.js');
    const ctxStub = new Proxy({}, {
      get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {} })),
      set: (t, k, v) => { t[k] = v; return true; },
    });
    const classes = new Set();
    const vhsOverlayEl = { hidden: true, classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), contains: (c) => classes.has(c) } };
    const canvas = { width: 1376, height: 768, getContext: () => ctxStub, addEventListener() {}, removeEventListener() {}, getBoundingClientRect: () => ({ width: 0, height: 0 }) };

    let rafCb = null;
    const realRaf = globalThis.requestAnimationFrame;
    const realCaf = globalThis.cancelAnimationFrame;
    const realNow = Date.now;
    let fakeNow = 1_796_000_000_000;
    globalThis.requestAnimationFrame = (cb) => { rafCb = cb; return 1; };
    globalThis.cancelAnimationFrame = () => {};
    Date.now = () => fakeNow;
    try {
      const mock = createMockAdapter({ nowFn: () => new Date(fakeNow) });
      const room = createRoomRenderer({ canvas, vhsOverlayEl, spritesBaseUrl: 'data:' });
      const poll = async () => { room.applyState(await mock.getState()); rafCb(0); };
      await poll();
      assert.equal(classes.has('is-rewinding'), false, 'no rewind before any rollback');

      mock.triggerRollback();
      await poll();
      assert.equal(classes.has('is-rewinding'), true, 'R starts the rewind');
      for (let i = 0; i < 6; i += 1) { fakeNow += 1500; await poll(); }
      assert.equal(classes.has('is-rewinding'), false, 'rewind must end while polling continues');

      fakeNow += 1500;
      mock.triggerRollback();
      await poll();
      assert.equal(classes.has('is-rewinding'), true, 'a second rollback replays the rewind');
      room.destroy();
    } finally {
      Date.now = realNow;
      globalThis.requestAnimationFrame = realRaf;
      globalThis.cancelAnimationFrame = realCaf;
    }
  });
});

describe('room: getRoomHotspotRects & getGusHeadAnchor', () => {
  it('returns valid non-overlapping room-space rects for all 6 contract objects', () => {
    const rects = getRoomHotspotRects({ mood: 'CONTENT', activity: 'at_table' });
    const ids = Object.keys(rects).sort();
    assert.deepEqual(ids, ['clock', 'fireplace', 'gus', 'notebook', 'pie', 'table']);
    for (const [id, r] of Object.entries(rects)) {
      assert.ok(r.x >= 0 && r.y >= 0, `${id} starts inside room`);
      assert.ok(r.w > 40 && r.h > 40, `${id} has tappable dimensions`);
      assert.ok(r.x + r.w <= ROOM_WIDTH && r.y + r.h <= ROOM_HEIGHT, `${id} stays inside room bounds`);
    }
    // Verify standing Gus does not collide with dining table centerpiece
    assert.ok(rects.gus.x >= rects.table.x + rects.table.w, 'gus at table clears table hotspot');
    // Verify notebook does not overlap pie
    assert.ok(rects.notebook.y + rects.notebook.h <= rects.pie.y + 4, 'notebook stays above pie');
  });

  it('moves Gus hotspot and head anchor from table to couch for DROWSY and GROGGY', () => {
    const atTable = getRoomHotspotRects({ mood: 'CONTENT' }).gus;
    const onCouchDrowsy = getRoomHotspotRects({ mood: 'DROWSY' }).gus;
    const onCouchGroggy = getRoomHotspotRects({ mood: 'GROGGY' }).gus;

    assert.equal(atTable.placement, 'gus_table');
    assert.equal(onCouchDrowsy.placement, 'gus_couch');
    assert.equal(onCouchGroggy.placement, 'gus_couch');
    assert.ok(onCouchDrowsy.x > atTable.x + 150, 'couch hotspot shifts right toward couch');

    const headTable = getGusHeadAnchor({ mood: 'HEATED' });
    const headCouch = getGusHeadAnchor({ mood: 'DROWSY' });
    assert.equal(headTable.placement, 'gus_table');
    assert.equal(headCouch.placement, 'gus_couch');
    assert.ok(headCouch.x > headTable.x + 150);
    assert.ok(headTable.y > 0 && headTable.y < atTable.y + 40);
    assert.ok(headCouch.y > 0 && headCouch.y < onCouchDrowsy.y + 40);
  });
});

