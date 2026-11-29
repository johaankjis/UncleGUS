// web/panels/book_memory.js — the journal / ledger book (Worker B).
//
// Left page: the ledger — memory backend, boot kind, sequence number and a
// badge (ok / degraded / rollback) straight from the view model's `memory`.
// Right page: the rollback history (detected time, the lost events, the
// restore id) and the lessons, in a handwritten style.
//
// All of it comes from store.getViewModel() / store.getState(); nothing is
// invented. Pre-first-poll it shows an honest "reaching the Sprite" state.

import { el, setText, fillListCached } from './pixel.js';
import { createBookFrame } from './frame.js';
import { restoreCardLines } from './helpers.js';

function ledgerRow(term, value, valueClass = 'ledger-value') {
  return el(
    'div',
    { className: 'ledger-row' },
    el('dt', { className: 'ledger-term' }, term),
    el('dd', { className: valueClass }, value),
  );
}

export function createMemoryBook({ store, panels }) {
  const frame = createBookFrame({ panelId: 'memory', onClose: () => panels.close() });

  // ---- left page: the ledger ----------------------------------------------
  const badge = el('span', { className: 'mem-badge', 'data-state': 'ok' }, 'Remembering');
  const backend = ledgerRow('Memory', '—');
  const boot = ledgerRow('Boot', '—');
  const seq = ledgerRow('Sequence', '—');
  const degradedNote = el(
    'p',
    { className: 'mem-degraded-note', hidden: true },
    'His outside memory is not answering right now — this page might be a few beats behind.',
  );
  frame.left.scroll.append(
    el(
      'div',
      { className: 'page-inner' },
      el('h3', { className: 'page-title' }, 'The Ledger'),
      badge,
      el('dl', { className: 'ledger' }, backend, boot, seq),
      degradedNote,
      el('p', { className: 'page-note' },
        'Gus keeps his body on the Sprite and his memory outside it. Roll the machine back and this book is what survives.'),
    ),
  );

  // ---- right page: rollback history, this wake's rewind & lessons -----------
  // The permanent "Rollback History" lists every stored restore forever
  // (state.rollback_history); the card below it stays driven by `rollback`,
  // which only means "a NEW rollback detected by this process".
  const historySection = el('div', { className: 'restore-history-section' });
  const rollbackCard = el('div', { className: 'card card-rollback' });
  const lessonsList = el('ul', { className: 'lessons-list', 'aria-label': 'Lessons Gus remembers' });
  // M4B review F1: the right page must actually hold the rewind history and lessons.
  frame.right.scroll.append(
    el(
      'div',
      { className: 'page-inner page-inner-stack' },
      historySection,
      rollbackCard,
      el('h3', { className: 'page-title' }, 'Lessons'),
      lessonsList,
    ),
  );

  function renderRestoreHistory(raw) {
    const records = raw && Array.isArray(raw.rollback_history) ? raw.rollback_history : [];
    if (historySection.dataset.key === JSON.stringify(records)) return;
    historySection.dataset.key = JSON.stringify(records);
    historySection.replaceChildren();
    historySection.append(el('h3', { className: 'page-title' }, 'Rollback History'));
    if (!raw) {
      historySection.append(el('p', { className: 'list-empty' }, 'Still reaching the Sprite…'));
      return;
    }
    if (!records.length) {
      historySection.append(el(
        'p',
        { className: 'list-empty' },
        'No restores on record. The evening is intact.'));
      return;
    }
    for (const rec of records) {
      const list = el('ul', { className: 'restore-record', 'aria-label': 'One stored restore' });
      fillListCached(list, restoreCardLines(rec), {});
      historySection.append(list);
    }
  }

  function renderRollback(vm, raw) {
    rollbackCard.replaceChildren();
    rollbackCard.append(el('h3', { className: 'page-title' }, 'Newest Rewind'));
    const detected = Boolean(vm && vm.rollback && vm.rollback.detected);
    if (!vm) {
      rollbackCard.append(el('p', { className: 'list-empty' }, 'Still reaching the Sprite…'));
      return;
    }
    if (!detected) {
      rollbackCard.append(el('p', { className: 'list-empty' }, 'No new rollback since he woke up. The evening is intact.'));
      return;
    }
    const when = vm.rollback.detectedAtText;
    const restoreId = raw && raw.rollback ? raw.rollback.restore_id : null;
    rollbackCard.append(
      el(
        'p',
        { className: 'rollback-when' },
        when && when !== '—' ? `Rewound at ${when}` : 'A rewind was detected.',
      ),
      restoreId ? el('p', { className: 'rollback-restore' }, `Restore: ${restoreId}`) : null,
    );
    const lostLines = (vm.memory && vm.memory.lostLines) || [];
    const lostList = el('ul', { className: 'lost-list', 'aria-label': 'Events lost to the rollback' });
    fillListCached(lostList, lostLines, {});
    if (lostLines.length) {
      const intro = el('p', { className: 'lost-intro' }, 'What the machine forgot (he did not):');
      rollbackCard.append(intro, lostList);
    } else {
      rollbackCard.append(el('p', { className: 'list-empty' }, 'The rewind took nothing he cared about.'));
    }
  }

  function refresh() {
    const vm = store.getViewModel();
    const raw = store.getState();
    renderRestoreHistory(raw);
    const mem = vm ? vm.memory : null;
    if (mem) {
      setText(badge, mem.badgeText);
      badge.dataset.state = mem.badgeState || 'ok';
      setText(backend.lastChild, mem.backendText || '—');
      setText(boot.lastChild, mem.bootText || '—');
      setText(seq.lastChild, mem.seqText || '—');
      degradedNote.hidden = !mem.degraded;
    } else {
      setText(badge, '…');
      badge.dataset.state = 'ok';
      setText(backend.lastChild, 'reaching the Sprite…');
      setText(boot.lastChild, '—');
      setText(seq.lastChild, '—');
      degradedNote.hidden = true;
    }
    renderRollback(vm, raw);
    const lessons = mem ? mem.lessons : [];
    fillListCached(lessonsList, lessons, { emptyText: 'No lessons yet. Nobody has rolled him back today.' });
    if (!lessons.length) {
      lessonsList.classList.add('is-empty');
    } else {
      lessonsList.classList.remove('is-empty');
    }
  }

  return { book: frame.book, frame, refresh, onOpen: refresh };
}