// web/tests/scheduler.test.mjs
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  POLL_ACTIVE_MS,
  POLL_SLOW_IDLE_MS,
  IDLE_SLOW_THRESHOLD_MS,
  IDLE_STOP_THRESHOLD_MS,
  SLOW_REQUEST_THRESHOLD_MS,
  MAX_BACKOFF_MS,
  computeBackoffMs,
  decidePollAction,
  evaluateRequestOutcome,
} from '../scheduler.js';

describe('scheduler: contract constants', () => {
  it('matches M1_CONTRACT.md Frontend polling timings', () => {
    assert.equal(POLL_ACTIVE_MS, 1500);
    assert.equal(POLL_SLOW_IDLE_MS, 15000);
    assert.equal(IDLE_SLOW_THRESHOLD_MS, 180000); // 3 min
    assert.equal(IDLE_STOP_THRESHOLD_MS, 300000); // 5 min
    assert.equal(SLOW_REQUEST_THRESHOLD_MS, 4000); // > 4 s
    assert.equal(MAX_BACKOFF_MS, 15000); // max 15 s
  });
});

describe('scheduler: computeBackoffMs', () => {
  it('grows exponentially and caps at 15000ms (15s)', () => {
    assert.equal(computeBackoffMs(0), 1500);
    assert.equal(computeBackoffMs(1), 2000);
    assert.equal(computeBackoffMs(2), 4000);
    assert.equal(computeBackoffMs(3), 8000);
    assert.equal(computeBackoffMs(4), 15000);
    assert.equal(computeBackoffMs(10), 15000);
  });
});

describe('scheduler: decidePollAction', () => {
  it('polls every 1.5s when active and visible', () => {
    const res = decidePollAction({
      isHidden: false,
      mood: 'CONTENT',
      drowsyPaused: false,
      idleMs: 10000,
      consecutiveFailures: 0,
    });
    assert.equal(res.shouldPoll, true);
    assert.equal(res.delayMs, 1500);
    assert.equal(res.mode, 'active');
    assert.equal(res.isGettingUp, false);
  });

  it('stops polling immediately when tab is hidden', () => {
    const res = decidePollAction({
      isHidden: true,
      mood: 'CONTENT',
      drowsyPaused: false,
      idleMs: 0,
      consecutiveFailures: 0,
    });
    assert.equal(res.shouldPoll, false);
    assert.equal(res.delayMs, null);
    assert.equal(res.mode, 'hidden');
  });

  it('stops polling on mood DROWSY with "Zzz, click to wake"', () => {
    const res = decidePollAction({
      isHidden: false,
      mood: 'DROWSY',
      drowsyPaused: true,
      idleMs: 5000,
      consecutiveFailures: 0,
    });
    assert.equal(res.shouldPoll, false);
    assert.equal(res.delayMs, null);
    assert.equal(res.mode, 'drowsy_paused');
    assert.equal(res.bannerText, 'Zzz, click to wake');
  });

  it('slows polling to 15s when idle >= 3 minutes (and < 5 minutes)', () => {
    const res = decidePollAction({
      isHidden: false,
      mood: 'CONTENT',
      drowsyPaused: false,
      idleMs: 3 * 60 * 1000, // 180,000 ms
      consecutiveFailures: 0,
    });
    assert.equal(res.shouldPoll, true);
    assert.equal(res.delayMs, 15000);
    assert.equal(res.mode, 'idle_slow');
  });

  it('stops polling at >= 5 minutes of no user input', () => {
    const res = decidePollAction({
      isHidden: false,
      mood: 'CONTENT',
      drowsyPaused: false,
      idleMs: 5 * 60 * 1000, // 300,000 ms
      consecutiveFailures: 0,
    });
    assert.equal(res.shouldPoll, false);
    assert.equal(res.delayMs, null);
    assert.equal(res.mode, 'idle_stopped');
  });

  it('triggers dimmed "Gus is getting up..." state with backoff (max 15s) on failure/slow', () => {
    const fail1 = decidePollAction({
      isHidden: false,
      mood: 'CONTENT',
      drowsyPaused: false,
      idleMs: 1000,
      consecutiveFailures: 1,
    });
    assert.equal(fail1.shouldPoll, true);
    assert.equal(fail1.mode, 'backoff');
    assert.equal(fail1.bannerText, 'Gus is getting up...');
    assert.equal(fail1.isGettingUp, true);
    assert.equal(fail1.delayMs, 2000);

    const fail5 = decidePollAction({
      isHidden: false,
      mood: 'CONTENT',
      drowsyPaused: false,
      idleMs: 1000,
      consecutiveFailures: 5,
    });
    assert.equal(fail5.delayMs, 15000);
  });
});

describe('scheduler: evaluateRequestOutcome (connection states)', () => {
  it('transitions connecting -> live on fast success (<= 4000ms)', () => {
    const res = evaluateRequestOutcome({
      previousConnectionState: 'connecting',
      previousFailures: 0,
      ok: true,
      elapsedMs: 250,
    });
    assert.equal(res.connectionState, 'live');
    assert.equal(res.consecutiveFailures, 0);
    assert.equal(res.isDimmed, false);
  });

  it('transitions to getting_up when request fails or takes > 4000ms', () => {
    const failed = evaluateRequestOutcome({
      previousConnectionState: 'live',
      previousFailures: 0,
      ok: false,
      elapsedMs: 120,
    });
    assert.equal(failed.connectionState, 'getting_up');
    assert.equal(failed.consecutiveFailures, 1);
    assert.equal(failed.isDimmed, true);
    assert.equal(failed.statusLabel, 'Gus is getting up...');

    const slow = evaluateRequestOutcome({
      previousConnectionState: 'live',
      previousFailures: 1,
      ok: true,
      elapsedMs: 4050, // > 4s
    });
    assert.equal(slow.connectionState, 'getting_up');
    assert.equal(slow.consecutiveFailures, 2);
    assert.equal(slow.isSlow, true);
    assert.equal(slow.isDimmed, true);
  });

  it('transitions getting_up -> recovered -> live on subsequent healthy responses', () => {
    const recovered = evaluateRequestOutcome({
      previousConnectionState: 'getting_up',
      previousFailures: 2,
      ok: true,
      elapsedMs: 300,
    });
    assert.equal(recovered.connectionState, 'recovered');
    assert.equal(recovered.consecutiveFailures, 0);
    assert.equal(recovered.isDimmed, false);

    const liveNext = evaluateRequestOutcome({
      previousConnectionState: 'recovered',
      previousFailures: 0,
      ok: true,
      elapsedMs: 180,
    });
    assert.equal(liveNext.connectionState, 'live');
  });
});
