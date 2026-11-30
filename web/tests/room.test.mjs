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
  DEFAULT_ATLAS,
  FAMILY_IDLE,
  familyIdleFrame,
  computeTvScreenTransform,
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
      assert.ok(Array.isArray(anim.frames) && anim.frames.length >= 1, `Expected >=1 frames for ${mood}`);
      assert.ok(anim.fps > 0);
      seenKeys.add(anim.key);
      seenFrameSignatures.add(`${anim.sheet}:${anim.frames.join(',')}`);
    }

    assert.equal(seenKeys.size, 6, 'All 6 moods must map to distinct animation keys');
    assert.equal(seenFrameSignatures.size, 6, 'All 6 moods must use distinct sprite frame sequences');
  });

  it('uses only rear-facing gus_rear frames on the couch for DROWSY and GROGGY (or on_couch / waking)', () => {
    const drowsy = selectGusAnimation({ mood: 'DROWSY', activity: 'on_couch' });
    assert.equal(drowsy.sheet, 'gus_rear');
    assert.equal(drowsy.placement, 'gus_couch');
    assert.equal(drowsy.isSeated, true);
    // Asleep on the sofa: exactly the single back-view frame.
    assert.deepEqual(drowsy.frames, [0]);

    const groggy = selectGusAnimation({ mood: 'GROGGY', activity: 'waking' });
    assert.equal(groggy.sheet, 'gus_rear');
    assert.equal(groggy.placement, 'gus_couch');
    assert.equal(groggy.isSeated, true);
    // "Watching TV" from behind: mostly frame 0, a head turn (3), arms up cheering (11).
    assert.deepEqual(groggy.frames, [0, 0, 0, 0, 3, 0, 0, 0, 11, 11]);
    assert.ok(groggy.fps > 0);
    assert.notDeepEqual(drowsy.frames, groggy.frames);

    // Also respects activity override even if mood is still transitioning
    const byActivityCouch = selectGusAnimation({ mood: 'CONTENT', activity: 'on_couch' });
    assert.equal(byActivityCouch.sheet, 'gus_rear');
    assert.equal(byActivityCouch.isSeated, true);

    const byActivityWaking = selectGusAnimation({ mood: 'CONTENT', activity: 'waking' });
    assert.equal(byActivityWaking.sheet, 'gus_rear');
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
      'gus-rear.png',
      'family-seated.png',
      'family-standing.png',
      'fg-sofa.png',
      'fg-table.png',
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


describe('room: sofa Gus uses only rear-facing gus_rear frames', () => {
  // gus_rear rear-facing frames: 0 (back view), 3 (back view, head turn), 11 (back view, arms up).
  const REAR_FRAMES = new Set([0, 3, 11]);

  it('DROWSY and GROGGY reference only gus_rear frames {0,3,11} and never gus_seated', () => {
    const states = [
      { mood: 'DROWSY' },
      { mood: 'DROWSY', activity: 'on_couch' },
      { mood: 'GROGGY' },
      { mood: 'GROGGY', activity: 'waking' },
      { mood: 'CONTENT', activity: 'on_couch' },
      { mood: 'CONTENT', activity: 'waking' },
    ];
    for (const state of states) {
      const anim = selectGusAnimation(state);
      assert.equal(anim.placement, 'gus_couch', JSON.stringify(state));
      assert.equal(anim.sheet, 'gus_rear', `couch animation must not use ${anim.sheet}`);
      assert.ok(anim.frames.length >= 1);
      for (const f of anim.frames) {
        assert.ok(REAR_FRAMES.has(f), `couch frame ${f} must be rear-facing (in {0,3,11})`);
      }
    }
  });

  it('no couch animation for any mood/activity ever mixes front-facing frames', () => {
    // Exhaustive: every mood with every known activity must keep couch animations rear-facing.
    const activities = ['', 'at_table', 'on_couch', 'waking', 'writing'];
    for (const mood of MOODS) {
      for (const activity of activities) {
        const anim = selectGusAnimation({ mood, activity });
        if (anim.placement !== 'gus_couch') continue;
        assert.equal(anim.sheet, 'gus_rear');
        for (const f of anim.frames) {
          assert.ok(REAR_FRAMES.has(f), `${mood}/${activity}: frame ${f} is front-facing`);
        }
      }
    }
  });
});

describe('room: couch hotspot & speech anchor follow atlas values', () => {
  const atlasJson = JSON.parse(readFileSync(new URL('../assets/sprites/atlas.json', import.meta.url), 'utf8'));
  const couchPlacement = atlasJson.room.placements.gus_couch;
  // Sofa area in room space (art-defined): Gus's couch occupies roughly x 1000-1200, y 330-500.
  const SOFA = { x0: 1000, x1: 1200, y0: 330, y1: 500 };

  it('hotspot equals the atlas [x,y,w,h] and lies within the sofa area', () => {
    const rects = getRoomHotspotRects({ mood: 'DROWSY' }, atlasJson);
    const [hx, hy, hw, hh] = couchPlacement.hotspot;
    assert.deepEqual([rects.gus.x, rects.gus.y, rects.gus.w, rects.gus.h], [hx, hy, hw, hh]);
    assert.equal(rects.gus.placement, 'gus_couch');
    assert.equal(rects.gus.isSeated, true);
    assert.ok(rects.gus.x >= SOFA.x0 && rects.gus.x <= SOFA.x1, `hotspot x ${rects.gus.x} in sofa area`);
    assert.ok(rects.gus.y >= SOFA.y0 && rects.gus.y <= SOFA.y1, `hotspot y ${rects.gus.y} in sofa area`);
    assert.ok(rects.gus.x + rects.gus.w <= SOFA.x1 + 60);
    assert.ok(rects.gus.y + rects.gus.h <= SOFA.y1 + 30);
    // Same values also come out of the DEFAULT_ATLAS fallback.
    const fallbackRects = getRoomHotspotRects({ mood: 'DROWSY' }, DEFAULT_ATLAS);
    assert.deepEqual(fallbackRects.gus, rects.gus, 'DEFAULT_ATLAS fallback matches atlas.json');
  });

  it('head anchor equals the atlas [x,y] and lies within the sofa area', () => {
    const head = getGusHeadAnchor({ mood: 'DROWSY' }, atlasJson);
    assert.deepEqual([head.x, head.y], couchPlacement.head);
    assert.equal(head.placement, 'gus_couch');
    assert.ok(head.x >= SOFA.x0 && head.x <= SOFA.x1, `head x ${head.x} in sofa area`);
    assert.ok(head.y >= SOFA.y0 && head.y <= SOFA.y1, `head y ${head.y} in sofa area`);
    // GROGGY shares the couch placement/head.
    const groggyHead = getGusHeadAnchor({ mood: 'GROGGY' }, atlasJson);
    assert.deepEqual([groggyHead.x, groggyHead.y], couchPlacement.head);
    // Fallback matches too.
    assert.deepEqual(getGusHeadAnchor({ mood: 'DROWSY' }, DEFAULT_ATLAS), head);
  });
});

describe('room: familyIdleFrame (ambient family idle animation)', () => {
  const NAMES = Object.keys(FAMILY_IDLE);

  it('is configured for exactly the three family members with distinct periods and phases', () => {
    assert.deepEqual([...NAMES].sort(), ['aunt_lisa', 'cousin_ray', 'grandma_june']);
    const periods = new Set(NAMES.map((n) => FAMILY_IDLE[n].periodMs));
    const phases = new Set(NAMES.map((n) => FAMILY_IDLE[n].phaseMs));
    assert.equal(periods.size, 3, 'each character uses its own period');
    assert.equal(phases.size, 3, 'each character uses its own phase offset');
  });

  it('always stays within each character\'s frame range and is deterministic', () => {
    for (const name of NAMES) {
      const cfg = FAMILY_IDLE[name];
      const inRange = new Set(cfg.frames);
      for (let nowMs = 0; nowMs <= 3 * cfg.periodMs; nowMs += 137) {
        const f = familyIdleFrame(name, nowMs);
        assert.ok(inRange.has(f), `${name}: frame ${f} outside ${cfg.frames.join(',')}`);
        // deterministic: same input, same output
        assert.equal(familyIdleFrame(name, nowMs), f);
      }
    }
  });

  it('holds the base frame most of the time and gestures briefly', () => {
    for (const name of NAMES) {
      const cfg = FAMILY_IDLE[name];
      let base = 0;
      let gesture = 0;
      const STEP = 50;
      for (let nowMs = 0; nowMs < 10 * cfg.periodMs; nowMs += STEP) {
        if (familyIdleFrame(name, nowMs) === cfg.base) base += 1;
        else gesture += 1;
      }
      assert.ok(base > 0, `${name} holds its base frame sometimes`);
      assert.ok(gesture > 0, `${name} plays a gesture sometimes`);
      assert.ok(base > gesture * 2, `${name} holds base most of the time (base=${base}, gesture=${gesture})`);
    }
  });

  it('freezes everyone on base frames under reduced motion', () => {
    for (const name of NAMES) {
      const cfg = FAMILY_IDLE[name];
      for (let nowMs = 0; nowMs < 3 * cfg.periodMs; nowMs += 311) {
        assert.equal(familyIdleFrame(name, nowMs, { reducedMotion: true }), cfg.base);
      }
    }
  });

  it('never has the three characters animating in lock-step', () => {
    const STEP = 25;
    const WINDOW = 7 * 6 * 5 * 1000; // covers all periods (7, 9, 11 s)
    const gestureTimes = new Map(NAMES.map((n) => [n, new Set()]));
    for (let nowMs = 0; nowMs <= WINDOW; nowMs += STEP) {
      for (const name of NAMES) {
        if (familyIdleFrame(name, nowMs) !== FAMILY_IDLE[name].base) {
          gestureTimes.get(name).add(nowMs);
        }
      }
    }
    for (const name of NAMES) {
      assert.ok(gestureTimes.get(name).size > 0, `${name} gestures within the window`);
    }
    // Pairwise: the gesture windows are not identical.
    for (const a of NAMES) {
      for (const b of NAMES) {
        if (a === b) continue;
        const setA = gestureTimes.get(a);
        const setB = gestureTimes.get(b);
        const same = [...setA].every((t) => setB.has(t)) && setA.size === setB.size;
        assert.equal(same, false, `${a} and ${b} gesture windows differ`);
      }
    }
    // All three gesturing at the exact same sample must be rare (never in lock-step).
    let allThree = 0;
    for (let nowMs = 0; nowMs <= WINDOW; nowMs += STEP) {
      const all = NAMES.every((n) => gestureTimes.get(n).has(nowMs));
      if (all) allThree += 1;
    }
    assert.equal(allThree, 0, 'no moment where all three characters gesture together');
  });
});

describe('room: DEFAULT_ATLAS matches atlas.json (new sheets & placements)', () => {
  const atlasJson = JSON.parse(readFileSync(new URL('../assets/sprites/atlas.json', import.meta.url), 'utf8'));

  it('includes the new sheets with cols/rows/frame_size/anchor mirroring atlas.json', () => {
    for (const key of ['gus_rear', 'family_seated', 'family_standing']) {
      const fb = DEFAULT_ATLAS.sheets[key];
      const live = atlasJson.sheets[key];
      assert.ok(fb, `DEFAULT_ATLAS.sheets.${key} exists`);
      assert.equal(fb.file, live.file);
      assert.equal(fb.cols, live.cols);
      assert.equal(fb.rows, live.rows);
      assert.deepEqual(fb.frame_size, live.frame_size);
      // Frame anchors in atlas.json frames all match the sheet anchor (bottom-centre),
      // and the DEFAULT_ATLAS fallback anchor matches them too.
      const [fw, fh] = live.frame_size;
      const sheetAnchor = [Math.floor(fw / 2), fh - 3];
      assert.deepEqual(fb.anchor, sheetAnchor, `DEFAULT_ATLAS.${key}.anchor matches live frames`);
      for (const fr of live.frames) {
        assert.deepEqual(fr.anchor, sheetAnchor);
      }
    }
  });

  it('includes the new placements (gus_couch hotspot/head + family) mirroring atlas.json', () => {
    const fbP = DEFAULT_ATLAS.room.placements;
    const liveP = atlasJson.room.placements;
    for (const key of ['gus_couch', 'aunt_lisa', 'grandma_june', 'cousin_ray', 'television']) {
      assert.ok(fbP[key], `DEFAULT_ATLAS.placements.${key} exists`);
      assert.equal(fbP[key].x, liveP[key].x, `${key}.x`);
      assert.equal(fbP[key].y, liveP[key].y, `${key}.y`);
      assert.equal(fbP[key].scale, liveP[key].scale, `${key}.scale`);
      if (liveP[key].flip) assert.equal(fbP[key].flip, true, `${key}.flip`);
    }
    assert.deepEqual(fbP.gus_couch.hotspot, liveP.gus_couch.hotspot);
    assert.deepEqual(fbP.gus_couch.head, liveP.gus_couch.head);
    assert.equal(fbP.gus_couch.sheet, liveP.gus_couch.sheet);
    assert.equal(fbP.television.screen, true, 'television placement flagged as screen');
    assert.equal(fbP.television.shear_y, undefined, 'shear hack retired from fallback');
    assert.equal(liveP.television.shear_y, undefined, 'shear hack retired from atlas');
  });

  it('includes foreground cut-outs, tv_screen and fire_clip mirroring atlas.json', () => {
    assert.deepEqual(DEFAULT_ATLAS.room.foreground, atlasJson.room.foreground);
    assert.deepEqual(DEFAULT_ATLAS.room.tv_screen.clip, atlasJson.room.tv_screen.clip);
    assert.deepEqual(DEFAULT_ATLAS.room.tv_screen.quad, atlasJson.room.tv_screen.quad);
    assert.deepEqual(DEFAULT_ATLAS.room.tv_screen.source_inner, atlasJson.room.tv_screen.source_inner);
    assert.deepEqual(DEFAULT_ATLAS.room.fire_clip, atlasJson.room.fire_clip);
  });
});

describe('room: computeTvScreenTransform (source_inner -> parallelogram mapping)', () => {
  const atlasJson = JSON.parse(readFileSync(new URL('../assets/sprites/atlas.json', import.meta.url), 'utf8'));

  it('maps source_inner corners exactly onto tl, tr and bl', () => {
    const { quad, source_inner } = atlasJson.room.tv_screen;
    const m = computeTvScreenTransform(quad, source_inner);
    assert.ok(m);
    const [ix, iy, w, h] = source_inner;
    assert.deepEqual(m.source, [ix, iy, w, h]);
    const map = (x, y) => [m.a * x + m.c * y + m.e, m.b * x + m.d * y + m.f];
    // top-left source corner -> quad tl
    assert.deepEqual(map(0, 0), quad.tl);
    // top-right source corner -> quad tr
    assert.deepEqual(map(w, 0), quad.tr);
    // bottom-left source corner -> quad bl
    assert.deepEqual(map(0, h), quad.bl);
    // Sanity on the coefficients per the spec formula.
    assert.equal(m.a, (quad.tr[0] - quad.tl[0]) / w);
    assert.equal(m.b, (quad.tr[1] - quad.tl[1]) / w);
    assert.equal(m.c, (quad.bl[0] - quad.tl[0]) / h);
    assert.equal(m.d, (quad.bl[1] - quad.tl[1]) / h);
    assert.equal(m.e, quad.tl[0]);
    assert.equal(m.f, quad.tl[1]);
  });

  it('returns null for malformed quads or source rects', () => {
    assert.equal(computeTvScreenTransform(null, [0, 0, 10, 10]), null);
    assert.equal(computeTvScreenTransform({ tl: [0, 0], tr: [10, 0] }, [0, 0, 10, 10]), null);
    assert.equal(computeTvScreenTransform({ tl: [0, 0], tr: [10, 0], bl: [0, 10] }, [0, 0, 0, 10]), null);
  });
});

// ---------------------------------------------------------------------------
// M4D seat hotfix: Gus stood beside the table in CONTENT on the live app because the
// browser kept executing the PREVIOUS deploy's cached ES modules (scene/world.js,
// scene/movement.js, room.js). The backend sends Last-Modified + ETag and no
// Cache-Control, and module URLs carried no version, so a reload after a deploy
// revalidated only index.html. These tests pin the versioned module graph.
// ---------------------------------------------------------------------------
import { mkdtempSync, mkdirSync, writeFileSync, cpSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { assetVersionQuery } from '../room.js';
import { computeWebBuild, listWebFiles, readWebBuild, serializeWebBuild } from '../../scripts/web_build.mjs';

const M4D_WEB_DIR = fileURLToPath(new URL('..', import.meta.url));
const M4D_INDEX_HTML = readFileSync(join(M4D_WEB_DIR, 'index.html'), 'utf8');

/** Static + dynamic import specifiers of a module source. */
function m4dImportsOf(source) {
  const out = [];
  const re = /(?:^|\n)\s*(?:import|export)\s[^'";]*?from\s*['"]([^'"]+)['"]|(?:^|\n)\s*import\s*['"]([^'"]+)['"]|import\(\s*['"]([^'"]+)['"]\s*\)/g;
  for (let m = re.exec(source); m; m = re.exec(source)) out.push(m[1] || m[2] || m[3]);
  return out;
}

/** Every module reachable from `entry` (paths relative to web/). */
function m4dModuleGraph(entry) {
  const seen = new Set();
  const queue = [entry];
  while (queue.length) {
    const rel = queue.pop();
    if (seen.has(rel)) continue;
    seen.add(rel);
    const base = new URL(rel, 'http://gus.test/');
    for (const spec of m4dImportsOf(readFileSync(join(M4D_WEB_DIR, rel), 'utf8'))) {
      queue.push(new URL(spec, base).pathname.slice(1));
    }
  }
  return [...seen].sort();
}

/**
 * Run the inline loader of index.html against a minimal fake DOM. `builds` is the
 * sequence of build.json answers (null = the request fails). Returns what the page
 * would load, in order.
 */
async function m4dBoot(builds) {
  const boot = /<script id="gus-boot">([\s\S]*?)<\/script>/.exec(M4D_INDEX_HTML);
  assert.ok(boot, 'index.html must contain the inline <script id="gus-boot"> loader');
  const appended = []; // script / link elements in insertion order
  const fetches = [];
  const listeners = {};
  let reloads = 0;
  const makeEl = (tag) => ({ tag, parentNode: null, getAttribute(n) { return this[n]; } });
  const parent = {
    insertBefore(el) { el.parentNode = parent; appended.push(el); queueMicrotask(() => el.onload && el.onload()); },
    removeChild(el) { el.parentNode = null; el.removed = true; },
  };
  const links = [...M4D_INDEX_HTML.matchAll(/<link rel="stylesheet" href="([^"]+)"/g)].map((m) => ({
    ...makeEl('link'), href: m[1], parentNode: parent,
  }));
  const document = {
    hidden: false,
    head: { appendChild: (el) => appended.push(el) },
    body: { appendChild: (el) => appended.push(el) },
    createElement: makeEl,
    querySelectorAll: () => links,
    addEventListener: (type, fn) => { listeners[type] = fn; },
  };
  const fetchFn = async (url, opts) => {
    fetches.push({ url, cache: opts && opts.cache });
    const build = builds.length > 1 ? builds.shift() : builds[0];
    if (build === null) throw new Error('offline');
    return { ok: true, json: async () => JSON.parse(JSON.stringify(build)) };
  };
  const settle = async () => { for (let i = 0; i < 20; i += 1) await new Promise((r) => setImmediate(r)); };
  const timers = [];
  new Function('document', 'fetch', 'location', 'setTimeout', 'clearTimeout', boot[1])(
    document, fetchFn, { reload: () => { reloads += 1; } }, (fn) => { timers.push(fn); return timers.length; }, () => {}
  );
  await settle();
  const scripts = appended.filter((el) => el.tag === 'script');
  const importMap = scripts.find((el) => el.type === 'importmap');
  return {
    fetches,
    links,
    scripts,
    styles: appended.filter((el) => el.tag === 'link').map((el) => el.href),
    imports: importMap ? JSON.parse(importMap.textContent).imports : null,
    entry: scripts.find((el) => el.type === 'module'),
    reloads: () => reloads,
    async show() { document.hidden = false; listeners.visibilitychange(); await settle(); },
  };
}

/** The URLs one page load requests for its module graph, as the browser resolves them. */
function m4dModuleUrls(page) {
  const resolve = (rel) => (page.imports && page.imports[`./${rel}`] ? page.imports[`./${rel}`].slice(2) : rel);
  return m4dModuleGraph('main.js').map(resolve);
}

describe('M4D: a deploy can never run stale cached modules (versioned module graph)', () => {
  it('web/build.json is stamped for the current web/ contents', () => {
    const expected = computeWebBuild();
    assert.equal(
      serializeWebBuild(readWebBuild() || {}),
      serializeWebBuild(expected),
      'web/build.json is stale. Run: node scripts/web_build.mjs (after ANY change under web/)'
    );
    assert.match(expected.id, /^[0-9a-f]{16}$/);
  });

  it('the manifest lists every module reachable from main.js, and nothing from tests or source art', () => {
    const build = readWebBuild();
    const graph = m4dModuleGraph('main.js');
    assert.ok(graph.includes('scene/world.js') && graph.includes('scene/movement.js') && graph.includes('room.js'));
    for (const mod of graph) assert.ok(build.modules.includes(mod), `${mod} is missing from web/build.json`);
    for (const f of listWebFiles()) assert.ok(!/^(tests|assets\/source)\//.test(f) && f !== 'build.json', f);
    assert.ok(listWebFiles().includes('assets/sprites/atlas.json'), 'sprite art is part of the build id');
  });

  it('the build id changes whenever a module or a sprite changes (and only then)', () => {
    const dir = mkdtempSync(join(tmpdir(), 'gus-build-'));
    try {
      for (const f of ['index.html', 'main.js', 'scene/world.js', 'assets/sprites/atlas.json']) {
        mkdirSync(join(dir, f, '..'), { recursive: true });
        cpSync(join(M4D_WEB_DIR, f), join(dir, f));
      }
      const a = computeWebBuild(dir);
      assert.deepEqual(computeWebBuild(dir), a, 'deterministic');
      mkdirSync(join(dir, 'tests'));
      writeFileSync(join(dir, 'tests', 'x.test.mjs'), '// not shipped');
      writeFileSync(join(dir, 'build.json'), serializeWebBuild(a));
      assert.deepEqual(computeWebBuild(dir), a, 'tests and the manifest itself are not hashed');
      // the 76fe1d6 change: Gus's waypoint moved from [846, 552] to the cushion chair
      const world = readFileSync(join(dir, 'scene/world.js'), 'utf8');
      writeFileSync(join(dir, 'scene/world.js'), world.replace('gus_dining: [822, 622]', 'gus_dining: [846, 552]'));
      const b = computeWebBuild(dir);
      assert.notEqual(b.id, a.id);
      writeFileSync(join(dir, 'assets/sprites/atlas.json'), '{}');
      assert.notEqual(computeWebBuild(dir).id, b.id);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it('index.html has no unversioned module entry: the loader reads build.json uncached first', async () => {
    assert.doesNotMatch(M4D_INDEX_HTML, /<script[^>]*type="module"/, 'a static module script would bypass the import map');
    const page = await m4dBoot([readWebBuild()]);
    assert.deepEqual(page.fetches, [{ url: 'build.json', cache: 'no-store' }]);
  });

  it('every module of the graph is requested as <module>?v=<build id>, import map first', async () => {
    const build = readWebBuild();
    const page = await m4dBoot([build]);
    assert.equal(page.scripts[0].type, 'importmap', 'the import map must exist before the entry module is requested');
    assert.equal(page.entry.src, `main.js?v=${build.id}`);
    assert.equal(page.scripts.length, 2);
    for (const url of m4dModuleUrls(page)) assert.ok(url.endsWith(`?v=${build.id}`), `${url} is not versioned`);
    for (const mod of build.modules) assert.equal(page.imports[`./${mod}`], `./${mod}?v=${build.id}`);
    // stylesheets move to versioned URLs too, and the unversioned ones are dropped
    assert.deepEqual(page.styles.sort(), ['dialogue/dialogue.css', 'panels/panels.css', 'scene/scene.css', 'styles/base.css'].map((h) => `${h}?v=${build.id}`));
    assert.ok(page.links.every((l) => l.removed));
  });

  it('REGRESSION: after a deploy no module URL of the previous deploy is reused (stale cache cannot be hit)', async () => {
    // The browser's HTTP cache is keyed by URL. Deploy 1 leaves every module it loaded
    // in the cache (heuristically fresh, no Cache-Control). Deploy 2 changes world.js.
    const deploy1 = readWebBuild();
    const deploy2 = { ...deploy1, id: 'feedfacefeedface' };
    const cachedByDeploy1 = new Set(m4dModuleUrls(await m4dBoot([deploy1])));
    const requestedByDeploy2 = m4dModuleUrls(await m4dBoot([deploy2]));
    assert.ok(requestedByDeploy2.length >= 20);
    const servedFromStaleCache = requestedByDeploy2.filter((url) => cachedByDeploy1.has(url));
    assert.deepEqual(servedFromStaleCache, [], 'modules of the new deploy must not share URLs with the old one');
  });

  it('sprites and atlas.json follow the build id of room.js', () => {
    assert.equal(assetVersionQuery('http://gus.test/room.js?v=abc123'), '?v=abc123');
    assert.equal(assetVersionQuery('http://gus.test/room.js'), '');
    assert.equal(assetVersionQuery('file:///repo/web/room.js'), '');
    assert.equal(assetVersionQuery('not a url'), '');
    assert.equal(assetVersionQuery(), '', 'tests import room.js unversioned');
    const src = readFileSync(join(M4D_WEB_DIR, 'room.js'), 'utf8');
    // M6 hotfix: images go through the retrying loader, still under the versioned URL.
    assert.match(src, /loader\.load\(key, `\$\{spritesBaseUrl\}\/\$\{filename\}\$\{assetQuery\}`\)/);
    assert.match(src, /fetch\(`\$\{spritesBaseUrl\}\/atlas\.json\$\{assetQuery\}`/);
  });

  it('without build.json (request fails) the app still boots, unversioned', async () => {
    const page = await m4dBoot([null]);
    assert.equal(page.imports, null);
    assert.equal(page.entry.src, 'main.js');
    assert.deepEqual(page.styles, []);
  });

  it('a malformed build.json is ignored instead of producing broken URLs', async () => {
    for (const bad of [{ id: 'a b"c', modules: [] }, { id: 'ok' }, { modules: ['main.js'] }, []]) {
      const page = await m4dBoot([bad]);
      assert.equal(page.entry.src, 'main.js');
      assert.equal(page.imports, null);
    }
  });

  it('a tab left open across a deploy reloads when it is shown again, and only then', async () => {
    const build = readWebBuild();
    const page = await m4dBoot([build, build, { ...build, id: 'feedfacefeedface' }]);
    await page.show(); // same build: nothing happens
    assert.equal(page.reloads(), 0);
    await page.show(); // a new deploy landed while the tab was in the background
    assert.equal(page.reloads(), 1);
    assert.ok(page.fetches.every((f) => f.url === 'build.json' && f.cache === 'no-store'));
  });
});
