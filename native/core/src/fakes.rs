//! Fake OS backends: a fixture frame, a scripted accessibility tree, an input
//! recorder. They run on any OS and never touch the real screen, pointer or
//! keyboard, so the whole client is testable on a Mac.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

use crate::backend::{
    Accessibility, AxAction, Backends, Capture, Encoder, FocusedField, Foreground, Frame, FrontApp, Image, Input,
    KeysTo, Opener, Overlay, PixelView, WindowList,
};
use crate::frame_gate::{self, PixelLayout};
use crate::never_touch::{self, AppWindow};
use crate::open::{AppEntry, Catalog, KnownFolder, OpenTarget, PathStyle};
use crate::overlay::{Cmd, Shape};
use crate::plan::{Held, PlannedEvent};
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode, Point};

/// 1280x800 JPEG: white, a blue button-sized block in the middle.
pub const FIXTURE_JPEG: &[u8] = include_bytes!("../fixtures/frame.jpg");
pub const FIXTURE_SIZE: [u32; 2] = [1280, 800];

/// RGB pixels like the fixture (white, a blue block in the middle), at
/// FIXTURE_SIZE: what the fake screen shows for the change gate.
pub fn fixture_pixels() -> Vec<u8> {
    let [w, h] = FIXTURE_SIZE.map(|v| v as usize);
    let mut rgb = vec![255u8; w * h * 3];
    for y in 370..430 {
        for x in 560..720 {
            rgb[(y * w + x) * 3..][..3].copy_from_slice(&[0x2f, 0x6f, 0xeb]);
        }
    }
    rgb
}

/// Where the fake's changing screen differs from one grab to the next.
pub const FAKE_CHANGE_RECT: [u32; 4] = [16, 16, 32, 32];

pub struct FakeCapture {
    pub display: DisplayInfo,
    /// Shared so a test can move the target's windows mid-session.
    pub windows: Rc<RefCell<Vec<WindowInfo>>>,
    /// The owner the next frames report (Private mode). None = full screen.
    pub owner: Option<TargetBinding>,
    pub grabs: Rc<RefCell<u32>>,
    /// The next this many grabs fail (a transient capture error).
    pub fail_grabs: Rc<RefCell<u32>>,
    /// RGB pixels (FIXTURE_SIZE) every grab shows from now on. None, the
    /// default: a changing screen, a square at FAKE_CHANGE_RECT flips between
    /// black and white on every grab, so every frame is a change.
    pub screen: Rc<RefCell<Option<Vec<u8>>>>,
    /// Frames encoded (the JPEG is always the fixture's).
    pub encodes: Rc<RefCell<u32>>,
    /// The next this many encodes fail.
    pub fail_encodes: Rc<RefCell<u32>>,
    /// Each grab's `plan.black` (never-touch rects, global points), which the
    /// fake paints black before sampling, as a real backend does.
    pub blacked: Rc<RefCell<Vec<Vec<[f64; 4]>>>>,
    /// The fixture picture the changing screen draws on.
    changing: Vec<u8>,
}

impl FakeCapture {
    pub fn new() -> Self {
        FakeCapture {
            display: DisplayInfo {
                id: 1,
                width_pt: 1280.0,
                height_pt: 800.0,
                scale: 1.0,
                origin: [0.0, 0.0],
            },
            windows: Rc::new(RefCell::new(Vec::new())),
            owner: None,
            grabs: Rc::new(RefCell::new(0)),
            fail_grabs: Rc::new(RefCell::new(0)),
            screen: Rc::new(RefCell::new(None)),
            encodes: Rc::new(RefCell::new(0)),
            fail_encodes: Rc::new(RefCell::new(0)),
            blacked: Rc::default(),
            changing: fixture_pixels(),
        }
    }
}

impl Default for FakeCapture {
    fn default() -> Self {
        Self::new()
    }
}

impl Capture for FakeCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        vec![self.display.clone()]
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        (display == self.display.id).then_some([
            self.display.origin[0],
            self.display.origin[1],
            self.display.width_pt,
            self.display.height_pt,
        ])
    }
    fn windows(&self) -> Vec<WindowInfo> {
        self.windows.borrow().clone()
    }
    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        *self.grabs.borrow_mut() += 1;
        let mut fail = self.fail_grabs.borrow_mut();
        if *fail > 0 {
            *fail -= 1;
            return Err("capture: frame not ready (fake)".into());
        }
        // The fixture stands in for whatever the plan allows; Private-mode
        // frames report the owner the test set.
        let owner = if plan.keep.is_some() { self.owner } else { None };
        let [w, h] = FIXTURE_SIZE.map(|v| v as usize);
        let screen = self.screen.borrow();
        let pixels = match screen.as_ref() {
            Some(fixed) => fixed,
            None => {
                let shade = if *self.grabs.borrow() % 2 == 0 { 0 } else { 255 };
                let [x, y, sw, sh] = FAKE_CHANGE_RECT.map(|v| v as usize);
                for row in y..y + sh {
                    self.changing[(row * w + x) * 3..(row * w + x + sw) * 3].fill(shade);
                }
                &self.changing
            }
        };
        self.blacked.borrow_mut().push(plan.black.clone());
        let mut painted;
        let pixels = if plan.black.is_empty() {
            pixels
        } else {
            painted = pixels.clone();
            never_touch::black_out_frame(
                &mut painted,
                FIXTURE_SIZE,
                w * 3,
                PixelLayout::Rgb24,
                plan.region,
                &plan.black,
            );
            &painted
        };
        let (encodes, fail) = (self.encodes.clone(), self.fail_encodes.clone());
        Ok(Frame {
            width: FIXTURE_SIZE[0],
            height: FIXTURE_SIZE[1],
            owner,
            grid: frame_gate::grid(pixels, w, h, w * 3, PixelLayout::Rgb24),
            encoder: Box::new(move || {
                *encodes.borrow_mut() += 1;
                let mut fail = fail.borrow_mut();
                if *fail > 0 {
                    *fail -= 1;
                    return Err("jpeg: encoder busy (fake)".into());
                }
                Ok(FIXTURE_JPEG.to_vec())
            }),
        })
    }
}

/// Several displays for all displays in one frame (crate::displays), each
/// showing one solid colour at its own pixel size (`width_pt * scale`), in
/// BGRA like the Windows client. A test may change the displays mid-session
/// (unplug one) and reads back each composed frame the encoder was given.
/// The JPEG is always the fixture's (1280x800): a test against the real
/// brain lays the displays out to that size.
#[derive(Clone, Default)]
pub struct FakeScreens {
    pub displays: Rc<RefCell<Vec<DisplayInfo>>>,
    /// Display id -> its colour (RGB); grey when not set.
    pub colours: Rc<RefCell<HashMap<u32, [u8; 3]>>>,
    /// Displays read for the all-displays frame, in order.
    pub reads: Rc<RefCell<Vec<u32>>>,
    /// Single-display grabs (the session's fallback), by display id.
    pub grabs: Rc<RefCell<Vec<u32>>>,
    /// Every composed frame handed to the encoder, and encoded.
    pub composed: Rc<RefCell<Vec<Image>>>,
    /// While set, reading this display fails (it went away mid-frame).
    pub fail: Rc<RefCell<Option<u32>>>,
    /// Bumped on every read so each frame differs from the last (the
    /// change gate sends it without waiting for the heartbeat).
    tick: Rc<RefCell<u8>>,
}

impl FakeScreens {
    pub fn new(displays: Vec<DisplayInfo>) -> FakeScreens {
        let screens = FakeScreens::default();
        *screens.displays.borrow_mut() = displays;
        screens
    }

    fn picture(&self, id: u32) -> Option<(u32, u32, Vec<u8>)> {
        let d = self.displays.borrow().iter().find(|d| d.id == id).cloned()?;
        let (w, h) = (
            (d.width_pt * d.scale).round() as u32,
            (d.height_pt * d.scale).round() as u32,
        );
        let [r, g, b] = self.colours.borrow().get(&id).copied().unwrap_or([128, 128, 128]);
        let mut data = [b, g, r, 255].repeat(w as usize * h as usize);
        // A corner pixel that changes on every read.
        let mut tick = self.tick.borrow_mut();
        *tick = tick.wrapping_add(37);
        data[..3].fill(*tick);
        Some((w, h, data))
    }
}

impl Capture for FakeScreens {
    fn displays(&self) -> Vec<DisplayInfo> {
        self.displays.borrow().clone()
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        let d = self.displays.borrow().iter().find(|d| d.id == display).cloned()?;
        Some([d.origin[0], d.origin[1], d.width_pt, d.height_pt])
    }
    fn windows(&self) -> Vec<WindowInfo> {
        Vec::new()
    }
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        self.grabs.borrow_mut().push(display);
        let (w, h, mut data) = self.picture(display).ok_or("capture: unknown display (fake)")?;
        never_touch::black_out_frame(
            &mut data,
            [w, h],
            w as usize * 4,
            PixelLayout::Bgra32,
            plan.region,
            &plan.black,
        );
        Ok(Frame {
            width: w,
            height: h,
            owner: None,
            grid: frame_gate::grid(&data, w as usize, h as usize, w as usize * 4, PixelLayout::Bgra32),
            encoder: Box::new(|| Ok(FIXTURE_JPEG.to_vec())),
        })
    }
    fn all_displays(&self) -> Option<PixelLayout> {
        Some(PixelLayout::Bgra32)
    }
    fn read_display(
        &mut self,
        display: u32,
        bounds: [f64; 4],
        paint: &mut dyn FnMut(PixelView<'_>),
    ) -> Result<(), String> {
        if *self.fail.borrow() == Some(display) {
            return Err(format!("capture: display {display} went away (fake)"));
        }
        if self.display_bounds(display) != Some(bounds) {
            return Err(format!("capture: display {display} moved (fake)"));
        }
        self.reads.borrow_mut().push(display);
        let (w, h, data) = self.picture(display).ok_or("capture: unknown display (fake)")?;
        paint(PixelView {
            data: &data,
            width: w,
            height: h,
            stride: w as usize * 4,
            layout: PixelLayout::Bgra32,
        });
        Ok(())
    }
    fn encoder(&self, image: Image) -> Encoder {
        let composed = self.composed.clone();
        Box::new(move || {
            composed.borrow_mut().push(image);
            Ok(FIXTURE_JPEG.to_vec())
        })
    }
}

pub struct FakeAccessibility {
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub reads: Rc<RefCell<Vec<TargetBinding>>>,
    /// The next this many tree reads fail (an app busy for a moment).
    pub fail_reads: Rc<RefCell<u32>>,
    /// The foreground window the fake reports, and the one an action brings
    /// forward when set (a UIA pattern that activates its window, #747).
    pub foreground: Rc<RefCell<Option<u64>>>,
    pub raises: Rc<RefCell<Option<u64>>>,
    /// What the password-field check reads (S-16); `Other` by default.
    pub focused: Rc<RefCell<FocusedField>>,
    /// Every password-field check, with where the keys would go.
    pub focus_checks: Rc<RefCell<Vec<KeysTo>>>,
}

impl Default for FakeAccessibility {
    fn default() -> Self {
        FakeAccessibility {
            tree: Rc::default(),
            acted: Rc::default(),
            reads: Rc::default(),
            fail_reads: Rc::default(),
            foreground: Rc::default(),
            raises: Rc::default(),
            focused: Rc::new(RefCell::new(FocusedField::Other)),
            focus_checks: Rc::default(),
        }
    }
}

impl Accessibility for FakeAccessibility {
    fn tree(&mut self, target: TargetBinding, _region: [f64; 4], _frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.reads.borrow_mut().push(target);
        let mut fail = self.fail_reads.borrow_mut();
        if *fail > 0 {
            *fail -= 1;
            return Err("accessibility: app not responding (fake)".into());
        }
        Ok(self.tree.borrow().clone())
    }
    fn act(&mut self, _target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        let name = element.title.clone().or(element.label.clone()).unwrap_or_default();
        self.acted.borrow_mut().push((name, action.clone()));
        if let Some(window) = *self.raises.borrow() {
            *self.foreground.borrow_mut() = Some(window);
        }
        Ok(match action {
            AxAction::Press => "ax-press",
            AxAction::Focus => "ax-focus",
            AxAction::Insert(_) => "ax-insert",
        })
    }
    fn foreground(&self) -> Option<u64> {
        *self.foreground.borrow()
    }
    fn focused_field(&mut self, to: KeysTo) -> FocusedField {
        self.focus_checks.borrow_mut().push(to);
        self.focused.borrow().clone()
    }
}

/// Records what would be posted and what the agent would hold. `fail_after`
/// makes the next post stop after that many events, like a SendInput call
/// that Windows cuts short; the fake then releases, as a real backend must.
#[derive(Default)]
pub struct FakeInput {
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub held: Rc<RefCell<Held>>,
    /// Every release, with what it let go of.
    pub released: Rc<RefCell<Vec<Vec<String>>>>,
    pub fail_after: Rc<RefCell<Option<usize>>>,
    /// Set: like the Linux client's input in Background, the fake posts
    /// nothing in Background and refuses every event list there with this.
    pub never_posts: Rc<RefCell<Option<String>>>,
}

impl Input for FakeInput {
    fn name(&self) -> &'static str {
        "fake"
    }
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        assert!(
            !mode.posts_nothing(),
            "dry-run and guide must never reach an input backend"
        );
        if let Some(refusal) = self.never_posts(mode) {
            return Err(refusal);
        }
        let cut = self.fail_after.borrow_mut().take();
        for e in events.iter().take(cut.unwrap_or(usize::MAX)) {
            self.posted.borrow_mut().push((mode, e.clone()));
            self.held.borrow_mut().apply(e);
        }
        if cut.is_some_and(|n| n < events.len()) {
            self.release_all()?;
            return Err("input: blocked part way (fake)".into());
        }
        Ok(if mode == Mode::Background && target.is_some() {
            "pid-events"
        } else {
            "hid-events"
        })
    }
    fn never_posts(&self, mode: Mode) -> Option<String> {
        self.never_posts.borrow().clone().filter(|_| mode == Mode::Background)
    }
    fn held(&self) -> Vec<String> {
        self.held.borrow().names()
    }
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        let ups = self.held.borrow().release_events();
        self.release_with(ups)
    }
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        let ups = self.held.borrow().let_go_events();
        self.release_with(ups)
    }
}

impl FakeInput {
    fn release_with(&mut self, ups: Vec<PlannedEvent>) -> Result<Vec<String>, String> {
        let names = self.held.borrow().names();
        let mode = self.posted.borrow().last().map(|(m, _)| *m).unwrap_or(Mode::Drive);
        self.posted.borrow_mut().extend(ups.into_iter().map(|e| (mode, e)));
        self.held.borrow_mut().clear();
        self.released.borrow_mut().push(names.clone());
        Ok(names)
    }
}

#[derive(Default, Clone)]
pub struct FakeProbe {
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
}

impl ProcessProbe for FakeProbe {
    fn start_time(&self, pid: u32) -> Option<u64> {
        self.alive.borrow().get(&pid).copied()
    }
}

/// Handles to inspect the fakes after they are boxed into `Backends`.
/// The fake's home folder and its apps: FixtureApp (the Private-mode target
/// the tests bind), Notes, Notepad, Google Chrome, Visual Studio Code,
/// 1Password and SkyDive itself.
pub const FAKE_HOME: &str = "/home/example";

pub fn fake_apps() -> Vec<AppEntry> {
    let entry = |name: &str, program: &str| AppEntry {
        name: name.into(),
        aliases: vec![],
        generic: vec![],
        launch: format!("/apps/{name}"),
        program: Some(program.into()),
    };
    vec![
        entry("FixtureApp", "/apps/bin/FixtureApp"),
        entry("Notes", "/apps/bin/notes"),
        entry("Notepad", "/apps/bin/notepad"),
        entry("Google Chrome", "/apps/bin/chrome"),
        entry("Visual Studio Code", "/apps/bin/code"),
        entry("1Password", "/apps/bin/1password"),
        entry("SkyDive", "/apps/bin/skydive"),
    ]
}

/// An opener that launches nothing: it records what the session asked to
/// open (`opened`: the target and whether to bring it forward).
pub struct FakeOpener {
    pub apps: Rc<RefCell<Vec<AppEntry>>>,
    pub folders: Rc<RefCell<Vec<String>>>,
    pub opened: Rc<RefCell<Vec<(OpenTarget, bool)>>>,
    /// The app links open in (None: the OS does not say).
    pub link_handler: Rc<RefCell<Option<AppEntry>>>,
    /// Names the bound target answers to besides `--private NAME`.
    pub process_names: Rc<RefCell<Vec<String>>>,
    /// The next launch fails with this error.
    pub fail_launch: Rc<RefCell<Option<String>>>,
}

impl Default for FakeOpener {
    fn default() -> Self {
        let home = FAKE_HOME;
        FakeOpener {
            apps: Rc::new(RefCell::new(fake_apps())),
            folders: Rc::new(RefCell::new(vec![
                home.into(),
                format!("{home}/Downloads"),
                format!("{home}/Documents"),
                format!("{home}/Desktop"),
            ])),
            opened: Rc::default(),
            link_handler: Rc::default(),
            process_names: Rc::default(),
            fail_launch: Rc::default(),
        }
    }
}

impl Opener for FakeOpener {
    fn catalog(&mut self) -> Catalog {
        let home = FAKE_HOME;
        let folder = |name: &str, sub: &str| KnownFolder::new(name, &format!("{home}{sub}"));
        Catalog {
            home: home.into(),
            style: PathStyle::Unix,
            apps: self.apps.borrow().clone(),
            folders: vec![
                folder("home", ""),
                folder("downloads", "/Downloads"),
                folder("documents", "/Documents"),
                folder("desktop", "/Desktop"),
                folder("music", "/Music"),
            ],
        }
    }
    fn is_folder(&self, path: &str) -> bool {
        self.folders.borrow().iter().any(|f| f == path)
    }
    fn link_handler(&self, _url: &str) -> Option<AppEntry> {
        self.link_handler.borrow().clone()
    }
    fn process_names(&self, _target: TargetBinding) -> Vec<String> {
        self.process_names.borrow().clone()
    }
    fn own_program(&self) -> Option<String> {
        Some("/apps/bin/skydive-test".into())
    }
    fn launch(&mut self, target: &OpenTarget, front: bool) -> Result<&'static str, String> {
        if let Some(e) = self.fail_launch.borrow_mut().take() {
            return Err(e);
        }
        self.opened.borrow_mut().push((target.clone(), front));
        Ok("launcher")
    }
}

/// The app in front and the pointer, as a test sets them; counts its reads.
#[derive(Default, Clone)]
pub struct FakeForeground {
    pub front: Rc<RefCell<Option<FrontApp>>>,
    pub pointer: Rc<RefCell<Option<Point>>>,
    pub reads: Rc<RefCell<u32>>,
}

impl Foreground for FakeForeground {
    fn front_app(&mut self) -> Option<FrontApp> {
        *self.reads.borrow_mut() += 1;
        self.front.borrow().clone()
    }
    fn pointer(&mut self) -> Option<Point> {
        *self.pointer.borrow()
    }
}

/// The window stack and focus, as a test sets them; counts its reads.
#[derive(Default, Clone)]
pub struct FakeWindows {
    pub stack: Rc<RefCell<Vec<AppWindow>>>,
    /// Stacks the next reads return, in order, before `stack` again (a
    /// window that moves between two reads).
    pub script: Rc<RefCell<std::collections::VecDeque<Vec<AppWindow>>>>,
    pub focused: Rc<RefCell<Option<u64>>>,
    /// While set, every read fails with this error.
    pub fail: Rc<RefCell<Option<String>>>,
    pub reads: Rc<RefCell<u32>>,
}

impl WindowList for FakeWindows {
    fn stack(&mut self) -> Result<Vec<AppWindow>, String> {
        *self.reads.borrow_mut() += 1;
        match self.fail.borrow().clone() {
            Some(e) => Err(e),
            None => Ok(self
                .script
                .borrow_mut()
                .pop_front()
                .unwrap_or_else(|| self.stack.borrow().clone())),
        }
    }
    fn focused(&mut self) -> Result<Option<u64>, String> {
        match self.fail.borrow().clone() {
            Some(e) => Err(e),
            None => Ok(*self.focused.borrow()),
        }
    }
}

pub struct FakeHandles {
    pub opened: Rc<RefCell<Vec<(OpenTarget, bool)>>>,
    pub open_apps: Rc<RefCell<Vec<AppEntry>>>,
    pub open_folders: Rc<RefCell<Vec<String>>>,
    pub link_handler: Rc<RefCell<Option<AppEntry>>>,
    pub process_names: Rc<RefCell<Vec<String>>>,
    pub fail_launch: Rc<RefCell<Option<String>>>,
    pub windows: Rc<RefCell<Vec<WindowInfo>>>,
    pub grabs: Rc<RefCell<u32>>,
    pub fail_grabs: Rc<RefCell<u32>>,
    pub screen: Rc<RefCell<Option<Vec<u8>>>>,
    pub encodes: Rc<RefCell<u32>>,
    pub fail_encodes: Rc<RefCell<u32>>,
    pub blacked: Rc<RefCell<Vec<Vec<[f64; 4]>>>>,
    pub fail_reads: Rc<RefCell<u32>>,
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub ax_reads: Rc<RefCell<Vec<TargetBinding>>>,
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub held: Rc<RefCell<Held>>,
    pub released: Rc<RefCell<Vec<Vec<String>>>>,
    pub fail_after: Rc<RefCell<Option<usize>>>,
    pub never_posts: Rc<RefCell<Option<String>>>,
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
    pub foreground: Rc<RefCell<Option<u64>>>,
    pub raises: Rc<RefCell<Option<u64>>>,
    pub focused: Rc<RefCell<FocusedField>>,
    pub focus_checks: Rc<RefCell<Vec<KeysTo>>>,
}

/// An overlay that records what the session drew. `full_screen` and
/// `private`: whether each kind of capture keeps it out of the frames.
#[derive(Default)]
pub struct FakeOverlay {
    pub full_screen: bool,
    pub private: bool,
    pub drawn: Rc<RefCell<Vec<Cmd>>>,
    /// The overlay went away: `show` and `clear` fail.
    pub gone: Rc<RefCell<bool>>,
}

impl Overlay for FakeOverlay {
    fn kept_out_of_capture(&self, private: bool) -> bool {
        if private { self.private } else { self.full_screen }
    }
    fn show(&mut self, shapes: Vec<Shape>) -> Result<(), String> {
        if *self.gone.borrow() {
            return Err("the overlay thread ended (fake)".into());
        }
        self.drawn.borrow_mut().push(Cmd::Show(shapes));
        Ok(())
    }
    fn clear(&mut self) -> Result<(), String> {
        if *self.gone.borrow() {
            return Err("the overlay thread ended (fake)".into());
        }
        self.drawn.borrow_mut().push(Cmd::Clear);
        Ok(())
    }
}

/// Fake backends. `target` makes the fake capture report frames from that
/// app instance and lists one window for it; it is also alive in the probe.
pub fn backends(target: Option<TargetBinding>) -> (Backends, FakeHandles) {
    let mut capture = FakeCapture::new();
    let probe = FakeProbe::default();
    if let Some(t) = target {
        capture.owner = Some(t);
        capture.windows.borrow_mut().push(WindowInfo {
            owner: t,
            rect: [100.0, 100.0, 800.0, 500.0],
            on_screen: true,
        });
        probe.alive.borrow_mut().insert(t.pid, t.start_time);
    }
    let ax = FakeAccessibility::default();
    let input = FakeInput::default();
    let opener = FakeOpener::default();
    let handles = FakeHandles {
        opened: opener.opened.clone(),
        open_apps: opener.apps.clone(),
        open_folders: opener.folders.clone(),
        link_handler: opener.link_handler.clone(),
        process_names: opener.process_names.clone(),
        fail_launch: opener.fail_launch.clone(),
        windows: capture.windows.clone(),
        grabs: capture.grabs.clone(),
        fail_grabs: capture.fail_grabs.clone(),
        screen: capture.screen.clone(),
        encodes: capture.encodes.clone(),
        fail_encodes: capture.fail_encodes.clone(),
        blacked: capture.blacked.clone(),
        fail_reads: ax.fail_reads.clone(),
        tree: ax.tree.clone(),
        acted: ax.acted.clone(),
        ax_reads: ax.reads.clone(),
        posted: input.posted.clone(),
        held: input.held.clone(),
        released: input.released.clone(),
        fail_after: input.fail_after.clone(),
        never_posts: input.never_posts.clone(),
        alive: probe.alive.clone(),
        foreground: ax.foreground.clone(),
        raises: ax.raises.clone(),
        focused: ax.focused.clone(),
        focus_checks: ax.focus_checks.clone(),
    };
    (
        Backends {
            capture: Box::new(capture),
            ax: Box::new(ax),
            input: Box::new(input),
            probe: Box::new(probe),
            open: Some(Box::new(opener)),
            front: None,
            // Set by a test that lists windows (FakeWindows): the session then
            // declares `never_touch`.
            windows: None,
            // Set by a test that draws (FakeOverlay).
            overlay: None,
        },
        handles,
    )
}
