// web/panels/book_planning.js — the dinner plan book (Worker B, M3B).
//
// Left page: the guest list with dish + invite status chip, the add-guest
// form (name, optional email + dish) and per-guest controls (assign dish,
// remove). Right page: the invitations (confirm -> per-guest results), the
// family (other Sprites, still honest/empty) and the jump links.
//
// All data is real: raw.plan (masked emails, ledger invite status) through
// planningView(), every change through actions.plan (both adapters). No
// fabricated guests, no fake "sent". While delivery is mock the book says
// so, loudly: "Mock mail — nothing really sent".
//
// NOTE on inputs: every <input> this book uses is created ONCE at boot
// (while the book is hidden) and never re-parented; guest rows only contain
// regular elements (spans/buttons). Reparenting or creating <input>
// elements dynamically crashes the fontless headless Chromium used for the
// browser checks (SkFontMgr FATAL), so the assign-dish editor is a shared,
// pre-created control driven by the row buttons.

import { el, setText } from './pixel.js';
import { createBookFrame } from './frame.js';
import { planningView, inviteResultLine } from './helpers.js';

function guestRow(guest, { onAssignDish, onRemove }) {
  const chip = el('span', {
    className: `invite-chip invite-${guest.chip.state}`,
    'data-state': guest.chip.state,
  }, guest.chip.label);
  const assignBtn = el('button', {
    className: 'pixel-btn pixel-btn-parchment plan-mini-btn plan-assign-btn',
    type: 'button',
    title: `Assign or change the dish for ${guest.name}`,
    'aria-label': `Assign or change the dish for ${guest.name}`,
    onclick: () => onAssignDish(guest),
  }, 'dish…');
  const removeBtn = el('button', {
    className: 'pixel-btn pixel-btn-parchment plan-mini-btn plan-remove-btn',
    type: 'button',
    title: `Remove ${guest.name} from the plan`,
    'aria-label': `Remove ${guest.name} from the plan`,
    onclick: () => onRemove(guest),
  }, 'remove');
  return el(
    'li',
    { className: 'guest-row plan-guest-row', dataset: { guestId: guest.id } },
    el('div', { className: 'plan-guest-main' },
      el('span', { className: 'guest-name' }, guest.name),
      guest.emailMasked
        ? el('span', { className: 'guest-email plan-email-masked' }, guest.emailMasked)
        : null,
      guest.dish
        ? el('span', { className: 'guest-dish' }, `— ${guest.dish}`)
        : el('span', { className: 'guest-dish plan-no-dish' }, '— no dish yet'),
      chip),
    el('div', { className: 'plan-guest-controls' }, assignBtn, removeBtn),
  );
}

export function createPlanningBook({ store, panels, actions }) {
  const frame = createBookFrame({ panelId: 'planning', onClose: () => panels.close() });

  // ---- left page: guest list + dish editor + add-guest form ------------------
  const guestCount = el('span', { className: 'page-count' }, '—');
  const deliveryBadge = el(
    'span',
    { className: 'delivery-badge', 'data-delivery': 'mock', hidden: true },
    'Mock mail — nothing really sent',
  );
  const guestList = el('ul', { className: 'guest-list plan-guest-list', 'aria-label': 'Guest list' });
  const guestsEmpty = el('p', { className: 'plan-empty-state', hidden: true });

  // the shared assign-dish editor: pre-created, filled by the row buttons
  let dishGuest = null; // {id, name} of the guest the dish is for
  const dishForLabel = el('span', { className: 'input-label' }, 'Dish');
  const dishInput = el('input', {
    className: 'plan-input', type: 'text', maxlength: '60',
    id: 'plan-dish-input', placeholder: 'pecan pie',
    'aria-label': 'The dish this guest brings',
  });
  const dishSetBtn = el('button', {
    className: 'pixel-btn pixel-btn-gold plan-mini-btn', type: 'button',
  }, 'Set the dish');
  const dishBar = el('div', { className: 'plan-form plan-dish-bar', hidden: true },
    dishForLabel, dishInput, dishSetBtn);

  function openDishEditor(guest) {
    dishGuest = { id: guest.id, name: guest.name };
    setText(dishForLabel, `Dish for ${guest.name}`);
    dishInput.value = guest.dish || '';
    dishBar.hidden = false;
    dishInput.focus();
  }

  async function submitDish() {
    if (!dishGuest) return;
    showError(null);
    const result = await actions.plan.assignDish(dishGuest.id, dishInput.value.trim());
    if (!result.ok) showError(result.error);
    dishGuest = null;
    dishBar.hidden = true;
    refresh();
  }
  dishSetBtn.addEventListener('click', () => submitDish());
  dishInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') submitDish();
  });

  async function removeGuest(guest) {
    showError(null);
    const result = await actions.plan.removeGuest(guest.id);
    if (!result.ok) showError(result.error);
    refresh();
  }

  const nameInput = el('input', {
    className: 'plan-input', type: 'text', maxlength: '60',
    id: 'plan-guest-name', placeholder: 'Aunt Lisa',
    'aria-label': 'Guest name',
  });
  const emailInput = el('input', {
    className: 'plan-input', type: 'text', maxlength: '120',
    id: 'plan-guest-email', placeholder: 'lisa@example.com (optional)',
    'aria-label': 'Guest email, optional',
  });
  const newGuestDishInput = el('input', {
    className: 'plan-input', type: 'text', maxlength: '60',
    id: 'plan-guest-dish', placeholder: 'pecan pie (optional)',
    'aria-label': 'Dish they bring, optional',
  });
  const addBtn = el('button', {
    className: 'pixel-btn pixel-btn-gold plan-add-btn', type: 'button',
  }, 'Add a guest');
  const planError = el('p', { className: 'plan-error', role: 'alert', hidden: true });

  async function submitAddGuest() {
    const name = nameInput.value;
    const email = emailInput.value.trim();
    const dish = newGuestDishInput.value.trim();
    showError(null);
    addBtn.disabled = true;
    try {
      const result = await actions.plan.addGuest({ name, email: email || null, dish: dish || null });
      if (result.ok) {
        nameInput.value = '';
        emailInput.value = '';
        newGuestDishInput.value = '';
      } else {
        showError(result.error);
      }
    } finally {
      addBtn.disabled = false;
      refresh();
    }
  }
  addBtn.addEventListener('click', () => submitAddGuest());
  for (const input of [nameInput, emailInput, newGuestDishInput]) {
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') submitAddGuest();
    });
  }

  function showError(message) {
    setText(planError, message || '');
    planError.hidden = !message;
  }

  frame.left.scroll.append(
    el(
      'div',
      { className: 'page-inner page-inner-stack' },
      el('div', { className: 'page-title-row' },
        el('h3', { className: 'page-title' }, 'Guest List'),
        guestCount),
      deliveryBadge,
      guestList,
      guestsEmpty,
      dishBar,
      el('div', { className: 'plan-form', 'aria-label': 'Add a guest' },
        el('label', { className: 'input-label', for: 'plan-guest-name' }, 'Name'),
        nameInput,
        el('label', { className: 'input-label', for: 'plan-guest-email' }, 'Email (optional)'),
        emailInput,
        el('label', { className: 'input-label', for: 'plan-guest-dish' }, 'Dish (optional)'),
        newGuestDishInput,
        planError,
        addBtn),
    ),
  );

  // ---- right page: invitations + family + what works today --------------------
  const inviteSection = el('div', { className: 'plan-invites' });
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
      el('h3', { className: 'page-title' }, 'Invitations'),
      inviteSection,
      el('h3', { className: 'page-title' }, 'The Family (other Sprites)'),
      familyList,
      familyEmpty,
      el('div', { className: 'plan-today' },
        el('h3', { className: 'page-title' }, 'What Gus Can Do Today'),
        el('ul', { className: 'plan-today-list' },
          el('li', {}, 'Keep the guests and dishes straight (this book).'),
          el('li', {}, 'Send the invites exactly once, even across a rollback.'),
          el('li', {}, 'Remember every lesson, even across a rollback (his notebook).')),
        openChat,
        openMemory),
    ),
  );

  // -- the invitations area: confirm -> send -> per-guest results ----------------
  let inviteStep = 'idle'; // idle | confirm | sending | results
  let inviteResults = [];

  function renderInvites(view) {
    // Cache-guarded like the guest list: a mid-confirm poll must not swap
    // the buttons out from under the user's click.
    const key = JSON.stringify([inviteStep, view.hasState, view.guestCount,
      view.isMockDelivery, inviteResults]);
    if (inviteSection.dataset.key === key) return;
    inviteSection.dataset.key = key;
    inviteSection.replaceChildren();
    if (!view.hasState) {
      inviteSection.append(el('p', { className: 'list-empty' }, 'Still reaching the Sprite…'));
      return;
    }
    if (!view.guestCount) {
      inviteSection.append(el(
        'p',
        { className: 'list-empty' },
        'Add a guest with an email address first; then the invites can go out.'));
      return;
    }

    const describe = el('p', { className: 'page-note' },
      view.isMockDelivery
        ? 'One invite per guest with an email, through the durable ledger: never twice, even after a rewind.'
        : 'REAL EMAIL is enabled: one invite per allowed guest, never twice.');
    inviteSection.append(describe);

    if (inviteStep === 'confirm') {
      const confirmBtn = el('button', {
        className: 'pixel-btn pixel-btn-gold plan-invite-btn',
        type: 'button',
      }, view.isMockDelivery ? 'Yes — send the (mock) invites' : 'Yes — send the real invites');
      const cancelBtn = el('button', {
        className: 'pixel-btn pixel-btn-parchment plan-invite-btn',
        type: 'button',
      }, 'Never mind');
      confirmBtn.addEventListener('click', () => doSend());
      cancelBtn.addEventListener('click', () => { inviteStep = 'idle'; renderInvites(view); });
      inviteSection.append(
        el('p', { className: 'invite-confirm-note' }, 'Send the invitations now?'),
        el('div', { className: 'invite-confirm-row' }, confirmBtn, cancelBtn));
      return;
    }

    if (inviteStep === 'sending') {
      inviteSection.append(el('p', { className: 'list-empty' }, 'Sealing the envelopes…'));
      return;
    }

    const sendBtn = el('button', {
      className: 'pixel-btn pixel-btn-gold plan-invite-btn',
      type: 'button',
    }, 'Send invitations');
    sendBtn.addEventListener('click', () => { inviteStep = 'confirm'; renderInvites(view); });
    inviteSection.append(sendBtn);

    if (inviteStep === 'results' && inviteResults.length) {
      const list = el('ul', { className: 'invite-results', 'aria-label': 'Invitation results' });
      for (const line of inviteResults) list.append(el('li', { className: 'invite-result' }, line));
      inviteSection.append(el('p', { className: 'page-note' }, 'The ledger remembers every send:'), list);
    }
  }

  async function doSend() {
    inviteStep = 'sending';
    renderInvites(planningView(store.getState()));
    const result = await actions.plan.sendInvites();
    inviteResults = Array.isArray(result.results)
      ? result.results.map((r) => inviteResultLine(r))
      : [];
    if (!result.ok) {
      inviteResults = [result.error || 'The invites could not go out.'];
    }
    inviteStep = 'results';
    refresh();
  }

  function refresh() {
    const view = planningView(store.getState());
    setText(guestCount, view.hasState ? `${view.guestCount} at the table` : '—');

    // the mock-mail badge: honest about exactly what "send" means here
    deliveryBadge.hidden = !view.hasState || !view.isMockDelivery;
    deliveryBadge.dataset.delivery = view.delivery;
    setText(deliveryBadge, 'Mock mail — nothing really sent');

    // Cache-guarded: a poll fires every ~1.5s while the book is open, and
    // rebuilding the rows on every poll would flicker. Rebuild only when
    // the plan data really changed.
    const planKey = JSON.stringify(view.guestRows);
    if (guestList.dataset.key !== planKey) {
      guestList.dataset.key = planKey;
      guestList.replaceChildren();
      if (view.guestRows.length) {
        for (const row of view.guestRows) {
          guestList.append(guestRow(row, { onAssignDish: openDishEditor, onRemove: removeGuest }));
        }
        guestsEmpty.hidden = true;
      } else {
        guestsEmpty.hidden = false;
      }
      setText(guestsEmpty, view.hasState
        ? view.guestsEmptyText
        : 'Still reaching the Sprite for the plan…');
    }

    renderInvites(view);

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
