// web/tests/movement.test.mjs
// M4C movement state machines: mood -> target, re-targeting without teleports, rewind
// pause, reduced motion, Ray's seeded schedule, segment reservation, live hotspot.

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  createMovement,
  moodTarget,
  moodDines,
  mulberry32,
  walkFrame,
  walkBob,
  gusHotspotFromSnapshot,
  gusHeadFromSnapshot,
  GUS_SPEED,
  RAY_SPEED,
  GUS_STRIDE,
  RAY_SCHEDULE,
  MAX_STEP_MS,
  GUS_SIT_MS,
  GUS_SIT_SWITCH,
  DINE_MOODS,
  SEATED_HOTSPOT,
  SEATED_HEAD,
} from '../scene/movement.js';
import {
  WAYPOINTS,
  SEATS,
  OBSTACLES,
  OCCLUDERS,
  OCCLUDER_DEPTH,
  buildDrawOrder,
  segmentKey,
  pointInPolygon,
} from '../scene/world.js';
import {
  selectGusTableAnimation,
  selectGusDineAnimation,
  GUS_DINE_REWIND_POSE,
  GUS_DINE_SHEET,
  gusDineBreathe,
  resolvePoseFrames,
  seatPointForFrame,
  DEFAULT_POSES,
  LEGACY_SEAT_POINTS,
  RAY_EAT_SEQUENCE,
  DEFAULT_ATLAS,
} from '../room.js';
import { MOODS } from '../state_view.js';

const STEP = 16;

/** Run the simulation with a fake clock; returns every snapshot. */
function run(m, clock, ms, opts = {}, onStep = null) {
  const snaps = [];
  const end = clock.t + ms;
  while (clock.t < end) {
    clock.t += STEP;
    const s = m.update(clock.t, opts);
    snaps.push(s);
    if (onStep) onStep(s);
  }
  return snaps;
}

function runUntil(m, clock, predicate, maxMs = 120000, opts = {}) {
  const snaps = [];
  const end = clock.t + maxMs;
  while (clock.t < end) {
    clock.t += STEP;
    const s = m.update(clock.t, opts);
    snaps.push(s);
    if (predicate(s)) return snaps;
  }
  assert.fail('condition not reached in time');
  return snaps;
}

const maxStepPx = (speed) => (speed * STEP) / 1000 + 1e-6;

function assertNoTeleport(snaps, who, limitPx) {
  for (let i = 1; i < snaps.length; i += 1) {
    const a = snaps[i - 1][who];
    const b = snaps[i][who];
    const d = Math.hypot(b.x - a.x, b.y - a.y);
    assert.ok(d <= limitPx, `${who} moved ${d.toFixed(2)} px in one frame (limit ${limitPx})`);
  }
}

describe('movement: mood -> target', () => {
  it('sends only DROWSY to the sofa; every other mood belongs at the table', () => {
    for (const mood of MOODS) assert.equal(moodTarget(mood), mood === 'DROWSY' ? 'sofa' : 'table');
  });

  it('places Gus without a walk on the very first mood', () => {
    const asleep = createMovement({ seed: 1 });
    asleep.setMood('DROWSY');
    assert.equal(asleep.getSnapshot().gus.phase, 'sleep');
    assert.equal(asleep.getSnapshot().gus.pose, 'lying');
    assert.deepEqual([asleep.getSnapshot().gus.x, asleep.getSnapshot().gus.y], SEATS.sofa.point);

    const awake = createMovement({ seed: 1 });
    awake.setMood('HEATED');
    assert.equal(awake.getSnapshot().gus.phase, 'table');
    assert.deepEqual([awake.getSnapshot().gus.x, awake.getSnapshot().gus.y], WAYPOINTS.gus_dining);
  });

  it('DROWSY: walks from the table to the sofa, lies down, then sleeps lying (never upright)', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 3, now: 0 });
    m.setMood('HEATED'); // standing beside his chair (the seated case is tested below)
    run(m, clock, 200);
    m.setMood('DROWSY');
    const snaps = runUntil(m, clock, (s) => s.gus.phase === 'sleep');
    const phases = [...new Set(snaps.map((s) => s.gus.phase))];
    assert.deepEqual(phases, ['walk', 'lie_down', 'sleep']);
    const last = snaps.at(-1).gus;
    assert.equal(last.pose, 'lying');
    assert.equal(last.seat, 'sofa');
    assert.equal(last.placement, 'gus_couch');
    assert.deepEqual([last.x, last.y], SEATS.sofa.point);
    assertNoTeleport(snaps, 'gus', 6);
    // the walk itself moves at constant speed
    const walking = snaps.filter((s) => s.gus.phase === 'walk');
    for (let i = 1; i < walking.length - 1; i += 1) {
      const d = Math.hypot(walking[i].gus.x - walking[i - 1].gus.x, walking[i].gus.y - walking[i - 1].gus.y);
      assert.ok(d <= maxStepPx(GUS_SPEED));
    }
  });

  it('GROGGY: waking -> sit up -> stand -> walk back to the table, and only then sits down', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 3, now: 0 });
    m.setMood('DROWSY');
    run(m, clock, 500);
    m.setMood('GROGGY');
    const snaps = runUntil(m, clock, (s) => s.gus.phase === 'seated');
    assert.deepEqual(
      [...new Set(snaps.map((s) => s.gus.phase))],
      ['waking', 'get_up', 'walk', 'table', 'sit_down', 'seated']
    );
    const poses = [...new Set(snaps.map((s) => s.gus.pose))];
    assert.deepEqual(poses, ['waking', 'lying', 'sit_up', 'stand', 'walk', 'mood', 'sit_turn', 'dine']);
    // not before the waking transition has finished: no seated pose, no chair, until he
    // stands at the table waypoint
    const firstSit = snaps.findIndex((s) => s.gus.phase === 'sit_down');
    for (const s of snaps.slice(0, firstSit)) {
      assert.equal(s.gus.dineT, 0);
      assert.ok(s.gus.pose !== 'dine' && s.gus.pose !== 'sit_turn', `${s.gus.phase} is not seated`);
      assert.notEqual(s.gus.occluder, SEATS.gus_table.occluder);
    }
    const arrived = snaps[firstSit - 1].gus;
    assert.equal(arrived.phase, 'table');
    assert.equal(arrived.at, 'gus_dining');
    assert.deepEqual([arrived.x, arrived.y], WAYPOINTS.gus_dining, 'he reached the table before sitting');
    const end = snaps.at(-1).gus;
    assert.deepEqual([end.x, end.y], SEATS.gus_table.point);
    assert.equal(end.placement, 'gus_table');
    assert.equal(end.mood, 'GROGGY');
    assert.equal(end.pose, 'dine');
    assertNoTeleport(snaps, 'gus', 6);
    // and he stays seated for as long as GROGGY lasts
    assert.ok(run(m, clock, 5000).every((s) => s.gus.phase === 'seated'));
  });

  it('keeps the table moods at the table: CONTENT/STUFFED/GROGGY seated, HEATED/SHOOK standing', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 5, now: 0 });
    for (const mood of ['CONTENT', 'STUFFED', 'HEATED', 'GROGGY', 'SHOOK']) {
      m.setMood(mood);
      const snaps = run(m, clock, 2600);
      const g = snaps.at(-1).gus;
      if (moodDines(mood)) {
        assert.equal(g.phase, 'seated');
        assert.equal(g.pose, 'dine');
        assert.deepEqual([g.x, g.y], SEATS.gus_table.point);
        assert.equal(selectGusDineAnimation(mood).sheet, 'gus_rear');
      } else {
        assert.equal(g.phase, 'table');
        assert.equal(g.pose, 'mood');
        assert.deepEqual([g.x, g.y], WAYPOINTS.gus_dining);
        assert.equal(selectGusTableAnimation(mood).sheet, 'gus_standing');
      }
    }
    assert.deepEqual(selectGusTableAnimation('HEATED').frames, [8, 9, 10, 11]);
    assert.deepEqual(selectGusTableAnimation('SHOOK').frames, [20, 21, 16, 17, 18, 22, 23]);
    // the instant he arrives GROGGY (before he sits) is a standing yawn, never a couch frame
    assert.equal(selectGusTableAnimation('GROGGY').sheet, 'gus_standing');
    assert.deepEqual(selectGusTableAnimation('GROGGY').frames, [12, 13, 14, 15]);
  });
});

describe('movement: re-targeting never teleports', () => {
  it('turns around mid-path when the mood changes, from the current position', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 7, now: 0 });
    m.setMood('HEATED');
    m.setMood('DROWSY');
    const out = run(m, clock, 900);
    const mid = out.at(-1).gus;
    assert.equal(mid.phase, 'walk');
    assert.equal(mid.at, null, 'he is between two waypoints');
    m.setMood('HEATED');
    const back = runUntil(m, clock, (s) => s.gus.phase === 'table');
    assertNoTeleport([out.at(-1), ...back], 'gus', maxStepPx(GUS_SPEED));
    assert.deepEqual([back.at(-1).gus.x, back.at(-1).gus.y], WAYPOINTS.gus_dining);
    // turning around is shorter than finishing the walk to the sofa first
    assert.ok(back.length * STEP < 2500, 'he turned around instead of walking to the sofa first');
  });

  it('survives rapid mood flips in every phase without a jump', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 11, now: 0 });
    m.setMood('CONTENT');
    const all = [];
    const moods = ['DROWSY', 'GROGGY', 'DROWSY', 'SHOOK', 'DROWSY', 'CONTENT', 'DROWSY', 'STUFFED'];
    const holds = [700, 300, 2600, 400, 4200, 900, 5200, 2100, 6000];
    moods.forEach((mood, i) => {
      m.setMood(mood);
      all.push(...run(m, clock, holds[i]));
    });
    all.push(...runUntil(m, clock, (s) => s.gus.phase === 'seated')); // STUFFED: seated
    assertNoTeleport(all, 'gus', 6);
    assertNoTeleport(all, 'ray', maxStepPx(RAY_SPEED));
  });

  it('caps a long frame gap (hidden tab) instead of jumping across the room', () => {
    const m = createMovement({ seed: 2, now: 0 });
    m.setMood('HEATED'); // standing start: this test is about walking
    m.setMood('DROWSY');
    const a = m.update(16).gus;
    const b = m.update(60016).gus; // one minute later in a single frame
    assert.ok(Math.hypot(b.x - a.x, b.y - a.y) <= (GUS_SPEED * MAX_STEP_MS * 4) / 1000 + 1e-6);
    assert.equal(b.phase, 'walk');
  });

  it('flips facing only when a segment starts or he turns around', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 4, now: 0 });
    m.setMood('HEATED'); // standing start: this test is about walking
    m.setMood('DROWSY');
    const snaps = runUntil(m, clock, (s) => s.gus.phase === 'lie_down');
    let flips = 0;
    for (let i = 1; i < snaps.length; i += 1) {
      const a = snaps[i - 1].gus;
      const b = snaps[i].gus;
      if (a.facingLeft !== b.facingLeft) {
        flips += 1;
        assert.notEqual(a.segment, b.segment, 'facing changed inside a segment');
      }
    }
    assert.ok(flips <= 2);
    assert.equal(snaps.at(-2).gus.facingLeft, false, 'walking toward the sofa faces right');
  });
});

describe('movement: rewind has priority', () => {
  it('pauses Gus and Ray for as long as the VHS rewind is active', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 9, now: 0 });
    m.setMood('HEATED'); // standing start: this test is about walking
    m.setMood('DROWSY');
    m.triggerRayTrip();
    const before = run(m, clock, 800).at(-1);
    assert.equal(before.gus.phase, 'walk');
    assert.equal(before.ray.phase, 'to_chair');
    const frozen = run(m, clock, 1800, { rewinding: true });
    for (const s of frozen) {
      assert.equal(s.paused, true);
      assert.deepEqual([s.gus.x, s.gus.y], [before.gus.x, before.gus.y]);
      assert.deepEqual([s.ray.x, s.ray.y], [before.ray.x, before.ray.y]);
      assert.equal(s.simMs, before.simMs);
    }
    const after = run(m, clock, 160);
    assert.equal(after.at(-1).paused, false);
    assertNoTeleport([before, ...after], 'gus', maxStepPx(GUS_SPEED));
    assert.ok(after.at(-1).gus.dist > before.gus.dist, 'movement resumes after the rewind');
  });
});

describe('movement: reduced motion', () => {
  it('jumps Gus straight to the destination with no walking frames', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 6, now: 0 });
    m.setMood('CONTENT');
    m.setMood('DROWSY');
    const s1 = run(m, clock, 48, { reducedMotion: true });
    assert.equal(s1[0].gus.phase, 'sleep');
    assert.deepEqual([s1[0].gus.x, s1[0].gus.y], SEATS.sofa.point);
    m.setMood('GROGGY');
    const s2 = run(m, clock, 48, { reducedMotion: true });
    assert.equal(s2[0].gus.phase, 'seated', 'GROGGY appears seated on his chair');
    assert.deepEqual([s2[0].gus.x, s2[0].gus.y], SEATS.gus_table.point);
    m.setMood('HEATED');
    const s3 = run(m, clock, 48, { reducedMotion: true });
    assert.equal(s3[0].gus.phase, 'table');
    assert.deepEqual([s3[0].gus.x, s3[0].gus.y], WAYPOINTS.gus_dining);
    for (const s of [...s1, ...s2, ...s3]) assert.notEqual(s.gus.pose, 'walk');
  });

  it('never shows Ray walking: he appears at the chair, then back at the TV', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 6, now: 0 });
    m.setMood('CONTENT');
    const snaps = runUntil(m, clock, (s) => s.ray.trips >= 1, 120000, { reducedMotion: true });
    const spots = new Set(snaps.map((s) => `${s.ray.x},${s.ray.y}`));
    assert.deepEqual([...spots].sort(), [WAYPOINTS.f2_chair.join(','), WAYPOINTS.ray_tv.join(',')].sort());
    assert.ok(snaps.every((s) => s.ray.pose !== 'walk'));
    assert.ok(snaps.some((s) => s.ray.pose === 'sit'));
  });
});

describe('movement: Cousin Ray schedule', () => {
  function rayTimeline(seed, ms = 150000) {
    const clock = { t: 0 };
    const m = createMovement({ seed, now: 0 });
    m.setMood('CONTENT');
    const events = [];
    let prev = 'idle';
    run(m, clock, ms, {}, (s) => {
      if (s.ray.phase !== prev) {
        events.push([s.ray.phase, s.simMs]);
        prev = s.ray.phase;
      }
    });
    return events;
  }

  it('is deterministic for a seed and differs between seeds', () => {
    assert.deepEqual(rayTimeline(42), rayTimeline(42));
    assert.notDeepEqual(rayTimeline(42), rayTimeline(43));
    const a = mulberry32(5);
    const b = mulberry32(5);
    assert.deepEqual([a(), a(), a()], [b(), b(), b()]);
  });

  it('cycles idle -> walk -> sit -> eat -> stand -> walk back with bounded intervals', () => {
    for (const seed of [1, 2, 3, 99]) {
      const events = rayTimeline(seed);
      const order = ['to_chair', 'sit_down', 'eat', 'stand_up', 'to_tv', 'idle'];
      events.forEach(([phase], i) => assert.equal(phase, order[i % order.length]));
      assert.ok(events.length >= 12, 'at least two full visits in 150 s');
      const first = events[0][1];
      assert.ok(first >= RAY_SCHEDULE.firstMinMs - STEP && first <= RAY_SCHEDULE.firstMaxMs + STEP);
      for (let i = 0; i < events.length - 1; i += 1) {
        const [phase, at] = events[i];
        const dur = events[i + 1][1] - at;
        if (phase === 'eat') {
          assert.ok(dur >= RAY_SCHEDULE.eatMinMs - STEP && dur <= RAY_SCHEDULE.eatMaxMs + STEP, `eat ${dur}`);
        } else if (phase === 'idle') {
          assert.ok(dur >= RAY_SCHEDULE.idleMinMs - STEP && dur <= RAY_SCHEDULE.idleMaxMs + STEP, `idle ${dur}`);
        }
      }
    }
  });

  it('walks to his own chair and back without teleporting, sitting only at the chair', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 8, now: 0 });
    m.setMood('CONTENT');
    m.triggerRayTrip();
    const snaps = runUntil(m, clock, (s) => s.ray.trips >= 1);
    assertNoTeleport(snaps, 'ray', maxStepPx(RAY_SPEED));
    for (const s of snaps) {
      if (s.ray.pose === 'sit') {
        assert.deepEqual([s.ray.x, s.ray.y], WAYPOINTS.f2_chair);
        assert.deepEqual([s.ray.seatX, s.ray.seatY], SEATS.ray_table.point);
        assert.equal(s.ray.seat, 'ray_table');
      }
    }
    assert.deepEqual([snaps.at(-1).ray.x, snaps.at(-1).ray.y], WAYPOINTS.ray_tv);
  });
});

describe('movement: segment reservation', () => {
  it('makes the second character wait at the waypoint until the segment is free', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 12, now: 0 });
    m.setMood('HEATED');
    // Gus is about to walk gus_dining -> rug_hub; pretend Ray already holds that segment.
    const key = segmentKey('gus_dining', 'rug_hub');
    assert.equal(m._reservations.reserve(key, 'ray'), true);
    m.setMood('DROWSY');
    const blocked = run(m, clock, 1500).slice(1); // frame 1 only switches table -> walk
    for (const s of blocked) {
      assert.deepEqual([s.gus.x, s.gus.y], WAYPOINTS.gus_dining, 'Gus waits where he is');
      assert.equal(s.gus.waiting, true);
      assert.equal(s.gus.pose, 'stand');
      assert.equal(s.reservations[key], 'ray');
    }
    m._reservations.release(key, 'ray');
    const moving = run(m, clock, 500);
    assert.equal(moving.at(-1).gus.waiting, false);
    assert.equal(moving.at(-1).reservations[key], 'gus');
    assert.ok(moving.at(-1).gus.dist > 0);
  });

  it('never lets Gus and Ray hold the same segment during a busy session', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 21, now: 0 });
    m.setMood('CONTENT');
    const moods = ['DROWSY', 'GROGGY', 'CONTENT', 'DROWSY', 'HEATED'];
    let i = 0;
    run(m, clock, 120000, {}, (s) => {
      if (s.simMs % 9000 < STEP) m.setMood(moods[(i += 1) % moods.length]);
      if (s.gus.segment && s.ray.segment) assert.notEqual(s.gus.segment, s.ray.segment);
      for (const [seg, owner] of Object.entries(s.reservations)) {
        assert.equal(s[owner].segment, seg, 'a reservation is held only while walking that segment');
      }
    });
  });
});

describe('movement: Gus hotspot and head anchor follow his live position', () => {
  it('tracks him every frame while he walks and when he lies down', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 14, now: 0 });
    m.setMood('HEATED');
    const atTable = m.getGusHotspot();
    assert.equal(atTable.placement, 'gus_table');
    assert.equal(atTable.x, WAYPOINTS.gus_dining[0] - 88);
    m.setMood('DROWSY');
    let prevX = atTable.x;
    const snaps = runUntil(m, clock, (s) => {
      const r = m.getGusHotspot();
      const head = m.getGusHeadAnchor();
      assert.deepEqual(r, gusHotspotFromSnapshot(s.gus));
      assert.deepEqual(head, gusHeadFromSnapshot(s.gus));
      if (s.gus.phase === 'walk') {
        assert.equal(r.x, Math.round(s.gus.x - 88));
        assert.equal(head.x, Math.round(s.gus.x));
        assert.ok(r.x >= prevX, 'the rect moves right with him');
        prevX = r.x;
      }
      assert.ok(r.x >= 0 && r.y >= 0 && r.x + r.w <= 1376 && r.y + r.h <= 768);
      return s.gus.phase === 'sleep';
    });
    const couch = m.getGusHotspot();
    assert.equal(couch.placement, 'gus_couch');
    assert.equal(couch.isSeated, true);
    assert.ok(couch.x > atTable.x + 150, 'the hotspot ended up on the sofa');
    const [cx, cy] = SEATS.sofa.point;
    assert.ok(cx > couch.x && cx < couch.x + couch.w && cy > couch.y && cy < couch.y + couch.h);
    assert.ok(couch.w > couch.h, 'a lying Gus has a wide, low hotspot');
    assert.ok(snaps.length > 100);
  });
});

describe('movement: walk cadence and asset hooks', () => {
  it('ties the walk frame and the fallback bob to distance, not time', () => {
    const frames = [0, 1, 2, 3];
    assert.equal(walkFrame(frames, 0, GUS_STRIDE), 0);
    assert.equal(walkFrame(frames, GUS_STRIDE * 1.5, GUS_STRIDE), 1);
    assert.equal(walkFrame(frames, GUS_STRIDE * 4, GUS_STRIDE), 0);
    assert.equal(walkFrame(frames, 37, GUS_STRIDE), walkFrame(frames, 37, GUS_STRIDE));
    assert.equal(walkBob(0, GUS_STRIDE), 0);
    assert.ok(walkBob(GUS_STRIDE, GUS_STRIDE) < 0);
    assert.ok(Math.abs(walkBob(GUS_STRIDE, GUS_STRIDE)) <= 3);
  });

  it('reads pose frames from the atlas and falls back to the contract ranges', () => {
    assert.deepEqual(resolvePoseFrames(DEFAULT_ATLAS, 'gus_sleep', 'lying'), [0, 1, 2, 3]);
    assert.deepEqual(resolvePoseFrames(DEFAULT_ATLAS, 'gus_sleep', 'waking'), [4, 5]);
    assert.deepEqual(resolvePoseFrames(DEFAULT_ATLAS, 'gus_sleep', 'sit_up'), [6, 7]);
    assert.deepEqual(resolvePoseFrames(DEFAULT_ATLAS, 'gus_walk', 'walk_back'), [4, 5, 6, 7]);
    assert.deepEqual(resolvePoseFrames(DEFAULT_ATLAS, 'ray_walk', 'walk_front'), [0, 1, 2]);
    assert.deepEqual(resolvePoseFrames(DEFAULT_ATLAS, 'family_seated', 'ray_eat'), [6, 7, 8, 9, 10, 11]);
    const atlas = { sheets: { gus_walk: { poses: { walk_front: [2, 3], walk_back: { start: 8, end: 10 } } } } };
    assert.deepEqual(resolvePoseFrames(atlas, 'gus_walk', 'walk_front'), [2, 3]);
    assert.deepEqual(resolvePoseFrames(atlas, 'gus_walk', 'walk_back'), [8, 9, 10]);
    assert.ok(RAY_EAT_SEQUENCE.every((i) => i >= 0 && i < DEFAULT_POSES.family_seated.ray_eat.length));
  });

  it('seats a frame by frame.seat when present, else by the legacy hip point', () => {
    assert.deepEqual(seatPointForFrame({ seat: [58, 101] }, 'lisa'), { point: [58, 101], legacy: false });
    assert.deepEqual(seatPointForFrame({ rect: [0, 0, 120, 150] }, 'lisa'), {
      point: LEGACY_SEAT_POINTS.lisa,
      legacy: true,
    });
    assert.equal(seatPointForFrame(null, 'ray_table').legacy, true);
  });
});

describe('movement: Gus sits on his dining chair (CONTENT / STUFFED / GROGGY)', () => {
  it('assigns him the vacant cushion chair at the foreground-right end of the table', () => {
    const seat = SEATS.gus_table;
    assert.equal(seat.kind, 'sit');
    assert.equal(seat.chair, 'chair_e2');
    assert.ok(pointInPolygon(seat.point, OBSTACLES.chair_e2), 'hip point is on that chair');
    for (const [key, s] of Object.entries(SEATS)) {
      if (key !== 'gus_table') assert.notEqual(s.chair, 'chair_e2', `${key} does not share his chair`);
    }
    assert.deepEqual(DINE_MOODS, ['CONTENT', 'STUFFED', 'GROGGY']);
    assert.ok(!moodDines('HEATED') && !moodDines('SHOOK') && !moodDines('DROWSY'));
  });

  it('anchors his hip on the real cushion of that chair (measured on room.png)', () => {
    const seat = SEATS.gus_table;
    // cushion top surface of the foreground-right chair, room px: left corner, far
    // corner (behind the front post), right corner (behind the back post), near corner
    const CUSHION = [[686, 630], [752, 598], [812, 637], [746, 667]];
    assert.ok(pointInPolygon(seat.point, CUSHION), 'the hip rests on the cushion, not beside the chair');
    // toward the backrest (camera-side right edge), not out on the cushion's left corner
    assert.ok(seat.point[0] >= 745 && seat.point[0] <= 790);
    assert.ok(seat.point[1] >= 615 && seat.point[1] <= 650);
    assert.ok(seat.depthY > WAYPOINTS.gus_dining[1], 'drawn in front of where he stands beside it');
    // the hip of every seated pose is a pixel of its frame, and the feet rows are dropped
    for (const spec of Object.values(seat.frames)) {
      assert.ok(spec.hip[0] > 0 && spec.hip[0] < 120 && spec.hip[1] > 0 && spec.hip[1] < 140);
      assert.ok(spec.clipY[0] === 0 && spec.clipY[1] > spec.hip[1] && spec.clipY[1] < 136);
    }
    assert.deepEqual(seat.hip, seat.frames.sit.hip);
  });

  it('shows him from behind, facing the table: rear-view frames only, never his face', () => {
    const seat = SEATS.gus_table;
    assert.equal(seat.view, 'back');
    assert.equal(seat.sheet, 'gus_rear');
    assert.equal(GUS_DINE_SHEET, 'gus_rear');
    // gus_rear's rear views are frames 0, 3 and 11; 1, 2 and 4..10 show his face
    const REAR = [0, 3, 11];
    for (const spec of Object.values(seat.frames)) assert.ok(REAR.includes(spec.frame));
    // frame 0 is drawn as it is (he faces up-left = the table end); the arms-up frame
    // faces up-right in the art, so it is mirrored
    assert.deepEqual([seat.frames.sit.frame, seat.frames.sit.flip], [0, false]);
    assert.deepEqual([seat.frames.stretch.frame, seat.frames.stretch.flip], [11, true]);
    assert.equal(seat.flip, false);
    for (const mood of DINE_MOODS) {
      const a = selectGusDineAnimation(mood);
      assert.equal(a.sheet, 'gus_rear');
      assert.equal(a.view, 'back');
      assert.equal(a.isSeated, true);
      assert.equal(a.placement, 'gus_table');
      for (const key of a.frames) assert.ok(seat.frames[key], `${mood}: ${key} is a rear pose`);
      assert.equal(a.frames[0], 'sit', 'the frozen / reduced-motion pose is the plain back view');
    }
    assert.ok(selectGusDineAnimation('GROGGY').frames.includes('stretch'), 'GROGGY stretches in his chair');
    assert.deepEqual(selectGusDineAnimation('CONTENT').frames, ['sit']);
    assert.ok(selectGusDineAnimation('STUFFED').breatheMs > selectGusDineAnimation('CONTENT').breatheMs);
    // rewind: startled in the chair, still a rear pose
    assert.ok(seat.frames[GUS_DINE_REWIND_POSE]);
    assert.ok(REAR.includes(seat.frames[GUS_DINE_REWIND_POSE].frame));
    // breathing never drops him below the cushion
    for (let t = 0; t < 12000; t += 37) {
      const dy = gusDineBreathe(selectGusDineAnimation('STUFFED'), t);
      assert.ok(dy <= 0 && dy >= -2);
    }
    assert.ok(GUS_SIT_SWITCH > 0 && GUS_SIT_SWITCH < 1);
  });

  it('puts the whole backrest in front of him and nothing over his head', () => {
    const seat = SEATS.gus_table;
    assert.equal(seat.occluder, 'chair_e2_back');
    assert.deepEqual(seat.occluders, ['chair_e2_back', 'chair_e2_slat1', 'chair_e2_slat2', 'chair_e2_slat3', 'chair_e2_rail']);
    for (const key of seat.occluders) assert.ok(Array.isArray(OCCLUDERS[key]) && OCCLUDERS[key].length >= 4, key);
    const [hx, hy] = seat.point;
    const sc = seat.scale;
    const { hip } = seat.frames.sit;
    const toRoom = ([fx, fy]) => [hx + (fx - hip[0]) * sc, hy + (fy - hip[1]) * sc];
    const covered = (pt) => seat.occluders.some((key) => pointInPolygon(pt, OCCLUDERS[key]));
    // head of the back-view frame: frame px x 50..88, y 23..58 (crown to hairline/neck)
    for (let fx = 50; fx <= 88; fx += 2) {
      for (let fy = 23; fy <= 58; fy += 2) {
        assert.ok(!covered(toRoom([fx, fy])), `head pixel ${fx},${fy} is not covered by the chair`);
      }
    }
    // also with the deepest breath (he rises 2 px) and at the top of the stretch
    assert.ok(!covered([toRoom([88, 58])[0], toRoom([88, 58])[1] - 2]));
    // the backrest crosses his back: the rail at his shoulder blades, each slat over the vest
    assert.ok(pointInPolygon(toRoom([86, 76]), OCCLUDERS.chair_e2_back), 'top rail over his upper back');
    for (const key of ['chair_e2_slat1', 'chair_e2_slat2', 'chair_e2_slat3']) {
      const xs = OCCLUDERS[key].map((p) => p[0]);
      const mid = [(Math.min(...xs) + Math.max(...xs)) / 2, 610];
      assert.ok(pointInPolygon(mid, OCCLUDERS[key]));
      assert.ok(mid[0] > toRoom([30, 0])[0] && mid[0] < toRoom([103, 0])[0], `${key} is in front of his torso`);
    }
    // the gaps between the slats stay open so he shows through them
    for (const gapX of [764, 778.5, 792.3, 804.6]) assert.ok(!covered([gapX, 610]), `gap at x=${gapX} is open`);
    // his arm and side to the left of the front post are never covered
    for (const fx of [32, 44, 56]) assert.ok(!covered(toRoom([fx, 96])));
    // nothing of the chair reaches above the sloped top rail
    for (const key of seat.occluders) for (const [, y] of OCCLUDERS[key]) assert.ok(y >= 520);
  });

  it('never lets the table cover him: the table bands are drawn before Gus at his chair', () => {
    assert.ok(OCCLUDER_DEPTH.table_far < WAYPOINTS.gus_dining[1], 'behind Gus standing beside the chair');
    assert.ok(OCCLUDER_DEPTH.table_far < SEATS.gus_table.depthY, 'behind Gus seated');
    assert.ok(OCCLUDER_DEPTH.table_far > SEATS.ray_table.depthY, 'still in front of Ray on the far-side chair');
    assert.ok(OCCLUDER_DEPTH.table_far > SEATS.lisa.depthY && OCCLUDER_DEPTH.table_left > SEATS.june.depthY);
    for (const key of SEATS.gus_table.occluders) assert.ok(OCCLUDER_DEPTH[key] > SEATS.gus_table.depthY, key);
    for (const key of Object.keys(OCCLUDERS)) assert.ok(Number.isFinite(OCCLUDER_DEPTH[key]), `${key} has a depth`);

    const m = createMovement({ seed: 1, now: 0 });
    for (const mood of ['CONTENT', 'GROGGY', 'HEATED']) {
      const fresh = createMovement({ seed: 1, now: 0 });
      fresh.setMood(mood);
      const s = fresh.getSnapshot();
      const order = buildDrawOrder(['lisa', 'june', 'ray', 'gus'].map((id) => ({ id, depthY: s[id].depthY })));
      const idx = (kind, id) => order.findIndex((o) => o.kind === kind && o.id === id);
      assert.ok(idx('occluder', 'table_far') < idx('character', 'gus'), `${mood}: table_far is under Gus`);
      assert.ok(idx('occluder', 'table_left') < idx('character', 'gus'));
      assert.ok(idx('character', 'lisa') < idx('occluder', 'table_far'), 'Lisa stays behind the table band');
      assert.ok(idx('character', 'june') < idx('occluder', 'table_left'), 'June stays behind the table band');
      assert.ok(idx('character', 'ray') < idx('occluder', 'table_far'), 'Ray stays behind the table band');
      for (const key of SEATS.gus_table.occluders) {
        assert.ok(idx('occluder', key) > idx('character', 'gus'), `${mood}: ${key} is over Gus`);
      }
      assert.equal(order.length, 4 + Object.keys(OCCLUDERS).length);
    }
    // Ray seated at the table is still behind the band that hides his legs
    m.setMood('CONTENT');
    m.triggerRayTrip();
    const clock = { t: 0 };
    const eating = runUntil(m, clock, (s) => s.ray.phase === 'eat').at(-1);
    const order = buildDrawOrder(['lisa', 'june', 'ray', 'gus'].map((id) => ({ id, depthY: eating[id].depthY })));
    assert.ok(
      order.findIndex((o) => o.id === 'ray') < order.findIndex((o) => o.id === 'table_far'),
      'table_far covers seated Ray'
    );
  });

  it('walks from the sofa to the chair, then sits down without a jump', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 4, now: 0 });
    m.setMood('DROWSY');
    run(m, clock, 300);
    m.setMood('CONTENT');
    const snaps = runUntil(m, clock, (s) => s.gus.phase === 'seated');
    const phases = [...new Set(snaps.map((s) => s.gus.phase))];
    assert.deepEqual(phases, ['waking', 'get_up', 'walk', 'table', 'sit_down', 'seated']);
    const poses = new Set(snaps.map((s) => s.gus.pose));
    assert.ok(poses.has('sit_turn') && poses.has('dine'));
    const end = snaps.at(-1).gus;
    assert.deepEqual([end.x, end.y], SEATS.gus_table.point);
    assert.equal(end.dineT, 1);
    assert.equal(end.depthY, SEATS.gus_table.depthY);
    assertNoTeleport(snaps, 'gus', 6);
    // the sit transition itself lasts GUS_SIT_MS
    const sitting = snaps.filter((s) => s.gus.phase === 'sit_down');
    assert.ok(Math.abs(sitting.length * STEP - GUS_SIT_MS) <= 2 * STEP);
  });

  it('stays seated through CONTENT <-> STUFFED, stands for HEATED, returns to the sofa for DROWSY', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 9, now: 0 });
    m.setMood('CONTENT');
    assert.equal(m.getSnapshot().gus.phase, 'seated', 'first placement: already seated');
    m.setMood('STUFFED');
    const stuffed = run(m, clock, 3000);
    assert.ok(stuffed.every((s) => s.gus.phase === 'seated' && s.gus.pose === 'dine'));
    m.setMood('HEATED');
    const heated = runUntil(m, clock, (s) => s.gus.phase === 'table');
    assert.deepEqual([...new Set(heated.map((s) => s.gus.phase))], ['stand_up', 'table']);
    assert.deepEqual([heated.at(-1).gus.x, heated.at(-1).gus.y], WAYPOINTS.gus_dining);
    assert.equal(heated.at(-1).gus.pose, 'mood');
    m.setMood('CONTENT');
    const resit = run(m, clock, GUS_SIT_MS + 200);
    assert.equal(resit.at(-1).gus.phase, 'seated');
    m.setMood('DROWSY');
    const toSofa = runUntil(m, clock, (s) => s.gus.phase === 'sleep');
    assert.deepEqual([...new Set(toSofa.map((s) => s.gus.phase))], ['stand_up', 'table', 'walk', 'lie_down', 'sleep']);
    assertNoTeleport([...stuffed, ...heated, ...resit, ...toSofa], 'gus', 6);
  });

  it('moves the hotspot and speech-bubble anchor with him onto the chair', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 2, now: 0 });
    m.setMood('HEATED');
    const standing = m.getGusHotspot();
    const standingHead = m.getGusHeadAnchor();
    assert.equal(standing.isSeated, false);
    m.setMood('CONTENT');
    let prev = standing;
    runUntil(m, clock, (s) => {
      const r = m.getGusHotspot();
      assert.deepEqual(r, gusHotspotFromSnapshot(s.gus));
      assert.deepEqual(m.getGusHeadAnchor(), gusHeadFromSnapshot(s.gus));
      assert.ok(Math.abs(r.x - prev.x) <= 6 && Math.abs(r.y - prev.y) <= 6, 'the rect glides, never jumps');
      prev = r;
      return s.gus.phase === 'seated';
    });
    const seated = m.getGusHotspot();
    const head = m.getGusHeadAnchor();
    const [hx, hy] = SEATS.gus_table.point;
    assert.equal(seated.isSeated, true);
    assert.ok(seated.x <= hx - 50 && seated.x + seated.w >= hx + 20, 'covers him on the chair');
    assert.ok(seated.y < hy - 100 && seated.y + seated.h > hy, 'from his head to below the hip');
    // exactly the seated back-view sprite around the hip, and the bubble above his crown
    assert.deepEqual([seated.x, seated.y, seated.w, seated.h], [hx + SEATED_HOTSPOT.dx, hy + SEATED_HOTSPOT.dy, SEATED_HOTSPOT.w, SEATED_HOTSPOT.h]);
    assert.deepEqual([head.x, head.y], [hx + SEATED_HEAD.dx, hy + SEATED_HEAD.dy]);
    const sc = SEATS.gus_table.scale;
    const [ax, ay] = SEATS.gus_table.frames.sit.hip;
    assert.ok(head.y <= hy + (23 - ay) * sc, 'above the top of his head (frame row 23)');
    assert.ok(Math.abs(head.x - (hx + (69 - ax) * sc)) <= 6, 'centred on his head (frame column ~69)');
    assert.ok(seated.x <= hx + (24 - ax) * sc + 2 && seated.x + seated.w >= hx + (104 - ax) * sc - 2, 'spans the sprite width');
    assert.ok(head.y < seated.y, 'bubble anchor above his head');
    assert.ok(head.y > standingHead.y, 'seated head is lower than standing head');
    assert.equal(seated.placement, 'gus_table', 'no couch pan-follow is triggered');
  });

  it('reduced motion: appears seated (or standing for HEATED) without transitions', () => {
    const m = createMovement({ seed: 1, now: 0 });
    m.setMood('DROWSY');
    m.update(16, { reducedMotion: true });
    m.setMood('STUFFED');
    let s = m.update(32, { reducedMotion: true });
    assert.equal(s.gus.phase, 'seated');
    assert.deepEqual([s.gus.x, s.gus.y], SEATS.gus_table.point);
    m.setMood('HEATED');
    s = m.update(48, { reducedMotion: true });
    assert.equal(s.gus.phase, 'table');
    assert.deepEqual([s.gus.x, s.gus.y], WAYPOINTS.gus_dining);
  });

  it('rewind pauses him in his chair', () => {
    const m = createMovement({ seed: 1, now: 0 });
    m.setMood('CONTENT');
    m.setMood('HEATED');
    const before = m.update(100, { rewinding: true });
    const after = m.update(2000, { rewinding: true });
    assert.equal(before.gus.phase, 'seated');
    assert.equal(after.gus.phase, 'seated');
    assert.deepEqual([after.gus.x, after.gus.y], SEATS.gus_table.point);
  });

  it('rewind (SHOOK) keeps a seated Gus in the chair for the whole tape, then he stands without a jump', () => {
    for (const mood of DINE_MOODS) {
      const clock = { t: 0 };
      const m = createMovement({ seed: 8, now: 0 });
      m.setMood(mood);
      run(m, clock, 400);
      m.setMood('SHOOK'); // the rollback: mood flips while the VHS rewind plays
      const tape = run(m, clock, 1800, { rewinding: true });
      for (const s of tape) {
        assert.equal(s.paused, true);
        assert.equal(s.gus.phase, 'seated');
        assert.equal(s.gus.pose, 'dine', 'drawn with the startled rear pose, in the chair');
        assert.deepEqual([s.gus.x, s.gus.y], SEATS.gus_table.point);
        assert.equal(s.gus.occluder, 'chair_e2_back');
      }
      const after = runUntil(m, clock, (s) => s.gus.phase === 'table');
      assert.deepEqual([...new Set(after.map((s) => s.gus.phase))], ['stand_up', 'table']);
      assertNoTeleport([tape.at(-1), ...after], 'gus', 6);
      assert.deepEqual([after.at(-1).gus.x, after.at(-1).gus.y], WAYPOINTS.gus_dining);
    }
  });

  it('rewind during the GROGGY walk back pauses him mid-walk; he sits only after arriving', () => {
    const clock = { t: 0 };
    const m = createMovement({ seed: 8, now: 0 });
    m.setMood('DROWSY');
    run(m, clock, 300);
    m.setMood('GROGGY');
    const walking = runUntil(m, clock, (s) => s.gus.phase === 'walk' && s.gus.dist > 40).at(-1);
    const tape = run(m, clock, 1800, { rewinding: true });
    for (const s of tape) {
      assert.equal(s.gus.phase, 'walk');
      assert.deepEqual([s.gus.x, s.gus.y], [walking.gus.x, walking.gus.y]);
      assert.equal(s.gus.dineT, 0);
    }
    const rest = runUntil(m, clock, (s) => s.gus.phase === 'seated');
    assert.deepEqual([...new Set(rest.map((s) => s.gus.phase))], ['walk', 'table', 'sit_down', 'seated']);
    assertNoTeleport([walking, ...rest], 'gus', 6);
  });
});

// M4D: the live path re-applies /api/state every 1.5 s (room.applyState -> setMood with
// selectGusAnimation(state).key). Polling must never interrupt or restart the seating.
import { selectGusAnimation as m4dSelectGusAnimation } from '../room.js';

describe('M4D: live polling keeps Gus seated (no stand/sit flapping)', () => {
  const liveState = (mood) => ({
    mood,
    activity: mood === 'DROWSY' ? 'on_couch' : mood === 'GROGGY' ? 'waking' : 'at_table',
    vitals: { stomach: mood === 'STUFFED' ? 0.85 : 0.12, temper: 0.02, heartbeat: 0.55 },
    rollback: { detected: false, active: false, lost: [] },
  });

  /** Advance `ms` at 60 fps while re-applying the same live state every 1.5 s (a poll). */
  function pollFor(m, clock, mood, ms, seen) {
    const end = clock.now + ms;
    let nextPoll = clock.now;
    while (clock.now < end) {
      if (clock.now >= nextPoll) {
        m.setMood(m4dSelectGusAnimation(liveState(mood)).key);
        nextPoll += 1500;
      }
      clock.now += 16;
      const g = m.update(clock.now).gus;
      seen.push(`${g.phase}/${g.pose}`);
    }
    return m.getSnapshot().gus;
  }

  it('HEATED -> CONTENT sits once, then 60 s of polls in CONTENT, STUFFED and GROGGY stay seated', () => {
    const clock = { now: 0 };
    const m = createMovement({ seed: 3, now: 0 });
    let seen = [];
    let g = pollFor(m, clock, 'HEATED', 3000, seen); // standing beside the chair
    assert.equal(g.phase, 'table');
    assert.deepEqual([g.x, g.y], WAYPOINTS.gus_dining);

    seen = [];
    g = pollFor(m, clock, 'CONTENT', 60000, seen);
    const order = seen.filter((p, i) => p !== seen[i - 1]);
    assert.deepEqual(order, ['sit_down/sit_turn', 'sit_down/dine', 'seated/dine'], 'one sit-down, never restarted');
    assert.equal(g.phase, 'seated');
    assert.equal(g.pose, 'dine');
    assert.deepEqual([g.x, g.y], SEATS.gus_table.point);
    assert.equal(g.occluder, 'chair_e2_back');

    for (const mood of ['STUFFED', 'GROGGY', 'CONTENT']) {
      seen = [];
      g = pollFor(m, clock, mood, 60000, seen);
      assert.deepEqual([...new Set(seen)], ['seated/dine'], `-> ${mood} never stands up`);
      assert.deepEqual([g.x, g.y], SEATS.gus_table.point);
    }
  });

  it('live DROWSY -> GROGGY (activity waking): he wakes, walks back and sits exactly once', () => {
    const clock = { now: 0 };
    const m = createMovement({ seed: 3, now: 0 });
    let seen = [];
    pollFor(m, clock, 'DROWSY', 3000, seen);
    assert.deepEqual([...new Set(seen)], ['sleep/lying']);
    seen = [];
    const g = pollFor(m, clock, 'GROGGY', 60000, seen);
    const phases = seen.map((p) => p.split('/')[0]).filter((p, i, a) => p !== a[i - 1]);
    assert.deepEqual(phases, ['waking', 'get_up', 'walk', 'table', 'sit_down', 'seated'], 'no flapping under polls');
    assert.equal(g.phase, 'seated');
    assert.deepEqual([g.x, g.y], SEATS.gus_table.point);
    // HEATED stands him up beside the chair; DROWSY then walks him back to the sofa
    seen = [];
    let h = pollFor(m, clock, 'HEATED', 5000, seen);
    assert.deepEqual(seen.map((p) => p.split('/')[0]).filter((p, i, a) => p !== a[i - 1]), ['stand_up', 'table']);
    assert.deepEqual([h.x, h.y], WAYPOINTS.gus_dining);
    seen = [];
    h = pollFor(m, clock, 'DROWSY', 30000, seen);
    assert.deepEqual(seen.map((p) => p.split('/')[0]).filter((p, i, a) => p !== a[i - 1]), ['walk', 'lie_down', 'sleep']);
    assert.deepEqual([h.x, h.y], SEATS.sofa.point);
  });

  it('a first poll in CONTENT, STUFFED or GROGGY places him seated at the hip point right away', () => {
    for (const mood of ['CONTENT', 'STUFFED', 'GROGGY']) {
      const clock = { now: 0 };
      const m = createMovement({ seed: 1, now: 0 });
      const seen = [];
      const g = pollFor(m, clock, mood, 10000, seen);
      assert.deepEqual([...new Set(seen)], ['seated/dine']);
      assert.deepEqual([g.x, g.y], SEATS.gus_table.point);
    }
  });
});
