//! The window: one web view at the top for the tab strip and toolbar, and one web view per
//! open tab below it. Everything that happens arrives as a `UserEvent` on the event loop.

mod crash;
mod default_browser;
mod fast;
mod net;
mod omnibox;
mod tor;
mod win;
#[cfg(twb_embed_loader)]
mod loader;

use std::borrow::Cow;
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;
use std::time::{Duration, Instant, SystemTime};

use serde_json::{Value, json};
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy};
use tao::platform::windows::IconExtWindows;
use tao::window::{Fullscreen, Icon, Theme, Window, WindowBuilder};
use wry::dpi::{LogicalPosition, LogicalSize};
use wry::http::{Request, Response, header::CONTENT_TYPE};
use wry::{
    MemoryUsageLevel, NewWindowResponse, PageLoadEvent, Rect, WebContext, WebView, WebViewBuilder,
    WebViewBuilderExtWindows, WebViewExtWindows, WebViewId,
};

use trilogywb::blocker::{self, Blocker};
use trilogywb::bookmarks::{self, Bookmarks};
use trilogywb::config::{self, Session, Settings, is_web_url};
use trilogywb::downloads::{self, Download, Downloads};
use trilogywb::extensions::{self, ExtensionInfo};
use trilogywb::history::History;
use trilogywb::profiles::Profiles;
use trilogywb::relay::{self, Relay};
use trilogywb::internal;
use trilogywb::launch;
use trilogywb::paths;
use trilogywb::protocol::{self, ChromeMsg, PageMsg, Sender, WebMsg, to_page_call};
use trilogywb::tabs::TabList;
use trilogywb::urlbar::{self, display_url, internal_page, internal_url, resolve, search_url, start_url};
use trilogywb::{APP_NAME, VERSION};

use win::TabShared;

/// Heights of the parts at the top of the window, in logical pixels.
const STRIP: f64 = 38.0;
const TOOLBAR: f64 = 42.0;
const BOOKMARKS_BAR: f64 = 28.0;
/// The window's dark background (deep night blue), shown while a page is still blank.
/// The background a web view shows before its page paints: the --base colour of each theme in
/// ui/common.css, so a new tab doesn't flash another colour.
fn base_color(theme: &str) -> (u8, u8, u8, u8) {
    match theme {
        "sunset" => (0x23, 0x1a, 0x15, 255),
        "ocean" => (0x14, 0x1b, 0x24, 255),
        "forest" => (0x16, 0x22, 0x1c, 255),
        "candy" => (0x22, 0x16, 0x1c, 255),
        "mono" => (0x1a, 0x1b, 0x1e, 255),
        "tor" => (0x1d, 0x15, 0x23, 255),
        "private" => (0x18, 0x1e, 0x21, 255),
        _ => (0x19, 0x15, 0x23, 255),
    }
}
/// The scheme name behind `https://twbapp.localhost`.
const SCHEME: &str = "twbapp";
/// A tab you haven't looked at for this long is frozen: it uses no processor time.
const SUSPEND_AFTER: Duration = Duration::from_secs(30);
/// After the window has been minimized this long, only a few background tabs keep their page.
const MINIMIZED_TRIM: Duration = Duration::from_secs(5 * 60);
/// How many background tabs keep their page then (tabs playing sound always do).
const MINIMIZED_LIVE_TABS: usize = 2;
/// The relay listens on this many ports, so the browser can keep more connections open at once
/// (it allows 32 for each proxy).
const RELAY_PORTS: usize = 4;
/// Browser options that keep the browser lean: no background services, no sync, no crash
/// reports, no translate or shopping helpers, and one page process per site.
// Memory savers: pages share a process with their frames (no site isolation), one process per
// site, network and audio inside the main browser process instead of processes of their own,
// and no back/forward cache (it keeps whole pages in memory; Back reloads from the disk cache
// instead). GPU acceleration stays on, for smooth scrolling and video.
const LEAN_ARGS: &str = "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection,Translate,msEdgeTranslate,\
msEdgeShoppingUI,msShoppingExp,msEdgeCollections,msUndersideButton,msEdgeSidebarV2,MediaRouter,OptimizationHints,\
AutofillServerCommunication,InterestFeedContentSuggestions,IsolateOrigins,site-per-process,\
SpareRendererForSitePerProcess,BackForwardCache,AudioServiceOutOfProcess \
--enable-features=NetworkServiceInProcess \
--disable-site-isolation-trials \
--disable-background-networking --disable-component-update --disable-sync --disable-domain-reliability \
--disable-breakpad --no-pings --process-per-site";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Shortcut {
    NewTab,
    CloseTab,
    ReopenTab,
    NextTab,
    PrevTab,
    TabNumber(usize),
    Address,
    Bookmark,
    Bookmarks,
    Home,
    FullScreen,
    /// Ctrl+Shift+Delete: the "Clear browsing data" part of Settings, as in Chrome.
    ClearData,
    /// Ctrl+Shift+N: a private window.
    PrivateWindow,
    /// Ctrl+J: the Downloads page.
    Downloads,
    /// Ctrl+H: the History page.
    History,
}

pub enum UserEvent {
    /// A message from the tab strip and toolbar.
    Ui { source: String, body: String },
    /// A message from the page in a tab.
    Page { tab: u32, source: String, body: String },
    Title(u32, String),
    Load { tab: u32, finished: bool },
    /// A link asked for a new window; it opens as a tab.
    NewTab { url: String, from: u32 },
    /// Something about the tab changed: read its address, back/forward, sound and icon again.
    State(u32),
    Blocked(u32),
    /// A video (or other page element) went full screen, or came back.
    Fullscreen(u32, bool),
    Key(Shortcut),
    /// New filter lists are ready.
    Engine(Box<Blocker>),
    FilterStatus { text: String, done: bool },
    CacheCleared { tab: u32, ok: bool },
    /// "Clear browsing data" finished in the browser.
    DataCleared { tab: u32, ok: bool },
    /// Every 30 seconds: time to put idle background tabs to sleep.
    Tick,
    /// A part of the browser stopped: `browser` for the whole browser, `page` for a tab's page.
    ProcessFailed { tab: Option<u32>, browser: bool, page: bool, text: String },
    /// The result of the secure DNS test on the Settings page.
    DnsTested { tab: u32, text: String },
    /// How far Tor got, in a Tor window: state is downloading, starting, ready or failed.
    Tor { pct: u8, text: String, state: String },
    /// Links from another program (TrilogyWB is the default browser), handed over by a TrilogyWB
    /// process started for them; an empty list means TrilogyWB was opened again.
    OpenLinks(Vec<String>),
    /// Onion links, which only a Tor window can open.
    OpenInTor(Vec<String>),
    /// A download started; `total` is its size when the site said it.
    DownloadStarted { id: u32, path: String, url: String, total: Option<u64> },
    DownloadProgress { id: u32, received: u64, total: Option<u64> },
    /// A download finished, failed, was cancelled, paused or resumed.
    DownloadState { id: u32, state: downloads::State, paused: bool, error: String, received: u64, path: String },
    /// The page's cookies for a download that may go fast (Settings > Downloads > Fast).
    FastAsk { id: u32, url: String, cookie: String, referer: String, agent: String, resume: bool },
    /// Whether that download can be fetched in parts.
    FastProbed { id: u32, target: Option<fast::Target>, resume: bool },
    /// A download was given to Internet Download Manager.
    SentToIdm,
    /// The search engine's suggestions for typing number `seq`, asked at `url`.
    Suggestions { seq: u32, url: String, list: Vec<String>, ok: bool },
}

/// How far a Tor window's Tor got.
struct TorStatus {
    pct: u8,
    text: String,
    state: String,
}

struct Tab {
    view: WebView,
    shared: Rc<TabShared>,
    /// When the tab was last hidden; `None` while it is shown.
    hidden_at: Option<Instant>,
    suspended: bool,
}

struct App {
    /// Takes links from TrilogyWB processes started later (main windows only).
    listening: Option<launch::Listening>,
    window: Window,
    proxy: EventLoopProxy<UserEvent>,
    _context: WebContext,
    ui: WebView,
    ui_ready: bool,
    list: TabList,
    /// Web views of the tabs. A tab restored from last time gets its web view when first shown.
    views: HashMap<u32, Tab>,
    settings: Settings,
    bookmarks: Bookmarks,
    history: History,
    /// The Downloads page's list (a Tor or private window keeps it only while open).
    downloads: Downloads,
    /// The downloads button's state last sent to the toolbar.
    last_downloads: String,
    /// Fast downloads running now.
    fast: HashMap<u32, std::sync::Arc<trilogywb::fastdl::Control>>,
    blocker: Rc<RefCell<Blocker>>,
    filter_status: String,
    filters_busy: bool,
    fullscreen: bool,
    scanned: Vec<ExtensionInfo>,
    last_render: String,
    exit: bool,
    /// Whether the window was minimized when we last looked.
    minimized: bool,
    /// Since when the window has been minimized.
    minimized_at: Option<Instant>,
    /// The tab in view was hidden so it could be frozen while the window is minimized.
    hid_for_minimize: bool,
    /// The network settings the browser started with (a change needs a restart).
    net_running: String,
    /// TrilogyWB's own connection relay, when secure DNS or unblocking is on.
    relay: Option<Relay>,
    /// When each tab's page was last brought back after its process stopped.
    revived: HashMap<u32, Instant>,
    /// Set in a Tor window.
    tor: Option<TorStatus>,
    /// A Tor window or a private window: keeps nothing, blocks trackers strictly, no WebRTC.
    private: bool,
    /// The suggestions under the address bar.
    suggest: omnibox::SuggestBox,
}

fn rect(x: f64, y: f64, w: f64, h: f64) -> Rect {
    Rect { position: LogicalPosition::new(x, y).into(), size: LogicalSize::new(w.max(0.0), h.max(0.0)).into() }
}

/// Serves TrilogyWB's own pages at `https://twbapp.localhost/...`.
fn serve_internal(_: WebViewId, request: Request<Vec<u8>>) -> Response<Cow<'static, [u8]>> {
    match internal::serve(request.uri().path()) {
        Some((mime, body)) => Response::builder()
            .header(CONTENT_TYPE, mime)
            .header("Content-Security-Policy", internal::CSP)
            .header("X-Content-Type-Options", "nosniff")
            .header("Cache-Control", "no-store")
            .body(Cow::Borrowed(body))
            .unwrap(),
        None => Response::builder().status(404).body(Cow::Borrowed(&b"Not found"[..])).unwrap(),
    }
}

fn message_box(text: &str) {
    rfd::MessageDialog::new()
        .set_title(APP_NAME)
        .set_description(text)
        .set_level(rfd::MessageLevel::Error)
        .show();
}

fn local_app_data() -> std::path::PathBuf {
    std::env::var_os("LOCALAPPDATA").map(Into::into).unwrap_or_default()
}

/// Starts TrilogyWB. A start that goes wrong says so in a message instead of closing silently.
pub fn main() {
    crash::install();
    crash::step(&format!("starting on Windows {}", win::windows_version()));
    if let Err(e) = std::panic::catch_unwind(run) {
        let msg = e
            .downcast_ref::<&str>()
            .map(|s| s.to_string())
            .or_else(|| e.downcast_ref::<String>().cloned())
            .unwrap_or_default();
        crash::tell(&format!("TrilogyWB stopped because of a program error: {msg}"));
    }
}

fn run() {
    let tor_mode = std::env::args().any(|a| a == "--tor");
    // a private window keeps nothing either, but connects like the main window, without Tor
    let private_mode = !tor_mode && std::env::args().any(|a| a == "--private");
    if tor_mode {
        paths::set_tor();
    } else if private_mode {
        paths::set_private();
    }
    let keeps_nothing = tor_mode || private_mode;
    // `--profile=Work` opens that profile; unknown names open the default one.
    if !keeps_nothing
        && let Some(name) = std::env::args().find_map(|a| a.strip_prefix("--profile=").map(str::to_string))
        && Profiles::load(&paths::profiles_file()).contains(&name) {
            paths::set_profile(&name);
        }
    // Links from other programs: onion links go to a Tor window, the rest to the TrilogyWB window
    // that is already open, if there is one.
    let restarted = std::env::args().any(|a| a == "--restarted");
    if !keeps_nothing && !restarted {
        let links: Vec<String> = std::env::args().skip(1).filter(|a| !a.starts_with("--")).map(|a| launch::link_from_arg(&a)).filter(|a| !a.is_empty()).collect();
        let (onion, web): (Vec<String>, Vec<String>) = links.iter().cloned().partition(|l| launch::is_onion(l));
        if !onion.is_empty() {
            open_tor_window_with(&onion);
            if web.is_empty() {
                return;
            }
        }
        win::allow_foreground();
        if launch::send_to_running(&paths::running_file(), &web) {
            return;
        }
    }
    crash::step("checking WebView2");
    let webview = wry::webview_version();
    crash::step(&format!("WebView2: {webview:?}"));
    if webview.is_err() {
        message_box(
            "TrilogyWB needs the Microsoft Edge WebView2 Runtime, which is part of Windows 10 and 11 \
             but is missing on this PC.\n\nInstall it from Microsoft: \
             https://developer.microsoft.com/microsoft-edge/webview2/ (Evergreen Bootstrapper), then open TrilogyWB again.\n\n\
             On Windows 7 and 8.1 the last version Microsoft made is 109; install that one.",
        );
        return;
    }
    if keeps_nothing {
        // a Tor or private window starts empty and keeps nothing: only the look and search choices of the
        // main window come along
        tor::clean_old_sessions();
        let _ = std::fs::create_dir_all(paths::data_dir());
        let main = paths::base_dir().join("settings.json");
        let _ = std::fs::copy(&main, paths::settings_file());
    }
    let _ = std::fs::create_dir_all(paths::profile_dir());
    let _ = std::fs::create_dir_all(paths::extensions_dir());

    crash::step("opening the window");
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    let mut settings = Settings::load(&paths::settings_file());
    if keeps_nothing {
        settings.extensions = false;
        settings.safe_browsing = false;
        settings.restore_tabs = false;
    }
    if tor_mode {
        // Google and Bing often refuse searches that come through Tor; DuckDuckGo doesn't
        if config::search_engines().iter().any(|s| s.keyword == "ddg") {
            settings.search_engine = "ddg".into();
        }
    }

    // Secure DNS (Cloudflare) and getting past provider blocks, always on unless the user set a
    // proxy: the browser connects through TrilogyWB's own relay, which looks names up over HTTPS.
    let relay = match settings.doh_service().filter(|_| settings.needs_relay() && !tor_mode) {
        Some(service) => match relay::start_many(net::resolver(service, true), true, RELAY_PORTS) {
            Ok(r) => {
                warm_lookups(&settings);
                Some(r)
            }
            Err(e) => {
                crash::log(&format!("couldn't start the secure DNS relay: {e}"));
                None
            }
        },
        None => None,
    };
    crash::step(&format!("secure DNS relay: {:?}", relay.as_ref().map(|r| r.port)));
    let tor_port = if tor_mode { free_port() } else { 0 };
    let mut args = if tor_mode { trilogywb::tor::browser_args(tor_port) } else { browser_args(&settings, relay.as_ref().map(|r| r.ports.as_slice()).unwrap_or(&[])) };
    if private_mode {
        args.push_str(PRIVATE_ARGS);
    }

    let window = match WindowBuilder::new()
        .with_title(APP_NAME)
        .with_theme(Some(Theme::Dark))
        .with_inner_size(tao::dpi::LogicalSize::new(1280.0, 800.0))
        .with_min_inner_size(tao::dpi::LogicalSize::new(480.0, 360.0))
        .with_window_icon(Icon::from_resource(1, None).ok())
        .build(&event_loop)
    {
        Ok(w) => w,
        Err(e) => {
            message_box(&format!("TrilogyWB couldn't open its window: {e}"));
            return;
        }
    };

    // After a restart the previous TrilogyWB may still be closing its browser parts; give it a moment.
    let mut attempt = 0;
    let (context, ui) = loop {
        let mut context = WebContext::new(Some(paths::profile_dir()));
        match build_ui(&window, &mut context, &settings, &args, proxy.clone()) {
            Ok(ui) => break (context, ui),
            Err(e) => {
                crash::step(&format!("starting WebView2 failed: {e}"));
                attempt += 1;
                if attempt >= if restarted { 20 } else { 3 } {
                    crash::log(&format!("couldn't start WebView2: {e}"));
                    message_box(&format!("TrilogyWB couldn't start WebView2: {e}"));
                    return;
                }
                std::thread::sleep(Duration::from_millis(500));
            }
        }
    };
    if settings.extensions {
        win::load_extensions(&ui, &paths::extensions_dir());
    }

    let mut blocker = Blocker::builtin();
    blocker.set_policy(settings.adblock, &settings.ads_allowed_on);

    let mut app = App {
        window,
        proxy,
        _context: context,
        ui,
        ui_ready: false,
        list: TabList::new(),
        views: HashMap::new(),
        bookmarks: Bookmarks::load(&paths::bookmarks_file()),
        history: History::load(&paths::history_file()),
        downloads: if keeps_nothing { Downloads::default() } else { Downloads::load(&paths::downloads_file()) },
        last_downloads: String::new(),
        fast: HashMap::new(),
        blocker: Rc::new(RefCell::new(blocker)),
        filter_status: String::new(),
        filters_busy: false,
        fullscreen: false,
        scanned: Vec::new(),
        last_render: String::new(),
        exit: false,
        minimized: false,
        minimized_at: None,
        hid_for_minimize: false,
        net_running: settings.restart_key(),
        relay,
        revived: HashMap::new(),
        private: keeps_nothing,
        suggest: Default::default(),
        listening: None,
        tor: tor_mode.then(|| TorStatus { pct: 0, text: "Starting Tor".into(), state: "starting".into() }),
        settings,
    };
    win::set_next_download_id(app.downloads.next_id());
    win::set_download_mode(&app.settings.download_with);
    if tor_mode {
        tor::start(tor_port, app.proxy.clone());
    }
    if !keeps_nothing {
        // later TrilogyWB processes (links from other programs) hand their links to this window
        let px = app.proxy.clone();
        match launch::listen(&paths::running_file(), move |links| {
            let _ = px.send_event(UserEvent::OpenLinks(links));
        }) {
            Ok(l) => app.listening = Some(l),
            Err(e) => crash::log(&format!("couldn't listen for links from other programs: {e}")),
        }
        if app.settings.default_browser {
            // keeps Windows pointing at this TrilogyWB.exe, in case the folder moved
            if let Err(e) = default_browser::register() {
                crash::log(&format!("couldn't refresh TrilogyWB's browser registration: {e}"));
            }
        }
    }
    app.start_filters(false);
    app.open_first_tabs();
    let ticker = app.proxy.clone();
    std::thread::spawn(move || {
        while ticker.send_event(UserEvent::Tick).is_ok() {
            std::thread::sleep(Duration::from_secs(30));
        }
    });
    app.layout();
    crash::step("running");

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;
        match event {
            Event::WindowEvent { event: WindowEvent::Resized(_), .. } => {
                app.layout();
                app.on_minimized_changed();
            }
            Event::WindowEvent { event: WindowEvent::ScaleFactorChanged { .. }, .. } => app.layout(),
            Event::WindowEvent { event: WindowEvent::Focused(true), .. } => app.focus_active(),
            Event::WindowEvent { event: WindowEvent::CloseRequested, .. } => {
                app.save_all();
                *control_flow = ControlFlow::Exit;
            }
            Event::LoopDestroyed if paths::is_tor() => tor::stop(),
            Event::UserEvent(e) => {
                // A program error while handling one event is written to crash.log instead of
                // closing the browser.
                if std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| app.handle(e))).is_err() {
                    crash::log("kept running after the program error above");
                }
                if app.exit {
                    app.save_all();
                    *control_flow = ControlFlow::Exit;
                }
            }
            _ => {}
        }
    });
}

/// Opens a Tor window with these links.
fn open_tor_window_with(links: &[String]) {
    if let Ok(exe) = std::env::current_exe() {
        let _ = std::process::Command::new(exe).arg("--tor").args(links.iter().map(|l| launch::onion_address(l))).spawn();
    }
}

/// A free port on 127.0.0.1 for Tor to listen on.
fn free_port() -> u16 {
    std::net::TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0)).and_then(|l| l.local_addr()).map(|a| a.port()).unwrap_or(9150)
}

fn build_ui(
    window: &Window,
    context: &mut WebContext,
    settings: &Settings,
    args: &str,
    proxy: EventLoopProxy<UserEvent>,
) -> wry::Result<WebView> {
    let p = proxy.clone();
    let ui = WebViewBuilder::new_with_web_context(context)
        .with_custom_protocol(SCHEME.into(), serve_internal)
        .with_https_scheme(true)
        .with_url(internal_url(internal::CHROME_PAGE))
        .with_bounds(rect(0.0, 0.0, 1280.0, STRIP + TOOLBAR))
        .with_background_color(base_color(if paths::is_private() {
            "private"
        } else if paths::is_tor() {
            "tor"
        } else {
            &settings.theme
        }))
        .with_autoplay(false)
        .with_devtools(false)
        .with_hotkeys_zoom(false)
        .with_default_context_menus(false)
        .with_browser_extensions_enabled(settings.extensions)
        .with_additional_browser_args(args)
        .with_ipc_handler(move |req: Request<String>| {
            let source = req.uri().to_string();
            let _ = p.send_event(UserEvent::Ui { source, body: req.into_body() });
        })
        .build_as_child(window)?;
    win::watch_crashes(&ui, None, proxy.clone());
    win::clip_siblings(&ui);
    let _ = win::hook_shortcuts(&ui, proxy);
    // The tab strip is small and rarely changes, so it can always run lean.
    let _ = ui.set_memory_usage_level(MemoryUsageLevel::Low);
    Ok(ui)
}

/// Looks up the sites of the tabs restored from last time and of the start page shortcuts in
/// the background, so they open without waiting for a lookup. (The relay's cache keeps answers
/// across restarts too; this fills in what it doesn't have.)
fn warm_lookups(settings: &Settings) {
    if !settings.restore_tabs && settings.tiles.is_empty() {
        return;
    }
    let mut hosts: Vec<String> = Vec::new();
    let session = if settings.restore_tabs { Session::load(&paths::session_file()) } else { Session::default() };
    for url in session.tabs.iter().chain(settings.tiles.iter().map(|t| &t.url)) {
        if is_web_url(url)
            && let Some(h) = blocker::host_of(url)
            && !hosts.contains(&h)
        {
            hosts.push(h);
        }
    }
    let Some(service) = settings.doh_service() else { return };
    let resolve = net::resolver(service, true);
    let _ = std::thread::Builder::new().stack_size(128 * 1024).spawn(move || {
        for h in hosts.into_iter().take(40) {
            let _ = resolve(&h);
        }
    });
}

/// The browser's start-up switches: the lean set, Microsoft's site warnings when wanted, and the
/// proxy (the user's, or TrilogyWB's relay).
/// Added in a private window: no WebRTC outside the connection, no link-hover lookups, no pings.
const PRIVATE_ARGS: &str = " --force-webrtc-ip-handling-policy=disable_non_proxied_udp \
--webrtc-ip-handling-policy=disable_non_proxied_udp --dns-prefetch-disable --no-pings";

fn browser_args(settings: &Settings, relay_ports: &[u16]) -> String {
    let mut args = LEAN_ARGS.to_string();
    if settings.safe_browsing {
        args = args.replacen("msSmartScreenProtection,", "", 1);
    }
    args + &settings.proxy_args(relay_ports)
}

impl App {
    // --- tabs ------------------------------------------------------------------------------

    fn open_first_tabs(&mut self) {
        let tor = self.tor.is_some();
        let from_args: Vec<String> = std::env::args()
            .skip(1)
            .filter(|a| !a.starts_with("--"))
            .map(|a| launch::link_from_arg(&a))
            // onion links went to a Tor window already
            .filter(|a| tor || !launch::is_onion(a))
            .filter_map(|a| if tor && launch::is_onion(&a) { Some(launch::onion_address(&a)) } else { resolve(&a, &self.settings.all_searches(), &self.settings.search_engine) })
            .collect();
        let session = if self.settings.restore_tabs { Session::load(&paths::session_file()) } else { Session::default() };
        let mut first = None;
        for (i, url) in session.tabs.iter().enumerate() {
            let id = self.list.add(url, None, false);
            if let Some(t) = self.list.get_mut(id) {
                t.title = urlbar::display_url(url);
            }
            if i == session.active {
                first = Some(id);
            }
        }
        for url in &from_args {
            first = Some(self.list.add(url, None, false));
        }
        match first.or_else(|| self.list.ids().first().copied()) {
            Some(id) => self.select(id),
            None => {
                self.new_tab(&start_url(), None, true);
            }
        }
    }

    fn content_rect(&self) -> Rect {
        let (w, h) = self.window_size();
        let top = self.ui_height();
        rect(0.0, top, w, h - top)
    }

    fn window_size(&self) -> (f64, f64) {
        let size = self.window.inner_size().to_logical::<f64>(self.window.scale_factor());
        (size.width, size.height)
    }

    fn bar_shown(&self) -> bool {
        if !self.settings.show_bookmarks_bar {
            return false;
        }
        let (links, folders) = self.bookmarks.bar();
        !links.is_empty() || !folders.is_empty()
    }

    fn ui_height(&self) -> f64 {
        if self.fullscreen {
            0.0
        } else {
            STRIP + TOOLBAR + if self.bar_shown() { BOOKMARKS_BAR } else { 0.0 }
        }
    }

    /// When the window is minimized every page is asked to give back memory and is frozen (pages
    /// playing sound are left alone); the tab in view goes back to normal when the window comes back.
    fn on_minimized_changed(&mut self) {
        let minimized = self.window.is_minimized();
        if minimized == self.minimized {
            return;
        }
        self.minimized = minimized;
        let active = self.list.active();
        for (id, tab) in self.views.iter() {
            let playing = self.list.get(*id).map(|t| t.audio).unwrap_or(false);
            if minimized && !playing {
                let _ = tab.view.set_memory_usage_level(MemoryUsageLevel::Low);
            } else if !minimized && Some(*id) == active {
                let _ = tab.view.set_memory_usage_level(MemoryUsageLevel::Normal);
            }
        }
        self.minimized_at = minimized.then(Instant::now);
        if minimized {
            self.sleep_on_minimize();
        } else {
            self.wake_from_minimize();
        }
    }

    /// The window was minimized: every page that isn't playing sound or loading is frozen at once
    /// (the tab in view too), the suggestions box is closed, and Windows is asked to page out
    /// TrilogyWB's own memory.
    fn sleep_on_minimize(&mut self) {
        self.drop_suggestions();
        if self.settings.save_memory {
            let active = self.list.active();
            let ids: Vec<u32> = self.views.keys().copied().filter(|id| !self.list.get(*id).map(|t| t.audio || t.loading).unwrap_or(true)).collect();
            for id in ids {
                let Some(tab) = self.views.get_mut(&id) else { continue };
                if Some(id) == active {
                    // a page can only be frozen while it is hidden
                    let _ = tab.view.set_visible(false);
                    self.hid_for_minimize = true;
                }
                if !tab.suspended {
                    win::try_suspend(&tab.view);
                    tab.suspended = true;
                }
            }
        }
        win::trim_memory();
    }

    /// The window is back: the tab in view wakes up.
    fn wake_from_minimize(&mut self) {
        let hid = std::mem::take(&mut self.hid_for_minimize);
        let Some(id) = self.list.active() else { return };
        let bounds = self.content_rect();
        if let Some(tab) = self.views.get_mut(&id) {
            if std::mem::take(&mut tab.suspended) {
                win::resume(&tab.view);
            }
            if hid {
                let _ = tab.view.set_bounds(bounds);
                let _ = tab.view.set_visible(true);
            }
        }
        self.focus_active();
    }

    fn layout(&mut self) {
        self.hide_suggestions();
        let (w, _) = self.window_size();
        let _ = self.ui.set_bounds(rect(0.0, 0.0, w, self.ui_height().max(1.0)));
        let _ = self.ui.set_visible(!self.fullscreen);
        let r = self.content_rect();
        for tab in self.views.values() {
            let _ = tab.view.set_bounds(r);
        }
    }

    /// Opens `url` in a new tab after `after` (or at the end) and returns its id.
    fn new_tab(&mut self, url: &str, after: Option<u32>, select: bool) -> u32 {
        let id = self.list.add(url, after, false);
        self.create_view(id, url, false);
        if select {
            self.select(id);
        } else {
            self.render();
        }
        id
    }

    /// Makes the web view of a tab. `reopen` is for a tab that was put to sleep or kept from
    /// last time: its page goes back to where it was.
    fn create_view(&mut self, id: u32, url: &str, reopen: bool) -> bool {
        if self.views.contains_key(&id) {
            return true;
        }
        let reopen_script = if reopen && !self.private {
            format!("window.__twbRestoreUrl = {};", serde_json::to_string(url).unwrap_or_default())
        } else {
            String::new()
        };
        let shared = Rc::new(TabShared::default());
        *shared.page_url.borrow_mut() = url.to_string();
        let (p1, p2, p3, p4) = (self.proxy.clone(), self.proxy.clone(), self.proxy.clone(), self.proxy.clone());
        let (blocker, page) = (self.blocker.clone(), shared.clone());
        let builder = WebViewBuilder::new()
            .with_environment(self.ui.environment())
            .with_custom_protocol(SCHEME.into(), serve_internal)
            .with_https_scheme(true)
            .with_url(url)
            .with_bounds(self.content_rect())
            .with_visible(false)
            .with_background_color(base_color(&self.theme()))
            .with_autoplay(false)
            .with_devtools(true)
            .with_hotkeys_zoom(true)
            .with_general_autofill_enabled(!self.private)
            .with_incognito(self.private)
            .with_initialization_script_for_main_only(if self.private { trilogywb::tor::PAGE_SCRIPT } else { "" }, false)
            .with_initialization_script_for_main_only(internal::PAGE_SCRIPT, true)
            .with_initialization_script_for_main_only(reopen_script, true)
            .with_initialization_script_for_main_only(if self.private { "" } else { internal::RESUME_SCRIPT }, true)
            .with_ipc_handler(move |req: Request<String>| {
                let source = req.uri().to_string();
                let _ = p1.send_event(UserEvent::Page { tab: id, source, body: req.into_body() });
            })
            .with_document_title_changed_handler(move |title| {
                let _ = p2.send_event(UserEvent::Title(id, title));
            })
            .with_on_page_load_handler(move |event, _| {
                let finished = matches!(event, PageLoadEvent::Finished);
                let _ = p3.send_event(UserEvent::Load { tab: id, finished });
            })
            .with_new_window_req_handler(move |url, features| {
                let page_url = page.page_url.borrow().clone();
                if let Ok(b) = blocker.try_borrow()
                    && b.should_block(&url, &page_url, "subdocument") {
                        return NewWindowResponse::Deny;
                    }
                // A small window with a set size is usually a sign-in window ("Sign in with
                // Google"); it needs to stay connected to the page that opened it.
                if features.size.is_some() || features.position.is_some() {
                    return NewWindowResponse::Allow;
                }
                let _ = p4.send_event(UserEvent::NewTab { url, from: id });
                NewWindowResponse::Deny
            });
        match builder.build_as_child(&self.window) {
            Ok(view) => {
                win::clip_siblings(&view);
                let _ = win::setup_tab(&view, id, shared.clone(), self.blocker.clone(), self.proxy.clone(), self.settings.safe_browsing, self.private);
                self.views.insert(id, Tab { view, shared, hidden_at: Some(Instant::now()), suspended: false });
                true
            }
            Err(_) => false,
        }
    }

    fn select(&mut self, id: u32) {
        self.hide_suggestions();
        let previous = self.list.active();
        if !self.list.select(id) {
            return;
        }
        if !self.views.contains_key(&id) {
            let url = self.list.get(id).map(|t| t.url.clone()).unwrap_or_else(start_url);
            if !self.create_view(id, &url, true) {
                return;
            }
        }
        if let Some(prev) = previous.filter(|p| *p != id) {
            if let Some(tab) = self.views.get_mut(&prev) {
                tab.hidden_at = Some(Instant::now());
                let _ = tab.view.set_visible(false);
                if self.settings.save_memory {
                    let _ = tab.view.set_memory_usage_level(MemoryUsageLevel::Low);
                }
            }
            if self.fullscreen {
                self.set_fullscreen(false);
            }
        }
        if let Some(t) = self.list.get_mut(id) {
            t.asleep = false;
        }
        let bounds = self.content_rect();
        if let Some(tab) = self.views.get_mut(&id) {
            tab.hidden_at = None;
            if std::mem::take(&mut tab.suspended) {
                win::resume(&tab.view);
            }
            let _ = tab.view.set_memory_usage_level(MemoryUsageLevel::Normal);
            let _ = tab.view.set_bounds(bounds);
            let _ = tab.view.set_visible(true);
        }
        let start = self.list.get(id).map(|t| internal_page(&t.url) == Some("start")).unwrap_or(false);
        if start {
            self.focus_address();
        } else {
            self.focus_active();
        }
        if self.views.len() > self.live_background_tabs() + 1 {
            self.sleep_idle_tabs();
        }
        self.render();
    }

    fn close_tab(&mut self, id: u32) {
        if self.list.get(id).is_none() {
            return;
        }
        if self.list.len() == 1 {
            // keep the window open with a fresh start page
            self.new_tab(&start_url(), None, false);
        }
        let was_active = self.list.active() == Some(id);
        let next = self.list.close(id);
        if let Some(tab) = self.views.remove(&id) {
            let _ = tab.view.set_visible(false);
            drop(tab);
        }
        if was_active {
            if self.fullscreen {
                self.set_fullscreen(false);
            }
            if let Some(next) = next {
                // select() hides the previous tab, which is gone; show the next one
                self.list.select(next);
                self.select(next);
            }
        }
        self.render();
        self.save_session();
    }

    fn active_view(&self) -> Option<&WebView> {
        self.list.active().and_then(|id| self.views.get(&id)).map(|t| &t.view)
    }

    fn active_url(&self) -> String {
        self.list.active().and_then(|id| self.list.get(id)).map(|t| t.url.clone()).unwrap_or_default()
    }

    fn focus_active(&self) {
        if let Some(view) = self.active_view() {
            let _ = view.focus();
        }
    }

    fn focus_address(&self) {
        let _ = self.ui.focus();
        let _ = self.ui.evaluate_script("window.twbFocusAddress && window.twbFocusAddress();");
    }

    /// Shows `url` in the current tab, or a new one when there is none.
    fn go(&mut self, url: &str, new_tab: bool) {
        match (new_tab, self.list.active()) {
            (false, Some(id)) => {
                if let Some(tab) = self.views.get(&id) {
                    *tab.shared.page_url.borrow_mut() = url.to_string();
                    let _ = tab.view.load_url(url);
                    let _ = tab.view.focus();
                }
                if let Some(t) = self.list.get_mut(id) {
                    t.url = url.to_string();
                }
                self.render();
            }
            _ => {
                let after = self.list.active();
                self.new_tab(url, after, true);
            }
        }
    }

    /// Opens one of TrilogyWB's own pages, reusing a tab that already shows it.
    fn open_internal(&mut self, page: &str) {
        let existing = self.list.iter().find(|t| internal_page(&t.url) == Some(page)).map(|t| t.id);
        match existing {
            Some(id) => self.select(id),
            None => {
                let after = self.list.active();
                self.new_tab(&internal_url(page), after, true);
            }
        }
    }

    /// Opens one of TrilogyWB's pages at a part of it, like Settings at Profiles.
    fn open_internal_at(&mut self, page: &str, part: &str) {
        let existing = self.list.iter().find(|t| internal_page(&t.url) == Some(page)).map(|t| t.id);
        match existing {
            Some(id) => {
                self.select(id);
                if let Some(t) = self.views.get(&id) {
                    let go = format!("var e = document.getElementById({}); if (e) e.scrollIntoView();", json!(part));
                    let _ = t.view.evaluate_script(&go);
                }
            }
            None => {
                let after = self.list.active();
                self.new_tab(&format!("{}#{part}", internal_url(page)), after, true);
            }
        }
    }

    fn set_fullscreen(&mut self, on: bool) {
        if self.fullscreen == on {
            return;
        }
        self.fullscreen = on;
        self.window.set_fullscreen(on.then_some(Fullscreen::Borderless(None)));
        self.layout();
    }

    // --- the tab strip ---------------------------------------------------------------------

    fn render(&mut self) {
        if !self.ui_ready {
            return;
        }
        let url = self.active_url();
        let tab = self.list.active().and_then(|id| self.list.get(id));
        let blocker = self.blocker.borrow();
        let shield = if !is_web_url(&url) {
            "none"
        } else if !self.settings.adblock {
            "off"
        } else if blocker.page_allowed(&url) {
            "allowed"
        } else {
            "on"
        };
        drop(blocker);
        let (links, folders) = self.bookmarks.bar();
        let tabs: Vec<Value> = self
            .list
            .iter()
            .map(|t| {
                let mut v = serde_json::to_value(t).unwrap_or(Value::Null);
                if t.title.is_empty() {
                    v["title"] = json!(display_url(&t.url));
                }
                v
            })
            .collect();
        let state = json!({
            "tabs": tabs,
            "active": self.list.active(),
            "url": display_url(&url),
            "loading": tab.map(|t| t.loading).unwrap_or(false),
            "canBack": tab.map(|t| t.can_back).unwrap_or(false),
            "canForward": tab.map(|t| t.can_forward).unwrap_or(false),
            "blocked": tab.map(|t| t.blocked).unwrap_or(0),
            "shield": shield,
            "canBookmark": is_web_url(&url),
            "bookmarked": self.bookmarks.contains(&url),
            "showBar": self.settings.show_bookmarks_bar,
            "bar": {
                "links": links.iter().map(|b| json!({"title": b.title, "url": b.url})).collect::<Vec<_>>(),
                "folders": folders,
            },
            "hosts": self.history.top(300),
            "profile": paths::profile_name(),
            "tor": self.tor_json(),
            "private": paths::is_private(),
            "theme": self.theme(),
        });
        let script = to_page_call("twbRender", &state);
        if script != self.last_render {
            let _ = self.ui.evaluate_script(&script);
            self.last_render = script;
        }
        let title = tab.map(|t| t.title.as_str()).filter(|t| !t.is_empty()).unwrap_or("New tab");
        let profile = paths::profile_name();
        if self.tor.is_some() {
            self.window.set_title(&format!("{title} - {APP_NAME} Tor"));
        } else if paths::is_private() {
            self.window.set_title(&format!("{title} - {APP_NAME} Private"));
        } else if profile == paths::DEFAULT_PROFILE {
            self.window.set_title(&format!("{title} - {APP_NAME}"));
        } else {
            self.window.set_title(&format!("{title} - {APP_NAME} ({profile})"));
        }
    }

    // --- events ----------------------------------------------------------------------------

    fn handle(&mut self, event: UserEvent) {
        match event {
            UserEvent::Ui { source, body } => {
                if protocol::sender(&source) == Sender::Chrome
                    && let Some(msg) = protocol::parse_chrome(&body) {
                        self.on_chrome(msg);
                    }
            }
            UserEvent::Page { tab, source, body } => match protocol::sender(&source) {
                Sender::Internal(page) => {
                    if let Some(msg) = protocol::parse_page(&body) {
                        self.on_page(tab, page, msg);
                    }
                }
                Sender::Web => {
                    if let Some(WebMsg::Cosmetic { classes, ids, first }) = protocol::parse_web(&body) {
                        self.on_cosmetic(tab, &source, classes, ids, first);
                    }
                }
                Sender::Chrome => {} // the tab strip only counts at the top of the window
            },
            UserEvent::Title(id, title) => {
                if let Some(t) = self.list.get_mut(id) {
                    if !self.private {
                        self.history.set_title(&t.url, &title);
                    }
                    t.title = title;
                }
                self.render();
            }
            UserEvent::Load { tab, finished } => {
                if let Some(t) = self.list.get_mut(tab) {
                    t.loading = !finished;
                }
                if finished {
                    let url = self.views.get(&tab).map(|t| win::read_state(&t.view).url).unwrap_or_default();
                    if !self.private {
                        let title = self.list.get(tab).map(|t| t.title.clone()).unwrap_or_default();
                        self.history.record(&url, &title);
                    }
                    self.save_session();
                }
                self.refresh_state(tab);
            }
            UserEvent::NewTab { url, from } => {
                if let Some(url) = resolve(&url, &[], "") {
                    let select = false; // like Chrome, links open in the background
                    self.new_tab(&url, Some(from), select);
                }
            }
            UserEvent::State(id) => self.refresh_state(id),
            UserEvent::Blocked(id) => {
                if let Some(tab) = self.views.get(&id) {
                    tab.shared.notified.set(false);
                    let count = tab.shared.blocked.get();
                    if let Some(t) = self.list.get_mut(id) {
                        t.blocked = count;
                    }
                    if self.list.active() == Some(id) {
                        self.render();
                    }
                }
            }
            UserEvent::Fullscreen(id, on) => {
                if self.list.active() == Some(id) {
                    self.set_fullscreen(on);
                }
            }
            UserEvent::Key(key) => self.on_key(key),
            UserEvent::Engine(new) => {
                let new = (*new).with_policy_of(&self.blocker.borrow());
                *self.blocker.borrow_mut() = new;
                self.tell_settings_pages();
            }
            UserEvent::FilterStatus { text, done } => {
                self.filter_status = text;
                if done {
                    self.filters_busy = false;
                }
                self.tell_settings_pages();
            }
            UserEvent::Tick => {
                self.sleep_idle_tabs();
                if self.history.take_dirty() && !self.private {
                    let _ = self.history.save(&paths::history_file());
                }
            }
            UserEvent::Suggestions { seq, url, list, ok } => self.on_suggestions(seq, url, list, ok),
            UserEvent::ProcessFailed { tab, browser, page, text } => self.on_process_failed(tab, browser, page, &text),
            UserEvent::DnsTested { tab, text } => self.send_page(tab, json!({"kind": "dnsTest", "text": text})),
            UserEvent::Tor { pct, text, state } => self.on_tor(pct, text, state),
            UserEvent::OpenLinks(links) => self.open_links(links),
            UserEvent::OpenInTor(links) => open_tor_window_with(&links),
            UserEvent::DownloadStarted { id, path, url, total } => self.download_started(id, path, url, total),
            UserEvent::DownloadProgress { id, received, total } => {
                if let Some(d) = self.downloads.get_mut(id) {
                    d.received = received;
                    if total.is_some() {
                        d.total = total;
                    }
                    self.downloads_changed(false);
                }
            }
            UserEvent::DownloadState { id, state, paused, error, received, path } => self.download_state(id, state, paused, error, received, path),
            UserEvent::FastAsk { id, url, cookie, referer, agent, resume } => self.on_fast_ask(id, url, cookie, referer, agent, resume),
            UserEvent::FastProbed { id, target, resume } => self.on_fast_probed(id, target, resume),
            UserEvent::SentToIdm => {
                if let Some(tab) = self.list.active() {
                    self.toast(tab, "Sent to IDM");
                }
            }
            UserEvent::CacheCleared { tab, ok } => {
                self.toast(tab, if ok { "Cached files cleared" } else { "Couldn't clear the cache" });
            }
            UserEvent::DataCleared { tab, ok } => {
                self.send_page(tab, json!({"kind": "cleared", "ok": ok, "history": self.history.page_count()}));
                self.toast(tab, if ok { "Browsing data cleared" } else { "Couldn't clear all of it; try again" });
            }
        }
    }

    /// At most this many background tabs keep their page; the ones hidden longest beyond it are
    /// closed at the next check (their place in the strip stays, and they reload when clicked).
    fn live_background_tabs(&self) -> usize {
        config::live_background_tabs(self.settings.tab_sleep_minutes)
    }

    /// Freezes background tabs after 30 seconds and closes their pages after the time picked in
    /// Settings, unless they are playing sound. Their place in the tab strip stays.
    fn sleep_idle_tabs(&mut self) {
        if !self.settings.save_memory {
            return;
        }
        // after this long a tab's page is closed to free its memory; it reloads when clicked
        let discard_after = Duration::from_secs(u64::from(self.settings.tab_sleep_minutes) * 60);
        let mut live = self.live_background_tabs();
        if self.minimized_at.is_some_and(|t| t.elapsed() >= MINIMIZED_TRIM) {
            live = live.min(MINIMIZED_LIVE_TABS);
        }
        let now = Instant::now();
        let active = self.list.active();
        let mut discard = Vec::new();
        // background tabs that may lose their page, the most recently hidden first
        let mut kept: Vec<(u32, Instant)> = Vec::new();
        for (id, tab) in self.views.iter_mut() {
            let Some(since) = tab.hidden_at else { continue };
            let info = self.list.get(*id);
            if Some(*id) == active || info.map(|t| t.audio || t.loading).unwrap_or(true) {
                continue;
            }
            let idle = now.duration_since(since);
            if idle >= discard_after {
                discard.push(*id);
                continue;
            }
            kept.push((*id, since));
            if idle >= SUSPEND_AFTER && !tab.suspended {
                win::try_suspend(&tab.view);
                tab.suspended = true;
            }
        }
        kept.sort_by_key(|k| std::cmp::Reverse(k.1));
        discard.extend(kept.iter().skip(live).map(|(id, _)| *id));
        if discard.is_empty() {
            return;
        }
        for id in discard {
            self.views.remove(&id);
            if let Some(t) = self.list.get_mut(id) {
                t.asleep = true;
                t.loading = false;
            }
        }
        self.render();
    }

    fn refresh_state(&mut self, id: u32) {
        let Some(tab) = self.views.get(&id) else { return };
        let state = win::read_state(&tab.view);
        let blocked = tab.shared.blocked.get();
        let mut moved = false;
        if let Some(t) = self.list.get_mut(id) {
            if !state.url.is_empty() {
                if t.url != state.url && internal_page(&state.url).is_none() && internal_page(&t.url).is_some() {
                    t.title.clear();
                }
                if t.url != state.url && !self.private && !t.loading && !t.url.is_empty() {
                    self.history.record(&state.url, "");
                }
                // a site that changes its address without loading a page (YouTube)
                moved = t.url != state.url && !t.loading;
                t.url = state.url;
            }
            t.can_back = state.can_back;
            t.can_forward = state.can_forward;
            t.favicon = if internal_page(&t.url).is_some() { String::new() } else { state.favicon };
            t.audio = state.audio;
            t.muted = state.muted;
            t.blocked = blocked;
        }
        if moved {
            self.save_session();
        }
        self.render();
    }

    fn on_key(&mut self, key: Shortcut) {
        match key {
            Shortcut::NewTab => {
                self.new_tab(&start_url(), None, true);
            }
            Shortcut::CloseTab => {
                if let Some(id) = self.list.active() {
                    self.close_tab(id);
                }
            }
            Shortcut::ReopenTab => {
                if let Some(url) = self.list.reopen_closed() {
                    let after = self.list.active();
                    self.new_tab(&url, after, true);
                }
            }
            Shortcut::NextTab | Shortcut::PrevTab => {
                if let Some(id) = self.list.neighbour(key == Shortcut::PrevTab) {
                    self.select(id);
                }
            }
            Shortcut::TabNumber(n) => {
                if let Some(id) = self.list.by_number(n) {
                    self.select(id);
                }
            }
            Shortcut::Address => {
                if self.fullscreen {
                    self.set_fullscreen(false);
                }
                self.focus_address();
            }
            Shortcut::Bookmark => self.on_chrome(ChromeMsg::ToggleBookmark),
            Shortcut::Bookmarks => self.open_internal("bookmarks"),
            Shortcut::Home => self.go(&start_url(), false),
            Shortcut::ClearData => self.open_internal_at("settings", "clear"),
            Shortcut::PrivateWindow => self.open_private_window(),
            Shortcut::Downloads => self.open_internal("downloads"),
            Shortcut::History => self.open_internal("history"),
            Shortcut::FullScreen => {
                let on = !self.fullscreen;
                self.set_fullscreen(on);
            }
        }
    }

    fn on_chrome(&mut self, msg: ChromeMsg) {
        match msg {
            ChromeMsg::Ready => {
                self.ui_ready = true;
                self.last_render.clear();
                self.render();
                self.last_downloads.clear();
                self.render_downloads();
                if internal_page(&self.active_url()) == Some("start") {
                    self.focus_address();
                }
            }
            ChromeMsg::NewTab => {
                self.new_tab(&start_url(), None, true);
            }
            ChromeMsg::Close { id } => self.close_tab(id),
            ChromeMsg::Select { id } => {
                if self.list.active() == Some(id) {
                    self.focus_active();
                } else {
                    self.select(id);
                }
            }
            ChromeMsg::Mute { id } => {
                if let (Some(tab), Some(t)) = (self.views.get(&id), self.list.get(id)) {
                    win::set_muted(&tab.view, !t.muted);
                }
                self.refresh_state(id);
            }
            ChromeMsg::Move { id, to } => {
                self.list.move_to(id, to);
                self.render();
                self.save_session();
            }
            ChromeMsg::Navigate { text } => {
                self.hide_suggestions();
                if let Some(url) = resolve(&text, &self.settings.all_searches(), &self.settings.search_engine) {
                    self.go(&url, false);
                }
            }
            ChromeMsg::Back => {
                if let Some(v) = self.active_view() {
                    win::go_back(v);
                }
            }
            ChromeMsg::Forward => {
                if let Some(v) = self.active_view() {
                    win::go_forward(v);
                }
            }
            ChromeMsg::Reload => {
                if let Some(v) = self.active_view() {
                    let _ = v.reload();
                    let _ = v.focus();
                }
            }
            ChromeMsg::Stop => {
                if let Some(v) = self.active_view() {
                    win::stop(v);
                }
            }
            ChromeMsg::Home => self.go(&start_url(), false),
            ChromeMsg::ToggleBookmark => {
                let url = self.active_url();
                if !is_web_url(&url) {
                    return;
                }
                if !self.bookmarks.remove(&url) {
                    let title = self.list.active().and_then(|id| self.list.get(id)).map(|t| t.title.clone()).unwrap_or_default();
                    self.bookmarks.add(&title, &url, bookmarks::BAR);
                }
                self.bookmarks_changed();
            }
            ChromeMsg::ToggleAds => {
                let url = self.active_url();
                let Some(host) = blocker::host_of(&url) else { return };
                if !self.settings.adblock {
                    self.open_internal("settings");
                    return;
                }
                self.settings.toggle_ads_allowed(&host);
                let _ = self.settings.save(&paths::settings_file());
                self.blocker.borrow_mut().set_policy(self.settings.adblock, &self.settings.ads_allowed_on);
                if let Some(v) = self.active_view() {
                    let _ = v.reload();
                }
                self.render();
            }
            ChromeMsg::OpenSettings => self.open_internal("settings"),
            ChromeMsg::OpenPrivate => self.open_private_window(),
            ChromeMsg::OpenBookmarks => self.open_internal("bookmarks"),
            ChromeMsg::OpenDownloads => self.open_internal("downloads"),
            ChromeMsg::OpenProfiles => self.open_internal("accounts"),
            ChromeMsg::OpenHistory => self.open_internal("history"),
            ChromeMsg::OpenTor => {
                if self.tor.is_some() {
                    self.restart(); // a new Tor identity: fresh Tor, fresh window, nothing kept
                } else {
                    self.open_tor_window();
                }
            }
            ChromeMsg::Suggest { text, full, seq, x, y, w } => self.on_suggest(text, full, seq, (x, y, w)),
            ChromeMsg::SuggestSelect { index } => self.on_suggest_select(index),
            ChromeMsg::SuggestHide => self.hide_suggestions(),
            ChromeMsg::SuggestPick { index } => self.on_suggest_pick(index),
            ChromeMsg::SuggestReady => self.on_suggest_ready(),
            ChromeMsg::Open { url, tab } => {
                if is_web_url(&url) {
                    self.go(&url, tab);
                }
            }
        }
    }

    // --- TrilogyWB's own pages ------------------------------------------------------------

    fn send_page(&self, tab: u32, value: Value) {
        if let Some(t) = self.views.get(&tab) {
            let _ = t.view.evaluate_script(&to_page_call("twbReceive", &value));
        }
    }

    fn toast(&self, tab: u32, text: &str) {
        self.send_page(tab, json!({"kind": "toast", "text": text}));
    }

    fn pages_showing(&self, page: &str) -> Vec<u32> {
        self.list.iter().filter(|t| internal_page(&t.url) == Some(page)).map(|t| t.id).collect()
    }

    fn filters_json(&self) -> Value {
        let dir = paths::filters_dir();
        let updated = blocker::lists_updated(&dir).and_then(|t| SystemTime::now().duration_since(t).ok()).map(|age| {
            match age.as_secs() / 86_400 {
                0 => "today".to_string(),
                1 => "yesterday".to_string(),
                n => format!("{n} days ago"),
            }
        });
        json!({
            "rules": self.blocker.borrow().rules(),
            "updated": updated,
            "status": self.filter_status,
            "busy": self.filters_busy,
        })
    }

    fn tell_settings_pages(&self) {
        for id in self.pages_showing("settings") {
            self.send_page(id, json!({"kind": "filters", "filters": self.filters_json()}));
        }
    }

    fn installed_extensions(&self) -> Value {
        json!(extensions::installed(&paths::extensions_dir()))
    }

    fn page_init(&self, page: &str) -> Value {
        match page {
            "settings" => json!({
                "kind": "init",
                "settings": self.settings,
                "defaultSearches": config::default_searches(),
                "engines": config::search_engines(),
                "filters": self.filters_json(),
                "extensions": self.installed_extensions(),
                "history": self.history.page_count(),
                "version": VERSION,
                "dataDir": paths::data_dir().display().to_string(),
                "dnsPending": self.net_pending(),
                "relay": self.relay_json(),
                "crashLog": crash::log_file().display().to_string(),
                "profile": paths::profile_name(),
                "profiles": Profiles::load(&paths::profiles_file()).all(),
                "themes": config::THEMES.iter().map(|(k, n)| json!({"id": k, "name": n})).collect::<Vec<_>>(),
                "theme": self.theme(),
                "sleepChoices": config::TAB_SLEEP_CHOICES,
                "tor": self.tor.is_some(),
                "private": paths::is_private(),
                "defaultBrowser": self.default_browser_json(),
                "idm": fast::idm_exe().is_some(),
            }),
            "bookmarks" => json!({"kind": "init", "bookmarks": self.bookmarks.items, "theme": self.theme()}),
            "downloads" => json!({"kind": "init", "downloads": self.downloads.items, "theme": self.theme(), "private": self.private}),
            "history" => json!({"kind": "init", "theme": self.theme(), "private": self.private}),
            "accounts" => json!({"kind": "init", "profile": paths::profile_name(), "profiles": Profiles::load(&paths::profiles_file()).all(),
                "theme": self.theme(), "private": self.private}),
            _ => json!({"kind": "init", "settings": self.settings, "engines": config::search_engines(), "tor": self.tor_json(), "private": paths::is_private(),
                "theme": self.theme(), "themes": config::THEMES.iter().map(|(k, n)| json!({"id": k, "name": n})).collect::<Vec<_>>()}),
        }
    }

    /// Pages were taken out of the history: save it, and show the History pages again.
    fn history_changed(&mut self) {
        if !self.private {
            self.history.take_dirty();
            let _ = self.history.save(&paths::history_file());
        }
        for tab in self.pages_showing("history") {
            self.send_page(tab, json!({"kind": "historyChanged"}));
        }
        self.render();
    }

    fn bookmarks_changed(&mut self) {
        let _ = self.bookmarks.save(&paths::bookmarks_file());
        for id in self.pages_showing("bookmarks") {
            self.send_page(id, json!({"kind": "bookmarks", "bookmarks": self.bookmarks.items}));
        }
        self.layout();
        self.render();
    }

    fn import_bookmarks(&mut self, tab: u32, found: Vec<bookmarks::Bookmark>, from: &str) {
        let total = found.len();
        let added = self.bookmarks.merge(found);
        self.bookmarks_changed();
        let text = match (total, added) {
            (0, _) => format!("No bookmarks found in {from}"),
            (_, 0) => format!("All {total} bookmarks from {from} were already here"),
            (_, n) => format!("Added {n} bookmarks from {from}"),
        };
        self.toast(tab, &text);
    }

    fn on_page(&mut self, tab: u32, page: &'static str, msg: PageMsg) {
        match msg {
            PageMsg::Hello => self.send_page(tab, self.page_init(page)),
            PageMsg::HistoryQuery { text, offset, limit } => {
                if page != "history" {
                    return;
                }
                let limit = if limit == 0 { 150 } else { limit.min(2000) };
                let (items, more) = self.history.search(&text, offset, limit);
                let answer = json!({"kind": "visits", "text": text, "offset": offset, "items": items, "more": more});
                self.send_page(tab, answer);
            }
            PageMsg::RemoveVisits { ids } => {
                if page != "history" {
                    return;
                }
                if self.history.remove(&ids) > 0 {
                    self.history_changed();
                }
            }
            PageMsg::Open { url, tab: new_tab } => {
                if let Some(url) = resolve(&url, &[], "").filter(|u| is_web_url(u) || internal_page(u).is_some()) {
                    self.go(&url, new_tab);
                }
            }
            PageMsg::Search { keyword, query } => {
                let all = self.settings.all_searches();
                let search = all.iter().find(|s| !keyword.is_empty() && s.keyword == keyword);
                let url = match search {
                    Some(s) => Some(search_url(&s.url, &query)),
                    None => resolve(&query, &self.settings.all_searches(), &self.settings.search_engine),
                };
                if let Some(url) = url {
                    self.go(&url, false);
                }
            }
            PageMsg::SaveSettings { settings } => {
                if page != "settings" && page != "start" {
                    return;
                }
                let mut new = settings.cleaned();
                // set only by the default browser button
                new.default_browser = self.settings.default_browser;
                let restart = new.extensions != self.settings.extensions || new.restart_key() != self.net_running;
                self.settings = new;
                let saved = self.settings.save(&paths::settings_file()).is_ok();
                self.blocker.borrow_mut().set_policy(self.settings.adblock, &self.settings.ads_allowed_on);
                win::set_download_mode(&self.settings.download_with);
                self.layout();
                self.render();
                if page == "settings" {
                    self.send_page(tab, json!({"kind": "saved", "restart": restart, "dnsPending": self.net_pending()}));
                    self.toast(tab, if !saved { "Couldn't save the settings" } else if restart { "Saved. Restart TrilogyWB to use the change." } else { "Settings saved" });
                }
            }
            PageMsg::ImportBrowsers => {
                let roaming: std::path::PathBuf = std::env::var_os("APPDATA").map(Into::into).unwrap_or_default();
                let files = bookmarks::browser_bookmark_files(&local_app_data(), &roaming);
                let mut found = Vec::new();
                let mut names: Vec<String> = Vec::new();
                for (name, file, format) in &files {
                    if let Ok(list) = bookmarks::read_browser_file(file, *format) {
                        found.extend(list);
                        let browser = name.split(" (").next().unwrap_or(name).to_string();
                        if !names.contains(&browser) {
                            names.push(browser);
                        }
                    }
                }
                if names.is_empty() {
                    self.toast(tab, "No other browser's bookmarks were found on this PC. Use \"Import a bookmarks file\" instead.");
                } else {
                    self.import_bookmarks(tab, found, &names.join(", "));
                }
            }
            PageMsg::ImportFile => {
                let file = rfd::FileDialog::new()
                    .set_title("Choose the bookmarks file exported from your browser")
                    .add_filter("Bookmarks file", &["html", "htm"])
                    .set_parent(&self.window)
                    .pick_file();
                if let Some(file) = file {
                    match std::fs::read(&file) {
                        Ok(bytes) => {
                            let text = String::from_utf8_lossy(&bytes);
                            let found = bookmarks::parse_html(&text);
                            self.import_bookmarks(tab, found, "the file");
                        }
                        Err(_) => self.toast(tab, "Couldn't read that file"),
                    }
                }
            }
            PageMsg::RemoveBookmark { url } => {
                if self.bookmarks.remove(&url) {
                    self.bookmarks_changed();
                }
            }
            PageMsg::AddBookmark { title, url, folder } => {
                if self.bookmarks.add(&title, &url, &folder) {
                    self.bookmarks_changed();
                }
            }
            PageMsg::UpdateFilters => self.start_filters(true),
            PageMsg::ClearHistory => {
                self.history.clear();
                self.history_changed();
                self.send_page(tab, json!({"kind": "history"}));
                self.toast(tab, "Address suggestions cleared");
                self.render();
            }
            PageMsg::ClearData { range, history, cookies, cache, passwords, autofill } => {
                let since = trilogywb::history::range_start(&range, trilogywb::history::now());
                if history {
                    match since {
                        Some(t) => self.history.clear_since(t),
                        None => self.history.clear(),
                    }
                    self.history_changed();
                }
                let kinds = win::ClearKinds { history, cookies, cache, passwords, autofill };
                let proxy = self.proxy.clone();
                let started = self.views.get(&tab).map(|t| {
                    win::clear_data(&t.view, &kinds, since, move |ok| {
                        let _ = proxy.send_event(UserEvent::DataCleared { tab, ok });
                    })
                });
                if started != Some(true) {
                    // an old browser engine: at least the address suggestions are gone
                    self.send_page(tab, json!({"kind": "cleared", "ok": history, "history": self.history.page_count()}));
                    self.toast(tab, if history { "Only the history could be cleared on this version of Windows" } else { "This version of the browser engine can't clear that" });
                }
                self.render();
            }
            PageMsg::ClearCache => {
                let proxy = self.proxy.clone();
                let started = self.views.get(&tab).map(|t| {
                    win::clear_cache(&t.view, move |ok| {
                        let _ = proxy.send_event(UserEvent::CacheCleared { tab, ok });
                    })
                });
                if started != Some(true) {
                    self.toast(tab, "This version of the browser engine can't clear the cache");
                }
            }
            PageMsg::ScanExtensions => {
                let chrome = local_app_data().join("Google").join("Chrome").join("User Data");
                self.scanned = extensions::scan_chrome(&chrome);
                self.send_page(tab, json!({"kind": "scan", "found": self.scanned}));
            }
            PageMsg::AddExtensions { ids } => {
                let dir = paths::extensions_dir();
                let mut copied = 0;
                for ext in self.scanned.iter().filter(|e| ids.contains(&e.id)) {
                    if extensions::install(ext, &dir).is_ok() {
                        copied += 1;
                    }
                }
                if copied > 0 && !self.settings.extensions {
                    self.settings.extensions = true;
                    let _ = self.settings.save(&paths::settings_file());
                }
                self.send_page(tab, json!({"kind": "extensions", "extensions": self.installed_extensions(), "restart": copied > 0}));
                self.toast(tab, &format!("Copied {copied} extensions. Restart TrilogyWB to load them."));
            }
            PageMsg::RemoveExtension { id } => {
                let dir = paths::extensions_dir();
                let name = extensions::installed(&dir).into_iter().find(|e| e.id == id).map(|e| e.name);
                if let Some(name) = name {
                    win::remove_extension(&self.ui, &name);
                }
                let ok = extensions::uninstall(&id, &dir).is_ok();
                self.send_page(tab, json!({"kind": "extensions", "extensions": self.installed_extensions(), "restart": ok}));
            }
            PageMsg::Restart => {
                if page == "settings" {
                    self.restart();
                }
            }
            PageMsg::OpenProfile { .. } | PageMsg::AddProfile { .. } | PageMsg::RemoveProfile { .. } => {
                if page == "settings" || page == "accounts" {
                    self.on_profile_msg(tab, msg);
                }
            }
            PageMsg::OpenTor => self.open_tor_window(),
            PageMsg::OpenPrivate => self.open_private_window(),
            PageMsg::MakeDefault => {
                if page != "settings" {
                    return;
                }
                let result = default_browser::register();
                crash::step(&format!("default browser registration: {result:?}"));
                if let Err(e) = &result {
                    crash::log(&format!("couldn't register TrilogyWB as a browser: {e}"));
                }
                let registered = result.is_ok();
                if registered && !self.settings.default_browser {
                    self.settings.default_browser = true;
                    let _ = self.settings.save(&paths::settings_file());
                }
                let opened = registered && default_browser::open_windows_choice();
                let mut info = self.default_browser_json();
                info["error"] = json!(result.err());
                self.send_page(tab, info);
                self.toast(tab, if !registered {
                    "Couldn't tell Windows about TrilogyWB"
                } else if opened {
                    "Pick TrilogyWB as the web browser in the window that opened"
                } else {
                    "Open Windows Settings, Default apps, and pick TrilogyWB"
                });
            }
            PageMsg::CheckDefault => {
                if page == "settings" {
                    self.send_page(tab, self.default_browser_json());
                }
            }
            PageMsg::NewTorIdentity => {
                if self.tor.is_some() {
                    self.restart();
                }
            }
            PageMsg::OpenTorBrowser => match tor::find_tor_browser() {
                Some(exe) => {
                    if std::process::Command::new(exe).spawn().is_err() {
                        self.toast(tab, "Couldn't open Tor Browser");
                    }
                }
                None => {
                    self.toast(tab, "Tor Browser isn't installed; opening its download page");
                    self.go("https://www.torproject.org/download/", true);
                }
            },
            PageMsg::DownloadAction { id, action } => {
                if page == "downloads" {
                    self.download_action(tab, id, &action);
                }
            }
            PageMsg::ClearDownloads => {
                if page == "downloads" {
                    self.downloads.clear_finished();
                    self.downloads_changed(true);
                }
            }
            PageMsg::OpenDownloadsFolder => {
                if page == "downloads" && !win::open_downloads_folder() {
                    self.toast(tab, "Couldn't open the Downloads folder");
                }
            }
            PageMsg::TorBridge { kind } => {
                if trilogywb::tor::BRIDGES.iter().any(|(k, _)| *k == kind) {
                    tor::set_bridge(&kind);
                    if self.tor.is_some() {
                        self.restart();
                    }
                }
            }
            PageMsg::TestDns => {
                if page != "settings" {
                    return;
                }
                let service = config::CLOUDFLARE_DOH.to_string();
                let px = self.proxy.clone();
                std::thread::spawn(move || {
                    let _ = px.send_event(UserEvent::DnsTested { tab, text: net::test(&service) });
                });
            }
        }
    }

    fn restart(&mut self) {
        self.save_all();
        let which = if self.tor.is_some() {
            "--tor".to_string()
        } else if paths::is_private() {
            "--private".to_string()
        } else {
            format!("--profile={}", paths::profile_name())
        };
        if let Ok(exe) = std::env::current_exe()
            && std::process::Command::new(exe).arg("--restarted").arg(which).spawn().is_ok() {
                self.exit = true;
            }
    }

    /// The colour theme of TrilogyWB's own look; a Tor window always has the Tor colours.
    fn theme(&self) -> String {
        if self.tor.is_some() {
            "tor".into()
        } else if paths::is_private() {
            "private".into()
        } else {
            self.settings.theme.clone()
        }
    }

    // --- Tor -------------------------------------------------------------------------------

    fn open_private_window(&mut self) {
        if let Ok(exe) = std::env::current_exe() {
            let _ = std::process::Command::new(exe).arg("--private").spawn();
        }
    }

    /// Opens links another program handed over, each in a new tab, and brings the window forward.
    fn open_links(&mut self, links: Vec<String>) {
        let (onion, web): (Vec<String>, Vec<String>) = links.into_iter().partition(|l| launch::is_onion(l));
        if !onion.is_empty() {
            open_tor_window_with(&onion);
        }
        let searches = self.settings.all_searches();
        let urls: Vec<String> = web.iter().filter_map(|l| resolve(l, &searches, &self.settings.search_engine)).collect();
        if urls.is_empty() && onion.is_empty() {
            self.new_tab(&start_url(), None, true);
        }
        for url in &urls {
            self.new_tab(url, None, true);
        }
        if !urls.is_empty() || onion.is_empty() {
            self.window.set_minimized(false);
            self.window.set_visible(true);
            self.window.set_focus();
        }
    }

    fn default_browser_json(&self) -> Value {
        json!({"kind": "defaultBrowser", "isDefault": default_browser::is_default(), "registered": default_browser::is_registered(),
            "asked": self.settings.default_browser, "exe": std::env::current_exe().map(|p| p.display().to_string()).unwrap_or_default()})
    }

    fn open_tor_window(&mut self) {
        if let Ok(exe) = std::env::current_exe() {
            let _ = std::process::Command::new(exe).arg("--tor").spawn();
        }
    }

    fn tor_json(&self) -> Value {
        match &self.tor {
            Some(t) => json!({"pct": t.pct, "text": t.text, "state": t.state, "bridge": tor::bridge(),
                "bridges": trilogywb::tor::BRIDGES.iter().map(|(k, n)| json!({"kind": k, "name": n})).collect::<Vec<_>>()}),
            None => Value::Null,
        }
    }

    fn on_tor(&mut self, pct: u8, text: String, state: String) {
        let Some(t) = self.tor.as_mut() else { return };
        let became_ready = state == "ready" && t.state != "ready";
        t.pct = pct;
        t.text = text;
        t.state = state;
        let status = json!({"kind": "tor", "tor": self.tor_json()});
        for id in self.pages_showing("start") {
            self.send_page(id, status.clone());
        }
        if became_ready {
            // pages asked for before Tor was ready couldn't load; try them again
            for (id, tab) in &self.views {
                let url = tab.shared.page_url.borrow().clone();
                if is_web_url(&url) && self.list.get(*id).is_some() {
                    let _ = tab.view.reload();
                }
            }
        }
        self.render();
    }

    fn profiles_json(&self) -> Value {
        json!({"kind": "profiles", "profile": paths::profile_name(), "profiles": Profiles::load(&paths::profiles_file()).all()})
    }

    fn on_profile_msg(&mut self, tab: u32, msg: PageMsg) {
        let file = paths::profiles_file();
        let mut profiles = Profiles::load(&file);
        match msg {
            PageMsg::OpenProfile { name } => {
                if name == paths::profile_name() {
                    self.toast(tab, "You're using this profile now");
                } else if profiles.contains(&name) {
                    let opened = std::env::current_exe()
                        .and_then(|exe| std::process::Command::new(exe).arg(format!("--profile={name}")).spawn())
                        .is_ok();
                    self.toast(tab, if opened { "Opening the profile in a new window" } else { "Couldn't open the profile" });
                }
            }
            PageMsg::AddProfile { name } => match profiles.add(&name) {
                Ok(name) => {
                    if profiles.save(&file).is_ok() {
                        let _ = std::env::current_exe()
                            .and_then(|exe| std::process::Command::new(exe).arg(format!("--profile={name}")).spawn());
                        self.toast(tab, &format!("Added {name}. It opens in a new window, where you can sign in."));
                    } else {
                        self.toast(tab, "Couldn't save the profile");
                    }
                }
                Err(why) => self.toast(tab, &why),
            },
            PageMsg::RemoveProfile { name } => {
                if name == paths::profile_name() {
                    self.toast(tab, "Switch to another profile before removing this one");
                } else if profiles.remove(&name) && profiles.save(&file).is_ok() {
                    let gone = std::fs::remove_dir_all(paths::profile_root(&name)).is_ok();
                    self.toast(tab, if gone { "Profile removed" } else { "Profile removed. Close its window to free its files." });
                }
            }
            _ => {}
        }
        let all = self.profiles_json();
        for id in self.pages_showing("settings").into_iter().chain(self.pages_showing("accounts")) {
            self.send_page(id, all.clone());
        }
    }

    /// Whether network settings were changed that wait for a restart.
    fn net_pending(&self) -> bool {
        self.settings.restart_key() != self.net_running
    }

    fn relay_json(&self) -> Value {
        match &self.relay {
            Some(r) => {
                let get = |a: &std::sync::atomic::AtomicU64| a.load(std::sync::atomic::Ordering::Relaxed);
                json!({
                    "on": true,
                    "connections": get(&r.stats.connections),
                    "lookupsFailed": get(&r.stats.lookups_failed),
                    "connectsFailed": get(&r.stats.connects_failed),
                })
            }
            None => json!({"on": false}),
        }
    }

    fn on_process_failed(&mut self, tab: Option<u32>, browser: bool, page: bool, text: &str) {
        let place = match tab {
            Some(id) => {
                let url = self.views.get(&id).map(|t| t.shared.page_url.borrow().clone()).unwrap_or_default();
                format!("tab {id} ({})", urlbar::display_url(&url))
            }
            None => "tab strip".into(),
        };
        crash::log(&format!("{text} in the {place}"));
        if browser {
            // The browser part of WebView2 is gone; every page with it. Start fresh.
            if !self.exit {
                message_box("A part of TrilogyWB stopped working, so it will open again.\n\nWhat happened was written to crash.log in TrilogyWB's data folder.");
                self.restart();
            }
            return;
        }
        if !page {
            return;
        }
        let key = tab.unwrap_or(0);
        // bring the page back, but not over and over if it keeps stopping
        if self.revived.get(&key).is_some_and(|t| t.elapsed() < Duration::from_secs(20)) {
            return;
        }
        self.revived.insert(key, Instant::now());
        match tab {
            Some(id) => {
                if let Some(t) = self.views.get(&id) {
                    let _ = t.view.reload();
                }
                self.toast(id, "This page stopped working and was loaded again");
            }
            None => {
                let _ = self.ui.reload();
                self.ui_ready = false;
            }
        }
    }

    fn on_cosmetic(&self, tab: u32, page_url: &str, mut classes: Vec<String>, mut ids: Vec<String>, first: bool) {
        if !self.settings.adblock {
            return;
        }
        classes.truncate(5000);
        ids.truncate(5000);
        let css = self.blocker.borrow().cosmetic_css(page_url, &classes, &ids, first);
        if css.is_empty() {
            return;
        }
        if let Some(t) = self.views.get(&tab) {
            let _ = t.view.evaluate_script(&to_page_call("__twbCosmetic", &json!(css)));
        }
    }

    // --- filter lists ----------------------------------------------------------------------

    fn start_filters(&mut self, force: bool) {
        if self.filters_busy {
            return;
        }
        self.filters_busy = true;
        let proxy = self.proxy.clone();
        std::thread::spawn(move || {
            let dir = paths::filters_dir();
            let build = |lists: &[String]| {
                let mut all: Vec<&str> = vec![blocker::BUILTIN_LIST];
                all.extend(lists.iter().map(String::as_str));
                Box::new(Blocker::from_lists(&all))
            };
            let cached = blocker::cached_lists(&dir);
            if !cached.is_empty() {
                let _ = proxy.send_event(UserEvent::Engine(build(&cached)));
            }
            let mut text = String::new();
            // a Tor window downloads nothing outside Tor; it uses the lists the main window got
            if !paths::is_tor() && (force || blocker::needs_refresh(&dir, SystemTime::now())) {
                let _ = proxy.send_event(UserEvent::FilterStatus { text: "downloading the lists…".into(), done: false });
                let ok = blocker::refresh_lists(&dir, win::download);
                if ok > 0 {
                    let _ = proxy.send_event(UserEvent::Engine(build(&blocker::cached_lists(&dir))));
                }
                text = match ok {
                    n if n == blocker::SOURCES.len() => String::new(),
                    0 => "couldn't download the lists (no internet?), will try again next start".into(),
                    n => format!("{} of {} lists couldn't be downloaded", blocker::SOURCES.len() - n, blocker::SOURCES.len()),
                };
            }
            let _ = proxy.send_event(UserEvent::FilterStatus { text, done: true });
        });
    }

    // --- saving ----------------------------------------------------------------------------

    fn save_session(&self) {
        let tabs: Vec<String> = self.list.iter().map(|t| t.url.clone()).collect();
        let active = self.list.active().and_then(|id| self.list.ids().iter().position(|i| *i == id)).unwrap_or(0);
        let _ = Session { tabs, active }.save(&paths::session_file());
    }

    // --- downloads ------------------------------------------------------------------------------

    fn download_started(&mut self, id: u32, path: String, url: String, total: Option<u64>) {
        let name = downloads::file_name(&path);
        let started = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        self.downloads.add(Download {
            id,
            name: name.clone(),
            path,
            url,
            received: 0,
            total,
            state: downloads::State::InProgress,
            paused: false,
            error: String::new(),
            started,
            fast: false,
        });
        if let Some(tab) = self.list.active() {
            self.toast(tab, &format!("Downloading {name}"));
        }
        self.downloads_changed(true);
    }

    fn download_state(&mut self, id: u32, state: downloads::State, paused: bool, error: String, received: u64, path: String) {
        if state != downloads::State::InProgress || paused {
            self.fast.remove(&id);
        }
        let Some(d) = self.downloads.get_mut(id) else { return };
        let finished_now = d.state == downloads::State::InProgress && state == downloads::State::Done;
        d.state = state;
        d.paused = paused;
        d.error = error;
        if received > 0 {
            d.received = received;
        }
        if state == downloads::State::Done {
            d.total = Some(d.received.max(d.total.unwrap_or(0)));
        }
        if !path.is_empty() && path != d.path {
            d.name = downloads::file_name(&path);
            d.path = path;
        }
        let name = d.name.clone();
        if finished_now && let Some(tab) = self.list.active() {
            self.toast(tab, &format!("{name} downloaded"));
        }
        self.downloads_changed(true);
    }

    fn download_action(&mut self, tab: u32, id: u32, action: &str) {
        if self.fast_action(tab, id, action) {
            return;
        }
        let Some(d) = self.downloads.get(id).cloned() else { return };
        match action {
            "open" => {
                if !win::open_file(&d.path) {
                    self.toast(tab, "The file was moved or deleted");
                }
            }
            "show" => {
                if !win::show_in_folder(&d.path) {
                    self.toast(tab, "The folder is gone");
                }
            }
            "pause" | "resume" | "cancel" => {
                if win::control_download(id, action)
                    && let Some(d) = self.downloads.get_mut(id) {
                        d.paused = action == "pause";
                        if action == "cancel" {
                            d.state = downloads::State::Cancelled;
                        }
                        self.downloads_changed(true);
                    }
            }
            "retry" => {
                // goes on where it stopped when it can; otherwise asks the site again
                if !win::control_download(id, "retry") && is_web_url(&d.url) {
                    self.downloads.remove(id);
                    self.downloads_changed(true);
                    if let Some(t) = self.views.get(&tab) {
                        let _ = t.view.load_url(&d.url);
                    }
                }
            }
            "remove" if self.downloads.remove(id) => self.downloads_changed(true),
            _ => {}
        }
    }

    /// Tells the Downloads pages and the toolbar button; `save` also writes the list down.
    fn downloads_changed(&mut self, save: bool) {
        if save && !self.private {
            let _ = self.downloads.save(&paths::downloads_file());
        }
        let pages = self.pages_showing("downloads");
        if !pages.is_empty() {
            let value = json!({"kind": "downloads", "downloads": self.downloads.items});
            for id in pages {
                self.send_page(id, value.clone());
            }
        }
        self.render_downloads();
    }

    /// The downloads button: shown once there is a download, with a ring while files download.
    fn render_downloads(&mut self) {
        if !self.ui_ready {
            return;
        }
        let script = to_page_call("twbDownloads", &json!(self.downloads.summary()));
        if script != self.last_downloads {
            let _ = self.ui.evaluate_script(&script);
            self.last_downloads = script;
        }
    }

    fn save_all(&self) {
        if let Some(l) = &self.listening {
            l.stop();
        }
        self.save_session();
        let _ = self.history.save(&paths::history_file());
        if !self.private {
            let _ = self.downloads.save(&paths::downloads_file());
        }
        // a private window doesn't write down the sites it looked up
        if self.relay.is_some() && !self.private {
            net::save_cache();
        }
    }
}
