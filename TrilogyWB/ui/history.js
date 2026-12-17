// The History page (Ctrl+H), like Chrome's: the pages visited, newest first, grouped by day,
// with a search box. Tick pages to delete them, or delete one with its ✕.
'use strict';

const $ = (id) => document.getElementById(id);
const PAGE = 150;
let items = [];
let query = '';
let more = false;
let waiting = false;
const picked = new Set();

function day(secs) {
  const d = new Date(secs * 1000);
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  const date = d.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
  if (d.toDateString() === today.toDateString()) return 'Today - ' + date;
  if (d.toDateString() === yesterday.toDateString()) return 'Yesterday - ' + date;
  return date;
}

function time(secs) {
  return new Date(secs * 1000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

function ask(offset, limit) {
  waiting = true;
  twb.post({ cmd: 'historyQuery', text: query, offset, limit: limit || PAGE });
}

function updateTools() {
  const n = picked.size;
  $('picked').textContent = n + ' selected';
  for (const id of ['picked', 'unpick', 'remove']) $(id).classList.toggle('hidden', n === 0);
  $('clear-data').classList.toggle('hidden', n > 0);
}

function row(v) {
  const r = twb.el('div', 'hv' + (picked.has(v.id) ? ' picked' : ''));
  const box = twb.el('input');
  box.type = 'checkbox';
  box.checked = picked.has(v.id);
  box.title = 'Select';
  box.addEventListener('change', () => {
    if (box.checked) picked.add(v.id); else picked.delete(v.id);
    r.classList.toggle('picked', box.checked);
    updateTools();
  });
  const link = twb.el('a', 'title', v.title || v.url);
  link.href = v.url;
  link.title = (v.title ? v.title + '\n' : '') + v.url;
  link.addEventListener('click', (e) => { e.preventDefault(); twb.post({ cmd: 'open', url: v.url, tab: e.ctrlKey }); });
  link.addEventListener('auxclick', (e) => { if (e.button === 1) { e.preventDefault(); twb.post({ cmd: 'open', url: v.url, tab: true }); } });
  link.addEventListener('pointerover', () => twb.warm(v.url));
  const site = twb.el('button', 'site quiet', twb.host(v.url));
  site.title = 'More from this site';
  site.addEventListener('click', () => { $('filter').value = twb.host(v.url); search(); });
  const x = twb.el('button', 'x quiet', '✕');
  x.title = 'Remove from history';
  x.addEventListener('click', () => removeIds([v.id]));
  r.append(box, twb.el('span', 'time muted', time(v.time)), twb.icon(v.url, 16), link, site, x);
  return r;
}

function render() {
  const box = $('list');
  box.textContent = '';
  let last = null;
  for (const v of items) {
    const when = day(v.time);
    if (when !== last) { box.append(twb.el('h2', '', when)); last = when; }
    box.append(row(v));
  }
  $('more-row').classList.toggle('hidden', !more);
  $('empty').classList.toggle('hidden', items.length > 0 || query !== '');
  $('nothing').classList.toggle('hidden', items.length > 0 || query === '');
  updateTools();
}

function search() {
  query = $('filter').value.trim();
  picked.clear();
  ask(0);
}

function removeIds(ids) {
  if (!ids.length) return;
  for (const id of ids) picked.delete(id);
  twb.post({ cmd: 'removeVisits', ids });
}

twb.onMessage = (msg) => {
  if (msg.kind === 'init') {
    $('private-note').classList.toggle('hidden', !msg.private);
    ask(0);
  } else if (msg.kind === 'visits') {
    if (msg.text !== query) return; // an answer for an older search
    waiting = false;
    items = msg.offset ? items.concat(msg.items) : msg.items;
    more = !!msg.more;
    render();
  } else if (msg.kind === 'historyChanged') {
    // something was deleted or cleared: show the same number of pages again
    ask(0, Math.max(PAGE, items.length));
  }
};

let timer = 0;
$('filter').addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 150); });
$('more').addEventListener('click', () => { if (!waiting) ask(items.length); });
$('remove').addEventListener('click', () => removeIds([...picked]));
$('unpick').addEventListener('click', () => { picked.clear(); render(); });
$('clear-data').addEventListener('click', () => twb.post({ cmd: 'open', url: 'trilogy://settings#clear' }));
