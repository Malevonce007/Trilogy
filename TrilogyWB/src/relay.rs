//! A small SOCKS5 relay on this computer (127.0.0.1) that the browser sends its connections
//! through. It does two things for TrilogyWB's "secure DNS" and "get past provider blocks":
//!
//! - it looks up site names itself, with the lookup function it is given (DNS over HTTPS), so
//!   the internet provider's DNS never sees or changes them;
//! - optionally it sends the first message of a secure connection (the TLS "ClientHello", which
//!   names the site) in small pieces. Many provider filters only read that message when it
//!   arrives in one piece, so the site isn't recognised and isn't blocked. The connection is
//!   still encrypted end to end; nothing in it is read or changed.

use std::io::{self, Read, Write};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, Shutdown, SocketAddr, TcpListener, TcpStream};
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

/// Looks up a site name and gives its addresses.
pub type Resolver = Arc<dyn Fn(&str) -> io::Result<Vec<IpAddr>> + Send + Sync>;

#[derive(Default)]
pub struct Stats {
    pub connections: AtomicU64,
    pub lookups_failed: AtomicU64,
    pub connects_failed: AtomicU64,
}

pub struct Relay {
    /// The first port; `ports` has them all.
    pub port: u16,
    pub ports: Vec<u16>,
    pub stats: Arc<Stats>,
}

const CONNECT_TIMEOUT: Duration = Duration::from_secs(8);

/// Starts the relay on a free port of 127.0.0.1.
pub fn start(resolve: Resolver, split_hello: bool) -> io::Result<Relay> {
    start_many(resolve, split_hello, 1)
}

/// Starts the relay on `count` free ports of 127.0.0.1 that all do the same.
pub fn start_many(resolve: Resolver, split_hello: bool, count: usize) -> io::Result<Relay> {
    let stats = Arc::new(Stats::default());
    let mut ports = Vec::new();
    for _ in 0..count.max(1) {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
        ports.push(listener.local_addr()?.port());
        let (resolve, st) = (resolve.clone(), stats.clone());
        std::thread::Builder::new().name("twb-relay".into()).stack_size(128 * 1024).spawn(move || {
            for client in listener.incoming().flatten() {
                let (resolve, st) = (resolve.clone(), st.clone());
                let _ = std::thread::Builder::new().stack_size(128 * 1024).spawn(move || {
                    let _ = serve(client, &resolve, split_hello, &st);
                });
            }
        })?;
    }
    Ok(Relay { port: ports[0], ports, stats })
}

fn serve(mut client: TcpStream, resolve: &Resolver, split_hello: bool, stats: &Stats) -> io::Result<()> {
    client.set_nodelay(true)?;
    client.set_read_timeout(Some(Duration::from_secs(20)))?;
    let mut first = [0u8; 1];
    client.read_exact(&mut first)?;
    let (target, port, socks) = if first[0] == b'C' {
        // HTTP "CONNECT host:port" (TrilogyWB's own downloads use it); the browser uses SOCKS5
        let (target, port) = read_http_connect(&mut client)?;
        (target, port, false)
    } else if first[0] == 5 {
        let (target, port) = read_socks_request(&mut client)?;
        (target, port, true)
    } else {
        return Err(io::Error::other("not SOCKS5 or CONNECT"));
    };
    let fail = |client: &mut TcpStream, code: u8| {
        if socks { reply(client, code) } else { client.write_all(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n") }
    };
    stats.connections.fetch_add(1, Ordering::Relaxed);

    let addrs = match target {
        Target::Ip(ip) => vec![ip],
        Target::Name(name) => match name.parse::<IpAddr>() {
            Ok(ip) => vec![ip],
            Err(_) => match resolve(&name) {
                Ok(a) if !a.is_empty() => a,
                _ => {
                    stats.lookups_failed.fetch_add(1, Ordering::Relaxed);
                    fail(&mut client, 4)?; // host unreachable
                    return Ok(());
                }
            },
        },
    };
    let Some(server) = connect_any(&addrs, port) else {
        stats.connects_failed.fetch_add(1, Ordering::Relaxed);
        fail(&mut client, 5)?; // connection refused
        return Ok(());
    };
    if socks {
        reply(&mut client, 0)?;
    } else {
        client.write_all(b"HTTP/1.1 200 Connection established\r\n\r\n")?;
    }
    client.set_read_timeout(None)?;
    pump(client, server, split_hello)
}

/// Reads the rest of a SOCKS5 greeting and request (the version byte was already read).
fn read_socks_request(client: &mut TcpStream) -> io::Result<(Target, u16)> {
    // greeting: version 5, list of methods; we take "no authentication"
    let mut count = [0u8; 1];
    client.read_exact(&mut count)?;
    let mut methods = vec![0u8; count[0] as usize];
    client.read_exact(&mut methods)?;
    if !methods.contains(&0) {
        client.write_all(&[5, 0xFF])?;
        return Err(io::Error::other("no usable method"));
    }
    client.write_all(&[5, 0])?;

    // request: version, command, reserved, address type, address, port
    let mut req = [0u8; 4];
    client.read_exact(&mut req)?;
    if req[0] != 5 || req[1] != 1 {
        reply(client, 7)?; // only CONNECT
        return Err(io::Error::other("unsupported command"));
    }
    let target = match req[3] {
        1 => {
            let mut a = [0u8; 4];
            client.read_exact(&mut a)?;
            Target::Ip(IpAddr::V4(Ipv4Addr::from(a)))
        }
        4 => {
            let mut a = [0u8; 16];
            client.read_exact(&mut a)?;
            Target::Ip(IpAddr::V6(Ipv6Addr::from(a)))
        }
        3 => {
            let mut len = [0u8; 1];
            client.read_exact(&mut len)?;
            let mut name = vec![0u8; len[0] as usize];
            client.read_exact(&mut name)?;
            Target::Name(String::from_utf8(name).map_err(|_| io::Error::other("bad name"))?)
        }
        _ => {
            reply(client, 8)?;
            return Err(io::Error::other("bad address type"));
        }
    };
    let mut port = [0u8; 2];
    client.read_exact(&mut port)?;
    Ok((target, u16::from_be_bytes(port)))
}

/// Reads an HTTP proxy request "CONNECT host:port HTTP/1.1" and its headers (the "C" was read).
fn read_http_connect(client: &mut TcpStream) -> io::Result<(Target, u16)> {
    let mut head = vec![b'C'];
    let mut byte = [0u8; 1];
    while !head.ends_with(b"\r\n\r\n") {
        if head.len() > 8192 {
            return Err(io::Error::other("request too long"));
        }
        client.read_exact(&mut byte)?;
        head.push(byte[0]);
    }
    match parse_connect(&head) {
        Some(t) => Ok(t),
        None => {
            client.write_all(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n")?;
            Err(io::Error::other("not a CONNECT request"))
        }
    }
}

/// "CONNECT example.com:443 HTTP/1.1" -> (example.com, 443); "[::1]:443" works too.
fn parse_connect(head: &[u8]) -> Option<(Target, u16)> {
    let line = std::str::from_utf8(head).ok()?.lines().next()?;
    let mut parts = line.split_whitespace();
    if parts.next()? != "CONNECT" {
        return None;
    }
    let authority = parts.next()?;
    let (host, port) = authority.rsplit_once(':')?;
    let port: u16 = port.parse().ok()?;
    let host = host.trim_start_matches('[').trim_end_matches(']');
    if host.is_empty() {
        return None;
    }
    let target = match host.parse::<IpAddr>() {
        Ok(ip) => Target::Ip(ip),
        Err(_) => Target::Name(host.to_string()),
    };
    Some((target, port))
}

enum Target {
    Ip(IpAddr),
    Name(String),
}

fn reply(client: &mut TcpStream, code: u8) -> io::Result<()> {
    client.write_all(&[5, code, 0, 1, 0, 0, 0, 0, 0, 0])
}

/// Tries the addresses in order, IPv4 first (IPv6 often isn't routed at home).
fn connect_any(addrs: &[IpAddr], port: u16) -> Option<TcpStream> {
    let mut sorted: Vec<&IpAddr> = addrs.iter().filter(|a| a.is_ipv4()).collect();
    sorted.extend(addrs.iter().filter(|a| a.is_ipv6()));
    for ip in sorted.into_iter().take(4) {
        if let Ok(s) = TcpStream::connect_timeout(&SocketAddr::new(*ip, port), CONNECT_TIMEOUT) {
            let _ = s.set_nodelay(true);
            return Some(s);
        }
    }
    None
}

/// Copies both ways until either side closes.
fn pump(client: TcpStream, server: TcpStream, split_hello: bool) -> io::Result<()> {
    let (mut c_read, mut s_write) = (client.try_clone()?, server.try_clone()?);
    let up = std::thread::Builder::new().stack_size(64 * 1024).spawn(move || {
        let mut buf = vec![0u8; 16 * 1024];
        let mut first = split_hello;
        loop {
            let n = match c_read.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => n,
            };
            let points = if std::mem::take(&mut first) { first_packet_cuts(&buf[..n]) } else { Vec::new() };
            let ok = if !points.is_empty() {
                write_split(&mut s_write, &buf[..n], &points)
            } else {
                s_write.write_all(&buf[..n])
            };
            if ok.is_err() {
                break;
            }
        }
        let _ = s_write.shutdown(Shutdown::Write);
    })?;
    let (mut s_read, mut c_write) = (server, client);
    let _ = io::copy(&mut s_read, &mut c_write);
    let _ = c_write.shutdown(Shutdown::Write);
    let _ = up.join();
    Ok(())
}

/// A TLS handshake record holding a ClientHello.
pub fn is_client_hello(data: &[u8]) -> bool {
    data.len() > 5 && data[0] == 0x16 && data[1] == 3 && data[5] == 1
}

/// Where to cut a ClientHello: inside the site name when it can be found, so that no piece holds
/// the whole name, otherwise after the first few bytes.
pub fn split_points(hello: &[u8]) -> Vec<usize> {
    let mut points = vec![1];
    if let Some((start, len)) = sni_position(hello) {
        let mid = start + len / 2;
        if mid > 1 && mid < hello.len() {
            points.push(mid);
        }
    } else if hello.len() > 40 {
        points.push(40);
    }
    points
}

/// Where to cut the first thing the browser sends: a TLS hello, or a plain web request (cut
/// inside its Host line). Nothing for anything else.
pub fn first_packet_cuts(data: &[u8]) -> Vec<usize> {
    if is_client_hello(data) {
        return split_points(data);
    }
    let methods: [&[u8]; 6] = [b"GET ", b"POST ", b"HEAD ", b"PUT ", b"OPTIONS ", b"DELETE "];
    if !methods.iter().any(|m| data.starts_with(m)) {
        return Vec::new();
    }
    let lower = data.to_ascii_lowercase();
    match lower.windows(8).position(|w| w == b"\r\nhost: ") {
        Some(at) => {
            let value = at + 8;
            let end = lower[value..].iter().position(|&c| c == b'\r').map_or(data.len(), |e| value + e);
            let mid = value + (end - value) / 2;
            if mid > value && mid < data.len() { vec![value - 2, mid] } else { vec![value - 2] }
        }
        None => Vec::new(),
    }
}

fn write_split(out: &mut TcpStream, data: &[u8], points: &[usize]) -> io::Result<()> {
    let mut from = 0;
    for &at in points {
        out.write_all(&data[from..at])?;
        out.flush()?;
        // a short pause makes the pieces leave as separate packets
        std::thread::sleep(Duration::from_millis(2));
        from = at;
    }
    out.write_all(&data[from..])
}

/// The position and length of the site name (server_name extension) in a ClientHello.
pub fn sni_position(h: &[u8]) -> Option<(usize, usize)> {
    // record header (5) + handshake header (4) + version (2) + random (32)
    let mut p = 5 + 4 + 2 + 32;
    let sid = *h.get(p)? as usize;
    p += 1 + sid;
    let suites = u16::from_be_bytes([*h.get(p)?, *h.get(p + 1)?]) as usize;
    p += 2 + suites;
    let comp = *h.get(p)? as usize;
    p += 1 + comp;
    let ext_total = u16::from_be_bytes([*h.get(p)?, *h.get(p + 1)?]) as usize;
    p += 2;
    let end = (p + ext_total).min(h.len());
    while p + 4 <= end {
        let kind = u16::from_be_bytes([h[p], h[p + 1]]);
        let len = u16::from_be_bytes([h[p + 2], h[p + 3]]) as usize;
        if kind == 0 {
            // list length (2), name type (1), name length (2), name
            let name_len = u16::from_be_bytes([*h.get(p + 7)?, *h.get(p + 8)?]) as usize;
            let start = p + 9;
            return (start + name_len <= h.len()).then_some((start, name_len));
        }
        p += 4 + len;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cuts_plain_requests_inside_the_host() {
        let req = b"GET / HTTP/1.1\r\nHost: example.com\r\nAccept: */*\r\n\r\n";
        let cuts = first_packet_cuts(req);
        assert_eq!(cuts.len(), 2);
        let host_at = req.windows(4).position(|w| w == b"Host").unwrap();
        assert!(cuts[0] > host_at && cuts[0] < host_at + 6);
        let (a, b) = req.split_at(cuts[1]);
        assert!(!a.ends_with(b"example.com") && !b.starts_with(b"example.com"));
        assert!(first_packet_cuts(b"\x00\x01binary").is_empty());
    }

    fn hello(name: &str) -> Vec<u8> {
        let mut body = vec![3, 3];
        body.extend_from_slice(&[7u8; 32]);
        body.push(0); // session id
        body.extend_from_slice(&[0, 2, 0x13, 0x01]); // one cipher suite
        body.extend_from_slice(&[1, 0]); // compression
        let mut sni = Vec::new();
        let n = name.as_bytes();
        sni.extend_from_slice(&((n.len() + 3) as u16).to_be_bytes());
        sni.push(0);
        sni.extend_from_slice(&(n.len() as u16).to_be_bytes());
        sni.extend_from_slice(n);
        let mut exts = vec![0, 0x0b, 0, 2, 1, 0]; // ec_point_formats first
        exts.extend_from_slice(&[0, 0]);
        exts.extend_from_slice(&(sni.len() as u16).to_be_bytes());
        exts.extend_from_slice(&sni);
        body.extend_from_slice(&(exts.len() as u16).to_be_bytes());
        body.extend_from_slice(&exts);
        let mut hs = vec![1, 0];
        hs.extend_from_slice(&(body.len() as u16).to_be_bytes());
        hs.extend_from_slice(&body);
        let mut rec = vec![0x16, 3, 1];
        rec.extend_from_slice(&(hs.len() as u16).to_be_bytes());
        rec.extend_from_slice(&hs);
        rec
    }

    #[test]
    fn finds_and_splits_site_name() {
        let h = hello("blocked.example.com");
        assert!(is_client_hello(&h));
        let (start, len) = sni_position(&h).unwrap();
        assert_eq!(&h[start..start + len], b"blocked.example.com");
        let pts = split_points(&h);
        assert_eq!(pts[0], 1);
        assert!(pts[1] > start && pts[1] < start + len, "cut inside the name");
        assert!(!is_client_hello(b"GET / HTTP/1.1\r\n"));
        for cut in 0..h.len() {
            let _ = sni_position(&h[..cut]);
            let _ = split_points(&h[..cut]);
        }
    }

    fn echo_server() -> u16 {
        let l = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for s in l.incoming().flatten() {
                std::thread::spawn(move || {
                    let mut r = s.try_clone().unwrap();
                    let mut w = s;
                    let _ = io::copy(&mut r, &mut w);
                });
            }
        });
        port
    }

    fn socks_connect(relay: u16, name: &str, port: u16) -> (TcpStream, u8) {
        let mut s = TcpStream::connect((Ipv4Addr::LOCALHOST, relay)).unwrap();
        s.write_all(&[5, 1, 0]).unwrap();
        let mut r = [0u8; 2];
        s.read_exact(&mut r).unwrap();
        assert_eq!(r, [5, 0]);
        let mut req = vec![5, 1, 0, 3, name.len() as u8];
        req.extend_from_slice(name.as_bytes());
        req.extend_from_slice(&port.to_be_bytes());
        s.write_all(&req).unwrap();
        let mut rep = [0u8; 10];
        s.read_exact(&mut rep).unwrap();
        (s, rep[1])
    }

    #[test]
    fn relays_through_its_own_lookup() {
        let target = echo_server();
        let resolve: Resolver = Arc::new(|name: &str| {
            if name == "site.test" { Ok(vec![IpAddr::V4(Ipv4Addr::LOCALHOST)]) } else { Err(io::Error::other("no")) }
        });
        let relay = start_many(resolve, true, 3).unwrap();
        assert_eq!(relay.ports.len(), 3);
        assert_eq!(relay.port, relay.ports[0]);
        let (mut s, code) = socks_connect(relay.ports[2], "site.test", target);
        assert_eq!(code, 0);
        let h = hello("site.test");
        s.write_all(&h).unwrap();
        let mut back = vec![0u8; h.len()];
        s.read_exact(&mut back).unwrap();
        assert_eq!(back, h, "data arrives whole and unchanged");
        let (_s, code) = socks_connect(relay.port, "unknown.test", target);
        assert_eq!(code, 4, "a name that can't be looked up is reported");
        assert_eq!(relay.stats.lookups_failed.load(Ordering::Relaxed), 1);
    }

    #[test]
    fn takes_http_connect_too() {
        let target = echo_server();
        let resolve: Resolver = Arc::new(|name: &str| {
            if name == "site.test" { Ok(vec![IpAddr::V4(Ipv4Addr::LOCALHOST)]) } else { Err(io::Error::other("no")) }
        });
        let relay = start(resolve, true).unwrap();
        let mut s = TcpStream::connect((Ipv4Addr::LOCALHOST, relay.port)).unwrap();
        s.write_all(format!("CONNECT site.test:{target} HTTP/1.1\r\nHost: site.test:{target}\r\n\r\n").as_bytes()).unwrap();
        let want = b"HTTP/1.1 200 Connection established\r\n\r\n";
        let mut got = vec![0u8; want.len()];
        s.read_exact(&mut got).unwrap();
        assert_eq!(got, want);
        s.write_all(b"ping").unwrap();
        let mut back = [0u8; 4];
        s.read_exact(&mut back).unwrap();
        assert_eq!(&back, b"ping");

        let mut bad = TcpStream::connect((Ipv4Addr::LOCALHOST, relay.port)).unwrap();
        bad.write_all(b"CONNECT nowhere.test:443 HTTP/1.1\r\n\r\n").unwrap();
        let mut line = [0u8; 12];
        bad.read_exact(&mut line).unwrap();
        assert_eq!(&line, b"HTTP/1.1 502");
        assert!(parse_connect(b"GET / HTTP/1.1\r\n\r\n").is_none());
        assert!(matches!(parse_connect(b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n"), Some((Target::Ip(_), 443))));
    }
}
