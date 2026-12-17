//! Writes what went wrong to `crash.log` in the data folder, so a crash can be looked into:
//! program errors (panics), Windows exceptions, and browser parts that stopped.

use std::io::Write;
use std::time::{SystemTime, UNIX_EPOCH};

use std::sync::atomic::{AtomicBool, Ordering};

use windows::Win32::System::Diagnostics::Debug::{EXCEPTION_CONTINUE_SEARCH, EXCEPTION_POINTERS, SetUnhandledExceptionFilter};
use windows::Win32::UI::WindowsAndMessaging::{MB_ICONERROR, MB_OK, MessageBoxW};
use windows::core::HSTRING;

pub fn log_file() -> std::path::PathBuf {
    trilogywb::paths::base_dir().join("crash.log")
}

/// "2026-12-17 06:10:42 UTC"
fn now() -> String {
    let secs = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let (days, rem) = (secs / 86_400, secs % 86_400);
    // civil date from days since 1970-01-01 (Howard Hinnant's algorithm)
    let z = days as i64 + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + i64::from(m <= 2);
    format!("{y:04}-{m:02}-{d:02} {:02}:{:02}:{:02} UTC", rem / 3600, rem % 3600 / 60, rem % 60)
}

/// Adds a line to crash.log (kept under about 200 KB).
pub fn log(what: &str) {
    let path = log_file();
    let _ = std::fs::create_dir_all(trilogywb::paths::base_dir());
    if std::fs::metadata(&path).map(|m| m.len() > 200_000).unwrap_or(false) {
        let _ = std::fs::rename(&path, path.with_extension("old.log"));
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        let _ = writeln!(f, "{} TrilogyWB {}: {what}", now(), trilogywb::VERSION);
    }
}

unsafe extern "system" fn on_exception(info: *const EXCEPTION_POINTERS) -> i32 {
    let detail = unsafe {
        info.as_ref()
            .and_then(|i| i.ExceptionRecord.as_ref())
            .map(|r| format!("code {:#010x} at {:p}", r.ExceptionCode.0 as u32, r.ExceptionAddress))
            .unwrap_or_else(|| "unknown".into())
    };
    log(&format!("Windows exception, {detail}"));
    tell(&format!("TrilogyWB stopped because of a Windows error ({detail})."));
    EXCEPTION_CONTINUE_SEARCH
}

/// Shows why TrilogyWB is closing, once, so it never just disappears.
pub fn tell(what: &str) {
    static SHOWN: AtomicBool = AtomicBool::new(false);
    if SHOWN.swap(true, Ordering::SeqCst) {
        return;
    }
    let text = format!(
        "{what}\n\nThe details are in this file; please send it along when you report the problem:\n{}",
        log_file().display()
    );
    unsafe { MessageBoxW(None, &HSTRING::from(text), &HSTRING::from(trilogywb::APP_NAME), MB_OK | MB_ICONERROR) };
}

/// Notes each step of starting up in start.log (rewritten every start), so a start that fails
/// silently shows how far it got.
pub fn step(what: &str) {
    use std::sync::Mutex;
    static FIRST: Mutex<bool> = Mutex::new(true);
    let Ok(mut first) = FIRST.lock() else { return };
    let path = trilogywb::paths::base_dir().join("start.log");
    let _ = std::fs::create_dir_all(trilogywb::paths::base_dir());
    let file = if *first {
        std::fs::File::create(&path)
    } else {
        std::fs::OpenOptions::new().append(true).open(&path)
    };
    *first = false;
    if let Ok(mut f) = file {
        let _ = writeln!(f, "{} TrilogyWB {}: {what}", now(), trilogywb::VERSION);
    }
}

/// Starts recording crashes.
pub fn install() {
    std::panic::set_hook(Box::new(|info| {
        let place = info.location().map(|l| format!(" at {}:{}", l.file(), l.line())).unwrap_or_default();
        let msg = info
            .payload()
            .downcast_ref::<&str>()
            .map(|s| s.to_string())
            .or_else(|| info.payload().downcast_ref::<String>().cloned())
            .unwrap_or_default();
        log(&format!("program error{place}: {msg}"));
        step(&format!("program error{place}: {msg}"));
    }));
    unsafe { SetUnhandledExceptionFilter(Some(on_exception)) };
}
