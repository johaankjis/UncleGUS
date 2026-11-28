// web/scheduler.js
// Pure polling & backoff rules per M1_CONTRACT.md ("Frontend polling" section):
// - Poll GET /api/state every 1.5 s while active.
// - Stop when the tab is hidden; resume on visible.
// - Mood DROWSY => stop polling, show "Zzz, click to wake"; a click or keypress resumes.
// - No input for 3 min => every 15 s; stop at 5 min until input.
// - Request fails or takes > 4 s => dimmed "Gus is getting up..." state, retry with backoff (max 15 s).

export const POLL_ACTIVE_MS = 1500;
export const POLL_SLOW_IDLE_MS = 15000;
export const IDLE_SLOW_THRESHOLD_MS = 3 * 60 * 1000; // 3 minutes (180,000 ms)
export const IDLE_STOP_THRESHOLD_MS = 5 * 60 * 1000; // 5 minutes (300,000 ms)
export const SLOW_REQUEST_THRESHOLD_MS = 4000; // > 4 s triggers dimmed state & backoff
export const MAX_BACKOFF_MS = 15000; // max 15 s backoff

/**
 * Compute retry backoff delay in ms for consecutive failure/slow count (1-indexed).
 * Base 2000ms * 2^(attempt-1), capped at MAX_BACKOFF_MS (15000ms).
 * attempt <= 0 returns POLL_ACTIVE_MS (1500ms).
 */
export function computeBackoffMs(consecutiveFailures) {
  const n = Number(consecutiveFailures);
  if (!Number.isFinite(n) || n <= 0) {
    return POLL_ACTIVE_MS;
  }
  const raw = 2000 * Math.pow(2, Math.min(n - 1, 10));
  return Math.min(MAX_BACKOFF_MS, Math.round(raw));
}

/**
 * Pure decision function for polling schedule & UI banner state.
 *
 * @param {object} params
 * @param {boolean} params.isHidden - Document is hidden (`document.hidden`)
 * @param {string} params.mood - Current Gus mood ('CONTENT', 'DROWSY', etc.)
 * @param {boolean} params.drowsyPaused - True when DROWSY has paused polling and user hasn't clicked/typed to wake yet
 * @param {number} params.idleMs - Milliseconds since last user input (click/keydown/touch/chat)
 * @param {number} params.consecutiveFailures - Count of consecutive failed or slow (>4s) requests
 * @returns {{
 *   shouldPoll: boolean,
 *   delayMs: number | null,
 *   mode: 'active' | 'idle_slow' | 'idle_stopped' | 'drowsy_paused' | 'hidden' | 'backoff',
 *   bannerText: string | null,
 *   isGettingUp: boolean
 * }}
 */
export function decidePollAction({
  isHidden = false,
  mood = 'CONTENT',
  drowsyPaused = false,
  idleMs = 0,
  consecutiveFailures = 0,
} = {}) {
  // 1. Tab hidden => stop polling immediately
  if (isHidden) {
    return {
      shouldPoll: false,
      delayMs: null,
      mode: 'hidden',
      bannerText: null,
      isGettingUp: false,
    };
  }

  // 2. Mood DROWSY (and not just woken by user click/keypress) => stop polling, show "Zzz, click to wake"
  if (mood === 'DROWSY' && drowsyPaused) {
    return {
      shouldPoll: false,
      delayMs: null,
      mode: 'drowsy_paused',
      bannerText: 'Zzz, click to wake',
      isGettingUp: false,
    };
  }

  // 3. No input for >= 5 minutes => stop polling until user input
  if (idleMs >= IDLE_STOP_THRESHOLD_MS) {
    return {
      shouldPoll: false,
      delayMs: null,
      mode: 'idle_stopped',
      bannerText: 'Polling paused after 5m idle — click or press any key to check on Gus',
      isGettingUp: false,
    };
  }

  // 4. Request failed or took > 4s => dimmed "Gus is getting up..." state with backoff (max 15s)
  if (consecutiveFailures > 0) {
    const backoffDelay = computeBackoffMs(consecutiveFailures);
    // If also idle >= 3 min, never poll faster than the slow idle interval
    const delayMs = idleMs >= IDLE_SLOW_THRESHOLD_MS
      ? Math.max(backoffDelay, POLL_SLOW_IDLE_MS)
      : backoffDelay;
    return {
      shouldPoll: true,
      delayMs,
      mode: 'backoff',
      bannerText: 'Gus is getting up...',
      isGettingUp: true,
    };
  }

  // 5. No input for >= 3 minutes (and < 5 minutes) => poll every 15s
  if (idleMs >= IDLE_SLOW_THRESHOLD_MS) {
    return {
      shouldPoll: true,
      delayMs: POLL_SLOW_IDLE_MS,
      mode: 'idle_slow',
      bannerText: 'Quiet in the dining room (polling every 15s)',
      isGettingUp: false,
    };
  }

  // 6. Active normal polling => 1.5s
  return {
    shouldPoll: true,
    delayMs: POLL_ACTIVE_MS,
    mode: 'active',
    bannerText: null,
    isGettingUp: false,
  };
}

/**
 * Determine connection state machine transition given request outcome.
 *
 * Connection states:
 * - 'connecting' : initial load before first response
 * - 'live'       : healthy and fast (<= 4000ms)
 * - 'getting_up' : request failed or took > 4000ms ("Gus is getting up...")
 * - 'recovered'  : first healthy fast response right after 'getting_up'
 *
 * @param {object} params
 * @param {string} params.previousConnectionState - 'connecting' | 'live' | 'getting_up' | 'recovered'
 * @param {number} params.previousFailures - consecutive failures before this request
 * @param {boolean} params.ok - whether the HTTP request succeeded
 * @param {number} params.elapsedMs - duration of the request in milliseconds
 */
export function evaluateRequestOutcome({
  previousConnectionState = 'connecting',
  previousFailures = 0,
  ok = true,
  elapsedMs = 100,
} = {}) {
  const isSlow = elapsedMs > SLOW_REQUEST_THRESHOLD_MS;
  if (!ok || isSlow) {
    return {
      connectionState: 'getting_up',
      consecutiveFailures: Math.max(0, previousFailures) + 1,
      isSlow,
      isDimmed: true,
      statusLabel: 'Gus is getting up...',
    };
  }

  const wasDegraded = previousConnectionState === 'getting_up' || previousFailures > 0;
  const nextState = wasDegraded ? 'recovered' : 'live';

  return {
    connectionState: nextState,
    consecutiveFailures: 0,
    isSlow: false,
    isDimmed: false,
    statusLabel: nextState === 'recovered' ? 'Gus is back at the table' : 'Live on Sprite',
  };
}
