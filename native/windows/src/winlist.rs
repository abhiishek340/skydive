//! Top-level windows and process identity, pure: the real backend reads the
//! raw values with EnumWindows, GetWindowThreadProcessId, IsWindowVisible,
//! IsIconic, DwmGetWindowAttribute (DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS),
//! GetClassNameW, EnumChildWindows (Store app frames only) and the process
//! image path, and hands them here. Process identity is pid plus creation
//! time (GetProcessTimes); a process counts as alive only while a zero-timeout
//! wait on its handle times out (win/probe.rs), never from its exit time.

use skydive_client_core::backend::FrontApp;
use skydive_client_core::privacy::{TargetBinding, WindowInfo};

/// A FILETIME (100 ns ticks since 1601) as one number: the process creation
/// time that pins a pid to one process instance.
pub fn filetime(low: u32, high: u32) -> u64 {
    ((high as u64) << 32) | low as u64
}

/// One top-level window as EnumWindows reports it, in z-order (topmost first).
#[derive(Debug, Clone, Default, PartialEq)]
pub struct RawWindow {
    /// HWND as an integer, so this stays OS-neutral.
    pub hwnd: isize,
    pub pid: u32,
    pub visible: bool,
    /// DWMWA_CLOAKED: on another virtual desktop, or a suspended UWP frame.
    pub cloaked: bool,
    pub iconic: bool,
    /// WS_EX_TOOLWINDOW without WS_EX_APPWINDOW (tooltips, floating palettes
    /// still count: they are the app's pixels; only invisible ones are dropped).
    pub tool: bool,
    /// DWMWA_EXTENDED_FRAME_BOUNDS: `[left, top, right, bottom]` in physical
    /// pixels, without the invisible resize borders.
    pub bounds: [i32; 4],
    /// GetClassNameW.
    pub class: String,
    /// A Store app frame's child windows as (class, pid, hwnd); empty otherwise.
    pub hosted: Vec<(String, u32, isize)>,
    /// The window's own process image is ApplicationFrameHost.exe (read only
    /// for windows of FRAME_HOST_CLASS).
    pub frame_host: bool,
}

/// The frame every Store (UWP) app is drawn in. It belongs to
/// ApplicationFrameHost.exe, which all Store apps share.
pub const FRAME_HOST_CLASS: &str = "ApplicationFrameWindow";
/// The Store app's own window inside that frame, owned by the app's process.
pub const CORE_WINDOW_CLASS: &str = "Windows.UI.Core.CoreWindow";
/// The process that draws every Store app frame.
pub const FRAME_HOST_IMAGE: &str = "ApplicationFrameHost.exe";

/// The image path names the Store frame host (any folder, any case).
pub fn is_frame_host_image(image_path: &str) -> bool {
    image_path
        .rsplit(['\\', '/'])
        .next()
        .is_some_and(|f| f.eq_ignore_ascii_case(FRAME_HOST_IMAGE))
}

/// The app process a top-level window belongs to, and the window UI
/// Automation starts from. A Store app frame is attributed to the app's own
/// process through its CoreWindow child, so binding Calculator never binds
/// the frame host that draws every Store app. Only a window whose class is
/// the frame's *and* whose process is ApplicationFrameHost.exe is
/// re-attributed: any other program can register that class name. A frame
/// without that child (the app is suspended) stays with the frame host and
/// never matches a Store app target..
pub fn owner(w: &RawWindow) -> (u32, isize) {
    if w.class == FRAME_HOST_CLASS
        && w.frame_host
        && let Some((_, pid, hwnd)) = w
            .hosted
            .iter()
            .find(|(class, pid, _)| class == CORE_WINDOW_CLASS && *pid != w.pid)
    {
        return (*pid, *hwnd);
    }
    (w.pid, w.hwnd)
}

impl RawWindow {
    pub fn on_screen(&self) -> bool {
        self.visible
            && !self.cloaked
            && !self.iconic
            && self.bounds[2] > self.bounds[0]
            && self.bounds[3] > self.bounds[1]
    }
    pub fn rect(&self) -> [f64; 4] {
        let [l, t, r, b] = self.bounds;
        [l as f64, t as f64, (r - l) as f64, (b - t) as f64]
    }
}

/// Visible windows (not cloaked, not minimized) with their owning app
/// instance; windows whose process start time cannot be read are left out
/// (they can never match a binding). Order kept: topmost first.
pub fn window_infos(raws: &[RawWindow], start_time: &dyn Fn(u32) -> Option<u64>) -> Vec<(isize, WindowInfo)> {
    raws.iter()
        .filter(|w| w.visible)
        .filter_map(|w| {
            let (pid, _) = owner(w);
            let start_time = start_time(pid)?;
            Some((
                w.hwnd,
                WindowInfo {
                    owner: TargetBinding { pid, start_time },
                    rect: w.rect(),
                    on_screen: w.on_screen(),
                },
            ))
        })
        .collect()
}

/// The target's windows to capture in Private mode, bottom first (paint
/// order), so where two of its windows overlap the upper one wins.
pub fn paint_order(windows: &[(isize, WindowInfo)], binding: TargetBinding) -> Vec<(isize, [f64; 4])> {
    windows
        .iter()
        .rev()
        .filter(|(_, w)| w.owner == binding && w.on_screen)
        .map(|(h, w)| (*h, w.rect))
        .collect()
}

/// The first non-null window of `candidates` (focus, caret, active), else
/// `fallback` (the target's topmost window). Background keys go there.
pub fn first_window(candidates: &[isize], fallback: isize) -> isize {
    candidates.iter().copied().find(|h| *h != 0).unwrap_or(fallback)
}

/// An app's name on Windows: the file stem of an executable path (after the
/// last `\\` or `/`, without `.exe` in any case). `skydive run` names the app
/// in front the same way (engine/skydive/policy/front_app.py; both checked
/// against spec/app-name-vectors.json).
pub fn exe_stem(path: &str) -> &str {
    let file = path.rsplit(['\\', '/']).next().unwrap_or(path);
    match file.len().checked_sub(4) {
        Some(i) if file.is_char_boundary(i) && file[i..].eq_ignore_ascii_case(".exe") => &file[..i],
        _ => file,
    }
}

/// `--private NAME`: the executable's file stem, case-insensitive
/// (`notepad`, `Notepad.exe` and a full path all match notepad.exe).
pub fn exe_matches(image_path: &str, name: &str) -> bool {
    let want = exe_stem(name);
    !want.is_empty() && exe_stem(image_path).eq_ignore_ascii_case(want)
}

/// Pick the app instance for `--private NAME`: the process of the topmost
/// visible window whose executable matches, with the app's name (its exe
/// stem: `notepad` for `Notepad.exe` or a full path), which the session
/// reports as `target_app`. `image` answers the image path of a pid
/// (QueryFullProcessImageNameW).
pub fn find_target(
    windows: &[(isize, WindowInfo)],
    name: &str,
    image: &dyn Fn(u32) -> Option<String>,
) -> Result<(TargetBinding, String), String> {
    windows
        .iter()
        .filter(|(_, w)| w.on_screen)
        .find_map(|(_, w)| {
            let path = image(w.owner.pid).filter(|p| exe_matches(p, name))?;
            Some((w.owner, exe_stem(&path).to_string()))
        })
        .ok_or_else(|| format!("no visible window of an app named {name:?}; start it first"))
}

/// The app of the foreground window (GetForegroundWindow, read as a
/// [`RawWindow`]), named as `--private` names apps: its owner's exe stem, a
/// Store app's frame counted as the app ([`owner`]). Its instance is unknown
/// when its start time cannot be read. None without a process or a name.
pub fn front_app(
    w: &RawWindow,
    start_time: &dyn Fn(u32) -> Option<u64>,
    image: &dyn Fn(u32) -> Option<String>,
) -> Option<FrontApp> {
    let (pid, _) = owner(w);
    if pid == 0 {
        return None;
    }
    let path = image(pid)?;
    let name = exe_stem(&path);
    if name.is_empty() {
        return None;
    }
    Some(FrontApp {
        binding: start_time(pid).map(|start_time| TargetBinding { pid, start_time }),
        name: name.to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn raw(hwnd: isize, pid: u32, bounds: [i32; 4]) -> RawWindow {
        RawWindow {
            hwnd,
            pid,
            visible: true,
            bounds,
            ..Default::default()
        }
    }

    #[test]
    fn filetime_joins_the_halves() {
        assert_eq!(filetime(0x0000_0001, 0x01DB_0000), 0x01DB_0000_0000_0001);
    }

    #[test]
    fn lists_visible_uncloaked_windows_with_their_instance() {
        let mut cloaked = raw(3, 20, [0, 0, 100, 100]);
        cloaked.cloaked = true;
        let mut minimized = raw(4, 10, [0, 0, 100, 100]);
        minimized.iconic = true;
        let mut hidden = raw(5, 10, [0, 0, 100, 100]);
        hidden.visible = false;
        let raws = [
            raw(1, 10, [100, 50, 500, 350]),
            raw(2, 99, [0, 0, 10, 10]),
            cloaked,
            minimized,
            hidden,
        ];
        let start = |pid: u32| (pid != 99).then_some(pid as u64 * 1000);
        let list = window_infos(&raws, &start);
        assert_eq!(list.len(), 3, "hidden and unreadable processes dropped: {list:?}");
        assert_eq!(
            list[0].1,
            WindowInfo {
                owner: TargetBinding {
                    pid: 10,
                    start_time: 10000
                },
                rect: [100.0, 50.0, 400.0, 300.0],
                on_screen: true
            }
        );
        assert!(!list[1].1.on_screen, "cloaked is not on screen");
        assert!(!list[2].1.on_screen, "minimized is not on screen");
    }

    #[test]
    fn a_store_app_frame_belongs_to_the_app_not_the_frame_host() {
        let mut frame = raw(1, 500, [0, 0, 300, 400]);
        frame.class = FRAME_HOST_CLASS.into();
        frame.frame_host = true;
        frame.hosted = vec![
            ("ApplicationFrameTitleBarWindow".into(), 500, 11),
            (CORE_WINDOW_CLASS.into(), 42, 12),
        ];
        assert_eq!(owner(&frame), (42, 12), "the app's process, read from its CoreWindow");
        // The class name alone is not enough: any program can register it.
        let mut imposter = frame.clone();
        imposter.frame_host = false;
        assert_eq!(
            owner(&imposter),
            (500, 1),
            "not ApplicationFrameHost.exe: never re-attributed"
        );
        let list = window_infos(&[frame.clone()], &|pid| Some(pid as u64));
        assert_eq!(
            (list[0].0, list[0].1.owner.pid),
            (1, 42),
            "the frame is listed (captured) as the app's window"
        );
        // Suspended: the CoreWindow is gone, the frame stays with the host.
        frame.hosted.truncate(1);
        assert_eq!(owner(&frame), (500, 1));
        // Only the frame class is re-attributed, never an ordinary window.
        let mut other = raw(2, 7, [0, 0, 1, 1]);
        other.hosted = vec![(CORE_WINDOW_CLASS.into(), 42, 12)];
        assert_eq!(owner(&other), (7, 2));
    }

    #[test]
    fn names_the_frame_host_image_in_any_folder_and_case() {
        assert!(is_frame_host_image(r"C:\Windows\System32\ApplicationFrameHost.exe"));
        assert!(is_frame_host_image(r"C:\WINDOWS\system32\applicationframehost.EXE"));
        // A look-alike name in a writable folder (not a user profile path, which the leak scan refuses).
        assert!(!is_frame_host_image(r"C:\Windows\Temp\ApplicationFrameHost.exe.evil"));
        assert!(!is_frame_host_image(r"C:\x\NotApplicationFrameHost.exe"));
        assert!(!is_frame_host_image(""));
    }

    #[test]
    fn binding_one_store_app_never_captures_another() {
        let frame = |hwnd, app_pid, core| RawWindow {
            class: FRAME_HOST_CLASS.into(),
            frame_host: true,
            hosted: vec![(CORE_WINDOW_CLASS.into(), app_pid, core)],
            ..raw(hwnd, 500, [0, 0, 100, 100])
        };
        let list = window_infos(&[frame(1, 42, 11), frame(2, 43, 12)], &|pid| Some(pid as u64));
        let calculator = TargetBinding {
            pid: 42,
            start_time: 42,
        };
        let order = paint_order(&list, calculator);
        assert_eq!(
            order.iter().map(|(h, _)| *h).collect::<Vec<_>>(),
            vec![1],
            "only Calculator's frame, not every Store app"
        );
        let host = TargetBinding {
            pid: 500,
            start_time: 500,
        };
        assert!(
            paint_order(&list, host).is_empty(),
            "the frame host owns no attributed frame"
        );
    }

    #[test]
    fn private_mode_paints_only_the_target_bottom_first() {
        let me = TargetBinding { pid: 10, start_time: 1 };
        let other = TargetBinding { pid: 11, start_time: 1 };
        let reused = TargetBinding { pid: 10, start_time: 2 };
        let w = |owner, x| WindowInfo {
            owner,
            rect: [x, 0.0, 10.0, 10.0],
            on_screen: true,
        };
        let list = vec![
            (1, w(me, 1.0)),
            (2, w(other, 2.0)),
            (3, w(reused, 3.0)),
            (4, w(me, 4.0)),
        ];
        assert_eq!(
            paint_order(&list, me),
            vec![(4, [4.0, 0.0, 10.0, 10.0]), (1, [1.0, 0.0, 10.0, 10.0])]
        );
    }

    #[test]
    fn keys_go_to_the_focus_then_caret_then_active_window() {
        assert_eq!(first_window(&[7, 8, 9], 1), 7);
        assert_eq!(
            first_window(&[0, 8, 9], 1),
            8,
            "no focus (app in the background): the caret's window"
        );
        assert_eq!(first_window(&[0, 0, 9], 1), 9);
        assert_eq!(first_window(&[0, 0, 0], 1), 1, "the topmost window last");
    }

    #[test]
    fn finds_the_target_by_executable_name() {
        assert!(exe_matches(r"C:\Windows\System32\notepad.exe", "Notepad"));
        assert!(exe_matches(r"C:\x\skydive-fixture.exe", "skydive-fixture.exe"));
        assert!(!exe_matches(r"C:\x\notepad++.exe", "notepad"));
        assert!(!exe_matches(r"C:\x\a.exe", ""));
        let a = TargetBinding { pid: 1, start_time: 5 };
        let b = TargetBinding { pid: 2, start_time: 6 };
        let w = |owner, on_screen| WindowInfo {
            owner,
            rect: [0.0, 0.0, 1.0, 1.0],
            on_screen,
        };
        let list = vec![(1, w(a, false)), (2, w(b, true)), (3, w(a, true))];
        let image = |pid: u32| {
            Some(if pid == 1 {
                r"C:\a\notepad.exe".to_string()
            } else {
                r"C:\b\calc.exe".to_string()
            })
        };
        assert_eq!(find_target(&list, "notepad", &image).unwrap().0, a);
        assert!(find_target(&list, "word", &image).is_err());
    }

    /// P-32: the session reports the bound app by its name (the exe stem),
    /// not the text typed, so `[app_policy.notepad]` applies to `--private
    /// Notepad.exe` and to a full path.
    #[test]
    fn the_target_is_named_by_its_exe_stem_whatever_was_typed() {
        let a = TargetBinding { pid: 1, start_time: 5 };
        let list = vec![(
            1,
            WindowInfo {
                owner: a,
                rect: [0.0, 0.0, 1.0, 1.0],
                on_screen: true,
            },
        )];
        let image = |_| Some(r"C:\Program Files\KeePass\KeePass.Exe".to_string());
        for typed in [
            "keepass",
            "KeePass.exe",
            "KEEPASS.EXE",
            r"C:\Program Files\KeePass\KeePass.Exe",
            "D:/elsewhere/keepass.exe",
        ] {
            assert_eq!(
                find_target(&list, typed, &image),
                Ok((a, "KeePass".to_string())),
                "{typed}"
            );
        }
    }

    /// The app in front for `client.state`: named as `--private` names it,
    /// a Store app's frame counted as the app (as `skydive run`'s reader,
    /// engine/skydive/policy/front_app.py).
    #[test]
    fn the_app_in_front_is_named_as_private_names_it() {
        let image = |pid: u32| match pid {
            10 => Some(r"C:\Windows\System32\notepad.exe".to_string()),
            42 => Some(r"C:\Program Files\WindowsApps\Calc\CalculatorApp.exe".to_string()),
            500 => Some(r"C:\Windows\System32\ApplicationFrameHost.exe".to_string()),
            77 => Some(r"C:\x\".to_string()),
            _ => None,
        };
        let start = |pid: u32| (pid != 11).then_some(pid as u64 * 10);
        let window = raw(1, 10, [0, 0, 10, 10]);
        assert_eq!(
            front_app(&window, &start, &image),
            Some(FrontApp {
                binding: Some(TargetBinding {
                    pid: 10,
                    start_time: 100
                }),
                name: "notepad".into()
            })
        );
        let mut frame = raw(2, 500, [0, 0, 10, 10]);
        frame.class = FRAME_HOST_CLASS.into();
        frame.frame_host = true;
        frame.hosted = vec![(CORE_WINDOW_CLASS.into(), 42, 12)];
        assert_eq!(front_app(&frame, &start, &image).unwrap().name, "CalculatorApp");
        assert_eq!(front_app(&frame, &start, &image).unwrap().binding.unwrap().pid, 42);
        // A suspended Store app: the frame host, by its own name.
        frame.hosted.clear();
        assert_eq!(front_app(&frame, &start, &image).unwrap().name, "ApplicationFrameHost");
        // A start time that cannot be read: named, but never the target.
        let unreadable = RawWindow {
            pid: 11,
            ..raw(3, 11, [0, 0, 1, 1])
        };
        let image11 = |_| Some(r"C:\x\calc.exe".to_string());
        assert_eq!(
            front_app(&unreadable, &start, &image11),
            Some(FrontApp {
                binding: None,
                name: "calc".into()
            })
        );
        // No process, no image, or an image without a file name: unknown.
        assert_eq!(front_app(&raw(4, 0, [0, 0, 1, 1]), &start, &image), None);
        assert_eq!(front_app(&raw(5, 99, [0, 0, 1, 1]), &start, &image), None);
        assert_eq!(front_app(&raw(6, 77, [0, 0, 1, 1]), &start, &image), None);
    }

    /// spec/app-name-vectors.json: the names `skydive run` gives the app in
    /// front on Windows match the apps `--private` matches here.
    #[test]
    fn names_apps_as_the_shared_vectors_say() {
        let mut dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let doc: serde_json::Value = loop {
            let p = dir.join("spec/app-name-vectors.json");
            if p.is_file() {
                break serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
            }
            assert!(dir.pop(), "spec/app-name-vectors.json not found");
        };
        let apps = doc["windows"]["apps"].as_array().unwrap();
        assert!(!apps.is_empty());
        let strs = |v: &serde_json::Value| -> Vec<String> {
            v.as_array()
                .unwrap()
                .iter()
                .map(|s| s.as_str().unwrap().to_string())
                .collect()
        };
        for app in apps {
            let image = app["image"].as_str().unwrap();
            assert_eq!(exe_stem(image), app["stem"].as_str().unwrap(), "{image}");
            for name in strs(&app["names"]) {
                assert!(exe_matches(image, &name), "{name:?} names {image}");
            }
            for name in strs(&app["not"]) {
                assert!(!exe_matches(image, &name), "{name:?} does not name {image}");
            }
        }
    }
}
