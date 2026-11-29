// web/main.js
// Application entrypoint for Uncle Gus (Leftovers) M1 Frontend.
// Orchestrates GET /api/history, GET /api/state polling per contract rules,
// POST /api/chat submission, visibility/idle/wake listeners, and ?mock=1 toolbar.

import { createApiClient, formatApiErrorDetail } from './api.js';
import { decidePollAction, evaluateRequestOutcome } from './scheduler.js';
import { MOODS, validateChatMessage } from './state_view.js';
import { createRoomRenderer } from './room.js';
import {
  getDomRefs,
  renderState,
  renderConnectionAndPollStatus,
  renderChatHistory,
  appendChatMessage,
  setChatSendingState,
  setChatError,
  updateCharCounter,
} from './ui.js';

export function startApp() {
  const refs = getDomRefs(document);
  const api = createApiClient();
  const room = createRoomRenderer({
    canvas: refs.roomCanvas,
    vhsOverlayEl: refs.vhsRewindOverlay,
    notebookIndicatorEl: refs.notebookRecallIndicator,
    pieStageIndicatorEl: refs.pieStageIndicator,
    onNotebookClick: () => {
      if (refs.memoryCard && typeof refs.memoryCard.scrollIntoView === 'function') {
        refs.memoryCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        refs.memoryCard.classList.add('is-highlighted');
        setTimeout(() => refs.memoryCard.classList.remove('is-highlighted'), 1600);
      }
    },
  });

  let currentMood = 'CONTENT';
  let drowsyPaused = false;
  let lastInputAt = Date.now();
  let connectionState = 'connecting';
  let statusLabel = 'Connecting to Sprite...';
  let consecutiveFailures = 0;
  let pollTimerId = null;
  let isPollingInFlight = false;
  let isSendingChat = false;

  // Show mock toolbar if running with ?mock=1
  if (api.isMock && refs.mockToolbar) {
    refs.mockToolbar.hidden = false;
    setupMockToolbar(refs, api, room, () => {
      recordUserInput({ triggerImmediatePoll: true });
    });
  }

  function clearScheduledPoll() {
    if (pollTimerId !== null) {
      clearTimeout(pollTimerId);
      pollTimerId = null;
    }
  }

  function getPollDecision() {
    const idleMs = Math.max(0, Date.now() - lastInputAt);
    return decidePollAction({
      isHidden: Boolean(document.hidden),
      mood: currentMood,
      drowsyPaused,
      idleMs,
      consecutiveFailures,
    });
  }

  function updateStatusAndScheduleNext() {
    clearScheduledPoll();
    const decision = getPollDecision();

    renderConnectionAndPollStatus(refs, {
      connectionState,
      statusLabel,
      pollDecision: decision,
      isMock: api.isMock,
    });

    if (decision.shouldPoll && typeof decision.delayMs === 'number') {
      pollTimerId = setTimeout(() => {
        pollStateOnce();
      }, decision.delayMs);
    }
  }

  async function pollStateOnce() {
    if (isPollingInFlight) return;
    // Check if we shouldn't poll right now (e.g. tab became hidden)
    const preDecision = getPollDecision();
    if (!preDecision.shouldPoll) {
      updateStatusAndScheduleNext();
      return;
    }

    isPollingInFlight = true;
    const startMs = Date.now();

    try {
      const state = await api.getState();
      const elapsedMs = Date.now() - startMs;

      const outcome = evaluateRequestOutcome({
        previousConnectionState: connectionState,
        previousFailures: consecutiveFailures,
        ok: true,
        elapsedMs,
      });

      connectionState = outcome.connectionState;
      consecutiveFailures = outcome.consecutiveFailures;
      statusLabel = outcome.statusLabel;

      applyIncomingState(state);
    } catch {
      const elapsedMs = Date.now() - startMs;
      const outcome = evaluateRequestOutcome({
        previousConnectionState: connectionState,
        previousFailures: consecutiveFailures,
        ok: false,
        elapsedMs,
      });

      connectionState = outcome.connectionState;
      consecutiveFailures = outcome.consecutiveFailures;
      statusLabel = outcome.statusLabel;
    } finally {
      isPollingInFlight = false;
      updateStatusAndScheduleNext();
    }
  }

  function applyIncomingState(state) {
    if (!state || typeof state !== 'object') return;
    const vm = renderState(refs, state);
    room.applyState(state);
    currentMood = vm.mood;

    // Contract: Mood DROWSY => stop polling, show "Zzz, click to wake"; a click or keypress resumes.
    if (currentMood === 'DROWSY') {
      drowsyPaused = true;
    } else {
      drowsyPaused = false;
    }
  }

  async function loadInitialHistory() {
    try {
      const data = await api.getHistory();
      const messages = Array.isArray(data?.messages) ? data.messages : [];
      renderChatHistory(refs, messages);
    } catch {
      // If history fetch fails initially, keep empty state; state polling handles connection status
      renderChatHistory(refs, []);
    }
  }

  // While the backend still says DROWSY, input re-polls at most this often.
  const WAKE_POLL_THROTTLE_MS = 5000;
  let lastWakePollAt = 0;

  function recordUserInput({ triggerImmediatePoll = false } = {}) {
    const prevDecision = getPollDecision();
    lastInputAt = Date.now();

    const wasPausedForWake =
      drowsyPaused ||
      prevDecision.mode === 'drowsy_paused' ||
      prevDecision.mode === 'idle_stopped' ||
      prevDecision.mode === 'idle_slow';

    const now = Date.now();
    const throttled = !triggerImmediatePoll && now - lastWakePollAt < WAKE_POLL_THROTTLE_MS;
    if ((triggerImmediatePoll || wasPausedForWake) && !throttled) {
      // Only un-pause when we actually poll; a throttled input leaves the DROWSY pause intact.
      drowsyPaused = false;
      lastWakePollAt = now;
      clearScheduledPoll();
      pollStateOnce();
    }
  }

  // Handle chat submission
  async function handleChatSubmit(event) {
    if (event) event.preventDefault();
    if (isSendingChat) return; // Disable double-send

    recordUserInput({ triggerImmediatePoll: false });
    setChatError(refs, null);

    const rawText = refs.chatInput.value;
    const validation = validateChatMessage(rawText);
    if (!validation.valid) {
      setChatError(refs, validation.error);
      refs.chatInput.focus();
      return;
    }

    isSendingChat = true;
    setChatSendingState(refs, true);

    const nowIso = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
    const pendingUserEl = appendChatMessage(refs, {
      role: 'user',
      text: validation.trimmed,
      ts: nowIso,
      mood: currentMood,
      source: null,
    });

    refs.chatInput.value = '';
    updateCharCounter(refs, '');

    const startMs = Date.now();
    try {
      const response = await api.sendChat({ message: validation.trimmed });
      // A slow chat is the LLM thinking, not the Sprite waking: don't dim for latency.
      const elapsedMs = 0;

      const outcome = evaluateRequestOutcome({
        previousConnectionState: connectionState,
        previousFailures: consecutiveFailures,
        ok: true,
        elapsedMs,
      });
      connectionState = outcome.connectionState;
      consecutiveFailures = outcome.consecutiveFailures;
      statusLabel = outcome.statusLabel;

      const replyMood = response?.mood || response?.state?.mood || currentMood;
      const replySource = response?.source === 'llm' ? 'llm' : 'canned';
      const replyText = typeof response?.reply === 'string' && response.reply.trim()
        ? response.reply.trim()
        : 'Pass the gravy.';

      appendChatMessage(
        refs,
        {
          role: 'gus',
          text: replyText,
          ts: response?.state?.server_time || new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
          mood: replyMood,
          source: replySource,
        },
        { announce: true }
      );

      if (response?.state) {
        applyIncomingState(response.state);
      }
    } catch (err) {
      // Withdraw the optimistic bubble; the text goes back in the box for a retry.
      if (pendingUserEl && pendingUserEl.remove) pendingUserEl.remove();
      if (refs.chatMessages.children.length === 0) renderChatHistory(refs, []);
      refs.chatInput.value = validation.trimmed;
      updateCharCounter(refs, validation.trimmed);
      if (err && err.status === 422) {
        const msg = formatApiErrorDetail(
          err.body,
          'Uncle Gus could not make sense of that message (422 Unprocessable Entity).'
        );
        setChatError(refs, `422 Validation Error: ${msg}`);
      } else {
        setChatError(
          refs,
          'Network hiccup reaching Uncle Gus on the Sprite. Your message is back in the box so you can try again.'
        );
        const elapsedMs = Date.now() - startMs;
        const outcome = evaluateRequestOutcome({
          previousConnectionState: connectionState,
          previousFailures: consecutiveFailures,
          ok: false,
          elapsedMs,
        });
        connectionState = outcome.connectionState;
        consecutiveFailures = outcome.consecutiveFailures;
        statusLabel = outcome.statusLabel;
      }
    } finally {
      isSendingChat = false;
      setChatSendingState(refs, false);
      refs.chatInput.focus();
      updateStatusAndScheduleNext();
    }
  }

  // Event Listeners
  refs.chatForm.addEventListener('submit', handleChatSubmit);

  // Enter to send (Shift+Enter inserts newline)
  refs.chatInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      handleChatSubmit(e);
    }
  });

  refs.chatInput.addEventListener('input', () => {
    updateCharCounter(refs, refs.chatInput.value);
    if (!refs.chatError.hidden) {
      setChatError(refs, null);
    }
  });

  // Quick prompt chips
  document.querySelectorAll('.prompt-chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      if (isSendingChat) return;
      const prompt = chip.getAttribute('data-prompt') || '';
      refs.chatInput.value = prompt;
      updateCharCounter(refs, prompt);
      handleChatSubmit();
    });
  });

  // Wake banner click
  refs.wakeGusBanner.addEventListener('click', (e) => {
    e.stopPropagation();
    if (api.isMock && currentMood === 'DROWSY' && typeof api.setMood === 'function') {
      api.setMood('GROGGY');
    }
    recordUserInput({ triggerImmediatePoll: true });
  });

  // Global click or keypress wakes from DROWSY or 5-min idle pause and resets idle timer
  window.addEventListener(
    'click',
    () => {
      recordUserInput({ triggerImmediatePoll: false });
    },
    { passive: true }
  );

  window.addEventListener(
    'keydown',
    () => {
      recordUserInput({ triggerImmediatePoll: false });
    },
    { passive: true }
  );

  // Visibility change: stop when hidden, resume on visible
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      updateStatusAndScheduleNext();
    } else {
      clearScheduledPoll();
      pollStateOnce();
    }
  });

  // Kick off initial load
  updateCharCounter(refs, '');
  loadInitialHistory();
  pollStateOnce();
}

function setupMockToolbar(refs, api, room, onMoodSelect) {
  const buttons = refs.mockToolbar.querySelectorAll('.mock-mood-btn');

  function activateMoodButton(targetMood) {
    buttons.forEach((b) => {
      b.classList.toggle('is-active', b.getAttribute('data-mock-mood') === targetMood);
    });
  }

  buttons.forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const targetMood = btn.getAttribute('data-mock-mood') || 'AUTO';
      activateMoodButton(targetMood);
      if (typeof api.setMood === 'function') {
        api.setMood(targetMood);
      }
      onMoodSelect();
    });
  });

  if (refs.mockPieBtn) {
    refs.mockPieBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (typeof api.cycleStomach === 'function') {
        api.cycleStomach();
      }
      onMoodSelect();
    });
  }

  if (refs.mockMemoryBtn) {
    refs.mockMemoryBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (typeof api.recallMemory === 'function') {
        api.recallMemory();
      }
      room.triggerMemoryRecall('mock_button');
      onMoodSelect();
    });
  }

  if (refs.mockRollbackBtn) {
    refs.mockRollbackBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (typeof api.triggerRollback === 'function') {
        api.triggerRollback();
      }
      activateMoodButton('SHOOK');
      room.triggerVhsRewind();
      room.triggerMemoryRecall('mock_rollback');
      onMoodSelect();
    });
  }

  // Keyboard shortcuts in mock mode when not typing in chat input
  window.addEventListener('keydown', (e) => {
    const tag = e.target?.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || e.target?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;

    const key = e.key.toLowerCase();
    if (key >= '1' && key <= '6') {
      const mood = MOODS[Number(key) - 1];
      if (mood && typeof api.setMood === 'function') {
        api.setMood(mood);
        activateMoodButton(mood);
        onMoodSelect();
      }
    } else if (key === '0') {
      if (typeof api.setMood === 'function') {
        api.setMood('AUTO');
        activateMoodButton('AUTO');
        onMoodSelect();
      }
    } else if (key === 'p') {
      if (typeof api.cycleStomach === 'function') {
        api.cycleStomach();
        onMoodSelect();
      }
    } else if (key === 'm') {
      if (typeof api.recallMemory === 'function') {
        api.recallMemory();
      }
      room.triggerMemoryRecall('hotkey_m');
      onMoodSelect();
    } else if (key === 'r') {
      if (typeof api.triggerRollback === 'function') {
        api.triggerRollback();
      }
      activateMoodButton('SHOOK');
      room.triggerVhsRewind();
      room.triggerMemoryRecall('hotkey_r');
      onMoodSelect();
    }
  });
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', startApp);
  } else {
    startApp();
  }
}
