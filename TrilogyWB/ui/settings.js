// The settings page.
'use strict';

const $ = (id) => document.getElementById(id);
let settings = null;
let defaults = null;
let saved = null; // the settings as last saved, for saving a new theme straight away
let themes = [];
let torWindow = false; // a Tor or private window: its colour is fixed
let isTor = false;

function markDirty() { $('dirty').textContent = 'Changes not saved yet'; }

let engines = [];

// The quick searches, then the search engines whose keyword isn't taken by one.
function allSearches() {
  const all = settings.searches.filter((s) => s.keyword);
  for (const e of engines) if (!all.some((s) => s.keyword === e.keyword)) all.push(e);
  return all;
}

function renderEngine() {
  const sel = $('engine');
  sel.textContent = '';
  for (const s of allSearches()) {
    const o = twb.el('option', '', s.name);
    o.value = s.keyword;
    sel.append(o);
  }
  sel.value = settings.search_engine;
}

function renderSearches() {
  const box = $('searches');
  box.textContent = '';
  settings.searches.forEach((s, i) => {
    const row = twb.el('div', 'item');
    const name = twb.el('input', 'nm');
    name.type = 'text'; name.value = s.name; name.placeholder = 'Name';
    const kw = twb.el('input', 'kw');
    kw.type = 'text'; kw.value = s.keyword; kw.placeholder = 'Keyword';
    const url = twb.el('input');
    url.type = 'text'; url.value = s.url; url.placeholder = 'https://example.com/search?q={q}'; url.spellcheck = false;
    const del = twb.el('button', 'quiet', 'Remove');
    name.addEventListener('input', () => { s.name = name.value; renderEngine(); markDirty(); });
    kw.addEventListener('input', () => { s.keyword = kw.value.trim(); renderEngine(); markDirty(); });
    url.addEventListener('input', () => { s.url = url.value.trim(); markDirty(); });
    del.addEventListener('click', () => { settings.searches.splice(i, 1); renderSearches(); renderEngine(); markDirty(); });
    row.append(name, kw, url, del);
    box.append(row);
  });
}

function renderAllowed() {
  const box = $('allowed');
  box.textContent = '';
  if (!settings.ads_allowed_on.length) {
    box.append(twb.el('span', 'muted', 'None'));
    return;
  }
  settings.ads_allowed_on.forEach((h, i) => {
    const row = twb.el('div', 'item');
    row.append(twb.el('span', 'grow', h));
    const b = twb.el('button', 'quiet', 'Block ads again');
    b.addEventListener('click', () => { settings.ads_allowed_on.splice(i, 1); renderAllowed(); markDirty(); });
    row.append(b);
    box.append(row);
  });
}

function renderFilters(f) {
  if (!f) return;
  const parts = [f.rules.toLocaleString() + ' rules loaded'];
  if (f.updated) parts.push('lists updated ' + f.updated);
  if (f.status) parts.push(f.status);
  $('filter-status').textContent = parts.join(' · ');
  $('update-filters').disabled = !!f.busy;
}

function renderExtensions(list) {
  const box = $('ext-list');
  box.textContent = '';
  for (const x of list || []) {
    const row = twb.el('div', 'ext');
    row.append(twb.el('span', 'grow', x.name), twb.el('span', 'badge', x.version));
    const b = twb.el('button', 'quiet', 'Remove');
    b.addEventListener('click', () => twb.post({ cmd: 'removeExtension', id: x.id }));
    row.append(b);
    box.append(row);
  }
}

function renderFound(list) {
  const box = $('found');
  box.textContent = '';
  $('scan-list').classList.toggle('hidden', false);
  if (!list.length) {
    box.append(twb.el('p', 'muted', 'No Chrome extensions found on this computer.'));
    $('add-ext').disabled = true;
    return;
  }
  $('add-ext').disabled = false;
  for (const x of list) {
    const label = twb.el('label', 'check');
    const box2 = twb.el('input');
    box2.type = 'checkbox';
    box2.value = x.id;
    label.append(box2, twb.el('span', '', x.name + ' ' + x.version));
    box.append(label);
  }
}

function renderNet() {
  $('safe').checked = !!settings.safe_browsing;
  $('live-sug').checked = settings.live_suggestions !== false;
  $('proxy').value = settings.proxy || '';
}

function renderProfiles(current, all) {
  $('profile-now').textContent = 'This window uses the profile ' + current + '.';
  const box = $('profile-list');
  box.textContent = '';
  for (const name of all || []) {
    const row = twb.el('div', 'item');
    row.append(twb.el('span', 'grow', name + (name === current ? '  (this window)' : '')));
    if (name !== current) {
      const open = twb.el('button', '', 'Open');
      open.addEventListener('click', () => twb.post({ cmd: 'openProfile', name }));
      row.append(open);
      if (name !== 'Default') {
        const remove = twb.el('button', 'quiet', 'Remove');
        remove.addEventListener('click', () => {
          if (confirm('Remove the profile ' + name + '? Its sign-ins, bookmarks and settings on this computer are deleted.')) {
            twb.post({ cmd: 'removeProfile', name });
          }
        });
        row.append(remove);
      }
    }
    box.append(row);
  }
}

function renderRelay(relay) {
  const line = $('relay-status');
  if (!line) return; // no network details are shown any more
  if (!relay || !relay.on) {
    line.classList.add('hidden');
    return;
  }
  line.textContent = 'Unblocking is on: ' + relay.connections + ' connections so far, ' + relay.lookupsFailed + ' lookups and ' + relay.connectsFailed + ' connections failed.';
  line.classList.remove('hidden');
}

// The theme buttons. A theme is saved as soon as it's picked, without the other unsaved changes.
function renderThemes() {
  const box = $('theme-list');
  box.textContent = '';
  for (const t of themes) {
    const b = twb.el('button', t.id === settings.theme ? 'on' : '');
    const dot = twb.el('i');
    dot.style.background = twb.swatch(t.id);
    b.append(dot, document.createTextNode(t.name));
    b.disabled = torWindow;
    b.title = torWindow ? 'This window always uses its own colour' : 'Use ' + t.name.toLowerCase() + ' as the accent colour';
    b.addEventListener('click', () => {
      settings.theme = t.id;
      saved.theme = t.id;
      twb.setTheme(t.id);
      twb.post({ cmd: 'saveSettings', settings: saved });
      renderThemes();
    });
    box.append(b);
  }
}

function fill(msg) {
  settings = msg.settings;
  saved = JSON.parse(JSON.stringify(settings));
  themes = msg.themes || [];
  isTor = !!msg.tor;
  torWindow = isTor || !!msg.private;
  renderThemes();
  $('tor-open').textContent = isTor ? 'New Tor identity' : 'Open a Tor window';
  // a Tor or private window keeps nothing, so it can't be the default browser
  $('default-section').classList.toggle('hidden', torWindow);
  showDefault(msg.defaultBrowser);
  engines = msg.engines || [];
  defaults = msg.defaultSearches;
  $('adblock').checked = settings.adblock;
  $('bar').checked = settings.show_bookmarks_bar;
  $('restore').checked = settings.restore_tabs;
  $('memory').checked = settings.save_memory;
  if (!msg.idm) $('dl-with').querySelector('option[value="idm"]')?.remove();
  $('dl-with').value = settings.download_with === 'idm' && !msg.idm ? 'chrome' : (settings.download_with || 'chrome');
  renderSleep(msg.sleepChoices || []);
  $('ext-on').checked = settings.extensions;
  renderEngine();
  renderSearches();
  renderAllowed();
  renderFilters(msg.filters);
  renderExtensions(msg.extensions);
  renderNet();
  renderRelay(msg.relay);
  renderProfiles(msg.profile || 'Default', msg.profiles || ['Default']);
  $('dns-pending').classList.toggle('hidden', !msg.dnsPending);
  showHistoryCount(msg.history);
  $('about').textContent = 'TrilogyWB ' + msg.version;
  $('data-dir').textContent = 'Your data is kept in ' + msg.dataDir;
  $('dirty').textContent = '';
  if (location.hash) {
    const target = document.querySelector(location.hash);
    if (target) target.scrollIntoView();
  }
}

twb.onMessage = (msg) => {
  if (msg.kind === 'init') fill(msg);
  else if (msg.kind === 'filters') renderFilters(msg.filters);
  else if (msg.kind === 'extensions') {
    renderExtensions(msg.extensions);
    if (msg.restart) $('restart').classList.remove('hidden');
  } else if (msg.kind === 'scan') renderFound(msg.found);
  else if (msg.kind === 'saved') {
    $('dirty').textContent = '';
    if (msg.restart) $('restart').classList.remove('hidden');
    $('dns-pending').classList.toggle('hidden', !msg.dnsPending);
  } else if (msg.kind === 'history') showHistoryCount(0);
  else if (msg.kind === 'cleared') {
    $('clear-data').disabled = false;
    $('clear-result').textContent = msg.ok ? 'Cleared.' : 'Not everything could be cleared.';
    showHistoryCount(msg.history);
  }
  else if (msg.kind === 'defaultBrowser') showDefault(msg);
  else if (msg.kind === 'profiles') renderProfiles(msg.profile, msg.profiles);
  else if (msg.kind === 'dnsTest' && $('dns-test')) {
    $('dns-test').disabled = false;
    $('dns-test-result').textContent = msg.text;
  }
};

function addProfile() {
  const name = $('profile-name').value.trim();
  if (!name) {
    $('profile-name').focus();
    return;
  }
  twb.post({ cmd: 'addProfile', name });
  $('profile-name').value = '';
}
$('profile-add').addEventListener('click', addProfile);
$('profile-name').addEventListener('keydown', (e) => { if (e.key === 'Enter') addProfile(); });
// The Memory Saver timer: 2 minutes keeps only 2 background tabs loaded, longer keeps up to 10.
function sleepNote() {
  const short = settings.tab_sleep_minutes <= 2;
  $('sleep-note').textContent = short
    ? 'Only the 2 background tabs you looked at last keep their page. Uses the least memory.'
    : 'Up to 10 background tabs keep their page. The longer the time, the more memory open tabs use.';
  const on = $('memory').checked;
  $('sleep-row').classList.toggle('off', !on);
  $('sleep-after').disabled = !on;
}
function renderSleep(choices) {
  const sel = $('sleep-after');
  sel.textContent = '';
  for (const [minutes, name] of choices) {
    const o = document.createElement('option');
    o.value = String(minutes);
    o.textContent = name;
    sel.appendChild(o);
  }
  sel.value = String(settings.tab_sleep_minutes);
  sleepNote();
}
$('sleep-after').addEventListener('change', () => { settings.tab_sleep_minutes = Number($('sleep-after').value); sleepNote(); markDirty(); });
$('memory').addEventListener('change', sleepNote);
$('proxy').addEventListener('input', () => { settings.proxy = $('proxy').value.trim(); markDirty(); });
$('engine').addEventListener('change', () => { settings.search_engine = $('engine').value; markDirty(); });
$('dl-with').addEventListener('change', () => { settings.download_with = $('dl-with').value; markDirty(); });
for (const [id, key] of [['adblock', 'adblock'], ['bar', 'show_bookmarks_bar'], ['restore', 'restore_tabs'], ['memory', 'save_memory'], ['ext-on', 'extensions'], ['safe', 'safe_browsing'], ['live-sug', 'live_suggestions']]) {
  $(id).addEventListener('change', () => { settings[key] = $(id).checked; markDirty(); });
}
$('add-search').addEventListener('click', () => {
  settings.searches.push({ name: '', keyword: '', url: 'https://' });
  renderSearches();
  markDirty();
  const inputs = $('searches').querySelectorAll('input.nm');
  inputs[inputs.length - 1].focus();
});
$('reset-search').addEventListener('click', () => {
  settings.searches = JSON.parse(JSON.stringify(defaults || []));
  settings.search_engine = 'g';
  renderSearches();
  renderEngine();
  markDirty();
});
$('save').addEventListener('click', () => {
  if (settings.proxy && !/^((https?|socks[45]):\/\/)?[^\s:\/]+:\d{1,5}\/?$/i.test(settings.proxy)) {
    twb.toast('Type the proxy as an address and port, like socks5://127.0.0.1:1080');
    return;
  }
  settings.searches = settings.searches.filter((s) => s.name.trim() && s.keyword && s.url.includes('{q}'));
  saved = JSON.parse(JSON.stringify(settings));
  twb.post({ cmd: 'saveSettings', settings });
});
$('update-filters').addEventListener('click', () => { $('update-filters').disabled = true; twb.post({ cmd: 'updateFilters' }); });
function showHistoryCount(n) {
  $('history-count').textContent = n ? n + (n === 1 ? ' page' : ' pages') : '';
}

$('clear-data').addEventListener('click', () => {
  const pick = (id) => $(id).checked;
  if (!['clear-history', 'clear-cookies', 'clear-cache', 'clear-passwords', 'clear-autofill'].some(pick)) {
    $('clear-result').textContent = 'Tick what to clear first.';
    return;
  }
  $('clear-data').disabled = true;
  $('clear-result').textContent = 'Clearing…';
  twb.post({
    cmd: 'clearData', range: $('clear-range').value, history: pick('clear-history'), cookies: pick('clear-cookies'),
    cache: pick('clear-cache'), passwords: pick('clear-passwords'), autofill: pick('clear-autofill'),
  });
});
$('import-browsers').addEventListener('click', () => twb.post({ cmd: 'importBrowsers' }));
$('import-file').addEventListener('click', () => twb.post({ cmd: 'importFile' }));
$('open-bookmarks').addEventListener('click', () => twb.post({ cmd: 'open', url: 'trilogy://bookmarks' }));
$('scan').addEventListener('click', () => twb.post({ cmd: 'scanExtensions' }));
$('add-ext').addEventListener('click', () => {
  const ids = [...$('found').querySelectorAll('input:checked')].map((i) => i.value);
  if (ids.length) twb.post({ cmd: 'addExtensions', ids });
});
$('private-open').addEventListener('click', () => twb.post({ cmd: 'openPrivate' }));
$('make-default').addEventListener('click', () => twb.post({ cmd: 'makeDefault' }));
// after picking TrilogyWB in Windows, coming back to this page shows whether it worked
window.addEventListener('focus', () => {
  if (!torWindow && settings) twb.post({ cmd: 'checkDefault' });
});

function showDefault(info) {
  const state = $('default-state');
  const button = $('make-default');
  if (!info) {
    state.textContent = '';
    return;
  }
  if (info.error) state.textContent = 'Windows didn\'t save it: ' + info.error;
  else if (info.isDefault) state.textContent = 'TrilogyWB is your default browser.';
  else if (info.registered) state.textContent = 'Windows knows TrilogyWB now. Pick it as the web browser in Windows Settings.';
  else state.textContent = info.asked ? 'Not picked in Windows yet.' : '';
  button.textContent = info.isDefault ? 'Open Windows default apps' : 'Make TrilogyWB the default browser';
  button.classList.toggle('primary', !info.isDefault);
}
$('tor-open').addEventListener('click', () => twb.post({ cmd: isTor ? 'newTorIdentity' : 'openTor' }));
$('tor-browser').addEventListener('click', () => twb.post({ cmd: 'openTorBrowser' }));
$('restart').addEventListener('click', () => twb.post({ cmd: 'restart' }));
$('dns-restart').addEventListener('click', () => twb.post({ cmd: 'restart' }));
