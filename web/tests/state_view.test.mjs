// web/tests/state_view.test.mjs
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  MOODS,
  MOOD_META,
  mapStateToViewModel,
  validateChatMessage,
  normalizeChatMessage,
  formatDurationSeconds,
  getVitalTone,
} from '../state_view.js';

describe('state_view: MOODS & MOOD_META', () => {
  it('defines all 6 contract moods with distinct themes and labels', () => {
    assert.deepEqual(MOODS, ['CONTENT', 'STUFFED', 'HEATED', 'DROWSY', 'GROGGY', 'SHOOK']);
    const themeClasses = new Set();
    for (const mood of MOODS) {
      const meta = MOOD_META[mood];
      assert.ok(meta, `Missing metadata for ${mood}`);
      assert.equal(meta.code, mood);
      assert.ok(meta.themeClass.startsWith('mood-'));
      themeClasses.add(meta.themeClass);
    }
    assert.equal(themeClasses.size, 6, 'Each mood must have a unique theme class');
  });
});

describe('state_view: mapStateToViewModel', () => {
  it('maps a full contract GET /api/state object accurately', () => {
    const sampleState = {
      mood: 'CONTENT',
      mood_reason: "Belly's fine, temper's fine. Pass the gravy.",
      vitals: { stomach: 0.31, temper: 0.08, heartbeat: 0.4 },
      raw: {
        cpu_pct: 8.0,
        mem_pct: 40.1,
        disk_pct: 31.0,
        pantry_pct: 0.0,
        stomach_pct: 31.0,
        uptime_s: 5321.4,
      },
      activity: 'at_table',
      speech: 'Pass the gravy.',
      awake_since: '2026-11-28T18:02:10Z',
      last_wake: { kind: 'cold', slept_s: null },
      last_chat_at: null,
      brain: { mode: 'canned', model: null },
      seq: 0,
      rollback: { detected: false, detected_at: null, lost: [] },
      plan: { guests: [] },
      lessons: [],
      degraded: false,
      family: [],
      server_time: '2026-11-28T18:05:00Z',
    };

    const vm = mapStateToViewModel(sampleState);
    assert.equal(vm.mood, 'CONTENT');
    assert.equal(vm.isDrowsy, false);
    assert.equal(vm.speech, 'Pass the gravy.');
    assert.equal(vm.moodReason, "Belly's fine, temper's fine. Pass the gravy.");
    assert.equal(vm.vitals.stomach.pctText, '31.0%');
    assert.equal(vm.vitals.stomach.widthPct, '31.0%');
    assert.equal(vm.vitals.stomach.detailText, 'Disk 31.0% • Pantry 0.0%');
    assert.equal(vm.vitals.stomach.tone, 'calm');
    assert.equal(vm.vitals.temper.pctText, '8.0%');
    assert.equal(vm.vitals.heartbeat.pctText, '40.1%');
    assert.equal(vm.uptimeText, '1h 28m');
    assert.equal(vm.wakeText, 'Cold boot');
    assert.equal(vm.brain.mode, 'canned');
    assert.equal(vm.brain.badgeText, 'Canned Folk Wisdom');
  });

  it('handles LLM brain mode, warm wake duration, and critical vitals tones', () => {
    const heatedState = {
      mood: 'HEATED',
      mood_reason: 'Argument at the table!',
      vitals: { stomach: 0.85, temper: 0.92, heartbeat: 0.88 },
      raw: {
        cpu_pct: 92.0,
        mem_pct: 88.0,
        disk_pct: 40.0,
        pantry_pct: 85.0,
        stomach_pct: 85.0,
        uptime_s: 125,
      },
      activity: 'at_table',
      speech: 'Do not touch the thermostat!',
      awake_since: '2026-11-28T18:02:10Z',
      last_wake: { kind: 'warm', slept_s: 840 },
      brain: { mode: 'llm', model: 'llama3.2' },
    };

    const vm = mapStateToViewModel(heatedState);
    assert.equal(vm.mood, 'HEATED');
    assert.equal(vm.vitals.stomach.tone, 'critical');
    assert.equal(vm.vitals.temper.tone, 'critical');
    assert.equal(vm.vitals.heartbeat.tone, 'critical');
    assert.equal(vm.wakeText, 'Warm wake (slept 14m)');
    assert.equal(vm.brain.mode, 'llm');
    assert.equal(vm.brain.model, 'llama3.2');
    assert.equal(vm.brain.badgeText, 'LLM (llama3.2)');
  });

  it('gracefully falls back on empty or malformed state objects', () => {
    const vm = mapStateToViewModel(null);
    assert.equal(vm.mood, 'CONTENT');
    assert.ok(vm.speech.length > 0);
    assert.equal(vm.vitals.stomach.ratio, 0);
  });
});

describe('state_view: validateChatMessage', () => {
  it('accepts valid messages of 1..2000 trimmed chars', () => {
    const res = validateChatMessage('  Hello Uncle Gus!  ');
    assert.equal(res.valid, true);
    assert.equal(res.trimmed, 'Hello Uncle Gus!');
    assert.equal(res.error, null);
  });

  it('rejects empty or whitespace-only messages', () => {
    assert.equal(validateChatMessage('').valid, false);
    assert.equal(validateChatMessage('   \n\t  ').valid, false);
  });

  it('accepts exactly 2000 characters and rejects 2001 characters', () => {
    const exact2000 = 'a'.repeat(2000);
    assert.equal(validateChatMessage(exact2000).valid, true);

    const over2000 = 'a'.repeat(2001);
    const res = validateChatMessage(over2000);
    assert.equal(res.valid, false);
    assert.ok(res.error.includes('2000'));
  });
});

describe('state_view: normalizeChatMessage & helpers', () => {
  it('normalizes user and gus messages with source badge', () => {
    const userMsg = normalizeChatMessage({
      role: 'user',
      text: 'Pass the yams',
      ts: '2026-11-28T18:05:00Z',
      mood: 'CONTENT',
      source: null,
    });
    assert.equal(userMsg.role, 'user');
    assert.equal(userMsg.source, null);
    assert.equal(userMsg.sourceBadge, null);

    const gusMsg = normalizeChatMessage({
      role: 'gus',
      text: 'Here you go.',
      ts: '2026-11-28T18:05:02Z',
      mood: 'STUFFED',
      source: 'llm',
    });
    assert.equal(gusMsg.role, 'gus');
    assert.equal(gusMsg.source, 'llm');
    assert.equal(gusMsg.sourceBadge, 'LLM');
    assert.equal(gusMsg.mood, 'STUFFED');
  });

  it('formats durations and vital tones properly', () => {
    assert.equal(formatDurationSeconds(45), '45s');
    assert.equal(formatDurationSeconds(840), '14m');
    assert.equal(formatDurationSeconds(5321.4), '1h 28m');
    assert.equal(getVitalTone('stomach', 0.3), 'calm');
    assert.equal(getVitalTone('stomach', 0.7), 'warning');
    assert.equal(getVitalTone('stomach', 0.8), 'critical');
  });
});
