// web/tests/asset_loader.test.mjs
// M6 hotfix: the room background must recover from a failed / stalled first request.
// - bounded retry/backoff schedule, versioned retry URLs
// - loader state machine (error, timeout, slow periodic retry) with fake images + timers
// - loading gate: nothing is drawn over the blank fill before room.png is ready
// - a rewind triggered while loading is deferred until the room is ready, never lost

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { ASSET_RETRY, assetRetryDelay, assetAttemptUrl, createAssetLoader } from '../asset_loader.js';
import { createRoomRenderer, VHS_DURATION_MS } from '../room.js';
import { loadingCopy } from '../scene/scene.js';

/** Manual clock: timers fire only when the test advances time. */
function fakeClock() {
  let now = 0;
  let seq = 0;
  const timers = new Map();
  return {
    now: () => now,
    setTimer(fn, ms) { seq += 1; timers.set(seq, { at: now + ms, fn }); return seq; },
    clearTimer(id) { timers.delete(id); },
    pending: () => timers.size,
    advance(ms) {
      const end = now + ms;
      for (;;) {
        let next = null;
        for (const [id, t] of timers) if (t.at <= end && (!next || t.at < next.t.at)) next = { id, t };
        if (!next) break;
        timers.delete(next.id);
        now = next.t.at;
        next.t.fn();
      }
      now = end;
    },
  };
}

function fakeImages() {
  const made = [];
  return {
    made,
    createImage() {
      const img = { complete: false, naturalWidth: 0, onload: null, onerror: null, src: '' };
      img.succeed = () => { img.complete = true; img.naturalWidth = 16; if (img.onload) img.onload(); };
      img.fail = () => { img.complete = true; if (img.onerror) img.onerror(); };
      made.push(img);
      return img;
    },
    byName: (name) => made.filter((i) => i.src.includes(name)),
  };
}

describe('asset loader: retry/backoff schedule', () => {
  it('is a bounded burst (4-6 attempts within ~30 s) followed by a slow periodic retry', () => {
    const fast = ASSET_RETRY.fastDelaysMs;
    const attemptsInBurst = fast.length + 1;
    assert.ok(attemptsInBurst >= 4 && attemptsInBurst <= 6, `burst attempts: ${attemptsInBurst}`);
    let total = 0;
    let prev = 0;
    for (let failed = 1; failed <= fast.length; failed += 1) {
      const { delayMs, phase } = assetRetryDelay(failed);
      assert.equal(phase, 'fast');
      assert.ok(delayMs > prev, 'backoff grows');
      prev = delayMs;
      total += delayMs;
    }
    assert.ok(total >= 15_000 && total <= 30_000, `burst waits sum to ${total} ms`);
    for (const failed of [fast.length + 1, fast.length + 2, 500]) {
      assert.deepEqual(assetRetryDelay(failed), { delayMs: ASSET_RETRY.slowDelayMs, phase: 'slow' });
    }
    assert.ok(ASSET_RETRY.slowDelayMs >= prev, 'the periodic retry is never faster than the burst');
    assert.equal(assetRetryDelay(0).delayMs, fast[0], 'garbage input still yields a positive wait');
    assert.equal(assetRetryDelay(NaN).delayMs, fast[0]);
  });

  it('keeps the versioned URL and only adds a retry param from the third attempt', () => {
    const url = 'assets/sprites/room.png?v=abc123';
    assert.equal(assetAttemptUrl(url, 1), url);
    assert.equal(assetAttemptUrl(url, 2), url);
    assert.equal(assetAttemptUrl(url, 3), `${url}&retry=3`);
    assert.equal(assetAttemptUrl('assets/sprites/room.png', 4), 'assets/sprites/room.png?retry=4');
  });
});

describe('asset loader: state machine', () => {
  it('retries a failed image and becomes ready without any further requests', () => {
    const clock = fakeClock();
    const imgs = fakeImages();
    const changes = [];
    const loader = createAssetLoader({ ...clock, createImage: imgs.createImage, onChange: (k, e) => changes.push(`${k}:${e.state}`) });
    loader.load('room', 'room.png?v=1');
    loader.load('room', 'room.png?v=1'); // same key twice: one request
    assert.equal(imgs.made.length, 1);
    assert.equal(loader.get('room'), null);

    imgs.made[0].fail(); // net::ERR_CONNECTION_RESET / 502
    assert.equal(loader.isReady('room'), false);
    assert.equal(loader.entry('room').state, 'waiting');
    clock.advance(ASSET_RETRY.fastDelaysMs[0] - 1);
    assert.equal(imgs.made.length, 1, 'waits for the backoff');
    clock.advance(1);
    assert.equal(imgs.made.length, 2);
    assert.equal(imgs.made[1].src, 'room.png?v=1');

    imgs.made[1].succeed();
    assert.equal(loader.isReady('room'), true);
    assert.equal(loader.get('room'), imgs.made[1]);
    assert.equal(clock.pending(), 0, 'no timer left once ready');
    clock.advance(120_000);
    assert.equal(imgs.made.length, 2);
    assert.deepEqual(changes, ['room:loading', 'room:waiting', 'room:loading', 'room:ready']);
  });

  it('treats a stalled request as a failure after the load timeout and ignores its late result', () => {
    const clock = fakeClock();
    const imgs = fakeImages();
    const loader = createAssetLoader({ ...clock, createImage: imgs.createImage });
    loader.load('room', 'room.png?v=1');
    clock.advance(ASSET_RETRY.loadTimeoutMs);
    assert.equal(loader.entry('room').lastError, 'timeout');
    assert.equal(imgs.made[0].src, '', 'the stalled request is cancelled');
    assert.equal(imgs.made[0].onload, null);
    clock.advance(ASSET_RETRY.fastDelaysMs[0]);
    assert.equal(imgs.made.length, 2);
    imgs.made[1].succeed();
    assert.equal(loader.get('room'), imgs.made[1]);
  });

  it('never gives up: after the burst it keeps retrying slowly, and recovers', () => {
    const clock = fakeClock();
    const imgs = fakeImages();
    const loader = createAssetLoader({ ...clock, createImage: imgs.createImage });
    loader.load('room', 'room.png?v=1');
    const failAll = () => { for (const i of imgs.made) if (i.onerror) i.fail(); };
    const run = (ms) => { for (let t = 0; t < ms; t += 100) { failAll(); clock.advance(100); } failAll(); };

    run(30_000);
    assert.equal(imgs.made.length, ASSET_RETRY.fastDelaysMs.length + 1, 'burst is bounded');
    assert.equal(loader.entry('room').phase, 'slow');
    run(60_000);
    assert.equal(imgs.made.length, ASSET_RETRY.fastDelaysMs.length + 1 + 4, 'one attempt per slow period');
    assert.match(imgs.made.at(-1).src, /\?v=1&retry=\d+$/);

    clock.advance(ASSET_RETRY.slowDelayMs);
    imgs.made.at(-1).succeed();
    assert.equal(loader.isReady('room'), true);
    assert.equal(clock.pending(), 0);
  });

  it('destroy cancels pending retries', () => {
    const clock = fakeClock();
    const imgs = fakeImages();
    const loader = createAssetLoader({ ...clock, createImage: imgs.createImage });
    loader.load('room', 'room.png');
    imgs.made[0].fail();
    loader.destroy();
    clock.advance(600_000);
    assert.equal(imgs.made.length, 1);
  });
});

// ---------------------------------------------------------------- renderer gate
function makeRenderer() {
  const clock = fakeClock();
  const imgs = fakeImages();
  const calls = { drawImage: [], fillRect: 0 };
  const ctxStub = new Proxy({}, {
    get(t, k) {
      if (k === 'drawImage') return (...a) => { calls.drawImage.push(a[0]); };
      if (k === 'fillRect') return () => { calls.fillRect += 1; };
      return k in t ? t[k] : () => ({ addColorStop() {} });
    },
    set: (t, k, v) => { t[k] = v; return true; },
  });
  const classSet = () => {
    const s = new Set();
    return { add: (c) => s.add(c), remove: (c) => s.delete(c), toggle: (c, on) => (on ? s.add(c) : s.delete(c)), contains: (c) => s.has(c) };
  };
  const canvas = { width: 1376, height: 768, classList: classSet(), getContext: () => ctxStub, addEventListener() {}, removeEventListener() {}, getBoundingClientRect: () => ({ width: 0, height: 0 }) };
  const vhsOverlayEl = { hidden: true, classList: classSet() };
  const statuses = [];
  let rafCb = null;
  const real = { raf: globalThis.requestAnimationFrame, caf: globalThis.cancelAnimationFrame, fetch: globalThis.fetch, now: Date.now };
  let epoch = 1_796_000_000_000;
  globalThis.requestAnimationFrame = (cb) => { rafCb = cb; return 1; };
  globalThis.cancelAnimationFrame = () => {};
  globalThis.fetch = () => Promise.reject(new Error('offline'));
  Date.now = () => epoch;
  const room = createRoomRenderer({
    canvas,
    vhsOverlayEl,
    spritesBaseUrl: 'sprites',
    createImage: imgs.createImage,
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
    onAssetStatus: (s) => statuses.push(s),
    movementSeed: 7,
  });
  return {
    room, clock, imgs, calls, vhsOverlayEl, statuses,
    frame() { calls.drawImage.length = 0; calls.fillRect = 0; rafCb(16); },
    tick(ms) { epoch += ms; },
    restore() {
      room.destroy();
      globalThis.requestAnimationFrame = real.raf;
      globalThis.cancelAnimationFrame = real.caf;
      globalThis.fetch = real.fetch;
      Date.now = real.now;
    },
  };
}

const STATE = { mood: 'CONTENT', activity: 'at_table', vitals: { stomach: 0.4 }, raw: { uptime_s: 120 } };

describe('room: loading gate (never draw characters without the room)', () => {
  it('draws nothing but the fill until room.png is ready, even with every other sprite loaded', () => {
    const r = makeRenderer();
    try {
      r.room.applyState(STATE);
      const others = r.imgs.made.filter((i) => !i.src.includes('room.png'));
      assert.ok(others.length >= 9, 'character + prop sheets were requested');
      for (const i of others) i.succeed();

      for (let n = 0; n < 5; n += 1) { r.tick(400); r.frame(); }
      assert.equal(r.calls.drawImage.length, 0, 'no sprite may be drawn over a blank room');
      assert.equal(r.calls.fillRect, 1, 'only the background fill');
      assert.equal(r.room.getAssetStatus().ready, false);
      assert.equal(r.room.getAssetStatus().phase, 'loading');
      assert.equal(r.room.getStateSummary().isLoading, true);

      // First room.png request dies (Sprite wake): still gated, then the retry lands.
      r.imgs.byName('room.png')[0].fail();
      r.frame();
      assert.equal(r.calls.drawImage.length, 0);
      r.clock.advance(ASSET_RETRY.fastDelaysMs[0]);
      assert.equal(r.room.getAssetStatus().phase, 'retrying');
      assert.equal(r.room.getAssetStatus().attempts, 2);
      const retry = r.imgs.byName('room.png')[1];
      assert.equal(retry.src, r.imgs.byName('room.png')[0].src, 'same versioned URL');
      retry.succeed();

      assert.equal(r.room.getAssetStatus().ready, true);
      assert.equal(r.room.getAssetStatus().phase, 'ready');
      assert.equal(r.statuses.at(-1).ready, true, 'the scene is told to drop the loading screen');
      r.frame();
      assert.equal(r.calls.drawImage[0], retry, 'the room is drawn first');
      assert.ok(r.calls.drawImage.length > 5, 'then props and characters');
      assert.equal(r.room.getStateSummary().isLoading, false);
    } finally {
      r.restore();
    }
  });
});

describe('room: a rewind triggered while loading is deferred, not lost', () => {
  it('holds the VHS rewind until the room is ready, then plays it for its full duration', () => {
    const r = makeRenderer();
    try {
      // A restored Sprite: the very first snapshot already reports the rollback.
      r.room.applyState({ ...STATE, mood: 'SHOOK', rollback: { detected: true, lost_count: 2 } });
      r.frame();
      assert.equal(r.room.getStateSummary().isRewinding, false);
      assert.equal(r.room.getStateSummary().rewindPending, true);
      assert.equal(r.room.getAssetStatus().rewindPending, true);
      assert.equal(r.vhsOverlayEl.hidden, true, 'no VHS overlay over the loading screen');

      r.tick(25_000); // far longer than the rewind itself
      r.clock.advance(ASSET_RETRY.loadTimeoutMs + ASSET_RETRY.fastDelaysMs[0]);
      r.frame();
      assert.equal(r.room.getStateSummary().rewindPending, true, 'still waiting, still pending');

      r.imgs.byName('room.png').at(-1).succeed();
      assert.equal(r.room.getStateSummary().rewindPending, false);
      assert.equal(r.room.getStateSummary().isRewinding, true, 'the rewind starts when the room appears');
      assert.equal(r.vhsOverlayEl.hidden, false);
      r.frame();
      assert.ok(r.vhsOverlayEl.classList.contains('is-rewinding'));
      r.tick(VHS_DURATION_MS - 50);
      assert.equal(r.room.getStateSummary().isRewinding, true, 'full duration counted from room-ready');
      r.tick(100);
      r.frame();
      assert.equal(r.room.getStateSummary().isRewinding, false);
      assert.equal(r.vhsOverlayEl.hidden, true, 'and it ends once: no replay');
    } finally {
      r.restore();
    }
  });

  it('an explicit triggerVhsRewind() during loading is deferred the same way', () => {
    const r = makeRenderer();
    try {
      r.room.triggerVhsRewind();
      assert.equal(r.room.getStateSummary().isRewinding, false);
      r.imgs.byName('room.png')[0].succeed();
      assert.equal(r.room.getStateSummary().isRewinding, true);
    } finally {
      r.restore();
    }
  });
});

describe('scene: loading screen copy', () => {
  it('has distinct, non-empty copy for loading, retrying and stalled', () => {
    const titles = new Set();
    for (const phase of ['loading', 'retrying', 'stalled']) {
      const c = loadingCopy(phase);
      assert.ok(c.title && c.sub, phase);
      titles.add(c.title);
    }
    assert.equal(titles.size, 3);
    assert.deepEqual(loadingCopy('ready'), { title: '', sub: '' });
  });
});
