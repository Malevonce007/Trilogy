//! The Tor window: getting Tor from the Tor Project, unpacking it, and the settings Tor runs with.
//!
//! TrilogyWB doesn't carry Tor itself. The first time a Tor window opens it downloads the official
//! "Tor Expert Bundle" for Windows from dist.torproject.org, checks it against the SHA-256 list the
//! Tor Project publishes next to it, and unpacks it into `%LOCALAPPDATA%\TrilogyWB\tor`.

use std::collections::HashMap;
use std::io::{self, Read};
use std::path::{Component, Path, PathBuf};

use serde::Deserialize;
use sha2::{Digest, Sha256};

/// Where the Tor Project keeps its releases.
pub const DIST: &str = "https://dist.torproject.org/torbrowser/";

/// The list of files and their SHA-256 in a release folder.
pub const SUMS: &str = "sha256sums-unsigned-build.txt";

/// The bridge choices offered, by the name the Tor Project uses in its bridge list.
pub const BRIDGES: &[(&str, &str)] = &[
    ("", "No bridge (fastest)"),
    ("obfs4", "obfs4 (when Tor is blocked)"),
    ("snowflake", "Snowflake (when Tor is blocked)"),
    ("webtunnel", "WebTunnel (when Tor is blocked)"),
    ("meek", "meek (last resort, slow)"),
];

/// The file name of the Tor Expert Bundle for 64-bit Windows.
pub fn bundle_name(version: &str) -> String {
    format!("tor-expert-bundle-windows-x86_64-{version}.tar.gz")
}

/// The stable release folders in the listing at [`DIST`], newest first ("14.0.4", not "14.5a3").
pub fn versions_from_index(html: &str) -> Vec<String> {
    let mut found: Vec<String> = html
        .split("href=\"")
        .skip(1)
        .filter_map(|rest| rest.split('"').next())
        .filter_map(|href| href.strip_suffix('/'))
        .filter(|v| v.starts_with(|c: char| c.is_ascii_digit()) && v.chars().all(|c| c.is_ascii_digit() || c == '.') && v.contains('.'))
        .map(str::to_string)
        .collect();
    let key = |v: &String| v.split('.').map(|p| p.parse::<u32>().unwrap_or(0)).collect::<Vec<_>>();
    found.sort_by_key(|v| std::cmp::Reverse(key(v)));
    found.dedup();
    found
}

/// The SHA-256 of `file` in a `sha256sums` listing ("<64 hex>  <name>" lines).
pub fn sha_for(sums: &str, file: &str) -> Option<[u8; 32]> {
    for line in sums.lines() {
        let mut parts = line.split_whitespace();
        let (Some(hex), Some(name)) = (parts.next(), parts.next()) else { continue };
        if name.trim_start_matches('*') != file || hex.len() != 64 {
            continue;
        }
        let mut out = [0u8; 32];
        for (i, byte) in out.iter_mut().enumerate() {
            *byte = u8::from_str_radix(hex.get(i * 2..i * 2 + 2)?, 16).ok()?;
        }
        return Some(out);
    }
    None
}

/// True when `data` has the SHA-256 `want`.
pub fn sha_matches(data: &[u8], want: &[u8; 32]) -> bool {
    Sha256::digest(data).as_slice() == want.as_slice()
}

/// Unpacks a `.tar.gz` into `dest`. Only plain files and folders are written, and only inside
/// `dest`: names with `..`, a drive or a leading slash are refused.
pub fn unpack_tar_gz(data: &[u8], dest: &Path) -> io::Result<usize> {
    let mut tar = Vec::new();
    flate2::read::GzDecoder::new(data).read_to_end(&mut tar)?;
    unpack_tar(&tar, dest)
}

fn tar_field(field: &[u8]) -> String {
    let end = field.iter().position(|&b| b == 0).unwrap_or(field.len());
    String::from_utf8_lossy(&field[..end]).into_owned()
}

fn tar_size(field: &[u8]) -> io::Result<usize> {
    let text = tar_field(field);
    let text = text.trim();
    if text.is_empty() {
        return Ok(0);
    }
    usize::from_str_radix(text, 8).map_err(|_| io::Error::other("bad size in the Tor package"))
}

/// The safe place inside `dest` for an entry name, or None for a name that would leave it.
fn safe_path(dest: &Path, name: &str) -> Option<PathBuf> {
    let rel = Path::new(name);
    let mut out = dest.to_path_buf();
    let mut any = false;
    for part in rel.components() {
        match part {
            Component::Normal(p) => {
                out.push(p);
                any = true;
            }
            Component::CurDir => {}
            _ => return None,
        }
    }
    if name.contains(':') || name.contains('\\') { None } else if any { Some(out) } else { None }
}

pub fn unpack_tar(tar: &[u8], dest: &Path) -> io::Result<usize> {
    let mut at = 0;
    let mut files = 0;
    let mut long_name: Option<String> = None;
    while at + 512 <= tar.len() {
        let header = &tar[at..at + 512];
        if header.iter().all(|&b| b == 0) {
            break;
        }
        let size = tar_size(&header[124..136])?;
        let kind = header[156];
        let body_start = at + 512;
        let body_end = body_start.checked_add(size).filter(|&e| e <= tar.len()).ok_or_else(|| io::Error::other("the Tor package is cut short"))?;
        let body = &tar[body_start..body_end];
        let name = match long_name.take() {
            Some(n) => n,
            None => {
                let prefix = tar_field(&header[345..500]);
                let name = tar_field(&header[0..100]);
                if prefix.is_empty() { name } else { format!("{prefix}/{name}") }
            }
        };
        match kind {
            b'L' => long_name = Some(tar_field(body)),
            b'0' | 0 | b'7' => {
                if let Some(path) = safe_path(dest, &name) {
                    if let Some(dir) = path.parent() {
                        std::fs::create_dir_all(dir)?;
                    }
                    std::fs::write(&path, body)?;
                    files += 1;
                }
            }
            b'5' => {
                if let Some(path) = safe_path(dest, &name) {
                    std::fs::create_dir_all(path)?;
                }
            }
            _ => {} // links, extended headers: not needed
        }
        at = body_start + size.div_ceil(512) * 512;
    }
    Ok(files)
}

/// Finds a file by name somewhere under `dir` (a few levels deep).
pub fn find_file(dir: &Path, name: &str) -> Option<PathBuf> {
    fn walk(dir: &Path, name: &str, depth: u32) -> Option<PathBuf> {
        let entries = std::fs::read_dir(dir).ok()?;
        let mut dirs = Vec::new();
        for e in entries.flatten() {
            let path = e.path();
            if path.is_dir() {
                dirs.push(path);
            } else if path.file_name().is_some_and(|n| n.to_string_lossy().eq_ignore_ascii_case(name)) {
                return Some(path);
            }
        }
        if depth == 0 {
            return None;
        }
        dirs.sort();
        dirs.iter().find_map(|d| walk(d, name, depth - 1))
    }
    walk(dir, name, 4)
}

/// `pt_config.json` from the bundle: how to start each bridge program, and the Tor Project's
/// built-in bridges.
#[derive(Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PtConfig {
    #[serde(default)]
    pub pluggable_transports: HashMap<String, String>,
    #[serde(default)]
    pub bridges: HashMap<String, Vec<String>>,
}

impl PtConfig {
    pub fn parse(text: &str) -> Option<Self> {
        serde_json::from_str(text).ok()
    }

    /// The torrc lines for the built-in bridges of `kind`, with the bridge programs in `pt_dir`
    /// (which ends in a path separator). None when the bundle has no such bridges.
    pub fn bridge_lines(&self, kind: &str, pt_dir: &str) -> Option<Vec<String>> {
        let bridges = self.bridges.get(kind).filter(|b| !b.is_empty())?;
        let transport = bridges[0].split_whitespace().next()?;
        let plugin = self.pluggable_transports.values().find(|line| {
            line.split_whitespace().nth(1).is_some_and(|list| list.split(',').any(|t| t == transport))
        })?;
        let mut lines = vec!["UseBridges 1".to_string(), plugin.replace("${pt_path}", pt_dir)];
        lines.extend(bridges.iter().map(|b| format!("Bridge {b}")));
        Some(lines)
    }
}

/// A quoted torrc value: `"C:\\Users\\..."`.
fn quoted(path: &Path) -> String {
    let text = path.display().to_string();
    format!("\"{}\"", text.replace('\\', "\\\\").replace('"', "\\\""))
}

/// The settings Tor starts with: a SOCKS port for the Tor window only, names looked up by Tor (no
/// DNS leaks), and Tor stops by itself when TrilogyWB is gone.
pub fn torrc(socks_port: u16, data_dir: &Path, geoip_dir: Option<&Path>, owner_pid: u32, bridges: &[String]) -> String {
    let mut lines = vec![
        format!("SocksPort 127.0.0.1:{socks_port} IsolateDestAddr"),
        "TestSocks 0".into(),
        "ClientOnly 1".into(),
        "AvoidDiskWrites 1".into(),
        "ClientRejectInternalAddresses 1".into(),
        format!("DataDirectory {}", quoted(data_dir)),
        format!("__OwningControllerProcess {owner_pid}"),
        "Log notice stdout".into(),
    ];
    if let Some(dir) = geoip_dir {
        lines.push(format!("GeoIPFile {}", quoted(&dir.join("geoip"))));
        lines.push(format!("GeoIPv6File {}", quoted(&dir.join("geoip6"))));
    }
    lines.extend(bridges.iter().cloned());
    let mut text = lines.join("\n");
    text.push('\n');
    text
}

/// Reads Tor's "Bootstrapped 45% (requesting_descriptors): Asking for relay descriptors".
pub fn bootstrap(line: &str) -> Option<(u8, String)> {
    let rest = &line[line.find("Bootstrapped ")? + "Bootstrapped ".len()..];
    let pct: u8 = rest.split('%').next()?.trim().parse().ok()?;
    let text = rest.split_once("): ").map(|(_, t)| t.trim().to_string()).unwrap_or_default();
    Some((pct.min(100), text))
}

/// The browser start-up switches for a Tor window: everything through Tor's SOCKS port, no name
/// lookups outside Tor, no WebRTC or QUIC that could go around it, no JIT, nothing sent to
/// Microsoft or Google in the background.
pub fn browser_args(socks_port: u16) -> String {
    format!(
        "--proxy-server=socks5://127.0.0.1:{socks_port} \
         --host-resolver-rules=\"MAP * ~NOTFOUND , EXCLUDE 127.0.0.1 , EXCLUDE localhost , EXCLUDE twbapp.localhost\" \
         --force-webrtc-ip-handling-policy=disable_non_proxied_udp --webrtc-ip-handling-policy=disable_non_proxied_udp \
         --disable-quic --dns-prefetch-disable --no-pings --disable-background-networking --disable-component-update \
         --disable-sync --disable-domain-reliability --disable-breakpad --disable-client-side-phishing-detection \
         --js-flags=--jitless \
         --disable-features=msSmartScreenProtection,msWebOOUI,msPdfOOUI,Translate,msEdgeTranslate,msEdgeShoppingUI,\
msShoppingExp,msEdgeCollections,AutofillServerCommunication,OptimizationHints,MediaRouter,InterestFeedContentSuggestions,\
NetworkPrediction,SpeculationRulesPrefetchFuture"
    )
}

/// Put in every page and frame of a Tor window: takes away the browser features that can show
/// the real address or the computer behind Tor (WebRTC, the local network, Bluetooth, USB and
/// such) and evens out a few details sites use to recognise a computer.
pub const PAGE_SCRIPT: &str = r#"(() => {
  const kill = (obj, names) => { for (const n of names) { try { Object.defineProperty(obj, n, { value: undefined, configurable: false }); } catch (e) {} } };
  kill(window, ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel', 'RTCSessionDescription', 'RTCIceCandidate']);
  try { if (navigator.mediaDevices) { kill(navigator.mediaDevices, ['getUserMedia', 'getDisplayMedia', 'enumerateDevices']); } } catch (e) {}
  kill(navigator, ['getBattery', 'bluetooth', 'usb', 'serial', 'hid', 'geolocation', 'getGamepads', 'connection', 'deviceMemory']);
  const fix = (name, value) => { try { Object.defineProperty(Navigator.prototype, name, { get: () => value, configurable: false }); } catch (e) {} };
  fix('hardwareConcurrency', 4);
  fix('languages', Object.freeze(['en-US', 'en']));
  fix('language', 'en-US');
  try {
    const real = Intl.DateTimeFormat.prototype.resolvedOptions;
    Object.defineProperty(Intl.DateTimeFormat.prototype, 'resolvedOptions', { value: function () { return Object.assign(real.call(this), { timeZone: 'UTC' }); } });
  } catch (e) {}
  try { Date.prototype.getTimezoneOffset = function () { return 0; }; } catch (e) {}
})();"#;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn picks_stable_releases_newest_first() {
        let html = r#"<a href="../">..</a><a href="13.5.9/">13.5.9/</a><a href="14.0.4/">x</a>
            <a href="14.5a3/">a</a><a href="14.0.10/">y</a><a href="sha256sums.txt">z</a>"#;
        assert_eq!(versions_from_index(html), vec!["14.0.10", "14.0.4", "13.5.9"]);
        assert_eq!(bundle_name("14.0.10"), "tor-expert-bundle-windows-x86_64-14.0.10.tar.gz");
    }

    #[test]
    fn reads_sha_lists() {
        let hash = "ab".repeat(32);
        let sums = format!("{}  tor-browser.exe\n{hash}  {}\n", "00".repeat(32), bundle_name("14.0.4"));
        assert_eq!(sha_for(&sums, &bundle_name("14.0.4")), Some([0xab; 32]));
        assert_eq!(sha_for(&sums, "nope"), None);
        // SHA-256 of "abc"
        let abc = sha_for("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  f", "f").unwrap();
        assert!(sha_matches(b"abc", &abc));
        assert!(!sha_matches(b"abd", &abc));
    }

    fn tar_entry(name: &str, kind: u8, body: &[u8]) -> Vec<u8> {
        let mut h = vec![0u8; 512];
        h[..name.len()].copy_from_slice(name.as_bytes());
        let size = format!("{:011o}\0", body.len());
        h[124..136].copy_from_slice(size.as_bytes());
        h[156] = kind;
        let mut out = h;
        out.extend_from_slice(body);
        out.resize(out.len().div_ceil(512) * 512, 0);
        out
    }

    #[test]
    fn unpacks_safely() {
        let dir = std::env::temp_dir().join(format!("twb-tor-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let mut tar = Vec::new();
        tar.extend(tar_entry("tor/", b'5', b""));
        tar.extend(tar_entry("tor/tor.exe", b'0', b"MZ fake tor"));
        tar.extend(tar_entry("../evil.txt", b'0', b"no"));
        tar.extend(tar_entry("/abs.txt", b'0', b"no"));
        let long = format!("data/{}/geoip", "x".repeat(120));
        tar.extend(tar_entry("././@LongLink", b'L', long.as_bytes()));
        tar.extend(tar_entry("ignored", b'0', b"geo"));
        tar.extend(vec![0u8; 1024]);
        let mut gz = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
        std::io::Write::write_all(&mut gz, &tar).unwrap();
        let gz = gz.finish().unwrap();
        assert_eq!(unpack_tar_gz(&gz, &dir).unwrap(), 2);
        assert_eq!(std::fs::read(dir.join("tor").join("tor.exe")).unwrap(), b"MZ fake tor");
        assert!(!dir.parent().unwrap().join("evil.txt").exists());
        assert_eq!(find_file(&dir, "geoip").unwrap().parent().unwrap().file_name().unwrap().len(), 120);
        assert!(find_file(&dir, "TOR.EXE").is_some());
        assert!(unpack_tar(&tar_entry("x", b'0', &[1u8; 1000])[..700], &dir).is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn builds_bridge_settings() {
        let cfg = PtConfig::parse(
            r#"{"recommendedDefault":"obfs4",
                "pluggableTransports":{
                  "lyrebird":"ClientTransportPlugin meek_lite,obfs2,obfs3,obfs4,scramblesuit,webtunnel exec ${pt_path}lyrebird.exe",
                  "snowflake":"ClientTransportPlugin snowflake exec ${pt_path}snowflake-client.exe"},
                "bridges":{"obfs4":["obfs4 192.0.2.1:443 FP cert=x iat-mode=0","obfs4 192.0.2.2:443 FP cert=y iat-mode=0"],
                           "snowflake":["snowflake 192.0.2.3:80 FP url=https://x"]}}"#,
        )
        .unwrap();
        let lines = cfg.bridge_lines("obfs4", "C:\\T\\pt\\").unwrap();
        assert_eq!(lines[0], "UseBridges 1");
        assert!(lines[1].ends_with("exec C:\\T\\pt\\lyrebird.exe"));
        assert_eq!(lines.len(), 4);
        assert!(cfg.bridge_lines("snowflake", "p\\").unwrap()[1].contains("snowflake-client.exe"));
        assert!(cfg.bridge_lines("meek", "p\\").is_none());
    }

    #[test]
    fn writes_torrc_and_reads_progress() {
        let rc = torrc(9150, Path::new("C:\\Users\\A B\\tor"), None, 42, &["UseBridges 1".into()]);
        assert!(rc.contains("SocksPort 127.0.0.1:9150"));
        assert!(rc.contains("DataDirectory \"C:\\\\Users\\\\A B\\\\tor\""));
        assert!(rc.contains("__OwningControllerProcess 42"));
        assert!(rc.ends_with("UseBridges 1\n"));
        assert_eq!(
            bootstrap("Dec 17 06:00:00.000 [notice] Bootstrapped 45% (requesting_descriptors): Asking for relay descriptors"),
            Some((45, "Asking for relay descriptors".into()))
        );
        assert_eq!(bootstrap("Bootstrapped 100% (done): Done"), Some((100, "Done".into())));
        assert_eq!(bootstrap("[notice] Opening Socks listener"), None);
        let args = browser_args(9150);
        assert!(args.contains("socks5://127.0.0.1:9150") && args.contains("MAP * ~NOTFOUND"));
    }
}
