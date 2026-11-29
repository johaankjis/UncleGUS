// web/mock.js
// Mock adapter matching docs/M1_CONTRACT.md JSON shapes 100%.
// Enabled when `?mock=1` is present in the URL.

import { MOODS } from './state_view.js';

export const CANNED_REPLIES_BY_MOOD = Object.freeze({
  CONTENT: [
    "Turkey's in the oven and the gravy is smooth. Who's bringing the pecan pie?",
    "Belly's fine, temper's fine. Tell Aunt Lisa not to skimp on the sage this year.",
    "I've got the seating chart right here. Nobody touches the thermostat while I'm carving.",
    "Pass the cranberry sauce. The real kind, not the can-shaped jelly—though I'll eat that too.",
  ],
  STUFFED: [
    "Give me a minute. I'm full of turkey and regret. Can I loosen my belt and clear the pantry?",
    "Oof. Eighty-six percent stuffing by volume. Don't even say the word 'seconds' near me.",
    "My pantry disk is bursting at the seams. One more casserole and this Sprite's gonna pop a button.",
    "If anyone needs me, I'll be breathing very shallowly until the yams settle.",
  ],
  HEATED: [
    "Oh, so NOW everybody's an expert on basting?! My CPU's at eighty-eight percent, don't test me!",
    "Keep talking about dry brisket and see who gets a folding chair by the coat rack. I'm just saying.",
    "All four cores are running hot and somebody still hasn't RSVP'd. Unbelievable.",
    "Fine! I'll write it down! Just stop tapping the gravy ladle while I'm thinking!",
  ],
  DROWSY: [
    "Yaaawn... I'm just resting my eyes on the couch during the third quarter. Don't touch the pie.",
    "Four minutes of peace and quiet... pass me that throw pillow...",
    "Mmmph. Wake me when the coffee's brewed. Zzz...",
  ],
  GROGGY: [
    "Hold on, hold on—who moved the pie? How long was I out on that couch?",
    "Blinking the sleep out of my eyes. Give an old uncle forty-five seconds to find his slippers.",
    "Wait a minute... the game's in overtime? Somebody pour me a cup of decaf.",
  ],
  SHOOK: [
    "Hold everything. Somebody rewound my machine! The disk went back, but I remember every single word.",
    "Oh no you don't. You restored a checkpoint, didn't you? My notebook's gone, but my soul ledger isn't!",
    "Something's missing from the table. I can feel it. You can roll back the computer, you can't roll back Uncle Gus.",
  ],
});

const MOOD_PRESETS = Object.freeze({
  CONTENT: {
    mood: 'CONTENT',
    mood_reason: "Belly's fine, temper's fine. Pass the gravy.",
    baseVitals: { disk_pct: 31.0, pantry_pct: 18.5, cpu_pct: 11.0, mem_pct: 40.2 },
    activity: 'at_table',
    last_wake: { kind: 'cold', slept_s: null },
    rollback: { detected: false, detected_at: null, lost: [] },
    lessons: [],
  },
  STUFFED: {
    mood: 'STUFFED',
    mood_reason: 'Pantry is packed to the rafters (86.4%). Belt is on the last notch.',
    baseVitals: { disk_pct: 34.0, pantry_pct: 86.4, cpu_pct: 19.5, mem_pct: 48.0 },
    activity: 'at_table',
    last_wake: { kind: 'cold', slept_s: null },
    rollback: { detected: false, detected_at: null, lost: [] },
    lessons: [],
  },
  HEATED: {
    mood: 'HEATED',
    mood_reason: 'CPU has been over 85% for 3 ticks straight. Table debate is getting spicy!',
    baseVitals: { disk_pct: 33.2, pantry_pct: 42.0, cpu_pct: 91.2, mem_pct: 62.5 },
    activity: 'at_table',
    last_wake: { kind: 'cold', slept_s: null },
    rollback: { detected: false, detected_at: null, lost: [] },
    lessons: [],
  },
  DROWSY: {
    mood: 'DROWSY',
    mood_reason: 'No table chatter for a stretch. Sinking into a turkey coma on the couch.',
    baseVitals: { disk_pct: 31.5, pantry_pct: 55.0, cpu_pct: 4.2, mem_pct: 38.0 },
    activity: 'on_couch',
    last_wake: { kind: 'cold', slept_s: null },
    rollback: { detected: false, detected_at: null, lost: [] },
    lessons: [],
  },
  GROGGY: {
    mood: 'GROGGY',
    mood_reason: 'Just woke up from a 14-minute couch nap. Still looking for my glasses.',
    baseVitals: { disk_pct: 31.5, pantry_pct: 52.0, cpu_pct: 22.4, mem_pct: 41.0 },
    activity: 'waking',
    last_wake: { kind: 'warm', slept_s: 840 },
    rollback: { detected: false, detected_at: null, lost: [] },
    lessons: [],
  },
  SHOOK: {
    mood: 'SHOOK',
    mood_reason: 'Checkpoint restore detected! Local notes vanished, but external memory remembers.',
    baseVitals: { disk_pct: 28.0, pantry_pct: 12.0, cpu_pct: 64.0, mem_pct: 51.3 },
    activity: 'at_table',
    last_wake: { kind: 'cold', slept_s: null },
    rollback: {
      detected: true,
      detected_at: '2026-11-28T18:31:02Z',
      lost: [
        { seq: 42, kind: 'wrote_note', label: 'Ode to Gravy' },
        { seq: 43, kind: 'action_done', label: 'Invites sent (4)' },
      ],
    },
    lessons: ['Installing fancy_gravy got me rolled back. Never again.'],
  },
});

function toIsoSeconds(date = new Date()) {
  return date.toISOString().replace(/\.\d+Z$/, 'Z');
}

function round1(num) {
  return Math.round(Math.max(0, Math.min(100, num)) * 10) / 10;
}

function round2(num) {
  return Math.round(Math.max(0, Math.min(1, num)) * 100) / 100;
}

/**
 * Create a stateful mock adapter instance that implements:
 * - getState() -> GET /api/state shape
 * - getHistory() -> GET /api/history shape
 * - sendChat(body) -> POST /api/chat shape (or throws status 422 error on invalid message)
 * - getHealth() -> GET /api/health shape
 * - setMood(mood) / cycleMood() -> manual or auto mood cycling for mock inspection
 */
export function createMockAdapter({
  initialMood = 'CONTENT',
  autoCycleEveryTicks = 8,
  nowFn = () => new Date(),
} = {}) {
  let moodIndex = Math.max(0, MOODS.indexOf(initialMood));
  let tickCount = 0;
  let pinnedMood = null; // If user explicitly picks a mood in mock toolbar
  const bootTime = new Date(nowFn().getTime() - 5321 * 1000);
  const awakeSinceIso = toIsoSeconds(bootTime);
  let lastChatAtIso = toIsoSeconds(new Date(nowFn().getTime() - 120 * 1000));
  let lastReplyIndexByMood = {};
  let currentSpeech = CANNED_REPLIES_BY_MOOD[MOODS[moodIndex]][0];

  const messages = [
    {
      role: 'gus',
      text: "Pull up a chair! Belly's at 31%, temper's cool, and I still remember Thanksgiving 2019. What are we planning first?",
      ts: toIsoSeconds(new Date(nowFn().getTime() - 180 * 1000)),
      mood: 'CONTENT',
      source: 'canned',
    },
    {
      role: 'user',
      text: 'Hey Uncle Gus, how are you feeling on the Sprite today?',
      ts: toIsoSeconds(new Date(nowFn().getTime() - 125 * 1000)),
      mood: 'CONTENT',
      source: null,
    },
    {
      role: 'gus',
      text: "Turkey's in the oven and the gravy is smooth. Who's bringing the pecan pie?",
      ts: lastChatAtIso,
      mood: 'CONTENT',
      source: 'canned',
    },
  ];

  function getCurrentMood() {
    if (pinnedMood && MOODS.includes(pinnedMood)) {
      return pinnedMood;
    }
    return MOODS[moodIndex % MOODS.length];
  }

  function pickNextReply(mood) {
    const pool = CANNED_REPLIES_BY_MOOD[mood] || CANNED_REPLIES_BY_MOOD.CONTENT;
    const prevIdx = lastReplyIndexByMood[mood] ?? -1;
    const nextIdx = (prevIdx + 1) % pool.length;
    lastReplyIndexByMood[mood] = nextIdx;
    return pool[nextIdx];
  }

  let overrideStomachPct = null;
  let customLessons = null;
  let customSeqBoost = 0;
  let customRollbackCount = 0;
  // Stamped once per triggerRollback(), like gus/memory.py reconcile(): a fresh value on
  // every poll would look like a new rollback each time and restart the VHS rewind forever.
  let customDetectedAtIso = null;

  function buildStateSnapshot() {
    const now = nowFn();
    const mood = getCurrentMood();
    const preset = MOOD_PRESETS[mood] || MOOD_PRESETS.CONTENT;

    // Gentle deterministic sinusoidal fluctuation so gauges breathe realistically
    const waveA = Math.sin(tickCount * 0.7) * 2.4;
    const waveB = Math.cos(tickCount * 0.5) * 1.8;

    const disk_pct = round1(preset.baseVitals.disk_pct + waveB * 0.3);
    const pantry_pct =
      overrideStomachPct !== null
        ? round1(overrideStomachPct)
        : round1(preset.baseVitals.pantry_pct + waveA * 0.6);
    const stomach_pct =
      overrideStomachPct !== null
        ? round1(overrideStomachPct)
        : round1(Math.max(disk_pct, pantry_pct));
    const cpu_pct = round1(
      mood === 'HEATED'
        ? Math.max(85.5, preset.baseVitals.cpu_pct + waveA)
        : Math.max(2.0, preset.baseVitals.cpu_pct + waveA)
    );
    const mem_pct = round1(preset.baseVitals.mem_pct + waveB * 0.5);
    const uptime_s = Math.round(Math.max(0, (now.getTime() - bootTime.getTime()) / 1000) * 10) / 10;

    const baseSeq = preset.rollback.detected ? 45 : 41;
    const activeLessons = customLessons !== null ? customLessons : [...(preset.lessons || [])];
    const detectedAt =
      customRollbackCount > 0 && preset.rollback.detected
        ? customDetectedAtIso
        : preset.rollback.detected_at || null;
    const restoreId = preset.rollback.detected
      ? customRollbackCount > 0
        ? `mock-restore-${customRollbackCount}`
        : 'mock-restore'
      : null;

    return {
      mood,
      mood_reason: preset.mood_reason,
      vitals: {
        stomach: round2(stomach_pct / 100),
        temper: round2(cpu_pct / 100),
        heartbeat: round2(mem_pct / 100),
      },
      raw: {
        cpu_pct,
        mem_pct,
        disk_pct,
        pantry_pct,
        stomach_pct,
        uptime_s,
      },
      activity: preset.activity,
      speech: currentSpeech || preset.mood_reason,
      awake_since: awakeSinceIso,
      last_wake: { ...preset.last_wake },
      last_chat_at: lastChatAtIso,
      brain: { mode: 'canned', model: null },
      seq: baseSeq + customSeqBoost,
      rollback: {
        detected: Boolean(preset.rollback.detected),
        active: Boolean(preset.rollback.detected),
        detected_at: detectedAt,
        lost: (preset.rollback.lost || []).map((x) => ({ ...x })),
        restore_id: restoreId,
        diverged: false,
      },
      plan: { guests: [] },
      lessons: activeLessons,
      degraded: false,
      memory: {
        soul: 'gus',
        backend: 'local-file',
        external: false,
        boot: preset.rollback.detected ? 'ROLLED_BACK' : 'COLD_WAKE',
      },
      family: [],
      server_time: toIsoSeconds(now),
    };
  }

  return {
    isMock: true,

    async getState() {
      tickCount += 1;
      if (!pinnedMood && autoCycleEveryTicks > 0 && tickCount % autoCycleEveryTicks === 0) {
        moodIndex = (moodIndex + 1) % MOODS.length;
        const nextMood = MOODS[moodIndex];
        currentSpeech = pickNextReply(nextMood);
      }
      return buildStateSnapshot();
    },

    async getHistory() {
      return {
        messages: messages.slice(-50).map((m) => ({ ...m })),
      };
    },

    async sendChat(payload) {
      if (!payload || typeof payload !== 'object' || typeof payload.message !== 'string') {
        const err = new Error('Unprocessable Entity');
        err.status = 422;
        err.body = { detail: 'Field "message" is required and must be a string.' };
        throw err;
      }

      const trimmed = payload.message.trim();
      if (trimmed.length < 1 || trimmed.length > 2000) {
        const err = new Error('Unprocessable Entity');
        err.status = 422;
        err.body = {
          detail: trimmed.length < 1
            ? 'Message cannot be empty or whitespace.'
            : 'Message exceeds maximum length of 2000 characters.',
        };
        throw err;
      }

      const nowIso = toIsoSeconds(nowFn());

      // Contract: "A chat clears DROWSY immediately (the returned state reflects it)."
      if (getCurrentMood() === 'DROWSY') {
        if (pinnedMood === 'DROWSY') {
          pinnedMood = 'CONTENT';
        } else {
          moodIndex = MOODS.indexOf('CONTENT');
        }
      }

      const activeMood = getCurrentMood();

      messages.push({
        role: 'user',
        text: trimmed,
        ts: nowIso,
        mood: activeMood,
        source: null,
      });

      const reply = pickNextReply(activeMood);
      currentSpeech = reply;
      lastChatAtIso = nowIso;
      customSeqBoost += 1;

      messages.push({
        role: 'gus',
        text: reply,
        ts: nowIso,
        mood: activeMood,
        source: 'canned',
      });

      const stateAfter = buildStateSnapshot();
      return {
        reply,
        source: 'canned',
        mood: activeMood,
        tool_results: [],
        state: stateAfter,
      };
    },

    async getHealth() {
      return { ok: true };
    },

    setMood(targetMood) {
      if (targetMood === 'AUTO') {
        pinnedMood = null;
        return getCurrentMood();
      }
      if (MOODS.includes(targetMood)) {
        pinnedMood = targetMood;
        moodIndex = MOODS.indexOf(targetMood);
        currentSpeech = pickNextReply(targetMood);
      }
      return getCurrentMood();
    },

    cycleMood() {
      pinnedMood = null;
      moodIndex = (moodIndex + 1) % MOODS.length;
      const m = MOODS[moodIndex];
      currentSpeech = pickNextReply(m);
      return m;
    },

    getPinnedMood() {
      return pinnedMood;
    },

    setStomach(ratioOrPct) {
      if (ratioOrPct === null || ratioOrPct === undefined) {
        overrideStomachPct = null;
        return null;
      }
      const num = Number(ratioOrPct);
      if (!Number.isFinite(num)) return overrideStomachPct;
      const pct = num <= 1 && num >= 0 ? num * 100 : num;
      overrideStomachPct = round1(Math.max(0, Math.min(100, pct)));
      return overrideStomachPct;
    },

    cycleStomach() {
      const steps = [10, 28, 45, 62, 78, 92, 100, 0];
      const current = overrideStomachPct ?? 31;
      const nextIdx = (steps.findIndex((s) => Math.abs(s - current) < 8) + 1) % steps.length;
      overrideStomachPct = steps[nextIdx];
      return overrideStomachPct;
    },

    recallMemory() {
      customSeqBoost += 1;
      const extraPool = [
        'Installing fancy_gravy got me rolled back. Never again.',
        'Never let Cousin Greg near the Sprite checkpoint button before dessert.',
        'Thanksgiving 2019: 4 invites sent via spritesoul.once() — never double-send.',
      ];
      const base = customLessons || [...(MOOD_PRESETS[getCurrentMood()]?.lessons || [])];
      const nextLesson = extraPool[customSeqBoost % extraPool.length];
      if (!base.includes(nextLesson)) {
        customLessons = [...base, nextLesson];
      } else {
        customLessons = [...base];
      }
      currentSpeech = `I remember everything in my soul notebook: "${nextLesson}"`;
      lastChatAtIso = toIsoSeconds(nowFn());
      return customLessons;
    },

    triggerRollback() {
      customRollbackCount += 1;
      customDetectedAtIso = toIsoSeconds(nowFn());
      customSeqBoost += 1;
      pinnedMood = 'SHOOK';
      moodIndex = MOODS.indexOf('SHOOK');
      currentSpeech = pickNextReply('SHOOK');
      return getCurrentMood();
    },
  };
}
