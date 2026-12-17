//! Opening links that other programs hand to TrilogyWB.
//!
//! When TrilogyWB is the default browser, Windows starts `TrilogyWB.exe <link>` for every link
//! opened elsewhere. A TrilogyWB window that is already open takes those links as new tabs: the new
//! process finds it through a small file in the profile folder (a local port and a random key) and
//! closes again. `.onion` links go to a Tor window, and links Windows meant for Edge
//! (`microsoft-edge:...`) open as the plain web address inside them.

use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::time::Duration;

use percent_encoding::percent_decode_str;

const EDGE_SCHEME: &str = "microsoft-edge:";
/// The most a running window reads from one message.
const MAX_MESSAGE: u64 = 64 * 1024;

/// The link to open for a command-line argument, with links meant for Edge turned into the web
/// address they carry. Anything else comes back unchanged.
pub fn link_from_arg(arg: &str) -> String {
    let text = arg.trim();
    if text.len() < EDGE_SCHEME.len() || !text[..EDGE_SCHEME.len()].eq_ignore_ascii_case(EDGE_SCHEME) {
        return text.to_string();
    }
    let rest = text[EDGE_SCHEME.len()..].trim_start_matches('/');
    // microsoft-edge:?url=https%3A%2F%2Fexample.com&launchContext=...
    if let Some(query) = rest.strip_prefix('?') {
        for pair in query.split('&') {
            if let Some(value) = pair.strip_prefix("url=") {
                return percent_decode_str(value).decode_utf8_lossy().trim().to_string();
            }
        }
        return String::new();
    }
    // microsoft-edge:https://example.com
    rest.to_string()
}

/// Whether the link is a Tor onion address, which only a Tor window can open.
pub fn is_onion(url: &str) -> bool {
    let lower = url.trim().to_ascii_lowercase();
    let after_scheme = lower.split_once("://").map(|(_, r)| r).unwrap_or(&lower);
    let host_port = after_scheme.split(['/', '?', '#']).next().unwrap_or("");
    let host = host_port.rsplit('@').next().unwrap_or("");
    let host = host.split(':').next().unwrap_or("").trim_end_matches('.');
    host.ends_with(".onion") && host.len() > ".onion".len()
}

/// Hands the links to the TrilogyWB window that wrote `file`. True when that window took them;
/// false when no window is open (or it didn't answer), so this process should open its own.
/// An empty list asks the window to come to the front with a new tab.
pub fn send_to_running(file: &Path, links: &[String]) -> bool {
    let Ok(text) = std::fs::read_to_string(file) else { return false };
    let mut parts = text.split_whitespace();
    let (Some(port), Some(key)) = (parts.next().and_then(|p| p.parse::<u16>().ok()), parts.next()) else {
        return false;
    };
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(800)) else { return false };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));
    let mut message = format!("{key}\n");
    for link in links {
        message.push_str(&link.replace(['\r', '\n'], ""));
        message.push('\n');
    }
    if stream.write_all(message.as_bytes()).is_err() || stream.shutdown(std::net::Shutdown::Write).is_err() {
        return false;
    }
    let mut answer = String::new();
    let _ = stream.take(16).read_to_string(&mut answer);
    answer.trim() == "ok"
}

/// The window's side of `send_to_running`: remembers what it wrote, so a closing window doesn't
/// remove the file of a newer window (after a restart, the new one starts before the old one ends).
pub struct Listening {
    file: PathBuf,
    contents: String,
}

impl Listening {
    /// Removes the file `listen` wrote, when the window closes, unless a newer window wrote its own.
    pub fn stop(&self) {
        if std::fs::read_to_string(&self.file).map(|t| t == self.contents).unwrap_or(false) {
            let _ = std::fs::remove_file(&self.file);
        }
    }
}

/// Listens for links from TrilogyWB processes started later, and writes `file` so they can find this
/// window. `on_links` gets each list of links (possibly empty) on a background thread.
pub fn listen(file: &Path, on_links: impl Fn(Vec<String>) + Send + 'static) -> std::io::Result<Listening> {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
    let port = listener.local_addr()?.port();
    let key = new_key();
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let contents = format!("{port} {key}\n");
    std::fs::write(file, &contents)?;
    std::thread::spawn(move || {
        for stream in listener.incoming() {
            let Ok(mut stream) = stream else { continue };
            let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
            let mut text = String::new();
            if (&mut stream).take(MAX_MESSAGE).read_to_string(&mut text).is_err() {
                continue;
            }
            let mut lines = text.lines();
            if lines.next() != Some(key.as_str()) {
                continue;
            }
            let links: Vec<String> = lines.map(str::trim).filter(|l| !l.is_empty()).map(str::to_string).collect();
            let _ = stream.write_all(b"ok");
            on_links(links);
        }
    });
    Ok(Listening { file: file.to_path_buf(), contents })
}

/// The address to open for a Tor link typed without `http://`: onion sites mostly don't use https.
pub fn onion_address(text: &str) -> String {
    let t = text.trim();
    if t.contains("://") { t.to_string() } else { format!("http://{t}") }
}

/// A key other programs can't guess, so only TrilogyWB itself can hand links to the window.
fn new_key() -> String {
    use std::collections::hash_map::RandomState;
    use std::hash::{BuildHasher, Hasher};
    let mut key = String::new();
    for i in 0..4u64 {
        let mut h = RandomState::new().build_hasher();
        h.write_u64(i);
        h.write_u128(std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0));
        h.write_u32(std::process::id());
        key.push_str(&format!("{:016x}", h.finish()));
    }
    key
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;

    #[test]
    fn edge_links_become_web_addresses() {
        assert_eq!(link_from_arg("microsoft-edge:https://example.com/a?b=1"), "https://example.com/a?b=1");
        assert_eq!(link_from_arg("microsoft-edge://?url=https%3A%2F%2Fexample.com%2Fx%3Fy%3D2&launchContext1=Microsoft.Windows.Search"), "https://example.com/x?y=2");
        assert_eq!(link_from_arg("MICROSOFT-EDGE:?launchContext=a&url=https%3A%2F%2Fbing.com"), "https://bing.com");
        assert_eq!(link_from_arg("https://youtube.com"), "https://youtube.com");
        assert_eq!(link_from_arg("C:\\page.html"), "C:\\page.html");
        assert_eq!(link_from_arg("microsoft-edge:?nothing=1"), "");
    }

    #[test]
    fn onion_addresses() {
        assert!(is_onion("http://duckduckgogg42xjoc72x3sjasowoarfbgcmvfimaftt6twagswzczad.onion/"));
        assert!(is_onion("abc.onion"));
        assert!(is_onion("https://user@abc.onion:8080/path"));
        assert!(!is_onion("https://onion.com/"));
        assert!(!is_onion("https://example.com/page.onion"));
        assert!(!is_onion("https://.onion/"));
        assert_eq!(onion_address("abc.onion/x"), "http://abc.onion/x");
        assert_eq!(onion_address("https://abc.onion"), "https://abc.onion");
    }

    #[test]
    fn a_later_process_hands_links_to_the_open_window() {
        let dir = std::env::temp_dir().join(format!("twb-launch-{}", std::process::id()));
        let file = dir.join("running");
        assert!(!send_to_running(&file, &["https://a.com".into()]), "nothing open yet");
        let (tx, rx) = mpsc::channel();
        let listening = listen(&file, move |links| {
            let _ = tx.send(links);
        })
        .unwrap();
        assert!(send_to_running(&file, &["https://a.com".into(), "https://b.com/x\ny".into()]));
        assert_eq!(rx.recv_timeout(Duration::from_secs(3)).unwrap(), vec!["https://a.com".to_string(), "https://b.com/xy".to_string()]);
        assert!(send_to_running(&file, &[]));
        assert_eq!(rx.recv_timeout(Duration::from_secs(3)).unwrap(), Vec::<String>::new());

        // a wrong key is ignored
        let text = std::fs::read_to_string(&file).unwrap();
        let port = text.split_whitespace().next().unwrap();
        std::fs::write(dir.join("other"), format!("{port} wrongkey\n")).unwrap();
        assert!(!send_to_running(&dir.join("other"), &["https://evil.com".into()]));
        assert!(rx.recv_timeout(Duration::from_millis(300)).is_err());

        // a newer window's file stays
        let mine = std::fs::read_to_string(&file).unwrap();
        std::fs::write(&file, "1 newer\n").unwrap();
        listening.stop();
        assert!(file.exists());
        std::fs::write(&file, mine).unwrap();
        listening.stop();
        assert!(!file.exists());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
