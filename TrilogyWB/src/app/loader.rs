//! Carries WebView2Loader.dll inside TrilogyWB.exe for MinGW builds, so the program is a single
//! file. MSVC builds link the loader statically and don't use this module.
//!
//! webview2-com-sys asks the linker for five loader functions. They are defined here instead, so
//! TrilogyWB.exe doesn't import WebView2Loader.dll at start. On first use the bundled DLL is
//! written to the data folder, loaded, and each call is passed on to it.
#![allow(non_snake_case)]

use std::ffi::c_void;
use std::sync::OnceLock;

use windows::Win32::Foundation::HMODULE;
use windows::Win32::System::LibraryLoader::{GetProcAddress, LoadLibraryW};
use windows::core::{HSTRING, PCSTR};

static DLL: &[u8] = include_bytes!(env!("TWB_LOADER_DLL"));

/// HRESULT for "the specified module could not be found".
const NOT_FOUND: i32 = 0x8007_007E_u32 as i32;

/// The loader as Microsoft made it. The Windows 7 build lowers the Windows version it asks for
/// to 6.1: Microsoft marks it as made for Windows 10, but its code runs on Windows 7 and 8.1 too.
#[cfg(not(target_vendor = "win7"))]
fn dll_bytes() -> Vec<u8> {
    DLL.to_vec()
}

#[cfg(target_vendor = "win7")]
fn dll_bytes() -> Vec<u8> {
    let mut dll = DLL.to_vec();
    let pe = dll.get(0x3C..0x40).map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]) as usize);
    if let Some(pe) = pe
        && dll.get(pe..pe + 4) == Some(b"PE\0\0".as_slice()) {
            let opt = pe + 24;
            // MajorOperatingSystemVersion (40) and MajorSubsystemVersion (48), each followed by its minor
            for at in [opt + 40, opt + 48] {
                if let Some(v) = dll.get_mut(at..at + 4)
                    && u16::from_le_bytes([v[0], v[1]]) > 6 {
                        v.copy_from_slice(&[6, 0, 1, 0]);
                    }
            }
        }
    dll
}

fn module() -> Option<HMODULE> {
    static MODULE: OnceLock<Option<usize>> = OnceLock::new();
    let raw = MODULE.get_or_init(|| {
        let dir = trilogywb::paths::base_dir().join("runtime");
        let path = dir.join("WebView2Loader.dll");
        let dll = dll_bytes();
        let current = std::fs::read(&path).map(|b| b == dll).unwrap_or(false);
        if !current {
            let _ = std::fs::create_dir_all(&dir);
            let tmp = dir.join(format!("WebView2Loader.{}.tmp", std::process::id()));
            if std::fs::write(&tmp, &dll).is_ok() && std::fs::rename(&tmp, &path).is_err() {
                let _ = std::fs::remove_file(&tmp); // another TrilogyWB window is using it
            }
        }
        let wide = HSTRING::from(path.as_os_str());
        unsafe { LoadLibraryW(&wide) }.ok().map(|m| m.0 as usize)
    });
    raw.map(|m| HMODULE(m as *mut c_void))
}

type Proc = unsafe extern "system" fn() -> isize;

fn proc(name: &'static [u8]) -> Option<Proc> {
    let module = module()?;
    unsafe { GetProcAddress(module, PCSTR(name.as_ptr())) }
}

macro_rules! forward {
    ($name:ident ( $($arg:ident : $ty:ty),* )) => {
        #[unsafe(no_mangle)]
        pub unsafe extern "system" fn $name($($arg: $ty),*) -> i32 {
            type F = unsafe extern "system" fn($($ty),*) -> i32;
            match proc(concat!(stringify!($name), "\0").as_bytes()) {
                Some(f) => unsafe { std::mem::transmute::<Proc, F>(f)($($arg),*) },
                None => NOT_FOUND,
            }
        }
    };
}

forward!(CompareBrowserVersions(a: *const u16, b: *const u16, result: *mut i32));
forward!(CreateCoreWebView2Environment(handler: *mut c_void));
forward!(CreateCoreWebView2EnvironmentWithOptions(
    folder: *const u16,
    data: *const u16,
    options: *mut c_void,
    handler: *mut c_void
));
forward!(GetAvailableCoreWebView2BrowserVersionString(folder: *const u16, info: *mut *mut u16));
forward!(GetAvailableCoreWebView2BrowserVersionStringWithOptions(
    folder: *const u16,
    options: *mut c_void,
    info: *mut *mut u16
));
