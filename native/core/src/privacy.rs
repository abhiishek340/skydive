//! What a client may capture and read.
//!
//! Two capture scopes. Full screen is the default: the display the user picked.
//! Private mode binds the session to one app instance (pid plus process start
//! time) and fails closed: frames hold only that process's windows, a frame
//! from anything else or after the process is gone stops capture for good, and
//! no window means no frame (never a fallback to the full display).
//!
//! Accessibility reads are always limited to the bound target: element tables
//! never hold another process's elements, and secure (password) fields and
//! everything under them are never listed. The OS crates normalize roles
//! (UI Automation control types, AT-SPI roles) before calling in here.

use crate::protocol::{AxElement, DisplayInfo};

/// One app instance. A pid alone can be reused; the start time pins it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct TargetBinding {
    pub pid: u32,
    /// OS process start time (Windows: creation FILETIME, Linux: /proc start ticks).
    pub start_time: u64,
}

#[derive(Debug, Clone, PartialEq)]
pub enum CaptureScope {
    FullScreen {
        display: u32,
    },
    Private {
        display: u32,
        binding: TargetBinding,
        name: String,
    },
}

impl CaptureScope {
    pub fn binding(&self) -> Option<TargetBinding> {
        match self {
            CaptureScope::Private { binding, .. } => Some(*binding),
            CaptureScope::FullScreen { .. } => None,
        }
    }
    pub fn display(&self) -> u32 {
        match self {
            CaptureScope::FullScreen { display } | CaptureScope::Private { display, .. } => *display,
        }
    }
}

/// A top-level window as the OS lists it, rect in global points.
#[derive(Debug, Clone, PartialEq)]
pub struct WindowInfo {
    pub owner: TargetBinding,
    pub rect: [f64; 4],
    pub on_screen: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct CapturePlan {
    /// Area captured, `[x, y, w, h]` in global points.
    pub region: [f64; 4],
    /// Private mode: everything outside these rects (global points) is blacked out.
    pub keep: Option<Vec<[f64; 4]>>,
    /// Private mode: number of the target's windows in the frame.
    pub windows: Option<u32>,
    /// Never-touch apps' windows (global points), painted black in the frame
    /// before anything is sampled or encoded (crate::never_touch). Empty
    /// without a never-touch list. `plan_capture` leaves it empty; the
    /// session fills it in.
    pub black: Vec<[f64; 4]>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Refusal {
    /// Private mode and the target has no on-screen window: capture nothing.
    NoTargetWindow,
}

pub const CROP_PADDING_PT: f64 = 8.0;

fn intersect(a: [f64; 4], b: [f64; 4]) -> Option<[f64; 4]> {
    let x1 = a[0].max(b[0]);
    let y1 = a[1].max(b[1]);
    let x2 = (a[0] + a[2]).min(b[0] + b[2]);
    let y2 = (a[1] + a[3]).min(b[1] + b[3]);
    (x2 > x1 && y2 > y1).then_some([x1, y1, x2 - x1, y2 - y1])
}

/// Windows lists windows topmost first. For the first visible window of
/// this app instance, pick the display showing the largest part of it.
/// On equal areas keep the earlier display (primary first).
pub(crate) fn private_display(binding: TargetBinding, displays: &[DisplayInfo], windows: &[WindowInfo]) -> Option<u32> {
    for window in windows.iter().filter(|w| w.owner == binding && w.on_screen) {
        let mut best = None;
        let mut area = 0.0;
        for d in displays {
            let [x, y] = d.origin;
            if let Some([_, _, w, h]) = intersect(window.rect, [x, y, d.width_pt, d.height_pt])
                && w * h > area
            {
                area = w * h;
                best = Some(d.id);
            }
        }
        if best.is_some() {
            return best;
        }
    }
    None
}

/// Decide what one frame may show.
pub fn plan_capture(
    scope: &CaptureScope,
    display_bounds: [f64; 4],
    windows: &[WindowInfo],
) -> Result<CapturePlan, Refusal> {
    let binding = match scope {
        CaptureScope::FullScreen { .. } => {
            return Ok(CapturePlan {
                region: display_bounds,
                keep: None,
                windows: None,
                black: Vec::new(),
            });
        }
        CaptureScope::Private { binding, .. } => *binding,
    };
    let mine: Vec<[f64; 4]> = windows
        .iter()
        .filter(|w| w.owner == binding && w.on_screen && w.rect[2] > 0.0 && w.rect[3] > 0.0)
        .filter_map(|w| intersect(w.rect, display_bounds))
        .collect();
    if mine.is_empty() {
        return Err(Refusal::NoTargetWindow);
    }
    let (mut x1, mut y1, mut x2, mut y2) = (f64::MAX, f64::MAX, f64::MIN, f64::MIN);
    for r in &mine {
        x1 = x1.min(r[0]);
        y1 = y1.min(r[1]);
        x2 = x2.max(r[0] + r[2]);
        y2 = y2.max(r[1] + r[3]);
    }
    let p = CROP_PADDING_PT;
    let region = intersect([x1 - p, y1 - p, x2 - x1 + 2.0 * p, y2 - y1 + 2.0 * p], display_bounds)
        .ok_or(Refusal::NoTargetWindow)?;
    Ok(CapturePlan {
        region,
        windows: Some(mine.len() as u32),
        keep: Some(mine),
        black: Vec::new(),
    })
}

/// Answers whether a pid is still the same process.
pub trait ProcessProbe {
    fn start_time(&self, pid: u32) -> Option<u64>;
}

/// Checks every frame before it is sent. In Private mode the first frame from
/// another process, or any frame after the target exited or its pid was
/// reused, latches the guard: capture stops for the rest of the session.
#[derive(Debug, Clone)]
pub struct FrameGuard {
    binding: Option<TargetBinding>,
    tripped: Option<String>,
}

impl FrameGuard {
    pub fn new(scope: &CaptureScope) -> Self {
        FrameGuard {
            binding: scope.binding(),
            tripped: None,
        }
    }
    pub fn tripped(&self) -> Option<&str> {
        self.tripped.as_deref()
    }
    /// `owner` is the process the capture backend says the frame came from.
    pub fn allow(&mut self, owner: Option<TargetBinding>, probe: &dyn ProcessProbe) -> bool {
        if self.tripped.is_some() {
            return false;
        }
        let Some(binding) = self.binding else { return true };
        let why = if owner != Some(binding) {
            Some("frame not from the bound target")
        } else if probe.start_time(binding.pid) != Some(binding.start_time) {
            Some("target exited or its pid was reused")
        } else {
            None
        };
        if let Some(why) = why {
            self.tripped = Some(why.to_string());
            return false;
        }
        true
    }
}

/// One accessibility node as an OS backend reads it, rect in frame pixels.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct AxNode {
    /// Normalized role: button, field, link, tab, menuitem, cell, row, checkbox,
    /// radio, combobox, slider, text, image, group, window, ...
    pub role: String,
    pub title: Option<String>,
    pub label: Option<String>,
    pub placeholder: Option<String>,
    pub id: Option<String>,
    pub value: Option<String>,
    pub enabled: bool,
    /// Password or other protected text: never listed, nor anything under it.
    pub secure: bool,
    pub owner: Option<TargetBinding>,
    pub rect: [i64; 4],
    pub children: Vec<AxNode>,
}

pub const MAX_ELEMENTS: usize = 150;
const CONTROLS: [&str; 13] = [
    "button", "field", "link", "tab", "menuitem", "cell", "row", "checkbox", "radio", "combobox", "slider", "document",
    "terminal",
];
const CONTENT: [&str; 2] = ["text", "image"];

/// Build the numbered element table of the bound target: enabled controls,
/// then disabled ones, then text and images, each in reading order; at most
/// 150 (`truncated` when more). Nodes of other processes, secure fields and
/// their subtrees, and nodes whose centre is outside the frame are dropped.
pub fn element_table(roots: &[AxNode], binding: TargetBinding, frame: [u32; 2]) -> (Vec<AxElement>, bool) {
    let mut found: Vec<(u8, &AxNode)> = Vec::new();
    fn walk<'a>(n: &'a AxNode, binding: TargetBinding, frame: [u32; 2], out: &mut Vec<(u8, &'a AxNode)>) {
        if n.secure || n.owner != Some(binding) {
            return; // the whole subtree
        }
        let (cx, cy) = (n.rect[0] + n.rect[2] / 2, n.rect[1] + n.rect[3] / 2);
        let inside = cx >= 0 && cy >= 0 && cx < frame[0] as i64 && cy < frame[1] as i64;
        let group = if CONTROLS.contains(&n.role.as_str()) {
            Some(if n.enabled { 0 } else { 1 })
        } else if CONTENT.contains(&n.role.as_str()) {
            Some(2)
        } else {
            None
        };
        if let (Some(g), true) = (group, inside) {
            out.push((g, n));
        }
        for c in &n.children {
            walk(c, binding, frame, out);
        }
    }
    for r in roots {
        walk(r, binding, frame, &mut found);
    }
    found.sort_by_key(|(g, n)| (*g, n.rect[1], n.rect[0]));
    let truncated = found.len() > MAX_ELEMENTS;
    let table = found
        .into_iter()
        .take(MAX_ELEMENTS)
        .enumerate()
        .map(|(i, (_, n))| AxElement {
            n: Some(i as u32 + 1),
            role: n.role.clone(),
            title: n.title.clone(),
            label: n.label.clone(),
            placeholder: n.placeholder.clone(),
            id: n.id.clone(),
            value: n.value.clone(),
            enabled: (!n.enabled).then_some(false),
            x: n.rect[0],
            y: n.rect[1],
            w: n.rect[2],
            h: n.rect[3],
        })
        .collect();
    (table, truncated)
}

/// `client.state.frontmost_app`. With a target (Private mode): the target's
/// name when the app in front is that instance, else None, so another app's
/// name never leaves the client. On the whole screen, which shows every app
/// anyway: the name of the app in front, as the macOS client reports it.
pub fn frontmost_for_wire(front: Option<&crate::backend::FrontApp>, scope: &CaptureScope) -> Option<String> {
    match scope {
        CaptureScope::Private { binding, name, .. } if front.and_then(|f| f.binding) == Some(*binding) => {
            Some(name.clone())
        }
        CaptureScope::Private { .. } => None,
        CaptureScope::FullScreen { .. } => front
            .map(|f| f.name.trim())
            .filter(|n| !n.is_empty())
            .map(str::to_string),
    }
}

/// The most characters of a window title sent (`client.state.window_title`);
/// the brain keeps no more.
pub const TITLE_LIMIT: usize = 200;

/// Bidirectional controls: they can make a title read as something it is not.
fn bidi_control(c: char) -> bool {
    matches!(c, '\u{200E}' | '\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}')
}

/// A window title as it is sent: control characters and line or paragraph
/// separators become spaces, bidirectional controls go, runs of white space
/// become one space, at most [`TITLE_LIMIT`] characters. None when nothing
/// is left. The macOS client cleans titles the same way (`WindowTitle`).
pub fn clean_title(raw: &str) -> Option<String> {
    let mut out = String::new();
    let mut count = 0;
    let mut space = false;
    for c in raw.chars().filter(|c| !bidi_control(*c)) {
        if c.is_control() || c.is_whitespace() || matches!(c, '\u{2028}' | '\u{2029}') {
            space = !out.is_empty();
            continue;
        }
        if space {
            if count + 1 >= TITLE_LIMIT {
                break; // the cap falls on a space: the title ends with the word before it
            }
            out.push(' ');
            count += 1;
        }
        space = false;
        out.push(c);
        count += 1;
        if count >= TITLE_LIMIT {
            break;
        }
    }
    (!out.is_empty()).then_some(out)
}

/// `client.state.window_title` (P-14): the foreground window's title, only
/// when the app it belongs to may be named ([`frontmost_for_wire`]: in
/// Private mode only the target, so another app's title never leaves the
/// client) and is not on the never-touch list; cleaned ([`clean_title`]).
pub fn title_for_wire(
    front: Option<&crate::backend::FrontApp>,
    scope: &CaptureScope,
    never_touch: &crate::open::NeverTouch,
) -> Option<String> {
    let f = front?;
    frontmost_for_wire(Some(f), scope)?;
    if never_touch.matches(&f.name) || crate::never_touch::names_app(never_touch, &f.names) {
        return None;
    }
    clean_title(f.title.as_deref()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP: TargetBinding = TargetBinding {
        pid: 42,
        start_time: 1000,
    };
    const OTHER: TargetBinding = TargetBinding { pid: 7, start_time: 5 };
    const REUSED: TargetBinding = TargetBinding {
        pid: 42,
        start_time: 2000,
    };

    fn private() -> CaptureScope {
        CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        }
    }

    struct Probe(Option<u64>);
    impl ProcessProbe for Probe {
        fn start_time(&self, _pid: u32) -> Option<u64> {
            self.0
        }
    }

    #[test]
    fn full_screen_is_the_default_scope_and_captures_the_display() {
        let plan = plan_capture(
            &CaptureScope::FullScreen { display: 1 },
            [0.0, 0.0, 1920.0, 1080.0],
            &[],
        )
        .unwrap();
        assert_eq!(
            plan,
            CapturePlan {
                region: [0.0, 0.0, 1920.0, 1080.0],
                keep: None,
                windows: None,
                black: Vec::new(),
            }
        );
    }

    #[test]
    fn private_display_follows_the_top_window_of_the_bound_instance() {
        let display = |id, origin| DisplayInfo {
            id,
            origin,
            width_pt: 1280.0,
            height_pt: 800.0,
            scale: 1.0,
        };
        let displays = [display(1, [0.0, 0.0]), display(7, [-1280.0, -200.0])];
        let win = |owner, rect, on_screen| WindowInfo { owner, rect, on_screen };
        let primary = [50.0, 50.0, 800.0, 500.0];
        let windows = [
            win(OTHER, primary, true),
            win(REUSED, primary, true),
            win(APP, primary, false),
            win(APP, [10.0, -150.0, 100.0, 50.0], true), // gap between displays
            win(APP, [-320.0, 50.0, 400.0, 200.0], true),
            win(APP, primary, true),
        ];
        assert_eq!(private_display(APP, &displays, &windows), Some(7));
        assert_eq!(private_display(APP, &displays, &windows[..4]), None);
        let tie = win(APP, [-100.0, 10.0, 200.0, 50.0], true);
        assert_eq!(private_display(APP, &displays, &[tie]), Some(1));
    }

    #[test]
    fn private_mode_crops_to_the_target_and_fails_closed() {
        let win = |owner, rect, on_screen| WindowInfo { owner, rect, on_screen };
        let windows = [
            win(APP, [100.0, 100.0, 400.0, 300.0], true),
            win(APP, [600.0, 120.0, 100.0, 100.0], true),
            win(OTHER, [0.0, 0.0, 1920.0, 1080.0], true),
            win(REUSED, [50.0, 50.0, 10.0, 10.0], true),
            win(APP, [900.0, 900.0, 50.0, 50.0], false),
        ];
        let plan = plan_capture(&private(), [0.0, 0.0, 1920.0, 1080.0], &windows).unwrap();
        assert_eq!(plan.region, [92.0, 92.0, 616.0, 316.0]);
        assert_eq!(plan.windows, Some(2));
        assert_eq!(plan.keep.unwrap().len(), 2);
        // Only other apps' windows, or the target minimized: nothing at all.
        assert_eq!(
            plan_capture(&private(), [0.0, 0.0, 1920.0, 1080.0], &windows[2..]),
            Err(Refusal::NoTargetWindow)
        );
    }

    #[test]
    fn frame_guard_latches_on_a_foreign_frame_or_pid_reuse() {
        let alive = Probe(Some(1000));
        let mut g = FrameGuard::new(&private());
        assert!(g.allow(Some(APP), &alive));
        assert!(!g.allow(Some(OTHER), &alive));
        assert!(!g.allow(Some(APP), &alive), "stays stopped for good");
        let mut g = FrameGuard::new(&private());
        assert!(!g.allow(Some(APP), &Probe(Some(2000))), "pid reused");
        let mut g = FrameGuard::new(&private());
        assert!(!g.allow(None, &alive), "unknown owner");
        let mut g = FrameGuard::new(&CaptureScope::FullScreen { display: 1 });
        assert!(g.allow(None, &Probe(None)));
    }

    fn node(role: &str, title: &str, owner: TargetBinding, rect: [i64; 4]) -> AxNode {
        AxNode {
            role: role.into(),
            title: Some(title.into()),
            enabled: true,
            owner: Some(owner),
            rect,
            ..Default::default()
        }
    }

    #[test]
    fn element_table_holds_only_the_target_and_skips_secure_fields() {
        let mut login = node("group", "login", APP, [0, 0, 400, 300]);
        let mut password = node("field", "Password", APP, [10, 50, 200, 20]);
        password.secure = true;
        password.children.push(node("text", "inner", APP, [12, 52, 10, 10]));
        let mut disabled = node("button", "Later", APP, [10, 10, 50, 20]);
        disabled.enabled = false;
        login.children = vec![
            node("text", "Welcome", APP, [10, 0, 80, 10]),
            password,
            node("button", "Sign in", APP, [100, 100, 60, 20]),
            disabled,
            node("field", "User", APP, [10, 20, 200, 20]),
            node("button", "Other app", OTHER, [10, 200, 60, 20]),
            node("button", "Offscreen", APP, [5000, 5000, 10, 10]),
        ];
        let (table, truncated) = element_table(&[login], APP, [400, 300]);
        let names: Vec<_> = table
            .iter()
            .map(|e| (e.n.unwrap(), e.title.clone().unwrap(), e.enabled))
            .collect();
        assert_eq!(
            names,
            vec![
                (1, "User".to_string(), None),
                (2, "Sign in".to_string(), None),
                (3, "Later".to_string(), Some(false)),
                (4, "Welcome".to_string(), None),
            ]
        );
        assert!(!truncated);
        let many: Vec<AxNode> = (0..200).map(|i| node("button", "b", APP, [i, 0, 1, 1])).collect();
        let (table, truncated) = element_table(&many, APP, [400, 300]);
        assert_eq!((table.len(), truncated), (MAX_ELEMENTS, true));
    }

    #[test]
    fn other_apps_names_never_reach_the_wire() {
        use crate::backend::FrontApp;
        let front = |binding: Option<TargetBinding>, name: &str| FrontApp {
            binding,
            name: name.into(),
            ..Default::default()
        };
        let full = CaptureScope::FullScreen { display: 1 };
        // Private mode: only the target's own name, and only for that instance.
        assert_eq!(
            frontmost_for_wire(Some(&front(Some(APP), "fixtureapp")), &private()),
            Some("FixtureApp".into())
        );
        assert_eq!(
            frontmost_for_wire(Some(&front(Some(OTHER), "notepad")), &private()),
            None
        );
        assert_eq!(
            frontmost_for_wire(Some(&front(Some(REUSED), "FixtureApp")), &private()),
            None,
            "a reused pid is another app"
        );
        assert_eq!(frontmost_for_wire(Some(&front(None, "FixtureApp")), &private()), None);
        assert_eq!(frontmost_for_wire(None, &private()), None);
        // The whole screen: the app in front, by the name it was given.
        assert_eq!(
            frontmost_for_wire(Some(&front(Some(OTHER), "notepad")), &full),
            Some("notepad".into())
        );
        assert_eq!(
            frontmost_for_wire(Some(&front(None, "notepad")), &full),
            Some("notepad".into())
        );
        assert_eq!(frontmost_for_wire(Some(&front(None, "  ")), &full), None, "no name");
        assert_eq!(frontmost_for_wire(None, &full), None);
    }

    #[test]
    fn titles_are_cleaned_and_capped() {
        assert_eq!(TITLE_LIMIT, 200);
        assert_eq!(
            clean_title("  Anna\tLee\n- WhatsApp\u{7} ").as_deref(),
            Some("Anna Lee - WhatsApp")
        );
        assert_eq!(clean_title("Anna\u{202E}eeL\u{200F}").as_deref(), Some("AnnaeeL"));
        assert_eq!(clean_title("Anna\u{2028}Lee").as_deref(), Some("Anna Lee"));
        assert_eq!(clean_title(&"é".repeat(500)).unwrap().chars().count(), 200);
        let edge = format!("{} y", "x".repeat(199));
        assert_eq!(
            clean_title(&edge),
            Some("x".repeat(199)),
            "no trailing space at the cap"
        );
        for empty in ["", "   ", "\u{0}\u{1b}\n", "\u{202E}"] {
            assert_eq!(clean_title(empty), None, "{empty:?}");
        }
    }

    #[test]
    fn window_titles_reach_the_wire_only_for_apps_that_may_be_named() {
        use crate::backend::FrontApp;
        use crate::never_touch::AppNames;
        use crate::open::NeverTouch;
        let front = |binding: Option<TargetBinding>, name: &str, title: Option<&str>| FrontApp {
            binding,
            name: name.into(),
            title: title.map(str::to_string),
            ..Default::default()
        };
        let full = CaptureScope::FullScreen { display: 1 };
        let none = NeverTouch::default();
        let chat = front(Some(OTHER), "whatsapp", Some("Anna Lee - WhatsApp"));
        assert_eq!(
            title_for_wire(Some(&chat), &full, &none).as_deref(),
            Some("Anna Lee - WhatsApp")
        );
        assert_eq!(title_for_wire(Some(&front(None, "whatsapp", None)), &full, &none), None);
        assert_eq!(
            title_for_wire(Some(&front(None, " ", Some("x"))), &full, &none),
            None,
            "no name"
        );
        assert_eq!(title_for_wire(None, &full, &none), None);
        // Private mode: only the target's title, only for that instance.
        assert_eq!(title_for_wire(Some(&chat), &private(), &none), None);
        let target = front(Some(APP), "fixtureapp", Some("Chat with Anna"));
        assert_eq!(
            title_for_wire(Some(&target), &private(), &none).as_deref(),
            Some("Chat with Anna")
        );
        let reused = front(Some(REUSED), "fixtureapp", Some("Chat with Anna"));
        assert_eq!(title_for_wire(Some(&reused), &private(), &none), None);
        // Never a never-touch app's, by its name or any name it answers to.
        let list = NeverTouch::new(&["WhatsApp", "KeePass.exe"]);
        assert_eq!(title_for_wire(Some(&chat), &full, &list), None);
        let mut kp = front(None, "kp", Some("Vault"));
        assert!(title_for_wire(Some(&kp), &full, &list).is_some());
        kp.names = AppNames {
            names: vec!["kp".into()],
            image: Some(r"C:\Apps\KeePass.exe".into()),
        };
        assert_eq!(title_for_wire(Some(&kp), &full, &list), None);
    }
}
