// web/tests/contract.test.mjs — M4B frozen contract (manager-owned).
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  CONTRACT_VERSION, PANEL_IDS, BODY_PAGES, HOTSPOTS, Z,
  createPanelController, createAppStore,
} from '../app/contract.js';
import { mapStateToViewModel } from '../state_view.js';

describe('M4B contract: constants', () => {
  it('pins version, panels and the six required hotspot mappings', () => {
    assert.equal(CONTRACT_VERSION, 'm4b-1');
    assert.deepEqual([...PANEL_IDS], ['chat', 'memory', 'body', 'clock', 'planning']);
    assert.deepEqual([...BODY_PAGES], ['stomach', 'temper', 'heartbeat']);
    const map = Object.fromEntries(Object.entries(HOTSPOTS).map(([k, v]) => [k, [v.panel, v.page ?? null]]));
    assert.deepEqual(map, {
      gus: ['chat', null], notebook: ['memory', null], pie: ['body', 'stomach'],
      fireplace: ['body', 'temper'], clock: ['clock', null], table: ['planning', null],
    });
    for (const h of Object.values(HOTSPOTS)) assert.ok(PANEL_IDS.includes(h.panel));
    assert.ok(Z.book > Z.hud && Z.vhs > Z.book);
  });
});

describe('M4B contract: PanelController', () => {
  it('opens one panel at a time, switches pages, closes, toggles and rejects unknown ids', () => {
    const p = createPanelController();
    const events = [];
    const unsub = p.subscribe((ev, snap) => events.push([ev.type, ev.panelId, ev.page, snap && snap.panelId]));
    assert.equal(p.getOpen(), null);
    assert.equal(p.open('nope'), false);
    assert.equal(p.open('body', { source: 'hotspot' }), true);
    assert.deepEqual(p.getOpen(), { panelId: 'body', page: 'stomach', source: 'hotspot' });
    p.open('body', { page: 'temper', source: 'hotspot' });
    p.open('chat');
    p.setPage('x');
    p.close();
    p.close();
    assert.equal(p.toggle('memory'), true);
    assert.equal(p.toggle('memory'), false);
    unsub();
    p.open('clock');
    assert.deepEqual(events, [
      ['open', 'body', 'stomach', 'body'],
      ['page', 'body', 'temper', 'body'],
      ['open', 'chat', null, 'chat'],
      ['page', 'chat', 'x', 'chat'],
      ['close', 'chat', 'x', null],
      ['open', 'memory', null, 'memory'],
      ['close', 'memory', null, null],
    ]);
    assert.equal(p.getOpen().panelId, 'clock');
  });

  it('a throwing listener does not break other listeners', () => {
    const p = createPanelController();
    let seen = 0;
    const origError = console.error;
    console.error = () => {};
    try {
      p.subscribe(() => { throw new Error('boom'); });
      p.subscribe(() => { seen += 1; });
      p.open('chat');
    } finally {
      console.error = origError;
    }
    assert.equal(seen, 1);
  });
});

describe('M4B contract: AppStore', () => {
  it('maps state to a view model and emits typed events', () => {
    const s = createAppStore({ mapViewModel: mapStateToViewModel });
    const evs = [];
    s.subscribe((e) => evs.push(e.type));
    assert.equal(s.getState(), null);
    s._setState({ mood: 'HEATED', vitals: { stomach: 0.5, temper: 0.9, heartbeat: 0.3 } });
    assert.equal(s.getViewModel().mood, 'HEATED');
    s._setHistory([{ id: 'a' }]);
    assert.deepEqual(s.getHistory(), [{ id: 'a' }]);
    s.getHistory().push('mutate');
    assert.equal(s.getHistory().length, 1, 'history is copied');
    s._setConnection({ state: 'online' });
    s._setConnection({ state: 'online' }); // unchanged -> no event
    s._setSending(true);
    s._setSending(true); // unchanged -> no event
    s._fx('rewind', 'mock');
    assert.deepEqual(evs, ['state', 'history', 'connection', 'sending', 'fx']);
    assert.equal(s.isSending(), true);
    assert.equal(s.getConnection().state, 'online');
  });
});
