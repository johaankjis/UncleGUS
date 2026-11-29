// web/panels/frame.js — the shared leather-bound book frame (Worker B).
//
// Every book overlay (chat, memory, body, clock, planning) is built from this
// frame: a leather cover with gold corner studs, a title head with a pixel
// close button, and a two-page parchment spread (stacks to one column on
// phones). Book modules fill the two page scrolls with their own content.
//
// The frame owns role="dialog" + aria-modal + the labelled title, so the
// a11y contract is identical across books.

import { addCornerStuds, el, pixelIcon } from './pixel.js';
import { BOOK_META } from './helpers.js';

/**
 * Build one book frame.
 *
 * @returns {{ book, title, close, head, left:{ page, scroll }, right:{ page, scroll }, autofocus }}
 */
export function createBookFrame({ panelId, onClose }) {
  const meta = BOOK_META[panelId] || { title: panelId, ribbon: panelId, subtitle: '' };
  const titleId = `book-title-${panelId}`;

  const close = el(
    'button',
    {
      className: 'book-close pixel-btn pixel-btn-leather',
      type: 'button',
      'aria-label': `Close the book — ${meta.title}`,
      onclick: onClose,
    },
    pixelIcon('close', { size: 14 }),
  );

  const head = el(
    'header',
    { className: 'book-head' },
    el('h2', { className: 'book-title', id: titleId }, meta.title),
    meta.subtitle ? el('p', { className: 'book-subtitle' }, meta.subtitle) : null,
    close,
  );

  function makePage(side, pageNo) {
    const scroll = el('div', { className: 'page-scroll' });
    const page = el(
      'section',
      { className: `book-page page-${side}`, 'aria-label': `${side} page` },
      scroll,
      el('span', { className: 'page-no', 'aria-hidden': 'true' }, `— ${pageNo} —`),
    );
    return { page, scroll };
  }

  const left = makePage('left', 1);
  const right = makePage('right', 2);

  const spread = el('div', { className: 'book-spread' }, left.page, right.page);

  const book = el(
    'section',
    {
      className: 'book',
      'data-panel': panelId,
      role: 'dialog',
      'aria-modal': 'true',
      'aria-labelledby': titleId,
      tabindex: '-1',
      hidden: true,
    },
    head,
    spread,
  );
  addCornerStuds(book);

  // `autofocus` is the element focused when the book opens (default: the close
  // button). Book modules may reassign it (the chat book focuses its input).
  return { book, title: book.querySelector(`#${titleId}`), close, head, left, right, autofocus: close };
}