// web/panels/panels.js — PLACEHOLDER (manager). Worker B replaces this file.
// Minimal overlay: shows which panel is open and closes; proves the contract wiring.
export function createPanels({ root, store, panels, actions }) {
  const doc = root.ownerDocument;
  const box = doc.createElement('section');
  box.className = 'panel-placeholder';
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.hidden = true;
  const title = doc.createElement('h2');
  const close = doc.createElement('button');
  close.type = 'button';
  close.textContent = 'Close';
  close.addEventListener('click', () => panels.close());
  box.append(title, close);
  root.appendChild(box);

  const unsub = panels.subscribe((ev, snap) => {
    box.hidden = !snap;
    if (snap) title.textContent = `${snap.panelId}${snap.page ? ` / ${snap.page}` : ''}`;
  });
  void store; void actions;
  return { destroy() { unsub(); root.replaceChildren(); } };
}
