// web/ui.js
// DOM rendering helpers for Uncle Gus M1 frontend.

import { MOOD_META, mapStateToViewModel, normalizeChatMessage } from './state_view.js';

/**
 * Grab all key DOM references in one lookup.
 */
export function getDomRefs(doc = document) {
  return {
    body: doc.body,
    gettingUpBanner: doc.getElementById('getting-up-banner'),
    gettingUpTitle: doc.getElementById('getting-up-title'),
    gettingUpSubtitle: doc.getElementById('getting-up-subtitle'),
    wakeGusBanner: doc.getElementById('wake-gus-banner'),
    wakeGusText: doc.getElementById('wake-gus-text'),
    connectionPill: doc.getElementById('connection-pill'),
    connectionLabel: doc.getElementById('connection-label'),
    brainPill: doc.getElementById('brain-pill'),
    brainLabel: doc.getElementById('brain-label'),
    pollPill: doc.getElementById('poll-pill'),
    pollLabel: doc.getElementById('poll-label'),
    mockToolbar: doc.getElementById('mock-toolbar'),
    moodBadge: doc.getElementById('mood-badge'),
    avatarStage: doc.getElementById('avatar-stage'),
    activityChip: doc.getElementById('activity-chip'),
    moodTagline: doc.getElementById('mood-tagline'),
    gusSpeechText: doc.getElementById('gus-speech-text'),
    gusMoodReason: doc.getElementById('gus-mood-reason'),
    vitalStomach: doc.getElementById('vital-stomach'),
    stomachPct: doc.getElementById('stomach-pct'),
    stomachBar: doc.getElementById('stomach-bar'),
    stomachProgressbar: doc.getElementById('stomach-progressbar'),
    stomachDetail: doc.getElementById('stomach-detail'),
    vitalTemper: doc.getElementById('vital-temper'),
    temperPct: doc.getElementById('temper-pct'),
    temperBar: doc.getElementById('temper-bar'),
    temperProgressbar: doc.getElementById('temper-progressbar'),
    temperDetail: doc.getElementById('temper-detail'),
    vitalHeartbeat: doc.getElementById('vital-heartbeat'),
    heartbeatPct: doc.getElementById('heartbeat-pct'),
    heartbeatBar: doc.getElementById('heartbeat-bar'),
    heartbeatProgressbar: doc.getElementById('heartbeat-progressbar'),
    heartbeatDetail: doc.getElementById('heartbeat-detail'),
    metaUptime: doc.getElementById('meta-uptime'),
    metaAwakeSince: doc.getElementById('meta-awake-since'),
    metaLastWake: doc.getElementById('meta-last-wake'),
    metaBrain: doc.getElementById('meta-brain'),
    srAnnouncer: doc.getElementById('sr-announcer'),
    chatMessages: doc.getElementById('chat-messages'),
    chatEmptyState: doc.getElementById('chat-empty-state'),
    typingIndicator: doc.getElementById('typing-indicator'),
    chatError: doc.getElementById('chat-error'),
    chatForm: doc.getElementById('chat-form'),
    chatInput: doc.getElementById('chat-input'),
    charCounter: doc.getElementById('char-counter'),
    chatSendBtn: doc.getElementById('chat-send-btn'),
    sendBtnText: doc.getElementById('send-btn-text'),
    memoryBadge: doc.getElementById('memory-badge'),
    rollbackAlert: doc.getElementById('rollback-alert'),
    rollbackWhen: doc.getElementById('rollback-when'),
    rollbackLost: doc.getElementById('rollback-lost'),
    memorySeq: doc.getElementById('memory-seq'),
    memoryBoot: doc.getElementById('memory-boot'),
    memoryBackend: doc.getElementById('memory-backend'),
    lessonsList: doc.getElementById('lessons-list'),
    memoryCard: doc.getElementById('memory-card'),
    roomCanvas: doc.getElementById('room-canvas'),
    vhsRewindOverlay: doc.getElementById('vhs-rewind-overlay'),
    pieStageIndicator: doc.getElementById('pie-stage-indicator'),
    notebookRecallIndicator: doc.getElementById('notebook-recall-indicator'),
    mockPieBtn: doc.getElementById('mock-pie-btn'),
    mockMemoryBtn: doc.getElementById('mock-memory-btn'),
    mockRollbackBtn: doc.getElementById('mock-rollback-btn'),
  };
}

/**
 * Render the state snapshot into the DOM.
 */
export function renderState(refs, rawState) {
  const vm = mapStateToViewModel(rawState);

  // Body theme class per mood
  Object.values(MOOD_META).forEach((m) => {
    refs.body.classList.remove(m.themeClass);
  });
  refs.body.classList.add(vm.moodMeta.themeClass);

  // Stage & badges
  refs.moodBadge.textContent = vm.moodMeta.badgeText;
  refs.avatarStage.setAttribute('data-mood', vm.mood);
  refs.activityChip.textContent = vm.activityDisplay;
  refs.moodTagline.textContent = vm.moodMeta.tagline;
  refs.gusSpeechText.textContent = vm.speech;
  refs.gusMoodReason.textContent = vm.moodReason;

  // Vitals: Stomach
  updateVitalDom(
    refs.vitalStomach,
    refs.stomachPct,
    refs.stomachBar,
    refs.stomachProgressbar,
    refs.stomachDetail,
    vm.vitals.stomach
  );

  // Vitals: Temper
  updateVitalDom(
    refs.vitalTemper,
    refs.temperPct,
    refs.temperBar,
    refs.temperProgressbar,
    refs.temperDetail,
    vm.vitals.temper
  );

  // Vitals: Heartbeat
  updateVitalDom(
    refs.vitalHeartbeat,
    refs.heartbeatPct,
    refs.heartbeatBar,
    refs.heartbeatProgressbar,
    refs.heartbeatDetail,
    vm.vitals.heartbeat
  );

  // System metadata
  refs.metaUptime.textContent = vm.uptimeText;
  refs.metaAwakeSince.textContent = vm.awakeSinceText;
  refs.metaLastWake.textContent = vm.wakeText;
  refs.metaBrain.textContent = vm.brain.badgeText;
  refs.brainLabel.textContent = `Brain: ${vm.brain.badgeText}`;

  renderMemory(refs, vm);
  return vm;
}

function fillList(listEl, lines, emptyText) {
  if (!listEl) return;
  const doc = listEl.ownerDocument;
  const key = JSON.stringify(lines);
  if (listEl.dataset.key === key) return; // avoid re-rendering every poll
  listEl.dataset.key = key;
  listEl.replaceChildren();
  const items = lines.length ? lines : emptyText ? [emptyText] : [];
  items.forEach((text) => {
    const li = doc.createElement('li');
    li.textContent = text; // never innerHTML: lesson text may come from the LLM
    if (!lines.length) li.className = 'list-empty';
    listEl.appendChild(li);
  });
}

export function renderMemory(refs, vm) {
  const m = vm.memory;
  if (!m || !refs.memoryBadge) return;
  refs.memoryBadge.textContent = m.badgeText;
  refs.memoryBadge.dataset.state = m.badgeState;
  refs.memorySeq.textContent = m.seqText;
  refs.memoryBoot.textContent = m.bootText;
  refs.memoryBackend.textContent = m.backendText;
  refs.rollbackAlert.hidden = !m.showAlert;
  const when = vm.rollback.detectedAtText;
  refs.rollbackWhen.textContent = when && when !== '—' ? `at ${when}` : '';
  fillList(refs.rollbackLost, m.showAlert ? m.lostLines : [], '');
  fillList(refs.lessonsList, m.lessons, 'No lessons yet. Nobody has rolled him back.');
}

function updateVitalDom(itemEl, pctEl, barEl, progressbarEl, detailEl, vitalVm) {
  if (!itemEl) return;
  itemEl.setAttribute('data-tone', vitalVm.tone);
  pctEl.textContent = vitalVm.pctText;
  barEl.style.width = vitalVm.widthPct;
  progressbarEl.setAttribute('aria-valuenow', String(Math.round(vitalVm.ratio * 100)));
  detailEl.textContent = vitalVm.detailText;
}

/**
 * Render connection state & polling schedule banners.
 */
export function renderConnectionAndPollStatus(
  refs,
  {
    connectionState = 'connecting',
    statusLabel = 'Connecting...',
    pollDecision = null,
    isMock = false,
  } = {}
) {
  refs.body.setAttribute('data-connection', connectionState);

  refs.connectionPill.className = `status-pill status-${connectionState}`;
  refs.connectionLabel.textContent = isMock
    ? `${statusLabel} (Mock)`
    : statusLabel;

  // Dimmed "Gus is getting up..." banner on slow (>4s) or failed poll
  const showGettingUp = connectionState === 'getting_up' || Boolean(pollDecision?.isGettingUp);
  refs.gettingUpBanner.hidden = !showGettingUp;
  if (showGettingUp && pollDecision?.delayMs) {
    const sec = Math.round(pollDecision.delayMs / 100) / 10;
    refs.gettingUpSubtitle.textContent = `Sprite waking or unreachable — retrying with backoff in ${sec}s (max 15s).`;
  }

  // Wake banner for DROWSY ("Zzz, click to wake") or 5-min idle pause
  if (pollDecision && (pollDecision.mode === 'drowsy_paused' || pollDecision.mode === 'idle_stopped')) {
    refs.wakeGusBanner.hidden = false;
    refs.wakeGusText.textContent = pollDecision.bannerText || 'Zzz, click to wake';
  } else {
    refs.wakeGusBanner.hidden = true;
  }

  // Polling cadence pill
  if (pollDecision) {
    const modeLabels = {
      active: 'Poll: 1.5s',
      idle_slow: 'Poll: 15s (idle)',
      idle_stopped: 'Poll: Paused (5m idle)',
      drowsy_paused: 'Poll: Paused (Zzz)',
      hidden: 'Poll: Paused (hidden)',
      backoff: `Retry: ${Math.round((pollDecision.delayMs || 2000) / 1000)}s`,
    };
    refs.pollLabel.textContent = modeLabels[pollDecision.mode] || 'Poll: 1.5s';
  }
}

/**
 * Create a single chat message DOM node.
 */
export function createMessageElement(msg, index = 0, doc = document) {
  const item = normalizeChatMessage(msg, index);

  const row = doc.createElement('div');
  row.className = `chat-bubble-row role-${item.role}`;
  row.dataset.messageId = item.id;

  const meta = doc.createElement('div');
  meta.className = 'chat-bubble-meta';

  const author = doc.createElement('span');
  author.className = 'chat-author';
  author.textContent = item.role === 'user' ? 'You' : 'Uncle Gus';
  meta.appendChild(author);

  if (item.role === 'gus' && item.source) {
    const badge = doc.createElement('span');
    badge.className = `source-badge source-${item.source}`;
    badge.textContent = item.source; // 'llm' or 'canned'
    badge.title = item.source === 'llm' ? 'Generated by Ollama Cloud LLM' : 'Canned fallback response';
    meta.appendChild(badge);

    const moodTag = doc.createElement('span');
    moodTag.className = 'mood-mini-tag';
    moodTag.textContent = `[${item.mood}]`;
    meta.appendChild(moodTag);
  }

  if (item.timeLabel) {
    const time = doc.createElement('span');
    time.className = 'chat-time';
    time.textContent = item.timeLabel;
    meta.appendChild(time);
  }

  if (item.lost) {
    row.classList.add('is-lost');
    const lostTag = doc.createElement('span');
    lostTag.className = 'lost-badge';
    lostTag.textContent = 'erased by rollback, remembered';
    meta.appendChild(lostTag);
  }

  const bubble = doc.createElement('div');
  bubble.className = 'chat-bubble';
  bubble.textContent = item.text;

  row.appendChild(meta);
  row.appendChild(bubble);
  return { element: row, normalized: item };
}

/**
 * Render the entire chat history list.
 */
export function renderChatHistory(refs, messages = []) {
  refs.chatMessages.innerHTML = '';
  if (!Array.isArray(messages) || messages.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'chat-empty';
    empty.textContent = 'No table talk yet. Say hello to Uncle Gus!';
    refs.chatMessages.appendChild(empty);
    return;
  }

  messages.forEach((m, idx) => {
    const { element } = createMessageElement(m, idx);
    refs.chatMessages.appendChild(element);
  });
  scrollToBottom(refs.chatMessages);
}

/**
 * Append a single message to the chat container and optionally announce to screen readers.
 */
export function appendChatMessage(refs, msg, { announce = false } = {}) {
  const emptyEl = refs.chatMessages.querySelector('.chat-empty');
  if (emptyEl) {
    emptyEl.remove();
  }

  const count = refs.chatMessages.children.length;
  const { element, normalized } = createMessageElement(msg, count);
  refs.chatMessages.appendChild(element);
  scrollToBottom(refs.chatMessages);

  if (announce && normalized.role === 'gus' && refs.srAnnouncer) {
    refs.srAnnouncer.textContent = `Uncle Gus (${normalized.mood}, ${normalized.source}): ${normalized.text}`;
  }
  return element;
}

function scrollToBottom(container) {
  if (!container) return;
  container.scrollTop = container.scrollHeight;
}

/**
 * Toggle typing indicator and form disabled state to prevent double-send.
 */
export function setChatSendingState(refs, isSending) {
  refs.typingIndicator.hidden = !isSending;
  refs.chatInput.disabled = isSending;
  refs.chatSendBtn.disabled = isSending;
  refs.sendBtnText.textContent = isSending ? 'Passing...' : 'Pass It Over';

  const chips = document.querySelectorAll('.prompt-chip');
  chips.forEach((btn) => {
    btn.disabled = isSending;
  });

  if (isSending) {
    scrollToBottom(refs.chatMessages);
  }
}

/**
 * Show or clear chat error banner.
 */
export function setChatError(refs, errorMessage) {
  if (!errorMessage) {
    refs.chatError.hidden = true;
    refs.chatError.textContent = '';
    return;
  }
  refs.chatError.hidden = false;
  refs.chatError.textContent = errorMessage;
}

/**
 * Update the character counter (0 / 2000).
 */
export function updateCharCounter(refs, rawText = '') {
  const len = typeof rawText === 'string' ? rawText.length : 0;
  refs.charCounter.textContent = `${len} / 2000`;
  refs.charCounter.classList.toggle('is-near-limit', len >= 1800 && len <= 2000);
  refs.charCounter.classList.toggle('is-over-limit', len > 2000);
}
