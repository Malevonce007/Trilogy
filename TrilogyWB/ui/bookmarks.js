// All bookmarks, grouped by folder.
'use strict';

const $ = (id) => document.getElementById(id);
let items = [];

function render() {
  const words = $('filter').value.trim().toLowerCase();
  const shown = items.filter((b) => !words || (b.title + ' ' + b.url + ' ' + b.folder).toLowerCase().includes(words));
  const box = $('list');
  box.textContent = '';
  $('empty').classList.toggle('hidden', items.length > 0);
  const folders = new Map();
  for (const b of shown) {
    const f = b.folder || 'Other bookmarks';
    if (!folders.has(f)) folders.set(f, []);
    folders.get(f).push(b);
  }
  for (const [name, list] of folders) {
    const sec = twb.el('section', 'folder');
    sec.append(twb.el('h2', '', name + ' (' + list.length + ')'));
    for (const b of list) {
      const row = twb.el('div', 'bm');
      row.append(twb.icon(b.url, 16));
      const a = twb.el('a', '', b.title || b.url);
      a.href = '#';
      a.dataset.url = b.url;
      a.title = b.url;
      row.append(a, twb.el('span', 'u', twb.host(b.url)));
      const del = twb.el('button', 'quiet', 'Remove');
      del.addEventListener('click', () => twb.post({ cmd: 'removeBookmark', url: b.url }));
      row.append(del);
      sec.append(row);
    }
    box.append(sec);
  }
}

twb.onMessage = (msg) => {
  if (msg.kind === 'init' || msg.kind === 'bookmarks') {
    items = msg.bookmarks;
    render();
  }
};
$('filter').addEventListener('input', render);
$('import-browsers').addEventListener('click', () => twb.post({ cmd: 'importBrowsers' }));
$('import-file').addEventListener('click', () => twb.post({ cmd: 'importFile' }));
