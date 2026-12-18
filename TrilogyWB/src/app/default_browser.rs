//! Making TrilogyWB the default browser.
//!
//! TrilogyWB tells Windows it is a browser (for the current user only, so no administrator rights are
//! needed), then opens the Windows page where the user picks it. Windows 8 and later only let the
//! user choose the default browser themselves, on that page.

use windows::Win32::Foundation::ERROR_SUCCESS;
use windows::Win32::System::Registry::{HKEY, HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, REG_SZ, RRF_RT_REG_DWORD, RRF_RT_REG_SZ, RegGetValueW, RegSetKeyValueW};
use windows::Win32::UI::Shell::{SHCNE_ASSOCCHANGED, SHCNF_IDLIST, SHChangeNotify, ShellExecuteW};
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
use windows::core::{HSTRING, PCWSTR};

/// The name Windows lists TrilogyWB under.
const APP: &str = "TrilogyWB";
/// The kind of document links and web pages open as.
const PROG_ID: &str = "TrilogyWBHTML";
const FILE_TYPES: [&str; 5] = [".htm", ".html", ".shtml", ".xht", ".xhtml"];
/// `microsoft-edge` is the kind of link Windows uses to open things in Edge.
const LINK_TYPES: [&str; 3] = ["http", "https", "microsoft-edge"];

/// Tells Windows that TrilogyWB is a browser that can open web links and pages, pointing at this
/// TrilogyWB.exe. Run again when the program has moved, so links keep reaching it. The error names
/// the first registry key Windows refused and its error code.
pub fn register() -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|e| format!("can't find TrilogyWB.exe: {e}"))?;
    let exe = exe.display().to_string();
    let icon = format!("\"{exe}\",0");
    let open = format!("\"{exe}\" \"%1\"");
    let classes = r"Software\Classes";
    let client = format!(r"Software\Clients\StartMenuInternet\{APP}");
    let caps = format!(r"{client}\Capabilities");

    let mut first_error: Option<String> = None;
    let mut set = |key: &str, name: &str, value: &str| {
        if let Err(code) = set_string(key, name, value) {
            first_error.get_or_insert(format!(r"HKCU\{key} (error {code})"));
        }
    };
    set(&format!(r"{classes}\{PROG_ID}"), "", "TrilogyWB HTML Document");
    set(&format!(r"{classes}\{PROG_ID}\Application"), "ApplicationName", APP);
    set(&format!(r"{classes}\{PROG_ID}\Application"), "ApplicationIcon", &icon);
    set(&format!(r"{classes}\{PROG_ID}\DefaultIcon"), "", &icon);
    set(&format!(r"{classes}\{PROG_ID}\shell\open\command"), "", &open);
    for ext in FILE_TYPES {
        set(&format!(r"{classes}\{ext}\OpenWithProgids"), PROG_ID, "");
    }

    set(&client, "", APP);
    set(&format!(r"{client}\DefaultIcon"), "", &icon);
    set(&format!(r"{client}\shell\open\command"), "", &format!("\"{exe}\""));
    set(&caps, "ApplicationName", APP);
    set(&caps, "ApplicationDescription", "A light web browser for watching and browsing");
    set(&caps, "ApplicationIcon", &icon);
    set(&format!(r"{caps}\StartMenu"), "StartMenuInternet", APP);
    for ext in FILE_TYPES {
        set(&format!(r"{caps}\FileAssociations"), ext, PROG_ID);
    }
    for kind in LINK_TYPES {
        set(&format!(r"{caps}\URLAssociations"), kind, PROG_ID);
    }
    set(r"Software\RegisteredApplications", APP, &caps);

    // let Explorer and the Settings app see the change now
    unsafe { SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None) };
    match first_error {
        Some(e) => Err(e),
        None if is_registered() => Ok(()),
        None => Err("Windows didn't keep the registration".into()),
    }
}

/// Whether Windows has TrilogyWB on its list of browsers.
pub fn is_registered() -> bool {
    get_string(HKEY_CURRENT_USER, r"Software\RegisteredApplications", APP).is_some()
        && get_string(HKEY_CURRENT_USER, &format!(r"Software\Clients\StartMenuInternet\{APP}\Capabilities"), "ApplicationName").is_some()
}

/// Whether web links open in TrilogyWB now.
pub fn is_default() -> bool {
    let key = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice";
    get_string(HKEY_CURRENT_USER, key, "ProgId").map(|p| p.eq_ignore_ascii_case(PROG_ID)).unwrap_or(false)
}

/// Opens the Windows page where the user picks the default browser: the Settings app on Windows 10
/// and 11, Default Programs in the Control Panel on Windows 7 and 8.
pub fn open_windows_choice() -> bool {
    let modern = get_dword(HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "CurrentMajorVersionNumber")
        .map(|v| v >= 10)
        .unwrap_or(false);
    if modern {
        shell_open(&format!("ms-settings:defaultapps?registeredAppUser={APP}"), "")
    } else {
        shell_open("control.exe", r"/name Microsoft.DefaultPrograms /page pageDefaultProgram")
    }
}

fn shell_open(file: &str, params: &str) -> bool {
    let (file, params) = (HSTRING::from(file), HSTRING::from(params));
    let result = unsafe { ShellExecuteW(None, &HSTRING::from("open"), &file, &params, PCWSTR::null(), SW_SHOWNORMAL) };
    // ShellExecute reports success with a value above 32
    result.0 as usize > 32
}

fn set_string(key: &str, name: &str, value: &str) -> Result<(), u32> {
    // creates the key when it isn't there yet
    let wide: Vec<u16> = value.encode_utf16().chain(std::iter::once(0)).collect();
    let name = HSTRING::from(name);
    let name = if name.is_empty() { PCWSTR::null() } else { PCWSTR(name.as_ptr()) };
    let written = unsafe {
        RegSetKeyValueW(HKEY_CURRENT_USER, &HSTRING::from(key), name, REG_SZ.0, Some(wide.as_ptr().cast()), (wide.len() * 2) as u32)
    };
    if written == ERROR_SUCCESS { Ok(()) } else { Err(written.0) }
}

pub(super) fn get_string(root: HKEY, key: &str, name: &str) -> Option<String> {
    let mut buf = [0u16; 260];
    let mut size = (buf.len() * 2) as u32;
    let read = unsafe {
        RegGetValueW(root, &HSTRING::from(key), &HSTRING::from(name), RRF_RT_REG_SZ, None, Some(buf.as_mut_ptr().cast()), Some(&mut size))
    };
    if read != ERROR_SUCCESS {
        return None;
    }
    let len = (size as usize / 2).saturating_sub(1).min(buf.len());
    Some(String::from_utf16_lossy(&buf[..len]))
}

fn get_dword(root: HKEY, key: &str, name: &str) -> Option<u32> {
    let mut value = 0u32;
    let mut size = 4u32;
    let read = unsafe {
        RegGetValueW(root, &HSTRING::from(key), &HSTRING::from(name), RRF_RT_REG_DWORD, None, Some((&mut value as *mut u32).cast()), Some(&mut size))
    };
    (read == ERROR_SUCCESS).then_some(value)
}
