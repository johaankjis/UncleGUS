// web/panels/pixel.js — tiny DOM helpers + pixel-art SVG icons for the book
// overlays (Worker B). No frameworks, no build step; icons are made of
// <rect> pixels on a crisp grid so they stay sharp at any size.

/**
 * Create an element: el('div', { className: 'x', textContent: 'y' }, ...children)
 * Attributes with a '.'-prefixed key list are ignored; use the plain helpers.
 */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value == null || value === false) continue;
    if (key === 'className') node.className = String(value);
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else if (key === 'style') Object.assign(node.style, value);
    else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) node.setAttribute(key, '');
    else node.setAttribute(key, String(value));
  }
  append(node, children);
  return node;
}

/** Append a mixed list of nodes/strings/arrays/nulls (flattened, nulls skipped). */
export function append(parent, children) {
  const flat = (Array.isArray(children) ? children : [children]).flat(9);
  for (const child of flat) {
    if (child == null || child === false) continue;
    parent.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
}

/** Replace children, like el() but reusing an existing node. */
export function fill(parent, ...children) {
  parent.replaceChildren();
  append(parent, children);
  return parent;
}

/** setText but skip DOM churn when the text did not change. */
export function setText(node, text) {
  const value = text == null ? '' : String(text);
  if (node.textContent !== value) node.textContent = value;
}

/** Cache-guarded list fill (like the old ui.js fillList): skip identical payloads. */
export function fillListCached(listEl, lines, { emptyText = '', key = null } = {}) {
  const cacheKey = key ?? JSON.stringify(lines);
  if (listEl.dataset.key === cacheKey) return false;
  listEl.dataset.key = cacheKey;
  listEl.replaceChildren();
  const items = lines.length ? lines : (emptyText ? [emptyText] : []);
  for (const text of items) {
    const li = document.createElement('li');
    li.textContent = text; // never innerHTML: lesson text may come from the LLM
    if (!lines.length) li.className = 'list-empty';
    listEl.appendChild(li);
  }
  return true;
}

/**
 * Pixel icons as <svg><rect>…</svg> grids, shape-rendering=crispEdges.
 * 5x5 grids so they scale in 4px multiples of --px.
 */
const ICON_RECTS = {
  close: [[0, 0], [4, 0], [1, 1], [3, 1], [2, 2], [1, 3], [3, 3], [0, 4], [4, 4]],
  arrowLeft: [[2, 0], [1, 1], [0, 2], [1, 3], [2, 4], [2, 1], [2, 2], [2, 3]],
  arrowRight: [[2, 0], [3, 1], [4, 2], [3, 3], [2, 4], [2, 1], [2, 2], [2, 3]],
};

export function pixelIcon(name, { size = 16, color = 'currentColor' } = {}) {
  const rects = ICON_RECTS[name] || ICON_RECTS.close;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 5 5');
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('shape-rendering', 'crispEdges');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.style.setProperty('display', 'block');
  for (const [x, y] of rects) {
    const r = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    r.setAttribute('x', String(x));
    r.setAttribute('y', String(y));
    r.setAttribute('width', '1');
    r.setAttribute('height', '1');
    r.setAttribute('fill', color === 'currentColor' ? 'currentColor' : color);
    svg.appendChild(r);
  }
  return svg;
}

/**
 * Gold corner studs for the leather cover: four 8px squares pinned to the
 * book corners. Pixel-art "bound" look.
 */
export function addCornerStuds(book) {
  for (const pos of ['tl', 'tr', 'bl', 'br']) {
    book.appendChild(el('span', { className: `book-stud stud-${pos}`, 'aria-hidden': 'true' }));
  }
}