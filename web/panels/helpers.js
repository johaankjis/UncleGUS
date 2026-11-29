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
  if (msg && msg.recovered) classes.push('is-recovered');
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

/** Invite status chip for one guest (M3B): label + chip state. */
export function inviteChip(invite) {
  if (!invite || typeof invite !== 'object') {
    return { state: 'none', label: 'not invited yet' };
  }
  const at = typeof invite.at === 'string' ? invite.at : null;
  switch (invite.status) {
    case 'done':
      return at
        ? { state: 'done', label: `sent ${formatIsoTime(at)}` }
        : { state: 'done', label: 'sent' };
    case 'started':
      return { state: 'human', label: 'needs a human' };
    case 'failed':
      return { state: 'failed', label: 'failed' };
    default:
      return { state: 'none', label: 'not invited yet' };
  }
}

/** One honest line for a POST /api/invites/send result row (M3B). */
export function inviteResultLine(result) {
  const r = result && typeof result === 'object' ? result : {};
  const name = typeof r.name === 'string' && r.name ? r.name : (r.guest_id || 'guest');
  switch (r.status) {
    case 'sent':
      return r.at
        ? `${name}: invite sent (${formatIsoTime(r.at)})`
        : `${name}: invite sent`;
    case 'already_done':
      return r.at
        ? `${name}: already sent earlier (${formatIsoTime(r.at)}) — no second mail`
        : `${name}: already sent earlier — no second mail`;
    case 'needs_human':
      return `${name}: needs a human — an earlier attempt never finished`;
    case 'failed':
      return `${name}: failed${r.detail ? ` (${r.detail})` : ''}`;
    case 'skipped':
      return `${name}: skipped — no email address`;
    case 'unavailable':
      return `${name}: not sent — external memory unreachable`;
    default:
      return `${name}: ${r.status || 'unknown'}`;
  }
}

/** Lines describing one stored restore record (M3B memory book, permanent). */
export function restoreCardLines(rec) {
  const r = rec && typeof rec === 'object' ? rec : {};
  const lines = [];
  const detected = formatIsoTime(r.detected_at);
  lines.push(detected !== '—' ? `Rewound at ${detected}` : 'A rewind was detected.');
  const from = Number(r.from_seq);
  const to = Number(r.to_seq);
  if (Number.isFinite(from) && Number.isFinite(to)) {
    const count = Number.isFinite(Number(r.lost_count)) ? Number(r.lost_count) : to - from + 1;
    lines.push(`Erased events ${from}–${to} (${count} event${count === 1 ? '' : 's'}).`);
  }
  const kinds = Array.isArray(r.lost_kinds) ? r.lost_kinds.filter((k) => typeof k === 'string') : [];
  if (kinds.length) {
    const counts = {};
    for (const k of kinds) counts[k] = (counts[k] || 0) + 1;
    const parts = Object.entries(counts).map(
      ([k, n]) => `${n} ${k.replace(/_/g, ' ')}${n === 1 ? '' : 's'}`);
    lines.push(`What was lost: ${parts.join(', ')}.`);
  } else {
    lines.push('Nothing he cared about was named.');
  }
  if (typeof r.restore_id === 'string' && r.restore_id) lines.push(`Restore: ${r.restore_id}`);
  if (r.diverged) lines.push('The timelines forked before the rewind.');
  return lines;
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
 * Derived view for the planning book. Renders `plan.guests` EXACTLY as the
 * API returns them (M3B: real guests, masked emails, invite chips from the
 * durable ledger). Missing values become '—' or honest empty-state strings;
 * nothing is invented.
 */
export function planningView(raw) {
  const plan = raw && typeof raw === 'object' && raw.plan && typeof raw.plan === 'object' ? raw.plan : {};
  const guests = Array.isArray(plan.guests) ? plan.guests.filter((g) => g && typeof g === 'object') : [];
  const family = raw && Array.isArray(raw.family) ? raw.family.filter((f) => f && typeof f === 'object') : [];
  const delivery = plan.delivery === 'resend' ? 'resend' : 'mock';
  return {
    hasState: Boolean(raw),
    guests,
    guestRows: guests.map((g) => ({
      id: typeof g.id === 'string' ? g.id : '',
      name: typeof g.name === 'string' ? g.name : 'Guest',
      dish: typeof g.dish === 'string' ? g.dish : '',
      emailMasked: typeof g.email === 'string' ? g.email : null,
      invite: g.invite && typeof g.invite === 'object' ? g.invite : null,
      chip: inviteChip(g.invite),
    })),
    delivery,
    isMockDelivery: delivery !== 'resend',
    eventYear: Number.isFinite(Number(plan.event_year)) ? Number(plan.event_year) : 2026,
    updated_at: typeof plan.updated_at === 'string' ? plan.updated_at : null,
    family,
    guestCount: guests.length,
    familyCount: family.length,
    guestsEmptyText: 'No guests on the list yet. Add a name below and Gus will keep the seat warm.',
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