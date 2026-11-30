// web/main.js — M4B app shell (owned by the manager).
// Polling, chat, idle/drowsy and mock plumbing. Owns no DOM except the two mount
// points; the room (web/scene/**) and the book overlays (web/panels/**) render
// everything through the contract in web/app/contract.js.

import { createApiClient, formatApiErrorDetail } from './api.js';
import { decidePollAction, evaluateRequestOutcome } from './scheduler.js';
import { MOODS, mapStateToViewModel, normalizeChatMessage, validateChatMessage } from './state_view.js';
import { createAppStore, createPanelController, createDialogueController, PANEL_IDS } from './app/contract.js';
import { createScene } from './scene/scene.js';
import { createPanels } from './panels/panels.js';
import { createDialogue } from './dialogue/dialogue.js';

const WAKE_POLL_THROTTLE_MS = 5000;

function isoNow() {
  return new Date().toISOString().replace(/\.\d+Z$/, 'Z');
}

export function startApp(doc = document) {
  const api = createApiClient();
  const store = createAppStore({ mapViewModel: mapStateToViewModel });
  const panels = createPanelController();
  const dialogue = createDialogueController(); // M6: Gus's RPG dialogue box
  store._setConnection({ isMock: Boolean(api.isMock) });

  let currentMood = 'CONTENT';
  let drowsyPaused = false;
  let lastInputAt = Date.now();
  let connectionState = 'connecting';
  let statusLabel = 'Connecting to Sprite...';
  let consecutiveFailures = 0;
  let pollTimerId = null;
  let isPollingInFlight = false;
  let lastWakePollAt = 0;
  let history = [];
  let msgCounter = 0;
  let lastRestoreCount = -1; // M3B: re-pull history when a new restore appears

  function setHistory(next) {
    history = next;
    store._setHistory(history);
  }

  function clearScheduledPoll() {
    if (pollTimerId !== null) {
      clearTimeout(pollTimerId);
      pollTimerId = null;
    }
  }

  function getPollDecision() {
    return decidePollAction({
      isHidden: Boolean(doc.hidden),
      mood: currentMood,
      drowsyPaused,
      idleMs: Math.max(0, Date.now() - lastInputAt),
      consecutiveFailures,
    });
  }

  function applyOutcome(outcome) {
    connectionState = outcome.connectionState;
    consecutiveFailures = outcome.consecutiveFailures;
    statusLabel = outcome.statusLabel;
  }

  function updateStatusAndScheduleNext() {
    clearScheduledPoll();
    const decision = getPollDecision();
    store._setConnection({ state: connectionState, label: statusLabel, pollMode: decision.mode || null });
    if (decision.shouldPoll && typeof decision.delayMs === 'number') {
      pollTimerId = setTimeout(pollStateOnce, decision.delayMs);
    }
  }

  function applyIncomingState(state) {
    if (!state || typeof state !== 'object') return;
    store._setState(state);
    const vm = store.getViewModel();
    currentMood = vm ? vm.mood : currentMood;
    // Contract (M1): DROWSY stops polling until the user wakes Gus.
    drowsyPaused = currentMood === 'DROWSY';
    // M3B: a new stored restore means turns may be marked recovered in
    // /api/history now -- refresh the history once per new restore.
    const restoreCount = Array.isArray(state.rollback_history) ? state.rollback_history.length : 0;
    if (restoreCount !== lastRestoreCount) {
      const isFirstPoll = lastRestoreCount === -1;
      lastRestoreCount = restoreCount;
      if (!isFirstPoll || restoreCount > 0) loadInitialHistory();
    }
  }

  async function pollStateOnce() {
    if (isPollingInFlight) return;
    if (!getPollDecision().shouldPoll) {
      updateStatusAndScheduleNext();
      return;
    }
    isPollingInFlight = true;
    const startMs = Date.now();
    try {
      const state = await api.getState();
      applyOutcome(evaluateRequestOutcome({
        previousConnectionState: connectionState,
        previousFailures: consecutiveFailures,
        ok: true,
        elapsedMs: Date.now() - startMs,
      }));
      applyIncomingState(state);
    } catch {
      applyOutcome(evaluateRequestOutcome({
        previousConnectionState: connectionState,
        previousFailures: consecutiveFailures,
        ok: false,
        elapsedMs: Date.now() - startMs,
      }));
    } finally {
      isPollingInFlight = false;
      updateStatusAndScheduleNext();
    }
  }

  function recordInput({ triggerImmediatePoll = false } = {}) {
    const prev = getPollDecision();
    lastInputAt = Date.now();
    const wasPaused = drowsyPaused || ['drowsy_paused', 'idle_stopped', 'idle_slow'].includes(prev.mode);
    const now = Date.now();
    const throttled = !triggerImmediatePoll && now - lastWakePollAt < WAKE_POLL_THROTTLE_MS;
    if ((triggerImmediatePoll || wasPaused) && !throttled) {
      drowsyPaused = false;
      lastWakePollAt = now;
      clearScheduledPoll();
      pollStateOnce();
    }
  }

  async function loadInitialHistory() {
    try {
      const data = await api.getHistory();
      const messages = Array.isArray(data?.messages) ? data.messages : [];
      setHistory(messages.map((m, i) => ({
        ...normalizeChatMessage(m, i),
        // M3B: permanent markers, kept separate from this session's `lost`
        recovered: Boolean(m.recovered),
        restore_id: typeof m.restore_id === 'string' ? m.restore_id : null,
      })));
    } catch {
      setHistory([]);
    }
  }

  async function sendChat(rawText) {
    if (store.isSending()) return { ok: false, error: 'Uncle Gus is still answering.', text: rawText };
    recordInput();
    const validation = validateChatMessage(rawText);
    if (!validation.valid) return { ok: false, error: validation.error, text: rawText ?? '' };

    store._setSending(true);
    const pending = {
      ...normalizeChatMessage({ role: 'user', text: validation.trimmed, ts: isoNow(), mood: currentMood }, msgCounter),
      id: `pending-${++msgCounter}`,
      pending: true,
    };
    setHistory([...history, pending]);
    const startMs = Date.now();
    try {
      const response = await api.sendChat({ message: validation.trimmed });
      // A slow chat is the brain thinking, not the Sprite waking: don't dim for latency.
      applyOutcome(evaluateRequestOutcome({
        previousConnectionState: connectionState,
        previousFailures: consecutiveFailures,
        ok: true,
        elapsedMs: 0,
      }));
      const replyText = typeof response?.reply === 'string' && response.reply.trim() ? response.reply.trim() : 'Pass the gravy.';
      const reply = normalizeChatMessage({
        role: 'gus',
        text: replyText,
        ts: response?.state?.server_time || isoNow(),
        mood: response?.mood || response?.state?.mood || currentMood,
        source: response?.source === 'llm' ? 'llm' : 'canned',
      }, ++msgCounter);
      setHistory([...history.map((m) => (m.id === pending.id ? { ...m, pending: false } : m)), reply]);
      if (response?.state) applyIncomingState(response.state);
      return { ok: true, reply };
    } catch (err) {
      setHistory(history.filter((m) => m.id !== pending.id));
      let error;
      if (err && err.status === 422) {
        error = `422 Validation Error: ${formatApiErrorDetail(err.body, 'Uncle Gus could not make sense of that message.')}`;
      } else {
        error = 'Network hiccup reaching Uncle Gus on the Sprite. Your message is back in the box so you can try again.';
        applyOutcome(evaluateRequestOutcome({
          previousConnectionState: connectionState,
          previousFailures: consecutiveFailures,
          ok: false,
          elapsedMs: Date.now() - startMs,
        }));
      }
      return { ok: false, error, text: validation.trimmed };
    } finally {
      store._setSending(false);
      updateStatusAndScheduleNext();
    }
  }

  function wake() {
    if (api.isMock && currentMood === 'DROWSY' && typeof api.setMood === 'function') api.setMood('GROGGY');
    recordInput({ triggerImmediatePoll: true });
  }

  // ---- M3B: planning actions (both adapters) ---------------------------------
  // Each returns {ok:true, plan|results} or {ok:false, error}, then polls
  // state so the books and the room reflect the change immediately.

  function planErrorMessage(err) {
    if (err && err.body && typeof err.body === 'object') {
      return formatApiErrorDetail(err.body, err.message || 'Request failed');
    }
    return (err && err.message) || 'Uncle Gus could not reach the table.';
  }

  async function runPlanAction(work) {
    recordInput();
    try {
      const data = await work();
      await pollStateOnce();
      return { ok: true, ...data };
    } catch (err) {
      return { ok: false, error: planErrorMessage(err) };
    }
  }

  const plan = {
    addGuest({ name, email, dish } = {}) {
      return runPlanAction(async () => {
        const planView = await api.addGuest({ name, email, dish });
        return { plan: planView };
      });
    },
    assignDish(guestId, dish) {
      return runPlanAction(async () => {
        const planView = await api.assignDish(guestId, dish);
        return { plan: planView };
      });
    },
    removeGuest(guestId) {
      return runPlanAction(async () => {
        const planView = await api.removeGuest(guestId);
        return { plan: planView };
      });
    },
    sendInvites() {
      return runPlanAction(async () => {
        const result = await api.sendInvites();
        return { delivery: result.delivery, results: result.results };
      });
    },
  };

  const mock = api.isMock
    ? {
        moods: MOODS,
        setMood(mood) {
          api.setMood?.(mood);
          recordInput({ triggerImmediatePoll: true });
        },
        cycleStomach() {
          api.cycleStomach?.();
          recordInput({ triggerImmediatePoll: true });
        },
        recallMemory() {
          api.recallMemory?.();
          store._fx('recall', 'mock');
          recordInput({ triggerImmediatePoll: true });
        },
        triggerRollback() {
          api.triggerRollback?.();
          store._fx('rewind', 'mock');
          store._fx('recall', 'mock_rollback');
          recordInput({ triggerImmediatePoll: true });
        },
      }
    : null;

  const actions = { sendChat, wake, recordInput: () => recordInput(), plan, mock };

  const sceneRoot = doc.getElementById('scene-root');
  const panelRoot = doc.getElementById('panel-root');
  const dialogueRoot = doc.getElementById('dialogue-root');
  createScene({ root: sceneRoot, store, panels, actions, dialogue });
  createPanels({ root: panelRoot, store, panels, actions });
  if (dialogueRoot) createDialogue({ root: dialogueRoot, store, panels, actions, dialogue });

  // M6: the dialogue box and the books are exclusive (one conversation surface at a time).
  panels.subscribe((ev) => {
    if (ev.type === 'open') dialogue.close({ restoreFocus: false });
  });
  dialogue.subscribe((ev) => {
    if (ev.type === 'open' && panels.getOpen()) panels.close();
  });

  // Global input: idle timer + wake from DROWSY / idle pause.
  window.addEventListener('click', () => recordInput(), { passive: true });
  window.addEventListener('keydown', (e) => {
    recordInput();
    if (e.key === 'Escape' && panels.getOpen()) {
      panels.close();
      return;
    }
    if (e.key === 'Escape' && dialogue.isOpen()) {
      dialogue.close();
      return;
    }
    const tag = e.target?.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || e.target?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (!mock) return;
    const key = e.key.toLowerCase();
    if (key >= '1' && key <= '6') mock.setMood(MOODS[Number(key) - 1]);
    else if (key === '0') mock.setMood('AUTO');
    else if (key === 'p') mock.cycleStomach();
    else if (key === 'm') mock.recallMemory();
    else if (key === 'r') mock.triggerRollback();
  });

  doc.addEventListener('visibilitychange', () => {
    if (doc.hidden) updateStatusAndScheduleNext();
    else {
      clearScheduledPoll();
      pollStateOnce();
    }
  });

  loadInitialHistory();
  pollStateOnce();

  const app = { store, panels, actions, dialogue, PANEL_IDS };
  if (typeof window !== 'undefined') window.__gus = app; // debugging + browser checks
  return app;
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => startApp());
  else startApp();
}
