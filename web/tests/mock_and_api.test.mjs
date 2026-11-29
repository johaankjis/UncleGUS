// web/tests/mock_and_api.test.mjs
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { createMockAdapter, CANNED_REPLIES_BY_MOOD } from '../mock.js';
import { isMockEnabled, formatApiErrorDetail, createApiClient } from '../api.js';
import { MOODS } from '../state_view.js';

function assertValidContractState(state) {
  assert.ok(state && typeof state === 'object');
  assert.ok(MOODS.includes(state.mood), `Invalid mood: ${state.mood}`);
  assert.equal(typeof state.mood_reason, 'string');
  assert.ok(state.mood_reason.length > 0);

  // vitals in 0..1
  assert.ok(state.vitals && typeof state.vitals === 'object');
  for (const k of ['stomach', 'temper', 'heartbeat']) {
    const v = state.vitals[k];
    assert.equal(typeof v, 'number');
    assert.ok(v >= 0 && v <= 1, `vitals.${k} out of range 0..1: ${v}`);
  }

  // raw percentages in 0..100
  assert.ok(state.raw && typeof state.raw === 'object');
  for (const k of ['cpu_pct', 'mem_pct', 'disk_pct', 'pantry_pct', 'stomach_pct']) {
    const r = state.raw[k];
    assert.equal(typeof r, 'number');
    assert.ok(r >= 0 && r <= 100, `raw.${k} out of range 0..100: ${r}`);
  }
  assert.equal(typeof state.raw.uptime_s, 'number');

  // activity rules from contract: on_couch when DROWSY, waking when GROGGY, else at_table
  if (state.mood === 'DROWSY') {
    assert.equal(state.activity, 'on_couch');
  } else if (state.mood === 'GROGGY') {
    assert.equal(state.activity, 'waking');
  } else {
    assert.equal(state.activity, 'at_table');
  }

  assert.equal(typeof state.speech, 'string');
  assert.ok(state.speech.length > 0, 'speech is never empty');
  assert.match(state.awake_since, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
  assert.match(state.server_time, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);

  assert.ok(state.last_wake && typeof state.last_wake === 'object');
  assert.ok(['cold', 'warm'].includes(state.last_wake.kind));

  assert.ok(state.brain && typeof state.brain === 'object');
  assert.ok(['llm', 'canned'].includes(state.brain.mode));

  // M2 memory fields (docs/M2_CONTRACT.md, "State API additions")
  assert.ok(Number.isInteger(state.seq) && state.seq >= 0);
  assert.equal(typeof state.rollback.detected, 'boolean');
  assert.equal(typeof state.rollback.active, 'boolean');
  assert.ok(Array.isArray(state.rollback.lost));
  for (const item of state.rollback.lost) {
    assert.ok(Number.isInteger(item.seq) && typeof item.kind === 'string' && typeof item.label === 'string');
  }
  assert.equal(state.rollback.detected, state.mood === 'SHOOK');
  assert.ok(Array.isArray(state.lessons) && state.lessons.every((x) => typeof x === 'string'));
  assert.equal(typeof state.degraded, 'boolean');
  assert.ok(['local-file', 'upstash'].includes(state.memory.backend));
  // M3B: the plan is a real view (masked emails, ledger invite status) and
  // the permanent rollback history is a list of restore records.
  assert.ok(state.plan && typeof state.plan === 'object');
  assert.ok(Array.isArray(state.plan.guests));
  assert.ok(['mock', 'resend'].includes(state.plan.delivery));
  assert.equal(typeof state.plan.event_year, 'number');
  assert.ok(Array.isArray(state.rollback_history));
  for (const rec of state.rollback_history) {
    assert.ok(typeof rec.restore_id === 'string');
    assert.equal(typeof rec.detected_at, 'string');
    assert.ok(Array.isArray(rec.lost_kinds));
    assert.equal(typeof rec.diverged, 'boolean');
  }
  assert.deepEqual(state.family, []);
}

describe('mock adapter: contract compliance', () => {
  it('has at least 3 canned lines per mood for all 6 moods', () => {
    for (const mood of MOODS) {
      const lines = CANNED_REPLIES_BY_MOOD[mood];
      assert.ok(Array.isArray(lines), `Missing canned lines for ${mood}`);
      assert.ok(lines.length >= 3, `Expected >= 3 lines for ${mood}, got ${lines.length}`);
    }
  });

  it('produces exact GET /api/state shape across all 6 moods and cycles automatically', async () => {
    const mock = createMockAdapter({ initialMood: 'CONTENT', autoCycleEveryTicks: 2 });
    const seenMoods = new Set();

    for (let i = 0; i < 14; i++) {
      const state = await mock.getState();
      assertValidContractState(state);
      seenMoods.add(state.mood);
    }

    assert.equal(seenMoods.size, 6, 'Mock adapter should cycle through all 6 moods');
  });

  it('returns valid GET /api/history and GET /api/health shapes', async () => {
    const mock = createMockAdapter();
    const health = await mock.getHealth();
    assert.deepEqual(health, { ok: true });

    const history = await mock.getHistory();
    assert.ok(Array.isArray(history.messages));
    assert.ok(history.messages.length > 0);
    for (const msg of history.messages) {
      assert.ok(['user', 'gus'].includes(msg.role));
      assert.equal(typeof msg.text, 'string');
      assert.match(msg.ts, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
      assert.ok(MOODS.includes(msg.mood));
      if (msg.role === 'user') {
        assert.equal(msg.source, null);
      } else {
        assert.ok(['llm', 'canned'].includes(msg.source));
      }
    }
  });

  it('handles POST /api/chat, guarantees consecutive canned replies differ, and clears DROWSY immediately', async () => {
    const mock = createMockAdapter({ initialMood: 'DROWSY', autoCycleEveryTicks: 0 });
    mock.setMood('DROWSY');

    const before = await mock.getState();
    assert.equal(before.mood, 'DROWSY');

    const res1 = await mock.sendChat({ message: 'Wake up Uncle Gus!' });
    assert.equal(typeof res1.reply, 'string');
    assert.equal(res1.source, 'canned');
    assert.notEqual(res1.mood, 'DROWSY', 'Chat must clear DROWSY immediately');
    assert.notEqual(res1.state.mood, 'DROWSY');
    assert.deepEqual(res1.tool_results, []);
    assertValidContractState(res1.state);

    const res2 = await mock.sendChat({ message: 'Tell me another thing!' });
    assert.notEqual(res2.reply, res1.reply, 'Consecutive replies in same mood must differ');
  });

  it('rejects empty or >2000 char messages with status 422 and FastAPI detail body', async () => {
    const mock = createMockAdapter();

    await assert.rejects(
      () => mock.sendChat({ message: '   ' }),
      (err) => err.status === 422 && typeof err.body?.detail === 'string'
    );

    await assert.rejects(
      () => mock.sendChat({ message: 'x'.repeat(2001) }),
      (err) => err.status === 422 && typeof err.body?.detail === 'string'
    );
  });
});

describe('api helpers: ?mock=1 detection and error formatting', () => {
  it('enables mock mode only when mock=1 query parameter is present', () => {
    assert.equal(isMockEnabled('?mock=1'), true);
    assert.equal(isMockEnabled('?foo=bar&mock=1'), true);
    assert.equal(isMockEnabled('?mock=0'), false);
    assert.equal(isMockEnabled(''), false);

    const mockClient = createApiClient({ search: '?mock=1' });
    assert.equal(mockClient.isMock, true);

    const realClient = createApiClient({ search: '', fetchFn: async () => ({}) });
    assert.equal(realClient.isMock, false);
  });

  it('extracts string and array details from FastAPI 422 error bodies', () => {
    assert.equal(formatApiErrorDetail({ detail: 'Message too long' }), 'Message too long');
    assert.equal(
      formatApiErrorDetail({ detail: [{ msg: 'String should have at least 1 character' }] }),
      'String should have at least 1 character'
    );
    assert.equal(formatApiErrorDetail(null, 'Fallback'), 'Fallback');
  });
});
