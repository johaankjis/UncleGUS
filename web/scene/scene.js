// web/scene/scene.js — PLACEHOLDER (manager). Worker A replaces this file.
// Minimal room: full-viewport canvas + one plain button per hotspot, wired to the contract.
import { createRoomRenderer } from '../room.js';
import { HOTSPOTS } from '../app/contract.js';

export function createScene({ root, store, panels, actions }) {
  const doc = root.ownerDocument;
  const canvas = doc.createElement('canvas');
  canvas.width = 1376;
  canvas.height = 768;
  canvas.className = 'scene-canvas';
  canvas.setAttribute('aria-label', 'Uncle Gus Thanksgiving room');
  root.appendChild(canvas);

  const room = createRoomRenderer({ canvas });
  const unsub = store.subscribe((ev) => {
    if (ev.type === 'state') room.applyState(ev.state);
    if (ev.type === 'fx' && ev.name === 'rewind') room.triggerVhsRewind();
    if (ev.type === 'fx' && ev.name === 'recall') room.triggerMemoryRecall(ev.reason || 'fx');
  });

  const nav = doc.createElement('nav');
  nav.className = 'scene-placeholder-nav';
  for (const [id, h] of Object.entries(HOTSPOTS)) {
    const b = doc.createElement('button');
    b.type = 'button';
    b.dataset.hotspot = id;
    b.textContent = h.label;
    b.addEventListener('click', () => panels.open(h.panel, { page: h.page ?? null, source: 'hotspot' }));
    nav.appendChild(b);
  }
  root.appendChild(nav);
  void actions;

  return {
    destroy() {
      unsub();
      room.destroy();
      root.replaceChildren();
    },
  };
}
