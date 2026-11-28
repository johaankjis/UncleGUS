// Regression tests for the M1 independent review findings.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createHttpAdapter, CHAT_TIMEOUT_MS } from '../api.js';

const css = readFileSync(new URL('../style.css', import.meta.url), 'utf8');

test('[hidden] beats component display rules (wake banner, mock toolbar, typing indicator)', () => {
  assert.match(css, /\[hidden\]\s*\{\s*display:\s*none\s*!important;?\s*\}/);
});

test('steam plumes only animate when HEATED', () => {
  const base = css.match(/\n\.steam-plume\s*\{[^}]*\}/)[0];
  assert.doesNotMatch(base, /animation/);
  assert.match(css, /data-mood="HEATED"\] \.steam-plume\s*\{[^}]*riseSteam/);
});

function fakeFetch(status, body, seen) {
  return async (url, opts) => {
    seen.push({ url, opts });
    return {
      ok: status >= 200 && status < 300, status, statusText: '',
      headers: { get: () => 'application/json' },
      json: async () => body,
    };
  };
}

test('http adapter: chat POSTs {message} to api/chat and returns JSON', async () => {
  const seen = [];
  const api = createHttpAdapter({ fetchFn: fakeFetch(200, { reply: 'Pass the gravy.' }, seen) });
  const res = await api.sendChat({ message: 'hi' });
  assert.equal(res.reply, 'Pass the gravy.');
  assert.equal(seen[0].url, 'api/chat');
  assert.equal(seen[0].opts.method, 'POST');
  assert.deepEqual(JSON.parse(seen[0].opts.body), { message: 'hi' });
});

test('http adapter: 422 rejects with status and FastAPI detail', async () => {
  const detail = [{ loc: ['body', 'message'], msg: 'Value error, empty', type: 'value_error' }];
  const api = createHttpAdapter({ fetchFn: fakeFetch(422, { detail }, []) });
  await assert.rejects(api.sendChat({ message: ' ' }), (err) => err.status === 422 && err.body.detail === detail);
});

test('chat timeout outlives the backend LLM timeout (30s)', () => {
  assert.ok(CHAT_TIMEOUT_MS > 30000);
});

test('http adapter: network failure rejects without status', async () => {
  const api = createHttpAdapter({ fetchFn: async () => { throw new TypeError('fetch failed'); } });
  await assert.rejects(api.getState(), (err) => err.status === undefined);
});

import { mapMemory, mapStateToViewModel, normalizeChatMessage } from '../state_view.js';

test('M2 memory view model: rollback alert, lessons, degraded badge', () => {
  const lost = [{ seq: 42, kind: 'chat', label: 'You said "pie?"' }];
  const vm = mapStateToViewModel({
    mood: 'SHOOK', seq: 45, degraded: false, lessons: ['Keep the gravy safe.'],
    rollback: { detected: true, detected_at: '2026-11-28T18:31:02Z', lost },
    memory: { backend: 'local-file', boot: 'ROLLED_BACK' },
  });
  assert.equal(vm.memory.showAlert, true);
  assert.deepEqual(vm.memory.lostLines, ['#42 You said "pie?"']);
  assert.equal(vm.memory.bootText, 'Rolled back');
  assert.equal(vm.memory.badgeState, 'rollback');
  assert.deepEqual(vm.memory.lessons, ['Keep the gravy safe.']);
  const deg = mapMemory({ degraded: true, seq: 3, memory: { backend: 'upstash', boot: 'DEGRADED' } });
  assert.equal(deg.badgeState, 'degraded');
  assert.equal(deg.backendText, 'Upstash Redis (external)');
  assert.equal(deg.showAlert, false);
});

test('history entries erased by rollback keep a lost flag', () => {
  assert.equal(normalizeChatMessage({ role: 'user', text: 'hi', lost: true }).lost, true);
  assert.equal(normalizeChatMessage({ role: 'user', text: 'hi' }).lost, false);
});
