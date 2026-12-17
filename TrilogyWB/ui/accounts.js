// The Google accounts page (the profile button): sign in, switch and add Google accounts on
// Google's own pages, and switch between profiles.
'use strict';

const $ = (id) => document.getElementById(id);

// Only Google's own sign-in pages; the password is typed there, never here.
const GOOGLE = {
  signin: 'https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fwww.google.com%2F',
  switch: 'https://accounts.google.com/AccountChooser?continue=https%3A%2F%2Fwww.google.com%2F',
  add: 'https://accounts.google.com/AddSession?continue=https%3A%2F%2Fwww.google.com%2F',
  manage: 'https://myaccount.google.com/',
};

function renderProfiles(current, all) {
  $('here-title').textContent = 'In this window (profile ' + current + ')';
  const box = $('profile-list');
  box.textContent = '';
  for (const name of all || []) {
    const row = twb.el('div', 'item');
    const label = twb.el('span', 'grow', name);
    if (name === current) label.append(twb.el('span', 'muted', '  this window'));
    row.append(label);
    if (name !== current) {
      const open = twb.el('button', '', 'Switch');
      open.title = 'Open ' + name + ' in its own window';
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

twb.onMessage = (msg) => {
  if (msg.kind === 'init') {
    const keeps = !msg.private;
    $('private-note').classList.toggle('hidden', keeps);
    $('profiles-part').classList.toggle('hidden', !keeps);
    if (!keeps) $('here-title').textContent = 'In this window';
    else renderProfiles(msg.profile || 'Default', msg.profiles || ['Default']);
  } else if (msg.kind === 'profiles') {
    renderProfiles(msg.profile, msg.profiles);
  }
};

for (const b of document.querySelectorAll('[data-google]')) {
  b.addEventListener('click', () => twb.post({ cmd: 'open', url: GOOGLE[b.dataset.google], tab: false }));
}
function addProfile() {
  const name = $('profile-name').value.trim();
  if (!name) { $('profile-name').focus(); return; }
  twb.post({ cmd: 'addProfile', name });
  $('profile-name').value = '';
}
$('profile-add').addEventListener('click', addProfile);
$('profile-name').addEventListener('keydown', (e) => { if (e.key === 'Enter') addProfile(); });
