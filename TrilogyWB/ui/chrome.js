// The tab strip, toolbar and bookmarks bar at the top of the window.
// The program sends the state with twbRender(state); clicks go back as messages.
'use strict';

const $ = (id) => document.getElementById(id);
const post = (msg) => window.ipc.postMessage(JSON.stringify(msg));

let state = { tabs: [], active: null, url: '', hosts: [] };
let editing = false; // the address box holds what someone is typing
let lastTabs = '';
let lastBar = '';

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function siteIcon(url, size) {
  let host = '';
  try { host = new URL(url).hostname; } catch (e) { /* not a web address */ }
  const letter = el('span', 'letter', (host.replace(/^www\./, '')[0] || '•'));
  letter.style.width = letter.style.height = size + 'px';
  letter.style.fontSize = Math.round(size * 0.6) + 'px';
  if (!host || !/^https?:$/.test(new URL(url).protocol)) return letter;
  const img = el('img', 'icon');
  img.width = img.height = size;
  img.alt = '';
  img.referrerPolicy = 'no-referrer';
  img.src = 'https://' + host + '/favicon.ico';
  img.addEventListener('error', () => img.replaceWith(letter), { once: true });
  return img;
}

const SPEAKER = '<svg viewBox="0 0 24 24" width="14" height="14"><path d="M4 9h4l5-4v14l-5-4H4z" fill="currentColor"/><path d="M16 8.5a5 5 0 0 1 0 7M18.5 6a8.5 8.5 0 0 1 0 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
const MUTED = '<svg viewBox="0 0 24 24" width="14" height="14"><path d="M4 9h4l5-4v14l-5-4H4z" fill="currentColor"/><path d="M16 9l5 6M21 9l-5 6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
const CLOSE = '<svg viewBox="0 0 24 24" width="14" height="14"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';

function renderTabs() {
  const key = JSON.stringify([state.tabs, state.active]);
  if (key === lastTabs) return;
  lastTabs = key;
  const box = $('tabs');
  box.textContent = '';
  const width = box.parentElement.clientWidth - 46;
  const narrow = state.tabs.length > 0 && width / state.tabs.length < 110;
  for (const t of state.tabs) {
    const tab = el('div', 'tab' + (t.id === state.active ? ' active' : '') + (narrow ? ' narrow' : '') + (t.asleep ? ' asleep' : ''));
    tab.title = (t.title || t.url) + (t.asleep ? '\nAsleep to save memory. Click to wake it.' : '');
    tab.draggable = true;
    tab.dataset.id = t.id;
    if (t.loading) {
      tab.append(el('span', 'spin'));
    } else if (t.favicon) {
      const img = el('img', 'fav');
      img.alt = '';
      img.src = t.favicon;
      img.addEventListener('error', () => img.replaceWith(siteIcon(t.url, 16)), { once: true });
      tab.append(img);
    } else {
      tab.append(siteIcon(t.url, 16));
    }
    tab.append(el('span', 'title', t.title || t.displayUrl || 'New tab'));
    if (t.audio || t.muted) {
      const a = el('span', 'audio');
      a.innerHTML = t.muted ? MUTED : SPEAKER; // fixed markup, no page text
      a.title = t.muted ? 'Unmute this tab' : 'Mute this tab';
      a.addEventListener('mousedown', (e) => e.stopPropagation());
      a.addEventListener('click', (e) => { e.stopPropagation(); post({ cmd: 'mute', id: t.id }); });
      tab.append(a);
    }
    const close = el('button', 'close');
    close.innerHTML = CLOSE;
    close.title = 'Close tab (Ctrl+W)';
    close.addEventListener('mousedown', (e) => e.stopPropagation());
    close.addEventListener('click', (e) => { e.stopPropagation(); post({ cmd: 'close', id: t.id }); });
    tab.append(close);
    tab.addEventListener('mousedown', (e) => {
      if (e.button === 0) post({ cmd: 'select', id: t.id });
    });
    tab.addEventListener('auxclick', (e) => {
      if (e.button === 1) post({ cmd: 'close', id: t.id });
    });
    tab.addEventListener('dragstart', (e) => {
      tab.classList.add('dragging');
      e.dataTransfer.setData('text/x-twb-tab', String(t.id));
      e.dataTransfer.effectAllowed = 'move';
    });
    tab.addEventListener('dragend', () => tab.classList.remove('dragging'));
    tab.addEventListener('dragover', (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; });
    tab.addEventListener('drop', (e) => {
      e.preventDefault();
      const id = Number(e.dataTransfer.getData('text/x-twb-tab'));
      const to = state.tabs.findIndex((x) => x.id === t.id);
      if (id && id !== t.id && to >= 0) post({ cmd: 'move', id, to });
    });
    box.append(tab);
  }
}

function renderBar() {
  const bar = $('bar');
  const key = JSON.stringify([state.showBar, state.bar]);
  if (key === lastBar) return;
  lastBar = key;
  const show = !!(state.showBar && state.bar && (state.bar.links.length || state.bar.folders.length));
  bar.classList.toggle('show', show);
  document.body.classList.toggle('nobar', !show);
  bar.textContent = '';
  if (!show) return;
  for (const b of state.bar.links) {
    const btn = el('button');
    btn.title = b.title + '\n' + b.url;
    btn.append(siteIcon(b.url, 16), el('span', '', b.title || b.url));
    btn.dataset.url = b.url;
    btn.addEventListener('click', (e) => post({ cmd: 'open', url: b.url, tab: e.ctrlKey }));
    btn.addEventListener('auxclick', (e) => { if (e.button === 1) post({ cmd: 'open', url: b.url, tab: true }); });
    bar.append(btn);
  }
  for (const f of state.bar.folders) {
    const btn = el('button');
    btn.title = 'Open the ' + f + ' folder';
    btn.innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16"><path d="M3 6h7l2 2h9v11H3z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>';
    btn.append(el('span', '', f));
    btn.addEventListener('click', () => post({ cmd: 'openBookmarks' }));
    bar.append(btn);
  }
}

window.twbRender = (s) => {
  state = s;
  renderTabs();
  renderBar();
  $('back').disabled = !s.canBack;
  $('forward').disabled = !s.canForward;
  const reload = $('reload');
  reload.title = s.loading ? 'Stop loading' : 'Reload (F5)';
  $('reload-icon').setAttribute('d', s.loading ? 'M6 6l12 12M18 6L6 18' : 'M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7');
  const input = $('address');
  if (!editing || document.activeElement !== input) {
    editing = false;
    input.value = s.url || '';
  }
  const shield = $('shield');
  shield.hidden = s.shield === 'none';
  shield.className = s.shield === 'on' ? 'on' : (s.shield === 'allowed' ? 'allowed' : '');
  shield.title = s.shield === 'allowed'
    ? 'Ads are allowed on this site. Click to block them again.'
    : (s.shield === 'off' ? 'The ad blocker is off (Settings).' : 'Ads and trackers blocked on this page. Click to allow ads on this site.');
  $('count').textContent = s.shield === 'allowed' ? 'off' : String(s.blocked || 0);
  const star = $('star');
  star.hidden = !s.canBookmark;
  star.classList.toggle('on', !!s.bookmarked);
  star.title = s.bookmarked ? 'Remove this bookmark (Ctrl+D)' : 'Bookmark this page (Ctrl+D)';
  if (s.theme && document.documentElement.dataset.theme !== s.theme) document.documentElement.dataset.theme = s.theme;
  const tor = s.tor || null;
  document.body.classList.toggle('tor', !!tor);
  document.body.classList.toggle('private', !!s.private);
  $('private').title = s.private
    ? 'This is a private window: nothing is kept when it closes. Click for another private window.'
    : 'Open a private window (Ctrl+Shift+N): nothing kept, trackers blocked';
  const torButton = $('tor');
  if (tor) {
    const ready = tor.state === 'ready';
    $('tor-text').textContent = ready ? 'Tor' : 'Tor ' + (tor.pct || 0) + '%';
    torButton.title = (ready ? 'Connected through Tor. ' : 'Tor: ' + (tor.text || 'connecting') + '. ') + 'Click for a new identity (new circuits, everything here is forgotten).';
  } else {
    $('tor-text').textContent = 'Tor';
    torButton.title = 'Open a Tor window: private, through the Tor network';
  }
  const profile = s.profile || 'Default';
  $('profile-letter').textContent = profile.charAt(0).toUpperCase();
  $('profile').title = 'Profile: ' + profile + '. Sign in, switch or add a Google account.';
};

// The downloads button: shown once something was downloaded; a ring fills while files download.
window.twbDownloads = (d) => {
  const btn = $('downloads');
  btn.hidden = !d.any;
  btn.classList.toggle('active', d.active > 0);
  const ring = $('dl-ring');
  const pct = d.active > 0 ? (d.pct === null || d.pct === undefined ? 25 : d.pct) : 0;
  ring.setAttribute('stroke-dasharray', (pct * 0.63).toFixed(1) + ' 63');
  btn.title = d.active > 0
    ? 'Downloading ' + d.active + (d.active === 1 ? ' file' : ' files') + (d.pct !== null && d.pct !== undefined ? ', ' + d.pct + '%' : '') + ' (Ctrl+J)'
    : 'Downloads (Ctrl+J)';
};

window.twbFocusAddress = () => {
  const input = $('address');
  input.focus();
  input.select();
};

// --- address box -------------------------------------------------------------------------

const input = $('address');
input.addEventListener('focus', () => setTimeout(() => input.select(), 0));
input.addEventListener('keydown', (e) => {
  if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && sugItems.length) {
    // move through the suggestions; the address box shows the marked one
    e.preventDefault();
    const n = sugItems.length;
    if (e.key === 'ArrowDown') sugSel = sugSel + 1 >= n ? -1 : sugSel + 1;
    else sugSel = sugSel <= -1 ? n - 1 : sugSel - 1;
    const it = sugItems[sugSel];
    input.value = it ? (it.kind === 'site' && it.detail ? it.detail : it.text) : sugFull;
    post({ cmd: 'suggestSelect', index: sugSel });
    return;
  }
  if (e.key === 'Escape') {
    hideSuggestions();
    editing = false;
    input.value = state.url || '';
    input.blur();
    post({ cmd: 'select', id: state.active });
  }
});
input.addEventListener('input', (e) => {
  editing = true;
  const typed = input.value;
  askSuggestions(typed, () => input.value);
  if (e.inputType && e.inputType.startsWith('delete')) return;
  // finish the name of a site visited before: "you" -> "youtube.com"
  if (!typed || /\s/.test(typed) || input.selectionStart !== typed.length) return;
  const lower = typed.toLowerCase().replace(/^https?:\/\//, '').replace(/^www\./, '');
  if (!lower) return;
  const hit = (state.hosts || []).find((h) => h.startsWith(lower) && h !== lower);
  if (hit) {
    input.value = typed + hit.slice(lower.length);
    input.setSelectionRange(typed.length, input.value.length);
    warm('https://' + hit);
  }
});
input.addEventListener('blur', () => {
  // a click on a suggestion takes the focus too; its message arrives before this one
  setTimeout(() => { if (document.activeElement !== input) hideSuggestions(); }, 150);
});

// --- suggestions under the address box ------------------------------------------------------
// The program finds them (sites from history, bookmarks and shortcuts, and the search engine's
// suggestions) and shows them in a small page under this box; the arrow keys move through them
// here.
let sugSeq = 0;
let sugTimer = 0;
let sugItems = [];
let sugSel = -1;
let sugFull = '';

function askSuggestions(typed, full) {
  clearTimeout(sugTimer);
  sugItems = [];
  sugSel = -1;
  const seq = ++sugSeq;
  if (!typed.trim()) {
    post({ cmd: 'suggestHide' });
    return;
  }
  sugTimer = setTimeout(() => {
    if (seq !== sugSeq) return;
    sugFull = full();
    const r = $('addr').getBoundingClientRect();
    post({ cmd: 'suggest', text: typed, full: sugFull, seq, x: Math.round(r.left), y: Math.round(r.bottom + 2), w: Math.round(r.width) });
  }, 80);
}

function hideSuggestions() {
  clearTimeout(sugTimer);
  sugSeq++;
  sugItems = [];
  sugSel = -1;
  post({ cmd: 'suggestHide' });
}

window.twbSuggestions = (s) => {
  if (s.seq !== sugSeq || document.activeElement !== input) return;
  sugItems = s.items || [];
  sugSel = typeof s.sel === 'number' ? s.sel : -1;
};
window.twbSuggestDone = () => {
  sugItems = [];
  sugSel = -1;
};

// Opens the connection to a site early, while its name is being typed or the pointer rests on a
// bookmark, so the page starts loading sooner.
const warmed = new Set();
function warm(url) {
  let origin;
  try { origin = new URL(url).origin; } catch (e) { return; }
  if (!/^https?:/.test(origin) || warmed.has(origin)) return;
  warmed.add(origin);
  const l = document.createElement('link');
  l.rel = 'preconnect';
  l.href = origin;
  document.head.append(l);
}
document.addEventListener('pointerover', (e) => {
  const a = e.target.closest && e.target.closest('[data-url]');
  if (a) warm(a.dataset.url);
});
$('addr-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  const pick = sugSel >= 0 && sugItems[sugSel] ? sugSel : -1;
  clearTimeout(sugTimer);
  sugSeq++;
  sugItems = [];
  sugSel = -1;
  editing = false;
  input.blur();
  post(pick >= 0 ? { cmd: 'suggestPick', index: pick } : { cmd: 'navigate', text });
});

// --- buttons -------------------------------------------------------------------------------

$('newtab').addEventListener('click', () => post({ cmd: 'newTab' }));
$('strip').addEventListener('dblclick', (e) => { if (e.target.id === 'strip' || e.target.id === 'tabs') post({ cmd: 'newTab' }); });
$('back').addEventListener('click', () => post({ cmd: 'back' }));
$('forward').addEventListener('click', () => post({ cmd: 'forward' }));
$('reload').addEventListener('click', () => post({ cmd: state.loading ? 'stop' : 'reload' }));
$('home').addEventListener('click', () => post({ cmd: 'home' }));
$('shield').addEventListener('click', () => post({ cmd: 'toggleAds' }));
$('star').addEventListener('click', () => post({ cmd: 'toggleBookmark' }));
$('bookmarks').addEventListener('click', () => post({ cmd: 'openBookmarks' }));
$('history').addEventListener('click', () => post({ cmd: 'openHistory' }));
$('downloads').addEventListener('click', () => post({ cmd: 'openDownloads' }));
$('menu').addEventListener('click', () => post({ cmd: 'openSettings' }));
$('profile').addEventListener('click', () => post({ cmd: 'openProfiles' }));
$('tor').addEventListener('click', () => post({ cmd: 'openTor' }));
$('private').addEventListener('click', () => post({ cmd: 'openPrivate' }));
window.addEventListener('resize', () => { lastTabs = ''; renderTabs(); });
document.addEventListener('contextmenu', (e) => { if (e.target !== input) e.preventDefault(); });

post({ cmd: 'ready' });
