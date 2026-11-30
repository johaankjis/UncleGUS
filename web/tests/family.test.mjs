// web/tests/family.test.mjs — M6 §2.2: the family dialogue scheduler (pure).
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  FAMILY, FAMILY_IDS, FAMILY_DEFAULTS, FAMILY_LINES, TRIGGER_SPEAKER,
  createFamilyScheduler, detectFamilyTriggers, familySnapshot, lineDurationMs, seededRandom,
} from '../dialogue/family.js';

const TICK = 250;

function baseState(over = {}) {
  return {
    mood: 'CONTENT',
    rollback: { detected: false, detected_at: null },
    rollback_history: [],
    plan: { guests: [] },
    ...over,
  };
}

/** A scheduler on a fake clock. run(ms, ctx) ticks every 250 ms and records each new line. */
function harness({ seed = 7, config = {} } = {}) {
  let t = 1_000_000;
  const scheduler = createFamilyScheduler({ now: () => t, random: seededRandom(seed), config });
  const lines = [];
  let lastId = null;
  function run(ms, ctx = {}) {
    const end = t + ms;
    while (t < end) {
      t += TICK;
      const line = scheduler.tick(typeof ctx === 'function' ? ctx(t) : ctx);
      if (line && line.id !== lastId) {
        lastId = line.id;
        lines.push({ ...line });
      }
    }
  }
  return { scheduler, lines, run, now: () => t, advance: (ms) => { t += ms; } };
}

function allScriptedLines() {
  const out = [];
  for (const [key, pool] of Object.entries(FAMILY_LINES)) {
    if (key === 'idle') for (const p of Object.values(pool)) out.push(...p);
    else out.push(...pool);
  }
  return out;
}

describe('M6 family: trigger mapping (state changes -> speaker)', () => {
  const snap = (over) => familySnapshot(baseState(over));
  const guest = (id, name, dish = null) => ({ id, name, email: 'x***@example.com', dish, invite: null });

  it('the first snapshot is a baseline for guests, dishes and mood (nothing already there is announced)', () => {
    const loaded = snap({ mood: 'STUFFED', plan: { guests: [guest('g1', 'Maya', 'pie')] }, rollback: { detected: false }, rollback_history: [{ restore_id: 'r1' }] });
    assert.deepEqual(detectFamilyTriggers(null, loaded), []);
    assert.deepEqual(detectFamilyTriggers(loaded, loaded), []);
  });

  it('a PENDING rollback on first load makes June react (the room replays the rewind on that load)', () => {
    const loaded = snap({ mood: 'SHOOK', plan: { guests: [guest('g1', 'Maya', 'pie')] }, rollback: { detected: true, detected_at: 't1' }, rollback_history: [{ restore_id: 'r1' }] });
    const t = detectFamilyTriggers(null, loaded);
    assert.deepEqual(t.map((x) => [x.kind, x.speaker]), [['rollback', 'june']]);
    // ...once: the next identical poll does not repeat it
    assert.deepEqual(detectFamilyTriggers(loaded, loaded), []);
  });

  it('a guest is added -> Lisa; a dish is assigned -> June', () => {
    const a = snap({});
    const b = snap({ plan: { guests: [guest('g1', 'Maya')] } });
    assert.deepEqual(detectFamilyTriggers(a, b), [{ kind: 'guest_added', speaker: 'lisa', data: { names: ['Maya'] } }]);
    const c = snap({ plan: { guests: [guest('g1', 'Maya', 'pecan pie')] } });
    assert.deepEqual(detectFamilyTriggers(b, c), [{ kind: 'dish_assigned', speaker: 'june', data: { name: 'Maya', dish: 'pecan pie' } }]);
    assert.deepEqual(detectFamilyTriggers(c, c), []);
    // removing a guest or clearing a dish is not a trigger
    assert.deepEqual(detectFamilyTriggers(c, snap({ plan: { guests: [guest('g1', 'Maya')] } })), []);
    assert.deepEqual(detectFamilyTriggers(c, a), []);
  });

  it('mood becomes STUFFED -> Lisa, HEATED -> Ray, DROWSY -> Ray; other moods are silent', () => {
    const from = snap({});
    const kinds = (mood) => detectFamilyTriggers(from, snap({ mood })).map((t) => [t.kind, t.speaker]);
    assert.deepEqual(kinds('STUFFED'), [['mood_stuffed', 'lisa']]);
    assert.deepEqual(kinds('HEATED'), [['mood_heated', 'ray']]);
    assert.deepEqual(kinds('DROWSY'), [['mood_drowsy', 'ray']]);
    assert.deepEqual(kinds('GROGGY'), []);
    assert.deepEqual(kinds('CONTENT'), []);
    // staying in a mood never re-triggers
    assert.deepEqual(detectFamilyTriggers(snap({ mood: 'HEATED' }), snap({ mood: 'HEATED' })), []);
  });

  it('a new rollback -> June (new restore id, or a new detection); an old one stays quiet', () => {
    const before = snap({});
    const restored = snap({ mood: 'SHOOK', rollback: { detected: true, detected_at: '2026-11-26T18:00:00Z' }, rollback_history: [{ restore_id: 'r1' }] });
    const t = detectFamilyTriggers(before, restored);
    assert.deepEqual(t.map((x) => [x.kind, x.speaker]), [['rollback', 'june']]);
    assert.deepEqual(detectFamilyTriggers(restored, restored), []);
    const settled = snap({ rollback: { detected: false, detected_at: null }, rollback_history: [{ restore_id: 'r1' }] });
    assert.deepEqual(detectFamilyTriggers(restored, settled), []);
    const second = snap({ rollback: { detected: true, detected_at: '2026-11-26T19:00:00Z' }, rollback_history: [{ restore_id: 'r1' }, { restore_id: 'r2' }] });
    assert.deepEqual(detectFamilyTriggers(settled, second).map((x) => x.kind), ['rollback']);
  });

  it('the trigger table names exactly the contract speakers', () => {
    assert.deepEqual({ ...TRIGGER_SPEAKER }, {
      guest_added: 'lisa', dish_assigned: 'june', mood_stuffed: 'lisa', mood_heated: 'ray', mood_drowsy: 'ray', rollback: 'june',
    });
    assert.deepEqual([...FAMILY_IDS], ['lisa', 'june', 'ray']);
  });
});

describe('M6 family: lines', () => {
  it('every scripted line stays up 3–5 s and is short enough for a caption', () => {
    assert.equal(FAMILY_DEFAULTS.lineMinMs, 3000);
    assert.equal(FAMILY_DEFAULTS.lineMaxMs, 5000);
    for (const text of allScriptedLines()) {
      const filled = text.replace('{name}', 'Bartholomew the Third').replace('{names}', 'Maya, Sam and Lee').replace('{dish}', 'green bean casserole with onions');
      const ms = lineDurationMs(filled);
      assert.ok(ms >= 3000 && ms <= 5000, `${filled}: ${ms}`);
      assert.ok(filled.length <= 110, filled);
    }
    assert.equal(lineDurationMs(''), 3000);
    assert.equal(lineDurationMs('x'.repeat(500)), 5000);
  });

  it('Lisa welcomes the guest by name, June names the dish', () => {
    const h = harness();
    h.scheduler.observeState(baseState());
    h.scheduler.observeState(baseState({ plan: { guests: [{ id: 'g1', name: '  Maya   Lopez ', dish: null }] } }));
    h.run(2000);
    assert.equal(h.lines.length, 1);
    assert.equal(h.lines[0].speaker, 'lisa');
    assert.equal(h.lines[0].name, FAMILY.lisa.name);
    assert.equal(h.lines[0].kind, 'guest_added');
    assert.match(h.lines[0].text, /Maya Lopez/);
    assert.doesNotMatch(h.lines[0].text, /\{/);

    h.scheduler.observeState(baseState({ plan: { guests: [{ id: 'g1', name: 'Maya Lopez', dish: 'pecan pie' }] } }));
    h.run(25000);
    assert.equal(h.lines.length, 2);
    assert.equal(h.lines[1].speaker, 'june');
    assert.match(h.lines[1].text, /pecan pie/);
  });

  it('several guests at once are welcomed in one line', () => {
    const h = harness();
    h.scheduler.observeState(baseState());
    h.scheduler.observeState(baseState({ plan: { guests: [{ id: 'a', name: 'Maya' }, { id: 'b', name: 'Sam' }] } }));
    h.run(2000);
    assert.equal(h.lines.length, 1);
    assert.match(h.lines[0].text, /Maya and Sam/);
  });
});

describe('M6 family: scheduling rules (real defaults, fake clock)', () => {
  it('idle remarks start 30–60 s apart and never overlap', () => {
    for (const seed of [1, 2, 3, 99]) {
      const h = harness({ seed });
      h.scheduler.observeState(baseState());
      h.run(20 * 60 * 1000);
      assert.ok(h.lines.length >= 18 && h.lines.length <= 41, `seed ${seed}: ${h.lines.length} lines in 20 min`);
      assert.ok(h.lines.every((l) => l.kind === 'idle'));
      const first = h.lines[0].startedAt - 1_000_000;
      assert.ok(first >= 30000 && first <= 60000 + TICK, `first idle after ${first}`);
      for (let i = 1; i < h.lines.length; i += 1) {
        const gap = h.lines[i].startedAt - h.lines[i - 1].startedAt;
        assert.ok(gap >= 30000 && gap <= 60000 + TICK, `seed ${seed}: idle gap ${gap}`);
        assert.ok(h.lines[i].startedAt >= h.lines[i - 1].until, 'lines overlap');
      }
      // random family members, not always the same one, and no immediate repeats of a line
      assert.ok(new Set(h.lines.map((l) => l.speaker)).size >= 2);
      for (let i = 1; i < h.lines.length; i += 1) assert.notEqual(h.lines[i].speaker, h.lines[i - 1].speaker);
    }
  });

  it('at least 15 s pass between two family lines, reactions included', () => {
    const h = harness({ seed: 5 });
    h.scheduler.observeState(baseState());
    const moods = ['STUFFED', 'CONTENT', 'HEATED', 'CONTENT', 'DROWSY', 'CONTENT'];
    let guests = [];
    for (let i = 0; i < 60; i += 1) {
      // a busy room: something changes every 4 s for 4 minutes
      if (i % 2 === 0) guests = [...guests, { id: `g${i}`, name: `Guest${i}`, dish: i % 4 === 0 ? 'rolls' : null }];
      h.scheduler.observeState(baseState({ mood: moods[i % moods.length], plan: { guests } }));
      h.run(4000);
    }
    assert.ok(h.lines.length >= 8, `${h.lines.length} lines`);
    assert.ok(h.lines.some((l) => l.kind !== 'idle'));
    for (let i = 1; i < h.lines.length; i += 1) {
      const quiet = h.lines[i].startedAt - h.lines[i - 1].until;
      assert.ok(quiet >= 15000, `only ${quiet} ms between "${h.lines[i - 1].text}" and "${h.lines[i].text}"`);
    }
    for (const l of h.lines) assert.ok(l.until - l.startedAt >= 3000 && l.until - l.startedAt <= 5000);
  });

  it('one speaker at a time: while Gus speaks nobody starts, and a family line is dropped at once', () => {
    const h = harness();
    h.scheduler.observeState(baseState());
    h.run(5 * 60 * 1000, { gusSpeaking: true });
    assert.equal(h.lines.length, 0, 'the family spoke over Gus');

    h.run(FAMILY_DEFAULTS.resumeIdleDelayMs - 1000); // a calm beat right after Gus
    assert.equal(h.lines.length, 0);
    h.run(5000); // then the overdue idle remark comes
    assert.equal(h.lines.length, 1);
    const h2 = harness();
    h2.scheduler.observeState(baseState());
    h2.scheduler.observeState(baseState({ mood: 'STUFFED' }));
    h2.run(1000);
    assert.ok(h2.scheduler.getCurrent(), 'Lisa should be speaking');
    assert.equal(h2.scheduler.tick({ gusSpeaking: true }), null, 'Gus wins');
    assert.equal(h2.scheduler.getCurrent(), null);
    // and the interrupted line does not come back
    h2.run(10000);
    assert.equal(h2.lines.length, 1);
  });

  it('pauses: dialogue/book open, rewind or recall playing, hidden tab -> nothing is said', () => {
    const h = harness();
    h.scheduler.observeState(baseState());
    h.run(10 * 60 * 1000, { paused: true });
    assert.equal(h.lines.length, 0);
    assert.equal(h.scheduler.getCurrent(), null);
    // after the pause there is no instant chatter
    h.run(FAMILY_DEFAULTS.resumeIdleDelayMs - 1000);
    assert.equal(h.lines.length, 0);
    h.run(5000);
    assert.equal(h.lines.length, 1);

    // a line on screen is removed when a pause starts
    const h2 = harness();
    h2.scheduler.observeState(baseState());
    h2.scheduler.observeState(baseState({ mood: 'HEATED' }));
    h2.run(1000);
    assert.ok(h2.scheduler.getCurrent());
    assert.equal(h2.scheduler.tick({ paused: true }), null);
    assert.equal(h2.scheduler.getCurrent(), null);
  });

  it('June reacts to a rollback only after the rewind (pause) is over', () => {
    const h = harness();
    h.scheduler.observeState(baseState());
    h.scheduler.observeState(baseState({ mood: 'SHOOK', rollback: { detected: true, detected_at: 't' }, rollback_history: [{ restore_id: 'r1' }] }));
    h.run(1800, { paused: true }); // the VHS rewind
    assert.equal(h.lines.length, 0);
    h.run(2600, { paused: true }); // the notebook recall
    assert.equal(h.lines.length, 0);
    const resumedAt = h.now();
    h.run(3000);
    assert.equal(h.lines.length, 1);
    assert.equal(h.lines[0].speaker, 'june');
    assert.equal(h.lines[0].kind, 'rollback');
    assert.ok(h.lines[0].startedAt > resumedAt);
    // a long pause (a book left open) does not eat the reaction
    const h2 = harness();
    h2.scheduler.observeState(baseState());
    h2.scheduler.observeState(baseState({ plan: { guests: [{ id: 'g', name: 'Maya' }] } }));
    h2.run(5 * 60 * 1000, { paused: true });
    h2.run(3000);
    assert.equal(h2.lines.length, 1);
    assert.equal(h2.lines[0].speaker, 'lisa');
  });

  it('a speaker who is walking or off-screen waits, then the reaction is skipped', () => {
    const h = harness();
    h.scheduler.observeState(baseState());
    h.scheduler.observeState(baseState({ mood: 'HEATED' }));
    h.run(5000, { available: { ray: false } });
    assert.equal(h.lines.length, 0, 'Ray spoke while walking');
    h.run(1000, { available: { ray: true } }); // he arrived
    assert.equal(h.lines.length, 1);
    assert.equal(h.lines[0].speaker, 'ray');

    const h2 = harness();
    h2.scheduler.observeState(baseState());
    h2.scheduler.observeState(baseState({ mood: 'HEATED' }));
    h2.run(FAMILY_DEFAULTS.triggerTtlMs + 1000, { available: (id) => id !== 'ray' });
    assert.ok(h2.lines.every((l) => l.speaker !== 'ray'));
    assert.equal(h2.scheduler.getQueue().length, 0, 'the stale reaction must be dropped');
    // idle remarks only come from visible speakers; with nobody visible, nobody speaks
    const h3 = harness();
    h3.scheduler.observeState(baseState());
    h3.run(5 * 60 * 1000, { available: () => false });
    assert.equal(h3.lines.length, 0);
    const h4 = harness();
    h4.scheduler.observeState(baseState());
    h4.run(5 * 60 * 1000, { available: { lisa: false, ray: false } });
    assert.ok(h4.lines.length > 0 && h4.lines.every((l) => l.speaker === 'june'));
  });

  it('is deterministic for a seed and a clock', () => {
    const a = harness({ seed: 42 });
    const b = harness({ seed: 42 });
    for (const h of [a, b]) {
      h.scheduler.observeState(baseState());
      h.run(5 * 60 * 1000);
    }
    assert.deepEqual(a.lines, b.lines);
    assert.ok(a.lines.length > 0);
  });
});

describe('M6 family: scripted only, never the network', () => {
  it('runs a long busy session without touching fetch, XHR, storage or a model', () => {
    const calls = [];
    const saved = { fetch: globalThis.fetch, XMLHttpRequest: globalThis.XMLHttpRequest, WebSocket: globalThis.WebSocket };
    globalThis.fetch = (...args) => { calls.push(['fetch', args]); throw new Error('network is forbidden'); };
    globalThis.XMLHttpRequest = function XHR() { calls.push(['xhr']); throw new Error('network is forbidden'); };
    globalThis.WebSocket = function WS() { calls.push(['ws']); throw new Error('network is forbidden'); };
    try {
      const h = harness({ seed: 11 });
      h.scheduler.observeState(baseState());
      h.scheduler.observeState(baseState({ mood: 'STUFFED', plan: { guests: [{ id: 'g', name: 'Maya', dish: 'pie' }] } }));
      h.run(60000);
      h.scheduler.observeState(baseState({ mood: 'SHOOK', rollback: { detected: true, detected_at: 't' }, rollback_history: [{ restore_id: 'r' }] }));
      h.run(10 * 60 * 1000);
      assert.ok(h.lines.length > 5);
      assert.deepEqual(calls, []);
      const scripted = new Set(allScriptedLines());
      for (const l of h.lines) {
        if (l.kind === 'idle' || l.kind.startsWith('mood_') || l.kind === 'rollback') assert.ok(scripted.has(l.text), `unscripted line: ${l.text}`);
      }
    } finally {
      Object.assign(globalThis, saved);
    }
  });

  it('the module imports nothing and names no network or backend API', () => {
    const src = readFileSync(new URL('../dialogue/family.js', import.meta.url), 'utf8');
    const code = src.replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '');
    assert.doesNotMatch(code, /\bimport\b/);
    assert.doesNotMatch(code, /fetch|XMLHttpRequest|WebSocket|sendBeacon|EventSource|localStorage|sendChat|\/api\//);
  });

  it('the scene never sends a family line anywhere: it only renders it', () => {
    const scene = readFileSync(new URL('../scene/scene.js', import.meta.url), 'utf8');
    assert.match(scene, /createFamilyScheduler\(\)/);
    assert.doesNotMatch(scene, /sendChat|fetch\(/);
  });
});
