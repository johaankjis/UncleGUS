// web/panels/panels.js — the book overlays (Worker B, M4B).
//
// Five leather-bound books rendered into #panel-root over the animated room:
//   chat (Table Talk), memory (Gus's Notebook), body (How the Ol’ Boy Feels,
//   pages stomach/temper/heartbeat), clock (The Grandfather Clock) and
//   planning (The Dinner Plan).
//
// This module owns the shared frame: a dim/vignette backdrop (pointer events
// enabled here only), a bookmark "table of contents" ribbon to jump between
// books, focus management (move focus in on open, trap Tab, restore on
// close) and the open/page-turn animations. Book content lives in the
// book_*.js modules; all data comes through the frozen contract objects
// (store / panels / actions) — never from Worker A's scene code.

import { BODY_PAGES, PANEL_IDS } from '../app/contract.js';
import { el, setText } from './pixel.js';
import { BOOK_META } from './helpers.js';
import { createChatBook } from './book_chat.js';
import { createMemoryBook } from './book_memory.js';
import { createBodyBook } from './book_body.js';
import { createClockBook } from './book_clock.js';
import { createPlanningBook } from './book_planning.js';

const OPEN_ANIM_MS = 250;
const TURN_ANIM_MS = 220;

export function createPanels({ root, store, panels, actions }) {
  const doc = root.ownerDocument;
  let currentId = null;
  let lastFocused = null;
  let openTimer = 0;

  // ---- one backdrop + the five books -----------------------------------------
  const backdrop = el('div', { className: 'book-backdrop', hidden: true });

  const books = {
    chat: createChatBook({ store, panels, actions }),
    memory: createMemoryBook({ store, panels, actions }),
    body: createBodyBook({ store, panels, actions }),
    clock: createClockBook({ store, panels, actions }),
    planning: createPlanningBook({ store, panels, actions }),
  };

  // ---- table of contents ribbon (jump between books) ---------------------------
  const ribbons = el('nav', { className: 'book-ribbons', 'aria-label': 'Bookmarks' });
  const ribbonBtns = {};
  for (const id of PANEL_IDS) {
    const btn = el(
      'button',
      {
        className: 'pixel-btn pixel-btn-ribbon book-ribbon',
        type: 'button',
        dataset: { open: id },
        onclick: () => panels.open(id, { source: 'panel' }),
      },
      el('span', { className: 'ribbon-label' }, BOOK_META[id].ribbon),
    );
    btn.setAttribute('aria-label', `Open the ${BOOK_META[id].title} book`);
    ribbonBtns[id] = btn;
    ribbons.append(btn);
  }

  for (const id of PANEL_IDS) backdrop.append(books[id].book);
  backdrop.append(ribbons);
  root.append(backdrop);

  // ---- open / close / page ------------------------------------------------------
  function updateRibbons() {
    for (const id of PANEL_IDS) {
      ribbonBtns[id].classList.toggle('is-active', id === currentId);
      ribbonBtns[id].setAttribute('aria-current', id === currentId ? 'true' : 'false');
    }
  }

  function restartOpenAnimation(bookEl) {
    bookEl.classList.remove('is-opening');
    void bookEl.offsetWidth; // restart the CSS animation
    bookEl.classList.add('is-opening');
    clearTimeout(openTimer);
    openTimer = setTimeout(() => bookEl.classList.remove('is-opening'), OPEN_ANIM_MS + 20);
  }

  function showBook(panelId, page) {
    const book = books[panelId];
    if (!book) return;
    if (!currentId) lastFocused = doc.activeElement;
    if (currentId && currentId !== panelId) {
      books[currentId].book.hidden = true;
      books[currentId].book.classList.remove('is-opening');
    }
    currentId = panelId;
    backdrop.hidden = false;
    book.book.hidden = false;
    if (panelId === 'body') {
      book.onOpen(page && BODY_PAGES.includes(page) ? page : BODY_PAGES[0]);
    } else {
      book.onOpen();
    }
    updateRibbons();
    restartOpenAnimation(book.book);
    // Focus moves into the book container (tabindex=-1) so screen readers
    // announce the labelled dialog; the close button is one Tab away.
    book.book.focus({ preventScroll: true });
  }

  function hideBook({ restoreFocus = true } = {}) {
    clearTimeout(openTimer);
    if (!currentId) {
      backdrop.hidden = true;
      return;
    }
    const book = books[currentId];
    book.book.hidden = true;
    book.book.classList.remove('is-opening');
    currentId = null;
    backdrop.hidden = true;
    updateRibbons();
    if (restoreFocus && lastFocused && lastFocused.isConnected && typeof lastFocused.focus === 'function') {
      lastFocused.focus({ preventScroll: true });
    }
    lastFocused = null;
  }

  const unsubPanels = panels.subscribe((ev) => {
    if (ev.type === 'open') showBook(ev.panelId, ev.page);
    else if (ev.type === 'close') hideBook({ restoreFocus: true });
    else if (ev.type === 'page' && currentId === ev.panelId && books[ev.panelId]) {
      // Only the body book has pages; setPage on the other books would be a
      // stray call (the controller allows it), so guard before dispatching.
      if (typeof books[ev.panelId].showPage === 'function') books[ev.panelId].showPage(ev.page);
      else books[ev.panelId].refresh();
      updateRibbons();
    }
  });

  // ---- live updates while a book is open (polls every ~1.5s) --------------------
  // Refresh only the open book; the others re-render on open.
  const unsubStore = store.subscribe((ev) => {
    if (!currentId) return;
    if (ev.type === 'fx') return; // the room owns the rewind/recall effects
    const book = books[currentId];
    if (book) book.refresh();
  });

  // ---- closing interactions -------------------------------------------------------
  // Escape is handled globally in web/main.js -> panels.close().
  backdrop.addEventListener('click', (e) => {
    if (e.target === backdrop) panels.close();
  });

  // Focus trap: Tab (and Shift+Tab) stay inside the open book.
  function onKeydown(e) {
    if (!currentId || e.key !== 'Tab') return;
    const focusables = backdrop.querySelectorAll(
      'button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
    );
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    const active = doc.activeElement;
    if (e.shiftKey) {
      if (active === first || !backdrop.contains(active)) {
        e.preventDefault();
        last.focus();
      }
    } else if (active === last || !backdrop.contains(active)) {
      e.preventDefault();
      first.focus();
    }
  }
  doc.addEventListener('keydown', onKeydown);

  function destroy() {
    unsubPanels();
    unsubStore();
    doc.removeEventListener('keydown', onKeydown);
    clearTimeout(openTimer);
    if (typeof books.body.destroy === 'function') books.body.destroy();
    root.replaceChildren();
  }

  return { destroy, books, backdrop };
}

// Re-exported for tests / debugging; the factory above is the contract entry.
export { BOOK_META, PANEL_IDS };