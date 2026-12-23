//! The Windows side of `open` (crate::open decides): App Paths from the
//! registry, known folders (SHGetKnownFolderPath), shortcut targets
//! (IShellLinkW), URL scheme handlers (AssocQueryStringW), and the launch
//! itself (ShellExecuteExW with the `open` verb).

use std::ffi::c_void;
use std::path::{Path, PathBuf};

use windows::Win32::Foundation::ERROR_SUCCESS;
use windows::Win32::System::Com::{
    CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE, CoCreateInstance, CoInitializeEx,
    CoTaskMemFree, CoUninitialize, IPersistFile, STGM_READ,
};
use windows::Win32::System::Registry::{
    HKEY, HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_READ, RRF_RT_REG_SZ, RegCloseKey, RegEnumKeyExW, RegGetValueW,
    RegOpenKeyExW,
};
use windows::Win32::UI::Shell::{
    ASSOCF_IS_PROTOCOL, ASSOCSTR_EXECUTABLE, AssocQueryStringW, FOLDERID_CommonPrograms, FOLDERID_Desktop,
    FOLDERID_Documents, FOLDERID_Downloads, FOLDERID_Music, FOLDERID_Pictures, FOLDERID_Profile, FOLDERID_Programs,
    FOLDERID_Public, FOLDERID_System, FOLDERID_Videos, IShellLinkW, KF_FLAG_DEFAULT, SEE_MASK_FLAG_NO_UI,
    SEE_MASK_NOASYNC, SHELLEXECUTEINFOW, SHGetKnownFolderPath, ShellExecuteExW, ShellLink,
};
use windows::Win32::UI::WindowsAndMessaging::{ASFW_ANY, AllowSetForegroundWindow, SW_SHOWNOACTIVATE, SW_SHOWNORMAL};
use windows::core::{GUID, HSTRING, Interface, PCWSTR, PWSTR, w};

use super::probe;
use crate::open::{Folder, Shell, ShellCall, Show, WinSystem};

/// Windows as the opener reads it.
pub struct System;

fn known(id: &GUID) -> Option<String> {
    // SAFETY: the returned buffer is freed with CoTaskMemFree, as documented.
    unsafe {
        let p = SHGetKnownFolderPath(id, KF_FLAG_DEFAULT, None).ok()?;
        let s = p.to_string().ok();
        CoTaskMemFree(Some(p.0 as *const c_void));
        s.filter(|s| !s.is_empty())
    }
}

/// The default value of `key\sub`, REG_SZ or REG_EXPAND_SZ (expanded).
fn reg_default(key: HKEY, sub: &str) -> Option<String> {
    let sub = HSTRING::from(sub);
    let mut size: u32 = 0;
    // SAFETY: the first call only reads the size; the second writes at most `size` bytes.
    unsafe {
        if RegGetValueW(key, &sub, PCWSTR::null(), RRF_RT_REG_SZ, None, None, Some(&mut size)) != ERROR_SUCCESS {
            return None;
        }
        let mut buf = vec![0u16; (size as usize).div_ceil(2) + 1];
        let mut bytes = (buf.len() * 2) as u32;
        let data = Some(buf.as_mut_ptr() as *mut c_void);
        if RegGetValueW(key, &sub, PCWSTR::null(), RRF_RT_REG_SZ, None, data, Some(&mut bytes)) != ERROR_SUCCESS {
            return None;
        }
        let len = (bytes as usize / 2).min(buf.len());
        let s = String::from_utf16_lossy(&buf[..len]);
        Some(s.trim_end_matches('\0').to_string()).filter(|s| !s.trim().is_empty())
    }
}

impl WinSystem for System {
    fn start_menu_dirs(&self) -> Vec<PathBuf> {
        [FOLDERID_CommonPrograms, FOLDERID_Programs]
            .iter()
            .filter_map(known)
            .map(PathBuf::from)
            .collect()
    }

    fn app_paths(&self) -> Vec<(String, String)> {
        let mut out = Vec::new();
        for root in [HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE] {
            let mut key = HKEY::default();
            // SAFETY: the key is closed below; names are read into a buffer of their stated length.
            unsafe {
                let path = w!("SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths");
                if RegOpenKeyExW(root, path, None, KEY_READ, &mut key) != ERROR_SUCCESS {
                    continue;
                }
                for i in 0..4000u32 {
                    let mut name = [0u16; 256];
                    let mut len = name.len() as u32;
                    let r = RegEnumKeyExW(key, i, Some(PWSTR(name.as_mut_ptr())), &mut len, None, None, None, None);
                    if r != ERROR_SUCCESS {
                        break; // ERROR_NO_MORE_ITEMS
                    }
                    let sub = String::from_utf16_lossy(&name[..len as usize]);
                    if let Some(value) = reg_default(key, &sub) {
                        out.push((sub, value));
                    }
                }
                let _ = RegCloseKey(key);
            }
        }
        out
    }

    fn known_folder(&self, which: Folder) -> Option<String> {
        let id = match which {
            Folder::Profile => FOLDERID_Profile,
            Folder::Desktop => FOLDERID_Desktop,
            Folder::Documents => FOLDERID_Documents,
            Folder::Downloads => FOLDERID_Downloads,
            Folder::Pictures => FOLDERID_Pictures,
            Folder::Music => FOLDERID_Music,
            Folder::Videos => FOLDERID_Videos,
            Folder::Public => FOLDERID_Public,
        };
        known(&id)
    }

    fn system_dir(&self) -> Option<String> {
        known(&FOLDERID_System)
    }

    /// Needs COM on this thread (crate::win::init).
    fn shortcut_target(&self, lnk: &str) -> Option<String> {
        // SAFETY: COM objects are released when dropped; GetPath writes into `buf` only.
        unsafe {
            let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER).ok()?;
            let file: IPersistFile = link.cast().ok()?;
            file.Load(&HSTRING::from(lnk), STGM_READ).ok()?;
            let mut buf = [0u16; 1024];
            link.GetPath(&mut buf, std::ptr::null_mut(), 0).ok()?;
            let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
            Some(String::from_utf16_lossy(&buf[..len])).filter(|s| !s.trim().is_empty())
        }
    }

    fn scheme_handler(&self, scheme: &str) -> Option<String> {
        let mut buf = [0u16; 1024];
        let mut len = buf.len() as u32;
        // SAFETY: `len` is the buffer's length in characters.
        unsafe {
            let hr = AssocQueryStringW(
                ASSOCF_IS_PROTOCOL,
                ASSOCSTR_EXECUTABLE,
                &HSTRING::from(scheme),
                w!("open"),
                Some(PWSTR(buf.as_mut_ptr())),
                &mut len,
            );
            if hr.is_err() {
                return None;
            }
        }
        let end = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
        Some(String::from_utf16_lossy(&buf[..end])).filter(|s| !s.trim().is_empty())
    }

    fn process_image(&self, pid: u32) -> Option<String> {
        probe::image_path(pid)
    }

    fn is_folder(&self, path: &str) -> bool {
        Path::new(path).is_dir()
    }

    fn is_file(&self, path: &str) -> bool {
        Path::new(path).is_file()
    }
}

/// ShellExecuteExW on a short-lived thread with its own single-threaded COM
/// apartment (shell extensions expect one; the session thread is MTA), with
/// no error dialog (SEE_MASK_FLAG_NO_UI) and finished before the thread
/// ends (SEE_MASK_NOASYNC). No parameters: never a command line.
pub struct ShellExecute;

impl Shell for ShellExecute {
    fn execute(&mut self, call: &ShellCall) -> Result<(), String> {
        let call = call.clone();
        std::thread::spawn(move || execute_now(&call))
            .join()
            .map_err(|_| "open_failed: the launcher thread failed".to_string())?
    }
}

fn execute_now(call: &ShellCall) -> Result<(), String> {
    let verb = HSTRING::from(call.verb);
    let file = HSTRING::from(call.file.as_str());
    let show = match call.show {
        Show::Normal => SW_SHOWNORMAL,
        Show::NoActivate => SW_SHOWNOACTIVATE,
    };
    let mut info = SHELLEXECUTEINFOW {
        cbSize: std::mem::size_of::<SHELLEXECUTEINFOW>() as u32,
        fMask: SEE_MASK_NOASYNC | SEE_MASK_FLAG_NO_UI,
        lpVerb: PCWSTR(verb.as_ptr()),
        lpFile: PCWSTR(file.as_ptr()),
        nShow: show.0,
        ..Default::default()
    };
    // SAFETY: `info` and the strings it points to outlive the call; COM is
    // initialized and uninitialized on this thread only.
    unsafe {
        let com = CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE);
        if call.allow_foreground {
            // Lets what opens take the foreground; works when this process may set it itself.
            let _ = AllowSetForegroundWindow(ASFW_ANY);
        }
        let result = ShellExecuteExW(&mut info);
        if com.is_ok() {
            CoUninitialize();
        }
        result.map_err(|e| format!("open_failed: ShellExecuteExW: {e}"))
    }
}
