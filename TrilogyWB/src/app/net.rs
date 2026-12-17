//! Secure DNS lookups for the relay, made over HTTPS with Windows' own internet library
//! (WinINet), plus a check that the chosen service answers.

use std::io;
use std::net::IpAddr;
use std::sync::{Arc, OnceLock};
use std::time::{Duration, Instant};

use windows::Win32::Networking::WinInet::*;
use windows::core::{HSTRING, w};

use trilogywb::dns::{self, Cache, Hit, TYPE_A, TYPE_AAAA};
use trilogywb::relay::Resolver;

struct Session(usize);

fn session() -> io::Result<*const core::ffi::c_void> {
    static S: OnceLock<Option<Session>> = OnceLock::new();
    let s = S.get_or_init(|| {
        let h = unsafe { InternetOpenW(w!("TrilogyWB"), INTERNET_OPEN_TYPE_DIRECT.0, None, None, 0) };
        if h.is_null() {
            return None;
        }
        let timeout: u32 = 5000;
        for option in [INTERNET_OPTION_CONNECT_TIMEOUT, INTERNET_OPTION_RECEIVE_TIMEOUT] {
            let _ = unsafe { InternetSetOptionW(Some(h), option, Some(&timeout as *const u32 as *const _), 4) };
        }
        Some(Session(h as usize))
    });
    s.as_ref().map(|s| s.0 as *const core::ffi::c_void).ok_or_else(|| io::Error::other("WinINet unavailable"))
}

/// Fetches `url` and gives the body (at most 64 KB) if the answer was "200 OK".
fn https_get(url: &str) -> io::Result<Vec<u8>> {
    let net = session()?;
    let headers: Vec<u16> = "Accept: application/dns-message\r\n".encode_utf16().collect();
    let flags = INTERNET_FLAG_RELOAD
        | INTERNET_FLAG_NO_CACHE_WRITE
        | INTERNET_FLAG_PRAGMA_NOCACHE
        | INTERNET_FLAG_SECURE
        | INTERNET_FLAG_NO_COOKIES
        | INTERNET_FLAG_NO_UI
        | INTERNET_FLAG_KEEP_CONNECTION;
    let req = unsafe { InternetOpenUrlW(net, &HSTRING::from(url), Some(&headers), flags, None) };
    if req.is_null() {
        return Err(io::Error::last_os_error());
    }
    let result = (|| {
        let mut status = 0u32;
        let mut len = 4u32;
        unsafe {
            HttpQueryInfoW(req, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER, Some(&mut status as *mut u32 as *mut _), &mut len, None)
        }
        .map_err(io::Error::other)?;
        if status != 200 {
            return Err(io::Error::other(format!("HTTP {status}")));
        }
        let mut body = Vec::new();
        let mut buf = [0u8; 4096];
        loop {
            let mut read = 0u32;
            unsafe { InternetReadFile(req, buf.as_mut_ptr() as *mut _, buf.len() as u32, &mut read) }.map_err(io::Error::other)?;
            if read == 0 || body.len() > 64 * 1024 {
                break;
            }
            body.extend_from_slice(&buf[..read as usize]);
        }
        Ok(body)
    })();
    let _ = unsafe { InternetCloseHandle(req) };
    result
}

/// Asks the service for the addresses of `name`, trying its addresses in turn.
fn ask(service: &str, name: &str, qtype: u16) -> io::Result<dns::Answer> {
    let query = dns::build_query(name, qtype).ok_or_else(|| io::Error::other("bad name"))?;
    let mut last = io::Error::other("no answer");
    for base in dns::service_urls(service) {
        match https_get(&dns::get_url(&base, &query)) {
            Ok(body) => match dns::parse_response(&body, qtype) {
                Some(a) => return Ok(a),
                None => last = io::Error::other("unreadable answer"),
            },
            Err(e) => last = e,
        }
    }
    Err(last)
}

/// Asks the service about `name` (an IPv4 address first, IPv6 when there is none) and keeps
/// the answer.
fn fetch(service: &str, cache: &Cache, name: &str) -> io::Result<Vec<IpAddr>> {
    let a = ask(service, name, TYPE_A)?;
    let (addrs, ttl) = if a.addrs.is_empty() && !a.nxdomain {
        let six = ask(service, name, TYPE_AAAA)?;
        (six.addrs, six.ttl)
    } else {
        (a.addrs, a.ttl)
    };
    if addrs.is_empty() {
        return Err(io::Error::new(io::ErrorKind::NotFound, "no such site"));
    }
    cache.put(name, addrs.clone(), ttl);
    Ok(addrs)
}

/// Looks `name` up through `service`, with a cache. An answer that ran out a little while ago is
/// used straight away and refreshed in the background, so a page never waits for a lookup it
/// made before; and when several connections want the same name at once, only one asks.
pub fn lookup(service: &str, cache: &Arc<Cache>, name: &str) -> io::Result<Vec<IpAddr>> {
    match cache.lookup(name) {
        Some(Hit::Fresh(addrs)) => return Ok(addrs),
        Some(Hit::Stale(addrs)) => {
            if cache.begin(name, Duration::ZERO) {
                let (service, cache, name) = (service.to_string(), cache.clone(), name.to_string());
                let _ = std::thread::Builder::new().stack_size(128 * 1024).spawn(move || {
                    let _ = fetch(&service, &cache, &name);
                    cache.end(&name);
                });
            }
            return Ok(addrs);
        }
        None => {}
    }
    if cache.begin(name, Duration::from_secs(6)) {
        let result = fetch(service, cache, name);
        cache.end(name);
        return result;
    }
    // another connection just looked it up
    match cache.get(name) {
        Some(addrs) => Ok(addrs),
        None => fetch(service, cache, name),
    }
}

fn cache_file() -> std::path::PathBuf {
    trilogywb::paths::base_dir().join("dns-cache.txt")
}

/// The cache that the browsing relay uses, filled from last time's answers.
fn shared_cache() -> Arc<Cache> {
    static CACHE: OnceLock<Arc<Cache>> = OnceLock::new();
    CACHE
        .get_or_init(|| {
            let cache = Arc::new(Cache::default());
            if let Ok(text) = std::fs::read_to_string(cache_file()) {
                cache.load(&text);
            }
            cache
        })
        .clone()
}

/// Keeps the browsing relay's answers for next time, so pages restored at start open without
/// waiting for lookups.
pub fn save_cache() {
    let text = shared_cache().save();
    if !text.is_empty() {
        let file = cache_file();
        let tmp = file.with_extension("tmp");
        if std::fs::write(&tmp, text).is_ok() {
            let _ = std::fs::rename(&tmp, &file);
        }
    }
}

/// A resolver for the relay. `remember` keeps its answers across restarts (the browsing relay);
/// otherwise it has a cache of its own that is forgotten on exit.
pub fn resolver(service: String, remember: bool) -> Resolver {
    let cache = if remember { shared_cache() } else { Arc::new(Cache::default()) };
    Arc::new(move |name: &str| match lookup(&service, &cache, name) {
        // the secure service can't be reached (no internet yet, or an old Windows without
        // TLS 1.2): fall back to Windows' own lookup so pages still open
        Err(e) if e.kind() != io::ErrorKind::NotFound => {
            use std::net::ToSocketAddrs;
            let addrs: Vec<IpAddr> = (name, 443).to_socket_addrs().map(|a| a.map(|s| s.ip()).collect()).unwrap_or_default();
            if addrs.is_empty() { Err(e) } else { Ok(addrs) }
        }
        other => other,
    })
}

/// Looks a well-known name up through `service` and says how it went, for the Settings page.
pub fn test(service: &str) -> String {
    let started = Instant::now();
    match ask(service, "example.com", TYPE_A) {
        Ok(a) if !a.addrs.is_empty() => {
            let ms = started.elapsed().as_millis();
            format!("Working: example.com is {} (answered in {ms} ms, over HTTPS)", a.addrs[0])
        }
        Ok(_) => "The service answered but gave no address".to_string(),
        Err(e) => format!("Couldn't reach the service: {e}"),
    }
}

/// Fetches a small text answer (at most 64 KB), for the address bar's search suggestions:
/// nothing is cached or kept, no cookies are sent, and it gives up after 3 seconds. `proxy` is
/// a WinINet proxy list like `http=127.0.0.1:8080 https=127.0.0.1:8080`, or `None` to connect
/// directly.
pub fn fetch_text(url: &str, proxy: Option<&str>) -> io::Result<Vec<u8>> {
    let net = match proxy {
        Some(p) => unsafe { InternetOpenW(w!("TrilogyWB"), INTERNET_OPEN_TYPE_PROXY.0, &HSTRING::from(p), w!("<local>"), 0) },
        None => unsafe { InternetOpenW(w!("TrilogyWB"), INTERNET_OPEN_TYPE_DIRECT.0, None, None, 0) },
    };
    if net.is_null() {
        return Err(io::Error::last_os_error());
    }
    let timeout: u32 = 3000;
    for option in [INTERNET_OPTION_CONNECT_TIMEOUT, INTERNET_OPTION_RECEIVE_TIMEOUT, INTERNET_OPTION_SEND_TIMEOUT] {
        let _ = unsafe { InternetSetOptionW(Some(net), option, Some(&timeout as *const u32 as *const _), 4) };
    }
    let flags = INTERNET_FLAG_RELOAD
        | INTERNET_FLAG_NO_CACHE_WRITE
        | INTERNET_FLAG_PRAGMA_NOCACHE
        | INTERNET_FLAG_SECURE
        | INTERNET_FLAG_NO_COOKIES
        | INTERNET_FLAG_NO_UI;
    let req = unsafe { InternetOpenUrlW(net, &HSTRING::from(url), None, flags, None) };
    let result = if req.is_null() {
        Err(io::Error::last_os_error())
    } else {
        let result = (|| {
            let mut status = 0u32;
            let mut len = 4u32;
            unsafe {
                HttpQueryInfoW(req, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER, Some(&mut status as *mut u32 as *mut _), &mut len, None)
            }
            .map_err(io::Error::other)?;
            if status != 200 {
                return Err(io::Error::other(format!("HTTP {status}")));
            }
            let mut body = Vec::new();
            let mut buf = [0u8; 4096];
            loop {
                let mut read = 0u32;
                unsafe { InternetReadFile(req, buf.as_mut_ptr() as *mut _, buf.len() as u32, &mut read) }.map_err(io::Error::other)?;
                if read == 0 || body.len() > 64 * 1024 {
                    break;
                }
                body.extend_from_slice(&buf[..read as usize]);
            }
            Ok(body)
        })();
        let _ = unsafe { InternetCloseHandle(req) };
        result
    };
    let _ = unsafe { InternetCloseHandle(net) };
    result
}
