//! The suggestions under the address bar while typing (see `trilogywb::suggest`). They show in
//! a small page of their own, laid over the top of the tab just under the address box, made the
//! first time it's needed.

use std::sync::Arc;
use std::sync::atomic::{AtomicU32, Ordering};

use serde_json::json;
use wry::http::Request;
use wry::{MemoryUsageLevel, WebView, WebViewBuilder, WebViewBuilderExtWindows, WebViewExtWindows};

use trilogywb::config::QuickSearch;
use trilogywb::suggest::{self, Item};
use trilogywb::urlbar::{self, internal_url, resolve, search_url};

use super::{App, SCHEME, UserEvent, base_color, net, rect, serve_internal, win};

/// The height of a row, and the list's padding and border (see `ui/suggest.css`).
const ROW: f64 = 32.0;
const EDGES: f64 = 10.0;
/// How many search engine answers are kept, so typing back and forth asks again less often.
const CACHE: usize = 64;

#[derive(Default)]
pub(super) struct SuggestBox {
    view: Option<WebView>,
    /// The page in `view` has loaded and can show rows.
    ready: bool,
    /// Suggestions are wanted (the address box is being typed in).
    open: bool,
    /// `view` is showing.
    shown: bool,
    /// The number of the latest typing, so late answers are dropped.
    seq: u32,
    latest: Arc<AtomicU32>,
    /// What was typed, and the address box's text (with a site name finished for it).
    typed: String,
    full: String,
    /// Where the rows go: left, top and width, in the window.
    at: (f64, f64, f64),
    /// The engine the search rows search with: its name and address.
    engine: (String, String),
    sites: Vec<Item>,
    remote: Vec<String>,
    items: Vec<Item>,
    /// The row marked with the arrow keys, or -1.
    sel: i32,
    /// Search engine answers by the address asked.
    cache: Vec<(String, Vec<String>)>,
}

impl App {
    /// Something was typed in the address box.
    pub(super) fn on_suggest(&mut self, text: String, full: String, seq: u32, at: (f64, f64, f64)) {
        let typed = text.trim().to_string();
        if typed.is_empty() || typed.chars().count() > suggest::MAX_QUERY || self.fullscreen {
            self.hide_suggestions();
            return;
        }
        let searches = self.settings.all_searches();
        let default = searches
            .iter()
            .find(|s| s.keyword.eq_ignore_ascii_case(&self.settings.search_engine))
            .or_else(|| searches.first())
            .cloned()
            .unwrap_or_else(|| QuickSearch { name: "Google".into(), keyword: "g".into(), url: "https://www.google.com/search?q={q}".into() });
        // `yt music` gets YouTube's suggestions for "music", like the address bar searches YouTube
        let (engine, query) = match typed.split_once(char::is_whitespace) {
            Some((first, rest)) if !rest.trim().is_empty() => {
                match searches.iter().find(|s| !s.keyword.is_empty() && s.keyword.eq_ignore_ascii_case(first)) {
                    Some(s) => (s.clone(), rest.trim().to_string()),
                    None => (default, typed.clone()),
                }
            }
            _ => (default, typed.clone()),
        };
        let sites = suggest::local(&typed, &self.history.top(300), &self.bookmarks.items, &self.settings.tiles);
        let s = &mut self.suggest;
        s.open = true;
        s.seq = seq;
        s.latest.store(seq, Ordering::Relaxed);
        s.full = if full.trim().is_empty() { typed.clone() } else { full.trim().to_string() };
        s.typed = typed;
        s.at = at;
        s.sel = -1;
        s.engine = (engine.name.clone(), engine.url.clone());
        s.sites = sites;
        let url = suggest::endpoint(&engine.keyword, &query);
        if let Some((_, list)) = s.cache.iter().find(|(u, _)| *u == url) {
            let list = list.clone();
            self.show_suggestions(list);
            return;
        }
        // until the engine answers, keep its earlier suggestions that still fit
        let q = query.to_lowercase();
        let earlier: Vec<String> = s.remote.iter().filter(|r| r.to_lowercase().starts_with(&q)).cloned().collect();
        self.show_suggestions(earlier);
        let Some(route) = self.suggest_route() else { return };
        let (proxy, latest) = (self.proxy.clone(), self.suggest.latest.clone());
        let _ = std::thread::Builder::new().stack_size(256 * 1024).spawn(move || {
            if latest.load(Ordering::Relaxed) != seq {
                return; // typed on already
            }
            let answer = net::fetch_text(&url, route.as_deref());
            let ok = answer.is_ok();
            let list = answer.map(|body| suggest::parse(&String::from_utf8_lossy(&body))).unwrap_or_default();
            let _ = proxy.send_event(UserEvent::Suggestions { seq, url, list, ok });
        });
    }

    /// How the search engine is asked: `None` not at all (a private or Tor window, live
    /// suggestions turned off, or a SOCKS proxy, which Windows' internet library can't use);
    /// otherwise through the user's proxy or TrilogyWB's relay (so its secure DNS is used), or
    /// directly.
    fn suggest_route(&self) -> Option<Option<String>> {
        if self.private || !self.settings.live_suggestions {
            return None;
        }
        match self.settings.proxy_address() {
            Some(p) => {
                let (scheme, at) = p.split_once("://")?;
                matches!(scheme, "http" | "https").then(|| Some(format!("http={at} https={at}")))
            }
            None => Some(self.relay.as_ref().map(|r| format!("http=127.0.0.1:{0} https=127.0.0.1:{0}", r.port))),
        }
    }

    /// The search engine answered.
    pub(super) fn on_suggestions(&mut self, seq: u32, url: String, list: Vec<String>, ok: bool) {
        let s = &mut self.suggest;
        if ok && !s.cache.iter().any(|(u, _)| *u == url) {
            if s.cache.len() >= CACHE {
                s.cache.remove(0);
            }
            s.cache.push((url, list.clone()));
        }
        if s.open && s.seq == seq && ok {
            self.show_suggestions(list);
        }
    }

    fn show_suggestions(&mut self, remote: Vec<String>) {
        let theme = self.theme();
        let icons = !self.private;
        let (_, window_height) = self.window_size();
        let s = &mut self.suggest;
        let looks = urlbar::looks_like_address(&s.full);
        s.items = suggest::merge(&s.full, looks, &s.engine.0, &s.sites, &remote);
        s.remote = remote;
        if s.sel >= s.items.len() as i32 {
            s.sel = -1;
        }
        if s.items.is_empty() {
            self.hide_suggestions();
            return;
        }
        let rows = json!({ "seq": s.seq, "items": s.items, "sel": s.sel });
        let _ = self.ui.evaluate_script(&format!("window.twbSuggestions && twbSuggestions({rows});"));
        self.make_suggest_view();
        let s = &mut self.suggest;
        let Some(view) = &s.view else { return };
        let (x, y, w) = s.at;
        let height = (s.items.len() as f64 * ROW + EDGES).min((window_height - y).max(ROW));
        let _ = view.set_bounds(rect(x, y, w.max(240.0), height));
        if !s.ready {
            return; // shown when its page has loaded
        }
        let show = json!({ "items": s.items, "sel": s.sel, "theme": theme, "icons": icons, "typed": s.typed });
        let _ = view.evaluate_script(&format!("twbShow({show});"));
        if !s.shown {
            let _ = view.set_visible(true);
            s.shown = true;
        }
        win::raise(view);
    }

    fn make_suggest_view(&mut self) {
        if self.suggest.view.is_some() {
            return;
        }
        let p = self.proxy.clone();
        let built = WebViewBuilder::new()
            .with_environment(self.ui.environment())
            .with_custom_protocol(SCHEME.into(), serve_internal)
            .with_https_scheme(true)
            .with_url(internal_url("suggest"))
            .with_bounds(rect(0.0, 0.0, 1.0, 1.0))
            .with_visible(false)
            .with_background_color(base_color(&self.theme()))
            .with_autoplay(false)
            .with_devtools(false)
            .with_hotkeys_zoom(false)
            .with_default_context_menus(false)
            .with_incognito(self.private)
            .with_ipc_handler(move |req: Request<String>| {
                let source = req.uri().to_string();
                let _ = p.send_event(UserEvent::Ui { source, body: req.into_body() });
            })
            .build_as_child(&self.window);
        if let Ok(view) = built {
            let _ = view.set_memory_usage_level(MemoryUsageLevel::Low);
            win::clip_siblings(&view);
            self.suggest.view = Some(view);
            self.suggest.ready = false;
        }
    }

    /// The suggestions page has loaded.
    pub(super) fn on_suggest_ready(&mut self) {
        self.suggest.ready = true;
        if self.suggest.open {
            let remote = self.suggest.remote.clone();
            self.show_suggestions(remote);
        }
    }

    /// The arrow keys marked a row (-1: none).
    pub(super) fn on_suggest_select(&mut self, index: i32) {
        let s = &mut self.suggest;
        s.sel = index.clamp(-1, s.items.len() as i32 - 1);
        if let (Some(view), true) = (&s.view, s.ready) {
            let _ = view.evaluate_script(&format!("twbSelect({});", s.sel));
        }
    }

    /// A row was clicked, or Enter pressed on a marked row: the first row does what Enter
    /// does with the text typed, a site row opens the site, a search row searches.
    pub(super) fn on_suggest_pick(&mut self, index: usize) {
        let item = self.suggest.items.get(index).cloned();
        let engine_url = self.suggest.engine.1.clone();
        self.hide_suggestions();
        let Some(item) = item else { return };
        let url = if index == 0 || item.kind == "site" {
            resolve(&item.text, &self.settings.all_searches(), &self.settings.search_engine)
        } else {
            Some(search_url(&engine_url, &item.text))
        };
        if let Some(url) = url {
            self.go(&url, false);
        }
    }

    /// Closes the suggestions box's page to free its memory; it is made again when needed.
    pub(super) fn drop_suggestions(&mut self) {
        self.hide_suggestions();
        self.suggest.view = None;
        self.suggest.ready = false;
    }

    pub(super) fn hide_suggestions(&mut self) {
        let s = &mut self.suggest;
        let was_open = s.open;
        s.open = false;
        s.items.clear();
        s.sel = -1;
        s.latest.store(0, Ordering::Relaxed);
        if s.shown {
            if let Some(view) = &s.view {
                let _ = view.set_visible(false);
            }
            s.shown = false;
        }
        if was_open {
            let _ = self.ui.evaluate_script("window.twbSuggestDone && twbSuggestDone();");
        }
    }
}
