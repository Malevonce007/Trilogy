// Put into every website TrilogyWB opens (top frame only, before the site's own scripts).
// 1. Hides ad boxes: tells the program which class names and ids are on the page, and the
//    program answers with CSS from the filter lists (window.__twbCosmetic).
// 2. On YouTube, removes ads from the video data and skips any ad that still plays.
(() => {
  'use strict';
  if (window.top !== window || window.__twbLoaded) return;
  if (location.origin === 'https://twbapp.localhost' || !/^https?:$/.test(location.protocol)) return;
  Object.defineProperty(window, '__twbLoaded', { value: true });

  const send = (msg) => {
    try { window.ipc.postMessage(JSON.stringify(msg)); } catch (e) { /* not ready */ }
  };

  // --- ad boxes ---------------------------------------------------------------------------
  let style = null;
  const css = [];
  Object.defineProperty(window, '__twbCosmetic', {
    value: (text) => {
      if (typeof text !== 'string' || !text) return;
      css.push(text);
      if (!style || !style.isConnected) {
        style = document.createElement('style');
        style.id = 'twb-hide';
        (document.head || document.documentElement).append(style);
      }
      style.textContent = css.join('\n');
    },
  });

  const seenClasses = new Set();
  const seenIds = new Set();
  let first = true;
  let queued = false;

  function collect(root) {
    const classes = [];
    const ids = [];
    const nodes = root.querySelectorAll ? root.querySelectorAll('[class],[id]') : [];
    const visit = (el) => {
      if (el.id && !seenIds.has(el.id) && el.id.length < 80) { seenIds.add(el.id); ids.push(el.id); }
      if (el.classList) {
        for (const c of el.classList) {
          if (!seenClasses.has(c) && c.length < 80) { seenClasses.add(c); classes.push(c); }
        }
      }
    };
    if (root.nodeType === 1) visit(root);
    for (const el of nodes) visit(el);
    return { classes, ids };
  }

  let pending = [];
  function flush() {
    queued = false;
    const roots = pending.length ? pending : [document.documentElement];
    pending = [];
    const classes = [];
    const ids = [];
    for (const r of roots) {
      const got = collect(r);
      classes.push(...got.classes);
      ids.push(...got.ids);
      if (classes.length > 4000) break;
    }
    if (first || classes.length || ids.length) {
      send({ cmd: 'cosmetic', classes, ids, first });
      first = false;
    }
  }
  function queue(root) {
    if (pending.length < 300) pending.push(root);
    if (!queued) {
      queued = true;
      setTimeout(flush, first ? 0 : 400);
    }
  }

  function start() {
    queue(document.documentElement);
    new MutationObserver((records) => {
      for (const r of records) {
        if (r.type === 'attributes') queue(r.target);
        else for (const n of r.addedNodes) if (n.nodeType === 1) queue(n);
      }
    }).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'id'] });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();

  // --- YouTube ------------------------------------------------------------------------------
  if (!/(^|\.)youtube\.com$/.test(location.hostname)) return;

  const AD_KEYS = ['adPlacements', 'adSlots', 'playerAds', 'adBreakHeartbeatParams'];
  function prune(obj) {
    if (!obj || typeof obj !== 'object') return obj;
    for (const k of AD_KEYS) if (k in obj) delete obj[k];
    if (obj.playerResponse && typeof obj.playerResponse === 'object') prune(obj.playerResponse);
    if (Array.isArray(obj)) for (const item of obj) if (item && item.playerResponse) prune(item.playerResponse);
    return obj;
  }

  const parse = JSON.parse;
  JSON.parse = function (...args) { return prune(parse.apply(this, args)); };
  const json = Response.prototype.json;
  Response.prototype.json = function (...args) { return json.apply(this, args).then(prune); };

  let initial;
  try {
    Object.defineProperty(window, 'ytInitialPlayerResponse', {
      configurable: true,
      get: () => initial,
      set: (v) => { initial = prune(v); },
    });
  } catch (e) { /* the site already set it */ }

  const youtubeCss = [
    'ytd-ad-slot-renderer', 'ytd-in-feed-ad-layout-renderer', 'ytd-promoted-sparkles-web-renderer',
    'ytd-promoted-video-renderer', 'ytd-display-ad-renderer', 'ytd-banner-promo-renderer', '#masthead-ad',
    'ytd-statement-banner-renderer', 'ytd-companion-slot-renderer', '#player-ads', '.ytp-ad-overlay-container',
    '.ytp-ad-image-overlay', 'ytd-rich-item-renderer:has(> #content > ytd-ad-slot-renderer)',
    'ytd-reel-video-renderer:has(ytd-ad-slot-renderer)', 'ytd-merch-shelf-renderer',
    'ytd-enforcement-message-view-model', 'tp-yt-paper-dialog:has(ytd-enforcement-message-view-model)',
  ].join(',\n') + ' { display: none !important; }';
  window.__twbCosmetic(youtubeCss);

  const SKIP = '.ytp-skip-ad-button, .ytp-ad-skip-button, .ytp-ad-skip-button-modern, .ytp-ad-skip-button-slot button';
  let mutedByUs = false;
  setInterval(() => {
    const player = document.querySelector('#movie_player');
    const video = player && player.querySelector('video');
    if (!video) return;
    const ad = player.classList.contains('ad-showing') || player.classList.contains('ad-interrupting');
    if (ad) {
      const skip = document.querySelector(SKIP);
      if (skip) skip.click();
      if (!video.muted) { video.muted = true; mutedByUs = true; }
      if (isFinite(video.duration) && video.duration > 0 && video.currentTime < video.duration - 0.2) {
        video.currentTime = video.duration - 0.1;
      }
      video.playbackRate = 16;
    } else if (mutedByUs) {
      video.muted = false;
      mutedByUs = false;
      if (video.playbackRate === 16) video.playbackRate = 1;
    }
    // "Ad blockers are not allowed" pop-up: close it and keep the video playing.
    const block = document.querySelector('ytd-enforcement-message-view-model');
    if (block) {
      const dialog = block.closest('tp-yt-paper-dialog');
      if (dialog) dialog.remove();
      if (video.paused && !ad) video.play().catch(() => {});
    }
  }, 300);
})();
