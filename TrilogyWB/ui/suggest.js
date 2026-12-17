// The suggestions shown under the address bar while typing. The program sends the rows with
// twbShow(); a click on a row goes back as a message. Arrow keys are handled in the toolbar,
// which tells this page which row to mark with twbSelect().
'use strict';

const list = document.getElementById('list');
const post = (msg) => window.ipc.postMessage(JSON.stringify(msg));
let rows = [];

const SEARCH = '<svg viewBox="0 0 24 24" width="16" height="16"><circle cx="10.5" cy="10.5" r="6" fill="none" stroke="currentColor" stroke-width="2"/><path d="M15 15l5 5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function icon(item, icons) {
  const box = el('span', 'ic');
  if (item.kind !== 'site') {
    box.innerHTML = SEARCH; // fixed markup, no page text
    return box;
  }
  let host = '';
  try { host = new URL(/^[a-z]+:\/\//i.test(item.text) ? item.text : 'https://' + item.text).hostname; } catch (e) { /* not an address */ }
  const letter = el('span', 'letter', host.replace(/^www\./, '')[0] || '•');
  if (!icons || !host) {
    box.append(letter);
    return box;
  }
  const img = el('img');
  img.alt = '';
  img.referrerPolicy = 'no-referrer';
  img.src = 'https://' + host + '/favicon.ico';
  img.addEventListener('error', () => img.replaceWith(letter), { once: true });
  box.append(img);
  return box;
}

// The title, with the part that was typed in normal weight and the rest bold, like Chrome.
function title(text, typed) {
  const span = el('span', 'title');
  const t = (typed || '').trim().toLowerCase();
  if (t && text.toLowerCase().startsWith(t) && text.length > t.length) {
    span.append(document.createTextNode(text.slice(0, t.length)), el('b', '', text.slice(t.length)));
  } else {
    span.textContent = text;
  }
  return span;
}

function mark(index) {
  rows.forEach((r, i) => r.classList.toggle('sel', i === index));
}

window.twbShow = (s) => {
  if (s.theme && document.documentElement.dataset.theme !== s.theme) document.documentElement.dataset.theme = s.theme;
  list.textContent = '';
  rows = (s.items || []).map((item, i) => {
    const row = el('div', 'row ' + (item.kind === 'site' ? 'site' : 'search'));
    row.setAttribute('role', 'option');
    row.append(icon(item, !!s.icons), title(item.title, item.kind === 'search' ? s.typed : ''), el('span', 'detail', item.detail || ''));
    row.addEventListener('pointerdown', (e) => { e.preventDefault(); post({ cmd: 'suggestPick', index: i }); });
    row.addEventListener('pointerenter', () => mark(i));
    list.append(row);
    return row;
  });
  mark(typeof s.sel === 'number' ? s.sel : -1);
};

window.twbSelect = (index) => mark(index);

document.addEventListener('contextmenu', (e) => e.preventDefault());
post({ cmd: 'suggestReady' });
