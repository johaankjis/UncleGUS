// web/panels/book_body.js — the vitals book, with pages (Worker B).
//
// Pages: 'stomach' (disk & pantry), 'temper' (CPU), 'heartbeat' (memory).
// Left page: the current vital as a big blocky pixel meter + tone line.
// Right page: how Gus feels (mood + reason + activity) and a small-meter
// overview of all three vitals — each overview row is a button that calls
// panels.setPage(), so the pie and the fireplace hotspots land here too.
//
// Page navigation: pixel ◀ ▶ (wrap-around) + page tabs, all via the shared
// panels controller, and a 200ms page-turn animation on the left page.

import { BODY_PAGES } from '../app/contract.js';
import { el, setText, pixelIcon } from './pixel.js';
import { createBookFrame } from './frame.js';
import { BODY_PAGE_META, bodyPageStep, toneLine } from './helpers.js';

const METER_BLOCKS = 12;

function buildMeter({ small = false } = {}) {
  const blocks = [];
  for (let i = 0; i < METER_BLOCKS; i++) {
    blocks.push(el('span', { className: `meter-block${small ? ' meter-block-sm' : ''}` }));
  }
  return el(
    'div',
    {
      className: `meter${small ? ' meter-sm' : ''}`,
      role: 'progressbar',
      'aria-valuemin': '0',
      'aria-valuemax': '100',
      'aria-valuenow': '0',
    },
    blocks,
  );
}

function paintMeter(meter, ratio, label) {
  const on = Math.round(Math.max(0, Math.min(1, ratio)) * METER_BLOCKS);
  const blocks = meter.children;
  for (let i = 0; i < blocks.length; i++) {
    blocks[i].classList.toggle('on', i < on);
  }
  meter.setAttribute('aria-valuenow', String(Math.round(Math.max(0, Math.min(1, ratio)) * 100)));
  if (label) meter.setAttribute('aria-label', label);
}

export function createBodyBook({ store, panels }) {
  const frame = createBookFrame({ panelId: 'body', onClose: () => panels.close() });
  let page = BODY_PAGES[0];
  let turnTimer = 0;

  // ---- page navigation (◀ tabs ▶) ------------------------------------------
  const prevBtn = el('button', {
    className: 'pixel-btn pixel-btn-leather page-arrow',
    type: 'button',
    'aria-label': 'Previous page',
    onclick: () => panels.setPage(bodyPageStep(page, -1)),
  }, pixelIcon('arrowLeft', { size: 12 }));

  const nextBtn = el('button', {
    className: 'pixel-btn pixel-btn-leather page-arrow',
    type: 'button',
    'aria-label': 'Next page',
    onclick: () => panels.setPage(bodyPageStep(page, 1)),
  }, pixelIcon('arrowRight', { size: 12 }));

  const tabs = el(
    'div',
    { className: 'page-tabs', role: 'tablist', 'aria-label': 'Body pages' },
    ...BODY_PAGES.map((p) =>
      el(
        'button',
        {
          className: 'pixel-btn pixel-btn-tab page-tab',
          type: 'button',
          role: 'tab',
          dataset: { page: p },
          onclick: () => panels.setPage(p),
        },
        BODY_PAGE_META[p].tab,
      ),
    ),
  );

  frame.head.insertBefore(
    el('div', { className: 'page-nav' }, prevBtn, tabs, nextBtn),
    frame.close,
  );

  // ---- left page: the current vital -----------------------------------------
  const vitalName = el('h3', { className: 'page-title vital-title' }, BODY_PAGE_META[page].label);
  const bigMeter = buildMeter();
  const bigPct = el('span', { className: 'vital-pct' }, '—');
  const bigDetail = el('p', { className: 'vital-detail' }, '—');
  const bigTone = el('p', { className: 'vital-tone' }, '');
  const leftInner = el(
    'div',
    { className: 'page-inner page-inner-vital' },
    vitalName,
    el('div', { className: 'meter-row' }, bigMeter, bigPct),
    bigDetail,
    bigTone,
    el('p', { className: 'page-note' }, 'Measured by the sensor on the Sprite — his real body, not a mock-up.'),
  );
  frame.left.scroll.append(leftInner);

  // ---- right page: mood + overview ------------------------------------------
  const moodPill = el('span', { className: 'chat-mood-pill', 'data-mood': 'CONTENT' }, '—');
  const moodReason = el('p', { className: 'vital-detail mood-reason' }, '—');
  const activity = el('p', { className: 'ledger-value activity-line' }, '—');

  const overview = el(
    'div',
    { className: 'meter-overview', 'aria-label': 'All vitals' },
    el('h3', { className: 'page-title' }, 'All His Vitals'),
  );
  const overviewRows = {};
  for (const p of BODY_PAGES) {
    const meter = buildMeter({ small: true });
    const rowBtn = el(
      'button',
      {
        className: 'pixel-btn pixel-btn-flat overview-row',
        type: 'button',
        dataset: { page: p },
        onclick: () => panels.setPage(p),
        'aria-label': `Open the ${BODY_PAGE_META[p].label} page`,
      },
      el('span', { className: 'overview-label' }, BODY_PAGE_META[p].label),
      meter,
      el('span', { className: 'overview-pct' }, '—'),
    );
    overviewRows[p] = { meter, pct: rowBtn.querySelector('.overview-pct') };
    overview.append(rowBtn);
  }

  frame.right.scroll.append(
    el(
      'div',
      { className: 'page-inner page-inner-stack' },
      el('h3', { className: 'page-title' }, 'How He Feels'),
      moodPill,
      moodReason,
      activity,
      overview,
    ),
  );

  // ---- rendering --------------------------------------------------------------
  function renderVital(vm) {
    const v = vm ? vm.vitals[page] : null;
    const meta = BODY_PAGE_META[page];
    setText(vitalName, v ? v.label : meta.label);
    if (v) {
      bigMeter.dataset.tone = v.tone;
      paintMeter(bigMeter, v.ratio, v.label);
      setText(bigPct, v.pctText);
      setText(bigDetail, v.detailText);
      setText(bigTone, toneLine(v.tone));
      bigTone.dataset.tone = v.tone;
    } else {
      bigMeter.dataset.tone = 'calm';
      paintMeter(bigMeter, 0, meta.label);
      setText(bigPct, '—');
      setText(bigDetail, 'Still reading the gauges…');
      setText(bigTone, '');
    }
  }

  function renderOverview(vm) {
    for (const p of BODY_PAGES) {
      const v = vm ? vm.vitals[p] : null;
      const { meter, pct } = overviewRows[p];
      meter.dataset.tone = v ? v.tone : 'calm';
      paintMeter(meter, v ? v.ratio : 0, BODY_PAGE_META[p].label);
      setText(pct, v ? v.pctText : '—');
    }
  }

  function renderMood(vm) {
    setText(moodPill, vm ? vm.moodMeta.badgeText : '—');
    moodPill.dataset.mood = vm ? vm.mood : '—';
    setText(moodReason, vm ? vm.moodReason : '—');
    setText(activity, vm ? vm.activityDisplay : '—');
  }

  function showPage(nextPage, { animate = true } = {}) {
    if (!BODY_PAGES.includes(nextPage)) nextPage = BODY_PAGES[0];
    if (nextPage === page && !animate) return;
    page = nextPage;
    for (const tab of tabs.children) {
      const active = tab.dataset.page === page;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
      if (active) tab.setAttribute('tabindex', '0');
      else tab.setAttribute('tabindex', '-1');
    }
    renderVital(store.getViewModel());
    if (animate) {
      const target = leftInner;
      target.classList.remove('turning');
      void target.offsetWidth; // restart the animation
      target.classList.add('turning');
      clearTimeout(turnTimer);
      turnTimer = setTimeout(() => target.classList.remove('turning'), 240);
    }
  }

  function refresh() {
    const vm = store.getViewModel();
    renderVital(vm);
    renderOverview(vm);
    renderMood(vm);
    for (const tab of tabs.children) {
      const active = tab.dataset.page === page;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
    }
  }

  function onOpen(openPage) {
    showPage(openPage || BODY_PAGES[0], { animate: false });
    refresh();
  }

  return {
    book: frame.book,
    frame,
    refresh,
    onOpen,
    showPage,
    destroy() {
      clearTimeout(turnTimer);
    },
  };
}