//! Fast downloads, the way a download manager does them: the file is split into parts that
//! download at the same time over several connections, a part that finishes early takes over half
//! of the biggest part still going, and a paused or broken download goes on from where it stopped,
//! also after TrilogyWB is opened again.
//!
//! The file grows in `name.part` next to where it goes, with `name.part.json` saying which bytes
//! are still missing; both go away when the file is complete.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

/// Connections per download, like a download manager's default.
pub const CONNECTIONS: usize = 8;
/// Smaller files are left to the normal downloader: splitting them gains nothing.
pub const MIN_SIZE: u64 = 1 << 20;
/// A part is only split when more than twice this is left of it.
const MIN_SPLIT: u64 = 256 * 1024;
/// A connection gives up after failing this many times in a row.
const TRIES: u32 = 5;
const BUF: usize = 64 * 1024;

/// Bytes `pos..end` of the file are still to come.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct Part {
    pub pos: u64,
    pub end: u64,
}

impl Part {
    fn left(&self) -> u64 {
        self.end.saturating_sub(self.pos)
    }
}

/// What is left of one download.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Plan {
    /// Where the bytes come from (after the site's redirects).
    pub url: String,
    pub total: u64,
    pub parts: Vec<Part>,
}

impl Plan {
    /// The whole file, split evenly over `n` connections.
    pub fn new(url: &str, total: u64, n: usize) -> Self {
        let n = (n.max(1) as u64).min((total / MIN_SPLIT).max(1));
        let size = total / n;
        let parts = (0..n)
            .map(|i| Part { pos: i * size, end: if i + 1 == n { total } else { (i + 1) * size } })
            .collect();
        Self { url: url.to_string(), total, parts }
    }

    pub fn received(&self) -> u64 {
        self.total.saturating_sub(self.parts.iter().map(Part::left).sum())
    }

    pub fn complete(&self) -> bool {
        self.parts.iter().all(|p| p.pos >= p.end)
    }

    /// The saved plan for `file`, if its part file is there and has the right size.
    pub fn resume(file: &Path) -> Option<Self> {
        let plan: Self = serde_json::from_slice(&fs::read(state_file(file)).ok()?).ok()?;
        let len = fs::metadata(part_file(file)).ok()?.len();
        let fits = plan.parts.iter().all(|p| p.pos <= p.end && p.end <= plan.total);
        (len == plan.total && fits).then_some(plan)
    }

    fn save(&self, file: &Path) {
        if let Ok(json) = serde_json::to_vec(self) {
            let path = state_file(file);
            let tmp = path.with_extension("tmp");
            if fs::write(&tmp, json).is_ok() {
                let _ = fs::rename(tmp, path);
            }
        }
    }
}

fn with_suffix(file: &Path, suffix: &str) -> PathBuf {
    let mut s = file.as_os_str().to_owned();
    s.push(suffix);
    PathBuf::from(s)
}

/// `name.part`, where the bytes go while the file is downloading.
pub fn part_file(file: &Path) -> PathBuf {
    with_suffix(file, ".part")
}

/// `name.part.json`, which bytes are still missing.
pub fn state_file(file: &Path) -> PathBuf {
    with_suffix(file, ".part.json")
}

/// Deletes what an unfinished download left.
pub fn discard(file: &Path) {
    let _ = fs::remove_file(part_file(file));
    let _ = fs::remove_file(state_file(file));
}

/// Picks the part a free connection works on: one nobody is on, or else the second half of the
/// biggest part still going. `None` when there is nothing left worth taking.
fn claim(parts: &mut Vec<Part>, busy: &mut Vec<bool>) -> Option<usize> {
    if let Some(i) = (0..parts.len()).find(|&i| !busy[i] && parts[i].left() > 0) {
        busy[i] = true;
        return Some(i);
    }
    let i = (0..parts.len()).filter(|&i| busy[i]).max_by_key(|&i| parts[i].left())?;
    let p = parts[i];
    if p.left() <= 2 * MIN_SPLIT {
        return None;
    }
    let mid = p.pos + p.left() / 2;
    parts[i].end = mid;
    parts.push(Part { pos: mid, end: p.end });
    busy.push(true);
    Some(parts.len() - 1)
}

/// Where the bytes come from.
pub trait Source: Send + Sync + 'static {
    /// Bytes `start..end` of the file.
    fn open(&self, start: u64, end: u64) -> io::Result<Box<dyn Read + Send>>;
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Event {
    /// How many bytes are in so far.
    Progress(u64),
    /// The file is complete, at this path.
    Done(PathBuf),
    Paused(u64),
    Cancelled,
    /// Why, and how many bytes are in; it can be resumed.
    Failed(String, u64),
}

const RUN: u8 = 0;
const PAUSE: u8 = 1;
const CANCEL: u8 = 2;

/// Pauses or cancels a running download.
#[derive(Debug, Default)]
pub struct Control(AtomicU8);

impl Control {
    pub fn pause(&self) {
        let _ = self.0.compare_exchange(RUN, PAUSE, Ordering::SeqCst, Ordering::SeqCst);
    }

    pub fn cancel(&self) {
        self.0.store(CANCEL, Ordering::SeqCst);
    }

    fn stopped(&self) -> bool {
        self.0.load(Ordering::SeqCst) != RUN
    }
}

struct Work {
    parts: Vec<Part>,
    busy: Vec<bool>,
    error: Option<String>,
    file: File,
}

#[cfg(windows)]
fn write_at(f: &File, mut buf: &[u8], mut at: u64) -> io::Result<()> {
    use std::os::windows::fs::FileExt;
    while !buf.is_empty() {
        let n = f.seek_write(buf, at)?;
        if n == 0 {
            return Err(io::ErrorKind::WriteZero.into());
        }
        buf = &buf[n..];
        at += n as u64;
    }
    Ok(())
}

#[cfg(unix)]
fn write_at(f: &File, buf: &[u8], at: u64) -> io::Result<()> {
    use std::os::unix::fs::FileExt;
    f.write_all_at(buf, at)
}

fn nap(ctl: &Control, d: Duration) {
    let until = Instant::now() + d;
    while Instant::now() < until && !ctl.stopped() {
        thread::sleep(Duration::from_millis(50));
    }
}

fn connection(work: Arc<Mutex<Work>>, source: Arc<dyn Source>, ctl: Arc<Control>) {
    let mut fails = 0u32;
    let mut buf = vec![0u8; BUF];
    loop {
        if ctl.stopped() {
            return;
        }
        let Some(i) = ({
            let mut w = work.lock().unwrap_or_else(|e| e.into_inner());
            let w = &mut *w;
            claim(&mut w.parts, &mut w.busy)
        }) else {
            return;
        };
        let part = work.lock().unwrap_or_else(|e| e.into_inner()).parts[i];
        let result = (|| -> io::Result<()> {
            let mut reader = source.open(part.pos, part.end)?;
            loop {
                if ctl.stopped() {
                    return Ok(());
                }
                let n = reader.read(&mut buf)?;
                if n == 0 {
                    let w = work.lock().unwrap_or_else(|e| e.into_inner());
                    return if w.parts[i].left() == 0 { Ok(()) } else { Err(io::Error::other("The connection ended early")) };
                }
                let mut w = work.lock().unwrap_or_else(|e| e.into_inner());
                let p = w.parts[i];
                let take = (n as u64).min(p.left()) as usize;
                write_at(&w.file, &buf[..take], p.pos)?;
                w.parts[i].pos += take as u64;
                fails = 0;
                if w.parts[i].left() == 0 {
                    return Ok(());
                }
            }
        })();
        let mut w = work.lock().unwrap_or_else(|e| e.into_inner());
        w.busy[i] = false;
        if let Err(e) = result {
            fails += 1;
            if fails >= TRIES {
                w.error = Some(e.to_string());
                return;
            }
            drop(w);
            nap(&ctl, Duration::from_secs(u64::from(fails)));
        }
    }
}

/// Starts (or goes on with) the download of `plan` to `file` over `connections` connections.
/// `on` hears about it from the download's own thread.
pub fn start(plan: Plan, file: PathBuf, source: Arc<dyn Source>, connections: usize, on: impl Fn(Event) + Send + 'static) -> Arc<Control> {
    let ctl = Arc::new(Control::default());
    let c = ctl.clone();
    thread::spawn(move || run(plan, file, source, connections, c, on));
    ctl
}

fn run(mut plan: Plan, file: PathBuf, source: Arc<dyn Source>, connections: usize, ctl: Arc<Control>, on: impl Fn(Event)) {
    let opened = (|| {
        let f = OpenOptions::new().create(true).truncate(false).read(true).write(true).open(part_file(&file))?;
        if f.metadata()?.len() != plan.total {
            f.set_len(plan.total)?;
        }
        Ok::<_, io::Error>(f)
    })();
    let f = match opened {
        Ok(f) => f,
        Err(e) => return on(Event::Failed(e.to_string(), plan.received())),
    };
    plan.save(&file);
    let busy = vec![false; plan.parts.len()];
    let work = Arc::new(Mutex::new(Work { parts: plan.parts.clone(), busy, error: None, file: f }));
    let threads: Vec<_> = (0..connections.max(1))
        .map(|_| {
            let (w, s, c) = (work.clone(), source.clone(), ctl.clone());
            thread::spawn(move || connection(w, s, c))
        })
        .collect();
    let mut saved = Instant::now();
    loop {
        thread::sleep(Duration::from_millis(200));
        let finished = threads.iter().all(|t| t.is_finished());
        {
            let w = work.lock().unwrap_or_else(|e| e.into_inner());
            plan.parts = w.parts.iter().copied().filter(|p| p.left() > 0).collect();
        }
        if finished || ctl.stopped() {
            break;
        }
        on(Event::Progress(plan.received()));
        if saved.elapsed() >= Duration::from_secs(2) {
            plan.save(&file);
            saved = Instant::now();
        }
    }
    for t in threads {
        let _ = t.join();
    }
    let (error, f) = {
        let mut w = work.lock().unwrap_or_else(|e| e.into_inner());
        plan.parts = w.parts.iter().copied().filter(|p| p.left() > 0).collect();
        (w.error.take(), w.file.try_clone())
    };
    drop(work);
    let received = plan.received();
    match ctl.0.load(Ordering::SeqCst) {
        CANCEL => {
            drop(f);
            discard(&file);
            on(Event::Cancelled);
        }
        _ if plan.complete() => {
            if let Ok(f) = f {
                let _ = f.sync_all();
            }
            let to = free_name(&file);
            match fs::rename(part_file(&file), &to) {
                Ok(()) => {
                    let _ = fs::remove_file(state_file(&file));
                    on(Event::Done(to));
                }
                Err(e) => on(Event::Failed(e.to_string(), received)),
            }
        }
        PAUSE => {
            plan.save(&file);
            on(Event::Paused(received));
        }
        _ => {
            plan.save(&file);
            on(Event::Failed(error.unwrap_or_else(|| "Failed".into()), received));
        }
    }
}

/// `file`, or `file (1)` and so on when something took the name meanwhile.
fn free_name(file: &Path) -> PathBuf {
    if !file.exists() {
        return file.to_path_buf();
    }
    let dir = file.parent().unwrap_or(Path::new(""));
    let name = file.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    crate::downloads::unique_path(dir, &name, |p| p.exists())
}

/// `bytes 0-0/12345` gives 12345.
pub fn total_from_content_range(header: &str) -> Option<u64> {
    let rest = header.trim().strip_prefix("bytes")?.trim();
    let (_, total) = rest.split_once('/')?;
    total.trim().parse().ok()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;

    struct Memory {
        data: Vec<u8>,
        /// every this many opens fails (0: never)
        fail_every: usize,
        opens: AtomicUsize,
        /// bytes per read, to make the connections overlap
        chunk: usize,
        slow: Duration,
    }

    struct Slow {
        data: Vec<u8>,
        at: usize,
        chunk: usize,
        slow: Duration,
    }

    impl Read for Slow {
        fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
            if self.at >= self.data.len() {
                return Ok(0);
            }
            thread::sleep(self.slow);
            let n = self.chunk.min(buf.len()).min(self.data.len() - self.at);
            buf[..n].copy_from_slice(&self.data[self.at..self.at + n]);
            self.at += n;
            Ok(n)
        }
    }

    impl Source for Memory {
        fn open(&self, start: u64, end: u64) -> io::Result<Box<dyn Read + Send>> {
            let n = self.opens.fetch_add(1, Ordering::SeqCst) + 1;
            if self.fail_every > 0 && n.is_multiple_of(self.fail_every) {
                return Err(io::Error::other("refused"));
            }
            let data = self.data[start as usize..end as usize].to_vec();
            Ok(Box::new(Slow { data, at: 0, chunk: self.chunk, slow: self.slow }))
        }
    }

    fn data(n: usize) -> Vec<u8> {
        (0..n).map(|i| (i * 31 % 251) as u8).collect()
    }

    fn dir(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("twb-fastdl-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    fn wait(rx: &std::sync::mpsc::Receiver<Event>) -> Event {
        loop {
            match rx.recv_timeout(Duration::from_secs(30)).expect("an end") {
                Event::Progress(_) => continue,
                e => return e,
            }
        }
    }

    fn go(plan: Plan, file: &Path, src: Arc<Memory>, n: usize) -> (Arc<Control>, std::sync::mpsc::Receiver<Event>) {
        let (tx, rx) = std::sync::mpsc::channel();
        let ctl = start(plan, file.to_path_buf(), src, n, move |e| {
            let _ = tx.send(e);
        });
        (ctl, rx)
    }

    #[test]
    fn splits_evenly() {
        let p = Plan::new("u", 10 * MIN_SPLIT + 3, 4);
        assert_eq!(p.parts.len(), 4);
        assert_eq!(p.parts[0].pos, 0);
        assert_eq!(p.parts[3].end, 10 * MIN_SPLIT + 3);
        assert!(p.parts.windows(2).all(|w| w[0].end == w[1].pos));
        // a small file gets fewer parts
        assert_eq!(Plan::new("u", MIN_SPLIT + 5, 8).parts.len(), 1);
        assert_eq!(p.received(), 0);
    }

    #[test]
    fn a_free_connection_takes_half_of_the_biggest_part() {
        let mut parts = vec![Part { pos: 0, end: 10 * MIN_SPLIT }, Part { pos: 10 * MIN_SPLIT, end: 11 * MIN_SPLIT }];
        let mut busy = vec![true, true];
        assert_eq!(claim(&mut parts, &mut busy), Some(2));
        assert_eq!(parts[0].end, 5 * MIN_SPLIT);
        assert_eq!(parts[2], Part { pos: 5 * MIN_SPLIT, end: 10 * MIN_SPLIT });
        // nothing big enough left to split
        let mut small = vec![Part { pos: 0, end: MIN_SPLIT }];
        let mut b = vec![true];
        assert_eq!(claim(&mut small, &mut b), None);
        // a part nobody is on comes first
        let mut free = vec![Part { pos: 0, end: 100 }, Part { pos: 100, end: 100 }, Part { pos: 200, end: 300 }];
        let mut fb = vec![true, false, false];
        assert_eq!(claim(&mut free, &mut fb), Some(2));
    }

    #[test]
    fn downloads_over_several_connections() {
        let d = dir("many");
        let file = d.join("film.mp4");
        let bytes = data(3_000_000 + 17);
        let src = Arc::new(Memory { data: bytes.clone(), fail_every: 0, opens: AtomicUsize::new(0), chunk: 50_000, slow: Duration::from_millis(1) });
        let (_ctl, rx) = go(Plan::new("u", bytes.len() as u64, 8), &file, src.clone(), 8);
        assert_eq!(wait(&rx), Event::Done(file.clone()));
        assert_eq!(fs::read(&file).unwrap(), bytes);
        assert!(!part_file(&file).exists() && !state_file(&file).exists());
        assert!(src.opens.load(Ordering::SeqCst) >= 8);
    }

    #[test]
    fn pauses_and_goes_on_where_it_stopped() {
        let d = dir("pause");
        let file = d.join("big.zip");
        let bytes = data(4_000_000);
        let src = Arc::new(Memory { data: bytes.clone(), fail_every: 0, opens: AtomicUsize::new(0), chunk: 20_000, slow: Duration::from_millis(20) });
        let (ctl, rx) = go(Plan::new("u", bytes.len() as u64, 4), &file, src.clone(), 4);
        thread::sleep(Duration::from_millis(300));
        ctl.pause();
        let Event::Paused(got) = wait(&rx) else { panic!("paused") };
        assert!(got > 0 && got < bytes.len() as u64);
        let plan = Plan::resume(&file).expect("saved");
        assert_eq!(plan.received(), got);
        // after a restart: the saved plan goes on
        let fast = Arc::new(Memory { data: bytes.clone(), fail_every: 0, opens: AtomicUsize::new(0), chunk: 200_000, slow: Duration::ZERO });
        let (_c, rx) = go(plan, &file, fast, 4);
        assert_eq!(wait(&rx), Event::Done(file.clone()));
        assert_eq!(fs::read(&file).unwrap(), bytes);
    }

    #[test]
    fn tries_again_when_a_connection_fails() {
        let d = dir("retry");
        let file = d.join("a.bin");
        let bytes = data(2_000_000);
        let src = Arc::new(Memory { data: bytes.clone(), fail_every: 3, opens: AtomicUsize::new(0), chunk: 100_000, slow: Duration::ZERO });
        let (_c, rx) = go(Plan::new("u", bytes.len() as u64, 4), &file, src, 4);
        assert_eq!(wait(&rx), Event::Done(file.clone()));
        assert_eq!(fs::read(&file).unwrap(), bytes);
    }

    #[test]
    fn fails_when_the_site_keeps_refusing_and_can_resume() {
        let d = dir("refuse");
        let file = d.join("a.bin");
        let bytes = data(2_000_000);
        let src = Arc::new(Memory { data: bytes.clone(), fail_every: 1, opens: AtomicUsize::new(0), chunk: 100_000, slow: Duration::ZERO });
        let (_c, rx) = go(Plan::new("u", bytes.len() as u64, 2), &file, src, 2);
        assert!(matches!(wait(&rx), Event::Failed(e, 0) if e == "refused"));
        assert!(Plan::resume(&file).is_some());
    }

    #[test]
    fn cancel_removes_the_part_file() {
        let d = dir("cancel");
        let file = d.join("a.bin");
        let bytes = data(3_000_000);
        let src = Arc::new(Memory { data: bytes, fail_every: 0, opens: AtomicUsize::new(0), chunk: 10_000, slow: Duration::from_millis(5) });
        let (ctl, rx) = go(Plan::new("u", 3_000_000, 4), &file, src, 4);
        thread::sleep(Duration::from_millis(200));
        ctl.cancel();
        assert_eq!(wait(&rx), Event::Cancelled);
        assert!(!part_file(&file).exists() && !state_file(&file).exists() && !file.exists());
    }

    #[test]
    fn keeps_the_name_free() {
        let d = dir("name");
        let file = d.join("a.bin");
        fs::write(&file, b"someone else's").unwrap();
        let bytes = data(1_500_000);
        let src = Arc::new(Memory { data: bytes.clone(), fail_every: 0, opens: AtomicUsize::new(0), chunk: 300_000, slow: Duration::ZERO });
        let (_c, rx) = go(Plan::new("u", bytes.len() as u64, 2), &file, src, 2);
        let Event::Done(to) = wait(&rx) else { panic!("done") };
        assert_eq!(to, d.join("a (1).bin"));
        assert_eq!(fs::read(&to).unwrap(), bytes);
    }

    #[test]
    fn reads_content_range() {
        assert_eq!(total_from_content_range("bytes 0-0/12345"), Some(12345));
        assert_eq!(total_from_content_range("bytes 0-0/*"), None);
        assert_eq!(total_from_content_range("items 0-0/5"), None);
    }

    #[test]
    fn a_bad_saved_plan_is_ignored() {
        let d = dir("bad");
        let file = d.join("a.bin");
        Plan::new("u", 100, 1).save(&file);
        assert!(Plan::resume(&file).is_none()); // no part file
        fs::write(part_file(&file), vec![0u8; 99]).unwrap();
        assert!(Plan::resume(&file).is_none()); // wrong size
        fs::write(part_file(&file), vec![0u8; 100]).unwrap();
        assert!(Plan::resume(&file).is_some());
        discard(&file);
        assert!(!part_file(&file).exists());
    }
}
