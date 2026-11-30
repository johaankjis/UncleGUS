// web/dialogue/family.js — M6 §2.2: the family dialogue scheduler.
// Pure and DOM-free: an injectable clock and an injectable (seedable) random source,
// tested in web/tests/family.test.mjs.
//
// SCRIPTED LINES ONLY. This module never calls the network, never calls a model and
// never talks to the backend: a family line is decoration in the room. It is not chat
// history, not memory and not part of Gus's soul. Its only input is the polled
// /api/state (observeState) and what the room tells it on each tick (paused / is Gus
// speaking / who can be seen).
//
// Rules (docs/M6_CONTRACT.md §2.2):
//   * one speaker at a time, Gus or family; Gus's live conversation always wins
//     (a family line on screen is dropped the moment Gus speaks);
//   * a line stays up 3–5 s; at least 15 s pass between two family lines;
//   * an idle remark comes 30–60 s (randomized) after the previous line;
//   * nothing is said while paused (dialogue box or a book open, VHS rewind or
//     notebook recall playing, tab hidden); a reaction waits for the pause to end,
//     so June is confused only after the rewind animation is over;
//   * a reaction whose speaker is walking or off-screen waits, then is skipped.

export const FAMILY = Object.freeze({
  lisa: Object.freeze({ id: 'lisa', name: 'Aunt Lisa' }),
  june: Object.freeze({ id: 'june', name: 'Grandma June' }),
  ray: Object.freeze({ id: 'ray', name: 'Cousin Ray' }),
});
export const FAMILY_IDS = Object.freeze(Object.keys(FAMILY));

export const FAMILY_DEFAULTS = Object.freeze({
  lineMinMs: 3000, // a line stays up 3–5 s
  lineMaxMs: 5000,
  minGapMs: 15000, // end of one family line -> start of the next
  idleMinMs: 30000, // an idle remark 30–60 s after the previous line started
  idleMaxMs: 60000,
  triggerTtlMs: 45000, // a reaction that could not be said in time is skipped
  afterGusMs: 1500, // quiet beat after Gus stops speaking
  resumeDelayMs: 900, // quiet beat after a pause ends (the rewind just finished)
  resumeIdleDelayMs: 8000, // no idle chatter right as a book closes
  idleRetryMs: 5000, // nobody visible for an idle remark: try again later
});

/** Trigger kind -> who reacts. The trigger table of the contract. */
export const TRIGGER_SPEAKER = Object.freeze({
  guest_added: 'lisa',
  dish_assigned: 'june',
  mood_stuffed: 'lisa',
  mood_heated: 'ray',
  mood_drowsy: 'ray',
  rollback: 'june',
});
const TRIGGER_PRIORITY = ['rollback', 'mood_drowsy', 'mood_heated', 'mood_stuffed', 'guest_added', 'dish_assigned'];
const MOOD_TRIGGER = Object.freeze({ STUFFED: 'mood_stuffed', HEATED: 'mood_heated', DROWSY: 'mood_drowsy' });

/** The whole script. {name} / {names} / {dish} are filled from the plan. */
export const FAMILY_LINES = Object.freeze({
  guest_added: Object.freeze([
    'Welcome to the table, {name}!',
    "{name}! So glad you're coming. Pull up a chair.",
    'Oh good, {name} made the list. Welcome, hon!',
  ]),
  guests_added: Object.freeze([
    'Welcome, {names}! The more the merrier.',
    '{names}: welcome! We will squeeze in more chairs.',
  ]),
  dish_assigned: Object.freeze([
    "{dish}? Oh, {name}, that's my favorite.",
    "{name} is bringing {dish}. Now that's a proper Thanksgiving.",
    'Mmm, {dish}. Save me a corner of that, {name}.',
  ]),
  mood_stuffed: Object.freeze([
    'Gus, that was your third plate. I counted.',
    'Somebody hide the stuffing before Gus finds it again.',
    "Loosen the belt, Gus. Nobody's judging. Much.",
  ]),
  mood_heated: Object.freeze([
    "Easy, Uncle Gus. It's only the second quarter.",
    'That was a terrible call, though. The ref needs glasses.',
    'Uh oh. Gus saw the score.',
  ]),
  mood_drowsy: Object.freeze([
    "And he's out. Classic Uncle Gus.",
    'Is Gus asleep already? Kickoff was ten minutes ago.',
    "Shh, he's nodding off. Nobody touch the remote.",
  ]),
  rollback: Object.freeze([
    "Wait... didn't we just do this part?",
    'Funny. I could swear I already passed the rolls.',
    'Did the clock just jump backwards, or is it me?',
  ]),
  idle: Object.freeze({
    lisa: Object.freeze([
      'The gravy turned out nice this year.',
      'Who wants more cranberry sauce?',
      'June, your rolls are perfect again.',
      'I do love the smell of that fire.',
      'Save room for pie, everybody.',
    ]),
    june: Object.freeze([
      'In my day we cooked the bird all night.',
      'Mind the good tablecloth, dears.',
      "That pie won't last the hour.",
      'Such a lovely fire tonight.',
      'Has anyone seen my reading glasses?',
    ]),
    ray: Object.freeze([
      'Come on, defense!',
      'Anyone else want a refill?',
      "Best game of the season, I'm telling you.",
      'Is there any pie left?',
      'Flag on the play. Unbelievable.',
    ]),
  }),
});

/** Deterministic PRNG (mulberry32) for tests and reproducible demos. Returns () -> [0, 1). */
export function seededRandom(seed = 1) {
  let a = (Number(seed) || 0) >>> 0;
  return function next() {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** How long a family line stays on screen: scales with length inside [lineMin, lineMax]. */
export function lineDurationMs(text, config = FAMILY_DEFAULTS) {
  const len = String(text || '').length;
  return Math.min(config.lineMaxMs, Math.max(config.lineMinMs, 2200 + len * 45));
}

function clean(value, max) {
  const t = String(value == null ? '' : value).replace(/\s+/g, ' ').trim();
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

/** The parts of /api/state the family reacts to. */
export function familySnapshot(state) {
  const s = state && typeof state === 'object' ? state : {};
  const plan = s.plan && typeof s.plan === 'object' ? s.plan : {};
  const guests = {};
  for (const g of Array.isArray(plan.guests) ? plan.guests : []) {
    if (!g || typeof g !== 'object' || g.id == null) continue;
    guests[String(g.id)] = { name: clean(g.name, 24), dish: clean(g.dish, 32) };
  }
  const rb = s.rollback && typeof s.rollback === 'object' ? s.rollback : {};
  const restores = [];
  for (const r of Array.isArray(s.rollback_history) ? s.rollback_history : []) {
    if (r && typeof r === 'object' && r.restore_id != null) restores.push(String(r.restore_id));
  }
  return {
    mood: typeof s.mood === 'string' ? s.mood : 'CONTENT',
    guests,
    restores,
    rollbackDetected: Boolean(rb.detected),
    rollbackAt: typeof rb.detected_at === 'string' ? rb.detected_at : null,
  };
}

/**
 * Pure trigger detection between two snapshots (familySnapshot). The first snapshot of a
 * page load is a baseline for guests, dishes and mood (nothing that already existed is
 * announced), with one exception: a PENDING rollback report (`rollback.detected`, which
 * lasts until the next service restart) makes June react, because the room replays the
 * rewind on that same first load (room.js detectRollbackEdge). This is the case of a
 * reload right after a real `sprite restore`.
 * @returns {{kind: string, speaker: string, data: object}[]}
 */
export function detectFamilyTriggers(prev, next) {
  if (!next) return [];
  if (!prev) return next.rollbackDetected ? [{ kind: 'rollback', speaker: TRIGGER_SPEAKER.rollback, data: {} }] : [];
  const out = [];
  const push = (kind, data = {}) => out.push({ kind, speaker: TRIGGER_SPEAKER[kind], data });

  const newRestore = next.restores.some((id) => !prev.restores.includes(id));
  const newDetection =
    next.rollbackDetected && (!prev.rollbackDetected || (next.rollbackAt !== null && next.rollbackAt !== prev.rollbackAt));
  if (newRestore || newDetection) push('rollback');

  if (next.mood !== prev.mood && MOOD_TRIGGER[next.mood]) push(MOOD_TRIGGER[next.mood]);

  const added = Object.keys(next.guests).filter((id) => !(id in prev.guests) && next.guests[id].name);
  if (added.length > 0) push('guest_added', { names: added.map((id) => next.guests[id].name) });

  for (const id of Object.keys(next.guests)) {
    const g = next.guests[id];
    const before = prev.guests[id];
    if (g.dish && g.name && (!before || before.dish !== g.dish)) {
      push('dish_assigned', { name: g.name, dish: g.dish });
      break; // one comment per poll is plenty
    }
  }
  return out;
}

function fill(template, data) {
  return template.replace(/\{(name|names|dish)\}/g, (_m, key) => {
    if (key === 'names') {
      const names = data.names || [];
      if (names.length <= 2) return names.join(' and ');
      return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
    }
    if (key === 'name') return data.name || (data.names && data.names[0]) || 'dear';
    return data[key] || '';
  });
}

/**
 * The scheduler.
 *
 *   createFamilyScheduler({ now, random, config })
 *     now    : () -> ms            (injectable clock; default Date.now)
 *     random : () -> [0, 1)        (injectable; default Math.random, tests pass seededRandom)
 *     config : overrides of FAMILY_DEFAULTS
 *
 *   observeState(state)  feed every polled /api/state; queues reactions
 *   tick({ paused, gusSpeaking, available })  -> the line on screen, or null
 *       paused      : dialogue box / a book open, rewind or recall playing, tab hidden
 *       gusSpeaking : Gus's bubble is up or a chat request is in flight
 *       available   : { lisa, june, ray } booleans, or (id) -> boolean (not walking, on screen)
 *   getCurrent()         -> { id, speaker, name, text, kind, startedAt, until } | null
 *   setConfig(partial)   (demo / browser-check hook; unit tests cover the real defaults)
 */
export function createFamilyScheduler({ now = () => Date.now(), random = Math.random, config = {} } = {}) {
  let cfg = { ...FAMILY_DEFAULTS, ...config };
  let prevSnap = null;
  let queue = []; // [{ kind, speaker, data, expiresAt }]
  let current = null;
  let lineSeq = 0;
  let lastLineEndAt = null;
  let quietUntil = 0;
  let pausedSince = null;
  let lastSpeaker = null;
  const lastIndex = {}; // line pool key -> index used last (no immediate repeats)

  const between = (min, max) => min + Math.floor(random() * Math.max(0, max - min + 1));
  let nextIdleAt = now() + between(cfg.idleMinMs, cfg.idleMaxMs);

  function pick(poolKey, pool) {
    if (!pool || pool.length === 0) return '';
    let i = Math.floor(random() * pool.length) % pool.length;
    if (pool.length > 1 && i === lastIndex[poolKey]) i = (i + 1) % pool.length;
    lastIndex[poolKey] = i;
    return pool[i];
  }

  function isAvailable(available, id) {
    if (typeof available === 'function') return Boolean(available(id));
    if (available && typeof available === 'object') return available[id] !== false;
    return true;
  }

  function say(speaker, text, kind, t) {
    lineSeq += 1;
    current = {
      id: lineSeq,
      speaker,
      name: FAMILY[speaker].name,
      text,
      kind,
      startedAt: t,
      until: t + lineDurationMs(text, cfg),
    };
    lastSpeaker = speaker;
    nextIdleAt = t + between(cfg.idleMinMs, cfg.idleMaxMs);
    return current;
  }

  function endCurrent(t) {
    if (!current) return;
    lastLineEndAt = Math.min(t, current.until);
    current = null;
  }

  function observeState(state) {
    const snap = familySnapshot(state);
    const triggers = detectFamilyTriggers(prevSnap, snap);
    prevSnap = snap;
    const t = now();
    for (const trig of triggers) {
      queue = queue.filter((q) => q.kind !== trig.kind); // the newest reaction of a kind wins
      queue.push({ ...trig, expiresAt: t + cfg.triggerTtlMs });
    }
    queue.sort((a, b) => TRIGGER_PRIORITY.indexOf(a.kind) - TRIGGER_PRIORITY.indexOf(b.kind));
    return triggers;
  }

  function lineForTrigger(trig) {
    if (trig.kind === 'guest_added' && trig.data.names && trig.data.names.length > 1) {
      return fill(pick('guests_added', FAMILY_LINES.guests_added), trig.data);
    }
    return fill(pick(trig.kind, FAMILY_LINES[trig.kind]), trig.data);
  }

  function tick({ paused = false, gusSpeaking = false, available = null } = {}) {
    const t = now();

    if (paused) {
      endCurrent(t);
      if (pausedSince === null) pausedSince = t;
      return null;
    }
    if (pausedSince !== null) {
      // A pause does not eat a reaction's time: June still reacts once the rewind is over.
      const pausedFor = t - pausedSince;
      for (const q of queue) q.expiresAt += pausedFor;
      pausedSince = null;
      quietUntil = Math.max(quietUntil, t + cfg.resumeDelayMs);
      nextIdleAt = Math.max(nextIdleAt, t + cfg.resumeIdleDelayMs);
    }

    if (gusSpeaking) {
      endCurrent(t); // Gus always wins
      quietUntil = Math.max(quietUntil, t + cfg.afterGusMs);
      nextIdleAt = Math.max(nextIdleAt, t + cfg.resumeIdleDelayMs); // no chatter right on his heels
      return null;
    }

    if (current) {
      if (t < current.until) return current;
      endCurrent(t);
    }

    queue = queue.filter((q) => q.expiresAt > t);
    if (t < quietUntil) return null;
    if (lastLineEndAt !== null && t - lastLineEndAt < cfg.minGapMs) return null;

    const ready = queue.find((q) => isAvailable(available, q.speaker));
    if (ready) {
      queue = queue.filter((q) => q !== ready);
      return say(ready.speaker, lineForTrigger(ready), ready.kind, t);
    }

    if (t >= nextIdleAt) {
      const visible = FAMILY_IDS.filter((id) => isAvailable(available, id));
      if (visible.length === 0) {
        nextIdleAt = t + cfg.idleRetryMs;
        return null;
      }
      const fresh = visible.filter((id) => id !== lastSpeaker);
      const candidates = fresh.length > 0 ? fresh : visible;
      const speaker = candidates[Math.floor(random() * candidates.length) % candidates.length];
      return say(speaker, pick(`idle:${speaker}`, FAMILY_LINES.idle[speaker]), 'idle', t);
    }
    return null;
  }

  return {
    observeState,
    tick,
    getCurrent: () => current,
    getQueue: () => queue.map((q) => ({ ...q })),
    getConfig: () => ({ ...cfg }),
    getNextIdleAt: () => nextIdleAt,
    setConfig(partial = {}) {
      cfg = { ...cfg, ...partial };
      nextIdleAt = Math.min(nextIdleAt, now() + cfg.idleMaxMs);
    },
  };
}
