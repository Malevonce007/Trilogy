// The Downloads page (Ctrl+J): every download, newest first, with its progress and buttons.
'use strict';

const $ = (id) => document.getElementById(id);
let items = [];

function size(n) {
  if (!n) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return (i === 0 || n >= 100 ? Math.round(n) : Math.round(n * 10) / 10) + ' ' + units[i];
}

function day(secs) {
  if (!secs) return 'Earlier';
  const d = new Date(secs * 1000);
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return 'Today';
  if (d.toDateString() === yesterday.toDateString()) return 'Yesterday';
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
}

function status(d) {
  if (d.state === 'in_progress') {
    const got = d.total ? size(d.received) + ' of ' + size(d.total) : size(d.received);
    return d.paused ? 'Paused, ' + got : got;
  }
  if (d.state === 'done') return size(d.total || d.received);
  if (d.state === 'cancelled') return 'Cancelled';
  return d.error || 'Failed';
}

function button(text, action, d, cls) {
  const b = twb.el('button', cls || 'quiet', text);
  b.addEventListener('click', () => twb.post({ cmd: 'downloadAction', id: d.id, action }));
  return b;
}

function row(d) {
  const r = twb.el('div', 'dl ' + d.state + (d.paused ? ' paused' : ''));
  const text = twb.el('div', 'grow');
  const name = twb.el(d.state === 'done' ? 'a' : 'span', 'name', d.name);
  if (d.state === 'done') {
    name.href = '#';
    name.title = 'Open ' + d.name;
    name.addEventListener('click', (e) => { e.preventDefault(); twb.post({ cmd: 'downloadAction', id: d.id, action: 'open' }); });
  }
  text.append(name, twb.el('div', 'from', twb.host(d.url) || d.url));
  if (d.state === 'in_progress') {
    const bar = twb.el('div', 'bar');
    const fill = twb.el('div', 'fill' + (d.total ? '' : ' unknown'));
    if (d.total) fill.style.width = Math.min(100, Math.round(d.received * 100 / d.total)) + '%';
    bar.append(fill);
    text.append(bar);
  }
  text.append(twb.el('div', 'st muted', status(d)));
  r.append(text);
  const acts = twb.el('div', 'acts');
  if (d.state === 'in_progress') {
    acts.append(d.paused ? button('Resume', 'resume', d, '') : button('Pause', 'pause', d), button('Cancel', 'cancel', d));
  } else {
    if (d.state === 'done') acts.append(button('Show in folder', 'show', d));
    if (d.state === 'failed' || d.state === 'cancelled') acts.append(button('Retry', 'retry', d, ''));
    const x = button('✕', 'remove', d);
    x.title = 'Remove from list (the file stays)';
    acts.append(x);
  }
  r.append(acts);
  return r;
}

function render() {
  const words = $('filter').value.trim().toLowerCase();
  const shown = items.filter((d) => !words || (d.name + ' ' + d.url).toLowerCase().includes(words));
  const box = $('list');
  box.textContent = '';
  $('empty').classList.toggle('hidden', items.length > 0);
  $('clear').classList.toggle('hidden', !items.some((d) => d.state !== 'in_progress'));
  let last = null;
  for (const d of shown) {
    const when = day(d.started);
    if (when !== last) { box.append(twb.el('h2', '', when)); last = when; }
    box.append(row(d));
  }
}

twb.onMessage = (msg) => {
  if (msg.kind === 'init' || msg.kind === 'downloads') {
    items = msg.downloads || [];
    if (msg.kind === 'init') $('private-note').classList.toggle('hidden', !msg.private);
    render();
  }
};
$('filter').addEventListener('input', render);
$('open-folder').addEventListener('click', () => twb.post({ cmd: 'openDownloadsFolder' }));
$('clear').addEventListener('click', () => twb.post({ cmd: 'clearDownloads' }));
