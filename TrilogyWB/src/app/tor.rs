//! Runs Tor for a Tor window: gets the official Tor Expert Bundle the first time (through
//! TrilogyWB's anti-block relay, so a provider block on torproject.org doesn't stop it), starts
//! tor.exe hidden and reports how far it got.

use std::io::{self, BufRead, BufReader};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use tao::event_loop::EventLoopProxy;
use windows::Win32::Networking::WinInet::*;
use windows::Win32::Storage::FileSystem::GetShortPathNameW;
use windows::core::{HSTRING, PCWSTR, w};

use trilogywb::config;
use trilogywb::paths;
use trilogywb::relay;
use trilogywb::tor::{self, PtConfig};

use super::{UserEvent, net};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

static CHILD: Mutex<Option<Child>> = Mutex::new(None);

/// Where the unpacked Tor bundle lives (shared by all Tor windows).
pub fn tor_home() -> PathBuf {
    paths::base_dir().join("tor")
}

/// The bridge kind the user picked ("" for none), shared by all Tor windows.
fn bridge_file() -> PathBuf {
    tor_home().join("bridge.txt")
}

pub fn bridge() -> String {
    std::fs::read_to_string(bridge_file()).map(|s| s.trim().to_string()).unwrap_or_default()
}

pub fn set_bridge(kind: &str) {
    let _ = std::fs::create_dir_all(tor_home());
    let _ = std::fs::write(bridge_file(), kind);
}

/// Tells the window how far Tor got.
fn report(proxy: &EventLoopProxy<UserEvent>, pct: u8, text: &str, state: &str) {
    let _ = proxy.send_event(UserEvent::Tor { pct, text: text.to_string(), state: state.to_string() });
}

/// Removes what earlier Tor windows left behind (folders still in use stay).
pub fn clean_old_sessions() {
    let mine = paths::data_dir();
    if let Ok(entries) = std::fs::read_dir(paths::tor_sessions_dir()) {
        for e in entries.flatten() {
            if e.path() != mine {
                let _ = std::fs::remove_dir_all(e.path());
            }
        }
    }
}

/// Stops Tor and throws this window's folder away (what the browser still holds goes next time).
pub fn stop() {
    if let Ok(mut child) = CHILD.lock()
        && let Some(mut c) = child.take() {
            let _ = c.kill();
            let _ = c.wait();
        }
    let _ = std::fs::remove_dir_all(paths::data_dir());
}

/// Starts Tor in the background on `socks_port`, downloading it first if needed.
pub fn start(socks_port: u16, proxy: EventLoopProxy<UserEvent>) {
    std::thread::spawn(move || {
        if let Err(e) = run(socks_port, &proxy) {
            crate::app::crash::log(&format!("Tor: {e}"));
            report(&proxy, 0, &e.to_string(), "failed");
        }
    });
}

fn run(socks_port: u16, proxy: &EventLoopProxy<UserEvent>) -> io::Result<()> {
    let bundle = tor_home().join("bundle");
    let exe = match tor::find_file(&bundle, "tor.exe") {
        Some(exe) => exe,
        None => {
            download(&bundle, proxy)?;
            tor::find_file(&bundle, "tor.exe").ok_or_else(|| io::Error::other("the Tor package has no tor.exe"))?
        }
    };
    report(proxy, 0, "Starting Tor", "starting");

    let session = paths::data_dir();
    let data = session.join("tor-data");
    std::fs::create_dir_all(&data)?;
    let geoip = tor::find_file(&bundle, "geoip").and_then(|p| p.parent().map(Path::to_path_buf));
    let kind = bridge();
    let mut bridges = Vec::new();
    if !kind.is_empty() {
        let pt = tor::find_file(&bundle, "pt_config.json").ok_or_else(|| io::Error::other("this Tor package has no bridges"))?;
        let cfg = std::fs::read_to_string(&pt).ok().and_then(|t| PtConfig::parse(&t)).ok_or_else(|| io::Error::other("couldn't read the bridge list"))?;
        let dir = short_path(pt.parent().unwrap_or(Path::new(".")));
        bridges = cfg
            .bridge_lines(&kind, &format!("{}\\", dir.display()))
            .ok_or_else(|| io::Error::other(format!("this Tor package has no {kind} bridges")))?;
    }
    let rc = session.join("torrc");
    std::fs::write(&rc, tor::torrc(socks_port, &data, geoip.as_deref(), std::process::id(), &bridges))?;

    let mut child = Command::new(&exe)
        .arg("-f")
        .arg(&rc)
        .current_dir(exe.parent().unwrap_or(Path::new(".")))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()?;
    let out = child.stdout.take();
    if let Ok(mut slot) = CHILD.lock() {
        *slot = Some(child);
    }
    let mut last = String::new();
    let mut done = false;
    if let Some(out) = out {
        for line in BufReader::new(out).lines().map_while(Result::ok) {
            if let Some((pct, text)) = tor::bootstrap(&line) {
                done = pct == 100;
                report(proxy, pct, &text, if done { "ready" } else { "starting" });
            } else if line.contains("[warn]") || line.contains("[err]") {
                last = line.split("] ").nth(1).unwrap_or(&line).to_string();
            }
        }
    }
    // tor.exe ended
    let why = if last.is_empty() { "Tor stopped".to_string() } else { format!("Tor stopped: {last}") };
    if !done {
        return Err(io::Error::other(why));
    }
    report(proxy, 0, &why, "failed");
    Ok(())
}

/// The 8.3 form of a folder, so a user name with spaces doesn't break the bridge program's path.
fn short_path(p: &Path) -> PathBuf {
    let wide = HSTRING::from(p.as_os_str());
    let mut buf = vec![0u16; 1024];
    let n = unsafe { GetShortPathNameW(PCWSTR(wide.as_ptr()), Some(&mut buf)) } as usize;
    if n == 0 || n > buf.len() {
        return p.to_path_buf();
    }
    PathBuf::from(String::from_utf16_lossy(&buf[..n]))
}

/// Gets the newest stable Tor Expert Bundle, checks its SHA-256 and unpacks it into `dest`.
fn download(dest: &Path, proxy: &EventLoopProxy<UserEvent>) -> io::Result<()> {
    report(proxy, 0, "Getting Tor from torproject.org (first time only)", "downloading");
    // through the anti-block relay, which looks names up with Cloudflare and splits the site name
    let relay = relay::start(net::resolver(config::CLOUDFLARE_DOH.to_string(), false), true)?;
    let net = Inet::open(relay.port)?;
    let index = String::from_utf8_lossy(&net.get(tor::DIST, 1 << 20, |_, _| {})?).into_owned();
    let versions = tor::versions_from_index(&index);
    let mut last = io::Error::other("no Tor release found on torproject.org");
    for version in versions.iter().take(3) {
        let folder = format!("{}{version}/", tor::DIST);
        let file = tor::bundle_name(version);
        let sums = match net.get(&format!("{folder}{}", tor::SUMS), 1 << 20, |_, _| {}) {
            Ok(s) => String::from_utf8_lossy(&s).into_owned(),
            Err(e) => {
                last = e;
                continue;
            }
        };
        let Some(sha) = tor::sha_for(&sums, &file) else { continue };
        let data = net.get(&format!("{folder}{file}"), 200 << 20, |got, total| {
            let pct = total.filter(|t| *t > 0).map(|t| (got * 100 / t).min(100) as u8).unwrap_or(0);
            report(proxy, pct, &format!("Getting Tor {version}: {} of {} MB", got >> 20, total.unwrap_or(0) >> 20), "downloading");
        })?;
        if !tor::sha_matches(&data, &sha) {
            return Err(io::Error::other("the Tor download didn't match the Tor Project's checksum, so it wasn't used"));
        }
        report(proxy, 100, "Unpacking Tor", "downloading");
        let tmp = dest.with_extension("new");
        let _ = std::fs::remove_dir_all(&tmp);
        tor::unpack_tar_gz(&data, &tmp)?;
        let _ = std::fs::remove_dir_all(dest);
        std::fs::rename(&tmp, dest)?;
        return Ok(());
    }
    Err(last)
}

/// A WinINet session that goes through the local relay.
struct Inet(*const core::ffi::c_void);

impl Drop for Inet {
    fn drop(&mut self) {
        let _ = unsafe { InternetCloseHandle(self.0) };
    }
}

impl Inet {
    fn open(relay_port: u16) -> io::Result<Self> {
        let proxy = HSTRING::from(format!("http=127.0.0.1:{relay_port} https=127.0.0.1:{relay_port}"));
        let h = unsafe { InternetOpenW(w!("TrilogyWB"), INTERNET_OPEN_TYPE_PROXY.0, &proxy, w!("<local>"), 0) };
        if h.is_null() {
            return Err(io::Error::last_os_error());
        }
        let timeout: u32 = 30_000;
        for option in [INTERNET_OPTION_CONNECT_TIMEOUT, INTERNET_OPTION_RECEIVE_TIMEOUT] {
            let _ = unsafe { InternetSetOptionW(Some(h), option, Some(&timeout as *const u32 as *const _), 4) };
        }
        Ok(Inet(h))
    }

    /// Fetches `url` (at most `max` bytes), telling `progress` how much came of how much.
    fn get(&self, url: &str, max: u64, mut progress: impl FnMut(u64, Option<u64>)) -> io::Result<Vec<u8>> {
        let flags = INTERNET_FLAG_RELOAD
            | INTERNET_FLAG_NO_CACHE_WRITE
            | INTERNET_FLAG_SECURE
            | INTERNET_FLAG_NO_COOKIES
            | INTERNET_FLAG_NO_UI;
        let req = unsafe { InternetOpenUrlW(self.0, &HSTRING::from(url), None, flags, None) };
        if req.is_null() {
            return Err(io::Error::other(format!("couldn't reach torproject.org ({})", io::Error::last_os_error())));
        }
        let result = (|| {
            let mut status = 0u32;
            let mut len = 4u32;
            unsafe {
                HttpQueryInfoW(req, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER, Some(&mut status as *mut u32 as *mut _), &mut len, None)
            }
            .map_err(io::Error::other)?;
            if status != 200 {
                return Err(io::Error::other(format!("torproject.org answered HTTP {status}")));
            }
            let mut total = 0u32;
            let mut len = 4u32;
            let total = unsafe {
                HttpQueryInfoW(req, HTTP_QUERY_CONTENT_LENGTH | HTTP_QUERY_FLAG_NUMBER, Some(&mut total as *mut u32 as *mut _), &mut len, None)
            }
            .ok()
            .map(|_| u64::from(total));
            let mut body = Vec::new();
            let mut buf = vec![0u8; 64 * 1024];
            let mut told = 0u64;
            loop {
                let mut read = 0u32;
                unsafe { InternetReadFile(req, buf.as_mut_ptr() as *mut _, buf.len() as u32, &mut read) }.map_err(io::Error::other)?;
                if read == 0 {
                    break;
                }
                body.extend_from_slice(&buf[..read as usize]);
                if body.len() as u64 > max {
                    return Err(io::Error::other("download too large"));
                }
                if body.len() as u64 - told > 512 * 1024 {
                    told = body.len() as u64;
                    progress(told, total);
                }
            }
            Ok(body)
        })();
        let _ = unsafe { InternetCloseHandle(req) };
        result
    }
}

/// The official Tor Browser, if it is installed in one of the usual places.
pub fn find_tor_browser() -> Option<PathBuf> {
    let mut roots = Vec::new();
    if let Some(home) = std::env::var_os("USERPROFILE").map(PathBuf::from) {
        roots.push(home.join("Desktop"));
        roots.push(home.join("OneDrive").join("Desktop"));
        roots.push(home.join("Downloads"));
    }
    if let Some(local) = std::env::var_os("LOCALAPPDATA").map(PathBuf::from) {
        roots.push(local);
    }
    for var in ["ProgramFiles", "ProgramFiles(x86)"] {
        if let Some(p) = std::env::var_os(var).map(PathBuf::from) {
            roots.push(p);
        }
    }
    roots
        .into_iter()
        .map(|r| r.join("Tor Browser").join("Browser").join("firefox.exe"))
        .find(|p| p.is_file())
}
