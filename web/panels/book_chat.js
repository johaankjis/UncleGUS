// web/panels/book_chat.js — the dialogue book (Worker B).
//
// Left page: the conversation (store.getHistory(), normalized messages).
//   - `pending` optimistic messages are dimmed; a "Gus is thinking" row of
//     blinking pixel dots shows while store.isSending().
//   - `lost` messages (erased by a rollback) are struck through, faded and
//     marked "lost in the rewind".
//   - Autoscrolls to the newest message unless the reader scrolled up.
//   - aria-live announces Gus replies politely.
// Right page: the writing desk — textarea (1..2000 chars, Enter to send,
// Shift+Enter newline), char counter, error banner, three quick prompts.
//
// Never fabricates data: empty history shows an honest empty state.

import { el, setText } from './pixel.js';
import { createBookFrame } from './frame.js';
import {
  BOOK_META,
  QUICK_PROMPTS,
  messageClasses,
  counterState,
  isNearBottom,
  moodBadgeText,
} from './helpers.js';

const CHAT_EMPTY_TEXT = 'No table talk yet. Pull up a chair and say hello to Uncle Gus.';

function buildMessageRow(msg, index) {
  const row = el('div', { className: messageClasses(msg).join(' '), dataset: { messageId: msg.id || `msg-${index}` } });
  const meta = el('div', { className: 'chat-meta' });
  meta.append(el('span', { className: 'chat-author' }, msg.role === 'user' ? 'You' : 'Uncle Gus'));
  if (msg.role === 'gus') {
    if (msg.source) {
      meta.append(
        el(
          'span',
          { className: `chat-badge badge-${msg.source}` },
          msg.source === 'llm' ? 'LLM' : 'Canned',
        ),
      );
    }
    if (msg.moodLabel) meta.append(el('span', { className: 'chat-mood' }, `[${msg.moodLabel}]`));
  }
  if (msg.timeLabel) meta.append(el('span', { className: 'chat-time' }, msg.timeLabel));
  if (msg.lost) meta.append(el('span', { className: 'chat-lost-badge' }, 'lost in the rewind'));
  if (msg.recovered) meta.append(el('span', { className: 'chat-recovered-badge' }, 'recovered after rewind'));
  if (msg.pending) meta.append(el('span', { className: 'chat-pending-badge' }, 'sending…'));
  row.append(meta, el('div', { className: 'chat-bubble' }, msg.text));
  return row;
}

function buildTypingRow() {
  const row = el('div', { className: 'chat-row role-gus is-typing-row', 'aria-label': 'Uncle Gus is typing' });
  row.append(
    el('span', { className: 'chat-author' }, 'Uncle Gus'),
    el(
      'span',
      { className: 'chat-typing', 'aria-hidden': 'true' },
      el('span', { className: 'typing-dot' }),
      el('span', { className: 'typing-dot' }),
      el('span', { className: 'typing-dot' }),
    ),
  );
  return row;
}

export function createChatBook({ store, panels, actions }) {
  const frame = createBookFrame({ panelId: 'chat', onClose: () => panels.close() });

  // ---- left page: the conversation --------------------------------------
  const logHead = el('div', { className: 'page-title-row' },
    el('h3', { className: 'page-title' }, 'The Conversation'),
    el('span', { className: 'chat-mood-pill', 'data-mood': 'CONTENT' }, '—'),
  );
  const log = el('ol', { className: 'chat-log', role: 'log', 'aria-label': 'Chat with Uncle Gus' });
  const logPage = el('div', { className: 'page-inner' }, logHead, log);
  frame.left.scroll.append(logPage);

  // ---- right page: the writing desk --------------------------------------
  const inputId = 'chat-input';
  const label = el('label', { className: 'input-label', for: inputId }, 'Your message');
  const input = el('textarea', {
    id: inputId,
    className: 'chat-input',
    rows: 4,
    placeholder: 'Say something to Uncle Gus… (Enter to send, Shift+Enter for a new line)',
    maxlength: '2000',
  });
  const counter = el('span', { className: 'chat-counter', 'aria-live': 'off' }, `0 / 2000`);
  const error = el('p', { className: 'chat-error', role: 'alert', hidden: true });
  const sendBtn = el('button', { className: 'pixel-btn pixel-btn-gold chat-send', type: 'button' }, 'Pass it over');
  const chips = el(
    'div',
    { className: 'chat-chips', 'aria-label': 'Quick prompts' },
    ...QUICK_PROMPTS.map((text) =>
      el('button', { className: 'pixel-btn pixel-btn-parchment chat-chip', type: 'button', title: text }, text),
    ),
  );
  const desk = el(
    'div',
    { className: 'page-inner page-inner-stack' },
    el('h3', { className: 'page-title' }, 'The Writing Desk'),
    label,
    input,
    el('div', { className: 'chat-counter-row' }, counter),
    error,
    sendBtn,
    el('p', { className: 'desk-hint' }, 'Enter sends it across the table. Shift+Enter starts a new line.'),
    chips,
  );
  frame.right.scroll.append(desk);

  const announcer = el('p', { className: 'visually-hidden chat-announcer', 'aria-live': 'polite' });
  frame.book.append(announcer);

  // ---- state ---------------------------------------------------------------
  let announcedId = null;

  function updateCounter() {
    const c = counterState(input.value);
    setText(counter, c.text);
    counter.classList.toggle('is-near-limit', c.nearLimit);
    counter.classList.toggle('is-over-limit', c.overLimit);
  }

  function showError(message) {
    setText(error, message || '');
    error.hidden = !message;
  }

  function autoscrollAfterRender({ stick, first }) {
    const scroller = frame.left.scroll;
    if (stick || first) {
      scroller.scrollTop = scroller.scrollHeight;
    }
  }

  /** Rebuild the message list. Cached: skips when the history JSON is unchanged. */
  function renderLog({ first = false } = {}) {
    const messages = store.getHistory();
    const scroller = frame.left.scroll;
    const stick = isNearBottom(scroller.scrollTop, scroller.scrollHeight, scroller.clientHeight);

    const key = JSON.stringify([messages.map((m) => [m.id, m.text, m.role, m.lost, m.recovered, m.pending, m.mood, m.source]), store.isSending()]);
    if (log.dataset.key === key) {
      // Even on cache hit, a fresh open should land at the newest message.
      if (first) autoscrollAfterRender({ stick: true, first: true });
      return;
    }
    log.dataset.key = key;
    log.replaceChildren();
    if (!messages.length) {
      const li = el('li', { className: 'chat-empty list-empty' }, CHAT_EMPTY_TEXT);
      log.append(li);
    } else {
      messages.forEach((m, i) => log.append(buildMessageRow(m, i)));
    }
    if (store.isSending()) log.append(buildTypingRow());
    autoscrollAfterRender({ stick, first });
    announceNewestGus(messages, { first });
  }

  function announceNewestGus(messages, { first = false } = {}) {
    const newest = [...messages].reverse().find((m) => m.role === 'gus' && !m.pending && !m.lost);
    if (!newest) return;
    if (announcedId === newest.id) return;
    const isInitialFill = announcedId === null;
    announcedId = newest.id;
    if (first || isInitialFill) return; // don't blurt the whole backlog on load
    setText(announcer, `Uncle Gus says: ${newest.text}`);
  }

  function updateSending() {
    const sending = store.isSending();
    input.disabled = sending;
    sendBtn.disabled = sending;
    sendBtn.textContent = sending ? 'Passing…' : 'Pass it over';
    for (const chip of chips.children) chip.disabled = sending;
  }

  function renderMoodLine() {
    const vm = store.getViewModel();
    const pill = logHead.querySelector('.chat-mood-pill');
    setText(pill, moodBadgeText(vm));
    pill.dataset.mood = vm ? vm.mood : '—';
  }

  async function submitText(text) {
    if (store.isSending()) return;
    const result = await actions.sendChat(text);
    if (!result || result.ok) {
      if (result && result.ok) {
        input.value = '';
        updateCounter();
      }
      showError(null);
      return;
    }
    showError(result.error);
    input.value = result.text != null ? result.text : text;
    updateCounter();
    input.focus();
  }

  input.addEventListener('input', () => {
    updateCounter();
    if (!error.hidden) showError(null);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submitText(input.value);
    }
  });
  sendBtn.addEventListener('click', () => submitText(input.value));
  [...chips.children].forEach((chip) => {
    chip.addEventListener('click', () => submitText(chip.textContent));
  });

  function refresh() {
    renderLog();
    renderMoodLine();
    updateSending();
    updateCounter();
  }

  function onOpen() {
    refresh();
    renderLog({ first: true });
  }

  return { book: frame.book, frame, refresh, onOpen, focusInput: () => input.focus() };
}