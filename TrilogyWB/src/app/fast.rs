//! Downloads that don't go through the browser's own downloader: fast downloads over several
//! connections (Settings > Downloads > Fast), made with Windows' own internet library through the
//! same relay or proxy as the pages, and handing downloads to Internet Download Manager.

use std::ffi::c_void;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Once};

use windows::Win32::Networking::WinInet::*;
use windows::core::HSTRING;

use trilogywb::downloads::State;
use wry::WebViewExtWindows;
use trilogywb::fastdl::{self, Event, Plan, Source};

use super::{App, UserEvent, win};

/// Where a fast download's bytes come from, as [`probe`] found it.
#[derive(Debug, Clone)]
pub struct Target {
    /// After the site's redirects.
    pub url: String,
    pub total: u64,
    /// Cookie and Referer lines sent with each request.
    headers: String,
    agent: String,
    route: Option<String>,
}

struct Handle(*mut c_void);

// WinINet handles may be used from any thread.
unsafe impl Send for Handle {}
unsafe impl Sync for Handle {}

impl Drop for Handle {
    fn drop(&mut self) {
        let _ = unsafe { InternetCloseHandle(self.0) };
    }
}

fn open_session(agent: &str, route: Option<&str>) -> io::Result<Handle> {
    static MORE_CONNECTIONS: Once = Once::new();
    MORE_CONNECTIONS.call_once(|| {
        // WinINet allows only a few connections to one server or proxy by default
        let n: u32 = 32;
        for option in [INTERNET_OPTION_MAX_CONNS_PER_SERVER, INTERNET_OPTION_MAX_CONNS_PER_1_0_SERVER, INTERNET_OPTION_MAX_CONNS_PER_PROXY] {
            let _ = unsafe { InternetSetOptionW(None, option, Some(&n as *const u32 as *const _), 4) };
        }
    });
    let agent = HSTRING::from(if agent.is_empty() { "Mozilla/5.0" } else { agent });
    let net = match route {
        Some(p) => unsafe { InternetOpenW(&agent, INTERNET_OPEN_TYPE_PROXY.0, &HSTRING::from(p), windows::core::w!("<local>"), 0) },
        None => unsafe { InternetOpenW(&agent, INTERNET_OPEN_TYPE_DIRECT.0, None, None, 0) },
    };
    if net.is_null() {
        return Err(io::Error::other("Network error"));
    }
    let timeout: u32 = 20_000;
    for option in [INTERNET_OPTION_CONNECT_TIMEOUT, INTERNET_OPTION_RECEIVE_TIMEOUT, INTERNET_OPTION_SEND_TIMEOUT] {
        let _ = unsafe { InternetSetOptionW(Some(net), option, Some(&timeout as *const u32 as *const _), 4) };
    }
    Ok(Handle(net))
}

/// One request; reading it gives the body.
struct Request(Handle);

impl Read for Request {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let mut read = 0u32;
        let want = buf.len().min(u32::MAX as usize) as u32;
        unsafe { InternetReadFile(self.0.0, buf.as_mut_ptr() as *mut _, want, &mut read) }.map_err(|_| io::Error::other("Network error"))?;
        Ok(read as usize)
    }
}

impl Request {
    fn status(&self) -> u32 {
        let mut status = 0u32;
        let mut len = 4u32;
        let _ = unsafe { HttpQueryInfoW(self.0.0, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER, Some(&mut status as *mut u32 as *mut _), &mut len, None) };
        status
    }

    fn header(&self, which: u32) -> Option<String> {
        let mut buf = [0u16; 2048];
        let mut len = (buf.len() * 2) as u32;
        unsafe { HttpQueryInfoW(self.0.0, which, Some(buf.as_mut_ptr() as *mut _), &mut len, None) }.ok()?;
        Some(String::from_utf16_lossy(&buf[..(len as usize / 2).min(buf.len())]))
    }
}

/// Asks for `url` without following redirects (so the cookies never go to another site).
fn request(net: &Handle, url: &str, headers: &str) -> io::Result<Request> {
    let mut flags = INTERNET_FLAG_RELOAD
        | INTERNET_FLAG_NO_CACHE_WRITE
        | INTERNET_FLAG_PRAGMA_NOCACHE
        | INTERNET_FLAG_NO_COOKIES
        | INTERNET_FLAG_NO_UI
        | INTERNET_FLAG_KEEP_CONNECTION
        | INTERNET_FLAG_NO_AUTO_REDIRECT;
    if url.starts_with("https://") {
        flags |= INTERNET_FLAG_SECURE;
    }
    let h: Vec<u16> = headers.encode_utf16().collect();
    let req = unsafe { InternetOpenUrlW(net.0, &HSTRING::from(url), (!h.is_empty()).then_some(&h[..]), flags, None) };
    if req.is_null() {
        return Err(io::Error::other("Network error"));
    }
    Ok(Request(Handle(req)))
}

fn host_of(url: &str) -> &str {
    let rest = url.split_once("://").map(|(_, r)| r).unwrap_or(url);
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    host.rsplit('@').next().unwrap_or(host)
}

/// The address a redirect's Location points to.
fn absolute(base: &str, location: &str) -> Option<String> {
    let location = location.trim();
    if location.starts_with("https://") || location.starts_with("http://") {
        return Some(location.to_string());
    }
    let (scheme, rest) = base.split_once("://")?;
    if let Some(l) = location.strip_prefix("//") {
        return Some(format!("{scheme}://{l}"));
    }
    let host = rest.split(['/', '?', '#']).next()?;
    if location.starts_with('/') {
        return Some(format!("{scheme}://{host}{location}"));
    }
    let path = rest[host.len()..].split(['?', '#']).next().unwrap_or("");
    let dir = &path[..path.rfind('/').map(|i| i + 1).unwrap_or(0)];
    let dir = if dir.is_empty() { "/" } else { dir };
    Some(format!("{scheme}://{host}{dir}{location}"))
}

/// Finds out whether `url` can be fetched in parts: follows the site's redirects, and asks for
/// its first byte. `None` when it can't (then the browser's own downloader takes it).
pub fn probe(url: &str, cookie: &str, referer: &str, agent: &str, route: Option<&str>) -> Option<Target> {
    let net = open_session(agent, route).ok()?;
    let first_host = host_of(url).to_string();
    let mut url = url.to_string();
    for _ in 0..8 {
        let mut headers = String::new();
        if !cookie.is_empty() && host_of(&url) == first_host {
            headers.push_str(&format!("Cookie: {cookie}\r\n"));
        }
        if referer.starts_with("http") {
            headers.push_str(&format!("Referer: {referer}\r\n"));
        }
        let req = request(&net, &url, &format!("{headers}Range: bytes=0-0\r\n")).ok()?;
        match req.status() {
            301 | 302 | 303 | 307 | 308 => {
                url = absolute(&url, &req.header(HTTP_QUERY_LOCATION)?)?;
            }
            206 => {
                let total = fastdl::total_from_content_range(&req.header(HTTP_QUERY_CONTENT_RANGE)?)?;
                return (total >= fastdl::MIN_SIZE).then(|| Target { url, total, headers, agent: agent.to_string(), route: route.map(str::to_string) });
            }
            _ => return None,
        }
    }
    None
}

struct WebSource {
    net: Handle,
    target: Target,
}

impl Source for WebSource {
    fn open(&self, start: u64, end: u64) -> io::Result<Box<dyn Read + Send>> {
        let headers = format!("{}Range: bytes={}-{}\r\n", self.target.headers, start, end - 1);
        let req = request(&self.net, &self.target.url, &headers)?;
        match req.status() {
            206 => Ok(Box::new(req)),
            401 | 403 | 404 | 410 => Err(io::Error::other("The site refused it")),
            _ => Err(io::Error::other("Network error")),
        }
    }
}

// --- Internet Download Manager -------------------------------------------------------------

/// Where IDMan.exe is, if Internet Download Manager is installed.
pub fn idm_exe() -> Option<PathBuf> {
    use windows::Win32::System::Registry::HKEY_CURRENT_USER;
    let mut places: Vec<PathBuf> = Vec::new();
    if let Some(p) = super::default_browser::get_string(HKEY_CURRENT_USER, "Software\\DownloadManager", "ExePath") {
        places.push(PathBuf::from(p));
    }
    for var in ["ProgramFiles(x86)", "ProgramFiles"] {
        if let Some(dir) = std::env::var_os(var) {
            places.push(Path::new(&dir).join("Internet Download Manager").join("IDMan.exe"));
        }
    }
    places.into_iter().find(|p| p.is_file())
}

/// Gives the download to IDM, into the same folder and name.
pub fn send_to_idm(exe: &Path, url: &str, path: &str) -> bool {
    let file = Path::new(path);
    let mut cmd = std::process::Command::new(exe);
    cmd.arg("/d").arg(url);
    if let (Some(dir), Some(name)) = (file.parent(), file.file_name()) {
        cmd.arg("/p").arg(dir).arg("/f").arg(name);
    }
    cmd.arg("/n").spawn().is_ok()
}

// --- the app's side --------------------------------------------------------------------------

impl App {
    /// The proxy a fast download's connections use: the user's http proxy or TrilogyWB's relay.
    /// `None` when they can't (a SOCKS proxy), so the browser's own downloader is used.
    fn download_route(&self) -> Option<Option<String>> {
        match self.settings.proxy_address() {
            Some(p) => {
                let (scheme, at) = p.split_once("://")?;
                matches!(scheme, "http" | "https").then(|| Some(format!("http={at} https={at}")))
            }
            None => Some(self.relay.as_ref().map(|r| format!("http=127.0.0.1:{0} https=127.0.0.1:{0}", r.port))),
        }
    }

    /// The page's cookies for a download are in: find out whether it can go fast.
    pub(super) fn on_fast_ask(&mut self, id: u32, url: String, cookie: String, referer: String, agent: String, resume: bool) {
        let Some(route) = self.download_route() else {
            return self.on_fast_probed(id, None, resume);
        };
        let px = self.proxy.clone();
        std::thread::spawn(move || {
            let target = probe(&url, &cookie, &referer, &agent, route.as_deref());
            let _ = px.send_event(UserEvent::FastProbed { id, target, resume });
        });
    }

    pub(super) fn on_fast_probed(&mut self, id: u32, target: Option<Target>, resume: bool) {
        if !resume {
            match target {
                Some(t) => {
                    if let Some((path, url)) = win::settle_download(id, true, &self.proxy) {
                        self.download_started(id, path.clone(), url, Some(t.total));
                        if let Some(d) = self.downloads.get_mut(id) {
                            d.fast = true;
                        }
                        self.run_fast(id, Plan::new(&t.url, t.total, fastdl::CONNECTIONS), path, t);
                    }
                }
                None => {
                    win::settle_download(id, false, &self.proxy);
                }
            }
            return;
        }
        let Some(d) = self.downloads.get(id).cloned() else { return };
        match target {
            Some(t) => {
                let plan = Plan::resume(Path::new(&d.path))
                    .filter(|p| p.total == t.total)
                    .map(|mut p| {
                        p.url = t.url.clone();
                        p
                    })
                    .unwrap_or_else(|| Plan::new(&t.url, t.total, fastdl::CONNECTIONS));
                if let Some(d) = self.downloads.get_mut(id) {
                    d.state = State::InProgress;
                    d.paused = false;
                    d.error.clear();
                    d.total = Some(t.total);
                }
                self.downloads_changed(true);
                self.run_fast(id, plan, d.path, t);
            }
            None => self.download_state(id, State::Failed, false, "The site refused it".into(), 0, String::new()),
        }
    }

    fn run_fast(&mut self, id: u32, plan: Plan, path: String, t: Target) {
        let net = match open_session(&t.agent, t.route.as_deref()) {
            Ok(n) => n,
            Err(_) => return self.download_state(id, State::Failed, false, "Network error".into(), 0, String::new()),
        };
        let total = plan.total;
        let source = Arc::new(WebSource { net, target: t });
        let px = self.proxy.clone();
        let ctl = fastdl::start(plan, PathBuf::from(&path), source, fastdl::CONNECTIONS, move |e| {
            let (state, paused, error, received, path) = match e {
                Event::Progress(n) => {
                    let _ = px.send_event(UserEvent::DownloadProgress { id, received: n, total: Some(total) });
                    return;
                }
                Event::Done(p) => (State::Done, false, String::new(), total, p.display().to_string()),
                Event::Paused(n) => (State::InProgress, true, String::new(), n, String::new()),
                Event::Cancelled => (State::Cancelled, false, String::new(), 0, String::new()),
                Event::Failed(e, n) => (State::Failed, false, e, n, String::new()),
            };
            let _ = px.send_event(UserEvent::DownloadState { id, state, paused, error, received, path });
        });
        self.fast.insert(id, ctl);
    }

    /// Pause, resume, retry and cancel for a fast download. `false` when the download isn't one,
    /// or the action is for the normal handling (open, show, remove).
    pub(super) fn fast_action(&mut self, tab: u32, id: u32, action: &str) -> bool {
        let Some(d) = self.downloads.get(id).cloned() else { return false };
        if !d.fast {
            return false;
        }
        match action {
            "pause" => {
                if let Some(c) = self.fast.get(&id) {
                    c.pause();
                }
                if let Some(d) = self.downloads.get_mut(id) {
                    d.paused = true;
                }
                self.downloads_changed(false);
            }
            "resume" | "retry" => {
                if self.fast.contains_key(&id) {
                    return true;
                }
                if let Some(d) = self.downloads.get_mut(id) {
                    d.state = State::InProgress;
                    d.paused = false;
                    d.error.clear();
                }
                self.downloads_changed(true);
                let webview = self.views.get(&tab).map(|t| t.view.webview()).unwrap_or_else(|| self.ui.webview());
                let agent = win::user_agent(&webview);
                let (px, url) = (self.proxy.clone(), d.url.clone());
                let (a, u) = (agent.clone(), d.url.clone());
                let asked = win::get_cookies(&webview, &d.url, move |cookie| {
                    let _ = px.send_event(UserEvent::FastAsk { id, url: u, cookie, referer: String::new(), agent: a, resume: true });
                });
                if !asked {
                    self.on_fast_ask(id, url, String::new(), String::new(), agent, true);
                }
            }
            "cancel" => match self.fast.get(&id) {
                Some(c) => c.cancel(),
                None => {
                    fastdl::discard(Path::new(&d.path));
                    self.download_state(id, State::Cancelled, false, String::new(), 0, String::new());
                }
            },
            _ => return false,
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn follows_redirects() {
        assert_eq!(absolute("https://a.com/x/y?z", "https://b.com/f").as_deref(), Some("https://b.com/f"));
        assert_eq!(absolute("https://a.com/x/y?z", "//c.com/f").as_deref(), Some("https://c.com/f"));
        assert_eq!(absolute("https://a.com/x/y?z", "/f.zip").as_deref(), Some("https://a.com/f.zip"));
        assert_eq!(absolute("https://a.com/x/y?z", "f.zip").as_deref(), Some("https://a.com/x/f.zip"));
        assert_eq!(absolute("https://a.com", "f.zip").as_deref(), Some("https://a.com/f.zip"));
        assert_eq!(host_of("https://user@a.com:8080/x"), "a.com:8080");
    }
}
