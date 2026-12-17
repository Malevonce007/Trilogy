// The start page: a search box, one-press search buttons and shortcut tiles.
'use strict';

let settings = null;
let chosen = ''; // keyword picked with a button while the box was empty
let engines = [];
let themes = [];
const $ = (id) => document.getElementById(id);

function save() {
  twb.post({ cmd: 'saveSettings', settings });
}

function renderQuick() {
  const box = $('quick');
  box.textContent = '';
  for (const s of settings.searches) {
    const b = twb.el('button', s.keyword === (chosen || settings.search_engine) ? 'default' : '');
    b.append(document.createTextNode(s.name));
    b.title = 'Search ' + s.name + '  (or type "' + s.keyword + ' words" in the address bar)';
    b.addEventListener('click', () => {
      const query = $('search').value.trim();
      if (query) {
        twb.post({ cmd: 'search', keyword: s.keyword, query });
      } else {
        chosen = s.keyword;
        $('search').placeholder = 'Search ' + s.name;
        renderQuick();
        $('search').focus();
      }
    });
    box.append(b);
  }
}

// The search engine picker next to the search box (the quick searches and other engines).
function renderEngine() {
  const sel = $('engine');
  sel.textContent = '';
  const all = settings.searches.filter((s) => s.keyword);
  for (const e of engines) if (!all.some((s) => s.keyword === e.keyword)) all.push(e);
  for (const s of all) {
    const o = twb.el('option', '', s.name);
    o.value = s.keyword;
    sel.append(o);
  }
  sel.value = settings.search_engine;
  const current = all.find((s) => s.keyword === settings.search_engine);
  if (!chosen) $('search').placeholder = 'Search with ' + (current ? current.name : 'Google') + ' or type a web address';
}

function renderTiles() {
  const box = $('tiles');
  box.textContent = '';
  settings.tiles.forEach((t, i) => {
    const a = twb.el('a', 'tile');
    a.dataset.url = t.url;
    a.title = t.name + '\n' + t.url;
    a.draggable = document.body.classList.contains('editing');
    const disc = twb.el('div', 'disc');
    disc.append(twb.icon(t.url, 28));
    a.append(disc, twb.el('div', 'name', t.name));
    const x = twb.el('button', 'x', '×');
    x.title = 'Remove ' + t.name;
    x.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      settings.tiles.splice(i, 1);
      save();
      renderTiles();
    });
    a.append(x);
    // While editing, a press on the tile itself doesn't open it, but the remove button still works.
    a.addEventListener('click', (e) => {
      if (document.body.classList.contains('editing') && !e.target.closest('.x')) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    }, true);
    a.addEventListener('dragstart', (e) => e.dataTransfer.setData('text/x-twb-tile', String(i)));
    a.addEventListener('dragover', (e) => e.preventDefault());
    a.addEventListener('drop', (e) => {
      e.preventDefault();
      const from = Number(e.dataTransfer.getData('text/x-twb-tile'));
      if (Number.isInteger(from) && from !== i) {
        const [moved] = settings.tiles.splice(from, 1);
        settings.tiles.splice(i, 0, moved);
        save();
        renderTiles();
      }
    });
    box.append(a);
  });
  const add = twb.el('div', 'tile add');
  add.title = 'Add a shortcut';
  const disc = twb.el('div', 'disc', '+');
  add.append(disc, twb.el('div', 'name', 'Add shortcut'));
  add.addEventListener('click', () => {
    $('tile-name').value = '';
    $('tile-url').value = '';
    $('tile-dialog').showModal();
    $('tile-name').focus();
  });
  const row = $('add-row');
  if (row) { row.textContent = ''; row.append(add); } else box.append(add);
}

function webAddress(text) {
  text = text.trim();
  if (!text || /\s/.test(text)) return '';
  if (!/^https?:\/\//i.test(text)) text = 'https://' + text;
  try {
    const u = new URL(text);
    return (u.hostname.includes('.') || u.hostname === 'localhost') ? u.href : '';
  } catch (e) {
    return '';
  }
}

$('tile-form').addEventListener('submit', (e) => {
  const url = webAddress($('tile-url').value);
  if (!url) {
    e.preventDefault();
    twb.toast('That address doesn\'t look right');
    return;
  }
  const name = $('tile-name').value.trim() || twb.host(url);
  settings.tiles.push({ name, url });
  save();
  renderTiles();
});
$('tile-cancel').addEventListener('click', () => $('tile-dialog').close());

$('edit').addEventListener('click', () => {
  document.body.classList.add('editing');
  $('edit').classList.add('hidden');
  $('done').classList.remove('hidden');
  renderTiles();
});
$('done').addEventListener('click', () => {
  document.body.classList.remove('editing');
  $('done').classList.add('hidden');
  $('edit').classList.remove('hidden');
  renderTiles();
});

$('engine').addEventListener('change', () => {
  settings.search_engine = $('engine').value;
  chosen = '';
  renderEngine();
  renderQuick();
  save();
  $('search').focus();
});

$('search-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const query = $('search').value.trim();
  if (query) twb.post({ cmd: 'search', keyword: chosen, query });
});

function renderThemes() {
  const box = $('themes');
  if (!box) return;
  box.textContent = '';
  if (document.body.classList.contains('tor')) return;
  for (const t of themes) {
    const b = twb.el('button', t.id === settings.theme ? 'on' : '');
    b.style.background = twb.swatch(t.id);
    b.title = t.name + ' colours';
    b.addEventListener('click', () => {
      settings.theme = t.id;
      twb.setTheme(t.id);
      save();
      renderThemes();
    });
    box.append(b);
  }
}

// The note at the top of a private window's start page.
function renderPrivate(on) {
  document.body.classList.toggle('private', !!on);
  $('private-panel').classList.toggle('hidden', !on);
  if (on) $('tagline').textContent = 'Private window';
}

// The Tor panel of a Tor window: how far Tor got, the bridge, a new identity.
function renderTor(tor) {
  const panel = $('tor-panel');
  if (!tor) {
    panel.classList.add('hidden');
    return;
  }
  document.body.classList.add('tor');
  panel.classList.remove('hidden');
  panel.classList.toggle('ready', tor.state === 'ready');
  $('tagline').textContent = 'Private window through the Tor network';
  const state = $('tor-state');
  state.textContent = tor.text || (tor.state === 'ready' ? 'Connected to Tor' : 'Starting Tor…');
  state.className = tor.state === 'ready' ? 'ready' : (tor.state === 'failed' ? 'failed' : '');
  $('tor-meter').style.width = Math.max(0, Math.min(100, tor.pct || 0)) + '%';
  const sel = $('tor-bridge');
  if (!sel.options.length) {
    for (const b of tor.bridges || []) {
      const o = twb.el('option', '', b.name);
      o.value = b.kind;
      sel.append(o);
    }
  }
  sel.value = tor.bridge || '';
}

$('tor-new').addEventListener('click', () => twb.post({ cmd: 'newTorIdentity' }));
$('tor-official').addEventListener('click', () => twb.post({ cmd: 'openTorBrowser' }));
$('tor-bridge').addEventListener('change', () => twb.post({ cmd: 'torBridge', kind: $('tor-bridge').value }));

twb.onMessage = (msg) => {
  if (msg.kind === 'tor') {
    renderTor(msg.tor);
    return;
  }
  if (msg.kind !== 'init') return;
  settings = msg.settings;
  engines = msg.engines || [];
  themes = msg.themes || [];
  renderTor(msg.tor);
  renderPrivate(msg.private);
  renderEngine();
  renderQuick();
  renderTiles();
  renderThemes();
};
