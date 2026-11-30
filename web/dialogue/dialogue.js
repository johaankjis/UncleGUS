// web/dialogue/dialogue.js — M6 §2.1: Gus's RPG-style dialogue box.
//
// A compact panel along the bottom of the screen; the room stays visible (and usable)
// behind it. It shows Gus's name, a portrait cropped at runtime from the existing
// gus-standing sprite sheet (no new art), his latest reply, a text input + Send, and
// 3–4 suggested questions chosen from the polled state (web/dialogue/suggestions.js).
//
// It sends ONLY through actions.sendChat(text): no new API. The chat book remains the
// full conversation history (recovered / lost markers included) and is one click away
// through "History".
//
// Open/close state lives in the DialogueController (web/app/contract.js); web/main.js
// keeps it exclusive with the books and routes Escape here.

import { DEFAULT_ATLAS, assetVersionQuery } from '../room.js';
import { suggestQuestions } from './suggestions.js';

/** Mood -> frame of the gus_standing sheet whose face is used for the portrait. */
export const PORTRAIT_FRAMES = Object.freeze({
  CONTENT: 0,
  STUFFED: 4,
  HEATED: 8,
  DROWSY: 13,
  GROGGY: 14,
  SHOOK: 20,
});
/** The head inside one 106x104 gus_standing cell. */
export const PORTRAIT_CROP = Object.freeze({ x: 29, y: 5, w: 48, h: 48 });
const PORTRAIT_SHEET = 'gus_standing';
const TYPE_STEP_MS = 22;
const TYPE_CHARS = 3;

/** Source rect (sprite-sheet px) of the portrait for a mood. Pure. */
export function portraitSourceRect(mood, atlas = DEFAULT_ATLAS) {
  const sheet = (atlas && atlas.sheets && atlas.sheets[PORTRAIT_SHEET]) || {};
  const [fw, fh] = Array.isArray(sheet.frame_size) ? sheet.frame_size : [106, 104];
  const cols = sheet.cols || 4;
  const frame = PORTRAIT_FRAMES[mood] ?? PORTRAIT_FRAMES.CONTENT;
  return {
    sx: (frame % cols) * fw + PORTRAIT_CROP.x,
    sy: Math.floor(frame / cols) * fh + PORTRAIT_CROP.y,
    sw: PORTRAIT_CROP.w,
    sh: PORTRAIT_CROP.h,
    frame,
  };
}

/**
 * What the dialogue shows as "Gus's latest reply". Pure.
 * The newest Gus message of the conversation; before any chat, his current line from
 * the state (the mood line). Never invented.
 */
export function latestGusLine(history, vm) {
  const messages = Array.isArray(history) ? history : [];
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const m = messages[i];
    if (m && m.role === 'gus' && typeof m.text === 'string' && m.text.trim()) {
      return {
        text: m.text.trim(),
        from: 'history',
        recovered: Boolean(m.recovered),
        lost: Boolean(m.lost),
        sourceBadge: m.sourceBadge || null,
      };
    }
  }
  const speech = vm && typeof vm.speech === 'string' ? vm.speech.trim() : '';
  return { text: speech, from: 'state', recovered: false, lost: false, sourceBadge: null };
}

/** The user's message Gus is answering right now (optimistic `pending` message), or ''. */
export function pendingUserText(history) {
  const messages = Array.isArray(history) ? history : [];
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const m = messages[i];
    if (m && m.role === 'user' && m.pending) return String(m.text || '');
  }
  return '';
}

export function createDialogue({ root, store, panels, actions, dialogue }) {
  const doc = root.ownerDocument;
  const win = doc.defaultView;
  const el = (tag, className, text) => {
    const n = doc.createElement(tag);
    if (className) n.className = className;
    if (text != null) n.textContent = text;
    return n;
  };
  const reducedQuery = win.matchMedia ? win.matchMedia('(prefers-reduced-motion: reduce)') : null;
  const finePointer = win.matchMedia ? win.matchMedia('(pointer: fine)') : null;

  // ---------------------------------------------------------------- DOM
  const box = el('section', 'gus-dialogue');
  box.hidden = true;
  box.tabIndex = -1;
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'false'); // the room behind it stays usable
  box.setAttribute('aria-labelledby', 'gus-dialogue-name');
  box.setAttribute('aria-describedby', 'gus-dialogue-reply');

  const portraitWrap = el('div', 'gd-portrait');
  const portrait = el('canvas', 'gd-portrait-canvas');
  portrait.width = PORTRAIT_CROP.w;
  portrait.height = PORTRAIT_CROP.h;
  portrait.setAttribute('role', 'img');
  portrait.setAttribute('aria-label', 'Uncle Gus');
  portraitWrap.appendChild(portrait);

  const main = el('div', 'gd-main');
  const head = el('div', 'gd-head');
  const name = el('h2', 'gd-name', 'Uncle Gus');
  name.id = 'gus-dialogue-name';
  const moodTag = el('span', 'gd-mood');
  const headSpacer = el('span', 'gd-spacer');
  const historyBtn = el('button', 'gd-link gd-history', 'History');
  historyBtn.type = 'button';
  historyBtn.setAttribute('aria-label', 'History: open the full conversation in the chat book');
  const closeBtn = el('button', 'gd-link gd-close', '✕');
  closeBtn.type = 'button';
  closeBtn.setAttribute('aria-label', 'Close the dialogue');
  head.append(name, moodTag, headSpacer, historyBtn, closeBtn);

  const youLine = el('p', 'gd-you');
  youLine.hidden = true;
  const reply = el('p', 'gd-reply');
  reply.id = 'gus-dialogue-reply';
  reply.setAttribute('aria-live', 'polite');
  const replyText = el('span', 'gd-reply-text');
  const replyTag = el('span', 'gd-reply-tag');
  replyTag.hidden = true;
  reply.append(replyText, replyTag);

  const suggestions = el('div', 'gd-suggestions');
  suggestions.setAttribute('role', 'group');
  suggestions.setAttribute('aria-label', 'Suggested questions');

  const form = el('form', 'gd-form');
  form.noValidate = true;
  const label = el('label', 'visually-hidden', 'Say something to Uncle Gus');
  label.htmlFor = 'gus-dialogue-input';
  // A one-row textarea (like the chat book's): Enter sends, Shift+Enter adds a line.
  const input = el('textarea', 'gd-input');
  input.id = 'gus-dialogue-input';
  input.rows = 1;
  input.maxLength = 2000;
  input.autocomplete = 'off';
  input.placeholder = 'Say something to Uncle Gus…';
  input.setAttribute('enterkeyhint', 'send');
  const sendBtn = el('button', 'gd-send', 'Send');
  sendBtn.type = 'submit';
  form.append(label, input, sendBtn);

  const error = el('p', 'gd-error');
  error.setAttribute('role', 'alert');
  error.hidden = true;

  main.append(head, youLine, reply, suggestions, form, error);
  box.append(portraitWrap, main);
  root.appendChild(box);

  // ---------------------------------------------------------------- portrait
  const sprite = new win.Image();
  let portraitMood = null;
  function drawPortrait(mood) {
    const ctx = portrait.getContext('2d');
    if (!ctx || !sprite.complete || !sprite.naturalWidth) return;
    const r = portraitSourceRect(mood);
    ctx.imageSmoothingEnabled = false;
    ctx.clearRect(0, 0, portrait.width, portrait.height);
    ctx.drawImage(sprite, r.sx, r.sy, r.sw, r.sh, 0, 0, portrait.width, portrait.height);
    portraitMood = mood;
    portrait.dataset.mood = mood;
    portrait.dataset.frame = String(r.frame);
  }
  sprite.addEventListener('load', () => drawPortrait(store.getViewModel()?.mood || 'CONTENT'));
  const sheetFile = DEFAULT_ATLAS.sheets?.[PORTRAIT_SHEET]?.file || 'gus-standing.png';
  sprite.src = `assets/sprites/${sheetFile}${assetVersionQuery(import.meta.url)}`;

  // ---------------------------------------------------------------- reply + typewriter
  let typeTimer = 0;
  let shownText = null;

  function stopTyping() {
    if (typeTimer) { win.clearInterval(typeTimer); typeTimer = 0; }
  }

  function showReply(text, { typeIn = false } = {}) {
    stopTyping();
    shownText = text;
    box.dataset.replyState = 'said';
    if (!typeIn || !text || (reducedQuery && reducedQuery.matches)) {
      replyText.textContent = text;
      return;
    }
    let shown = 0;
    replyText.textContent = '';
    typeTimer = win.setInterval(() => {
      shown += TYPE_CHARS;
      if (shown >= text.length) {
        stopTyping();
        replyText.textContent = text;
        return;
      }
      replyText.textContent = text.slice(0, shown);
    }, TYPE_STEP_MS);
  }

  // ---------------------------------------------------------------- render
  let suggestionKey = '';

  function renderSuggestions(sending) {
    const list = suggestQuestions(store.getState());
    const key = list.join('\n');
    if (key !== suggestionKey) {
      suggestionKey = key;
      const hadFocus = suggestions.contains(doc.activeElement);
      suggestions.replaceChildren(
        ...list.map((text) => {
          const b = el('button', 'gd-suggestion', text);
          b.type = 'button';
          b.addEventListener('click', () => submit(text));
          return b;
        })
      );
      if (hadFocus) input.focus({ preventScroll: true });
    }
    for (const b of suggestions.children) b.disabled = sending;
  }

  function refresh() {
    if (box.hidden) return;
    const vm = store.getViewModel();
    const history = store.getHistory();
    const sending = store.isSending();
    const mood = vm ? vm.mood : 'CONTENT';

    moodTag.textContent = vm ? vm.moodMeta.label : '';
    box.dataset.mood = mood;
    if (mood !== portraitMood) drawPortrait(mood);

    const pending = sending ? pendingUserText(history) : '';
    youLine.hidden = !pending;
    youLine.textContent = pending ? `You: ${pending}` : '';

    if (sending) {
      stopTyping();
      shownText = null;
      box.dataset.replyState = 'thinking';
      replyText.textContent = 'Uncle Gus is thinking…';
      replyTag.hidden = true;
    } else {
      const line = latestGusLine(history, vm);
      // Polls and history reloads never re-type a line: only a reply to a message sent
      // from this box is typed (see submit()). A changed text is simply shown.
      if (line.text !== shownText) showReply(line.text);
      const tag = line.lost ? 'lost in the rewind' : line.recovered ? 'recovered after rewind' : '';
      replyTag.textContent = tag;
      replyTag.hidden = !tag;
      replyTag.dataset.kind = line.lost ? 'lost' : line.recovered ? 'recovered' : '';
    }

    input.readOnly = sending;
    sendBtn.disabled = sending;
    sendBtn.textContent = sending ? '…' : 'Send';
    box.setAttribute('aria-busy', sending ? 'true' : 'false');
    renderSuggestions(sending);
  }

  function showError(message) {
    error.textContent = message || '';
    error.hidden = !message;
  }

  async function submit(text) {
    if (store.isSending()) return;
    showError(null);
    const result = await actions.sendChat(text);
    if (result && result.ok) {
      if (text === input.value) input.value = '';
      const replied = result.reply && typeof result.reply.text === 'string' ? result.reply.text.trim() : '';
      if (replied && !box.hidden) showReply(replied, { typeIn: true });
      refresh();
    } else if (result) {
      showError(result.error);
      if (result.text != null && !input.value) input.value = result.text;
    }
    if (!box.hidden) input.focus({ preventScroll: true });
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    submit(input.value);
  });
  input.addEventListener('input', () => {
    if (!error.hidden) showError(null);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submit(input.value);
    }
  });
  closeBtn.addEventListener('click', () => dialogue.close());
  historyBtn.addEventListener('click', () => {
    // Focus goes back to where it was first, so the chat book restores it there on close.
    dialogue.close({ restoreFocus: true });
    panels.open('chat', { source: 'dialogue' });
  });

  // ---------------------------------------------------------------- open / close
  let lastFocused = null;

  function show() {
    lastFocused = doc.activeElement;
    box.hidden = false;
    shownText = null; // show the latest line in full: reopening never replays a typewriter
    showError(null);
    refresh();
    box.classList.remove('is-opening');
    void box.offsetWidth;
    box.classList.add('is-opening');
    const target = !finePointer || finePointer.matches ? input : box; // no surprise keyboard on touch
    target.focus({ preventScroll: true });
  }

  function hide(restoreFocus) {
    stopTyping();
    const hadFocus = box.contains(doc.activeElement);
    box.hidden = true;
    box.classList.remove('is-opening');
    if (restoreFocus && hadFocus) {
      let target = lastFocused;
      const usable = (n) => n && n.isConnected && typeof n.focus === 'function' && n !== doc.body && n.getAttribute('aria-hidden') !== 'true';
      if (!usable(target)) target = doc.querySelector('[data-hotspot="gus"]');
      if (usable(target)) target.focus({ preventScroll: true });
    }
    lastFocused = null;
  }

  const unsubDialogue = dialogue.subscribe((ev) => {
    if (ev.type === 'open') show();
    else if (ev.type === 'close') hide(ev.restoreFocus);
  });
  const unsubStore = store.subscribe((ev) => {
    if (ev.type === 'fx') return;
    refresh();
  });

  return {
    box,
    refresh,
    destroy() {
      stopTyping();
      unsubDialogue();
      unsubStore();
      box.remove();
    },
  };
}
