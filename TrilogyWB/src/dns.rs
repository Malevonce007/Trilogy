//! Secure DNS: site names are looked up over HTTPS (DNS over HTTPS, RFC 8484) instead of through
//! the internet provider's DNS, which can see and change the answers.
//!
//! This module builds the questions and reads the answers; the HTTPS request itself is made by
//! the Windows part of the program. Answers are kept for as long as they say they're valid.

use std::collections::{HashMap, HashSet};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};
use std::sync::{Condvar, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub const TYPE_A: u16 = 1;
pub const TYPE_AAAA: u16 = 28;
const TYPE_CNAME: u16 = 5;

/// A DNS question for `name`, in the wire format.
pub fn build_query(name: &str, qtype: u16) -> Option<Vec<u8>> {
    let name = name.trim_end_matches('.');
    if name.is_empty() || name.len() > 253 {
        return None;
    }
    // id 0 is recommended for DNS over HTTPS (better caching); recursion desired
    let mut q = vec![0, 0, 0x01, 0x00, 0, 1, 0, 0, 0, 0, 0, 0];
    for label in name.split('.') {
        if label.is_empty() || label.len() > 63 || !label.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_') {
            return None;
        }
        q.push(label.len() as u8);
        q.extend_from_slice(label.to_ascii_lowercase().as_bytes());
    }
    q.push(0);
    q.extend_from_slice(&qtype.to_be_bytes());
    q.extend_from_slice(&1u16.to_be_bytes()); // class IN
    Some(q)
}

/// The query as it goes in a GET request: `?dns=` and base64url without padding.
pub fn query_param(query: &[u8]) -> String {
    const ABC: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = String::with_capacity(query.len() * 4 / 3 + 4);
    for chunk in query.chunks(3) {
        let n = (chunk[0] as u32) << 16 | (*chunk.get(1).unwrap_or(&0) as u32) << 8 | *chunk.get(2).unwrap_or(&0) as u32;
        let chars = chunk.len() + 1;
        for i in 0..chars {
            out.push(ABC[(n >> (18 - 6 * i) & 63) as usize] as char);
        }
    }
    out
}

/// What an answer said.
#[derive(Debug, PartialEq, Eq)]
pub struct Answer {
    pub addrs: Vec<IpAddr>,
    /// How long the answer may be kept.
    pub ttl: u32,
    /// The name doesn't exist.
    pub nxdomain: bool,
}

fn skip_name(msg: &[u8], mut pos: usize) -> Option<usize> {
    loop {
        let len = *msg.get(pos)? as usize;
        if len == 0 {
            return Some(pos + 1);
        }
        if len & 0xC0 == 0xC0 {
            msg.get(pos + 1)?;
            return Some(pos + 2);
        }
        if len & 0xC0 != 0 {
            return None;
        }
        pos += 1 + len;
    }
}

fn u16_at(msg: &[u8], pos: usize) -> Option<u16> {
    Some(u16::from_be_bytes([*msg.get(pos)?, *msg.get(pos + 1)?]))
}

/// Reads the addresses of type `qtype` from an answer. CNAME records are followed by simply
/// taking every address record in the answer section, which is how resolvers return them.
pub fn parse_response(msg: &[u8], qtype: u16) -> Option<Answer> {
    if msg.len() < 12 || msg[2] & 0x80 == 0 {
        return None; // too short, or not a response
    }
    let rcode = msg[3] & 0x0F;
    let qdcount = u16_at(msg, 4)? as usize;
    let ancount = u16_at(msg, 6)? as usize;
    if rcode == 3 {
        return Some(Answer { addrs: Vec::new(), ttl: 60, nxdomain: true });
    }
    if rcode != 0 {
        return None;
    }
    let mut pos = 12;
    for _ in 0..qdcount {
        pos = skip_name(msg, pos)? + 4;
    }
    let mut addrs = Vec::new();
    let mut ttl = u32::MAX;
    for _ in 0..ancount {
        pos = skip_name(msg, pos)?;
        let rtype = u16_at(msg, pos)?;
        let rttl = u32::from_be_bytes([*msg.get(pos + 4)?, *msg.get(pos + 5)?, *msg.get(pos + 6)?, *msg.get(pos + 7)?]);
        let rdlen = u16_at(msg, pos + 8)? as usize;
        let data = msg.get(pos + 10..pos + 10 + rdlen)?;
        pos += 10 + rdlen;
        match (rtype, data.len()) {
            (TYPE_A, 4) if qtype == TYPE_A => {
                addrs.push(IpAddr::V4(Ipv4Addr::new(data[0], data[1], data[2], data[3])));
                ttl = ttl.min(rttl);
            }
            (TYPE_AAAA, 16) if qtype == TYPE_AAAA => {
                let mut b = [0u8; 16];
                b.copy_from_slice(data);
                addrs.push(IpAddr::V6(Ipv6Addr::from(b)));
                ttl = ttl.min(rttl);
            }
            (TYPE_CNAME, _) => ttl = ttl.min(rttl),
            _ => {}
        }
    }
    if ttl == u32::MAX {
        ttl = 60;
    }
    Some(Answer { addrs, ttl: ttl.clamp(30, 6 * 3600), nxdomain: false })
}

/// How long past its end an answer may still be used while a fresh one is fetched.
pub const STALE_FOR: Duration = Duration::from_secs(24 * 3600);

/// What the cache knows about a name.
#[derive(Debug, PartialEq)]
pub enum Hit {
    Fresh(Vec<IpAddr>),
    /// Ran out a little while ago: good to use now, but look it up again in the background.
    Stale(Vec<IpAddr>),
}

/// Remembers answers, also across restarts (see `save` and `load`), and makes sure a name is
/// looked up only once at a time.
#[derive(Default)]
pub struct Cache {
    map: Mutex<HashMap<String, (Vec<IpAddr>, SystemTime)>>,
    busy: Mutex<HashSet<String>>,
    done: Condvar,
}

impl Cache {
    pub fn get(&self, name: &str) -> Option<Vec<IpAddr>> {
        match self.lookup(name)? {
            Hit::Fresh(a) => Some(a),
            Hit::Stale(_) => None,
        }
    }

    pub fn lookup(&self, name: &str) -> Option<Hit> {
        let map = self.map.lock().ok()?;
        let (addrs, until) = map.get(&name.to_ascii_lowercase())?;
        let now = SystemTime::now();
        if now < *until {
            Some(Hit::Fresh(addrs.clone()))
        } else if now < *until + STALE_FOR {
            Some(Hit::Stale(addrs.clone()))
        } else {
            None
        }
    }

    pub fn put(&self, name: &str, addrs: Vec<IpAddr>, ttl: u32) {
        if let Ok(mut map) = self.map.lock() {
            if map.len() > 5000 {
                let now = SystemTime::now();
                map.retain(|_, (_, until)| *until + STALE_FOR > now);
            }
            map.insert(name.to_ascii_lowercase(), (addrs, SystemTime::now() + Duration::from_secs(ttl as u64)));
        }
    }

    /// Marks `name` as being looked up. Gives false if another thread already is; it waits for
    /// that lookup to finish first (at most `wait`), so the caller can read the cache.
    pub fn begin(&self, name: &str, wait: Duration) -> bool {
        let key = name.to_ascii_lowercase();
        let Ok(mut busy) = self.busy.lock() else { return true };
        if busy.insert(key.clone()) {
            return true;
        }
        let start = Instant::now();
        while busy.contains(&key) {
            let left = wait.saturating_sub(start.elapsed());
            if left.is_zero() {
                break;
            }
            match self.done.wait_timeout(busy, left) {
                Ok((b, _)) => busy = b,
                Err(_) => return false,
            }
        }
        false
    }

    /// Ends what `begin` started.
    pub fn end(&self, name: &str) {
        if let Ok(mut busy) = self.busy.lock() {
            busy.remove(&name.to_ascii_lowercase());
        }
        self.done.notify_all();
    }

    /// The answers as text, one name per line: `name seconds-since-1970 ip ip ...`.
    pub fn save(&self) -> String {
        let Ok(map) = self.map.lock() else { return String::new() };
        let now = SystemTime::now();
        let mut out = String::new();
        for (name, (addrs, until)) in map.iter() {
            if *until + STALE_FOR <= now || addrs.is_empty() {
                continue;
            }
            let secs = until.duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
            out.push_str(name);
            out.push(' ');
            out.push_str(&secs.to_string());
            for a in addrs {
                out.push(' ');
                out.push_str(&a.to_string());
            }
            out.push('\n');
        }
        out
    }

    /// Reads what `save` wrote; lines that don't make sense are skipped.
    pub fn load(&self, text: &str) {
        let Ok(mut map) = self.map.lock() else { return };
        for line in text.lines() {
            let mut parts = line.split_whitespace();
            let (Some(name), Some(secs)) = (parts.next(), parts.next()) else { continue };
            let Ok(secs) = secs.parse::<u64>() else { continue };
            let addrs: Vec<IpAddr> = parts.filter_map(|p| p.parse().ok()).collect();
            if addrs.is_empty() || name.len() > 253 {
                continue;
            }
            map.insert(name.to_ascii_lowercase(), (addrs, UNIX_EPOCH + Duration::from_secs(secs)));
        }
    }
}

/// The DNS-over-HTTPS addresses to try for a service, the ones by IP first so that the service
/// can be reached even when the provider's DNS hides its name.
pub fn service_urls(template: &str) -> Vec<String> {
    let by_ip = match template {
        "https://cloudflare-dns.com/dns-query" => Some("https://1.1.1.1/dns-query"),
        "https://dns.google/dns-query" => Some("https://8.8.8.8/dns-query"),
        "https://dns.quad9.net/dns-query" => Some("https://9.9.9.9/dns-query"),
        _ => None,
    };
    by_ip.into_iter().map(str::to_string).chain(std::iter::once(template.to_string())).collect()
}

/// The full GET address for a question.
pub fn get_url(service: &str, query: &[u8]) -> String {
    let sep = if service.contains('?') { '&' } else { '?' };
    format!("{service}{sep}dns={}", query_param(query))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn query_matches_rfc_example() {
        // RFC 8484 section 4.1.1: www.example.com, type A, id 0
        let q = build_query("www.example.com", TYPE_A).unwrap();
        assert_eq!(query_param(&q), "AAABAAABAAAAAAAAA3d3dwdleGFtcGxlA2NvbQAAAQAB");
        assert!(build_query("bad name.com", TYPE_A).is_none());
        assert!(build_query("", TYPE_A).is_none());
        assert_eq!(get_url("https://1.1.1.1/dns-query", &q), "https://1.1.1.1/dns-query?dns=AAABAAABAAAAAAAAA3d3dwdleGFtcGxlA2NvbQAAAQAB");
    }

    fn answer(rcode: u8, records: &[(u16, u32, Vec<u8>)]) -> Vec<u8> {
        let mut m = vec![0, 0, 0x81, 0x80 | rcode, 0, 1, 0, records.len() as u8, 0, 0, 0, 0];
        m.extend_from_slice(&[3, b'w', b'w', b'w', 7, b'e', b'x', b'a', b'm', b'p', b'l', b'e', 3, b'c', b'o', b'm', 0, 0, 1, 0, 1]);
        for (t, ttl, data) in records {
            m.extend_from_slice(&[0xC0, 12]);
            m.extend_from_slice(&t.to_be_bytes());
            m.extend_from_slice(&[0, 1]);
            m.extend_from_slice(&ttl.to_be_bytes());
            m.extend_from_slice(&(data.len() as u16).to_be_bytes());
            m.extend_from_slice(data);
        }
        m
    }

    #[test]
    fn reads_addresses_through_cname() {
        let cname = vec![3, b'c', b'd', b'n', 0xC0, 16];
        let msg = answer(0, &[(TYPE_CNAME, 300, cname), (TYPE_A, 120, vec![93, 184, 216, 34]), (TYPE_A, 500, vec![1, 2, 3, 4])]);
        let a = parse_response(&msg, TYPE_A).unwrap();
        assert_eq!(a.addrs, vec!["93.184.216.34".parse::<IpAddr>().unwrap(), "1.2.3.4".parse().unwrap()]);
        assert_eq!(a.ttl, 120);
        assert!(!a.nxdomain);
        assert!(parse_response(&msg, TYPE_AAAA).unwrap().addrs.is_empty());
        let six = answer(0, &[(TYPE_AAAA, 60, vec![0x26, 0x06, 0x28, 0, 0x02, 0x20, 0, 1, 0x2, 0x48, 0x18, 0x93, 0x25, 0xc8, 0x19, 0x46])]);
        assert_eq!(parse_response(&six, TYPE_AAAA).unwrap().addrs, vec!["2606:2800:220:1:248:1893:25c8:1946".parse::<IpAddr>().unwrap()]);
    }

    #[test]
    fn handles_errors_and_garbage() {
        assert!(parse_response(&answer(3, &[]), TYPE_A).unwrap().nxdomain);
        assert!(parse_response(&answer(2, &[]), TYPE_A).is_none());
        assert!(parse_response(b"<html>blocked</html>", TYPE_A).is_none());
        let mut cut = answer(0, &[(TYPE_A, 60, vec![1, 2, 3, 4])]);
        cut.truncate(cut.len() - 2);
        assert!(parse_response(&cut, TYPE_A).is_none());
        for n in 0..64 {
            let junk: Vec<u8> = (0..n).map(|i| (i * 37 + n) as u8 | 0x80).collect();
            let _ = parse_response(&junk, TYPE_A);
        }
    }

    #[test]
    fn cache_and_services() {
        let c = Cache::default();
        c.put("Example.com", vec!["1.2.3.4".parse().unwrap()], 60);
        assert_eq!(c.get("example.COM").unwrap().len(), 1);
        assert!(c.get("other.com").is_none());
        assert_eq!(service_urls("https://dns.google/dns-query"), vec!["https://8.8.8.8/dns-query", "https://dns.google/dns-query"]);
        assert_eq!(service_urls("https://x.example/q"), vec!["https://x.example/q"]);
    }

    #[test]
    fn cache_keeps_stale_answers_and_survives_a_restart() {
        let c = Cache::default();
        c.put("a.com", vec!["1.2.3.4".parse().unwrap()], 60);
        c.load("old.com 1000 9.9.9.9\nrecent.com 0 1.1.1.1\njunk line\nnoaddr.com 5\n");
        assert!(c.lookup("old.com").is_none()); // far past its end
        let then = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs() - 60;
        c.load(&format!("late.com {then} 5.6.7.8 ::1\n"));
        assert_eq!(c.lookup("late.com"), Some(Hit::Stale(vec!["5.6.7.8".parse().unwrap(), "::1".parse().unwrap()])));
        assert!(c.get("late.com").is_none());
        let text = c.save();
        let again = Cache::default();
        again.load(&text);
        assert_eq!(again.get("a.com"), Some(vec!["1.2.3.4".parse().unwrap()]));
        assert!(matches!(again.lookup("late.com"), Some(Hit::Stale(_))));
    }

    #[test]
    fn one_lookup_per_name_at_a_time() {
        let c = std::sync::Arc::new(Cache::default());
        assert!(c.begin("x.com", Duration::from_millis(10)));
        let c2 = c.clone();
        let waiter = std::thread::spawn(move || {
            let first = c2.begin("X.com", Duration::from_secs(5));
            (first, c2.get("x.com"))
        });
        std::thread::sleep(Duration::from_millis(50));
        c.put("x.com", vec!["1.1.1.1".parse().unwrap()], 60);
        c.end("x.com");
        let (first, hit) = waiter.join().unwrap();
        assert!(!first);
        assert!(hit.is_some());
        assert!(c.begin("x.com", Duration::from_millis(10)));
    }
}
