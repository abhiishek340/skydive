//! The OS seams. Each client implements these for its platform; `fakes`
//! implements them for tests on any OS.

use crate::frame_gate::PixelLayout;
use crate::never_touch::{AppNames, AppWindow};
use crate::open::{AppEntry, Catalog, OpenTarget};
use crate::overlay::Shape;
use crate::plan::PlannedEvent;
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode, Point};

/// Encodes a grabbed frame's pixels as JPEG.
pub type Encoder = Box<dyn FnOnce() -> Result<Vec<u8>, String>>;

/// One grabbed frame, sampled but not encoded yet: the session encodes only
/// the frames its change gate sends (`frame_gate`).
pub struct Frame {
    pub width: u32,
    pub height: u32,
    /// The process the pixels came from: Some(binding) for a Private-mode
    /// frame built only from that process's windows, None for full screen.
    pub owner: Option<TargetBinding>,
    /// `frame_gate::grid` of exactly the pixels `encoder` encodes.
    pub grid: Vec<u8>,
    pub encoder: Encoder,
}

impl Frame {
    /// The JPEG of this frame.
    pub fn encode(self) -> Result<Vec<u8>, String> {
        (self.encoder)()
    }
}

impl std::fmt::Debug for Frame {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Frame")
            .field("width", &self.width)
            .field("height", &self.height)
            .field("owner", &self.owner)
            .finish_non_exhaustive()
    }
}

/// One display's whole picture as the backend captured it, read in place:
/// `height` rows of `width` pixels, `stride` bytes apart.
#[derive(Debug, Clone, Copy)]
pub struct PixelView<'a> {
    pub data: &'a [u8],
    pub width: u32,
    pub height: u32,
    pub stride: usize,
    pub layout: PixelLayout,
}

/// A composed frame: packed rows (`width * layout.bytes()` bytes each).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Image {
    pub width: u32,
    pub height: u32,
    pub layout: PixelLayout,
    pub data: Vec<u8>,
}

impl Image {
    /// All black (opaque, where the layout has alpha).
    pub fn black(width: u32, height: u32, layout: PixelLayout) -> Image {
        let n = width as usize * height as usize;
        let data = match layout {
            PixelLayout::Rgb24 => vec![0u8; n * 3],
            PixelLayout::Bgra32 => [0u8, 0, 0, 255].repeat(n),
        };
        Image {
            width,
            height,
            layout,
            data,
        }
    }

    pub fn stride(&self) -> usize {
        self.width as usize * self.layout.bytes()
    }
}

/// What [`Capture::read_display`] says when a backend cannot read each
/// display on its own.
pub const NO_ALL_DISPLAYS: &str = "capture: this client cannot capture every display in one frame here";

pub trait Capture {
    fn displays(&self) -> Vec<DisplayInfo>;
    /// `[x, y, w, h]` of a display in global points.
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]>;
    /// Top-level windows with their owning process (for Private mode).
    fn windows(&self) -> Vec<WindowInfo>;
    /// Capture what `plan` allows: its region, masked to `plan.keep` when set,
    /// with `plan.black` painted black (never-touch apps) before the change
    /// grid is sampled; a backend that cannot paint it returns an error.
    /// Samples the change grid now and leaves the JPEG to `Frame::encoder`.
    /// Windows: Windows.Graphics.Capture (per window in Private mode).
    /// Linux: X11 per-window capture, or the ScreenCast portal on Wayland.
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String>;
    /// All displays in one frame (`--all-displays`, crate::displays): the
    /// pixel layout the composed frame is built in, when this backend can
    /// read every display on its own (Windows: one Windows.Graphics.Capture
    /// item per monitor; X11: the root window). None, the default: it
    /// cannot (the Wayland portal shares one display), and the session
    /// sends one display as before.
    fn all_displays(&self) -> Option<PixelLayout> {
        None
    }
    /// Hand display `display`'s whole picture, as captured now, to `paint`
    /// (called once on success). The session composes, blacks out and
    /// samples it (crate::displays::grab); nothing here scales or crops.
    /// `bounds` (global points) is where the frame's layout has the display:
    /// a display that is no longer there (moved, resized, another monitor
    /// under that id) is an error, so a frame never shows a picture where
    /// its metadata says something else is.
    fn read_display(
        &mut self,
        display: u32,
        bounds: [f64; 4],
        paint: &mut dyn FnMut(PixelView<'_>),
    ) -> Result<(), String> {
        let _ = (display, bounds, paint);
        Err(NO_ALL_DISPLAYS.into())
    }
    /// The JPEG encoder for a composed frame, which goes out at its own size.
    fn encoder(&self, image: Image) -> Encoder {
        let _ = image;
        Box::new(|| Err(NO_ALL_DISPLAYS.into()))
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum AxAction {
    Press,
    Focus,
    Insert(String),
}

/// Where a line's keys go, for the password-field check (S-16).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KeysTo {
    /// Background: posted to the bound target's own focused control.
    Target(TargetBinding),
    /// Drive: the system's keyboard focus. `app`: the Private-mode target,
    /// which must be in front for keys to go out; None in full screen.
    System { app: Option<TargetBinding> },
}

/// What the password-field check read of the element keys would reach.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FocusedField {
    /// A password field (UIA IsPassword, AT-SPI ROLE_PASSWORD_TEXT).
    Password,
    /// A focused element that is not a password field.
    Other,
    /// The check could not run, and why (for the local log only): no
    /// accessibility in this session, no focused element found.
    Unknown(String),
}

pub trait Accessibility {
    /// The bound target's accessibility tree, rects in pixels of the frame
    /// that shows `region` at `frame` size. Reads only that process.
    /// Windows: UI Automation. Linux: AT-SPI.
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String>;
    /// Act on an element without the pointer (invoke, focus, set value).
    /// Returns the `observed.via` value: ax-press, ax-focus, ax-insert, ax-value.
    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String>;
    /// The window that has the foreground now, as an opaque id, or None when
    /// the backend cannot tell. The session reads it around each Background
    /// action: one that takes the foreground turns takeover on (upstream #747).
    fn foreground(&self) -> Option<u64> {
        None
    }
    /// Whether the element a line's keys would reach now is a password
    /// field, read right before a line that enters text (crate::secure).
    /// Reads no value or name. No default: a backend that silently said
    /// "not a password field" would turn the check off unnoticed.
    /// Windows: UI Automation IsPassword. Linux: AT-SPI ROLE_PASSWORD_TEXT.
    fn focused_field(&mut self, to: KeysTo) -> FocusedField;
}

pub trait Input {
    /// `input_backend` in session.create.
    fn name(&self) -> &'static str;
    /// Post events. Background mode delivers to `target` only (no pointer
    /// takeover); drive mode posts system input. Returns `observed.via`.
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String>;
    /// `Some(refusal)` when this backend posts nothing at all in `mode`, so
    /// that every `post` there would fail with that refusal (the Linux client
    /// in Background acts on elements only). The session then fails a line
    /// with it right before the password-field check (S-16): otherwise the
    /// brain would ask about a password field, and after a yes the line would
    /// fail anyway. The session never posts after a refusal, so a wrong
    /// `Some` fails lines, never types unchecked. The default, `None`, keeps
    /// the check (Windows Background posts keys to the target).
    fn never_posts(&self, _mode: Mode) -> Option<String> {
        None
    }
    /// Keys and buttons the agent holds down now (`plan::Held::names`). A
    /// backend that posts system input tracks them, leaves them out of its
    /// "user holds a modifier" check, and lets go of them in `release_all`.
    /// No default: a backend that silently reported nothing held would hide
    /// a stuck key from takeover and Esc twice. One that never posts returns
    /// an empty list.
    fn held(&self) -> Vec<String>;
    /// Let go of everything the agent holds; returns what was released. The
    /// session calls it on Esc twice, user takeover, a failed post, `release
    /// all` and exit. A backend whose post fails part way through also
    /// releases before returning the error.
    fn release_all(&mut self) -> Result<Vec<String>, String>;
    /// Let go as a stop does (Esc twice, takeover, a failed post, exit): a
    /// held mouse button first goes back to where it went down
    /// (`Held::let_go_events`), so the control it was dragged onto does not
    /// fire.
    fn let_go(&mut self) -> Result<Vec<String>, String>;
}

/// The app that has the foreground, for `client.state` (`frontmost_app`
/// and `window_title`).
#[derive(Debug, Clone, PartialEq, Default)]
pub struct FrontApp {
    /// Its instance; None when its start time could not be read (it then
    /// never counts as the Private-mode target).
    pub binding: Option<TargetBinding>,
    /// Its name as the client names apps for `--private`, the name the
    /// session reports (spec/app-name-vectors.json): the executable's file
    /// stem on Windows; on Linux /proc/PID/comm, or the executable's file
    /// name when comm is the kernel's 15-byte cut of it.
    pub name: String,
    /// Every name it answers to, which the never-touch list is checked
    /// against besides `name` (Windows: the image path too; Linux: process
    /// names, then WM_CLASS).
    pub names: AppNames,
    /// The foreground window's title as the OS gives it (Windows
    /// GetWindowTextW, X11 `_NET_WM_NAME`); None when it has none or it
    /// cannot be read. Sent cleaned, and only as
    /// [`crate::privacy::title_for_wire`] allows (P-14).
    pub title: Option<String>,
}

/// Which app is in front, read for `client.state`. Windows: the foreground
/// window's process (a Store app's frame counts as the app). Linux on X11:
/// the `_NET_ACTIVE_WINDOW`'s. Wayland has none (no protocol or portal says).
pub trait Foreground {
    /// The app in front now; None when no app is, or it cannot be told.
    fn front_app(&mut self) -> Option<FrontApp>;
    /// Where the pointer is, in global points; None when the OS does not say.
    fn pointer(&mut self) -> Option<Point>;
}

/// `open "name"`: what names resolve against, and the launcher. The session
/// resolves (crate::open), runs every check on what the name resolved to
/// (never-touch, SkyDive itself, the Private-mode target), and only then
/// calls `launch`. Windows: Start Menu shortcuts, App Paths, known folders,
/// ShellExecuteW. Linux: `.desktop` files, XDG user dirs, gtk-launch and
/// xdg-open with argv, never a shell.
pub trait Opener {
    /// The apps and well-known folders, read for each `open` line.
    fn catalog(&mut self) -> Catalog;
    /// True for an existing folder (not a file).
    fn is_folder(&self, path: &str) -> bool;
    /// An app with what its listing left out filled in (a shortcut's
    /// program), read only for apps a name matched. Default: as listed.
    fn describe(&self, app: &AppEntry) -> AppEntry {
        app.clone()
    }
    /// The app a link opens in, when the OS says (checked against the
    /// never-touch list, SkyDive itself and the Private-mode target).
    fn link_handler(&self, _url: &str) -> Option<AppEntry> {
        None
    }
    /// Names the bound target process answers to besides `--private NAME`:
    /// its process name, executable path and file name.
    fn process_names(&self, _target: TargetBinding) -> Vec<String> {
        Vec::new()
    }
    /// This client's own program, never opened.
    fn own_program(&self) -> Option<String> {
        std::env::current_exe().ok().map(|p| p.to_string_lossy().into_owned())
    }
    /// Open what the session resolved and checked. `front`: bring it
    /// forward (Drive, or a user's own open in Background); otherwise open
    /// it without taking the user's focus where the OS allows. Returns
    /// `observed.via`.
    fn launch(&mut self, target: &OpenTarget, front: bool) -> Result<&'static str, String>;
}

/// Every top-level window with the apps it shows, for never-touch apps
/// (crate::never_touch). Windows: EnumWindows (z-order), the extended frame
/// bounds, the owner window and each process's image; a Store app frame
/// also shows the app drawn in it. Linux on X11: `_NET_CLIENT_LIST_STACKING`,
/// each frame's geometry, `_NET_WM_PID`, WM_CLASS and `WM_TRANSIENT_FOR`.
/// Wayland has none (no protocol lets a client list other apps' windows),
/// so a Wayland session cannot honour the list and does not declare it.
pub trait WindowList {
    /// The windows now, topmost first, rects in global points. An error
    /// means no frame goes out and no input is posted while the list is set.
    fn stack(&mut self) -> Result<Vec<AppWindow>, String>;
    /// The id (as in `stack`) of the window keys go to in Drive mode: the
    /// foreground or active window. Ok(None): no window has the focus.
    fn focused(&mut self) -> Result<Option<u64>, String>;
}

/// The overlay `point` and the v1 ink lines are drawn on (crate::overlay,
/// B-R5): topmost, click-through windows that never take focus or input.
/// Windows: a layered window per display, excluded from capture. Linux on
/// X11 with a compositor: an override-redirect ARGB window per monitor with
/// an empty input shape. None on Wayland or X11 without a compositor.
pub trait Overlay {
    /// Whether the frames of a session never show the overlay: `private`
    /// for Private mode (only the target's own windows are read), else full
    /// screen or every display. The session draws only when this holds, and
    /// acknowledges show lines via `noop` (nothing shown) otherwise.
    fn kept_out_of_capture(&self, private: bool) -> bool;
    /// Draw these (global points); they fade after `overlay::LIFE_S`. An
    /// error: the overlay is gone, nothing was drawn.
    fn show(&mut self, shapes: Vec<Shape>) -> Result<(), String>;
    /// Take everything drawn away.
    fn clear(&mut self) -> Result<(), String>;
}

/// Every OS seam a client needs, boxed so the session is OS-neutral.
pub struct Backends {
    pub capture: Box<dyn Capture>,
    pub ax: Box<dyn Accessibility>,
    pub input: Box<dyn Input>,
    pub probe: Box<dyn ProcessProbe>,
    /// None: this client cannot open apps, folders or links (it does not
    /// declare the `open` capability, and the brain does not send `open`).
    pub open: Option<Box<dyn Opener>>,
    /// None: this client cannot tell which app is in front, and sends no
    /// `client.state`.
    pub front: Option<Box<dyn Foreground>>,
    /// None: this client cannot list windows, so it cannot black out or
    /// refuse never-touch apps. It does not declare the `never_touch`
    /// capability, and the brain refuses its whole-screen sessions while the
    /// user's list is set.
    pub windows: Option<Box<dyn WindowList>>,
    /// None: this client draws nothing, and acknowledges `point` and the
    /// ink lines via `noop` (the brain then tells the planner to use words).
    /// Neither way does it declare `draw` or `draw.visible`.
    pub overlay: Option<Box<dyn Overlay>>,
}
