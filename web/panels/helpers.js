// web/panels/helpers.js — pure, DOM-free logic for the book overlays (Worker B).
//
// Everything here is testable in plain node (`web/tests/panels.test.mjs`):
// view mapping, page navigation order, empty-state decisions, message
// rendering classes. No DOM imports allowed in this file.
//
// Contract notes:
//  - vm comes from store.getViewModel() (web/state_view.js mapStateToViewModel)
//  - raw comes from store.getState() (GET /api/state)
//  - connection comes from store.getConnection()
//  - The helpers never fabricate data: missing values become '—' or an
//    honest empty-state string.

import { BODY_PAGES, PANEL_IDS } from '../app/contract.js';
import { formatIsoTime, MOOD_META } from '../state_view.js';

/** One place for book titles + short (ribbon) labels. Must cover every PANEL_ID. */
export const BOOK_META = Object.freeze({
  chat: Object.freeze({
    title: 'Table Talk',
    ribbon: 'Chat',
    subtitle: 'Say it across the table — Gus answers.',
  }),
  memory: Object.freeze({
    title: "Gus's Notebook",
    ribbon: 'Memory',
    subtitle: 'The ledger that survives the rewind.',
  }),
  body: Object.freeze({
    title: 'How the Ol’ Boy Feels',
    ribbon: 'Body',
    subtitle: 'Vitals of the machine he calls home.',
  }),
  clock: Object.freeze({
    title: 'The Grandfather Clock',
    ribbon: 'Clock',
    subtitle: 'Uptime, naps and the hour of the pie.',
  }),
  planning: Object.freeze({
    title: 'The Dinner Plan',
    ribbon: 'Plan',
    subtitle: 'Seating, dishes, and who’s bringing what.',
  }),
});

/** Labels for the body book's page tabs (indexed by BODY_PAGES order). */
export const BODY_PAGE_META = Object.freeze({
  stomach: Object.freeze({ label: 'Stomach', tab: 'Stomach' }),
  temper: Object.freeze({ label: 'Temper', tab: 'Temper' }),
  heartbeat: Object.freeze({ label: 'Heartbeat', tab: 'Heart' }),
});

/** Quick prompts offered as chips in the chat book. */
export const QUICK_PROMPTS = Object.freeze([
  'Who is bringing the pie this year?',
  'How is your stomach feeling after that turkey?',
  'Do you still remember Thanksgiving 2019?',
]);

export const CHAT_MAX_CHARS = 2000;

/** True when `id` is one of the body book pages. */
export function isBodyPage(id) {
  return BODY_PAGES.includes(id);
}

/**
 * Next (or previous) body page with wrap-around, e.g.
 * bodyPageStep('heartbeat', +1) -> 'stomach'. Unknown pages return null.
 */
export function bodyPageStep(page, step = 1) {
  const idx = BODY_PAGES.indexOf(page);
  if (idx === -1) return null;
  const n = BODY_PAGES.length;
  const k = ((step % n) + n) % n;
  return BODY_PAGES[(idx + k) % n];
}

/** CSS classes for one normalized chat message row (never user content). */
export function messageClasses(msg) {
  const role = msg && msg.role === 'user' ? 'user' : 'gus';
  const classes = ['chat-row', `role-${role}`];
  if (msg && msg.pending) classes.push('is-pending');
  if (msg && msg.lost) classes.push('is-lost');
  return classes;
}

/** Character-counter state for the chat input. */
export function counterState(rawText) {
  const len = typeof rawText === 'string' ? rawText.length : 0;
  return {
    text: `${len} / ${CHAT_MAX_CHARS}`,
    nearLimit: len >= CHAT_MAX_CHARS * 0.9 && len <= CHAT_MAX_CHARS,
    overLimit: len > CHAT_MAX_CHARS,
  };
}

/** Human label for a poll mode (web/scheduler.js decidePollAction().mode). */
export function pollModeLabel(mode) {
  if (!mode) return '—';
  return {
    active: 'Watching the table (every 1.5s)',
    idle_slow: 'Drowsing between bites (15s)',
    idle_stopped: 'Paused — the table went quiet',
    drowsy_paused: 'Zzz — paused for the nap',
    hidden: 'Paused — window hidden',
    backoff: 'Backing off after a hiccup',
  }[mode] || String(mode);
}

/** One line of flavor for a vital's tone (calm / warning / critical). */
export function toneLine(tone) {
  return {
    calm: 'Smooth as gravy. Nothing to see here.',
    warning: 'Raised eyebrow territory. He’s noticed.',
    critical: 'Somebody check on him. Really.',
  }[tone] || 'Holding steady.';
}

/** True when the user is (close enough) at the bottom of a scrolled list. */
export function isNearBottom(scrollTop, scrollHeight, clientHeight, threshold = 48) {
  return scrollTop + clientHeight >= scrollHeight - threshold;
}

/**
 * Derived view for the clock book. `raw` is GET /api/state (may be null),
 * `vm` is the view model (may be null before the first poll),
 * `connection` is store.getConnection().
 */
export function clockView(raw, vm, connection) {
  const hasState = Boolean(vm);
  const mood = hasState ? vm.mood : null;
  const isDrowsy = hasState && (vm.isDrowsy || mood === 'GROGGY');
  const sleepLabel = !hasState
    ? '—'
    : mood === 'DROWSY'
      ? 'Food coma on the couch. Zzz.'
      : mood === 'GROGGY'
        ? 'Just woke up, blinking at the pie.'
        : 'Awake at the table.';
  const pollMode = connection ? connection.pollMode : null;
  return {
    hasState,
    uptime: hasState ? vm.uptimeText : '—',
    awakeSince: hasState ? vm.awakeSinceText : '—',
    lastWake: hasState ? vm.wakeText : '—',
    serverTime: hasState ? vm.serverTimeText : '—',
    lastChat: formatIsoTime(raw && raw.last_chat_at),
    sleepLabel,
    pollLabel: pollModeLabel(pollMode),
    connectionLabel: connection && connection.label ? connection.label : '—',
    isMock: Boolean(connection && connection.isMock),
    showWake:
      (hasState && vm.isDrowsy) ||
      pollMode === 'drowsy_paused' ||
      pollMode === 'idle_stopped',
  };
}

/**
 * Derived view for the planning book. Renders `plan.guests` and `family`
 * EXACTLY as the API returns them; both are empty arrays today, so the
 * honest empty states come from here.
 */
export function planningView(raw) {
  const plan = raw && typeof raw === 'object' && raw.plan && typeof raw.plan === 'object' ? raw.plan : {};
  const guests = Array.isArray(plan.guests) ? plan.guests.filter((g) => g && typeof g === 'object') : [];
  const family = raw && Array.isArray(raw.family) ? raw.family.filter((f) => f && typeof f === 'object') : [];
  return {
    hasState: Boolean(raw),
    guests,
    guestRows: guests.map((g) => ({
      name: typeof g.name === 'string' ? g.name : 'Guest',
      dish: typeof g.dish === 'string' ? g.dish : '',
      invited: Boolean(g.invited),
    })),
    family,
    guestCount: guests.length,
    familyCount: family.length,
    guestsEmptyText: 'No guests on the list yet — the planning tools arrive later. The table is set and waiting.',
    familyEmptyText: 'Just Gus at this table for now. The other Sprites are a twinkle in the roadmap.',
  };
}

/** Sanity: BOOK_META covers every PANEL_ID (checked in tests, used by panels.js). */
export function hasBookMetaFor(id) {
  return PANEL_IDS.includes(id) && Boolean(BOOK_META[id]);
}

/** Mood badge text with a safe fallback (vm.moodMeta may be missing pre-poll). */
export function moodBadgeText(vm) {
  return vm && vm.moodMeta ? vm.moodMeta.badgeText : '—';
}

/** mood + reason line used by the body book's right page. */
export function moodReasonText(vm) {
  return vm ? vm.moodReason : '—';
}

export { MOOD_META };