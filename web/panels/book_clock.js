// web/panels/book_clock.js — the grandfather clock book (Worker B).
//
// Left page: uptime (raw.uptime_s, formatted by the view model), awake since,
// last wake (cold boot or warm nap + how long he slept) and server time.
// Right page: sleep & polling — last chat at, drowsy/groggy status, poll mode
// from store.getConnection(), the line to the Sprite, and a "Wake Gus"
// button (actions.wake()) that only shows while he is drowsy or paused.

import { el, setText } from './pixel.js';
import { createBookFrame } from './frame.js';
import { clockView } from './helpers.js';

function clockRow(term) {
  const value = el('dd', { className: 'ledger-value clock-value' }, '—');
  const row = el(
    'div',
    { className: 'ledger-row clock-row' },
    el('dt', { className: 'ledger-term' }, term),
    value,
  );
  return { row, value };
}

export function createClockBook({ store, panels, actions }) {
  const frame = createBookFrame({ panelId: 'clock', onClose: () => panels.close() });

  // ---- left page: the hour ---------------------------------------------------
  const uptime = clockRow('Uptime');
  const awakeSince = clockRow('Awake since');
  const lastWake = clockRow('Last wake');
  const serverTime = clockRow('Server time');

  frame.left.scroll.append(
    el(
      'div',
      { className: 'page-inner' },
      el('h3', { className: 'page-title' }, 'The Hour'),
      el('dl', { className: 'ledger clock-ledger' }, uptime.row, awakeSince.row, lastWake.row, serverTime.row),
      el('p', { className: 'page-note' }, 'HTTP keeps a Sprite awake, so Gus only checks the clock while somebody is watching.'),
    ),
  );

  // ---- right page: naps & the line --------------------------------------------
  const lastChat = clockRow('Last chat at');
  const sleep = clockRow('Status');
  const poll = clockRow('Polling');
  const line = clockRow('Line to the Sprite');

  const wakeBtn = el(
    'button',
    {
      className: 'pixel-btn pixel-btn-gold wake-btn',
      type: 'button',
      hidden: true,
      onclick: () => actions.wake(),
    },
    'Wake Gus',
  );

  frame.right.scroll.append(
    el(
      'div',
      { className: 'page-inner page-inner-stack' },
      el('h3', { className: 'page-title' }, 'Naps & Notes'),
      el('dl', { className: 'ledger clock-ledger' }, lastChat.row, sleep.row, poll.row, line.row),
      wakeBtn,
      el('p', { className: 'page-note' }, 'Drowsing on the couch costs him nothing — someone still has to nudge him for pie.'),
    ),
  );

  function refresh() {
    const view = clockView(store.getState(), store.getViewModel(), store.getConnection());
    setText(uptime.value, view.uptime);
    setText(awakeSince.value, view.awakeSince);
    setText(lastWake.value, view.lastWake);
    setText(serverTime.value, view.serverTime);
    setText(lastChat.value, view.lastChat);
    setText(sleep.value, view.sleepLabel);
    setText(poll.value, view.pollLabel);
    setText(line.value, view.connectionLabel);
    wakeBtn.hidden = !view.showWake;
    frame.book.classList.toggle('is-mock', view.isMock);
  }

  return { book: frame.book, frame, refresh, onOpen: refresh };
}