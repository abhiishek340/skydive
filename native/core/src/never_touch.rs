//! Never-touch apps on the Windows and Linux clients (P-08), pure: which
//! windows belong to an app on the user's list, what of a frame is blacked
//! out, and whether input would land on one. The OS crates list the windows
//! ([`crate::backend::WindowList`]); the session applies the rules.
//!
//! As on macOS (`NeverTouch.swift`, `Capture.swift`, `Executor.swift`):
//!
//! - Every frame goes out with the listed apps' windows painted black, before
//!   the change grid is sampled and before encoding.
//! - A press, release or scroll at a point over one of their windows, keys
//!   while one has the keyboard focus, and any input in Background mode when
//!   the bound target itself is listed, are refused with `never_touch`. A
//!   plain move only hovers. A pointer event without a point acts where the
//!   pointer is; when that is unknown it is refused.
//! - Nothing is sent before the list is known (`session.created`).
//!
//! An app is listed when an entry names it as the brain matches entries
//! (`policy/never_touch.py`: a name as whole words, an id only itself) or as
//! `--private` would name it (`policy/front_app.py` `gate_name`, the shared
//! rule in spec/app-name-vectors.json: the exe stem on Windows, a process
//! name, executable file name or WM_CLASS part on Linux).
//!
//! The black-out follows the stacking order: a listed window is blacked out
//! except where an opaque window of another app lies above it (less a border
//! of [`OCCLUDER_INSET_PT`]), so a listed app maximized behind others does
//! not black out the whole screen. A window that may be translucent (layered
//! on Windows, a 32-bit visual or an opacity below full on X11) hides
//! nothing. The hit test refuses a point inside the
//! blacked-out part of a listed window, and a point whose topmost window that
//! takes clicks is listed (a click-through overlay above it does not count).

use crate::frame_gate::PixelLayout;
use crate::open::NeverTouch;
use crate::plan::{Mapping, PlannedEvent};

/// The client error, as the brain and the macOS client word it. It never
/// names the app.
pub const REFUSAL: &str = crate::open::NEVER_TOUCH;

/// Above this many pieces a listed window's visible part is blacked out
/// whole instead (fails closed: only more is hidden).
pub const MAX_PIECES: usize = 64;

/// A window above a listed one hides it only this far (points) inside its
/// own edges: rounded corners (8 px on Windows 11), anti-aliased edges and a
/// window that moved a little between the listing and the grab never let
/// the listed window's pixels through at a border.
pub const OCCLUDER_INSET_PT: f64 = 8.0;

/// What of `w` hides what is under it: its rect without a border of
/// [`OCCLUDER_INSET_PT`]. None when nothing is left.
fn hiding(w: &AppWindow) -> Option<[f64; 4]> {
    let i = OCCLUDER_INSET_PT;
    let r = [w.rect[0] + i, w.rect[1] + i, w.rect[2] - 2.0 * i, w.rect[3] - 2.0 * i];
    (w.visible && w.opaque && usable(w.rect) && r[2] > 0.0 && r[3] > 0.0).then_some(r)
}

/// The names one app answers to, as the client names apps for `--private`.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct AppNames {
    /// Windows: the exe stem. Linux: the process names (comm, the exe file
    /// name: `proc::ordered_names`), then WM_CLASS instance and class.
    pub names: Vec<String>,
    /// Windows: the process image path, which `--private` matches by its
    /// exe stem. None on Linux, where a name must equal an entry.
    pub image: Option<String>,
}

/// One top-level window as the OS stacks it, in global points.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct AppWindow {
    /// HWND or X11 window id: what [`crate::backend::WindowList::focused`] names.
    pub id: u64,
    /// The window it belongs to: its owner (Windows `GW_OWNER`) or the window
    /// it is a dialog of (X11 `WM_TRANSIENT_FOR`). A window of a listed
    /// window is listed too, whatever process draws it.
    pub owner: Option<u64>,
    /// The process that owns it, when known.
    pub pid: Option<u32>,
    /// Every app whose pixels it shows: its own process's and, for a Store
    /// app frame on Windows, the app drawn inside it. Listed if any is.
    pub apps: Vec<AppNames>,
    /// `[x, y, w, h]` with decorations (the title bar can name a document).
    pub rect: [f64; 4],
    /// Drawn now: mapped, not minimized, not cloaked or hidden.
    pub visible: bool,
    /// Hides what is under it. False for a window that may be translucent.
    pub opaque: bool,
    /// Clicks pass through it to the window below (a layered, transparent
    /// overlay on Windows).
    pub click_through: bool,
}

/// The file stem of an executable path: after the last `\` or `/`, without
/// `.exe` in any case. The Windows client names apps by it
/// (spec/app-name-vectors.json, `policy/front_app.py` `exe_stem`).
pub fn exe_stem(path: &str) -> &str {
    let file = path.rsplit(['\\', '/']).next().unwrap_or(path);
    match file.len().checked_sub(4) {
        Some(i) if file.is_char_boundary(i) && file[i..].eq_ignore_ascii_case(".exe") => &file[..i],
        _ => file,
    }
}

/// `--private NAME` on Windows: NAME's file stem is the image's, ignoring
/// ASCII case (`notepad`, `Notepad.exe` and a full path all name notepad.exe).
pub fn exe_matches(image_path: &str, name: &str) -> bool {
    let want = exe_stem(name);
    !want.is_empty() && exe_stem(image_path).eq_ignore_ascii_case(want)
}

/// `--private NAME` on Linux: one of the names equals it after trimming,
/// ignoring case. `pid:N` names a process, not an app.
fn linux_names_it(names: &[String], query: &str) -> bool {
    let q = query.trim();
    if q.is_empty() || q.starts_with("pid:") {
        return false;
    }
    let q = q.to_lowercase();
    names.iter().any(|n| n.trim().to_lowercase() == q)
}

/// Whether `app` is on the list: an entry matches one of its names as the
/// brain matches, or names it as `--private` would.
pub fn names_app(list: &NeverTouch, app: &AppNames) -> bool {
    if list.is_empty() {
        return false;
    }
    if list.matches_any(app.names.iter().map(String::as_str)) {
        return true;
    }
    list.entries().iter().any(|e| match &app.image {
        Some(image) => exe_matches(image, e),
        None => linux_names_it(&app.names, e),
    })
}

/// For each window of `windows`, whether it is listed: one of its apps is,
/// or the window it belongs to is (followed up to 16 owners; a longer or
/// circular chain counts as listed, failing closed).
pub fn listed(windows: &[AppWindow], list: &NeverTouch) -> Vec<bool> {
    let own: Vec<bool> = windows
        .iter()
        .map(|w| w.apps.iter().any(|a| names_app(list, a)))
        .collect();
    let index = |id: u64| windows.iter().position(|w| w.id == id);
    (0..windows.len())
        .map(|i| {
            let mut at = i;
            for _ in 0..16 {
                if own[at] {
                    return true;
                }
                match windows[at].owner.filter(|o| *o != windows[at].id).and_then(index) {
                    Some(next) => at = next,
                    None => return false,
                }
            }
            true
        })
        .collect()
}

fn intersect(a: [f64; 4], b: [f64; 4]) -> Option<[f64; 4]> {
    let x1 = a[0].max(b[0]);
    let y1 = a[1].max(b[1]);
    let x2 = (a[0] + a[2]).min(b[0] + b[2]);
    let y2 = (a[1] + a[3]).min(b[1] + b[3]);
    (x2 > x1 && y2 > y1).then_some([x1, y1, x2 - x1, y2 - y1])
}

/// `r` minus `d`: up to four disjoint rects (above, below, left, right).
fn subtract(r: [f64; 4], d: [f64; 4]) -> Vec<[f64; 4]> {
    let Some([x1, y1, w, h]) = intersect(r, d) else {
        return vec![r];
    };
    let (x2, y2) = (x1 + w, y1 + h);
    let (rx2, ry2) = (r[0] + r[2], r[1] + r[3]);
    let mut out = Vec::new();
    if y1 > r[1] {
        out.push([r[0], r[1], r[2], y1 - r[1]]);
    }
    if ry2 > y2 {
        out.push([r[0], y2, r[2], ry2 - y2]);
    }
    if x1 > r[0] {
        out.push([r[0], y1, x1 - r[0], h]);
    }
    if rx2 > x2 {
        out.push([x2, y1, rx2 - x2, h]);
    }
    out
}

fn usable(r: [f64; 4]) -> bool {
    r.iter().all(|v| v.is_finite()) && r[2] > 0.0 && r[3] > 0.0
}

fn contains(r: [f64; 4], x: f64, y: f64) -> bool {
    x >= r[0] && y >= r[1] && x < r[0] + r[2] && y < r[1] + r[3]
}

/// The parts of `region` (global points) to black out: each visible listed
/// window clipped to the region, minus the opaque windows of other apps
/// stacked above it (each less a border of [`OCCLUDER_INSET_PT`]).
/// `windows` is topmost first.
pub fn blackout(windows: &[AppWindow], list: &NeverTouch, region: [f64; 4]) -> Vec<[f64; 4]> {
    if list.is_empty() {
        return Vec::new();
    }
    let listed = listed(windows, list);
    let mut out = Vec::new();
    for (i, w) in windows.iter().enumerate() {
        if !listed[i] || !w.visible || !usable(w.rect) {
            continue;
        }
        let Some(clipped) = intersect(w.rect, region) else {
            continue;
        };
        let mut parts = vec![clipped];
        for (j, above) in windows[..i].iter().enumerate() {
            let Some(hides) = hiding(above).filter(|_| !listed[j]) else {
                continue;
            };
            parts = parts.into_iter().flat_map(|p| subtract(p, hides)).collect();
            if parts.len() > MAX_PIECES {
                parts = vec![clipped];
                break;
            }
            if parts.is_empty() {
                break;
            }
        }
        out.extend(parts);
    }
    out
}

/// Whether everything in `rects` lies inside `cover`: a frame blacked out
/// with `cover` hides all of `rects`.
pub fn covered(rects: &[[f64; 4]], cover: &[[f64; 4]]) -> bool {
    rects.iter().all(|r| {
        let mut left = vec![*r];
        for c in cover {
            left = left.into_iter().flat_map(|p| subtract(p, *c)).collect();
            if left.is_empty() {
                return true;
            }
        }
        // Slivers from rounding (well under a pixel) do not count.
        left.iter().all(|p| p[2] < 0.01 || p[3] < 0.01)
    })
}

/// `rects` (global points) in pixels of the frame `m` maps, rounded outward
/// and grown by a pixel for scaling and JPEG bleed at the edges, clipped to
/// the frame: `[x, y, w, h]`.
pub fn frame_rects(rects: &[[f64; 4]], m: &Mapping) -> Vec<[u32; 4]> {
    let [fw, fh] = m.frame;
    if fw == 0 || fh == 0 || !(m.region[2] > 0.0 && m.region[3] > 0.0) {
        return Vec::new();
    }
    let sx = fw as f64 / m.region[2];
    let sy = fh as f64 / m.region[3];
    rects
        .iter()
        .filter(|r| usable(**r))
        .filter_map(|r| {
            let x0 = ((r[0] - m.region[0]) * sx).floor() - 1.0;
            let y0 = ((r[1] - m.region[1]) * sy).floor() - 1.0;
            let x1 = ((r[0] + r[2] - m.region[0]) * sx).ceil() + 1.0;
            let y1 = ((r[1] + r[3] - m.region[1]) * sy).ceil() + 1.0;
            let x0 = x0.clamp(0.0, fw as f64) as u32;
            let y0 = y0.clamp(0.0, fh as f64) as u32;
            let x1 = x1.clamp(0.0, fw as f64) as u32;
            let y1 = y1.clamp(0.0, fh as f64) as u32;
            (x1 > x0 && y1 > y0).then_some([x0, y0, x1 - x0, y1 - y0])
        })
        .collect()
}

/// Paint `rects` (frame pixels) black in packed pixels, `stride` bytes per
/// row. Alpha, where there is one, stays opaque. Rects are clipped to the
/// image; a buffer too short for its size is painted as far as it goes.
pub fn paint_black(data: &mut [u8], width: u32, height: u32, stride: usize, layout: PixelLayout, rects: &[[u32; 4]]) {
    let (bytes, black): (usize, &[u8]) = match layout {
        PixelLayout::Rgb24 => (3, &[0, 0, 0]),
        PixelLayout::Bgra32 => (4, &[0, 0, 0, 255]),
    };
    for r in rects {
        let x0 = r[0].min(width) as usize;
        let x1 = r[0].saturating_add(r[2]).min(width) as usize;
        let y0 = r[1].min(height) as usize;
        let y1 = r[1].saturating_add(r[3]).min(height) as usize;
        if x1 <= x0 {
            continue;
        }
        for y in y0..y1 {
            let start = y * stride + x0 * bytes;
            let end = y * stride + x1 * bytes;
            let Some(row) = data.get_mut(start..end.min(data.len())) else {
                break;
            };
            for px in row.chunks_exact_mut(bytes) {
                px.copy_from_slice(black);
            }
        }
    }
}

/// Black out what the plan says in a frame of `frame` pixels that shows
/// `region`: `black` in global points, as the capture plan carries it.
pub fn black_out_frame(
    data: &mut [u8],
    frame: [u32; 2],
    stride: usize,
    layout: PixelLayout,
    region: [f64; 4],
    black: &[[f64; 4]],
) {
    if black.is_empty() {
        return;
    }
    let rects = frame_rects(black, &Mapping { region, frame });
    paint_black(data, frame[0], frame[1], stride, layout, &rects);
}

/// The topmost visible window at a global point that takes clicks there.
pub fn window_at(windows: &[AppWindow], x: f64, y: f64) -> Option<usize> {
    windows
        .iter()
        .position(|w| w.visible && !w.click_through && usable(w.rect) && contains(w.rect, x, y))
}

/// Whether input at a global point would reach a listed app: the point is
/// in a blacked-out part of a listed window (as [`blackout`] computes it),
/// or the topmost window that takes clicks there is listed.
pub fn point_listed(windows: &[AppWindow], listed: &[bool], x: f64, y: f64) -> bool {
    if !x.is_finite() || !y.is_finite() {
        return true;
    }
    if window_at(windows, x, y).is_some_and(|i| listed[i]) {
        return true;
    }
    windows.iter().enumerate().any(|(i, w)| {
        listed[i]
            && w.visible
            && usable(w.rect)
            && contains(w.rect, x, y)
            && !windows[..i]
                .iter()
                .enumerate()
                .any(|(j, a)| !listed[j] && hiding(a).is_some_and(|r| contains(r, x, y)))
    })
}

/// Where keys go, as the session knows it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum KeyTarget {
    /// Drive mode: the window with the keyboard focus (its id); None when no
    /// window has it.
    Focus(Option<u64>),
    /// The focused window could not be read: keys are refused.
    Unknown,
}

/// Whether `events` would reach a listed app (the session refuses them with
/// [`REFUSAL`]). `windows` is the stack now, topmost first; `pointer` is
/// where the pointer is before these events (None: unknown); `keys` is where
/// keys go. A press, release or scroll acts at the last point the events
/// moved to, else at `pointer`; with neither it is refused. Keys (a key
/// press or text; a key release always runs) are refused when the window
/// with the focus is listed, or is not in the stack (it cannot be told).
pub fn refuses(
    events: &[PlannedEvent],
    list: &NeverTouch,
    windows: &[AppWindow],
    pointer: Option<(f64, f64)>,
    keys: KeyTarget,
) -> bool {
    if list.is_empty() {
        return false;
    }
    let listed = listed(windows, list);
    let mut at = pointer;
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => at = Some((*x, *y)),
            PlannedEvent::MouseDown { .. } | PlannedEvent::MouseUp { .. } | PlannedEvent::Scroll { .. } => match at {
                Some((x, y)) if !point_listed(windows, &listed, x, y) => {}
                _ => return true,
            },
            PlannedEvent::KeyDown { .. } | PlannedEvent::Unicode { .. } => match keys {
                KeyTarget::Unknown => return true,
                KeyTarget::Focus(None) => {}
                KeyTarget::Focus(Some(id)) => match windows.iter().position(|w| w.id == id) {
                    Some(i) if !listed[i] => {}
                    _ => return true,
                },
            },
            PlannedEvent::KeyUp { .. } | PlannedEvent::Sleep { .. } => {}
        }
    }
    false
}

/// Background mode: whether the bound process (`pid`) is a listed app, by
/// any of its windows in the stack or by the name it was bound by.
pub fn target_listed(windows: &[AppWindow], list: &NeverTouch, pid: u32, names: &[AppNames]) -> bool {
    if list.is_empty() {
        return false;
    }
    if names.iter().any(|a| names_app(list, a)) {
        return true;
    }
    let listed = listed(windows, list);
    windows.iter().zip(listed).any(|(w, l)| l && w.pid == Some(pid))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lines::Button;

    fn nt(entries: &[&str]) -> NeverTouch {
        NeverTouch::new(entries)
    }

    fn linux(names: &[&str]) -> AppNames {
        AppNames {
            names: names.iter().map(|s| s.to_string()).collect(),
            image: None,
        }
    }

    fn win_app(image: &str) -> AppNames {
        AppNames {
            names: vec![exe_stem(image).to_string()],
            image: Some(image.into()),
        }
    }

    fn window(id: u64, app: AppNames, rect: [f64; 4]) -> AppWindow {
        AppWindow {
            id,
            owner: None,
            pid: Some(id as u32 * 10),
            apps: vec![app],
            rect,
            visible: true,
            opaque: true,
            click_through: false,
        }
    }

    const SCREEN: [f64; 4] = [0.0, 0.0, 1920.0, 1080.0];

    fn area(rects: &[[f64; 4]]) -> f64 {
        rects.iter().map(|r| r[2] * r[3]).sum()
    }

    fn click(x: f64, y: f64) -> Vec<PlannedEvent> {
        vec![
            PlannedEvent::MouseMove { x, y },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
        ]
    }

    // ------------------------------------------------------------ naming

    #[test]
    fn names_follow_the_brain_and_the_private_rule() {
        let list = nt(&["1Password", "KeePass.exe", "Outlook", "com.example.bank"]);
        // Whole words of a name.
        assert!(names_app(&list, &linux(&["1password"])));
        assert!(names_app(&list, &linux(&["1Password 8"])));
        assert!(
            names_app(&list, &linux(&["1Password-BrowserSupport"])),
            "a hyphen ends a word"
        );
        assert!(!names_app(&list, &linux(&["1PasswordX"])), "not whole words");
        assert!(names_app(
            &list,
            &win_app(r"C:\Program Files\Microsoft Office\root\Office16\OUTLOOK.EXE")
        ));
        // An entry naming the app as --private would: KeePass.exe names the
        // exe stem KeePass on Windows (an id alone would match only itself).
        assert!(names_app(&list, &win_app(r"C:\Program Files\KeePass\KeePass.exe")));
        assert!(names_app(&list, &win_app(r"D:/x/keepass.EXE")));
        assert!(!names_app(&list, &win_app(r"C:\x\KeePassXC.exe")));
        // On Linux an entry equal to a WM_CLASS part names the app.
        let list = nt(&["Navigator", "org.keepassxc.KeePassXC"]);
        assert!(names_app(&list, &linux(&["firefox", "Navigator", "firefox"])));
        assert!(names_app(&list, &linux(&["keepassxc", "org.keepassxc.KeePassXC"])));
        assert!(!names_app(&list, &linux(&["keepassxc"])));
        // Never from an empty list or a blank name.
        assert!(!names_app(&nt(&[]), &linux(&["anything"])));
        assert!(!names_app(&nt(&["  "]), &linux(&[""])));
        // Folders in an image path are not the app's name.
        assert!(!names_app(
            &nt(&["Program Files"]),
            &win_app(r"C:\Program Files\x\tool.exe")
        ));
    }

    /// spec/app-name-vectors.json: the Windows stems, as winlist.rs checks.
    #[test]
    fn exe_stems_follow_the_shared_vectors() {
        let mut dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let text = loop {
            let p = dir.join("spec/app-name-vectors.json");
            if p.is_file() {
                break std::fs::read_to_string(p).unwrap();
            }
            assert!(dir.pop(), "spec/app-name-vectors.json not found");
        };
        let v: serde_json::Value = serde_json::from_str(&text).unwrap();
        for app in v["windows"]["apps"].as_array().unwrap() {
            let image = app["image"].as_str().unwrap();
            assert_eq!(exe_stem(image), app["stem"].as_str().unwrap());
            for n in app["names"].as_array().unwrap() {
                let n = n.as_str().unwrap();
                assert!(exe_matches(image, n), "{n}");
                assert!(names_app(&nt(&[n]), &win_app(image)), "the entry {n:?} lists {image}");
            }
            for n in app["not"].as_array().unwrap() {
                assert!(!exe_matches(image, n.as_str().unwrap()));
            }
        }
        for app in v["linux"]["apps"].as_array().unwrap() {
            let names: Vec<&str> = app["names"]
                .as_array()
                .unwrap()
                .iter()
                .map(|n| n.as_str().unwrap())
                .collect();
            for q in app["names_it"].as_array().unwrap() {
                let q = q.as_str().unwrap();
                assert!(names_app(&nt(&[q]), &linux(&names)), "{q:?} lists {names:?}");
            }
        }
    }

    // ------------------------------------------------------------ black-out

    #[test]
    fn nothing_is_blacked_out_without_a_list_or_a_listed_window() {
        let stack = [window(1, linux(&["gedit"]), [0.0, 0.0, 500.0, 500.0])];
        assert!(blackout(&stack, &nt(&[]), SCREEN).is_empty());
        assert!(blackout(&stack, &nt(&["1Password"]), SCREEN).is_empty());
    }

    #[test]
    fn a_listed_window_on_top_is_blacked_out_whole() {
        let stack = [
            window(1, linux(&["1password"]), [100.0, 100.0, 400.0, 300.0]),
            window(2, linux(&["gedit"]), [0.0, 0.0, 1920.0, 1080.0]),
        ];
        assert_eq!(
            blackout(&stack, &nt(&["1Password"]), SCREEN),
            vec![[100.0, 100.0, 400.0, 300.0]]
        );
    }

    #[test]
    fn opaque_windows_above_a_listed_one_stay_visible() {
        // A listed app maximized behind an editor: only what shows of it.
        let stack = [
            window(1, linux(&["gedit"]), [100.0, 100.0, 800.0, 600.0]),
            window(2, linux(&["1password"]), SCREEN),
        ];
        let black = blackout(&stack, &nt(&["1Password"]), SCREEN);
        // The editor hides it except for a border of OCCLUDER_INSET_PT.
        let inner = [108.0, 108.0, 784.0, 584.0];
        assert!(
            (area(&black) - (1920.0 * 1080.0 - 784.0 * 584.0)).abs() < 1e-6,
            "{black:?}"
        );
        for r in &black {
            assert!(intersect(*r, inner).is_none(), "{r:?} covers the editor");
        }
        assert!(
            covered(&[[100.0, 100.0, 800.0, 8.0], [100.0, 100.0, 8.0, 600.0]], &black),
            "its border"
        );
        assert!(covered(
            &[[0.0, 0.0, 100.0, 1080.0], [900.0, 0.0, 1020.0, 1080.0]],
            &black
        ));
        // Fully covered: nothing of it shows.
        let stack = [
            window(1, linux(&["gedit"]), SCREEN),
            window(2, linux(&["1password"]), [10.0, 10.0, 50.0, 50.0]),
        ];
        assert!(blackout(&stack, &nt(&["1Password"]), SCREEN).is_empty());
    }

    #[test]
    fn translucent_hidden_and_minimized_windows_above_hide_nothing() {
        let listed_rect = [200.0, 200.0, 400.0, 400.0];
        let over = [0.0, 0.0, 1000.0, 1000.0];
        for (what, change) in [
            (
                "translucent",
                (|w: &mut AppWindow| w.opaque = false) as fn(&mut AppWindow),
            ),
            ("minimized", |w: &mut AppWindow| w.visible = false),
        ] {
            let mut top = window(1, linux(&["terminal"]), over);
            change(&mut top);
            let stack = [top, window(2, linux(&["1password"]), listed_rect)];
            assert_eq!(
                blackout(&stack, &nt(&["1Password"]), SCREEN),
                vec![listed_rect],
                "{what}"
            );
        }
    }

    #[test]
    fn a_minimized_listed_window_is_not_blacked_out() {
        let mut listed = window(1, linux(&["1password"]), [-32000.0, -32000.0, 160.0, 28.0]);
        listed.visible = false;
        let mut restored = window(2, linux(&["1password"]), [10.0, 10.0, 300.0, 200.0]);
        restored.visible = false;
        assert!(blackout(&[listed, restored], &nt(&["1Password"]), SCREEN).is_empty());
    }

    #[test]
    fn listed_windows_above_each_other_are_both_blacked_out() {
        let stack = [
            window(1, linux(&["1password"]), [0.0, 0.0, 200.0, 200.0]),
            window(2, linux(&["keepassxc"]), [100.0, 100.0, 200.0, 200.0]),
        ];
        let black = blackout(&stack, &nt(&["1Password", "KeePassXC"]), SCREEN);
        assert!(covered(
            &[[0.0, 0.0, 200.0, 200.0], [100.0, 100.0, 200.0, 200.0]],
            &black
        ));
    }

    #[test]
    fn partly_off_screen_windows_are_clipped_to_the_frame() {
        let stack = [window(1, linux(&["1password"]), [-100.0, 1000.0, 400.0, 300.0])];
        let black = blackout(&stack, &nt(&["1Password"]), SCREEN);
        assert_eq!(black, vec![[0.0, 1000.0, 300.0, 80.0]]);
        // Entirely off this display: nothing in its frame.
        let stack = [window(1, linux(&["1password"]), [2000.0, 0.0, 400.0, 300.0])];
        assert!(blackout(&stack, &nt(&["1Password"]), SCREEN).is_empty());
        // Degenerate geometry never panics and hides nothing it cannot place.
        let stack = [
            window(1, linux(&["1password"]), [f64::NAN, 0.0, 10.0, 10.0]),
            window(2, linux(&["1password"]), [0.0, 0.0, 0.0, 10.0]),
        ];
        assert!(blackout(&stack, &nt(&["1Password"]), SCREEN).is_empty());
    }

    #[test]
    fn a_window_across_two_displays_is_blacked_out_in_each_frame() {
        // Display 2 sits left of and above the primary (negative origin).
        let primary = [0.0, 0.0, 1920.0, 1080.0];
        let left = [-2560.0, -360.0, 2560.0, 1440.0];
        let stack = [window(1, linux(&["1password"]), [-300.0, 100.0, 600.0, 400.0])];
        let list = nt(&["1Password"]);
        assert_eq!(blackout(&stack, &list, primary), vec![[0.0, 100.0, 300.0, 400.0]]);
        assert_eq!(blackout(&stack, &list, left), vec![[-300.0, 100.0, 300.0, 400.0]]);
        // In the left display's frame (2560 points at 1280 pixels: scaled down).
        let m = Mapping {
            region: left,
            frame: [1280, 720],
        };
        assert_eq!(
            frame_rects(&blackout(&stack, &list, left), &m),
            vec![[1129, 229, 151, 202]]
        );
    }

    #[test]
    fn frame_rects_follow_dpi_scaling_and_round_outward() {
        // A HiDPI display: 1440x900 points shown at 2880x1800 pixels.
        let m = Mapping {
            region: [0.0, 0.0, 1440.0, 900.0],
            frame: [2880, 1800],
        };
        assert_eq!(frame_rects(&[[10.0, 20.0, 100.0, 50.0]], &m), vec![[19, 39, 202, 102]]);
        // A fractional window edge at 150 % (Windows: points are pixels,
        // the frame scaled down to 1920 wide from a 2880 wide monitor).
        let m = Mapping {
            region: [0.0, 0.0, 2880.0, 1620.0],
            frame: [1920, 1080],
        };
        let [x, y, w, h] = frame_rects(&[[301.0, 299.0, 100.0, 100.0]], &m)[0];
        assert!(x as f64 <= 301.0 / 1.5 && (x + w) as f64 >= 401.0 / 1.5, "{x} {w}");
        assert!(y as f64 <= 299.0 / 1.5 && (y + h) as f64 >= 399.0 / 1.5, "{y} {h}");
        // Clipped to the frame, never past it.
        let m = Mapping {
            region: [0.0, 0.0, 100.0, 100.0],
            frame: [100, 100],
        };
        assert_eq!(frame_rects(&[[-10.0, 90.0, 50.0, 50.0]], &m), vec![[0, 89, 41, 11]]);
        assert!(frame_rects(&[[200.0, 0.0, 10.0, 10.0]], &m).is_empty());
        assert!(
            frame_rects(
                &[[0.0, 0.0, 10.0, 10.0]],
                &Mapping {
                    region: m.region,
                    frame: [0, 0]
                }
            )
            .is_empty()
        );
    }

    #[test]
    fn paint_black_covers_the_rects_in_both_layouts() {
        let (w, h) = (6u32, 4u32);
        let mut rgb = vec![200u8; (w * h * 3) as usize];
        paint_black(
            &mut rgb,
            w,
            h,
            w as usize * 3,
            PixelLayout::Rgb24,
            &[[1, 1, 2, 2], [5, 3, 9, 9]],
        );
        let px = |d: &[u8], x: usize, y: usize| d[(y * w as usize + x) * 3..][..3].to_vec();
        assert_eq!(px(&rgb, 1, 1), [0, 0, 0]);
        assert_eq!(px(&rgb, 2, 2), [0, 0, 0]);
        assert_eq!(px(&rgb, 3, 2), [200, 200, 200]);
        assert_eq!(px(&rgb, 0, 0), [200, 200, 200]);
        assert_eq!(px(&rgb, 5, 3), [0, 0, 0], "clipped to the image");
        // BGRA with a padded stride: alpha stays opaque, padding untouched.
        let stride = w as usize * 4 + 8;
        let mut bgra = vec![77u8; stride * h as usize];
        paint_black(&mut bgra, w, h, stride, PixelLayout::Bgra32, &[[0, 0, 6, 1]]);
        assert_eq!(&bgra[..24], [0, 0, 0, 255].repeat(6).as_slice());
        assert_eq!(&bgra[24..32], [77; 8]);
        assert_eq!(&bgra[stride..stride + 4], [77; 4]);
        // A short buffer is painted as far as it goes, never out of bounds.
        let mut short = vec![1u8; 10];
        paint_black(&mut short, w, h, w as usize * 3, PixelLayout::Rgb24, &[[0, 0, 6, 4]]);
        assert_eq!(short[..9], [0; 9]);
    }

    #[test]
    fn black_out_frame_leaves_no_listed_pixel() {
        // A 1000x500 point display at 500x250 pixels; the listed window's
        // pixels are 255, everything else 9.
        let region = [0.0, 0.0, 1000.0, 500.0];
        let frame = [500u32, 250u32];
        let listed = [333.0, 101.0, 201.0, 99.0];
        let mut rgb = vec![9u8; 500 * 250 * 3];
        for y in 0..250usize {
            for x in 0..500usize {
                let (gx, gy) = (x as f64 * 2.0, y as f64 * 2.0);
                let overlaps = gx + 2.0 > listed[0]
                    && gx < listed[0] + listed[2]
                    && gy + 2.0 > listed[1]
                    && gy < listed[1] + listed[3];
                if overlaps {
                    rgb[(y * 500 + x) * 3..][..3].fill(255);
                }
            }
        }
        black_out_frame(&mut rgb, frame, 1500, PixelLayout::Rgb24, region, &[listed]);
        assert!(!rgb.contains(&255), "a listed pixel left the machine");
        assert!(rgb.contains(&9));
    }

    // ------------------------------------------------------------ ownership

    #[test]
    fn a_listed_apps_dialogs_and_owned_windows_are_listed() {
        let mut dialog = window(2, linux(&["zenity"]), [300.0, 300.0, 200.0, 100.0]);
        dialog.owner = Some(1);
        let mut nested = window(3, AppNames::default(), [320.0, 320.0, 50.0, 50.0]);
        nested.owner = Some(2);
        let stack = [
            nested,
            dialog,
            window(1, linux(&["1password"]), [0.0, 0.0, 800.0, 600.0]),
        ];
        assert_eq!(listed(&stack, &nt(&["1Password"])), vec![true, true, true]);
        // An owner chain that loops never hangs and fails closed (listed).
        let mut a = window(5, linux(&["a"]), SCREEN);
        a.owner = Some(6);
        let mut b = window(6, linux(&["b"]), SCREEN);
        b.owner = Some(5);
        assert_eq!(listed(&[a, b], &nt(&["1Password"])), vec![true, true]);
        let mut chain: Vec<AppWindow> = (0..40)
            .map(|i| {
                let mut w = window(100 + i, linux(&["x"]), SCREEN);
                w.owner = Some(101 + i);
                w
            })
            .collect();
        chain.push(window(140, linux(&["1password"]), SCREEN));
        assert!(listed(&chain, &nt(&["1Password"]))[0], "too deep to follow: listed");
        // An owner that is not in the stack: the window stands alone.
        let mut orphan = window(7, linux(&["gedit"]), SCREEN);
        orphan.owner = Some(999);
        assert_eq!(listed(&[orphan], &nt(&["1Password"])), vec![false]);
    }

    #[test]
    fn a_store_frame_showing_a_listed_app_is_listed() {
        // The frame belongs to ApplicationFrameHost.exe; the app drawn in it
        // is a second app of the window (winlist.rs).
        let frame = AppWindow {
            apps: vec![
                win_app(r"C:\Windows\System32\ApplicationFrameHost.exe"),
                win_app(r"C:\Program Files\WindowsApps\Bank_1.0\Bank.exe"),
            ],
            ..window(1, AppNames::default(), [0.0, 0.0, 600.0, 400.0])
        };
        let other = AppWindow {
            apps: vec![
                win_app(r"C:\Windows\System32\ApplicationFrameHost.exe"),
                win_app(r"C:\Program Files\WindowsApps\Calc\CalculatorApp.exe"),
            ],
            ..window(2, AppNames::default(), [700.0, 0.0, 300.0, 400.0])
        };
        let stack = [frame, other];
        let list = nt(&["Bank"]);
        assert_eq!(listed(&stack, &list), vec![true, false]);
        assert_eq!(blackout(&stack, &list, SCREEN), vec![[0.0, 0.0, 600.0, 400.0]]);
        assert!(refuses(&click(10.0, 10.0), &list, &stack, None, KeyTarget::Focus(None)));
        assert!(!refuses(
            &click(710.0, 10.0),
            &list,
            &stack,
            None,
            KeyTarget::Focus(None)
        ));
    }

    // ------------------------------------------------------------ hit test

    #[test]
    fn clicks_on_a_listed_window_are_refused_and_elsewhere_allowed() {
        let stack = [
            window(1, linux(&["gedit"]), [500.0, 0.0, 500.0, 500.0]),
            window(2, linux(&["1password"]), [0.0, 0.0, 800.0, 600.0]),
        ];
        let list = nt(&["1Password"]);
        let focus = KeyTarget::Focus(None);
        assert!(refuses(&click(100.0, 100.0), &list, &stack, None, focus));
        assert!(
            !refuses(&click(600.0, 100.0), &list, &stack, None, focus),
            "gedit is on top there"
        );
        assert!(
            !refuses(&click(1000.0, 900.0), &list, &stack, None, focus),
            "the desktop"
        );
        // The right and bottom edges are outside a window.
        assert!(!refuses(&click(100.0, 600.0), &list, &stack, None, focus));
        assert!(refuses(&click(100.0, 599.5), &list, &stack, None, focus));
        // A plain move only hovers.
        let hover = [PlannedEvent::MouseMove { x: 100.0, y: 100.0 }];
        assert!(!refuses(&hover, &list, &stack, None, focus));
        // Without a list nothing is refused.
        assert!(!refuses(&click(100.0, 100.0), &nt(&[]), &stack, None, focus));
    }

    #[test]
    fn the_border_of_a_window_above_a_listed_one_counts_as_the_listed_one() {
        // Rounded corners and edges of gedit may show 1Password beneath:
        // blacked out, so a click there is refused too.
        let stack = [
            window(1, linux(&["gedit"]), [100.0, 100.0, 400.0, 300.0]),
            window(2, linux(&["1password"]), [0.0, 0.0, 800.0, 600.0]),
        ];
        let list = nt(&["1Password"]);
        let focus = KeyTarget::Focus(None);
        assert!(refuses(&click(101.0, 101.0), &list, &stack, None, focus), "a corner");
        assert!(
            refuses(&click(300.0, 395.0), &list, &stack, None, focus),
            "the bottom edge"
        );
        assert!(!refuses(&click(300.0, 250.0), &list, &stack, None, focus), "inside");
        let black = blackout(&stack, &list, SCREEN);
        assert!(covered(&[[100.0, 100.0, 8.0, 8.0], [492.0, 392.0, 8.0, 8.0]], &black));
        assert!(!covered(&[[108.0, 108.0, 1.0, 1.0]], &black));
        // A window smaller than the border hides nothing.
        let stack = [
            window(1, linux(&["gedit"]), [100.0, 100.0, 16.0, 300.0]),
            window(2, linux(&["1password"]), [0.0, 0.0, 800.0, 600.0]),
        ];
        assert_eq!(blackout(&stack, &list, SCREEN), vec![[0.0, 0.0, 800.0, 600.0]]);
    }

    #[test]
    fn a_drag_that_ends_on_a_listed_window_is_refused() {
        let stack = [window(2, linux(&["1password"]), [0.0, 0.0, 400.0, 400.0])];
        let drag = [
            PlannedEvent::MouseMove { x: 900.0, y: 900.0 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseMove { x: 100.0, y: 100.0 },
            PlannedEvent::MouseUp { button: Button::Left },
        ];
        assert!(refuses(
            &drag,
            &nt(&["1Password"]),
            &stack,
            None,
            KeyTarget::Focus(None)
        ));
    }

    #[test]
    fn a_pointer_event_without_a_point_acts_where_the_pointer_is() {
        let stack = [window(2, linux(&["1password"]), [0.0, 0.0, 400.0, 400.0])];
        let list = nt(&["1Password"]);
        let up = [PlannedEvent::MouseUp { button: Button::Left }];
        let wheel = [PlannedEvent::Scroll { dx: 0, dy: 120 }];
        let focus = KeyTarget::Focus(None);
        assert!(refuses(&up, &list, &stack, Some((10.0, 10.0)), focus));
        assert!(!refuses(&up, &list, &stack, Some((900.0, 10.0)), focus));
        assert!(refuses(&wheel, &list, &stack, Some((10.0, 10.0)), focus));
        assert!(
            refuses(&up, &list, &stack, None, focus),
            "unknown: it could land anywhere"
        );
        assert!(refuses(&click(f64::NAN, 1.0), &list, &stack, None, focus));
    }

    #[test]
    fn a_translucent_window_above_does_not_make_a_listed_one_clickable() {
        // A terminal with a transparent background over the listed app: the
        // frame shows black there, and a click is refused.
        let mut glass = window(1, linux(&["terminal"]), [0.0, 0.0, 600.0, 600.0]);
        glass.opaque = false;
        let stack = [glass, window(2, linux(&["1password"]), [0.0, 0.0, 400.0, 400.0])];
        let list = nt(&["1Password"]);
        assert!(refuses(
            &click(100.0, 100.0),
            &list,
            &stack,
            None,
            KeyTarget::Focus(None)
        ));
        assert!(!refuses(
            &click(500.0, 500.0),
            &list,
            &stack,
            None,
            KeyTarget::Focus(None)
        ));
    }

    #[test]
    fn a_click_through_overlay_does_not_shield_a_listed_window() {
        let mut overlay = window(1, linux(&["skydive-overlay"]), SCREEN);
        overlay.click_through = true;
        let stack = [overlay, window(2, linux(&["1password"]), [0.0, 0.0, 400.0, 400.0])];
        let list = nt(&["1Password"]);
        assert_eq!(window_at(&stack, 100.0, 100.0), Some(1));
        assert!(refuses(
            &click(100.0, 100.0),
            &list,
            &stack,
            None,
            KeyTarget::Focus(None)
        ));
        // The overlay still hides what is under it in the frame (but for
        // its border).
        let black = blackout(&stack, &list, SCREEN);
        assert!(
            (area(&black) - (400.0 * 400.0 - 392.0 * 392.0)).abs() < 1e-6,
            "{black:?}"
        );
    }

    #[test]
    fn minimized_and_off_screen_listed_windows_take_no_clicks() {
        let mut minimized = window(2, linux(&["1password"]), [0.0, 0.0, 400.0, 400.0]);
        minimized.visible = false;
        let stack = [minimized, window(3, linux(&["gedit"]), SCREEN)];
        assert!(!refuses(
            &click(100.0, 100.0),
            &nt(&["1Password"]),
            &stack,
            None,
            KeyTarget::Focus(None)
        ));
        // Partly off screen: the part on another display still counts.
        let stack = [window(2, linux(&["1password"]), [-300.0, 0.0, 400.0, 400.0])];
        assert!(refuses(
            &click(-200.0, 10.0),
            &nt(&["1Password"]),
            &stack,
            None,
            KeyTarget::Focus(None)
        ));
        assert!(refuses(
            &click(50.0, 10.0),
            &nt(&["1Password"]),
            &stack,
            None,
            KeyTarget::Focus(None)
        ));
    }

    #[test]
    fn keys_follow_the_focused_window() {
        let mut dialog = window(3, linux(&["portal"]), [10.0, 10.0, 50.0, 50.0]);
        dialog.owner = Some(2);
        let stack = [
            dialog,
            window(1, linux(&["gedit"]), [500.0, 0.0, 500.0, 500.0]),
            window(2, linux(&["1password"]), [0.0, 0.0, 400.0, 400.0]),
        ];
        let list = nt(&["1Password"]);
        let typing = [PlannedEvent::Unicode { text: "hunter2".into() }];
        let enter = [
            PlannedEvent::KeyDown { key: "return".into() },
            PlannedEvent::KeyUp { key: "return".into() },
        ];
        for keys in [&typing[..], &enter[..]] {
            assert!(refuses(keys, &list, &stack, None, KeyTarget::Focus(Some(2))));
            assert!(
                refuses(keys, &list, &stack, None, KeyTarget::Focus(Some(3))),
                "its dialog"
            );
            assert!(!refuses(keys, &list, &stack, None, KeyTarget::Focus(Some(1))));
            assert!(
                !refuses(keys, &list, &stack, None, KeyTarget::Focus(None)),
                "no window has focus"
            );
            assert!(refuses(keys, &list, &stack, None, KeyTarget::Unknown));
            assert!(
                refuses(keys, &list, &stack, None, KeyTarget::Focus(Some(77))),
                "not in the stack"
            );
        }
        // A release always runs, so a held key can be let go.
        let release = [PlannedEvent::KeyUp { key: "shift".into() }];
        assert!(!refuses(&release, &list, &stack, None, KeyTarget::Focus(Some(2))));
    }

    #[test]
    fn a_listed_target_refuses_everything_in_background() {
        let stack = [window(2, linux(&["1password"]), [0.0, 0.0, 400.0, 400.0])];
        let list = nt(&["1Password"]);
        assert!(target_listed(&stack, &list, 20, &[]), "by its window");
        assert!(target_listed(&[], &list, 20, &[linux(&["1password"])]), "by its name");
        assert!(!target_listed(&stack, &list, 30, &[linux(&["gedit"])]));
        assert!(!target_listed(&stack, &nt(&[]), 20, &[]));
    }
}
