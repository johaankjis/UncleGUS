// web/scene/world.js — M4C shared world (pure, DOM-free).
//
// World = room pixel space (1376x768, same as room.png and every atlas placement).
// A character's position is its FEET point on the floor; a seated character is
// positioned by its hip ("seat") point and a lying character by its body centre.
// Depth = feet y (larger y is drawn later). Furniture that must cover characters
// is a foreground occluder drawn after all characters.
//
// Obstacles are FLOOR footprints (not screen silhouettes): the dining table top is
// drawn ~105 px above its footprint, so the floor directly behind the table's far
// edge is walkable and the table occluder hides the feet of whoever stands there.

export const WORLD_WIDTH = 1376;
export const WORLD_HEIGHT = 768;

// ---------------------------------------------------------------- obstacles
export const OBSTACLES = Object.freeze({
  table: [[232, 525], [435, 435], [813, 613], [612, 707]],
  chair_f1: [[538, 410], [617, 443], [582, 460], [503, 427]], // green chair, far side (Lisa)
  chair_f2: [[695, 472], [778, 505], [743, 522], [660, 489]], // brown chair, far side (Ray)
  chair_e1: [[262, 422], [328, 396], [363, 413], [297, 439]], // head of the table (June)
  chair_e2: [[685, 650], [765, 610], [825, 645], [750, 715]], // cushion chair, near end
  chair_n1: [[245, 540], [390, 540], [390, 640], [245, 640]],
  chair_n2: [[400, 600], [545, 600], [545, 700], [400, 700]],
  sofa: [[912, 545], [968, 512], [1140, 432], [1275, 470], [1275, 560], [1010, 705], [910, 645]],
  tv_stand: [[983, 300], [1175, 300], [1175, 470], [1100, 488], [983, 440]],
  plant_tv: [[935, 372], [990, 372], [990, 418], [935, 418]],
  plant_left: [[30, 380], [150, 380], [150, 530], [30, 530]],
  fireplace: [[405, 130], [680, 130], [680, 300], [405, 300]],
  hearth_pumpkins: [[640, 240], [840, 240], [840, 355], [640, 355]],
  bookshelf: [[75, 190], [255, 190], [255, 470], [75, 470]],
  notebook_stand: [[320, 235], [430, 235], [430, 335], [320, 335]],
});

// ---------------------------------------------------------------- waypoints + walk graph
export const WAYPOINTS = Object.freeze({
  gus_dining: [822, 622], // beside Gus's cushion chair (foreground right): he steps onto it from here
  rug_hub: [905, 500], // open rug between the table and the sofa
  sofa_front: [1005, 478], // TV side of the sofa: where Gus climbs on / gets off
  ray_tv: [925, 436], // Ray's idle spot, watching the TV
  f2_approach: [815, 484], // floor right of the brown far-side chair
  f2_chair: [738, 500], // floor in front of that chair (behind the table's far edge)
});

export const EDGES = Object.freeze([
  ['gus_dining', 'rug_hub'],
  ['rug_hub', 'sofa_front'],
  ['rug_hub', 'ray_tv'],
  ['rug_hub', 'f2_approach'],
  ['ray_tv', 'f2_approach'],
  ['f2_approach', 'f2_chair'],
]);

// ---------------------------------------------------------------- seats + idle spots
// One reserved seat per character. `point` is the hip point (or lying centre for
// the sofa, or feet for a standing "seat"); `approach` is the waypoint where the
// character stands right before sitting; `flip` mirrors the sprite; `occluder`
// names the foreground layer that must cover the character; `depthY` is the
// floor y used for depth sorting.
export const SEATS = Object.freeze({
  // Gus's dining chair: the vacant cushion chair at the foreground-right end of the
  // table. Its seat faces the table end, the backrest is on the camera side, so Gus
  // sits facing left (gus_seated frames mirrored) with the backrest's front post drawn
  // over him (occluder chair_e2_post). `point` is his hip on the cushion; `hip` is
  // the hip in UNFLIPPED gus_seated frame px; `stepPoint` is where his feet are when
  // he turns to sit down.
  gus_table: {
    owner: 'gus', kind: 'sit', point: [735, 654], approach: 'gus_dining', chair: 'chair_e2',
    flip: true, occluder: 'chair_e2_post', pose: 'gus_dine', depthY: 690, scale: 1.4,
    hip: [40, 117], stepPoint: [792, 636],
  },
  sofa: {
    owner: 'gus', kind: 'lie', point: [1114, 524], approach: 'sofa_front', chair: 'sofa',
    flip: true, occluder: 'sofa_back', pose: 'lying', depthY: 520,
  },
  lisa: {
    owner: 'lisa', kind: 'sit', point: [560, 390], approach: null, chair: 'chair_f1',
    flip: false, occluder: 'table_far', pose: 'lisa_idle', depthY: 432, scale: 1.3,
  },
  june: {
    owner: 'june', kind: 'sit', point: [310, 380], approach: null, chair: 'chair_e1',
    flip: true, occluder: 'table_left', pose: 'june_idle', depthY: 420, scale: 1.25,
  },
  ray_table: {
    owner: 'ray', kind: 'sit', point: [722, 458], approach: 'f2_chair', chair: 'chair_f2',
    flip: false, occluder: 'table_far', pose: 'ray_eat', depthY: 500, scale: 1.3,
  },
});

export const IDLE_SPOTS = Object.freeze({
  ray_tv: { owner: 'ray', waypoint: 'ray_tv', flip: true, pose: 'ray_stand' },
  gus_sofa: { owner: 'gus', waypoint: 'sofa_front', seat: 'sofa', pose: 'lying' },
});

// Foreground occluders cut from room.png AT RUNTIME (room-space polygons). They are
// drawn after all characters, like atlas.room.foreground. `table_far` is the band of
// table top just below the far edge (hides the legs of whoever sits on the far-side
// chairs); `table_left` is the same for the head-of-table chair and stops before the
// pie sprite (x >= 372) so the animated pie is never covered; `table_far` stops at
// x = 752 and its lower-right edge stays above y ~508 so it never cuts into Gus standing
// beside, or seated on, his chair at the table's right end.
export const OCCLUDERS = Object.freeze({
  table_far: [[470, 346], [752, 478], [752, 500], [700, 519], [470, 451]],
  table_left: [[234, 420], [366, 363], [366, 480]],
  // backrest frame of Gus's cushion chair (it is on the camera side of the seat): front
  // post, top rail and back post as one inverted-U, so the gaps between the slats stay
  // open and Gus shows through them when seated, and standing behind it when HEATED
  chair_e2_post: [[745, 518], [822, 514], [822, 720], [805, 720], [805, 563], [761, 566], [761, 736], [745, 736]],
});

// Character scales (constant, no perspective). Gus standing is 2.15 on gus_standing.
// TARGET_HEIGHT is the on-screen body height in room px used to auto-fit sheets whose
// frame resolution is not known in advance (gus_walk, ray_walk, gus_sleep).
export const SCALES = Object.freeze({
  gus_standing: 2.15,
  family_standing: 1.55,
  family_seated: 1.3,
  gus_seated: 1.4, // seated art is drawn larger than gus_standing: 1.4 keeps his head size close
});
export const TARGET_HEIGHT = Object.freeze({
  gus_walk: 188, // matches gus_standing at 2.15
  ray_walk: 200, // matches family_standing row 1 at 1.55
  gus_sleep: 232, // bounding-box diagonal of the lying body
});

// ---------------------------------------------------------------- geometry helpers
export function distance(a, b) {
  return Math.hypot(b[0] - a[0], b[1] - a[1]);
}

export function pointInPolygon(pt, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i, i += 1) {
    const [xi, yi] = poly[i];
    const [xj, yj] = poly[j];
    if ((yi > pt[1]) !== (yj > pt[1]) && pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) {
      inside = !inside;
    }
  }
  return inside;
}

function orient(a, b, c) {
  return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
}

export function segmentsIntersect(p1, p2, q1, q2) {
  const d1 = orient(q1, q2, p1);
  const d2 = orient(q1, q2, p2);
  const d3 = orient(p1, p2, q1);
  const d4 = orient(p1, p2, q2);
  return ((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0));
}

/** True when segment a-b touches the polygon (crosses an edge or has an endpoint inside). */
export function segmentIntersectsPolygon(a, b, poly) {
  if (pointInPolygon(a, poly) || pointInPolygon(b, poly)) return true;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i, i += 1) {
    if (segmentsIntersect(a, b, poly[j], poly[i])) return true;
  }
  return false;
}

// ---------------------------------------------------------------- graph
/** Undirected segment key: the same for a->b and b->a. */
export function segmentKey(a, b) {
  return a < b ? `${a}|${b}` : `${b}|${a}`;
}

export function neighbors(node, edges = EDGES) {
  const out = [];
  for (const [a, b] of edges) {
    if (a === node) out.push(b);
    else if (b === node) out.push(a);
  }
  return out;
}

export function hasEdge(a, b, edges = EDGES) {
  return edges.some(([x, y]) => (x === a && y === b) || (x === b && y === a));
}

export function edgeLength(a, b, waypoints = WAYPOINTS) {
  return distance(waypoints[a], waypoints[b]);
}

/**
 * Shortest path (Dijkstra) between two waypoints. Returns the list of node names
 * including both ends, `[from]` when from === to, or null when unreachable/unknown.
 */
export function findPath(from, to, { waypoints = WAYPOINTS, edges = EDGES } = {}) {
  if (!waypoints[from] || !waypoints[to]) return null;
  if (from === to) return [from];
  const dist = { [from]: 0 };
  const prev = {};
  const done = new Set();
  for (;;) {
    let cur = null;
    for (const n of Object.keys(dist)) {
      if (!done.has(n) && (cur === null || dist[n] < dist[cur])) cur = n;
    }
    if (cur === null) return null;
    if (cur === to) break;
    done.add(cur);
    for (const nb of neighbors(cur, edges)) {
      const d = dist[cur] + edgeLength(cur, nb, waypoints);
      if (dist[nb] === undefined || d < dist[nb]) {
        dist[nb] = d;
        prev[nb] = cur;
      }
    }
  }
  const path = [to];
  while (path[0] !== from) path.unshift(prev[path[0]]);
  return path;
}

export function pathLength(path, waypoints = WAYPOINTS) {
  let total = 0;
  for (let i = 1; i < (path || []).length; i += 1) total += edgeLength(path[i - 1], path[i], waypoints);
  return total;
}

/**
 * Segment reservations: a walk segment is held by at most one character at a time.
 * `reserve` returns true when `owner` holds the segment afterwards.
 */
export function createReservations() {
  const held = new Map();
  return {
    reserve(key, owner) {
      const cur = held.get(key);
      if (cur !== undefined && cur !== owner) return false;
      held.set(key, owner);
      return true;
    },
    release(key, owner) {
      if (held.get(key) === owner) held.delete(key);
    },
    releaseAll(owner) {
      for (const [k, o] of [...held]) if (o === owner) held.delete(k);
    },
    holder: (key) => held.get(key) ?? null,
    snapshot: () => Object.fromEntries(held),
  };
}

/** Seats grouped by owner, e.g. seatsOf('gus') -> ['gus_table', 'sofa']. */
export function seatsOf(owner, seats = SEATS) {
  return Object.keys(seats).filter((k) => seats[k].owner === owner);
}
