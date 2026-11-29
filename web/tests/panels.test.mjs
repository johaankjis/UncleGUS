// web/tests/panels.test.mjs — Worker B (M4B) tests for web/panels/helpers.js.
//
// Pure, DOM-free logic only: book metadata coverage, body page navigation
// order, chat message classes, char counter, clock/planning view mapping,
// empty-state decisions and autoscroll stickiness. The DOM modules
// (panels.js, book_*.js) are exercised in the real browser check.

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { BODY_PAGES, PANEL_IDS, HOTSPOTS, createPanelController, createAppStore } from '../app/contract.js';
import { mapStateToViewModel } from '../state_view.js';
import {
  BOOK_META,
  BODY_PAGE_META,
  QUICK_PROMPTS,
  CHAT_MAX_CHARS,
  bodyPageStep,
  isBodyPage,
  messageClasses,
  counterState,
  pollModeLabel,
  toneLine,
  isNearBottom,
  clockView,
  planningView,
  hasBookMetaFor,
} from '../panels/helpers.js';

function sampleState(overrides = {}) {
  return {
    mood: 'CONTENT',
    mood_reason: "Belly's fine, temper's fine. Pass the gravy.",
    vitals: { stomach: 0.31, temper: 0.08, heartbeat: 0.4 },
    raw: {
      cpu_pct: 8.0,
      mem_pct: 40.1,
      disk_pct: 31.0,
      pantry_pct: 12.0,
      stomach_pct: 31.0,
      uptime_s: 5321.4,
    },
    activity: 'at_table',
    speech: 'Pass the gravy.',
    awake_since: '2026-11-28T18:02:10Z',
    last_wake: { kind: 'warm', slept_s: 840 },
    last_chat_at: '2026-11-28T18:20:00Z',
    brain: { mode: 'canned', model: null },
    seq: 41,
    rollback: { detected: false, detected_at: null, lost: [], restore_id: null },
    plan: { guests: [] },
    lessons: [],
    degraded: false,
    family: [],
    server_time: '2026-11-28T18:25:00Z',
    ...overrides,
  };
}

describe('panels: book metadata', () => {
  it('covers every PANEL_ID with title + ribbon label', () => {
    for (const id of PANEL_IDS) {
      assert.ok(hasBookMetaFor(id), `missing BOOK_META for ${id}`);
      assert.ok(typeof BOOK_META[id].title === 'string' && BOOK_META[id].title.length > 0);
      assert.ok(typeof BOOK_META[id].ribbon === 'string' && BOOK_META[id].ribbon.length > 0);
    }
  });

  it('labels every body page', () => {
    for (const page of BODY_PAGES) {
      assert.ok(BODY_PAGE_META[page], `missing BODY_PAGE_META for ${page}`);
      assert.ok(typeof BODY_PAGE_META[page].tab === 'string');
    }
  });

  it('hotspot pages are valid body pages', () => {
    for (const h of Object.values(HOTSPOTS)) {
      if (h.page != null) assert.ok(isBodyPage(h.page), `hotspot page ${h.page} is not a body page`);
    }
  });
});

describe('panels: body page navigation', () => {
  it('steps forward with wrap-around in BODY_PAGES order', () => {
    assert.equal(bodyPageStep('stomach', 1), 'temper');
    assert.equal(bodyPageStep('temper', 1), 'heartbeat');
    assert.equal(bodyPageStep('heartbeat', 1), 'stomach');
  });

  it('steps backward with wrap-around', () => {
    assert.equal(bodyPageStep('heartbeat', -1), 'temper');
    assert.equal(bodyPageStep('stomach', -1), 'heartbeat');
  });

  it('returns null for unknown pages and survives big steps', () => {
    assert.equal(bodyPageStep('nope', 1), null);
    assert.equal(bodyPageStep('stomach', 12), 'stomach'); // full cycle
    assert.equal(bodyPageStep('temper', -10), 'stomach'); // 10 back = 1 back (mod 3)
  });

  it('isBodyPage accepts only the three body pages', () => {
    assert.ok(isBodyPage('stomach') && isBodyPage('temper') && isBodyPage('heartbeat'));
    assert.ok(!isBodyPage('chat') && !isBodyPage('') && !isBodyPage(null));
  });
});

describe('panels: chat helpers', () => {
  it('messageClasses marks roles, pending and lost', () => {
    assert.deepEqual(messageClasses({ role: 'gus' }), ['chat-row', 'role-gus']);
    assert.deepEqual(messageClasses({ role: 'user' }), ['chat-row', 'role-user']);
    assert.deepEqual(
      messageClasses({ role: 'user', pending: true }),
      ['chat-row', 'role-user', 'is-pending'],
    );
    assert.deepEqual(
      messageClasses({ role: 'gus', lost: true }),
      ['chat-row', 'role-gus', 'is-lost'],
    );
  });

  it('counterState tracks the 1..2000 budget', () => {
    assert.equal(counterState('').text, `0 / ${CHAT_MAX_CHARS}`);
    assert.equal(counterState('hello').text, `5 / ${CHAT_MAX_CHARS}`);
    assert.equal(counterState('x'.repeat(180)).nearLimit, false);
    assert.equal(counterState('x'.repeat(1900)).nearLimit, true);
    assert.equal(counterState('x'.repeat(1900)).overLimit, false);
    assert.equal(counterState('x'.repeat(2001)).overLimit, true);
    assert.equal(counterState(null).text, `0 / ${CHAT_MAX_CHARS}`);
  });

  it('quick prompts are three short strings within the budget', () => {
    assert.equal(QUICK_PROMPTS.length, 3);
    for (const p of QUICK_PROMPTS) {
      assert.equal(typeof p, 'string');
      assert.ok(p.length >= 1 && p.length <= CHAT_MAX_CHARS);
    }
  });
});

describe('panels: clock view', () => {
  it('shows honest dashes before the first poll', () => {
    const view = clockView(null, null, { state: 'connecting', label: 'Connecting…', pollMode: null, isMock: false });
    assert.equal(view.hasState, false);
    assert.equal(view.uptime, '—');
    assert.equal(view.awakeSince, '—');
    assert.equal(view.lastWake, '—');
    assert.equal(view.serverTime, '—');
    assert.equal(view.lastChat, '—');
    assert.equal(view.showWake, false);
    assert.equal(view.connectionLabel, 'Connecting…');
  });

  it('maps uptime, wake and last chat from the view model', () => {
    const raw = sampleState();
    const vm = mapStateToViewModel(raw);
    const view = clockView(raw, vm, { state: 'live', label: 'Live on Sprite', pollMode: 'active', isMock: false });
    assert.equal(view.uptime, '1h 28m'); // 5321s
    assert.equal(view.lastWake, 'Warm wake (slept 14m)'); // 840s
    assert.equal(view.lastChat, '2026-11-28 18:20:00Z');
    assert.equal(view.serverTime, '2026-11-28 18:25:00Z');
    assert.equal(view.sleepLabel, 'Awake at the table.');
    assert.equal(view.pollLabel, 'Watching the table (every 1.5s)');
    assert.equal(view.showWake, false);
  });

  it('shows the wake button for DROWSY or paused polling', () => {
    const drowsy = sampleState({ mood: 'DROWSY' });
    const vmDrowsy = mapStateToViewModel(drowsy);
    assert.equal(clockView(drowsy, vmDrowsy, { pollMode: 'drowsy_paused' }).showWake, true);
    assert.equal(clockView(drowsy, vmDrowsy, { pollMode: 'active' }).showWake, true); // isDrowsy alone

    const content = sampleState();
    const vmContent = mapStateToViewModel(content);
    assert.equal(clockView(content, vmContent, { pollMode: 'idle_stopped' }).showWake, true);
    assert.equal(clockView(content, vmContent, { pollMode: 'active' }).showWake, false);
  });

  it('labels a drowsy nap and a groggy wake', () => {
    const drowsy = mapStateToViewModel(sampleState({ mood: 'DROWSY' }));
    assert.match(clockView(null, drowsy, null).sleepLabel, /Food coma/);
    const groggy = mapStateToViewModel(sampleState({ mood: 'GROGGY' }));
    assert.match(clockView(null, groggy, null).sleepLabel, /Just woke up/);
  });

  it('pollModeLabel covers every scheduler mode', () => {
    for (const mode of ['active', 'idle_slow', 'idle_stopped', 'drowsy_paused', 'hidden', 'backoff']) {
      assert.ok(pollModeLabel(mode).length > 1);
    }
    assert.equal(pollModeLabel(null), '—');
    assert.equal(pollModeLabel('weird'), 'weird');
  });
});

describe('panels: planning view', () => {
  it('renders the honest empty state for empty guests and family', () => {
    const view = planningView(sampleState());
    assert.equal(view.hasState, true);
    assert.deepEqual(view.guests, []);
    assert.deepEqual(view.family, []);
    assert.equal(view.guestCount, 0);
    assert.equal(view.familyCount, 0);
    assert.match(view.guestsEmptyText, /No guests on the list yet/);
    assert.match(view.familyEmptyText, /Gus/);
  });

  it('maps guests exactly as the API returns them', () => {
    const view = planningView(sampleState({
      plan: {
        guests: [
          { id: 'aunt-lisa', name: 'Aunt Lisa', dish: 'stuffing',
            email: 'l***@example.com', invite: { status: 'done', at: '2026-11-28T18:20:00Z' } },
          { id: 'cousin-greg', name: 'Cousin Greg', dish: '',
            email: null, invite: null },
        ],
        delivery: 'mock',
        event_year: 2026,
        updated_at: '2026-11-28T18:00:00Z',
      },
      family: [{ name: 'Grandma', sprite: 'uncle-gma' }],
    }));
    assert.deepEqual(view.guestRows[0], {
      id: 'aunt-lisa', name: 'Aunt Lisa', dish: 'stuffing',
      emailMasked: 'l***@example.com',
      invite: { status: 'done', at: '2026-11-28T18:20:00Z' },
      chip: { state: 'done', label: 'sent 2026-11-28 18:20:00Z' },
    });
    assert.equal(view.guestRows[1].name, 'Cousin Greg');
    assert.deepEqual(view.guestRows[1].chip, { state: 'none', label: 'not invited yet' });
    assert.equal(view.familyCount, 1);
    assert.equal(view.delivery, 'mock');
    assert.equal(view.isMockDelivery, true);
    assert.equal(view.eventYear, 2026);
  });

  it('is honest about a missing state', () => {
    const view = planningView(null);
    assert.equal(view.hasState, false);
    assert.deepEqual(view.guests, []);
  });
});

describe('panels: small pure helpers', () => {
  it('toneLine flavors each tone', () => {
    assert.match(toneLine('calm'), /gravy/i);
    assert.match(toneLine('warning'), /eyebrow/i);
    assert.match(toneLine('critical'), /check on him/i);
    assert.ok(toneLine('nonsense').length > 0);
  });

  it('isNearBottom decides autoscroll stickiness', () => {
    assert.equal(isNearBottom(850, 900, 48), true);       // exactly at the bottom
    assert.equal(isNearBottom(810, 900, 48), true);       // within the threshold
    assert.equal(isNearBottom(700, 900, 48), false);      // reader scrolled up
    assert.equal(isNearBottom(0, 900, 48, 0), false);
    assert.equal(isNearBottom(852, 900, 48), true);       // slight overscroll still sticks
  });
});

describe('panels: contract integration (pure)', () => {
  it('one book at a time: open/switch/close events reach the panels module', () => {
    const panels = createPanelController();
    const events = [];
    panels.subscribe((ev) => events.push([ev.type, ev.panelId, ev.page]));
    assert.equal(panels.open('chat', { source: 'hotspot' }), true);
    assert.equal(panels.open('memory', { source: 'panel' }), true); // switches, no close event
    panels.setPage('stomach'); // controller allows it; panels.js guards with showPage
    panels.close();
    assert.deepEqual(events, [
      ['open', 'chat', null],
      ['open', 'memory', null],
      ['page', 'memory', 'stomach'],
      ['close', 'memory', 'stomach'],
    ]);
  });

  it('body open events carry the requested page and page events wrap books', () => {
    const panels = createPanelController();
    const events = [];
    panels.subscribe((ev) => events.push([ev.type, ev.page]));
    panels.open('body', { page: 'temper', source: 'hotspot' });
    panels.setPage('heartbeat');
    panels.setPage('stomach');
    assert.deepEqual(events, [
      ['open', 'temper'],
      ['page', 'heartbeat'],
      ['page', 'stomach'],
    ]);
  });

  it('store events replay the shapes the books refresh on', () => {
    const store = createAppStore({ mapViewModel: mapStateToViewModel });
    const seen = [];
    store.subscribe((ev) => seen.push(ev.type));
    store._setState(sampleState());
    store._setHistory([{ role: 'gus', text: 'hi', ts: '2026-11-28T18:00:00Z', mood: 'CONTENT', source: 'canned' }]);
    store._setSending(true);
    store._setSending(false);
    assert.deepEqual(seen, ['state', 'history', 'sending', 'sending']);
    assert.equal(store.isSending(), false);
    assert.equal(store.getHistory().length, 1);
    assert.equal(store.getViewModel().mood, 'CONTENT');
  });
});