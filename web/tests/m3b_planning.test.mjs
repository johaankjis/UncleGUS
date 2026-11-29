// web/tests/m3b_planning.test.mjs — M3B contract tests (planning, invites,
// rollback history, the recovered marker, and the rewind trigger guard).
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { createMockAdapter } from '../mock.js';
import { detectRollbackEdge } from '../room.js';
import { CONTRACT_VERSION } from '../app/contract.js';
import {
  inviteChip,
  inviteResultLine,
  restoreCardLines,
  planningView,
} from '../panels/helpers.js';

describe('M3B mock: plan, invite ledger, rollback history', () => {
  it('starts with an honest empty plan', async () => {
    const mock = createMockAdapter();
    const plan = await mock.getPlan();
    assert.deepEqual(plan.guests, []);
    assert.equal(plan.delivery, 'mock');
    assert.equal(plan.event_year, 2026);
    const state = await mock.getState();
    assert.deepEqual(state.plan.guests, []);
    assert.deepEqual(state.rollback_history, []);
  });

  it('adds guests with unique slugs, masks emails, validates like the backend', async () => {
    const mock = createMockAdapter();
    const plan = await mock.addGuest({ name: 'Aunt Lisa', email: 'Lisa@Example.COM', dish: 'pecan pie' });
    assert.equal(plan.guests[0].id, 'aunt-lisa');
    assert.equal(plan.guests[0].email, 'l***@example.com'); // masked, never full
    assert.equal(plan.guests[0].dish, 'pecan pie');

    const again = await mock.addGuest({ name: 'Aunt Lisa' });
    assert.deepEqual(again.guests.map((g) => g.id), ['aunt-lisa', 'aunt-lisa-2']);

    await assert.rejects(() => mock.addGuest({ name: '   ' }),
      (err) => err.status === 422);
    await assert.rejects(() => mock.addGuest({ name: 'X', email: 'not-an-email' }),
      (err) => err.status === 422);
  });

  it('assigns dishes, removes guests (404s for unknown), keeps the ledger', async () => {
    const mock = createMockAdapter();
    await mock.addGuest({ name: 'Ray', email: 'ray@example.com' });
    const plan = await mock.assignDish('ray', 'gravy');
    assert.equal(plan.guests[0].dish, 'gravy');
    await assert.rejects(() => mock.assignDish('nobody', 'x'),
      (err) => err.status === 404);
    await assert.rejects(() => mock.removeGuest('nobody'),
      (err) => err.status === 404);
    const after = await mock.removeGuest('ray');
    assert.deepEqual(after.guests, []);
  });

  it('sendInvites: sent -> already_done, and the outbox never grows twice', async () => {
    const mock = createMockAdapter();
    await mock.addGuest({ name: 'Aunt Lisa', email: 'lisa@example.com' });
    await mock.addGuest({ name: 'No-Email Ned' });

    const first = await mock.sendInvites();
    assert.equal(first.delivery, 'mock');
    assert.deepEqual(first.results.map((r) => r.status), ['sent', 'skipped']);
    const sentAt = first.results[0].at;

    const second = await mock.sendInvites();
    assert.deepEqual(second.results.map((r) => r.status), ['already_done', 'skipped']);
    assert.equal(second.results[0].at, sentAt);

    // the invite chip shows in the plan view
    const plan = await mock.getPlan();
    assert.equal(plan.guests[0].invite.status, 'done');
    assert.equal(plan.guests[0].invite.at, sentAt);

    // the actions ledger lists the durable record
    const { actions } = await mock.getActions();
    assert.deepEqual(actions.map((a) => a.key), ['invite:aunt-lisa:2026']);
  });

  it('triggerRollback keeps the plan + ledger and records permanent history', async () => {
    const mock = createMockAdapter();
    await mock.addGuest({ name: 'Aunt Lisa', email: 'lisa@example.com' });
    const first = await mock.sendInvites();
    assert.equal(first.results[0].status, 'sent');

    mock.triggerRollback(); // the simulated disk rewind

    // the ledger survived the rewind: refuse to resend
    const second = await mock.sendInvites();
    assert.equal(second.results[0].status, 'already_done');

    // the plan survived too
    const state = await mock.getState();
    assert.equal(state.plan.guests[0].name, 'Aunt Lisa');
    assert.equal(state.plan.guests[0].invite.status, 'done');

    // one permanent history record, with a restore id
    assert.equal(state.rollback_history.length, 1);
    const rec = state.rollback_history[0];
    assert.ok(rec.restore_id.startsWith('mock-restore-'));
    assert.equal(typeof rec.detected_at, 'string');
    assert.ok(Array.isArray(rec.lost_kinds));

    // chat so far is marked recovered with that restore id
    const history = await mock.getHistory();
    assert.ok(history.messages.length > 0);
    for (const m of history.messages) {
      assert.equal(m.recovered, true);
      assert.equal(m.restore_id, rec.restore_id);
    }
  });
});

describe('M3B helpers: chips, result lines, restore records', () => {
  it('inviteChip labels every state', () => {
    assert.deepEqual(inviteChip(null), { state: 'none', label: 'not invited yet' });
    assert.deepEqual(inviteChip({ status: 'done', at: '2026-11-28T18:20:00Z' }),
      { state: 'done', label: 'sent 2026-11-28 18:20:00Z' });
    assert.deepEqual(inviteChip({ status: 'done', at: null }), { state: 'done', label: 'sent' });
    assert.deepEqual(inviteChip({ status: 'started', at: 'x' }), { state: 'human', label: 'needs a human' });
    assert.deepEqual(inviteChip({ status: 'failed', at: 'x' }), { state: 'failed', label: 'failed' });
  });

  it('inviteResultLine narrates honestly, especially already_done', () => {
    assert.match(inviteResultLine({ name: 'Aunt Lisa', status: 'sent', at: '2026-11-28T18:20:00Z' }),
      /Aunt Lisa: invite sent/);
    assert.match(inviteResultLine({ name: 'Aunt Lisa', status: 'already_done', at: '2026-11-28T18:20:00Z' }),
      /already sent earlier .* no second mail/);
    assert.match(inviteResultLine({ name: 'Ned', status: 'skipped' }), /no email/);
    assert.match(inviteResultLine({ name: 'Ned', status: 'needs_human' }), /needs a human/);
    assert.match(inviteResultLine({ name: 'Ned', status: 'failed', detail: 'smtp' }), /failed/);
  });

  it('restoreCardLines lists time, range, kinds and restore id', () => {
    const lines = restoreCardLines({
      restore_id: 'r_abc', detected_at: '2026-11-28T18:31:02Z',
      from_seq: 42, to_seq: 47, lost_count: 6,
      lost_kinds: ['chat', 'chat', 'action_done'], diverged: false,
    });
    assert.match(lines[0], /Rewound at 2026-11-28 18:31:02Z/);
    assert.equal(lines[1], 'Erased events 42–47 (6 events).');
    assert.equal(lines[2], 'What was lost: 2 chats, 1 action done.');
    assert.equal(lines[3], 'Restore: r_abc');
    assert.equal(lines.length, 4); // diverged false adds nothing

    const forked = restoreCardLines({ restore_id: 'r_x', detected_at: null,
      lost_kinds: [], diverged: true });
    assert.ok(forked.some((l) => l.includes('forked')));
  });

  it('planningView flags mock vs real delivery', () => {
    assert.equal(planningView({ plan: { guests: [], delivery: 'resend', event_year: 2026 } }).isMockDelivery, false);
    assert.equal(planningView({ plan: { guests: [], delivery: 'mock', event_year: 2026 } }).isMockDelivery, true);
    assert.equal(planningView(null).delivery, 'mock'); // honest default
  });
});

describe('M3B: the room never replays the rewind from history alone', () => {
  const normalState = { mood: 'CONTENT', rollback: { detected: false, active: false, detected_at: null, restore_id: null } };

  it('rollback_history alone never triggers the VHS rewind', () => {
    const withHistory = {
      ...normalState,
      rollback_history: [{
        restore_id: 'r_old', detected_at: '2026-11-28T18:31:02Z',
        from_seq: 42, to_seq: 47, lost_count: 6, lost_kinds: ['chat'], diverged: false,
      }],
    };
    // first snapshot on load
    const first = detectRollbackEdge(null, withHistory);
    assert.equal(first.trigger, false);
    // and on every later poll
    const second = detectRollbackEdge(first.snapshot, withHistory);
    assert.equal(second.trigger, false);
  });

  it('a real new rollback still triggers it', () => {
    const first = detectRollbackEdge(null, normalState);
    const rolled = detectRollbackEdge(first.snapshot, {
      ...normalState,
      mood: 'SHOOK',
      rollback: { detected: true, active: true, detected_at: '2026-11-28T19:00:00Z', restore_id: 'r_new' },
    });
    assert.equal(rolled.trigger, true);
  });

  it('the contract version documents the plan actions', () => {
    assert.equal(CONTRACT_VERSION, 'm4b-2');
  });
});
