// Shared by TrilogyWB's own pages (start, settings, bookmarks).
// The program answers with window.twbReceive(message); each page sets twb.onMessage.
'use strict';

const twb = {
  post(msg) { window.ipc.postMessage(JSON.stringify(msg)); },
  onMessage: null,
  el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  },
  host(url) {
    try { return new URL(url).hostname.replace(/^www\./, ''); } catch (e) { return ''; }
  },
  isWeb(url) {
    try { return /^https?:$/.test(new URL(url).protocol); } catch (e) { return false; }
  },
  // A site's icon, or its first letter when the site has none.
  icon(url, size) {
    const host = twb.host(url);
    const letter = twb.el('span', 'letter', host[0] || '•');
    letter.style.width = letter.style.height = size + 'px';
    letter.style.fontSize = Math.round(size * 0.45) + 'px';
    if (!twb.isWeb(url)) return letter;
    const img = twb.el('img', 'icon');
    img.width = img.height = size;
    img.alt = '';
    img.referrerPolicy = 'no-referrer';
    img.src = new URL(url).origin + '/favicon.ico';
    img.addEventListener('error', () => img.replaceWith(letter), { once: true });
    return img;
  },
  // Opens the connection to a site early (when the pointer rests on its link), so it loads faster.
  warm(url) {
    let origin;
    try { origin = new URL(url).origin; } catch (e) { return; }
    if (!/^https?:/.test(origin) || twb._warm.has(origin)) return;
    twb._warm.add(origin);
    const l = document.createElement('link');
    l.rel = 'preconnect';
    l.href = origin;
    document.head.append(l);
  },
  _warm: new Set(),
  // The accent colour of each theme, for the colour buttons (the pages themselves use common.css).
  themeColors: {
    aurora: '#a594f9',
    sunset: '#f2994a',
    ocean: '#6ea8fe',
    forest: '#5fcf80',
    candy: '#f28dbd',
    mono: '#c4c7cf',
  },
  swatch(id) {
    return twb.themeColors[id] || twb.themeColors.aurora;
  },
  setTheme(id) {
    if (id) document.documentElement.dataset.theme = id;
  },
  toast(text) {
    let t = document.querySelector('.toast');
    if (!t) { t = twb.el('div', 'toast'); document.body.append(t); }
    t.textContent = text;
    t.classList.add('show');
    clearTimeout(twb._toast);
    twb._toast = setTimeout(() => t.classList.remove('show'), 2600);
  },
};

window.twbReceive = (msg) => {
  if (msg && msg.theme) twb.setTheme(msg.theme);
  if (msg && msg.kind === 'toast') twb.toast(msg.text);
  else if (twb.onMessage) twb.onMessage(msg);
};

// Links on these pages open through the program, so Ctrl or middle click gives a new tab.
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-url]');
  if (!a) return;
  e.preventDefault();
  twb.post({ cmd: 'open', url: a.dataset.url, tab: e.ctrlKey });
});
document.addEventListener('auxclick', (e) => {
  const a = e.target.closest('a[data-url]');
  if (a && e.button === 1) { e.preventDefault(); twb.post({ cmd: 'open', url: a.dataset.url, tab: true }); }
});
document.addEventListener('pointerover', (e) => {
  const a = e.target.closest && e.target.closest('[data-url]');
  if (a) twb.warm(a.dataset.url);
});
window.addEventListener('DOMContentLoaded', () => twb.post({ cmd: 'hello' }));
