// web/panels/book_planning.js — the dinner plan book (Worker B).
//
// Renders `plan.guests` and `family` EXACTLY as the API returns them. Both
// are empty arrays today, so the pages carry warm, honest empty states —
// no invented guests, dishes or RSVPs. The right page also points at what
// Gus can already do (chat + his memory notebook) with real jump links.

import { el, setText } from './pixel.js';
import { createBookFrame } from './frame.js';
import { planningView } from './helpers.js';

function guestRow(guest) {
  const invited = guest.invited
    ? el('span', { className: 'guest-rsvp rsvp-yes' }, 'invited')
    : el('span', { className: 'guest-rsvp rsvp-no' }, 'not invited yet');
  return el(
    'li',
    { className: 'guest-row' },
    el('span', { className: 'guest-name' }, guest.name),
    guest.dish ? el('span', { className: 'guest-dish' }, `— ${guest.dish}`) : null,
    invited,
  );
}

export function createPlanningBook({ store, panels }) {
  const frame = createBookFrame({ panelId: 'planning', onClose: () => panels.close() });

  // ---- left page: guest list ------------------------------------------------
  const guestCount = el('span', { className: 'page-count' }, '—');
  const guestList = el('ul', { className: 'guest-list', 'aria-label': 'Guest list' });
  const guestsEmpty = el('p', { className: 'plan-empty-state', hidden: true });

  frame.left.scroll.append(
    el(
      'div',
      { className: 'page-inner page-inner-stack' },
      el('div', { className: 'page-title-row' },
        el('h3', { className: 'page-title' }, 'Guest List'),
        guestCount),
      guestList,
      guestsEmpty,
      el('p', { className: 'page-note' }, 'When the planning tools land, this page keeps the seats and the dishes straight.'),
    ),
  );

  // ---- right page: family + what works today ---------------------------------
  const familyList = el('ul', { className: 'guest-list family-list', 'aria-label': 'Family members on other Sprites' });
  const familyEmpty = el('p', { className: 'plan-empty-state', hidden: true });

  const openChat = el(
    'button',
    {
      className: 'pixel-btn pixel-btn-parchment plan-link',
      type: 'button',
      onclick: () => panels.open('chat', { source: 'panel' }),
    },
    'Talk it through at the table');
  const openMemory = el(
    'button',
    {
      className: 'pixel-btn pixel-btn-parchment plan-link',
      type: 'button',
      onclick: () => panels.open('memory', { source: 'panel' }),
    },
    "Check his notebook");

  frame.right.scroll.append(
    el(
      'div',
      { className: 'page-inner page-inner-stack' },
      el('h3', { className: 'page-title' }, 'The Family (other Sprites)'),
      familyList,
      familyEmpty,
      el('div', { className: 'plan-today' },
        el('h3', { className: 'page-title' }, 'What Gus Can Do Today'),
        el('ul', { className: 'plan-today-list' },
          el('li', {}, 'Talk the dinner through, across the table (chat).'),
          el('li', {}, 'Remember every lesson, even across a rollback (his notebook).')),
        openChat,
        openMemory),
    ),
  );

  function refresh() {
    const view = planningView(store.getState());
    setText(guestCount, view.hasState ? `${view.guestCount} at the table` : '—');

    guestList.replaceChildren();
    if (view.guestRows.length) {
      for (const row of view.guestRows) guestList.append(guestRow(row));
      guestsEmpty.hidden = true;
    } else {
      guestsEmpty.hidden = false;
    }
    setText(guestsEmpty, view.guestsEmptyText);

    familyList.replaceChildren();
    if (view.familyCount) {
      for (const member of view.family) {
        const name = typeof member.name === 'string' ? member.name : (member.role || 'Relative');
        familyList.append(el('li', { className: 'guest-row' },
          el('span', { className: 'guest-name' }, name),
          typeof member.sprite === 'string' ? el('span', { className: 'guest-dish' }, `— ${member.sprite}`) : null));
      }
      familyEmpty.hidden = true;
    } else {
      familyEmpty.hidden = false;
    }
    setText(familyEmpty, view.familyEmptyText);
  }

  return { book: frame.book, frame, refresh, onOpen: refresh };
}