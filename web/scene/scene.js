// web/scene/scene.js — Worker A. The immersive pixel-art room IS the application.
// Full-viewport Canvas room + interactive hotspots + game-style HUD + speech
// bubble + VHS rewind overlay + offline mock controls.
// M6: Gus's bubble speaks each utterance once (web/dialogue/utterance.js), clicking Gus
// opens the RPG dialogue box, and the family speaks scripted lines above their heads
// (web/dialogue/family.js: never the network, never the backend).
import { createRoomRenderer, ROOM_WIDTH, ROOM_HEIGHT } from '../room.js';
import { HOTSPOTS, PANEL_IDS } from '../app/contract.js';
import {
  computeStageLayout,
  clampPan,
  roomPointToViewport,
  roomRectToViewport,
  panToRoomPoint,
  panForRect,
  truncateSpeech,
  computeHudStatus,
} from './geometry.js';
import { isSpeakerAvailable, speakerViewportAnchor } from './speakers.js';
import { createUtteranceTracker, readingDurationMs } from '../dialogue/utterance.js';
import { createFamilyScheduler } from '../dialogue/family.js';

const HOTSPOT_IDS = Object.keys(HOTSPOTS);
const FAMILY_TICK_MS = 250;

/** Loading-screen copy per asset phase (pure; see room.getAssetStatus().phase). */
export function loadingCopy(phase) {
  if (phase === 'retrying') {
    return { title: 'Still setting the table…', sub: 'The dining room is slow to wake. Trying again.' };
  }
  if (phase === 'stalled') {
    return {
      title: 'The dining room is taking its time',
      sub: 'Uncle Gus keeps trying on his own. No need to refresh.',
    };
  }
  if (phase === 'ready') return { title: '', sub: '' };
  return { title: 'Setting the table…', sub: 'Uncle Gus is lighting the fire.' };
}

export function createScene({ root, store, panels, actions, dialogue = null }) {
  const doc = root.ownerDocument;
  const win = doc.defaultView;
  const reducedQuery = win.matchMedia('(prefers-reduced-motion: reduce)');
  const prefersReducedMotion = () => Boolean(reducedQuery && reducedQuery.matches);

  root.classList.add('scene');
  const el = (tag, className) => {
    const n = doc.createElement(tag);
    if (className) n.className = className;
    return n;
  };

  // ---------------------------------------------------------------- DOM
  const canvas = el('canvas', 'room-canvas');
  canvas.width = ROOM_WIDTH;
  canvas.height = ROOM_HEIGHT;
  canvas.setAttribute('aria-label', "Uncle Gus's Thanksgiving dining room");
  canvas.setAttribute('role', 'img');
  root.appendChild(canvas);

  const vignette = el('div', 'room-vignette');
  root.appendChild(vignette);

  // VHS rewind overlay (z --z-vhs, pointer-events: none)
  const vhsOverlay = el('div', 'vhs-rewind-overlay');
  vhsOverlay.hidden = true;
  vhsOverlay.setAttribute('aria-hidden', 'true');
  vhsOverlay.innerHTML =
    '<div class="vhs-scanlines"></div>' +
    '<div class="vhs-tracking-bar"></div>' +
    '<div class="vhs-osd vhs-osd-top"><span class="vhs-osd-play">&#9664;&#9664; REW</span>' +
    '<span class="vhs-osd-time">SP 0:00</span></div>' +
    '<div class="vhs-osd vhs-osd-bottom">&#9664;&#9664; REWIND — restoring checkpoint</div>';
  root.appendChild(vhsOverlay);

  // Loading screen (M6 hotfix): covers the room until room.png has really loaded, so
  // nobody ever floats over a blank background. Text only via textContent.
  const loading = el('div', 'room-loading');
  loading.setAttribute('role', 'status');
  loading.setAttribute('aria-live', 'polite');
  const loadingArt = el('div', 'room-loading-art');
  loadingArt.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < 5; i += 1) loadingArt.appendChild(el('span', 'room-loading-leaf'));
  const loadingTitle = el('p', 'room-loading-title');
  const loadingSub = el('p', 'room-loading-sub');
  loading.append(loadingArt, loadingTitle, loadingSub);
  root.appendChild(loading);
  let loadingPhase = null;
  function applyAssetStatus(status) {
    const phase = status && !status.ready ? status.phase : 'ready';
    if (phase === loadingPhase) return; // aria-live: only speak when the phase changes
    loadingPhase = phase;
    const copy = loadingCopy(phase);
    loading.dataset.phase = phase;
    root.classList.toggle('is-room-loading', phase !== 'ready');
    if (phase === 'ready') {
      loading.hidden = true;
      return;
    }
    loadingTitle.textContent = copy.title;
    loadingSub.textContent = copy.sub;
    loading.hidden = false;
  }

  // HUD pills: notebook glow + pie stage (driven by room.js)
  const notebookIndicator = el('span', 'prop-pill notebook-pill');
  notebookIndicator.hidden = true;
  notebookIndicator.textContent = '✦ notebook';
  const pieIndicator = el('span', 'prop-pill pie-pill');
  const propHud = el('div', 'prop-hud');
  propHud.append(notebookIndicator, pieIndicator);
  root.appendChild(propHud);

  // Hotspots
  const hotspotLayer = el('div', 'hotspot-layer');
  const hotspotButtons = {};
  for (const id of HOTSPOT_IDS) {
    const h = HOTSPOTS[id];
    const b = el('button', 'hotspot');
    b.type = 'button';
    b.dataset.hotspot = id;
    b.dataset.tip = h.label;
    b.setAttribute('aria-label', h.label);
    b.addEventListener('click', () => {
      if (id === 'notebook') room.triggerMemoryRecall('notebook_clicked');
      // M6: Gus opens his dialogue box; the chat book stays its "History".
      if (h.dialogue && dialogue) dialogue.open({ source: 'hotspot' });
      else panels.open(h.panel, { page: h.page ?? null, source: 'hotspot' });
    });
    b.addEventListener('focus', () => {
      const r = room.getHotspotRects()[id];
      if (r) setPan(panForRect(r, layoutNow(), pan.x, pan.y));
      // Native focus may scroll a hidden-overflow ancestor (scrollIntoView);
      // the camera pan is ours — undo any induced scroll.
      resetScrolls();
    });
    hotspotLayer.appendChild(b);
    hotspotButtons[id] = b;
  }
  root.appendChild(hotspotLayer);

  // Speech bubble
  const bubble = el('button', 'speech-bubble');
  bubble.type = 'button';
  const bubbleText = el('span', 'speech-bubble-text');
  bubble.appendChild(bubbleText);
  bubble.setAttribute('aria-label', 'What Uncle Gus is saying — talk to him');
  bubble.tabIndex = -1; // focusable only while it is on screen
  bubble.setAttribute('aria-hidden', 'true');
  bubble.addEventListener('click', () => {
    if (dialogue) dialogue.open({ source: 'bubble' });
    else panels.open('chat', { page: null, source: 'bubble' });
  });
  const bubbleTail = el('span', 'speech-bubble-tail');
  bubble.appendChild(bubbleTail);
  root.appendChild(bubble);

  // Family line (M6): a small name-tagged caption above whoever is speaking. Decoration
  // only: not a control, and never announced as conversation.
  const familyBubble = el('div', 'family-bubble');
  familyBubble.setAttribute('aria-live', 'off');
  const familyName = el('span', 'family-bubble-name');
  const familyText = el('span', 'family-bubble-text');
  familyBubble.append(familyName, familyText);
  root.appendChild(familyBubble);

  // HUD
  const hud = el('header', 'hud');
  hud.setAttribute('role', 'toolbar');
  hud.setAttribute('aria-label', 'Uncle Gus controls');
  const panelGroup = el('div', 'hud-group hud-panels');
  const panelButtons = {};
  const PANEL_LABELS = { chat: 'Chat', memory: 'Memory', body: 'Body', clock: 'Clock', planning: 'Plan' };
  for (const id of PANEL_IDS) {
    const b = el('button', 'pixel-btn hud-btn hud-panel-btn');
    b.type = 'button';
    b.dataset.panel = id;
    b.textContent = PANEL_LABELS[id];
    b.setAttribute('aria-pressed', 'false');
    b.addEventListener('click', () => panels.open(id, { source: 'hud' }));
    panelGroup.appendChild(b);
    panelButtons[id] = b;
  }
  const statusGroup = el('div', 'hud-group hud-status');
  const moodBadge = el('span', 'hud-badge hud-mood');
  const brainBadge = el('span', 'hud-badge hud-brain');
  const memBadge = el('span', 'hud-badge hud-memory');
  const connBadge = el('button', 'hud-badge hud-conn');
  connBadge.type = 'button';
  connBadge.addEventListener('click', () => actions.wake());
  statusGroup.append(moodBadge, brainBadge, memBadge, connBadge);
  hud.append(panelGroup, statusGroup);
  root.appendChild(hud);

  // Mock strip
  let mockStripEl = null;
  if (actions.mock) {
    mockStripEl = buildMockStrip(root, actions.mock);
  }

  // ---------------------------------------------------------------- room
  const room = createRoomRenderer({
    canvas,
    vhsOverlayEl: vhsOverlay,
    notebookIndicatorEl: notebookIndicator,
    pieStageIndicatorEl: pieIndicator,
    onAssetStatus: applyAssetStatus,
  });
  applyAssetStatus(room.getAssetStatus());

  // ---------------------------------------------------------------- pan + layout
  let pan = { x: 0, y: 0 };
  let layout = computeStageLayout(root.clientWidth, root.clientHeight);
  let lastGusPlacement = null;

  function layoutNow() {
    const w = root.clientWidth;
    const h = root.clientHeight;
    if (w > 0 && h > 0) layout = computeStageLayout(w, h);
    return layout;
  }

  function setPan(nextPan) {
    layout = layoutNow();
    pan = clampPan(nextPan.x, nextPan.y, layout);
    applyLayout();
  }

  function applyLayout() {
    layout = layoutNow();
    canvas.style.width = `${layout.drawnW}px`;
    canvas.style.height = `${layout.drawnH}px`;
    canvas.style.left = `${layout.baseOffsetX + pan.x}px`;
    canvas.style.top = `${layout.baseOffsetY + pan.y}px`;

    const rects = room.getHotspotRects();
    for (const id of HOTSPOT_IDS) {
      const b = hotspotButtons[id];
      const r = rects[id];
      if (!r) { b.style.display = 'none'; continue; }
      const v = roomRectToViewport(r, layout, pan.x, pan.y);
      b.style.display = '';
      b.style.left = `${v.left}px`;
      b.style.top = `${v.top}px`;
      b.style.width = `${v.width}px`;
      b.style.height = `${v.height}px`;
    }
    positionBubble();
    positionFamilyBubble();
  }

  function positionBubble() {
    const anchor = room.getGusHeadAnchor();
    const pt = roomPointToViewport(anchor.x, anchor.y, layout, pan.x, pan.y);
    const bw = Math.min(300, Math.max(180, layout.viewportW * 0.4));
    bubble.style.width = `${bw}px`;
    const half = bw / 2;
    const x = Math.min(Math.max(pt.x, half + 4), layout.viewportW - half - 4);
    bubble.style.left = `${x}px`;
    bubble.style.top = `${Math.max(4, pt.y - 8)}px`;
  }

// Pan follow: keep Gus's placement change (table <-> couch) on screen.
  function panFollowGus() {
    const anchor = room.getGusHeadAnchor();
    const target = panToRoomPoint(anchor.x, anchor.y - 60, layout);
    setPan(target);
  }

  // The room is the app; nothing should ever be scrolled. Browsers still allow
  // programmatic scrolling of overflow:hidden boxes (e.g. focus scrollIntoView).
  function resetScrolls() {
    for (const sc of [doc.documentElement, doc.body, root]) {
      if (!sc) continue;
      if (sc.scrollTop) sc.scrollTop = 0;
      if (sc.scrollLeft) sc.scrollLeft = 0;
    }
    if (win.scrollX !== 0 || win.scrollY !== 0) win.scrollTo(0, 0);
  }
  const onScroll = () => resetScrolls();
  win.addEventListener('scroll', onScroll, { passive: true, capture: true });

  // ---------------------------------------------------------------- drag pan
  let drag = null;
  function onPointerDown(e) {
    if (e.target.closest('button')) return;
    if (layout.maxPanX <= 0 && layout.maxPanY <= 0) return;
    drag = { id: e.pointerId, startX: e.clientX, startY: e.clientY, baseX: pan.x, baseY: pan.y };
    try { root.setPointerCapture(e.pointerId); } catch {}
  }
  function onPointerMove(e) {
    if (!drag || e.pointerId !== drag.id) return;
    const next = clampPan(
      drag.baseX + (e.clientX - drag.startX),
      drag.baseY + (e.clientY - drag.startY),
      layout
    );
    pan = next;
    applyLayout();
  }
  function onPointerUp(e) {
    if (drag && e.pointerId === drag.id) {
      try { root.releasePointerCapture(e.pointerId); } catch {}
    }
    drag = null;
  }
  root.addEventListener('pointerdown', onPointerDown);
  root.addEventListener('pointermove', onPointerMove);
  root.addEventListener('pointerup', onPointerUp);
  root.addEventListener('pointercancel', onPointerUp);

  // ---------------------------------------------------------------- Gus's bubble (M6 §2.3)
  // One utterance, typed once, dismissed after a reading time. The tracker decides
  // whether a polled state carries something new; identical polls change nothing.
  const utterances = createUtteranceTracker();
  let bubbleVisible = false;
  let bubbleTimer = 0; // the ONE dismiss timer
  let typeTimer = 0;
  let typeText = '';

  function stopTyping() {
    if (typeTimer) { win.clearInterval(typeTimer); typeTimer = 0; }
  }

  function hideBubble() {
    stopTyping();
    if (bubbleTimer) { win.clearTimeout(bubbleTimer); bubbleTimer = 0; }
    if (bubbleVisible && doc.activeElement === bubble && hotspotButtons.gus) {
      hotspotButtons.gus.focus({ preventScroll: true }); // never strand keyboard focus
    }
    bubbleVisible = false;
    bubble.classList.remove('is-visible');
    bubble.tabIndex = -1;
    bubble.setAttribute('aria-hidden', 'true');
  }

  function speak(utterance) {
    const full = truncateSpeech(utterance.text);
    if (!full) return;
    stopTyping();
    if (bubbleTimer) win.clearTimeout(bubbleTimer);
    bubbleVisible = true;
    bubble.dataset.utterance = utterance.key;
    bubble.classList.add('is-visible');
    bubble.tabIndex = 0;
    bubble.removeAttribute('aria-hidden');
    bubbleTimer = win.setTimeout(hideBubble, readingDurationMs(full));
    if (prefersReducedMotion()) {
      bubbleText.textContent = full;
      typeText = '';
    } else {
      let shown = 0;
      bubbleText.textContent = '';
      typeText = full;
      typeTimer = win.setInterval(() => {
        shown += 2;
        if (shown >= typeText.length) {
          stopTyping();
          bubbleText.textContent = typeText;
          return;
        }
        bubbleText.textContent = typeText.slice(0, shown);
      }, 24);
    }
    familyTick(); // Gus always wins: drop a family line right away
  }

  /** The conversation is on screen somewhere else (dialogue box or a book). */
  function conversationSurfaceOpen() {
    return Boolean((dialogue && dialogue.isOpen()) || panels.getOpen());
  }

  function updateFromVm(vm, state) {
    if (!vm) return;
    moodBadge.textContent = vm.moodMeta.badgeText;
    brainBadge.textContent = vm.brain.badgeText;
    memBadge.textContent = vm.rollback?.detected ? '◀ rolled back · memory intact' : vm.memory.badgeText;
    memBadge.classList.toggle('is-rollback', Boolean(vm.rollback?.detected));
    const seen = utterances.observe(state, { suppressed: conversationSurfaceOpen(), fallbackText: vm.speech });
    if (seen.speak) speak(seen.utterance);
  }

  // ---------------------------------------------------------------- family lines (M6 §2.2)
  const family = createFamilyScheduler();
  let familyLine = null;

  function familyPaused() {
    const summary = typeof room.getStateSummary === 'function' ? room.getStateSummary() : null;
    return Boolean(
      conversationSurfaceOpen() ||
      doc.hidden ||
      // Loading counts as a pause: nobody chats over the loading screen, and a deferred
      // rewind (rewindPending) must play before the family reacts to it.
      (summary && (summary.isLoading || summary.rewindPending || summary.isRewinding || summary.isNotebookGlowing))
    );
  }

  function movementSnapshot() {
    return typeof room.getMovementSnapshot === 'function' ? room.getMovementSnapshot() : null;
  }

  function positionFamilyBubble() {
    if (!familyLine) return;
    const pt = speakerViewportAnchor(familyLine.speaker, movementSnapshot(), layout, pan.x, pan.y);
    const half = Math.min(110, (layout.viewportW - 16) / 2);
    const x = Math.min(Math.max(pt.x, half + 8), layout.viewportW - half - 8);
    familyBubble.style.left = `${x}px`;
    familyBubble.style.top = `${Math.max(72, pt.y)}px`;
  }

  function familyTick() {
    const snap = movementSnapshot();
    const line = family.tick({
      paused: familyPaused(),
      gusSpeaking: bubbleVisible || store.isSending(),
      available: (id) => Boolean(snap) && isSpeakerAvailable(id, snap, layout, pan.x, pan.y),
    });
    if ((line ? line.id : null) === (familyLine ? familyLine.id : null)) return;
    familyLine = line;
    if (!line) {
      familyBubble.classList.remove('is-visible');
      return;
    }
    familyBubble.dataset.speaker = line.speaker;
    familyBubble.dataset.kind = line.kind;
    familyName.textContent = line.name;
    familyText.textContent = line.text;
    positionFamilyBubble();
    familyBubble.classList.add('is-visible');
  }
  const familyTimer = win.setInterval(familyTick, FAMILY_TICK_MS);
  win.__family = family; // debugging + browser checks (setConfig shortens the intervals)

  function applyConnection(conn, vm) {
    const status = computeHudStatus(vm, conn);
    connBadge.textContent = status.text;
    connBadge.dataset.kind = status.kind;
    connBadge.classList.toggle('is-wake', status.wake);
    connBadge.classList.toggle('is-bad', status.kind === 'getting_up' || status.kind === 'connecting');
    root.classList.toggle('is-dimmed', status.dim);
    if (status.wake) {
      connBadge.title = 'Click to wake Uncle Gus';
    } else {
      connBadge.removeAttribute('title');
      connBadge.classList.remove('is-wake');
    }
  }

  const unsubStore = store.subscribe((ev) => {
    if (ev.type === 'state') {
      room.applyState(ev.state);
      const placement = room.getHotspotRects().gus.placement;
      if (lastGusPlacement !== null && placement !== lastGusPlacement) panFollowGus();
      lastGusPlacement = placement;
      applyLayout();
      updateFromVm(ev.vm, ev.state);
      family.observeState(ev.state);
      applyConnection(store.getConnection(), ev.vm);
      if (mockStripEl && ev.state?.mood) {
        mockStripEl.querySelectorAll('[data-mood]').forEach((b) => {
          b.classList.toggle('is-active-mood', b.dataset.mood === ev.state.mood);
        });
      }
    } else if (ev.type === 'fx') {
      if (ev.name === 'rewind') room.triggerVhsRewind();
      else if (ev.name === 'recall') room.triggerMemoryRecall(ev.reason || 'fx');
    } else if (ev.type === 'connection') {
      applyConnection(ev.connection, store.getViewModel());
    } else if (ev.type === 'sending') {
      if (ev.sending) familyTick(); // the user is talking to Gus: the family hushes
    }
    // 'history' is deliberately not a bubble source: the reply reaches the room once,
    // through state.speech + last_chat_at. Loading history must never replay old lines.
  });

  const unsubPanels = panels.subscribe((_ev, snap) => {
    for (const id of PANEL_IDS) {
      const active = Boolean(snap && snap.panelId === id);
      panelButtons[id].classList.toggle('is-active', active);
      panelButtons[id].setAttribute('aria-pressed', active ? 'true' : 'false');
    }
    if (snap) hideBubble(); // the book has the conversation now; nothing replays on close
    familyTick();
  });

  const unsubDialogue = dialogue
    ? dialogue.subscribe((ev) => {
        if (ev.type === 'open') hideBubble();
        root.classList.toggle('has-dialogue', dialogue.isOpen());
        familyTick();
      })
    : () => {};

  // ---------------------------------------------------------------- resize
  const onResize = () => {
    layoutNow();
    pan = clampPan(pan.x, pan.y, layout);
    applyLayout();
  };
  win.addEventListener('resize', onResize);
  // ---------------------------------------------------------------- live Gus follow
  // Gus walks, lies down and gets up (M4C): poll his live rect every frame so the
  // hotspot and the speech bubble stay glued to him, and pan-follow on placement change.
  let followRaf = null;
  let lastGusKey = '';
  const followGus = () => {
    const g = room.getHotspotRects().gus;
    const key = `${g.x},${g.y},${g.w},${g.h}`;
    if (key !== lastGusKey) {
      lastGusKey = key;
      if (lastGusPlacement !== null && g.placement !== lastGusPlacement) panFollowGus();
      lastGusPlacement = g.placement;
      applyLayout();
    }
    followRaf = win.requestAnimationFrame(followGus);
  };
  if (typeof win.requestAnimationFrame === 'function') followRaf = win.requestAnimationFrame(followGus);
  win.__room = room; // debugging + browser checks (movement snapshot, Ray trip)

  // ---------------------------------------------------------------- init
  const vm0 = store.getViewModel();
  if (vm0) {
    updateFromVm(vm0, store.getState());
    family.observeState(store.getState());
  }
  applyConnection(store.getConnection(), vm0);
  layoutNow();
  panFollowGus();
  applyLayout();

  return {
    destroy() {
      hideBubble();
      win.clearInterval(familyTimer);
      unsubDialogue();
      win.removeEventListener('resize', onResize);
      if (followRaf !== null && typeof win.cancelAnimationFrame === 'function') win.cancelAnimationFrame(followRaf);
      root.removeEventListener('pointerdown', onPointerDown);
      root.removeEventListener('pointermove', onPointerMove);
      root.removeEventListener('pointerup', onPointerUp);
      root.removeEventListener('pointercancel', onPointerUp);
      unsubStore();
      unsubPanels();
      win.removeEventListener('scroll', onScroll, true);
      room.destroy();
      root.classList.remove('scene', 'is-dimmed');
      root.replaceChildren();
    },
  };
}

function buildMockStrip(root, mock) {
  const doc = root.ownerDocument;
  const el = (cls) => {
    const n = doc.createElement('button');
    n.type = 'button';
    n.className = `pixel-btn ${cls}`;
    return n;
  };
  const strip = doc.createElement('div');
  strip.className = 'mock-strip';
  strip.setAttribute('aria-label', 'Offline demo controls');

  mock.moods.forEach((mood, i) => {
    const b = el('mock-mood-btn');
    b.textContent = `${i + 1} ${mood.slice(0, 1)}${mood.slice(1).toLowerCase()}`;
    b.title = `Set mood ${i + 1}: ${mood}`;
    b.dataset.mood = mood;
    b.addEventListener('click', () => mock.setMood(mood));
    strip.appendChild(b);  });
  const auto = el('mock-mood-btn');
  auto.textContent = '0 Auto';
  auto.title = 'Automatic mood (key 0)';
  auto.addEventListener('click', () => mock.setMood('AUTO'));
  strip.appendChild(auto);
  const pie = el('mock-action-btn');
  pie.textContent = 'Eat pie';
  pie.title = 'Cycle stomach fullness (key P)';
  pie.addEventListener('click', () => mock.cycleStomach());
  const recall = el('mock-action-btn');
  recall.textContent = 'Recall memory';
  recall.title = 'Trigger a notebook memory recall (key M)';
  recall.addEventListener('click', () => mock.recallMemory());
  const rew = el('mock-action-btn mock-rewind-btn');
  rew.textContent = '\u25C0\u25C0 Rewind';
  rew.title = 'Simulate a checkpoint rollback (key R)';
  rew.addEventListener('click', () => mock.triggerRollback());
  strip.append(pie, recall, rew);
  root.appendChild(strip);
  return strip;
}

