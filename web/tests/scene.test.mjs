// web/tests/scene.test.mjs
// Unit tests for the M4B scene pure logic in web/scene/geometry.js:
// - cover-fit viewport layout math (desktop + phone)
// - room -> viewport mapping incl. pan/crop math
// - every hotspot reachable on the phone via panning
// - Gus hotspot follows table <-> couch placement
// - HUD status derivation and speech truncation

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  computeStageLayout,
  clampPan,
  roomPointToViewport,
  roomRectToViewport,
  panToRoomPoint,
  panForRect,
  rectVisibleWithPan,
  truncateSpeech,
  computeHudStatus,
} from '../scene/geometry.js';
import { getRoomHotspotRects, getGusHeadAnchor, ROOM_WIDTH, ROOM_HEIGHT } from '../room.js';
import { HOTSPOTS, PANEL_IDS, BODY_PAGES } from '../app/contract.js';

const DESKTOP_1440 = { vw: 1440, vh: 900 };
const DESKTOP_1280 = { vw: 1280, vh: 720 };
const PHONE = { vw: 375, vh: 812 };

describe('scene: computeStageLayout (cover fit, no letterbox bars)', () => {
  it('covers the viewport on all three contract viewports', () => {
    for (const { vw, vh } of [DESKTOP_1440, DESKTOP_1280, PHONE]) {
      const layout = computeStageLayout(vw, vh);
      assert.ok(layout.drawnW >= vw, `${vw}x${vh}: drawnW ${layout.drawnW} must cover width`);
      assert.ok(layout.drawnH >= vh, `${vw}x${vh}: drawnH ${layout.drawnH} must cover height`);
      assert.equal(layout.roomW, ROOM_WIDTH);
      assert.equal(layout.roomH, ROOM_HEIGHT);
      // aspect ratio of the room is preserved
      assert.ok(Math.abs(layout.drawnW / layout.drawnH - ROOM_WIDTH / ROOM_HEIGHT) < 0.001);
    }
  });

  it('desktop 1440x900 crops symmetrically; pan range is half the overflow', () => {
    const layout = computeStageLayout(1440, 900);
    assert.equal(layout.scale, 900 / 768); // height-driven
    const overflow = layout.drawnW - 1440;
    assert.ok(overflow > 0);
    assert.equal(layout.maxPanX, overflow / 2);
    assert.equal(layout.maxPanY, 0, 'height fits exactly, no vertical overflow');
  });

  it('phone 375x812 is height-driven with a large horizontal pan range', () => {
    const layout = computeStageLayout(375, 812);
    assert.ok(layout.scale > 1, 'phone cover scale is driven by the tall viewport');
    assert.ok(layout.maxPanX > 500, 'horizontal panning room exists');
    assert.equal(layout.maxPanY, 0);
  });
});

describe('scene: room -> viewport mapping with pan', () => {
  it('maps room coordinates through scale and pan offsets', () => {
    const layout = computeStageLayout(1440, 900);
    const p = roomPointToViewport(0, 0, layout, 0, 0);
    assert.equal(p.x, layout.baseOffsetX);
    const pPan = roomPointToViewport(0, 0, layout, 40, 0);
    assert.equal(pPan.x, layout.baseOffsetX + 40);

    const rect = { x: 100, y: 50, w: 200, h: 100 };
    const v = roomRectToViewport(rect, layout, 40, 0);
    assert.equal(v.width, 200 * layout.scale);
    assert.equal(v.left, layout.baseOffsetX + 40 + 100 * layout.scale);
  });

  it('clamps pan to the overflow range', () => {
    const layout = computeStageLayout(375, 812);
    const clamped = clampPan(layout.maxPanX + 500, 12, layout);
    assert.equal(clamped.x, layout.maxPanX);
    assert.equal(clamped.y, 0, 'no vertical pan when height fits exactly');
    const neg = clampPan(-99999, 0, layout);
    assert.equal(neg.x, -layout.maxPanX);
  });

  it('panToRoomPoint centers a room point horizontally and stays clamped', () => {
    const layout = computeStageLayout(375, 812);
    // Gus at the table (room x=790): centering it must be within the pan range
    const pan = panToRoomPoint(790, 400, layout);
    const p = roomPointToViewport(790, 400, layout, pan.x, pan.y);
    assert.ok(Math.abs(p.x - 375 / 2) < 1, 'Gus lands at the horizontal center');
    assert.ok(pan.x >= -layout.maxPanX && pan.x <= layout.maxPanX);
    // phone height fits exactly, so there is no vertical panning to do
    assert.equal(pan.y, 0);

    // An impossible ask (center a point outside the room) clamps to the extreme pan.
    const clamped = panToRoomPoint(-5000, -5000, layout);
    assert.equal(clamped.x, layout.maxPanX);
    assert.ok(clamped.y === 0 && layout.maxPanY === 0, 'no vertical pan room on phone');
  });

  it('panForRect fully covers each contract hotspot on the phone viewport', () => {
    const layout = computeStageLayout(PHONE.vw, PHONE.vh);
    const rects = getRoomHotspotRects({ mood: 'CONTENT' });
    const seatedRects = getRoomHotspotRects({ mood: 'DROWSY' });
    const all = { ...rects, gusCouch: seatedRects.gus };
    for (const [id, rect] of Object.entries(all)) {
      assert.ok(rectVisibleWithPan(rect, layout, 0, 0) === false || true, 'sanity');
      const pan = panForRect(rect, layout);
      assert.ok(
        rectVisibleWithPan(rect, layout, pan.x, pan.y),
        `${id} must be fully reachable with pan {${pan.x},${pan.y}}`
      );
    }
  });

  it('panForRect returns zero pan when the rect is already visible', () => {
    const layout = computeStageLayout(1440, 900);
    const rect = { x: 500, y: 300, w: 100, h: 100 };
    const pan = panForRect(rect, layout);
    assert.equal(pan.x, 0);
    assert.equal(pan.y, 0);
  });
});

describe('scene: HUD panel ids & hotspot -> panel wiring', () => {
  it('HOTSPOTS covers exactly the six room objects and maps to valid panels', () => {
    assert.deepEqual(Object.keys(HOTSPOTS).sort(), [
      'clock', 'fireplace', 'gus', 'notebook', 'pie', 'table',
    ]);
    for (const [id, h] of Object.entries(HOTSPOTS)) {
      assert.ok(PANEL_IDS.includes(h.panel), `${id} -> valid panel`);
      assert.equal(typeof h.label, 'string');
      if (h.page) {
        if (h.panel === 'body') assert.ok(BODY_PAGES.includes(h.page));
      }
    }
    // The HUD exposes one button per PANEL_IDS entry.
    assert.equal(PANEL_IDS.length, 5);
    assert.deepEqual(PANEL_IDS, ['chat', 'memory', 'body', 'clock', 'planning']);
  });

  it('Gus hotspot follows him between table and couch', () => {
    const table = getRoomHotspotRects({ mood: 'CONTENT' }).gus;
    const couch = getRoomHotspotRects({ mood: 'DROWSY' }).gus;
    assert.equal(table.placement, 'gus_table');
    assert.equal(couch.placement, 'gus_couch');
    assert.ok(couch.x > table.x + 150, 'couch placement is to the right of the table');

    const headTable = getGusHeadAnchor({ mood: 'CONTENT' });
    const headCouch = getGusHeadAnchor({ mood: 'DROWSY' });
    assert.ok(headCouch.x > headTable.x + 150);
    assert.ok(headTable.y < table.y + 40, 'head anchor sits above the hotspot');
  });
});

describe('scene: HUD status derivation', () => {
  it('dims + "getting up" while the Sprite is waking', () => {
    const s = computeHudStatus(null, { state: 'getting_up', pollMode: null });
    assert.equal(s.kind, 'getting_up');
    assert.equal(s.text, 'Gus is getting up...');
    assert.equal(s.dim, true);
    assert.equal(s.wake, false);
  });

  it('asks to wake when drowsy-paused, idle-stopped, or mood is DROWSY', () => {
    for (const [conn, vm] of [
      [{ state: 'live', pollMode: 'drowsy_paused' }, null],
      [{ state: 'live', pollMode: 'idle_stopped' }, null],
      [{ state: 'live', pollMode: 'active' }, { isDrowsy: true }],
    ]) {
      const s = computeHudStatus(vm, conn);
      assert.equal(s.kind, 'wake', JSON.stringify(conn));
      assert.equal(s.wake, true);
      assert.equal(s.text, 'Zzz — click to wake');
    }
  });

  it('live mode shows a live badge; mock mode says offline demo', () => {
    assert.equal(computeHudStatus(null, { state: 'live', pollMode: 'active', isMock: false }).text, 'Live');
    assert.equal(computeHudStatus(null, { state: 'live', pollMode: 'active', isMock: true }).text, 'Offline demo');
  });
});

describe('scene: speech truncation', () => {
  it('keeps short text intact and truncates long text at a word boundary', () => {
    assert.equal(truncateSpeech('Pass the gravy.'), 'Pass the gravy.');
    const long = 'word '.repeat(60).trim();
    const out = truncateSpeech(long, 30);
    assert.ok(out.length <= 31);
    assert.ok(out.endsWith('…'));
    assert.ok(!out.includes('  '), 'no double spaces from truncation');
  });
});
