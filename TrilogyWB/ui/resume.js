// Put into every website in normal windows (top frame only, before the site's own scripts).
// Remembers how far a video got and how far down the page was, and goes back there after a
// refresh, after a sleeping tab wakes up, and after TrilogyWB is opened again. Private and Tor
// windows don't get this script, so they keep nothing.
(() => {
  'use strict';
  if (window.top !== window || window.__twbResume) return;
  if (location.origin === 'https://twbapp.localhost' || !/^https?:$/.test(location.protocol)) return;
  Object.defineProperty(window, '__twbResume', { value: true });

  const STORE = '__twb_resume';
  const MAX = 60; // places kept per site
  const KEEP = 30 * 864e5; // forgotten after 30 days
  const MIN_LEN = 60; // shorter videos just start over
  const END = 15; // this close to the end counts as watched
  const TRY_FOR = 20000; // how long to wait for the video after a page opens

  let store;
  try {
    store = window.localStorage;
  } catch (e) {
    return;
  }
  const read = () => {
    try {
      const m = JSON.parse(store.getItem(STORE));
      return m && typeof m === 'object' && !Array.isArray(m) ? m : {};
    } catch (e) {
      return {};
    }
  };
  const write = (m) => {
    const now = Date.now();
    const keys = Object.keys(m)
      .filter((k) => m[k] && typeof m[k].at === 'number' && now - m[k].at < KEEP)
      .sort((a, b) => m[b].at - m[a].at)
      .slice(0, MAX);
    const out = {};
    for (const k of keys) out[k] = m[k];
    try {
      if (keys.length) store.setItem(STORE, JSON.stringify(out));
      else store.removeItem(STORE);
    } catch (e) {
      /* storage full or blocked */
    }
  };
  // change one place: `f` gets a copy and returns the new value, or null to forget it
  const update = (k, f) => {
    const m = read();
    const v = f(m[k] ? { ...m[k] } : {});
    if (v) m[k] = { ...v, at: Date.now() };
    else delete m[k];
    write(m);
  };

  // one key per video on YouTube (its address changes in other ways), else the address
  const keyOf = (href) => {
    let u;
    try {
      u = new URL(href);
    } catch (e) {
      return href;
    }
    if (/(^|\.)youtube\.com$/.test(u.hostname)) {
      const v = u.pathname === '/watch' ? u.searchParams.get('v') : (u.pathname.match(/^\/(?:live|embed)\/([\w-]+)/) || [])[1];
      if (v) return 'yt:' + v;
    }
    u.hash = '';
    return u.href;
  };
  // the address asks for a start time itself
  const hasStart = () => /[?&#](t|start|time_continue)=/.test(location.href);

  const adShowing = () => !!document.querySelector('.ad-showing, .ad-interrupting');
  // the biggest video on the page that is long enough to be worth remembering
  const mainVideo = () => {
    let best = null;
    let area = 0;
    for (const v of document.querySelectorAll('video')) {
      if (!isFinite(v.duration) || v.duration < MIN_LEN) continue;
      const r = v.getBoundingClientRect();
      const a = Math.max(r.width * r.height, 1);
      if (a > area) {
        best = v;
        area = a;
      }
    }
    return best;
  };
  const seek = (v, t) => {
    const player = document.getElementById('movie_player');
    if (player && typeof player.seekTo === 'function') {
      try {
        player.seekTo(t, true);
        return;
      } catch (e) {
        /* fall back to the video itself */
      }
    }
    v.currentTime = t;
  };

  // --- video ------------------------------------------------------------------------------
  let key = keyOf(location.href);
  let since = Date.now();
  let resumed = false; // done going back for this video
  let tries = 0;
  let oldSrc = null; // after YouTube moves to another video, the old one plays a moment longer
  let lastSaved = -1;

  const saveVideo = (v, force) => {
    const t = v.currentTime;
    if (t >= v.duration - END) {
      if (lastSaved !== -2) {
        update(key, (e) => {
          delete e.t;
          delete e.d;
          return e.y ? e : null;
        });
      }
      lastSaved = -2;
      return;
    }
    if (t < 5 || (!force && Math.abs(t - lastSaved) < 2)) return;
    lastSaved = t;
    update(key, (e) => ({ ...e, t: Math.floor(t), d: Math.round(v.duration) }));
  };

  const tick = () => {
    const k = keyOf(location.href);
    if (k !== key) {
      const v = mainVideo();
      oldSrc = v ? v.currentSrc : null;
      key = k;
      since = Date.now();
      resumed = false;
      tries = 0;
      lastSaved = -1;
    }
    const v = mainVideo();
    if (!v || adShowing()) return;
    if (oldSrc !== null) {
      if (v.currentSrc === oldSrc && Date.now() - since < 10000) return;
      oldSrc = null;
    }
    if (!resumed) {
      const saved = read()[key];
      if (!saved || typeof saved.t !== 'number' || hasStart() || Date.now() - since > TRY_FOR) {
        resumed = true;
      } else if (Math.abs(v.duration - saved.d) <= 3) {
        if (v.currentTime < saved.t - 3 && tries < 3) {
          tries++;
          seek(v, saved.t);
          return; // look again on the next tick, the player may jump back
        }
        resumed = true;
      } else {
        return; // not this video yet
      }
    }
    saveVideo(v, false);
  };
  setInterval(tick, 1000);

  // --- how far down the page ----------------------------------------------------------------
  const saveScroll = () => {
    const y = Math.round(window.scrollY || 0);
    update(key, (e) => {
      if (y > 100) e.y = y;
      else delete e.y;
      return typeof e.t === 'number' || e.y ? e : null;
    });
  };
  let scrollTimer = 0;
  let scrollStarted = false;
  addEventListener(
    'scroll',
    () => {
      if (!scrollStarted) return;
      clearTimeout(scrollTimer);
      scrollTimer = setTimeout(saveScroll, 600);
    },
    { passive: true },
  );

  const flush = () => {
    if (scrollStarted) {
      clearTimeout(scrollTimer);
      saveScroll();
    }
    const v = mainVideo();
    if (v && !adShowing() && resumed && oldSrc === null) saveVideo(v, true);
  };
  addEventListener('pagehide', flush);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flush();
  });

  // Go back down the page after a refresh, Back or Forward, and when a tab that was put to sleep
  // or kept from last time opens again (TrilogyWB sets __twbRestoreUrl for those).
  const shouldRestore = () => {
    let type = '';
    try {
      type = (performance.getEntriesByType('navigation')[0] || {}).type || '';
    } catch (e) {
      /* old engine */
    }
    if (type === 'reload' || type === 'back_forward') return true;
    const wanted = window.__twbRestoreUrl;
    if (typeof wanted !== 'string' || keyOf(wanted) !== keyOf(location.href)) return false;
    try {
      if (sessionStorage.getItem('__twb_restored')) return false;
      sessionStorage.setItem('__twb_restored', '1');
    } catch (e) {
      /* no session storage */
    }
    return true;
  };

  const restoreScroll = () => {
    const saved = read()[key];
    const y = saved && saved.y;
    if (!y || !shouldRestore()) {
      scrollStarted = true;
      return;
    }
    let stopped = false;
    const stop = () => {
      stopped = true;
    };
    for (const ev of ['wheel', 'keydown', 'mousedown', 'touchstart']) {
      addEventListener(ev, stop, { once: true, passive: true, capture: true });
    }
    const started = Date.now();
    const step = () => {
      if (stopped || keyOf(location.href) !== key || Date.now() - started > 6000) {
        scrollStarted = true;
        return;
      }
      if (Math.abs((window.scrollY || 0) - y) > 50) window.scrollTo(0, y);
      if (Math.abs((window.scrollY || 0) - y) <= 50 && Date.now() - started > 1500) {
        scrollStarted = true;
        return;
      }
      setTimeout(step, 250);
    };
    setTimeout(step, 300);
  };
  if (document.readyState === 'complete') restoreScroll();
  else addEventListener('load', restoreScroll, { once: true });
})();
