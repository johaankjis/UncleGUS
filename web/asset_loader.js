// web/asset_loader.js
// M6 hotfix: resilient loading for the room's sprite images (and atlas.json).
//
// A bare `new Image()` whose first request fails (Sprite wake / checkpoint restore:
// connection reset, 502 from the gateway) or stalls is never requested again, so the
// room background stayed blank until a manual refresh. Every asset now gets a bounded
// burst of quick retries (error OR load timeout), then a slow periodic retry, so a
// page left open always recovers once the Sprite answers.
//
// Pure and DOM-free: the image factory and the timers are injected (tests drive them).

/** 6 attempts inside ~31 s (5 backoff waits), then one attempt every `slowDelayMs`. */
export const ASSET_RETRY = Object.freeze({
  fastDelaysMs: Object.freeze([500, 1500, 3000, 6000, 10000]),
  slowDelayMs: 15000,
  loadTimeoutMs: 10000,
});

/**
 * Wait before the next attempt, given how many attempts have already failed (>= 1).
 * `phase` is 'fast' during the bounded burst and 'slow' once it is exhausted.
 */
export function assetRetryDelay(failedAttempts, config = ASSET_RETRY) {
  const n = Math.max(1, Math.floor(Number(failedAttempts) || 1));
  const fast = config.fastDelaysMs || [];
  if (n <= fast.length) return { delayMs: fast[n - 1], phase: 'fast' };
  return { delayMs: config.slowDelayMs, phase: 'slow' };
}

/**
 * URL of attempt `attempt` (1-based). The first two attempts use the plain versioned
 * URL (`...?v=<build>`); later ones add `retry=<n>` so a cached/poisoned error response
 * anywhere between the browser and the Sprite cannot be replayed forever.
 */
export function assetAttemptUrl(url, attempt) {
  if (!(attempt > 2)) return url;
  return `${url}${url.includes('?') ? '&' : '?'}retry=${attempt}`;
}

function imageUsable(img) {
  return Boolean(img && img.complete !== false && img.naturalWidth > 0);
}

/**
 * @param {object} deps
 * @param {() => object} deps.createImage   factory for Image-like objects (onload/onerror/src)
 * @param {Function} [deps.setTimer]        setTimeout-compatible
 * @param {Function} [deps.clearTimer]      clearTimeout-compatible
 * @param {(key: string, entry: object) => void} [deps.onChange] called on every state change
 */
export function createAssetLoader({
  createImage,
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = (id) => clearTimeout(id),
  config = ASSET_RETRY,
  onChange = null,
} = {}) {
  const entries = new Map();
  let destroyed = false;

  function notify(entry) {
    if (typeof onChange !== 'function') return;
    try { onChange(entry.key, publicEntry(entry)); } catch {}
  }

  function publicEntry(e) {
    return { state: e.state, attempts: e.attempts, phase: e.phase, lastError: e.lastError };
  }

  function release(img) {
    if (!img) return;
    img.onload = null;
    img.onerror = null;
  }

  function fail(entry, attempt, reason) {
    if (destroyed || entry.state === 'ready' || attempt !== entry.attempts) return;
    clearTimer(entry.timer);
    const stale = entry.pending;
    entry.pending = null;
    release(stale);
    if (reason === 'timeout' && stale) {
      try { stale.src = ''; } catch {} // cancel the stalled request
    }
    const { delayMs, phase } = assetRetryDelay(entry.attempts, config);
    entry.state = 'waiting';
    entry.phase = phase;
    entry.lastError = reason;
    entry.timer = setTimer(() => attemptLoad(entry), delayMs);
    notify(entry);
  }

  function attemptLoad(entry) {
    if (destroyed || entry.state === 'ready') return;
    entry.attempts += 1;
    const attempt = entry.attempts;
    const img = createImage();
    entry.pending = img;
    entry.state = 'loading';
    img.decoding = 'async';
    img.onload = () => {
      if (destroyed || entry.state === 'ready' || attempt !== entry.attempts) return;
      if (!imageUsable(img)) return fail(entry, attempt, 'decode');
      clearTimer(entry.timer);
      release(img);
      entry.pending = null;
      entry.image = img;
      entry.state = 'ready';
      entry.phase = 'ready';
      entry.lastError = null;
      notify(entry);
    };
    img.onerror = () => fail(entry, attempt, 'error');
    entry.timer = setTimer(() => fail(entry, attempt, 'timeout'), config.loadTimeoutMs);
    img.src = assetAttemptUrl(entry.url, attempt);
    notify(entry);
  }

  return {
    /** Start loading `url` under `key` (no-op when the key is already known). */
    load(key, url) {
      if (destroyed || entries.has(key)) return;
      const entry = { key, url, state: 'loading', phase: 'fast', attempts: 0, lastError: null, image: null, pending: null, timer: null };
      entries.set(key, entry);
      attemptLoad(entry);
    },
    has: (key) => entries.has(key),
    isReady: (key) => entries.get(key)?.state === 'ready',
    /** The decoded image, or null until it is ready. */
    get: (key) => entries.get(key)?.image || null,
    entry(key) {
      const e = entries.get(key);
      return e ? publicEntry(e) : null;
    },
    status() {
      const out = {};
      for (const [key, e] of entries) out[key] = publicEntry(e);
      return out;
    },
    destroy() {
      destroyed = true;
      for (const e of entries.values()) {
        clearTimer(e.timer);
        release(e.pending);
        e.pending = null;
      }
    },
  };
}
