//! The WebView2 features that wry doesn't cover: blocking requests, following the page's
//! address, back/forward state, sound, icons, video full screen, keyboard shortcuts,
//! password saving, clearing the cache, extensions, and downloading the filter lists.

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicU8, Ordering};
use std::time::{Duration, Instant};

use tao::event_loop::EventLoopProxy;
use webview2_com::Microsoft::Web::WebView2::Win32::*;
use webview2_com::*;
use windows::Win32::UI::Input::KeyboardAndMouse::{GetKeyState, VK_CONTROL, VK_MENU, VK_SHIFT};
use windows::core::{HSTRING, Interface, PWSTR, w};
use wry::{WebView, WebViewExtWindows};

use trilogywb::blocker::Blocker;
use trilogywb::downloads::{self, State as DownloadState};

use super::{Shortcut, UserEvent};

/// Lets the TrilogyWB window that gets this process's links come to the front.
pub fn allow_foreground() {
    use windows::Win32::UI::WindowsAndMessaging::{ASFW_ANY, AllowSetForegroundWindow};
    unsafe {
        let _ = AllowSetForegroundWindow(ASFW_ANY);
    }
}

/// What a tab's WebView2 events share with the program.
#[derive(Default)]
pub struct TabShared {
    /// The address of the page in the tab, used to judge its requests.
    pub page_url: RefCell<String>,
    /// Ads and trackers blocked on this page.
    pub blocked: Cell<u32>,
    /// A `Blocked` message is already on its way, so another isn't needed.
    pub notified: Cell<bool>,
}

fn pwstr(f: impl FnOnce(*mut PWSTR) -> windows::core::Result<()>) -> String {
    let mut p = PWSTR::null();
    if f(&mut p).is_ok() { take_pwstr(p) } else { String::new() }
}

/// The kinds of request the ad blocker checks.
const CHECKED_CONTEXTS: [COREWEBVIEW2_WEB_RESOURCE_CONTEXT; 9] = [
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_DOCUMENT,
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_SCRIPT,
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_XML_HTTP_REQUEST,
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_FETCH,
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_PING,
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_WEBSOCKET,
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_EVENT_SOURCE,
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_SIGNED_EXCHANGE,
    COREWEBVIEW2_WEB_RESOURCE_CONTEXT_OTHER,
];

fn resource_type(context: COREWEBVIEW2_WEB_RESOURCE_CONTEXT) -> &'static str {
    match context {
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_DOCUMENT => "document",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_STYLESHEET => "stylesheet",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_IMAGE => "image",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_MEDIA => "media",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_FONT => "font",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_SCRIPT => "script",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_XML_HTTP_REQUEST | COREWEBVIEW2_WEB_RESOURCE_CONTEXT_FETCH => "xhr",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_WEBSOCKET => "websocket",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_PING => "ping",
        _ => "other",
    }
}

/// Hooks a new tab up: request blocking, page state events, shortcuts and password saving.
pub fn setup_tab(
    view: &WebView,
    id: u32,
    shared: Rc<TabShared>,
    blocker: Rc<RefCell<Blocker>>,
    proxy: EventLoopProxy<UserEvent>,
    safe_browsing: bool,
    private: bool,
) -> windows::core::Result<()> {
    let webview = view.webview();
    let env = view.environment();
    let mut token = 0i64;
    watch_crashes(view, Some(id), proxy.clone());
    unsafe {
        let settings = webview.Settings()?;
        // Microsoft's warnings for dangerous sites and downloads (SmartScreen), when wanted
        if let Ok(s8) = settings.cast::<ICoreWebView2Settings8>() {
            let _ = s8.SetIsReputationCheckingRequired(safe_browsing);
        }
        // show the link address at the bottom when pointing at a link, like Chrome
        let _ = settings.SetIsStatusBarEnabled(true);
        if let Ok(s4) = settings.cast::<ICoreWebView2Settings4>() {
            // a Tor or private window remembers nothing it is told
            let _ = s4.SetIsPasswordAutosaveEnabled(!private);
            let _ = s4.SetIsGeneralAutofillEnabled(!private);
        }
        if private {
            // trackers blocked as strictly as the engine can (Edge's "Strict" tracking prevention)
            if let Ok(p3) = view_profile(&webview).and_then(|p| p.cast::<ICoreWebView2Profile3>()) {
                let _ = p3.SetPreferredTrackingPreventionLevel(COREWEBVIEW2_TRACKING_PREVENTION_LEVEL_STRICT);
            }
            // no camera, microphone, location, notifications or anything else a site asks for
            webview.add_PermissionRequested(
                &PermissionRequestedEventHandler::create(Box::new(|_, args| {
                    if let Some(args) = args {
                        args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY)?;
                    }
                    Ok(())
                })),
                &mut token,
            )?;
        }

        // Every request the blocker looks at waits for this window's main thread, so only the
        // kinds that carry ads and trackers are checked (pages, frames, scripts, XHR/fetch,
        // pings, sockets). Pictures, video, fonts and style sheets go straight through, which
        // keeps busy pages and video smooth; ad pictures go with the frames and scripts that
        // load them, and cosmetic filtering hides what is left.
        let w22 = webview.cast::<ICoreWebView2_22>().ok();
        for context in CHECKED_CONTEXTS {
            match &w22 {
                Some(w22) => w22.AddWebResourceRequestedFilterWithRequestSourceKinds(
                    w!("*"),
                    context,
                    COREWEBVIEW2_WEB_RESOURCE_REQUEST_SOURCE_KINDS_ALL,
                )?,
                None => webview.AddWebResourceRequestedFilter(w!("*"), context)?,
            }
        }
        let (sh, bl, px) = (shared.clone(), blocker.clone(), proxy.clone());
        webview.add_WebResourceRequested(
            &WebResourceRequestedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let request = args.Request()?;
                let uri = pwstr(|p| request.Uri(p));
                let mut context = COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL;
                args.ResourceContext(&mut context)?;
                let kind = resource_type(context);
                let page = sh.page_url.borrow().clone();
                if kind == "document" && uri == page {
                    return Ok(()); // the page itself
                }
                let Ok(blocker) = bl.try_borrow() else { return Ok(()) };
                if blocker.should_block(&uri, &page, kind) {
                    let response = env.CreateWebResourceResponse(None, 403, w!("Blocked by TrilogyWB"), w!(""))?;
                    args.SetResponse(&response)?;
                    sh.blocked.set(sh.blocked.get() + 1);
                    if !sh.notified.replace(true) {
                        let _ = px.send_event(UserEvent::Blocked(id));
                    }
                }
                Ok(())
            })),
            &mut token,
        )?;

        let (sh, px) = (shared.clone(), proxy.clone());
        webview.add_NavigationStarting(
            &NavigationStartingEventHandler::create(Box::new(move |_, args| {
                if let Some(args) = args {
                    let uri = pwstr(|p| args.Uri(p));
                    // an onion site only opens through Tor: hand it to a Tor window
                    if !trilogywb::paths::is_tor() && trilogywb::launch::is_onion(&uri) {
                        args.SetCancel(true)?;
                        let _ = px.send_event(UserEvent::OpenInTor(vec![uri]));
                        return Ok(());
                    }
                    *sh.page_url.borrow_mut() = uri;
                    sh.blocked.set(0);
                    let _ = px.send_event(UserEvent::State(id));
                }
                Ok(())
            })),
            &mut token,
        )?;

        let (sh, px) = (shared.clone(), proxy.clone());
        webview.add_SourceChanged(
            &SourceChangedEventHandler::create(Box::new(move |sender, _| {
                if let Some(sender) = sender {
                    let source = pwstr(|p| sender.Source(p));
                    if !source.is_empty() {
                        *sh.page_url.borrow_mut() = source;
                    }
                }
                let _ = px.send_event(UserEvent::State(id));
                Ok(())
            })),
            &mut token,
        )?;

        let px = proxy.clone();
        webview.add_HistoryChanged(
            &HistoryChangedEventHandler::create(Box::new(move |_, _| {
                let _ = px.send_event(UserEvent::State(id));
                Ok(())
            })),
            &mut token,
        )?;

        let px = proxy.clone();
        webview.add_ContainsFullScreenElementChanged(
            &ContainsFullScreenElementChangedEventHandler::create(Box::new(move |sender, _| {
                if let Some(sender) = sender {
                    let mut full = windows::core::BOOL::default();
                    sender.ContainsFullScreenElement(&mut full)?;
                    let _ = px.send_event(UserEvent::Fullscreen(id, full.as_bool()));
                }
                Ok(())
            })),
            &mut token,
        )?;

        if let Ok(w15) = webview.cast::<ICoreWebView2_15>() {
            let px = proxy.clone();
            let _ = w15.add_FaviconChanged(
                &FaviconChangedEventHandler::create(Box::new(move |_, _| {
                    let _ = px.send_event(UserEvent::State(id));
                    Ok(())
                })),
                &mut token,
            );
        }
        if let Ok(w8) = webview.cast::<ICoreWebView2_8>() {
            let px = proxy.clone();
            let _ = w8.add_IsDocumentPlayingAudioChanged(
                &IsDocumentPlayingAudioChangedEventHandler::create(Box::new(move |_, _| {
                    let _ = px.send_event(UserEvent::State(id));
                    Ok(())
                })),
                &mut token,
            );
        }
    }
    watch_downloads(&webview, proxy.clone(), !private);
    hook_shortcuts(view, proxy)
}

// --- downloads ---------------------------------------------------------------------------------

thread_local! {
    /// The downloads still running, so the Downloads page can pause, resume or cancel them.
    /// Kept on the window's thread, where WebView2 calls back.
    static DOWNLOADS: RefCell<HashMap<u32, ICoreWebView2DownloadOperation>> = RefCell::new(HashMap::new());
    static NEXT_DOWNLOAD: Cell<u32> = const { Cell::new(1) };
}

/// The id the next download gets; set from the saved list so ids never repeat.
pub fn set_next_download_id(id: u32) {
    NEXT_DOWNLOAD.with(|n| n.set(id.max(1)));
}

/// The folder Chrome downloads to, when it is not the usual Downloads folder (read once).
fn chrome_folder() -> Option<&'static Path> {
    static DIR: OnceLock<Option<PathBuf>> = OnceLock::new();
    DIR.get_or_init(|| {
        let local = std::env::var_os("LOCALAPPDATA")?;
        downloads::chrome_download_dir(Path::new(&local)).filter(|d| d.is_dir())
    })
    .as_deref()
}

fn interrupt_text(reason: COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON) -> &'static str {
    match reason {
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_NO_SPACE => "Disk full",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_ACCESS_DENIED => "Can't save in this folder",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_NAME_TOO_LONG => "File name too long",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_TOO_LARGE => "File too large",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_MALICIOUS => "Blocked: dangerous file",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_BLOCKED_BY_POLICY => "Blocked by Windows",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_SECURITY_CHECK_FAILED => "Blocked by a virus scan",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NETWORK_DISCONNECTED => "Network disconnected",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NETWORK_TIMEOUT
        | COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NETWORK_FAILED
        | COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NETWORK_SERVER_DOWN => "Network error",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_SERVER_FORBIDDEN | COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_SERVER_UNAUTHORIZED => {
            "The site refused it"
        }
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_SERVER_BAD_CONTENT => "File no longer on the site",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_USER_SHUTDOWN => "Interrupted when TrilogyWB closed",
        COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_DOWNLOAD_PROCESS_CRASHED => "Interrupted",
        _ => "Failed",
    }
}

/// How downloads are made (Settings > Downloads): 0 the browser's own downloader, 1 fast, 2 IDM.
static DOWNLOAD_MODE: AtomicU8 = AtomicU8::new(0);

pub fn set_download_mode(mode: &str) {
    DOWNLOAD_MODE.store(
        match mode {
            "fast" => 1,
            "idm" => 2,
            _ => 0,
        },
        Ordering::Relaxed,
    );
}

/// A download held back while TrilogyWB finds out whether it can fetch it faster itself.
struct Pending {
    args: ICoreWebView2DownloadStartingEventArgs,
    op: ICoreWebView2DownloadOperation,
    deferral: ICoreWebView2Deferral,
    path: String,
    url: String,
    total: Option<u64>,
}

thread_local! {
    static PENDING: RefCell<HashMap<u32, Pending>> = RefCell::new(HashMap::new());
}

/// Downloads go to TrilogyWB's own list and toolbar button instead of WebView2's download
/// bubble, into the folder Chrome uses. In a normal window they can instead be fetched over
/// several connections, or given to Internet Download Manager.
fn watch_downloads(webview: &ICoreWebView2, proxy: EventLoopProxy<UserEvent>, plain: bool) {
    let Ok(w4) = webview.cast::<ICoreWebView2_4>() else { return };
    let mut token = 0i64;
    unsafe {
        let _ = w4.add_DownloadStarting(
            &DownloadStartingEventHandler::create(Box::new(move |sender, args| {
                let Some(args) = args else { return Ok(()) };
                let op = args.DownloadOperation()?;
                args.SetHandled(true)?;
                let mut path = pwstr(|p| args.ResultFilePath(p));
                if let Some(dir) = chrome_folder() {
                    let name = downloads::file_name(&path);
                    if !name.is_empty() && Path::new(&path).parent() != Some(dir) {
                        let to = downloads::unique_path(dir, &name, |p| p.exists());
                        if args.SetResultFilePath(&HSTRING::from(to.as_path())).is_ok() {
                            path = to.display().to_string();
                        }
                    }
                }
                let url = pwstr(|p| op.Uri(p));
                let mut total = 0i64;
                let _ = op.TotalBytesToReceive(&mut total);
                let total = (total > 0).then_some(total as u64);
                let web = url.starts_with("https://") || url.starts_with("http://");
                let mode = if plain && web { DOWNLOAD_MODE.load(Ordering::Relaxed) } else { 0 };

                if mode == 2
                    && let Some(exe) = super::fast::idm_exe()
                    && super::fast::send_to_idm(&exe, &url, &path)
                {
                    args.SetCancel(true)?;
                    let _ = proxy.send_event(UserEvent::SentToIdm);
                    return Ok(());
                }

                let id = NEXT_DOWNLOAD.with(|n| {
                    let id = n.get();
                    n.set(id + 1);
                    id
                });
                if mode == 1
                    && total.is_none_or(|t| t >= trilogywb::fastdl::MIN_SIZE)
                    && let Some(sender) = sender
                    && let Ok(deferral) = args.GetDeferral()
                {
                    let referer = pwstr(|p| sender.Source(p));
                    let agent = user_agent(&sender);
                    PENDING.with(|p| p.borrow_mut().insert(id, Pending { args: args.clone(), op: op.clone(), deferral, path: path.clone(), url: url.clone(), total }));
                    let px = proxy.clone();
                    let u = url.clone();
                    let asked = get_cookies(&sender, &url, move |cookie| {
                        let _ = px.send_event(UserEvent::FastAsk { id, url: u, cookie, referer, agent, resume: false });
                    });
                    if asked {
                        return Ok(());
                    }
                    if let Some(p) = PENDING.with(|p| p.borrow_mut().remove(&id)) {
                        adopt(id, op, path, url, total, &proxy)?;
                        let _ = p.deferral.Complete();
                    }
                    return Ok(());
                }
                adopt(id, op, path, url, total, &proxy)
            })),
            &mut token,
        );
    }
}

/// Settles a download held back by [`watch_downloads`]: `fast` leaves it to TrilogyWB's own
/// downloader (and gives back where it goes and its address), otherwise the browser makes it.
pub fn settle_download(id: u32, fast: bool, proxy: &EventLoopProxy<UserEvent>) -> Option<(String, String)> {
    let p = PENDING.with(|p| p.borrow_mut().remove(&id))?;
    unsafe {
        if fast {
            let _ = p.args.SetCancel(true);
            let _ = p.deferral.Complete();
            return Some((p.path, p.url));
        }
        let _ = adopt(id, p.op, p.path, p.url, p.total, proxy);
        let _ = p.deferral.Complete();
    }
    None
}

/// The cookies the page has for `url`, as a Cookie line, passed to `done` later on this thread.
/// `false` when they can't be asked for.
pub fn get_cookies(webview: &ICoreWebView2, url: &str, done: impl FnOnce(String) + 'static) -> bool {
    let Ok(w2) = webview.cast::<ICoreWebView2_2>() else { return false };
    unsafe {
        let Ok(cookies) = w2.CookieManager() else { return false };
        cookies
            .GetCookies(
                &HSTRING::from(url),
                &GetCookiesCompletedHandler::create(Box::new(move |_, list| {
                    let mut line = String::new();
                    if let Some(list) = list {
                        let mut n = 0u32;
                        let _ = list.Count(&mut n);
                        for i in 0..n {
                            let Ok(c) = list.GetValueAtIndex(i) else { continue };
                            let (name, value) = (pwstr(|p| c.Name(p)), pwstr(|p| c.Value(p)));
                            if !line.is_empty() {
                                line.push_str("; ");
                            }
                            line.push_str(&format!("{name}={value}"));
                        }
                    }
                    done(line);
                    Ok(())
                })),
            )
            .is_ok()
    }
}

/// The browser's user agent, so the site sees the same browser.
pub fn user_agent(webview: &ICoreWebView2) -> String {
    unsafe {
        webview.Settings().and_then(|s| s.cast::<ICoreWebView2Settings2>()).map(|s| pwstr(|p| s.UserAgent(p))).unwrap_or_default()
    }
}

/// Puts a download the browser makes on the list, and follows it.
fn adopt(id: u32, op: ICoreWebView2DownloadOperation, path: String, url: String, total: Option<u64>, proxy: &EventLoopProxy<UserEvent>) -> windows::core::Result<()> {
    unsafe {
        let _ = proxy.send_event(UserEvent::DownloadStarted { id, path, url, total });
        let (px, last) = (proxy.clone(), Cell::new(Instant::now()));
        let mut t = 0i64;
        op.add_BytesReceivedChanged(
            &BytesReceivedChangedEventHandler::create(Box::new(move |op, _| {
                let Some(op) = op else { return Ok(()) };
                if last.get().elapsed() < Duration::from_millis(500) {
                    return Ok(());
                }
                last.set(Instant::now());
                let (mut got, mut total) = (0i64, 0i64);
                op.BytesReceived(&mut got)?;
                let _ = op.TotalBytesToReceive(&mut total);
                let total = (total > 0).then_some(total as u64);
                let _ = px.send_event(UserEvent::DownloadProgress { id, received: got.max(0) as u64, total });
                Ok(())
            })),
            &mut t,
        )?;
        let px = proxy.clone();
        op.add_StateChanged(
            &StateChangedEventHandler::create(Box::new(move |op, _| {
                let Some(op) = op else { return Ok(()) };
                let mut state = COREWEBVIEW2_DOWNLOAD_STATE_IN_PROGRESS;
                op.State(&mut state)?;
                let mut got = 0i64;
                let _ = op.BytesReceived(&mut got);
                let path = pwstr(|p| op.ResultFilePath(p));
                let (state, paused, error) = match state {
                    COREWEBVIEW2_DOWNLOAD_STATE_COMPLETED => (DownloadState::Done, false, ""),
                    COREWEBVIEW2_DOWNLOAD_STATE_INTERRUPTED => {
                        let mut reason = COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE;
                        let _ = op.InterruptReason(&mut reason);
                        match reason {
                            COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_USER_PAUSED => (DownloadState::InProgress, true, ""),
                            COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_USER_CANCELED => (DownloadState::Cancelled, false, ""),
                            r => (DownloadState::Failed, false, interrupt_text(r)),
                        }
                    }
                    _ => (DownloadState::InProgress, false, ""),
                };
                if matches!(state, DownloadState::Done | DownloadState::Cancelled) {
                    DOWNLOADS.with(|d| d.borrow_mut().remove(&id));
                }
                let _ = px.send_event(UserEvent::DownloadState { id, state, paused, error: error.into(), received: got.max(0) as u64, path });
                Ok(())
            })),
            &mut t,
        )?;
        DOWNLOADS.with(|d| d.borrow_mut().insert(id, op));
        Ok(())
    }
}

/// Pauses, resumes or cancels a running download. A failed download that can go on from where it
/// stopped is resumed too. `false` when it isn't running here (any more).
pub fn control_download(id: u32, action: &str) -> bool {
    let Some(op) = DOWNLOADS.with(|d| d.borrow().get(&id).cloned()) else { return false };
    unsafe {
        let done = match action {
            "pause" => op.Pause(),
            "resume" | "retry" => {
                let mut can = windows::core::BOOL::default();
                let _ = op.CanResume(&mut can);
                if !can.as_bool() {
                    return false;
                }
                op.Resume()
            }
            "cancel" => op.Cancel(),
            _ => return false,
        };
        done.is_ok()
    }
}

/// Opens a downloaded file the way Explorer would.
pub fn open_file(path: &str) -> bool {
    use windows::Win32::UI::Shell::ShellExecuteW;
    use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
    if !Path::new(path).exists() {
        return false;
    }
    let r = unsafe { ShellExecuteW(None, w!("open"), &HSTRING::from(path), windows::core::PCWSTR::null(), windows::core::PCWSTR::null(), SW_SHOWNORMAL) };
    r.0 as isize > 32
}

/// Opens Explorer with the file picked, or the folder when the file is gone.
pub fn show_in_folder(path: &str) -> bool {
    let p = Path::new(path);
    let mut cmd = std::process::Command::new("explorer.exe");
    if p.exists() {
        cmd.arg(format!("/select,{path}"));
    } else if let Some(dir) = p.parent().filter(|d| d.is_dir()) {
        cmd.arg(dir);
    } else {
        return false;
    }
    cmd.spawn().is_ok()
}

/// Opens the folder new downloads go to.
pub fn open_downloads_folder() -> bool {
    let dir = chrome_folder().map(Path::to_path_buf).or_else(|| {
        let profile = std::env::var_os("USERPROFILE")?;
        Some(Path::new(&profile).join("Downloads"))
    });
    match dir.filter(|d| d.is_dir()) {
        Some(d) => std::process::Command::new("explorer.exe").arg(d).spawn().is_ok(),
        None => false,
    }
}

/// Reports browser parts that stop (a page's process, or the whole browser) as
/// `UserEvent::ProcessFailed`, so they are written to crash.log and the page can come back.
pub fn watch_crashes(view: &WebView, tab: Option<u32>, proxy: EventLoopProxy<UserEvent>) {
    let webview = view.webview();
    let mut token = 0i64;
    unsafe {
        let _ = webview.add_ProcessFailed(
            &ProcessFailedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut kind = COREWEBVIEW2_PROCESS_FAILED_KIND_UNKNOWN_PROCESS_EXITED;
                let _ = args.ProcessFailedKind(&mut kind);
                let mut detail = String::new();
                if let Ok(a2) = args.cast::<ICoreWebView2ProcessFailedEventArgs2>() {
                    let mut reason = COREWEBVIEW2_PROCESS_FAILED_REASON_UNEXPECTED;
                    let mut code = 0i32;
                    let _ = a2.Reason(&mut reason);
                    let _ = a2.ExitCode(&mut code);
                    let what = pwstr(|p| a2.ProcessDescription(p));
                    detail = format!(", reason {}, exit code {code:#x}{}", reason.0, if what.is_empty() { String::new() } else { format!(", {what}") });
                }
                let name = match kind {
                    COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED => "browser process exited",
                    COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED => "page process exited",
                    COREWEBVIEW2_PROCESS_FAILED_KIND_FRAME_RENDER_PROCESS_EXITED => "frame process exited",
                    COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_UNRESPONSIVE => "page stopped responding",
                    COREWEBVIEW2_PROCESS_FAILED_KIND_GPU_PROCESS_EXITED => "graphics process exited",
                    COREWEBVIEW2_PROCESS_FAILED_KIND_UTILITY_PROCESS_EXITED => "helper process exited",
                    _ => "other process exited",
                };
                let _ = proxy.send_event(UserEvent::ProcessFailed {
                    tab,
                    browser: kind == COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED,
                    page: kind == COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED,
                    text: format!("{name}{detail}"),
                });
                Ok(())
            })),
            &mut token,
        );
    }
}

/// Ctrl+T, Ctrl+W and the other browser keys, wherever the keyboard focus is.
pub fn hook_shortcuts(view: &WebView, proxy: EventLoopProxy<UserEvent>) -> windows::core::Result<()> {
    let controller = view.controller();
    let mut token = 0i64;
    unsafe {
        controller.add_AcceleratorKeyPressed(
            &AcceleratorKeyPressedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut kind = COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN;
                args.KeyEventKind(&mut kind)?;
                if kind != COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN && kind != COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN {
                    return Ok(());
                }
                let mut status = COREWEBVIEW2_PHYSICAL_KEY_STATUS::default();
                args.PhysicalKeyStatus(&mut status)?;
                let mut key = 0u32;
                args.VirtualKey(&mut key)?;
                let down = |vk: u16| GetKeyState(vk as i32) < 0;
                let shortcut = shortcut_for(key, down(VK_CONTROL.0), down(VK_SHIFT.0), down(VK_MENU.0));
                if let Some(shortcut) = shortcut {
                    args.SetHandled(true)?;
                    // holding a key down repeats it; only act on the first press
                    if !status.WasKeyDown.as_bool() || matches!(shortcut, Shortcut::NextTab | Shortcut::PrevTab) {
                        let _ = proxy.send_event(UserEvent::Key(shortcut));
                    }
                }
                Ok(())
            })),
            &mut token,
        )?;
    }
    Ok(())
}

fn shortcut_for(key: u32, ctrl: bool, shift: bool, alt: bool) -> Option<Shortcut> {
    const TAB: u32 = 0x09;
    const PAGE_UP: u32 = 0x21;
    const PAGE_DOWN: u32 = 0x22;
    const HOME: u32 = 0x24;
    const F4: u32 = 0x73;
    const F6: u32 = 0x75;
    const F11: u32 = 0x7A;
    const DELETE: u32 = 0x2E;
    let letter = |c: u8| key == c as u32;
    Some(match (ctrl, shift, alt) {
        (true, false, false) if letter(b'T') => Shortcut::NewTab,
        (true, false, false) if letter(b'W') || key == F4 => Shortcut::CloseTab,
        (true, true, false) if letter(b'T') => Shortcut::ReopenTab,
        (true, false, false) if key == TAB || key == PAGE_DOWN => Shortcut::NextTab,
        (true, true, false) if key == TAB => Shortcut::PrevTab,
        (true, false, false) if key == PAGE_UP => Shortcut::PrevTab,
        (true, false, false) if letter(b'L') || letter(b'E') => Shortcut::Address,
        (false, false, true) if letter(b'D') => Shortcut::Address,
        (false, false, false) if key == F6 => Shortcut::Address,
        (true, false, false) if letter(b'D') => Shortcut::Bookmark,
        (true, true, false) if letter(b'O') => Shortcut::Bookmarks,
        (true, false, false) if (0x31..=0x39).contains(&key) => Shortcut::TabNumber((key - 0x30) as usize),
        (false, false, true) if key == HOME => Shortcut::Home,
        (false, false, false) if key == F11 => Shortcut::FullScreen,
        (true, true, false) if key == DELETE => Shortcut::ClearData,
        (true, true, false) if letter(b'N') => Shortcut::PrivateWindow,
        (true, false, false) if letter(b'J') => Shortcut::Downloads,
        (true, false, false) if letter(b'H') => Shortcut::History,
        _ => return None,
    })
}

/// What the tab strip shows about a tab, read from WebView2.
#[derive(Default)]
pub struct PageState {
    pub url: String,
    pub can_back: bool,
    pub can_forward: bool,
    pub favicon: String,
    pub audio: bool,
    pub muted: bool,
}

pub fn read_state(view: &WebView) -> PageState {
    let webview = view.webview();
    let mut state = PageState::default();
    unsafe {
        state.url = pwstr(|p| webview.Source(p));
        let mut b = windows::core::BOOL::default();
        if webview.CanGoBack(&mut b).is_ok() {
            state.can_back = b.as_bool();
        }
        if webview.CanGoForward(&mut b).is_ok() {
            state.can_forward = b.as_bool();
        }
        if let Ok(w15) = webview.cast::<ICoreWebView2_15>() {
            state.favicon = pwstr(|p| w15.FaviconUri(p));
        }
        if let Ok(w8) = webview.cast::<ICoreWebView2_8>() {
            if w8.IsDocumentPlayingAudio(&mut b).is_ok() {
                state.audio = b.as_bool();
            }
            if w8.IsMuted(&mut b).is_ok() {
                state.muted = b.as_bool();
            }
        }
    }
    state
}

pub fn go_back(view: &WebView) {
    unsafe {
        let _ = view.webview().GoBack();
    }
}

pub fn go_forward(view: &WebView) {
    unsafe {
        let _ = view.webview().GoForward();
    }
}

pub fn stop(view: &WebView) {
    unsafe {
        let _ = view.webview().Stop();
    }
}

/// Freezes a hidden tab's scripts and timers so it uses no processor time. Showing the tab
/// wakes it again.
pub fn try_suspend(view: &WebView) {
    if let Ok(w3) = view.webview().cast::<ICoreWebView2_3>() {
        unsafe {
            let _ = w3.TrySuspend(&TrySuspendCompletedHandler::create(Box::new(|_, _| Ok(()))));
        }
    }
}

pub fn resume(view: &WebView) {
    if let Ok(w3) = view.webview().cast::<ICoreWebView2_3>() {
        unsafe {
            let _ = w3.Resume();
        }
    }
}

/// Asks Windows to page out TrilogyWB's own memory (the program itself, not the pages); what is
/// used again comes back by itself.
pub fn trim_memory() {
    use windows::Win32::System::Threading::{GetCurrentProcess, SetProcessWorkingSetSize};
    unsafe {
        let _ = SetProcessWorkingSetSize(GetCurrentProcess(), usize::MAX, usize::MAX);
    }
}

pub fn set_muted(view: &WebView, muted: bool) {
    if let Ok(w8) = view.webview().cast::<ICoreWebView2_8>() {
        unsafe {
            let _ = w8.SetIsMuted(muted);
        }
    }
}

fn profile(view: &WebView) -> windows::core::Result<ICoreWebView2Profile> {
    view_profile(&view.webview())
}

fn view_profile(webview: &ICoreWebView2) -> windows::core::Result<ICoreWebView2Profile> {
    unsafe { webview.cast::<ICoreWebView2_13>()?.Profile() }
}

/// Clears cached files only. Sign-ins, cookies, saved passwords and site settings stay.
/// `done` runs when WebView2 has finished; `false` means the request couldn't be made.
pub fn clear_cache(view: &WebView, done: impl FnOnce(bool) + 'static) -> bool {
    let Ok(p2) = profile(view).and_then(|p| p.cast::<ICoreWebView2Profile2>()) else { return false };
    unsafe {
        p2.ClearBrowsingData(
            COREWEBVIEW2_BROWSING_DATA_KINDS_DISK_CACHE | COREWEBVIEW2_BROWSING_DATA_KINDS_CACHE_STORAGE,
            &ClearBrowsingDataCompletedHandler::create(Box::new(move |r| {
                done(r.is_ok());
                Ok(())
            })),
        )
        .is_ok()
    }
}

/// What "Clear browsing data" removes from the browser itself.
pub struct ClearKinds {
    pub history: bool,
    pub cookies: bool,
    pub cache: bool,
    pub passwords: bool,
    pub autofill: bool,
}

/// Clears what `kinds` says, visited at or after `since` (seconds since 1970; None for all time).
/// Returns false when this version of the browser engine can't do it; `done` is told otherwise.
pub fn clear_data(view: &WebView, kinds: &ClearKinds, since: Option<u64>, done: impl FnOnce(bool) + 'static) -> bool {
    let Ok(p2) = profile(view).and_then(|p| p.cast::<ICoreWebView2Profile2>()) else { return false };
    let mut k = COREWEBVIEW2_BROWSING_DATA_KINDS(0);
    if kinds.history {
        k |= COREWEBVIEW2_BROWSING_DATA_KINDS_BROWSING_HISTORY | COREWEBVIEW2_BROWSING_DATA_KINDS_DOWNLOAD_HISTORY;
    }
    if kinds.cookies {
        // cookies and everything else sites keep: storage, databases, service workers
        k |= COREWEBVIEW2_BROWSING_DATA_KINDS_ALL_SITE;
    }
    if kinds.cache {
        k |= COREWEBVIEW2_BROWSING_DATA_KINDS_DISK_CACHE | COREWEBVIEW2_BROWSING_DATA_KINDS_CACHE_STORAGE;
    }
    if kinds.passwords {
        k |= COREWEBVIEW2_BROWSING_DATA_KINDS_PASSWORD_AUTOSAVE;
    }
    if kinds.autofill {
        k |= COREWEBVIEW2_BROWSING_DATA_KINDS_GENERAL_AUTOFILL;
    }
    if k.0 == 0 {
        done(true);
        return true;
    }
    let handler = ClearBrowsingDataCompletedHandler::create(Box::new(move |r| {
        done(r.is_ok());
        Ok(())
    }));
    unsafe {
        match since {
            Some(start) => {
                let end = (trilogywb::history::now() + 60) as f64;
                p2.ClearBrowsingDataInTimeRange(k, start as f64, end, &handler).is_ok()
            }
            None => p2.ClearBrowsingData(k, &handler).is_ok(),
        }
    }
}

/// Loads every extension folder in `dir` into the browser profile. Each one that fails is skipped.
pub fn load_extensions(view: &WebView, dir: &Path) {
    let Ok(p7) = profile(view).and_then(|p| p.cast::<ICoreWebView2Profile7>()) else { return };
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.join("manifest.json").is_file() {
            continue;
        }
        let path = HSTRING::from(path.as_path());
        unsafe {
            let _ = p7.AddBrowserExtension(
                &path,
                &ProfileAddBrowserExtensionCompletedHandler::create(Box::new(|_, _| Ok(()))),
            );
        }
    }
}

/// Removes the extensions with this name from the browser profile. WebView2 gives copied
/// extensions its own ids, so the name is what matches.
pub fn remove_extension(view: &WebView, name: &str) {
    let Ok(p7) = profile(view).and_then(|p| p.cast::<ICoreWebView2Profile7>()) else { return };
    let name = name.to_string();
    unsafe {
        let _ = p7.GetBrowserExtensions(&ProfileGetBrowserExtensionsCompletedHandler::create(Box::new(
            move |result, list| {
                result?;
                let Some(list) = list else { return Ok(()) };
                let mut count = 0u32;
                list.Count(&mut count)?;
                for i in 0..count {
                    let ext = list.GetValueAtIndex(i)?;
                    if pwstr(|p| ext.Name(p)) == name {
                        let _ = ext.Remove(&BrowserExtensionRemoveCompletedHandler::create(Box::new(|_| Ok(()))));
                    }
                }
                Ok(())
            },
        )));
    }
}

/// Downloads `url` to `file` with Windows' own downloader (no extra network library), skipping
/// Windows' cache so the newest list arrives.
pub fn download(url: &str, file: &Path) -> bool {
    use windows::Win32::Networking::WinInet::DeleteUrlCacheEntryW;
    use windows::Win32::System::Com::Urlmon::URLDownloadToFileW;
    let url = HSTRING::from(url);
    let file = HSTRING::from(file);
    unsafe {
        let _ = DeleteUrlCacheEntryW(&url);
        URLDownloadToFileW(None, &url, &file, 0, None).is_ok()
    }
}

/// "10.0.22631": the real Windows version (RtlGetVersion isn't fooled by compatibility mode).
pub fn windows_version() -> String {
    #[repr(C)]
    struct OsVersionInfo {
        size: u32,
        major: u32,
        minor: u32,
        build: u32,
        platform: u32,
        csd: [u16; 128],
    }
    #[link(name = "ntdll")]
    unsafe extern "system" {
        fn RtlGetVersion(info: *mut OsVersionInfo) -> i32;
    }
    let mut info = OsVersionInfo { size: size_of::<OsVersionInfo>() as u32, major: 0, minor: 0, build: 0, platform: 0, csd: [0; 128] };
    if unsafe { RtlGetVersion(&mut info) } == 0 {
        format!("{}.{}.{}", info.major, info.minor, info.build)
    } else {
        "unknown".into()
    }
}

/// Lets a web view's window be covered by the ones above it (the suggestions under the address
/// bar lie over the top of the tab).
pub fn clip_siblings(view: &WebView) {
    use windows::Win32::UI::WindowsAndMessaging::{GWL_STYLE, GetWindowLongPtrW, SetWindowLongPtrW, WS_CLIPSIBLINGS};
    let hwnd = view.hwnd();
    unsafe {
        let style = GetWindowLongPtrW(hwnd, GWL_STYLE);
        SetWindowLongPtrW(hwnd, GWL_STYLE, style | WS_CLIPSIBLINGS.0 as isize);
    }
}

/// Puts a web view's window above the other web views, without taking the keyboard.
pub fn raise(view: &WebView) {
    use windows::Win32::UI::WindowsAndMessaging::{HWND_TOP, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SetWindowPos};
    let _ = unsafe { SetWindowPos(view.hwnd(), Some(HWND_TOP), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE) };
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shortcuts() {
        assert_eq!(shortcut_for(b'T' as u32, true, false, false), Some(Shortcut::NewTab));
        assert_eq!(shortcut_for(b'T' as u32, true, true, false), Some(Shortcut::ReopenTab));
        assert_eq!(shortcut_for(0x09, true, true, false), Some(Shortcut::PrevTab));
        assert_eq!(shortcut_for(0x33, true, false, false), Some(Shortcut::TabNumber(3)));
        assert_eq!(shortcut_for(b'J' as u32, true, false, false), Some(Shortcut::Downloads));
        assert_eq!(shortcut_for(b'C' as u32, true, false, false), None);
        assert_eq!(shortcut_for(b'T' as u32, false, false, false), None);
    }
}
