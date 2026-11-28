// web/state_view.js
// Pure, DOM-free transformation and validation functions for Uncle Gus state & chat.

export const MOODS = Object.freeze([
  'CONTENT',
  'STUFFED',
  'HEATED',
  'DROWSY',
  'GROGGY',
  'SHOOK',
]);

export const MOOD_META = Object.freeze({
  CONTENT: {
    code: 'CONTENT',
    label: 'Content',
    tagline: 'At the table, ready to plan',
    themeClass: 'mood-content',
    badgeText: 'CONTENT • At the Table',
    defaultReason: "Belly's fine, temper's fine. Pass the gravy.",
    activityLabel: 'At the dining table',
    isDrowsy: false,
  },
  STUFFED: {
    code: 'STUFFED',
    label: 'Stuffed',
    tagline: 'Belt undone, pantry overflowing',
    themeClass: 'mood-stuffed',
    badgeText: 'STUFFED • Too Much Turkey',
    defaultReason: "Give me a minute. I'm full of turkey and regret.",
    activityLabel: 'Loosening belt at the table',
    isDrowsy: false,
  },
  HEATED: {
    code: 'HEATED',
    label: 'Heated',
    tagline: 'In a dinner-table argument mood',
    themeClass: 'mood-heated',
    badgeText: 'HEATED • Table Debate',
    defaultReason: 'Who turned up the heat in here? My CPU is cooking.',
    activityLabel: 'Arguing over the gravy boat',
    isDrowsy: false,
  },
  DROWSY: {
    code: 'DROWSY',
    label: 'Drowsy',
    tagline: 'Food coma on the couch',
    themeClass: 'mood-drowsy',
    badgeText: 'DROWSY • Food Coma',
    defaultReason: 'Resting my eyes on the couch. Wake me for pie.',
    activityLabel: 'Dozing on the couch',
    isDrowsy: true,
  },
  GROGGY: {
    code: 'GROGGY',
    label: 'Groggy',
    tagline: 'Just woke up, blinking at the pie',
    themeClass: 'mood-groggy',
    badgeText: 'GROGGY • Just Woke Up',
    defaultReason: 'Hold on, hold on. Who moved the pie while I was out?',
    activityLabel: 'Waking up from a nap',
    isDrowsy: false,
  },
  SHOOK: {
    code: 'SHOOK',
    label: 'Shook',
    tagline: 'Machine rolled back — memory intact',
    themeClass: 'mood-shook',
    badgeText: 'SHOOK • Rollback Detected',
    defaultReason: 'Somebody rewound my evening. I remember.',
    activityLabel: 'Checking the external ledger',
    isDrowsy: false,
  },
});

export const GUS_BIO = Object.freeze({
  name: 'Uncle Gus',
  tagline: 'Roll back the machine, not the memory.',
  age: 'Old enough to remember Thanksgiving 2019. And I do.',
  vibe: 'Warm, dramatic, a little petty, deeply loyal.',
  signature: '"I remember." • "I\'m just saying." • "Pass the gravy."',
});

/**
 * Clamp a number between min and max.
 */
export function clamp(val, min, max) {
  const num = Number(val);
  if (!Number.isFinite(num)) return min;
  return Math.min(max, Math.max(min, num));
}

/**
 * Format seconds into a concise human string: e.g. "45s", "14m 20s", "1h 28m".
 */
export function formatDurationSeconds(seconds) {
  const s = Number(seconds);
  if (!Number.isFinite(s) || s < 0) return '—';
  const totalSec = Math.floor(s);
  if (totalSec < 60) {
    return `${totalSec}s`;
  }
  const mins = Math.floor(totalSec / 60);
  const remSec = totalSec % 60;
  if (mins < 60) {
    return remSec > 0 ? `${mins}m ${remSec}s` : `${mins}m`;
  }
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  if (hours < 24) {
    return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`;
  }
  const days = Math.floor(hours / 24);
  const remHours = hours % 24;
  return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`;
}

/**
 * Format an ISO 8601 UTC timestamp into a readable local or UTC time string.
 */
export function formatIsoTime(isoString) {
  if (!isoString || typeof isoString !== 'string') return '—';
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toISOString().replace('T', ' ').replace(/\.\d+Z$/, 'Z');
}

/**
 * Determine severity level for a vital gauge (0..1) given thresholds.
 */
export function getVitalTone(vitalKey, normalizedRatio) {
  const r = clamp(normalizedRatio, 0, 1);
  if (vitalKey === 'stomach') {
    if (r >= 0.8) return 'critical';
    if (r >= 0.65) return 'warning';
    return 'calm';
  }
  if (vitalKey === 'temper') {
    if (r >= 0.85) return 'critical';
    if (r >= 0.6) return 'warning';
    return 'calm';
  }
  // heartbeat (memory)
  if (r >= 0.85) return 'critical';
  if (r >= 0.7) return 'warning';
  return 'calm';
}

/**
 * Format percentage number to 1 decimal place with %.
 */
export function formatPct(pctValue, fallbackRatio = 0) {
  const num = Number(pctValue);
  if (Number.isFinite(num)) {
    return `${clamp(num, 0, 100).toFixed(1)}%`;
  }
  return `${(clamp(fallbackRatio, 0, 1) * 100).toFixed(1)}%`;
}

/**
 * Map a raw GET /api/state (or POST /api/chat .state) object into a normalized
 * UI view model with safe defaults.
 */
export function mapStateToViewModel(state) {
  const s = state && typeof state === 'object' ? state : {};
  const rawMood = typeof s.mood === 'string' && MOOD_META[s.mood] ? s.mood : 'CONTENT';
  const moodMeta = MOOD_META[rawMood];

  const vitals = s.vitals && typeof s.vitals === 'object' ? s.vitals : {};
  const raw = s.raw && typeof s.raw === 'object' ? s.raw : {};

  const stomachRatio = clamp(
    vitals.stomach !== undefined ? vitals.stomach : (Number(raw.stomach_pct) || 0) / 100,
    0,
    1
  );
  const temperRatio = clamp(
    vitals.temper !== undefined ? vitals.temper : (Number(raw.cpu_pct) || 0) / 100,
    0,
    1
  );
  const heartbeatRatio = clamp(
    vitals.heartbeat !== undefined ? vitals.heartbeat : (Number(raw.mem_pct) || 0) / 100,
    0,
    1
  );

  const stomachPctText = formatPct(raw.stomach_pct, stomachRatio);
  const diskPctText = formatPct(raw.disk_pct, stomachRatio);
  const pantryPctText = formatPct(raw.pantry_pct, 0);
  const cpuPctText = formatPct(raw.cpu_pct, temperRatio);
  const memPctText = formatPct(raw.mem_pct, heartbeatRatio);

  const brain = s.brain && typeof s.brain === 'object' ? s.brain : {};
  const brainMode = brain.mode === 'llm' ? 'llm' : 'canned';
  const brainModel = brainMode === 'llm' && brain.model ? String(brain.model) : null;
  const brainBadgeText = brainMode === 'llm'
    ? `LLM (${brainModel || 'llama3.2'})`
    : 'Canned Folk Wisdom';

  const lastWake = s.last_wake && typeof s.last_wake === 'object' ? s.last_wake : {};
  const wakeKind = lastWake.kind === 'warm' ? 'warm' : 'cold';
  const sleptS = lastWake.slept_s != null ? Number(lastWake.slept_s) : null;
  const wakeText = wakeKind === 'warm' && Number.isFinite(sleptS)
    ? `Warm wake (slept ${formatDurationSeconds(sleptS)})`
    : 'Cold boot';

  const activity = typeof s.activity === 'string' ? s.activity : (
    rawMood === 'DROWSY' ? 'on_couch' : rawMood === 'GROGGY' ? 'waking' : 'at_table'
  );

  const activityDisplay = {
    at_table: 'At the table',
    on_couch: 'On the couch (snoozing)',
    waking: 'Rubbing eyes, waking up',
    sending_invites: 'Sending dinner invites',
    writing: 'Jotting in his notebook',
    loosening_belt: 'Loosening his belt',
  }[activity] || moodMeta.activityLabel;

  const speech = typeof s.speech === 'string' && s.speech.trim().length > 0
    ? s.speech.trim()
    : moodMeta.defaultReason;

  const moodReason = typeof s.mood_reason === 'string' && s.mood_reason.trim().length > 0
    ? s.mood_reason.trim()
    : moodMeta.defaultReason;

  const rollback = s.rollback && typeof s.rollback === 'object' ? s.rollback : {};
  const rollbackDetected = Boolean(rollback.detected) || rawMood === 'SHOOK';
  const lostItems = Array.isArray(rollback.lost) ? rollback.lost : [];

  return {
    mood: rawMood,
    moodMeta,
    moodReason,
    speech,
    activity,
    activityDisplay,
    isDrowsy: rawMood === 'DROWSY',
    vitals: {
      stomach: {
        key: 'stomach',
        label: 'Stomach (Disk & Pantry)',
        ratio: stomachRatio,
        widthPct: `${(stomachRatio * 100).toFixed(1)}%`,
        pctText: stomachPctText,
        detailText: `Disk ${diskPctText} • Pantry ${pantryPctText}`,
        tone: getVitalTone('stomach', stomachRatio),
      },
      temper: {
        key: 'temper',
        label: 'Temper (CPU Load)',
        ratio: temperRatio,
        widthPct: `${(temperRatio * 100).toFixed(1)}%`,
        pctText: cpuPctText,
        detailText: `3-tick avg CPU ${cpuPctText}`,
        tone: getVitalTone('temper', temperRatio),
      },
      heartbeat: {
        key: 'heartbeat',
        label: 'Heartbeat (Memory)',
        ratio: heartbeatRatio,
        widthPct: `${(heartbeatRatio * 100).toFixed(1)}%`,
        pctText: memPctText,
        detailText: `RAM usage ${memPctText}`,
        tone: getVitalTone('heartbeat', heartbeatRatio),
      },
    },
    uptimeText: formatDurationSeconds(raw.uptime_s),
    awakeSinceText: formatIsoTime(s.awake_since),
    serverTimeText: formatIsoTime(s.server_time),
    wakeText,
    brain: {
      mode: brainMode,
      model: brainModel,
      badgeText: brainBadgeText,
    },
    rollback: {
      detected: rollbackDetected,
      detectedAtText: formatIsoTime(rollback.detected_at),
      lostItems,
    },
    memory: mapMemory(s, lostItems, Boolean(rollback.detected)),
  };
}

const BOOT_LABELS = Object.freeze({
  NEWBORN: 'First boot',
  COLD_WAKE: 'Normal restart',
  ROLLED_BACK: 'Rolled back',
  REINCARNATED: 'Body wiped',
  RESYNC: 'Resynced',
  DEGRADED: 'Memory offline',
});

/**
 * DOM-free view model for the M2 memory panel.
 */
export function mapMemory(s, lostItems = [], rollbackDetected = false) {
  const mem = s && typeof s.memory === 'object' && s.memory ? s.memory : {};
  const degraded = Boolean(s && s.degraded);
  const lessons = Array.isArray(s && s.lessons) ? s.lessons.filter((x) => typeof x === 'string') : [];
  const seq = Number.isFinite(Number(s && s.seq)) ? Number(s.seq) : 0;
  const backendText = mem.backend === 'upstash'
    ? 'Upstash Redis (external)'
    : mem.backend === 'local-file' ? 'Local file (simulated external)' : (mem.backend || '—');
  let badgeText = 'Remembering';
  let badgeState = 'ok';
  if (degraded) { badgeText = "Can't quite remember"; badgeState = 'degraded'; }
  else if (rollbackDetected) { badgeText = 'Rolled back, remembers'; badgeState = 'rollback'; }
  return {
    seq,
    seqText: String(seq),
    bootText: BOOT_LABELS[mem.boot] || (mem.boot ? String(mem.boot) : '—'),
    backendText,
    degraded,
    badgeText,
    badgeState,
    lessons,
    showAlert: rollbackDetected && lostItems.length > 0,
    lostLines: lostItems.map((it) => `#${it && it.seq != null ? it.seq : '?'} ${it && it.label ? it.label : (it && it.kind) || 'event'}`),
  };
}

/**
 * Validate and trim a chat message according to POST /api/chat contract:
 * 1..2000 chars after trimming.
 */
export function validateChatMessage(rawInput) {
  if (typeof rawInput !== 'string') {
    return {
      valid: false,
      trimmed: '',
      length: 0,
      remaining: 2000,
      error: 'Message must be a text string.',
    };
  }
  const trimmed = rawInput.trim();
  const length = trimmed.length;
  const remaining = 2000 - length;

  if (length === 0) {
    return {
      valid: false,
      trimmed: '',
      length: 0,
      remaining: 2000,
      error: 'Speak up! Type a message for Uncle Gus first.',
    };
  }
  if (length > 2000) {
    return {
      valid: false,
      trimmed,
      length,
      remaining,
      error: `Keep it under 2000 characters (currently ${length}). Uncle Gus doesn't read novels at the dinner table.`,
    };
  }
  return {
    valid: true,
    trimmed,
    length,
    remaining,
    error: null,
  };
}

/**
 * Normalize a message record from GET /api/history or POST /api/chat into a unified item.
 */
export function normalizeChatMessage(msg, index = 0) {
  const m = msg && typeof msg === 'object' ? msg : {};
  const role = m.role === 'user' ? 'user' : 'gus';
  const text = typeof m.text === 'string' ? m.text : '';
  const ts = typeof m.ts === 'string' ? m.ts : new Date().toISOString().replace(/\.\d+Z$/, 'Z');
  const mood = typeof m.mood === 'string' && MOOD_META[m.mood] ? m.mood : 'CONTENT';
  const source = role === 'gus' ? (m.source === 'llm' ? 'llm' : 'canned') : null;

  return {
    id: m.id || `${role}-${ts}-${index}`,
    role,
    text,
    ts,
    timeLabel: formatTimeOnly(ts),
    mood,
    moodLabel: MOOD_META[mood].label,
    source,
    sourceBadge: source === 'llm' ? 'LLM' : source === 'canned' ? 'Canned' : null,
    lost: Boolean(m.lost),
  };
}

function formatTimeOnly(isoString) {
  if (!isoString || typeof isoString !== 'string') return '';
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return '';
  const hh = String(d.getUTCHours()).padStart(2, '0');
  const mm = String(d.getUTCMinutes()).padStart(2, '0');
  const ss = String(d.getUTCSeconds()).padStart(2, '0');
  return `${hh}:${mm}:${ss} UTC`;
}
