// web/scene/movement.js — M4C presentation state machines (pure, DOM-free).
//
// Gus is driven by the backend mood (the six moods keep their meaning):
//   DROWSY           -> walk to the sofa, lie down, sleep (breathing + Zzz)
//   GROGGY           -> wake, stretch, sit up, stand, walk back to the table, then SIT
//   CONTENT/STUFFED  -> sits on his dining chair (cushion chair, foreground right),
//                       seen from behind: he faces the table, his back to the camera
//   HEATED/SHOOK     -> stands beside that chair with the mood's animation
// Cousin Ray idles by the TV and, at bounded seeded-random intervals, walks to his
// table chair, sits and eats, then walks back. Lisa and June stay on their chairs.
//
// Rules enforced here: nobody teleports (except under reduced motion, where
// characters jump to their destination), a mood change mid-path re-targets from the
// current position, a walk segment is held by one character at a time (the other
// waits), facing only changes when a segment starts or a walker reverses, and the
// walk cadence is tied to the distance travelled. While the VHS rewind is active
// nothing advances.

import {
  WAYPOINTS,
  EDGES,
  SEATS,
  IDLE_SPOTS,
  findPath,
  pathLength,
  segmentKey,
  edgeLength,
  createReservations,
} from './world.js';

export const GUS_SPEED = 74; // room px per second
export const RAY_SPEED = 86;
export const GUS_STRIDE = 13; // room px travelled per walk frame
export const RAY_STRIDE = 15;
export const MAX_STEP_MS = 100; // a long frame gap never becomes a jump
export const LIE_DOWN_MS = 1500; // sofa_front (standing) -> lying
export const WAKING_MS = 1700; // eyes open + stretch while still lying
export const GET_UP_MS = 1500; // lying -> sitting up -> standing at sofa_front
export const RAY_SIT_MS = 500; // stand <-> sit transition at the chair
export const GUS_SIT_MS = 1100; // beside the chair (standing) <-> seated on the cushion
export const GUS_SIT_SWITCH = 0.45; // sitT where the standing frame becomes the seated one
/**
 * Moods in which Gus sits on his dining chair; the other table moods (HEATED, SHOOK)
 * stand beside it. GROGGY sits too, but only once he is back at the table: the waking
 * transition (waking -> get_up -> walk) always finishes first.
 */
export const DINE_MOODS = Object.freeze(['CONTENT', 'STUFFED', 'GROGGY']);
export const FACING_THRESHOLD = 6; // |dx| below this keeps the previous facing

export const RAY_SCHEDULE = Object.freeze({
  firstMinMs: 5000,
  firstMaxMs: 9000,
  idleMinMs: 14000,
  idleMaxMs: 30000,
  eatMinMs: 9000,
  eatMaxMs: 16000,
});

const UPRIGHT_HOTSPOT = { dx: -88, dy: -204, w: 176, h: 210 };
const LYING_HOTSPOT = { dx: -105, dy: -82, w: 210, h: 135 };
const UPRIGHT_HEAD = { dx: 0, dy: -214 };
const LYING_HEAD = { dx: 54, dy: -70 };
// Seated on the dining chair, relative to the hip point (gus_rear back view, scale 1.5):
// the body spans frame x 24..104 / y 23..124 around the hip [72, 122].
export const SEATED_HOTSPOT = Object.freeze({ dx: -74, dy: -152, w: 124, h: 158 });
export const SEATED_HEAD = Object.freeze({ dx: -4, dy: -158 });

/** Deterministic 32-bit PRNG (mulberry32): same seed -> same sequence. */
export function mulberry32(seed) {
  let a = (Number(seed) || 0) >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Where a mood sends Gus: the sofa for DROWSY, the table for everything else. */
export function moodTarget(mood) {
  return mood === 'DROWSY' ? 'sofa' : 'table';
}

/** True when the mood keeps Gus seated on his dining chair (CONTENT, STUFFED, GROGGY). */
export function moodDines(mood) {
  return DINE_MOODS.includes(mood);
}

const smooth = (t) => {
  const c = Math.min(1, Math.max(0, t));
  return c * c * (3 - 2 * c);
};
const lerp = (a, b, t) => a + (b - a) * t;

// ---------------------------------------------------------------- walker
function createWalker(id, node, speed, world) {
  const [x, y] = world.waypoints[node];
  return {
    id, speed, at: node, from: node, to: node, t: 0, route: [], goal: node,
    x, y, dist: 0, facingLeft: false, movingUp: false, waiting: false, seg: null, moving: false,
  };
}

function setFacing(w, world) {
  const a = world.waypoints[w.from];
  const b = world.waypoints[w.to];
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  if (Math.abs(dx) >= FACING_THRESHOLD) w.facingLeft = dx < 0;
  w.movingUp = dy < 0;
}

function walkerSetGoal(w, goal, world) {
  if (!world.waypoints[goal]) return;
  w.goal = goal;
  if (w.at !== null) {
    const path = findPath(w.at, goal, world) || [w.at];
    w.route = path.slice(1);
    return;
  }
  // Mid-segment: continue to `to`, or turn around toward `from`, whichever is shorter.
  const len = edgeLength(w.from, w.to, world.waypoints);
  const viaTo = findPath(w.to, goal, world);
  const viaFrom = findPath(w.from, goal, world);
  const costTo = viaTo ? len - w.t + pathLength(viaTo, world.waypoints) : Infinity;
  const costFrom = viaFrom ? w.t + pathLength(viaFrom, world.waypoints) : Infinity;
  if (costFrom < costTo) {
    const oldFrom = w.from;
    w.from = w.to;
    w.to = oldFrom;
    w.t = len - w.t;
    setFacing(w, world);
    w.route = viaFrom.slice(1);
  } else if (viaTo) {
    w.route = viaTo.slice(1);
  }
}

function walkerJump(w, node, world, reservations) {
  reservations.releaseAll(w.id);
  const [x, y] = world.waypoints[node];
  Object.assign(w, { at: node, from: node, to: node, t: 0, route: [], goal: node, x, y, seg: null, waiting: false, moving: false });
}

/** Advance a walker by dtMs. Returns true when it stands on its goal node. */
function walkerStep(w, dtMs, world, reservations) {
  let budget = (w.speed * dtMs) / 1000;
  w.waiting = false;
  w.moving = false;
  for (let guard = 0; guard < 16; guard += 1) {
    if (w.at !== null) {
      if (w.route.length === 0) return w.at === w.goal;
      const next = w.route[0];
      const key = segmentKey(w.at, next);
      if (!reservations.reserve(key, w.id)) {
        w.waiting = true; // someone else is on that segment: wait at the waypoint
        return false;
      }
      w.from = w.at;
      w.to = next;
      w.route.shift();
      w.t = 0;
      w.at = null;
      w.seg = key;
      setFacing(w, world);
    }
    if (!(budget > 0)) break;
    const a = world.waypoints[w.from];
    const b = world.waypoints[w.to];
    const len = edgeLength(w.from, w.to, world.waypoints);
    const step = Math.min(len - w.t, budget);
    w.t += step;
    w.dist += step;
    budget -= step;
    w.moving = true;
    const k = len > 0 ? w.t / len : 1;
    w.x = lerp(a[0], b[0], k);
    w.y = lerp(a[1], b[1], k);
    if (w.t >= len - 1e-9) {
      w.at = w.to;
      [w.x, w.y] = b;
      reservations.release(w.seg, w.id);
      w.seg = null;
    }
  }
  return w.at !== null && w.at === w.goal && w.route.length === 0;
}

// ---------------------------------------------------------------- hotspot / head (pure)
function clampRect(r, world) {
  const x = Math.min(Math.max(0, r.x), world.width - r.w);
  const y = Math.min(Math.max(0, r.y), world.height - r.h);
  return { ...r, x: Math.round(x), y: Math.round(y) };
}

/** Gus's clickable rect in room space for a movement snapshot (follows him live). */
export function gusHotspotFromSnapshot(gus, world = { width: 1376, height: 768 }) {
  if (gus.dineT > 0) {
    const d = smooth(gus.dineT);
    return clampRect(
      {
        x: lerp(gus.standX + UPRIGHT_HOTSPOT.dx, gus.seatX + SEATED_HOTSPOT.dx, d),
        y: lerp(gus.standY + UPRIGHT_HOTSPOT.dy, gus.seatY + SEATED_HOTSPOT.dy, d),
        w: Math.round(lerp(UPRIGHT_HOTSPOT.w, SEATED_HOTSPOT.w, d)),
        h: Math.round(lerp(UPRIGHT_HOTSPOT.h, SEATED_HOTSPOT.h, d)),
        placement: gus.placement,
        isSeated: gus.dineT >= 0.5,
      },
      world
    );
  }
  const k = smooth(gus.sofaT || 0);
  const sx = gus.sofaT > 0 ? gus.standX : gus.x;
  const sy = gus.sofaT > 0 ? gus.standY : gus.y;
  const lx = gus.lieX ?? sx;
  const ly = gus.lieY ?? sy;
  return clampRect(
    {
      x: lerp(sx + UPRIGHT_HOTSPOT.dx, lx + LYING_HOTSPOT.dx, k),
      y: lerp(sy + UPRIGHT_HOTSPOT.dy, ly + LYING_HOTSPOT.dy, k),
      w: Math.round(lerp(UPRIGHT_HOTSPOT.w, LYING_HOTSPOT.w, k)),
      h: Math.round(lerp(UPRIGHT_HOTSPOT.h, LYING_HOTSPOT.h, k)),
      placement: gus.placement,
      isSeated: gus.placement === 'gus_couch',
    },
    world
  );
}

/** Point right above Gus's head (speech bubble + Zzz origin) for a snapshot. */
export function gusHeadFromSnapshot(gus) {
  if (gus.dineT > 0) {
    const d = smooth(gus.dineT);
    return {
      x: Math.round(lerp(gus.standX + UPRIGHT_HEAD.dx, gus.seatX + SEATED_HEAD.dx, d)),
      y: Math.round(lerp(gus.standY + UPRIGHT_HEAD.dy, gus.seatY + SEATED_HEAD.dy, d)),
      placement: gus.placement,
      isSeated: gus.dineT >= 0.5,
    };
  }
  const k = smooth(gus.sofaT || 0);
  const sx = gus.sofaT > 0 ? gus.standX : gus.x;
  const sy = gus.sofaT > 0 ? gus.standY : gus.y;
  const lx = gus.lieX ?? sx;
  const ly = gus.lieY ?? sy;
  return {
    x: Math.round(lerp(sx + UPRIGHT_HEAD.dx, lx + LYING_HEAD.dx, k)),
    y: Math.round(lerp(sy + UPRIGHT_HEAD.dy, ly + LYING_HEAD.dy, k)),
    placement: gus.placement,
    isSeated: gus.placement === 'gus_couch',
  };
}

// ---------------------------------------------------------------- movement
/**
 * Create the movement simulation. Everything is deterministic from `seed` and the
 * timestamps passed to `update(nowMs, ...)` (inject a fake clock in tests).
 */
export function createMovement({
  seed = 1,
  now = 0,
  waypoints = WAYPOINTS,
  edges = EDGES,
  seats = SEATS,
  idleSpots = IDLE_SPOTS,
  width = 1376,
  height = 768,
  raySchedule = RAY_SCHEDULE,
} = {}) {
  const world = { waypoints, edges, width, height };
  const rand = mulberry32(seed);
  const between = (lo, hi) => lo + rand() * (hi - lo);
  const reservations = createReservations();
  const sofaSeat = seats.sofa;
  const raySeat = seats.ray_table;
  const dineSeat = seats.gus_table;
  const TABLE_NODE = seats.gus_table.approach;
  const SOFA_NODE = sofaSeat.approach;
  const RAY_HOME = idleSpots.ray_tv.waypoint;
  const RAY_CHAIR = raySeat.approach;

  let lastNow = now;
  let simMs = 0;
  let paused = false;

  const gus = {
    walker: createWalker('gus', TABLE_NODE, GUS_SPEED, world),
    phase: 'table', // table | sit_down | seated | stand_up | walk | lie_down | sleep | waking | get_up
    sofaT: 0, // 0 = standing at sofa_front, 1 = lying on the sofa
    sitT: 0, // 0 = standing beside the dining chair, 1 = seated on it
    phaseMs: 0,
    mood: 'CONTENT',
    moodSet: false,
  };

  const ray = {
    walker: createWalker('ray', RAY_HOME, RAY_SPEED, world),
    phase: 'idle', // idle | to_chair | sit_down | eat | stand_up | to_tv
    sitT: 0, // 0 = standing in front of the chair, 1 = seated
    timerMs: between(raySchedule.firstMinMs, raySchedule.firstMaxMs),
    phaseMs: 0,
    trips: 0,
  };
  ray.walker.facingLeft = false;

  function setGusPhase(phase) {
    if (gus.phase !== phase) {
      gus.phase = phase;
      gus.phaseMs = 0;
    }
  }

  function snapGus(target) {
    if (target === 'sofa') {
      walkerJump(gus.walker, SOFA_NODE, world, reservations);
      gus.sofaT = 1;
      setGusPhase('sleep');
    } else {
      walkerJump(gus.walker, TABLE_NODE, world, reservations);
      gus.sofaT = 0;
      const dine = moodDines(gus.mood);
      gus.sitT = dine ? 1 : 0;
      setGusPhase(dine ? 'seated' : 'table');
    }
  }

  /** Feed the backend mood. The very first mood places Gus without a walk. */
  function setMood(mood) {
    gus.mood = typeof mood === 'string' ? mood : 'CONTENT';
    if (!gus.moodSet) {
      gus.moodSet = true;
      snapGus(moodTarget(gus.mood));
    }
  }

  function stepGus(dt) {
    const want = moodTarget(gus.mood);
    const w = gus.walker;
    gus.phaseMs += dt;
    switch (gus.phase) {
      case 'table':
        gus.sitT = 0;
        if (want === 'sofa') {
          walkerSetGoal(w, SOFA_NODE, world);
          setGusPhase('walk');
        } else if (moodDines(gus.mood)) {
          setGusPhase('sit_down');
        }
        break;
      case 'sit_down':
        if (want === 'sofa' || !moodDines(gus.mood)) {
          setGusPhase('stand_up');
          break;
        }
        gus.sitT = Math.min(1, gus.sitT + dt / GUS_SIT_MS);
        if (gus.sitT >= 1) setGusPhase('seated');
        break;
      case 'seated':
        gus.sitT = 1;
        if (want === 'sofa' || !moodDines(gus.mood)) setGusPhase('stand_up');
        break;
      case 'stand_up':
        if (want !== 'sofa' && moodDines(gus.mood)) {
          setGusPhase('sit_down');
          break;
        }
        gus.sitT = Math.max(0, gus.sitT - dt / GUS_SIT_MS);
        if (gus.sitT <= 0) setGusPhase('table'); // the table case walks on to the sofa if needed
        break;
      case 'walk': {
        const goal = want === 'sofa' ? SOFA_NODE : TABLE_NODE;
        if (w.goal !== goal) walkerSetGoal(w, goal, world);
        if (walkerStep(w, dt, world, reservations)) {
          if (goal === SOFA_NODE) {
            gus.sofaT = 0;
            setGusPhase('lie_down');
          } else {
            setGusPhase('table');
          }
        }
        break;
      }
      case 'lie_down':
        if (want !== 'sofa') {
          setGusPhase('get_up');
          break;
        }
        gus.sofaT = Math.min(1, gus.sofaT + dt / LIE_DOWN_MS);
        if (gus.sofaT >= 1) setGusPhase('sleep');
        break;
      case 'sleep':
        if (want !== 'sofa') setGusPhase('waking');
        break;
      case 'waking':
        if (want === 'sofa') setGusPhase('sleep');
        else if (gus.phaseMs >= WAKING_MS) setGusPhase('get_up');
        break;
      case 'get_up':
        if (want === 'sofa') {
          setGusPhase('lie_down');
          break;
        }
        gus.sofaT = Math.max(0, gus.sofaT - dt / GET_UP_MS);
        if (gus.sofaT <= 0) {
          walkerSetGoal(w, TABLE_NODE, world);
          setGusPhase('walk');
        }
        break;
      default:
        break;
    }
  }

  function stepRay(dt, reduced) {
    const w = ray.walker;
    ray.phaseMs += dt;
    const go = (phase) => {
      ray.phase = phase;
      ray.phaseMs = 0;
    };
    switch (ray.phase) {
      case 'idle':
        ray.timerMs -= dt;
        if (ray.timerMs <= 0) {
          walkerSetGoal(w, RAY_CHAIR, world);
          go('to_chair');
        }
        break;
      case 'to_chair':
        if (reduced) walkerJump(w, RAY_CHAIR, world, reservations);
        if (reduced || walkerStep(w, dt, world, reservations)) {
          ray.sitT = reduced ? 1 : 0;
          go('sit_down');
        }
        break;
      case 'sit_down':
        ray.sitT = reduced ? 1 : Math.min(1, ray.sitT + dt / RAY_SIT_MS);
        if (ray.sitT >= 1) {
          ray.timerMs = between(raySchedule.eatMinMs, raySchedule.eatMaxMs);
          go('eat');
        }
        break;
      case 'eat':
        ray.timerMs -= dt;
        if (ray.timerMs <= 0) go('stand_up');
        break;
      case 'stand_up':
        ray.sitT = reduced ? 0 : Math.max(0, ray.sitT - dt / RAY_SIT_MS);
        if (ray.sitT <= 0) {
          walkerSetGoal(w, RAY_HOME, world);
          go('to_tv');
        }
        break;
      case 'to_tv':
        if (reduced) walkerJump(w, RAY_HOME, world, reservations);
        if (reduced || walkerStep(w, dt, world, reservations)) {
          ray.timerMs = between(raySchedule.idleMinMs, raySchedule.idleMaxMs);
          ray.trips += 1;
          go('idle');
        }
        break;
      default:
        break;
    }
  }

  function gusSnapshot() {
    const w = gus.walker;
    const onSofa = gus.phase === 'lie_down' || gus.phase === 'sleep' || gus.phase === 'waking' || gus.phase === 'get_up';
    const k = onSofa ? smooth(gus.sofaT) : 0;
    const [lx, ly] = sofaSeat.point;
    const dining = gus.phase === 'sit_down' || gus.phase === 'seated' || gus.phase === 'stand_up';
    const dineT = dining ? gus.sitT : 0;
    let pose = 'stand';
    if (gus.phase === 'table') pose = 'mood';
    else if (dining) pose = gus.phase === 'seated' || dineT >= GUS_SIT_SWITCH ? 'dine' : 'sit_turn';
    else if (gus.phase === 'walk') pose = w.moving ? 'walk' : 'stand';
    else if (gus.phase === 'sleep') pose = 'lying';
    else if (gus.phase === 'waking') pose = 'waking';
    else if (gus.sofaT >= 0.98) pose = 'lying';
    else if (gus.sofaT >= 0.3) pose = 'sit_up';
    return {
      id: 'gus',
      phase: gus.phase,
      mood: gus.mood,
      pose,
      // sit_up progress: 0 = sitting upright (frame "sitting"), 1 = rolled down (almost lying)
      sitUpT: Math.min(1, Math.max(0, (gus.sofaT - 0.3) / 0.68)),
      sofaT: onSofa ? gus.sofaT : 0,
      dineT,
      seatX: dineSeat.point[0],
      seatY: dineSeat.point[1],
      phaseMs: gus.phaseMs,
      // Body position: feet when upright, the lying centre on the sofa, the hip when seated
      // on the dining chair (blended through the sit transition, never a jump).
      x: dining ? lerp(w.x, dineSeat.point[0], smooth(dineT)) : lerp(w.x, lx, k),
      y: dining ? lerp(w.y, dineSeat.point[1], smooth(dineT)) : lerp(w.y, ly, k),
      standX: w.x,
      standY: w.y,
      lieX: lx,
      lieY: ly,
      depthY: onSofa && gus.sofaT >= 0.3 ? sofaSeat.depthY : dineT >= GUS_SIT_SWITCH ? dineSeat.depthY : w.y,
      dist: w.dist,
      dir: w.movingUp ? 'back' : 'front',
      facingLeft: w.facingLeft,
      moving: gus.phase === 'walk' && w.moving,
      waiting: w.waiting,
      seat: onSofa ? 'sofa' : gus.phase === 'table' || dining ? 'gus_table' : null,
      occluder: onSofa ? sofaSeat.occluder : dining ? dineSeat.occluder : null,
      placement: onSofa && gus.sofaT >= 0.5 ? 'gus_couch' : 'gus_table',
      segment: w.seg,
      at: w.at,
    };
  }

  function raySnapshot() {
    const w = ray.walker;
    const seated = (ray.phase === 'sit_down' || ray.phase === 'stand_up') ? ray.sitT >= 0.5 : ray.phase === 'eat';
    const walking = (ray.phase === 'to_chair' || ray.phase === 'to_tv') && w.moving;
    return {
      id: 'ray',
      phase: ray.phase,
      pose: seated ? 'sit' : walking ? 'walk' : 'stand',
      sitT: ray.phase === 'eat' ? 1 : ray.phase === 'sit_down' || ray.phase === 'stand_up' ? ray.sitT : 0,
      phaseMs: ray.phaseMs,
      x: w.x,
      y: w.y,
      seatX: raySeat.point[0],
      seatY: raySeat.point[1],
      depthY: seated ? raySeat.depthY : w.y,
      dist: w.dist,
      dir: w.movingUp ? 'back' : 'front',
      facingLeft: w.facingLeft,
      // Standing by the TV he faces the screen (to the right).
      idleFlip: Boolean(idleSpots.ray_tv.flip),
      moving: walking,
      waiting: w.waiting,
      seat: seated ? 'ray_table' : null,
      occluder: raySeat.occluder,
      nextTripInMs: ray.phase === 'idle' ? Math.max(0, ray.timerMs) : null,
      trips: ray.trips,
      segment: w.seg,
      at: w.at,
    };
  }

  function seatedSnapshot(id, seatKey) {
    const s = seats[seatKey];
    return {
      id, phase: 'seated', pose: 'sit', seat: seatKey, x: s.point[0], y: s.point[1],
      seatX: s.point[0], seatY: s.point[1], depthY: s.depthY, occluder: s.occluder, sitT: 1,
    };
  }

  function getSnapshot() {
    return {
      simMs,
      paused,
      gus: gusSnapshot(),
      ray: raySnapshot(),
      lisa: seatedSnapshot('lisa', 'lisa'),
      june: seatedSnapshot('june', 'june'),
      reservations: reservations.snapshot(),
    };
  }

  /**
   * Advance to `nowMs`. `rewinding` pauses everything (the VHS rewind has priority);
   * `reducedMotion` skips walking: characters appear at their destination.
   */
  function update(nowMs, { rewinding = false, reducedMotion = false } = {}) {
    const elapsed = Math.max(0, nowMs - lastNow);
    lastNow = nowMs;
    paused = Boolean(rewinding);
    if (paused) return getSnapshot();
    if (reducedMotion) {
      const want = moodTarget(gus.mood);
      const settled =
        want === 'sofa' ? gus.phase === 'sleep' : gus.phase === (moodDines(gus.mood) ? 'seated' : 'table');
      if (!settled) snapGus(want);
      simMs += elapsed;
      stepRay(elapsed, true);
      return getSnapshot();
    }
    let remaining = elapsed;
    // Long gaps (hidden tab) are simulated in bounded steps but capped, never as one jump.
    remaining = Math.min(remaining, MAX_STEP_MS * 4);
    while (remaining > 0) {
      const dt = Math.min(MAX_STEP_MS, remaining);
      remaining -= dt;
      simMs += dt;
      stepGus(dt);
      stepRay(dt, false);
    }
    return getSnapshot();
  }

  return {
    setMood,
    update,
    getSnapshot,
    getGusHotspot: () => gusHotspotFromSnapshot(gusSnapshot(), world),
    getGusHeadAnchor: () => gusHeadFromSnapshot(gusSnapshot()),
    /** Debug/demo hook: make Ray start his next table visit right away. */
    triggerRayTrip() {
      if (ray.phase === 'idle') ray.timerMs = 0;
    },
    /** Test hook: put a walker on a route (used to exercise segment reservation). */
    _walkers: { gus: gus.walker, ray: ray.walker },
    _reservations: reservations,
  };
}

/** Walk frame for a cadence tied to distance: `frames[floor(dist / stride) % n]`. */
export function walkFrame(frames, dist, stride) {
  if (!Array.isArray(frames) || frames.length === 0) return 0;
  const s = stride > 0 ? stride : 1;
  return frames[Math.floor(Math.max(0, dist) / s) % frames.length];
}

/** Small vertical step bob (room px, <= 0) for the standing-frame walk fallback. */
export function walkBob(dist, stride, amplitude = 3) {
  const s = stride > 0 ? stride : 1;
  const lift = Math.round(Math.abs(Math.sin((Math.PI * Math.max(0, dist)) / (2 * s))) * amplitude);
  return lift === 0 ? 0 : -lift;
}
