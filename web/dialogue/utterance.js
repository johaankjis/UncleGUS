// web/dialogue/utterance.js — M6 §2.3: what Gus is saying, keyed by a stable identity.
// Pure and DOM-free (tested in web/tests/utterance.test.mjs).
//
// The room bubble used to re-type `state.speech` on every poll: the mood line carries
// live numbers ("Temper's at 73%"), so the text changed poll after poll and the
// typewriter restarted forever. An utterance is now identified from state the backend
// already sends (no new fields):
//
//   a chat reply : `chat|<last_chat_at>|<speech>`   (speech differs from mood_reason)
//   a mood line  : `mood|<MOOD>|<rollback detected_at or ''>`  (never the text: it
//                  contains percentages that change between polls)
//
// Each key is spoken once. Identical polls, a panel reopening or the tab regaining
// focus never replay it.

export const BUBBLE_MIN_MS = 4000;
export const BUBBLE_MAX_MS = 10000;
/** A chat reply older than this on the very first poll is history, not live speech. */
export const STALE_CHAT_MS = 30000;

const MOOD_KEYS = ['CONTENT', 'STUFFED', 'HEATED', 'DROWSY', 'GROGGY', 'SHOOK'];

function parseTime(iso) {
  if (typeof iso !== 'string' || !iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : t;
}

/**
 * The utterance in a raw /api/state object, or null when there is nothing to say.
 * `fallbackText` is used when the state has no speech (the view model's default line).
 */
export function utteranceFromState(state, fallbackText = '') {
  if (!state || typeof state !== 'object') return null;
  const mood = MOOD_KEYS.includes(state.mood) ? state.mood : 'CONTENT';
  const speech = typeof state.speech === 'string' ? state.speech.trim() : '';
  const moodReason = typeof state.mood_reason === 'string' ? state.mood_reason.trim() : '';
  const lastChatAt = typeof state.last_chat_at === 'string' && state.last_chat_at ? state.last_chat_at : null;

  if (speech && lastChatAt && speech !== moodReason) {
    const chatAt = parseTime(lastChatAt);
    const serverAt = parseTime(state.server_time);
    return {
      key: `chat|${lastChatAt}|${speech}`,
      kind: 'chat',
      text: speech,
      mood,
      ageMs: chatAt !== null && serverAt !== null ? Math.max(0, serverAt - chatAt) : null,
    };
  }

  const text = speech || moodReason || String(fallbackText || '').trim();
  if (!text) return null;
  const rb = state.rollback && typeof state.rollback === 'object' ? state.rollback : {};
  const rollbackMark = rb.detected && typeof rb.detected_at === 'string' ? rb.detected_at : '';
  return { key: `mood|${mood}|${rollbackMark}`, kind: 'mood', text, mood, ageMs: null };
}

/** How long a line stays on screen: scales with its length, 4 s .. 10 s. */
export function readingDurationMs(text) {
  const len = String(text || '').trim().length;
  return Math.min(BUBBLE_MAX_MS, Math.max(BUBBLE_MIN_MS, 2200 + len * 52));
}

/**
 * Remembers which utterance was already spoken.
 *
 *   observe(state, { suppressed, fallbackText }) -> { speak, utterance }
 *
 * `speak` is true exactly once per utterance key. While `suppressed` (the dialogue box
 * or a book is showing the conversation) a new utterance is consumed silently, so it
 * is not replayed in the room when the panel closes. On the first observation an old
 * chat reply (see STALE_CHAT_MS) is consumed silently too: a page load never replays
 * a reply from the past.
 */
export function createUtteranceTracker({ staleChatMs = STALE_CHAT_MS } = {}) {
  let lastKey = null;
  let observed = false;

  return {
    observe(state, { suppressed = false, fallbackText = '' } = {}) {
      const utterance = utteranceFromState(state, fallbackText);
      if (!utterance) return { speak: false, utterance: null };
      const first = !observed;
      observed = true;
      if (utterance.key === lastKey) return { speak: false, utterance };
      lastKey = utterance.key;
      if (suppressed) return { speak: false, utterance };
      if (first && utterance.kind === 'chat' && (utterance.ageMs === null || utterance.ageMs > staleChatMs)) {
        return { speak: false, utterance };
      }
      return { speak: true, utterance };
    },
    getLastKey: () => lastKey,
  };
}
