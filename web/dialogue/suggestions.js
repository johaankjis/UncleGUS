// web/dialogue/suggestions.js — M6 §2.1: the 3–4 suggested questions in Gus's dialogue box.
// Pure and DOM-free (tested in web/tests/dialogue.test.mjs). Chosen only from the polled
// /api/state: rollback, memory, mood and the dinner plan. Nothing is fabricated: a
// suggestion is only ever a question for the user to send through actions.sendChat.

export const MAX_SUGGESTIONS = 4;
export const MIN_SUGGESTIONS = 3;

export const FALLBACK_SUGGESTIONS = Object.freeze([
  "What's the plan for dinner?",
  'How are you feeling, Gus?',
  'Do you still remember Thanksgiving 2019?',
  'What are you thankful for this year?',
]);

function shortName(name) {
  const n = String(name || '').trim().replace(/\s+/g, ' ');
  return n.length > 24 ? `${n.slice(0, 23).trimEnd()}…` : n;
}

/**
 * Suggested questions, most relevant first.
 * @param {object|null} state raw /api/state
 * @returns {string[]} 3..4 distinct strings
 */
export function suggestQuestions(state) {
  const s = state && typeof state === 'object' ? state : {};
  const mood = typeof s.mood === 'string' ? s.mood : 'CONTENT';
  const rb = s.rollback && typeof s.rollback === 'object' ? s.rollback : {};
  const rolledBack = Boolean(rb.detected) || mood === 'SHOOK';
  const pastRestores = Array.isArray(s.rollback_history) ? s.rollback_history.length : 0;
  const plan = s.plan && typeof s.plan === 'object' ? s.plan : {};
  const guests = Array.isArray(plan.guests) ? plan.guests.filter((g) => g && typeof g === 'object') : [];
  const lessons = Array.isArray(s.lessons) ? s.lessons : [];

  const out = [];
  const add = (text) => {
    if (text && !out.includes(text)) out.push(text);
  };

  // 1. A rollback outranks everything: it is the reason the room just rewound.
  if (rolledBack) {
    add('What got erased?');
    add('What do you still remember?');
  }
  if (s.degraded) add('Is your memory working right now?');

  // 2. Mood (the body).
  if (mood === 'DROWSY') add('Wake up, Gus — are you with us?');
  else if (mood === 'GROGGY') add('Did you sleep well?');
  else if (mood === 'STUFFED') add('How is your stomach holding up?');
  else if (mood === 'HEATED') add("What's got you so worked up?");

  // 3. The dinner plan.
  if (guests.length === 0) {
    add('Who should we invite to dinner?');
  } else {
    const uninvited = guests.filter((g) => !(g.invite && g.invite.status === 'done'));
    const dishless = guests.find((g) => !(typeof g.dish === 'string' && g.dish.trim()));
    if (uninvited.length > 0) add('Send the invitations');
    else add('Did everyone get their invitation?');
    if (dishless && shortName(dishless.name)) add(`What should ${shortName(dishless.name)} bring?`);
    else add("Who's bringing what?");
  }

  // 4. Memory that outlived an earlier rewind.
  if (!rolledBack && pastRestores > 0) add('What did the last rewind erase?');
  if (lessons.length > 0) add('What have you learned so far?');

  for (const text of FALLBACK_SUGGESTIONS) {
    if (out.length >= MIN_SUGGESTIONS) break;
    add(text);
  }
  return out.slice(0, MAX_SUGGESTIONS);
}
