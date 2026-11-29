// web/tests/scene_world.test.mjs
// M4C shared world: walk graph never crosses furniture, seats are unique, path finding.

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  WORLD_WIDTH,
  WORLD_HEIGHT,
  OBSTACLES,
  WAYPOINTS,
  EDGES,
  SEATS,
  IDLE_SPOTS,
  OCCLUDERS,
  findPath,
  pathLength,
  hasEdge,
  segmentKey,
  segmentIntersectsPolygon,
  pointInPolygon,
  createReservations,
  seatsOf,
} from '../scene/world.js';

// A seat's approach waypoint stands right at its own chair, so that one chair is exempt.
function ownChairOf(node) {
  return Object.values(SEATS)
    .filter((s) => s.approach === node && s.chair)
    .map((s) => s.chair);
}

describe('world: waypoints and walk graph', () => {
  it('keeps every waypoint inside the room and outside all furniture (own chair exempt)', () => {
    for (const [name, [x, y]] of Object.entries(WAYPOINTS)) {
      assert.ok(x > 0 && x < WORLD_WIDTH && y > 0 && y < WORLD_HEIGHT, `${name} inside room`);
      for (const [obs, poly] of Object.entries(OBSTACLES)) {
        if (ownChairOf(name).includes(obs)) continue;
        assert.equal(pointInPolygon([x, y], poly), false, `${name} must not stand inside ${obs}`);
      }
    }
  });

  it('has no walk-through-furniture edges (table, chairs, sofa, TV stand, plants, fireplace)', () => {
    for (const required of ['table', 'sofa', 'tv_stand', 'plant_tv', 'plant_left', 'fireplace']) {
      assert.ok(OBSTACLES[required], `${required} obstacle defined`);
    }
    assert.ok(Object.keys(OBSTACLES).filter((k) => k.startsWith('chair_')).length >= 4);
    for (const [a, b] of EDGES) {
      assert.ok(WAYPOINTS[a] && WAYPOINTS[b], `edge ${a}-${b} uses known waypoints`);
      const exempt = [...ownChairOf(a), ...ownChairOf(b)];
      for (const [obs, poly] of Object.entries(OBSTACLES)) {
        if (exempt.includes(obs)) continue;
        assert.equal(
          segmentIntersectsPolygon(WAYPOINTS[a], WAYPOINTS[b], poly),
          false,
          `edge ${a}-${b} must not cross ${obs}`
        );
      }
    }
  });

  it('detects a segment that does cross furniture (the check is not vacuous)', () => {
    assert.equal(segmentIntersectsPolygon(WAYPOINTS.gus_dining, [400, 600], OBSTACLES.table), true);
    assert.equal(segmentIntersectsPolygon([1000, 478], [1200, 600], OBSTACLES.sofa), true);
  });

  it('finds shortest paths along existing edges, in both directions', () => {
    assert.deepEqual(findPath('gus_dining', 'sofa_front'), ['gus_dining', 'rug_hub', 'sofa_front']);
    assert.deepEqual(findPath('sofa_front', 'gus_dining'), ['sofa_front', 'rug_hub', 'gus_dining']);
    assert.deepEqual(findPath('ray_tv', 'f2_chair'), ['ray_tv', 'f2_approach', 'f2_chair']);
    assert.deepEqual(findPath('ray_tv', 'ray_tv'), ['ray_tv']);
    assert.equal(findPath('ray_tv', 'nowhere'), null);
    for (const from of Object.keys(WAYPOINTS)) {
      for (const to of Object.keys(WAYPOINTS)) {
        const path = findPath(from, to);
        assert.ok(path, `${from} -> ${to} is reachable`);
        for (let i = 1; i < path.length; i += 1) assert.ok(hasEdge(path[i - 1], path[i]));
        assert.ok(pathLength(path) >= 0);
      }
    }
  });

  it('returns null for a disconnected graph', () => {
    const waypoints = { a: [0, 0], b: [10, 0], c: [50, 50] };
    assert.equal(findPath('a', 'c', { waypoints, edges: [['a', 'b']] }), null);
  });
});

describe('world: seats, idle spots and occluders', () => {
  it('defines the contract seats, each reserved by exactly one character', () => {
    assert.deepEqual(Object.keys(SEATS).sort(), ['gus_table', 'june', 'lisa', 'ray_table', 'sofa']);
    assert.deepEqual(seatsOf('gus').sort(), ['gus_table', 'sofa']);
    assert.deepEqual(seatsOf('lisa'), ['lisa']);
    assert.deepEqual(seatsOf('june'), ['june']);
    assert.deepEqual(seatsOf('ray'), ['ray_table']);
    assert.ok(IDLE_SPOTS.ray_tv && IDLE_SPOTS.gus_sofa);
  });

  it('never shares a chair or a seat point between two seats', () => {
    const chairs = Object.values(SEATS).map((s) => s.chair).filter(Boolean);
    assert.equal(new Set(chairs).size, chairs.length, 'each seat uses its own piece of furniture');
    const points = Object.values(SEATS).map((s) => s.point.join(','));
    assert.equal(new Set(points).size, points.length);
    for (const s of Object.values(SEATS)) {
      if (s.chair) assert.ok(OBSTACLES[s.chair], `${s.chair} is existing room furniture`);
      if (s.approach) assert.ok(WAYPOINTS[s.approach], `${s.approach} is a waypoint`);
      if (s.occluder && s.occluder !== 'sofa_back') assert.ok(OCCLUDERS[s.occluder]);
    }
  });

  it('seats the two ladies on two separate dining chairs behind a table occluder', () => {
    assert.notEqual(SEATS.lisa.chair, SEATS.june.chair);
    assert.notEqual(SEATS.lisa.chair, SEATS.ray_table.chair);
    assert.notEqual(SEATS.june.chair, SEATS.ray_table.chair);
    assert.equal(SEATS.lisa.occluder, 'table_far');
    assert.equal(SEATS.june.occluder, 'table_left');
  });

  it('keeps the runtime table occluders clear of the animated pie sprite', () => {
    // pie hotspot: x 366..476 from placement (421,369); the sprite itself starts at x >= 372
    for (const [x] of OCCLUDERS.table_left) assert.ok(x <= 366);
    for (const [x, y] of OCCLUDERS.table_far) assert.ok(x >= 470 || y > 372);
  });
});

describe('world: segment reservations', () => {
  it('uses one key per undirected segment', () => {
    assert.equal(segmentKey('a', 'b'), segmentKey('b', 'a'));
    assert.notEqual(segmentKey('a', 'b'), segmentKey('a', 'c'));
  });

  it('lets only one owner hold a segment until it is released', () => {
    const r = createReservations();
    const key = segmentKey('rug_hub', 'sofa_front');
    assert.equal(r.reserve(key, 'gus'), true);
    assert.equal(r.reserve(key, 'gus'), true, 're-reserving your own segment is fine');
    assert.equal(r.reserve(key, 'ray'), false);
    assert.equal(r.holder(key), 'gus');
    r.release(key, 'ray');
    assert.equal(r.holder(key), 'gus', 'only the holder can release');
    r.release(key, 'gus');
    assert.equal(r.reserve(key, 'ray'), true);
    r.releaseAll('ray');
    assert.equal(r.holder(key), null);
  });
});
