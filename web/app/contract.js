// web/app/contract.js — M4B shared interface contract (FROZEN, owned by the manager).
//
// The room (Worker A, web/scene/**) and the book overlays (Worker B, web/panels/**)
// never import each other. They talk only through the two objects defined here,
// which web/main.js creates and hands to both:
//
//   panels : PanelController  — which book overlay is open (one at a time)
//   store  : AppStore         — live state, chat history, connection, effects
//   actions: AppActions       — sendChat, wake, mock controls (built in main.js)
//
// Do not change names or semantics in this file without the manager. Adding a new
// optional field is allowed only through the manager.

export const CONTRACT_VERSION = 'm4b-2';

/** Book overlays. Exactly one may be open at a time. */
export const PANEL_IDS = Object.freeze(['chat', 'memory', 'body', 'clock', 'planning']);

/** Pages of the 'body' book (Worker B decides the remaining page ids of other books). */
export const BODY_PAGES = Object.freeze(['stomach', 'temper', 'heartbeat']);

/** Room objects -> the overlay they open. Worker A places the hotspots; Worker B renders the panels. */
export const HOTSPOTS = Object.freeze({
  // M6: `dialogue: true` -> clicking Gus opens the RPG dialogue box (DialogueController);
  // `panel` stays the book that holds the full conversation history (its "History" link).
  gus: Object.freeze({ panel: 'chat', dialogue: true, label: 'Talk to Uncle Gus' }),
  notebook: Object.freeze({ panel: 'memory', label: "Gus's notebook (memory)" }),
  pie: Object.freeze({ panel: 'body', page: 'stomach', label: 'Pumpkin pie (stomach / disk)' }),
  fireplace: Object.freeze({ panel: 'body', page: 'temper', label: 'Fireplace (temper / CPU)' }),
  clock: Object.freeze({ panel: 'clock', label: 'Wall clock (uptime / sleep)' }),
  table: Object.freeze({ panel: 'planning', label: 'Dining table (Thanksgiving plan)' }),
});

/**
 * Layering (also exposed as CSS custom properties in web/styles/base.css):
 *   --z-scene 0 (room canvas) < --z-hotspot 10 < --z-hud 20 < --z-bubble 30 < --z-dialogue 50 (M6)
 *   < --z-book 100 (overlay + backdrop) < --z-vhs 200 (pointer-events: none) < --z-toast 300
 */
export const Z = Object.freeze({ scene: 0, hotspot: 10, hud: 20, bubble: 30, dialogue: 50, book: 100, vhs: 200, toast: 300 });

function isPanelId(id) {
  return PANEL_IDS.includes(id);
}

/**
 * PanelController: the single source of truth for which overlay is open.
 *
 *   open(panelId, { page?, source? })   -> boolean (false for an unknown id)
 *       source: 'hotspot' | 'hud' | 'keyboard' | 'panel' | 'mock' | string
 *       Opening the already-open panel with a different page emits 'page'.
 *   close()                              -> closes whatever is open (no-op if none)
 *   toggle(panelId, opts)                -> open, or close if that panel is open
 *   setPage(page)                        -> change page of the open panel ('page' event)
 *   getOpen()                            -> { panelId, page, source } | null
 *   subscribe(fn)                        -> unsubscribe(); fn(event, snapshot)
 *       event: { type: 'open' | 'close' | 'page', panelId, page, source, previous }
 */
export function createPanelController() {
  let current = null;
  const listeners = new Set();

  function emit(event) {
    const snap = current ? { ...current } : null;
    for (const fn of [...listeners]) {
      try { fn(event, snap); } catch (err) { console.error('[panels] listener failed', err); }
    }
  }

  function open(panelId, { page = null, source = 'unknown' } = {}) {
    if (!isPanelId(panelId)) return false;
    const resolvedPage = page ?? (panelId === 'body' ? BODY_PAGES[0] : null);
    if (current && current.panelId === panelId) {
      if (resolvedPage !== null && resolvedPage !== current.page) {
        const previous = { ...current };
        current = { panelId, page: resolvedPage, source };
        emit({ type: 'page', panelId, page: resolvedPage, source, previous });
      }
      return true;
    }
    const previous = current ? { ...current } : null;
    current = { panelId, page: resolvedPage, source };
    emit({ type: 'open', panelId, page: resolvedPage, source, previous });
    return true;
  }

  function close() {
    if (!current) return;
    const previous = { ...current };
    current = null;
    emit({ type: 'close', panelId: previous.panelId, page: previous.page, source: previous.source, previous });
  }

  function toggle(panelId, opts = {}) {
    if (current && current.panelId === panelId && (opts.page == null || opts.page === current.page)) {
      close();
      return false;
    }
    return open(panelId, opts);
  }

  function setPage(page) {
    if (!current || page == null || page === current.page) return;
    const previous = { ...current };
    current = { ...current, page };
    emit({ type: 'page', panelId: current.panelId, page, source: current.source, previous });
  }

  return {
    open,
    close,
    toggle,
    setPage,
    getOpen: () => (current ? { ...current } : null),
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
  };
}

/**
 * DialogueController (M6): is Gus's RPG dialogue box open? It is not a book: the room
 * stays visible and usable behind it. main.js keeps it exclusive with the books
 * (opening one closes the other).
 *
 *   open({ source? })           -> true; emits 'open' (no-op when already open)
 *       source: 'hotspot' | 'bubble' | 'hud' | 'keyboard' | string
 *   close({ restoreFocus? })    -> emits 'close' (no-op when closed). restoreFocus (default
 *       true) tells the dialogue view whether to send focus back to where it was.
 *   toggle(opts), isOpen(), getState() -> { open, source }
 *   subscribe(fn)               -> unsubscribe(); fn({ type: 'open' | 'close', source, restoreFocus })
 */
export function createDialogueController() {
  let open = false;
  let source = null;
  const listeners = new Set();

  function emit(event) {
    for (const fn of [...listeners]) {
      try { fn(event); } catch (err) { console.error('[dialogue] listener failed', err); }
    }
  }

  function openDialogue({ source: src = 'unknown' } = {}) {
    if (open) return true;
    open = true;
    source = src;
    emit({ type: 'open', source, restoreFocus: false });
    return true;
  }

  function closeDialogue({ restoreFocus = true } = {}) {
    if (!open) return;
    const previous = source;
    open = false;
    source = null;
    emit({ type: 'close', source: previous, restoreFocus: Boolean(restoreFocus) });
  }

  return {
    open: openDialogue,
    close: closeDialogue,
    toggle(opts = {}) {
      if (open) { closeDialogue(); return false; }
      return openDialogue(opts);
    },
    isOpen: () => open,
    getState: () => ({ open, source }),
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
  };
}

/**
 * AppStore: read-only view of the app for the scene and the panels (main.js writes it).
 *
 *   getState()       -> last raw GET /api/state object, or null before the first poll
 *   getViewModel()   -> mapStateToViewModel(getState()) (web/state_view.js), or null
 *   getHistory()     -> normalized chat messages (normalizeChatMessage shape) plus
 *                       { pending: true } on an optimistic user message
 *   getConnection()  -> { state, label, pollMode, isMock }
 *       state: 'connecting' | 'live' | 'recovered' | 'getting_up' (failing or > 4 s: dim the room,
 *              show "Gus is getting up...")  — from web/scheduler.js evaluateRequestOutcome
 *       pollMode: 'active' | 'idle_slow' | 'idle_stopped' | 'drowsy_paused' | 'hidden' | 'backoff' | null
 *              (drowsy_paused / idle_stopped: show a "click to wake" affordance -> actions.wake())
 *   isSending()      -> boolean (a chat request is in flight)
 *   subscribe(fn)    -> unsubscribe(); fn(event)
 *       { type: 'state', state, vm }              new state (every poll / chat reply)
 *       { type: 'history', messages }             history replaced or a message added/removed
 *       { type: 'connection', connection }
 *       { type: 'sending', sending }
 *       { type: 'fx', name: 'rewind' | 'recall', reason }
 *             explicit effects requested by mock controls; the room ALSO detects
 *             rewind/recall from state edges itself (web/room.js), keep doing that.
 */
export function createAppStore({ mapViewModel = null } = {}) {
  let state = null;
  let vm = null;
  let history = [];
  let connection = { state: 'connecting', label: 'Connecting to Sprite...', pollMode: null, isMock: false };
  let sending = false;
  const listeners = new Set();

  function emit(event) {
    for (const fn of [...listeners]) {
      try { fn(event); } catch (err) { console.error('[store] listener failed', err); }
    }
  }

  return {
    getState: () => state,
    getViewModel: () => vm,
    getHistory: () => history.slice(),
    getConnection: () => ({ ...connection }),
    isSending: () => sending,
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    // ---- writers: web/main.js only ----
    _setState(next) {
      if (!next || typeof next !== 'object') return;
      state = next;
      vm = typeof mapViewModel === 'function' ? mapViewModel(next) : null;
      emit({ type: 'state', state, vm });
    },
    _setHistory(messages) {
      history = Array.isArray(messages) ? messages.slice() : [];
      emit({ type: 'history', messages: history.slice() });
    },
    _setConnection(next) {
      const changed = Object.keys(next).some((k) => next[k] !== connection[k]);
      connection = { ...connection, ...next };
      if (changed) emit({ type: 'connection', connection: { ...connection } });
    },
    _setSending(next) {
      if (sending === Boolean(next)) return;
      sending = Boolean(next);
      emit({ type: 'sending', sending });
    },
    _fx(name, reason = null) {
      emit({ type: 'fx', name, reason });
    },
  };
}

/**
 * AppActions (built by web/main.js; documented here so both workers code against it):
 *
 *   sendChat(text) -> Promise<{ ok: true, reply } | { ok: false, error, text }>
 *       Validates (1..2000 chars), adds an optimistic user message, posts /api/chat,
 *       adds Gus's reply, applies reply.state. On failure the optimistic message is
 *       removed and { ok:false, error, text } returns the text so the panel can restore it.
 *   wake()            -> user asked to wake a DROWSY Gus (polls immediately)
 *   recordInput()     -> any user interaction (idle timer); main.js already listens globally
 *   plan (M3B, m4b-2) -> the Thanksgiving planning actions; every call polls state after:
 *       addGuest({name, email?, dish?}) -> { ok:true, plan } | { ok:false, error }
 *           422 validation / 409 full table / 503 degraded come back as { ok:false, error }.
 *       assignDish(guestId, dish)        -> { ok:true, plan } | { ok:false, error }
 *       removeGuest(guestId)             -> { ok:true, plan } | { ok:false, error }
 *       sendInvites()                    -> { ok:true, delivery, results } | { ok:false, error }
 *           results: [{guest_id, name, status: sent|already_done|needs_human|failed|
 *           skipped|unavailable, at?, detail?}] -- already_done means the durable
 *           ledger remembers the original send: never a second mail, even after a
 *           rollback. `plan` is the /api/state.plan view: guests with masked emails
 *           and an `invite` chip ({status: done|started|failed, at} | null).
 *   mock              -> null in live mode; in ?mock=1:
 *       { moods: MOODS, setMood(mood|'AUTO'), cycleStomach(), recallMemory(), triggerRollback() }
 *       Each call updates the mock and polls immediately; recallMemory/triggerRollback also
 *       emit store fx events. Keyboard shortcuts 0-6 / P / M / R are handled in main.js.
 *       triggerRollback() keeps the mock plan and invite ledger (they live in
 *       "external memory"), so a second sendInvites() returns already_done.
 */
export const ACTIONS_DOC = 'see comment above';

/** Scene factory signature (Worker A, web/scene/scene.js):
 *    export function createScene({ root, store, panels, actions, dialogue }) -> { destroy() }
 *  Dialogue factory signature (M6, web/dialogue/dialogue.js):
 *    export function createDialogue({ root, store, panels, actions, dialogue }) -> { destroy() }
 *  Panels factory signature (Worker B, web/panels/panels.js):
 *    export function createPanels({ root, store, panels, actions }) -> { destroy() }
 */
