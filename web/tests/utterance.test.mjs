// web/tests/utterance.test.mjs — M6 §2.3: Gus's bubble speaks each utterance once.
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  BUBBLE_MIN_MS, BUBBLE_MAX_MS, STALE_CHAT_MS,
  utteranceFromState, readingDurationMs, createUtteranceTracker,
} from '../dialogue/utterance.js';
import { createMockAdapter } from '../mock.js';

const moodState = (over = {}) => ({
  mood: 'HEATED',
  mood_reason: "Temper's at 73%. Don't poke the turkey.",
  speech: "Temper's at 73%. Don't poke the turkey.",
  last_chat_at: null,
  server_time: '2026-11-26T18:00:00Z',
  rollback: { detected: false, detected_at: null },
  ...over,
});
const chatState = (over = {}) => ({
  mood: 'CONTENT',
  mood_reason: "Belly's fine, temper's fine. Pass the gravy.",
  speech: 'Aunt Lisa is bringing the pie.',
  last_chat_at: '2026-11-26T18:00:10Z',
  server_time: '2026-11-26T18:00:11Z',
  rollback: { detected: false, detected_at: null },
  ...over,
});

describe('M6 bubble: utterance identity', () => {
  it('a mood line is keyed by the mood, not by its text (the numbers change every poll)', () => {
    const a = utteranceFromState(moodState());
    const b = utteranceFromState(moodState({ mood_reason: "Temper's at 91%. Don't poke the turkey.", speech: "Temper's at 91%. Don't poke the turkey.", server_time: '2026-11-26T18:00:02Z' }));
    assert.equal(a.kind, 'mood');
    assert.equal(a.key, b.key);
    assert.equal(a.key, 'mood|HEATED|');
    assert.notEqual(utteranceFromState(moodState({ mood: 'STUFFED' })).key, a.key);
  });

  it('a chat reply is keyed by last_chat_at + text: the same words said again are a new utterance', () => {
    const a = utteranceFromState(chatState());
    assert.equal(a.kind, 'chat');
    assert.equal(a.text, 'Aunt Lisa is bringing the pie.');
    assert.equal(a.ageMs, 1000);
    assert.equal(utteranceFromState(chatState({ server_time: '2026-11-26T18:05:00Z', mood: 'STUFFED' })).key, a.key, 'later polls keep the identity');
    assert.notEqual(utteranceFromState(chatState({ last_chat_at: '2026-11-26T18:01:00Z' })).key, a.key);
    assert.notEqual(utteranceFromState(chatState({ speech: 'Ray is on rolls.' })).key, a.key);
  });

  it('after a rollback (speech cleared by the backend) the SHOOK line is a new utterance per restore', () => {
    const shook = (at) => chatState({ mood: 'SHOOK', mood_reason: 'Somebody rewound my evening. I remember.', speech: 'Somebody rewound my evening. I remember.', rollback: { detected: true, detected_at: at } });
    const a = utteranceFromState(shook('2026-11-26T18:10:00Z'));
    assert.equal(a.kind, 'mood');
    assert.notEqual(a.key, utteranceFromState(shook('2026-11-26T19:10:00Z')).key);
  });

  it('handles missing or empty state without inventing speech', () => {
    assert.equal(utteranceFromState(null), null);
    assert.equal(utteranceFromState({}), null);
    assert.equal(utteranceFromState({}, 'Fallback line.').text, 'Fallback line.');
    assert.equal(utteranceFromState({ mood: 'NOPE', speech: ' hi ' }).key, 'mood|CONTENT|');
  });
});

describe('M6 bubble: reading time', () => {
  it('scales with length between about 4 s and 10 s', () => {
    assert.equal(BUBBLE_MIN_MS, 4000);
    assert.equal(BUBBLE_MAX_MS, 10000);
    assert.equal(readingDurationMs(''), 4000);
    assert.equal(readingDurationMs('Pass the gravy.'), 4000);
    assert.equal(readingDurationMs('x'.repeat(400)), 10000);
    const mid = readingDurationMs('x'.repeat(90));
    assert.ok(mid > 4000 && mid < 10000, String(mid));
    let prev = 0;
    for (let n = 0; n <= 200; n += 10) {
      const ms = readingDurationMs('x'.repeat(n));
      assert.ok(ms >= prev);
      prev = ms;
    }
  });
});

describe('M6 bubble: dedupe (type once, never replay)', () => {
  it('30 s of polling the same mood with changing numbers speaks exactly once', () => {
    const tracker = createUtteranceTracker();
    let spoken = 0;
    for (let i = 0; i < 20; i += 1) {
      const line = `Temper's at ${60 + i}%. Don't poke the turkey.`;
      const r = tracker.observe(moodState({ mood_reason: line, speech: line, server_time: `2026-11-26T18:00:${String(i).padStart(2, '0')}Z` }));
      if (r.speak) spoken += 1;
    }
    assert.equal(spoken, 1);
  });

  it('identical polls of a chat reply never restart it; a new reply speaks once', () => {
    const tracker = createUtteranceTracker();
    const said = [];
    const feed = (s) => { const r = tracker.observe(s); if (r.speak) said.push(r.utterance.text); };
    feed(moodState({ mood: 'CONTENT' }));
    for (let i = 0; i < 10; i += 1) feed(chatState());
    feed(chatState({ mood: 'STUFFED', mood_reason: "Belly's at 82%. Somebody loosen my belt." })); // mood changes, reply stays
    for (let i = 0; i < 10; i += 1) feed(chatState({ speech: 'Ray is on rolls.', last_chat_at: '2026-11-26T18:02:00Z', server_time: '2026-11-26T18:02:01Z' }));
    assert.deepEqual(said, ["Temper's at 73%. Don't poke the turkey.", 'Aunt Lisa is bringing the pie.', 'Ray is on rolls.']);
  });

  it('a reply shown in the dialogue box or a book is consumed: closing the panel replays nothing', () => {
    const tracker = createUtteranceTracker();
    assert.equal(tracker.observe(moodState()).speak, true);
    assert.equal(tracker.observe(chatState(), { suppressed: true }).speak, false); // dialogue open
    assert.equal(tracker.observe(chatState(), { suppressed: true }).speak, false);
    assert.equal(tracker.observe(chatState(), { suppressed: false }).speak, false); // panel closed
    assert.equal(tracker.observe(chatState()).speak, false); // tab focused again, another poll
    assert.equal(tracker.getLastKey(), utteranceFromState(chatState()).key);
  });

  it('a page load never replays an old reply, but a fresh one (or the mood line) is spoken once', () => {
    const old = chatState({ server_time: '2026-11-26T19:00:00Z' }); // an hour after last_chat_at
    assert.ok(utteranceFromState(old).ageMs > STALE_CHAT_MS);
    const t1 = createUtteranceTracker();
    assert.equal(t1.observe(old).speak, false);
    assert.equal(t1.observe(old).speak, false);
    const t2 = createUtteranceTracker();
    assert.equal(t2.observe(chatState()).speak, true);
    assert.equal(t2.observe(chatState()).speak, false);
    const t3 = createUtteranceTracker();
    assert.equal(t3.observe(moodState()).speak, true);
  });

  it('the offline mock adapter: every distinct utterance is spoken at most once across polls', async () => {
    const api = createMockAdapter();
    const tracker = createUtteranceTracker();
    const spoken = [];
    const distinct = new Set();
    const feed = (state) => {
      distinct.add(utteranceFromState(state).key);
      const r = tracker.observe(state);
      if (r.speak) spoken.push(r.utterance.key);
    };
    for (let i = 0; i < 12; i += 1) feed(await api.getState());
    const res = await api.sendChat({ message: 'Who brings the pie?' });
    feed(res.state);
    assert.ok(spoken.includes(utteranceFromState(res.state).key), 'the fresh reply is spoken');
    for (let i = 0; i < 12; i += 1) feed(await api.getState());
    assert.equal(new Set(spoken).size, spoken.length, 'an utterance was spoken twice');
    assert.ok(spoken.length <= distinct.size);
  });
});

describe('M6 bubble: scene wiring', () => {
  const scene = readFileSync(new URL('../scene/scene.js', import.meta.url), 'utf8');
  it('chat history is not a bubble source and there is one dismiss timer', () => {
    assert.doesNotMatch(scene, /ev\.type === 'history'/);
    assert.doesNotMatch(scene, /chatOverrideUntil|CHAT_BUBBLE_MS/);
    assert.equal(scene.match(/bubbleTimer = win\.setTimeout\(/g).length, 1);
    assert.match(scene, /utterances\.observe\(state, \{ suppressed: conversationSurfaceOpen\(\)/);
  });
  it('Gus (hotspot and bubble) opens the dialogue box', () => {
    assert.match(scene, /dialogue\.open\(\{ source: 'hotspot' \}\)/);
    assert.match(scene, /dialogue\.open\(\{ source: 'bubble' \}\)/);
  });
});
