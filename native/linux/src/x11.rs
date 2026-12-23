//! X11 backends (Linux only): the window list, full-screen capture from the
//! root window, Private-mode capture from the target's own window pixmaps
//! (Composite), XTest input for drive mode and the XInput2 monitor.
//!
//! Never run on real Linux by its author: built and cross-checked from macOS
//! (`cargo check --target x86_64-unknown-linux-gnu`); the Xvfb end-to-end test
//! (`native/linux/scripts/e2e.sh`) exercises it on a Linux runner.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::sync::mpsc::Sender;
use std::time::Instant;

use skydive_client_core::backend::{
    Capture, Encoder, Foreground, Frame, FrontApp, Image, Input, PixelView, WindowList,
};
use skydive_client_core::frame_gate::PixelLayout;
use skydive_client_core::never_touch::AppWindow;
use skydive_client_core::plan::{Held, PlannedEvent};
use skydive_client_core::privacy::{CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use skydive_client_core::protocol::{DisplayInfo, Mode, Point};
use x11rb::connection::{Connection, RequestConnection};
use x11rb::protocol::Event;
use x11rb::protocol::composite::{self, ConnectionExt as _};
use x11rb::protocol::damage::{self, ConnectionExt as _};
use x11rb::protocol::randr::ConnectionExt as _;
use x11rb::protocol::shape::{self, ConnectionExt as _};
use x11rb::protocol::xinput::{self, ConnectionExt as _};
use x11rb::protocol::xproto::{
    self, AtomEnum, ChangeWindowAttributesAux, ConnectionExt as _, EventMask, ImageFormat, ImageOrder, MapState, Window,
};
use x11rb::protocol::xtest::ConnectionExt as _;
use x11rb::rust_connection::RustConnection;
use x11rb::wrapper::ConnectionExt as _;

use crate::input::{self, Op};
use crate::keysyms;
use crate::monitor;
use crate::pixels::{self, Canvas, PixelFormat};
use crate::proc::ProcProbe;
use crate::target::Candidate;
use crate::windows::{self, Owned, PaintTracker, Stacked, X11Window};

pub(crate) fn e<E: std::fmt::Display>(err: E) -> String {
    format!("x11: {err}")
}

struct Atoms {
    active_window: u32,
    wm_opacity: u32,
    client_list_stacking: u32,
    client_list: u32,
    wm_pid: u32,
    wm_state: u32,
    wm_state_hidden: u32,
    wm_name: u32,
    utf8_string: u32,
}

/// One X connection with what every backend needs from it.
pub struct X11 {
    pub(crate) conn: RustConnection,
    pub(crate) screen: usize,
    pub(crate) root: Window,
    atoms: Atoms,
    /// The SHAPE extension (input shapes, version 1.1): without it every
    /// window takes clicks over its whole rectangle.
    shape: bool,
}

impl X11 {
    pub fn connect() -> Result<X11, String> {
        let (conn, screen) = RustConnection::connect(None).map_err(e)?;
        let root = conn.setup().roots[screen].root;
        let atom = |name: &[u8]| -> Result<u32, String> {
            Ok(conn.intern_atom(false, name).map_err(e)?.reply().map_err(e)?.atom)
        };
        let atoms = Atoms {
            active_window: atom(b"_NET_ACTIVE_WINDOW")?,
            wm_opacity: atom(b"_NET_WM_WINDOW_OPACITY")?,
            client_list_stacking: atom(b"_NET_CLIENT_LIST_STACKING")?,
            client_list: atom(b"_NET_CLIENT_LIST")?,
            wm_pid: atom(b"_NET_WM_PID")?,
            wm_state: atom(b"_NET_WM_STATE")?,
            wm_state_hidden: atom(b"_NET_WM_STATE_HIDDEN")?,
            wm_name: atom(b"_NET_WM_NAME")?,
            utf8_string: atom(b"UTF8_STRING")?,
        };
        let shape = conn
            .extension_information(shape::X11_EXTENSION_NAME)
            .ok()
            .flatten()
            .is_some()
            && conn
                .shape_query_version()
                .ok()
                .and_then(|c| c.reply().ok())
                .is_some_and(|v| (v.major_version, v.minor_version) >= (1, 1));
        Ok(X11 {
            conn,
            screen,
            root,
            atoms,
            shape,
        })
    }

    fn prop32(&self, w: Window, prop: u32, kind: impl Into<u32>, max: u32) -> Vec<u32> {
        self.conn
            .get_property(false, w, prop, kind.into(), 0, max)
            .ok()
            .and_then(|c| c.reply().ok())
            .and_then(|r| r.value32().map(|v| v.collect()))
            .unwrap_or_default()
    }

    /// Top-level ancestor (child of the root) of `w`.
    fn frame_of(&self, mut w: Window) -> Option<Window> {
        for _ in 0..32 {
            let tree = self.conn.query_tree(w).ok()?.reply().ok()?;
            if tree.parent == self.root || tree.parent == x11rb::NONE {
                return Some(w);
            }
            w = tree.parent;
        }
        None
    }

    fn describe(&self, id: Window) -> Option<X11Window> {
        let attrs = self.conn.get_window_attributes(id).ok()?.reply().ok()?;
        let geo = self.conn.get_geometry(id).ok()?.reply().ok()?;
        let at = self
            .conn
            .translate_coordinates(id, self.root, 0, 0)
            .ok()?
            .reply()
            .ok()?;
        let frame = self.frame_of(id)?;
        let offset = if frame == id {
            [0, 0]
        } else {
            let o = self.conn.translate_coordinates(id, frame, 0, 0).ok()?.reply().ok()?;
            [o.dst_x as i32, o.dst_y as i32]
        };
        let pid = self
            .prop32(id, self.atoms.wm_pid, AtomEnum::CARDINAL, 1)
            .first()
            .copied();
        let hidden = self
            .prop32(id, self.atoms.wm_state, AtomEnum::ATOM, 64)
            .contains(&self.atoms.wm_state_hidden);
        Some(X11Window {
            id,
            frame,
            pid,
            rect: [at.dst_x as i32, at.dst_y as i32, geo.width as i32, geo.height as i32],
            offset,
            viewable: attrs.map_state == MapState::VIEWABLE,
            hidden,
        })
    }

    /// Managed windows bottom to top (`_NET_CLIENT_LIST_STACKING`, else
    /// `_NET_CLIENT_LIST`), plus override-redirect top-levels (menus,
    /// tooltips) that carry a pid. Without a window manager: the root's
    /// mapped children that carry a pid.
    pub fn list(&self) -> Vec<X11Window> {
        let mut ids = self.prop32(self.root, self.atoms.client_list_stacking, AtomEnum::WINDOW, 4096);
        if ids.is_empty() {
            ids = self.prop32(self.root, self.atoms.client_list, AtomEnum::WINDOW, 4096);
        }
        let managed = !ids.is_empty();
        let children = self
            .conn
            .query_tree(self.root)
            .ok()
            .and_then(|c| c.reply().ok())
            .map(|t| t.children)
            .unwrap_or_default();
        let mut seen: HashSet<Window> = ids.iter().copied().collect();
        for c in children {
            if seen.contains(&c) {
                continue;
            }
            let extra = if managed {
                self.conn
                    .get_window_attributes(c)
                    .ok()
                    .and_then(|a| a.reply().ok())
                    .is_some_and(|a| a.override_redirect)
            } else {
                true
            };
            if extra {
                ids.push(c);
                seen.insert(c);
            }
        }
        ids.into_iter()
            .filter_map(|id| self.describe(id))
            .filter(|w| w.pid.is_some())
            .collect()
    }

    /// The window stack for never-touch apps (crate::windows::Stacked),
    /// bottom first. An error when the root cannot be read: never "no
    /// windows". A window that vanishes while it is read is left out.
    pub fn stacked(&self) -> Result<Vec<Stacked>, String> {
        let children = self.conn.query_tree(self.root).map_err(e)?.reply().map_err(e)?.children;
        let order: HashMap<Window, usize> = children.iter().enumerate().map(|(i, w)| (*w, i)).collect();
        let mut ids = self.prop32(self.root, self.atoms.client_list_stacking, AtomEnum::WINDOW, 4096);
        if ids.is_empty() {
            ids = self.prop32(self.root, self.atoms.client_list, AtomEnum::WINDOW, 4096);
        }
        let managed = !ids.is_empty();
        let mut seen: HashSet<Window> = ids.iter().copied().collect();
        for c in &children {
            if seen.contains(c) {
                continue;
            }
            let extra = !managed
                || self
                    .conn
                    .get_window_attributes(*c)
                    .ok()
                    .and_then(|a| a.reply().ok())
                    .is_some_and(|a| a.override_redirect);
            if extra {
                ids.push(*c);
                seen.insert(*c);
            }
        }
        let mut out: Vec<(usize, Stacked)> = ids
            .into_iter()
            .filter_map(|id| {
                let frame = self.frame_of(id)?;
                Some((*order.get(&frame)?, self.describe_stacked(id, frame)?))
            })
            .collect();
        out.sort_by_key(|(i, _)| *i);
        Ok(out.into_iter().map(|(_, w)| w).collect())
    }

    fn describe_stacked(&self, id: Window, frame: Window) -> Option<Stacked> {
        let attrs = self.conn.get_window_attributes(id).ok()?.reply().ok()?;
        let frame_attrs = if frame == id {
            attrs
        } else {
            self.conn.get_window_attributes(frame).ok()?.reply().ok()?
        };
        let geo = self.conn.get_geometry(frame).ok()?.reply().ok()?;
        let depth = |w: Window| {
            self.conn
                .get_geometry(w)
                .ok()
                .and_then(|c| c.reply().ok())
                .map(|g| g.depth)
        };
        let argb = geo.depth == 32 || (frame != id && depth(id) == Some(32));
        let b = geo.border_width as i32;
        let opacity = [id, frame].iter().find_map(|w| {
            self.prop32(*w, self.atoms.wm_opacity, AtomEnum::CARDINAL, 1)
                .first()
                .copied()
        });
        let transient_for = self
            .prop32(id, AtomEnum::WM_TRANSIENT_FOR.into(), AtomEnum::WINDOW, 1)
            .first()
            .copied()
            .filter(|t| *t != x11rb::NONE);
        Some(Stacked {
            id,
            pid: self
                .prop32(id, self.atoms.wm_pid, AtomEnum::CARDINAL, 1)
                .first()
                .copied()
                .filter(|p| *p != 0),
            frame_rect: [
                geo.x as i32,
                geo.y as i32,
                geo.width as i32 + 2 * b,
                geo.height as i32 + 2 * b,
            ],
            viewable: frame_attrs.map_state == MapState::VIEWABLE && attrs.map_state == MapState::VIEWABLE,
            hidden: self
                .prop32(id, self.atoms.wm_state, AtomEnum::ATOM, 64)
                .contains(&self.atoms.wm_state_hidden),
            transient_for,
            wm_class: self.wm_class(id),
            argb,
            opacity,
            input_only: attrs.class == xproto::WindowClass::INPUT_ONLY
                || frame_attrs.class == xproto::WindowClass::INPUT_ONLY,
            input_empty: self.input_empty(frame),
        })
    }

    /// The window's input shape has no rectangles: clicks go through it
    /// (SkyDive's overlay, B-R5). False when it cannot be read.
    fn input_empty(&self, w: Window) -> bool {
        self.shape
            && self
                .conn
                .shape_get_rectangles(w, shape::SK::INPUT)
                .ok()
                .and_then(|c| c.reply().ok())
                .is_some_and(|r| r.rectangles.is_empty())
    }

    /// The client window keys go to (the X input focus, mapped to its
    /// top-level client in `stack`). Ok(None) when nothing has the focus; an
    /// error when keys follow the pointer (PointerRoot, or the root itself),
    /// which cannot be told ahead.
    pub fn focus_client(&self, stack: &[Stacked]) -> Result<Option<u32>, String> {
        let focus = self.conn.get_input_focus().map_err(e)?.reply().map_err(e)?.focus;
        if focus == x11rb::NONE {
            return Ok(None);
        }
        if focus == u32::from(xproto::InputFocus::POINTER_ROOT) || focus == self.root {
            return Err("the keyboard focus follows the pointer".into());
        }
        let frame = self.frame_of(focus).ok_or("the focused window vanished")?;
        let clients: Vec<(u32, Option<u32>)> = stack.iter().map(|w| (w.id, self.frame_of(w.id))).collect();
        Ok(Some(
            clients
                .iter()
                .find(|(id, f)| *id == focus || *f == Some(frame))
                .map(|(id, _)| *id)
                // Not in the stack: the core refuses keys it cannot place.
                .unwrap_or(focus),
        ))
    }

    /// Monitors from RandR, primary first; the whole screen without RandR.
    pub fn monitors(&self) -> Vec<[f64; 4]> {
        let mut out: Vec<(bool, [f64; 4])> = self
            .conn
            .randr_get_monitors(self.root, true)
            .ok()
            .and_then(|c| c.reply().ok())
            .map(|r| {
                r.monitors
                    .iter()
                    .map(|m| (m.primary, [m.x as f64, m.y as f64, m.width as f64, m.height as f64]))
                    .collect()
            })
            .unwrap_or_default();
        out.sort_by_key(|(primary, _)| !*primary);
        if out.is_empty() {
            let s = &self.conn.setup().roots[self.screen];
            out.push((true, [0.0, 0.0, s.width_in_pixels as f64, s.height_in_pixels as f64]));
        }
        out.into_iter().map(|(_, r)| r).collect()
    }

    fn format(&self, depth: u8, visual: u32) -> Result<PixelFormat, String> {
        let setup = self.conn.setup();
        let pf = setup
            .pixmap_formats
            .iter()
            .find(|f| f.depth == depth)
            .ok_or("no pixmap format for the depth")?;
        let v = setup
            .roots
            .iter()
            .flat_map(|s| s.allowed_depths.iter())
            .flat_map(|d| d.visuals.iter())
            .find(|v| v.visual_id == visual)
            .ok_or("unknown visual")?;
        Ok(PixelFormat {
            bits_per_pixel: pf.bits_per_pixel,
            red_mask: v.red_mask,
            green_mask: v.green_mask,
            blue_mask: v.blue_mask,
            lsb_first: setup.image_byte_order == ImageOrder::LSB_FIRST,
        })
    }

    fn scanline_pad(&self, depth: u8) -> u8 {
        self.conn
            .setup()
            .pixmap_formats
            .iter()
            .find(|f| f.depth == depth)
            .map(|f| f.scanline_pad)
            .unwrap_or(32)
    }

    /// One rectangle of a drawable as RGB.
    fn image(&self, drawable: u32, visual: u32, x: i16, y: i16, w: u16, h: u16) -> Result<Vec<u8>, String> {
        let r = self
            .conn
            .get_image(ImageFormat::Z_PIXMAP, drawable, x, y, w, h, !0)
            .map_err(e)?
            .reply()
            .map_err(e)?;
        let visual = if r.visual != x11rb::NONE { r.visual } else { visual };
        let f = self.format(r.depth, visual)?;
        let stride = pixels::x11_stride(w as u32, f.bits_per_pixel, self.scanline_pad(r.depth));
        pixels::to_rgb(&r.data, w as u32, h as u32, stride, f)
    }

    fn keyboard_map(&self) -> Result<(u8, u8, Vec<u32>), String> {
        let s = self.conn.setup();
        let (min, max) = (s.min_keycode, s.max_keycode);
        let r = self
            .conn
            .get_keyboard_mapping(min, max - min + 1)
            .map_err(e)?
            .reply()
            .map_err(e)?;
        Ok((min, r.keysyms_per_keycode, r.keysyms))
    }

    /// Keycodes whose first two columns hold `keysym`, with whether Shift is needed.
    fn keycodes_for(&self, keysym: u32) -> Result<Vec<(u8, bool)>, String> {
        let (min, per, syms) = self.keyboard_map()?;
        let per = per.max(1) as usize;
        let mut out = Vec::new();
        for (i, chunk) in syms.chunks(per).enumerate() {
            if chunk.first() == Some(&keysym) {
                out.push((min + i as u8, false));
            } else if chunk.get(1) == Some(&keysym) {
                out.push((min + i as u8, true));
            }
        }
        Ok(out)
    }

    /// The pointer position in root coordinates.
    pub fn pointer(&self) -> Result<(i16, i16), String> {
        let p = self.conn.query_pointer(self.root).map_err(e)?.reply().map_err(e)?;
        Ok((p.root_x, p.root_y))
    }

    /// A window's WM_CLASS parts (instance, then class).
    fn wm_class(&self, w: Window) -> Vec<String> {
        let class = self
            .conn
            .get_property(false, w, AtomEnum::WM_CLASS, AtomEnum::STRING, 0, 256)
            .ok()
            .and_then(|c| c.reply().ok())
            .map(|r| r.value)
            .unwrap_or_default();
        class
            .split(|b| *b == 0)
            .filter(|s| !s.is_empty())
            .map(|s| String::from_utf8_lossy(s).into_owned())
            .collect()
    }

    /// The app of the active window (`_NET_ACTIVE_WINDOW`, which the window
    /// manager sets), named as a `--private` candidate: process names, then
    /// WM_CLASS (crate::target::front_app), with the window's title. None
    /// without a window manager that sets it, or with no window active.
    pub fn active_app(&self, probe: &dyn ProcessProbe) -> Option<FrontApp> {
        let active = *self
            .prop32(self.root, self.atoms.active_window, AtomEnum::WINDOW, 1)
            .first()
            .filter(|w| **w != x11rb::NONE)?;
        let pid = self
            .prop32(active, self.atoms.wm_pid, AtomEnum::CARDINAL, 1)
            .first()
            .copied()
            .filter(|p| *p != 0);
        let mut names = pid.map(crate::proc::names).unwrap_or_default();
        names.extend(self.wm_class(active));
        let mut app = crate::target::front_app(pid, names, &|p| probe.start_time(p))?;
        app.title = self.net_wm_name(active);
        Some(app)
    }

    /// A window's title (`_NET_WM_NAME`, UTF-8; P-14), at most 1 KiB read.
    fn net_wm_name(&self, w: Window) -> Option<String> {
        let reply = self
            .conn
            .get_property(false, w, self.atoms.wm_name, self.atoms.utf8_string, 0, 256)
            .ok()?
            .reply()
            .ok()?;
        crate::target::window_title(&reply.value)
    }

    /// Candidates for `--private`: every process that owns a window, by
    /// /proc name, executable and WM_CLASS.
    pub fn candidates(&self, probe: &dyn ProcessProbe) -> Vec<Candidate> {
        let mut out = Vec::new();
        for w in self.list() {
            let Some(pid) = w.pid else { continue };
            let Some(start_time) = probe.start_time(pid) else {
                continue;
            };
            let mut names = crate::proc::names(pid);
            names.extend(self.wm_class(w.id));
            out.push(Candidate {
                binding: TargetBinding { pid, start_time },
                names,
            });
        }
        out
    }
}

// ------------------------------------------------------------- foreground

/// The app in front and the pointer for `client.state`, on its own X
/// connection (the capture's is busy with frames).
pub struct X11Foreground {
    x: X11,
}

impl X11Foreground {
    pub fn new(x: X11) -> X11Foreground {
        X11Foreground { x }
    }
}

impl Foreground for X11Foreground {
    fn front_app(&mut self) -> Option<FrontApp> {
        self.x.active_app(&ProcProbe)
    }

    fn pointer(&mut self) -> Option<Point> {
        let (x, y) = self.x.pointer().ok()?;
        Some(Point {
            x: x as f64,
            y: y as f64,
        })
    }
}

// ------------------------------------------------------------- window list

/// The window stack and the keyboard focus for never-touch apps, on its
/// own X connection.
pub struct X11Windows {
    x: X11,
}

impl X11Windows {
    pub fn new(x: X11) -> X11Windows {
        X11Windows { x }
    }
}

impl WindowList for X11Windows {
    fn stack(&mut self) -> Result<Vec<AppWindow>, String> {
        Ok(windows::app_windows(&self.x.stacked()?, &crate::proc::names))
    }

    fn focused(&mut self) -> Result<Option<u64>, String> {
        let stack = self.x.stacked()?;
        Ok(self.x.focus_client(&stack)?.map(u64::from))
    }
}

// ------------------------------------------------------------------ capture

pub struct X11Capture {
    x: X11,
    probe: ProcProbe,
    /// Private mode: the only app instance frames may be built from.
    target: Option<TargetBinding>,
    /// Frames this capture redirected (Automatic) with their Damage object;
    /// unredirected and destroyed on drop.
    redirected: RefCell<HashMap<Window, u32>>,
    /// Which redirected frames hold only their app's own pixels.
    paint: RefCell<PaintTracker>,
    private_ok: bool,
}

impl X11Capture {
    pub fn new(x: X11, target: Option<TargetBinding>) -> Result<X11Capture, String> {
        let has = |name: &'static str| x.conn.extension_information(name).ok().flatten().is_some();
        let private_ok = has(composite::X11_EXTENSION_NAME)
            && has(damage::X11_EXTENSION_NAME)
            && x.conn
                .composite_query_version(0, 4)
                .ok()
                .and_then(|c| c.reply().ok())
                .is_some()
            && x.conn
                .damage_query_version(1, 1)
                .ok()
                .and_then(|c| c.reply().ok())
                .is_some();
        if target.is_some() && !private_ok {
            return Err("Private mode needs the X Composite and Damage extensions, which this X server lacks".into());
        }
        Ok(X11Capture {
            x,
            probe: ProcProbe,
            target,
            redirected: RefCell::new(HashMap::new()),
            paint: RefCell::new(PaintTracker::default()),
            private_ok,
        })
    }

    fn owned(&self) -> Vec<Owned> {
        windows::owned(&self.x.list(), &self.probe)
    }

    /// Redirect each of the target's frames once, watch it for drawing
    /// (Damage) and for map and size changes (StructureNotify), and ask the
    /// app to repaint it all. Frames seen before keep their state.
    fn track_target(&self, owned: &[Owned], target: TargetBinding) -> Result<(), String> {
        for o in owned
            .iter()
            .filter(|o| o.owner == target && o.win.viewable && !o.win.hidden)
        {
            let w = &o.win;
            let client = [w.offset[0], w.offset[1], w.rect[2], w.rect[3]];
            if self.paint.borrow().tracked(w.frame) {
                self.paint.borrow_mut().update_client(w.frame, client);
                continue;
            }
            let c = &self.x.conn;
            // Read before the redirect: a resize in between leaves a stale
            // size, so the next ConfigureNotify resets (never the reverse).
            let geo = c.get_geometry(w.frame).map_err(e)?.reply().map_err(e)?;
            c.composite_redirect_window(w.frame, composite::Redirect::AUTOMATIC)
                .map_err(e)?
                .check()
                .map_err(e)?;
            c.change_window_attributes(
                w.frame,
                &ChangeWindowAttributesAux::new().event_mask(EventMask::STRUCTURE_NOTIFY),
            )
            .map_err(e)?;
            // Created after the redirect: the server's seed copy is never
            // reported, only drawing that happens from now on.
            let damage = c.generate_id().map_err(e)?;
            c.damage_create(damage, w.frame, damage::ReportLevel::BOUNDING_BOX)
                .map_err(e)?;
            c.clear_area(true, w.id, 0, 0, 0, 0).map_err(e)?;
            self.redirected.borrow_mut().insert(w.frame, damage);
            self.paint
                .borrow_mut()
                .track(w.frame, client, [geo.width as i32, geo.height as i32]);
        }
        Ok(())
    }

    /// Apply every pending Damage, map and configure event.
    fn pump(&self) -> Result<(), String> {
        self.x.conn.sync().map_err(e)?;
        while let Some(event) = self.x.conn.poll_for_event().map_err(e)? {
            let mut paint = self.paint.borrow_mut();
            match event {
                Event::DamageNotify(d) => {
                    paint.on_damage(
                        d.drawable,
                        [
                            d.area.x as i32,
                            d.area.y as i32,
                            d.area.width as i32,
                            d.area.height as i32,
                        ],
                    );
                    // Re-arm: with a bounding-box level the next report comes only after a subtract.
                    let _ = self.x.conn.damage_subtract(d.damage, x11rb::NONE, x11rb::NONE);
                }
                Event::MapNotify(m) => paint.on_map_change(m.window),
                Event::UnmapNotify(u) => paint.on_map_change(u.window),
                Event::ConfigureNotify(c) => paint.on_configure(c.window, c.width as i32, c.height as i32),
                Event::DestroyNotify(d) => {
                    paint.forget(d.window);
                    self.redirected.borrow_mut().remove(&d.window);
                }
                _ => {}
            }
        }
        self.x.conn.flush().map_err(e)
    }

    fn full(&self, plan: &CapturePlan) -> Result<Canvas, String> {
        let [x, y, w, h] = plan.region.map(|v| v.round() as i64);
        let root_visual = self.x.conn.setup().roots[self.x.screen].root_visual;
        let rgb = self
            .x
            .image(self.x.root, root_visual, x as i16, y as i16, w as u16, h as u16)?;
        Ok(Canvas {
            width: w as u32,
            height: h as u32,
            rgb,
        })
    }

    /// Paste only the target's own window pixmaps onto a black canvas.
    fn private(&mut self, target: TargetBinding, plan: &CapturePlan, display: [f64; 4]) -> Result<Canvas, String> {
        if !self.private_ok {
            return Err("no Composite or Damage".into());
        }
        let keep = plan.keep.as_deref().ok_or("Private mode without a window list")?;
        let owned = self.owned();
        self.track_target(&owned, target)?;
        self.pump()?;
        let sources = windows::private_sources(&owned, target, keep, display)?;
        let size = [plan.region[2].round() as u32, plan.region[3].round() as u32];
        let mut canvas = Canvas::black(size[0], size[1]);
        let mut reads = Vec::new();
        for windows::Source { win: w, keep: own } in &sources {
            // Not yet repainted since its pixmap was (re)made: its pixels may
            // be another window's. Leave it black.
            if !self.paint.borrow().painted(w.frame) {
                continue;
            }
            let visual = self
                .x
                .conn
                .get_window_attributes(w.frame)
                .map_err(e)?
                .reply()
                .map_err(e)?
                .visual;
            let pixmap = self.x.conn.generate_id().map_err(e)?;
            self.x
                .conn
                .composite_name_window_pixmap(w.frame, pixmap)
                .map_err(e)?
                .check()
                .map_err(e)?;
            let (cw, ch) = (
                w.rect[2].clamp(1, u16::MAX as i32) as u16,
                w.rect[3].clamp(1, u16::MAX as i32) as u16,
            );
            let rgb = self
                .x
                .image(pixmap, visual, w.offset[0] as i16, w.offset[1] as i16, cw, ch);
            let _ = self.x.conn.free_pixmap(pixmap);
            let rgb = rgb?;
            // This window's own planned rect (its rect clipped to the display).
            let clip = pixels::to_canvas(*own, plan.region, size);
            let dx = (w.rect[0] as f64 - plan.region[0]).round() as i64;
            let dy = (w.rect[1] as f64 - plan.region[1]).round() as i64;
            reads.push((w.frame, (rgb, cw, ch, dx, dy, clip)));
        }
        // A resize or remap between the pump above and a read makes that read
        // a seed copy. Apply what arrived meanwhile; drop those windows.
        self.pump()?;
        let mut written = 0;
        for (rgb, cw, ch, dx, dy, clip) in self.paint.borrow().keep_painted(reads) {
            written += canvas.paste(&rgb, cw as u32, ch as u32, dx, dy, clip);
        }
        if written == 0 {
            return Err("no target pixels".into());
        }
        Ok(canvas)
    }
}

impl X11Capture {
    /// The frame before scaling and JPEG, with the owner it reports.
    pub fn grab_canvas(&mut self, display: u32, plan: &CapturePlan) -> Result<(Canvas, Option<TargetBinding>), String> {
        let bounds = self.display_bounds(display).ok_or("unknown display")?;
        match (plan.keep.is_some(), self.target) {
            (false, _) => Ok((self.full(plan)?, None)),
            // Private mode: built only from the target's windows. Any failure
            // means no frame, never a fallback to the full screen.
            (true, Some(t)) => Ok((self.private(t, plan, bounds)?, Some(t))),
            (true, None) => Err("Private mode without a bound target".into()),
        }
    }
}

impl Drop for X11Capture {
    fn drop(&mut self) {
        for (w, damage) in self.redirected.borrow_mut().drain() {
            let _ = self.x.conn.damage_destroy(damage);
            let _ = self
                .x
                .conn
                .composite_unredirect_window(w, composite::Redirect::AUTOMATIC);
        }
        let _ = self.x.conn.flush();
    }
}

impl Capture for X11Capture {
    fn displays(&self) -> Vec<DisplayInfo> {
        self.x
            .monitors()
            .iter()
            .enumerate()
            .map(|(i, m)| DisplayInfo {
                id: i as u32 + 1,
                width_pt: m[2],
                height_pt: m[3],
                scale: 1.0,
                origin: [m[0], m[1]],
            })
            .collect()
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        self.x.monitors().get(display.checked_sub(1)? as usize).copied()
    }

    fn windows(&self) -> Vec<WindowInfo> {
        let owned = self.owned();
        // A target window counts as on screen only once the app has drawn
        // over its whole pixmap after the redirect (Damage). Until then
        // Private mode sends no frame of it; on any X error, none at all.
        let tracked = self.target.is_some_and(|target| {
            self.private_ok && self.track_target(&owned, target).and_then(|_| self.pump()).is_ok()
        });
        let paint = self.paint.borrow();
        windows::private_infos(&owned, self.target, |frame| tracked && paint.painted(frame))
    }

    /// All displays in one frame: each RandR monitor read from the root
    /// window on its own, composed by the session (core `displays`).
    fn all_displays(&self) -> Option<PixelLayout> {
        Some(PixelLayout::Rgb24)
    }

    fn read_display(
        &mut self,
        display: u32,
        bounds: [f64; 4],
        paint: &mut dyn FnMut(PixelView<'_>),
    ) -> Result<(), String> {
        if self.display_bounds(display) != Some(bounds) {
            return Err(format!("capture: display {display} moved"));
        }
        let (x, y, w, h) = pixels::root_area(bounds).ok_or("capture: display outside the X screen")?;
        let root_visual = self.x.conn.setup().roots[self.x.screen].root_visual;
        let rgb = self.x.image(self.x.root, root_visual, x, y, w, h)?;
        paint(PixelView {
            data: &rgb,
            width: w as u32,
            height: h as u32,
            stride: w as usize * 3,
            layout: PixelLayout::Rgb24,
        });
        Ok(())
    }

    fn encoder(&self, image: Image) -> Encoder {
        Box::new(move || pixels::from_image(image)?.jpeg(pixels::JPEG_QUALITY))
    }

    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let (mut canvas, owner) = self.grab_canvas(display, plan)?;
        // Never-touch apps' windows, before anything is sampled or encoded.
        canvas.black_out(plan.region, &plan.black);
        Ok(canvas.into_frame(owner))
    }
}

// ------------------------------------------------------------------ drive-mode input

/// XTest input for drive mode only: it moves the user's pointer and goes to
/// the focused window. Refuses while the user holds a modifier.
pub struct XTestInput {
    x: X11,
    /// What the agent holds down (drive mode): left out of the modifier
    /// check and let go on Esc twice, takeover, a failed post and exit.
    held: Held,
}

impl XTestInput {
    pub fn new(x: X11) -> Result<XTestInput, String> {
        x.conn
            .extension_information(x11rb::protocol::xtest::X11_EXTENSION_NAME)
            .map_err(e)?
            .ok_or("the X server lacks XTest")?;
        Ok(XTestInput {
            x,
            held: Held::default(),
        })
    }

    fn user_holds_modifier(&self) -> Result<bool, String> {
        let keys = self.x.conn.query_keymap().map_err(e)?.reply().map_err(e)?.keys;
        // A modifier the agent itself holds (`hold shift`) is not the user's.
        let agent: Vec<u32> = self
            .held
            .keys()
            .iter()
            .filter_map(|k| keysyms::keysym(k).ok())
            .collect();
        for sym in keysyms::MODIFIERS.into_iter().filter(|s| !agent.contains(s)) {
            for (code, _) in self.x.keycodes_for(sym)? {
                if keys[(code / 8) as usize] & (1 << (code % 8)) != 0 {
                    return Ok(true);
                }
            }
        }
        Ok(false)
    }
}

/// One XTest event.
fn fake(xc: &X11, kind: u8, detail: u8, x: i16, y: i16) -> Result<(), String> {
    xc.conn.xtest_fake_input(kind, detail, 0, xc.root, x, y, 0).map_err(e)?;
    Ok(())
}

fn key(xc: &X11, keysym: u32, press: bool) -> Result<(), String> {
    let kind = if press {
        xproto::KEY_PRESS_EVENT
    } else {
        xproto::KEY_RELEASE_EVENT
    };
    if let Some((code, shift)) = xc.keycodes_for(keysym)?.into_iter().min_by_key(|(_, s)| *s) {
        let shift_code = if shift {
            xc.keycodes_for(0xffe1)?.first().map(|(c, _)| *c)
        } else {
            None
        };
        if let (Some(s), true) = (shift_code, press) {
            fake(xc, xproto::KEY_PRESS_EVENT, s, 0, 0)?;
        }
        fake(xc, kind, code, 0, 0)?;
        if let (Some(s), false) = (shift_code, press) {
            fake(xc, xproto::KEY_RELEASE_EVENT, s, 0, 0)?;
        }
        return Ok(());
    }
    // Not on the keyboard: borrow an unused keycode for this keysym, as
    // xdotool does, and give it back after the release.
    let (min, per, syms) = xc.keyboard_map()?;
    let per_n = per.max(1) as usize;
    let spare = syms
        .chunks(per_n)
        .enumerate()
        .rev()
        .find(|(_, c)| c.iter().all(|s| *s == 0))
        .map(|(i, _)| min + i as u8)
        .ok_or("bad_command: no free keycode for this character")?;
    let set = |sym: u32| -> Result<(), String> {
        xc.conn
            .change_keyboard_mapping(1, spare, per, &vec![sym; per_n])
            .map_err(e)?
            .check()
            .map_err(e)
    };
    if press {
        set(keysym)?;
        xc.conn.sync().map_err(e)?;
        fake(xc, kind, spare, 0, 0)?;
    } else {
        fake(xc, kind, spare, 0, 0)?;
        xc.conn.sync().map_err(e)?;
        set(0)?;
    }
    Ok(())
}

impl Input for XTestInput {
    fn name(&self) -> &'static str {
        "xtest"
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if mode != Mode::Drive {
            return input::ElementsOnly.post(events, mode, target);
        }
        if self.user_holds_modifier()? {
            return Err("bad_command: the user holds a modifier key".into());
        }
        let x = &self.x;
        let result = input::post_tracked(events, &mut self.held, &mut |op| send_op(x, op));
        // Flush what went out (the releases too, on a failure).
        let synced = x.conn.sync().map_err(e);
        result?;
        synced?;
        Ok("hid-events")
    }

    // Outside Drive it posts nothing, as ElementsOnly (S-16: refused before the password check).
    fn never_posts(&self, mode: Mode) -> Option<String> {
        if mode == Mode::Drive {
            None
        } else {
            input::ElementsOnly.never_posts(mode)
        }
    }

    fn held(&self) -> Vec<String> {
        self.held.names()
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.release_with(Held::release_events)
    }

    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.release_with(Held::let_go_events)
    }
}

impl XTestInput {
    fn release_with(&mut self, events_for: fn(&Held) -> Vec<PlannedEvent>) -> Result<Vec<String>, String> {
        let x = &self.x;
        let names = input::release_tracked(&mut self.held, events_for, &mut |op| send_op(x, op))?;
        x.conn.sync().map_err(e)?;
        Ok(names)
    }
}

/// One input operation through XTest.
fn send_op(x: &X11, op: &Op) -> Result<(), String> {
    match *op {
        Op::Motion { x: px, y: py } => fake(x, xproto::MOTION_NOTIFY_EVENT, 0, px.floor() as i16, py.floor() as i16),
        Op::Button { button, press } => {
            let kind = if press {
                xproto::BUTTON_PRESS_EVENT
            } else {
                xproto::BUTTON_RELEASE_EVENT
            };
            fake(x, kind, keysyms::x_button(button), 0, 0)
        }
        Op::Scroll { x_button, count } => {
            for _ in 0..count {
                fake(x, xproto::BUTTON_PRESS_EVENT, x_button, 0, 0)?;
                fake(x, xproto::BUTTON_RELEASE_EVENT, x_button, 0, 0)?;
            }
            Ok(())
        }
        Op::Key { keysym, press } => key(x, keysym, press),
        Op::Sleep { ms } => {
            x.conn.flush().map_err(e)?;
            std::thread::sleep(std::time::Duration::from_millis(ms));
            Ok(())
        }
    }
}

// ------------------------------------------------------------------ monitor

/// Start the XInput2 raw-event monitor on its own connection and thread.
/// `injects_via_xtest`: this session's input backend posts through XTest
/// (drive mode's [`XTestInput`]); only then are XTest events the agent's own.
pub fn start_monitor(tx: Sender<monitor::Signal>, injects_via_xtest: bool) -> Result<(), String> {
    let x = X11::connect()?;
    let v = x.conn.xinput_xi_query_version(2, 2).map_err(e)?.reply().map_err(e)?;
    if (v.major_version, v.minor_version) < (2, 0) {
        return Err("the X server lacks XInput 2".into());
    }
    let escape: Vec<u32> = x
        .keycodes_for(keysyms::ESCAPE)?
        .into_iter()
        .map(|(c, _)| c as u32)
        .collect();
    let devices = x
        .conn
        .xinput_xi_query_device(0u16)
        .map_err(e)?
        .reply()
        .map_err(e)?
        .infos;
    let devices: Vec<(u16, String)> = devices
        .iter()
        .map(|d| (d.deviceid, String::from_utf8_lossy(&d.name).into_owned()))
        .collect();
    let xtest = monitor::own_devices(&devices, injects_via_xtest);
    let mask = xinput::XIEventMask::RAW_KEY_PRESS
        | xinput::XIEventMask::RAW_KEY_RELEASE
        | xinput::XIEventMask::RAW_BUTTON_PRESS
        | xinput::XIEventMask::RAW_BUTTON_RELEASE
        | xinput::XIEventMask::RAW_MOTION;
    // Raw events are selected on the root for all master devices (id 1).
    x.conn
        .xinput_xi_select_events(
            x.root,
            &[xinput::EventMask {
                deviceid: 1,
                mask: vec![mask],
            }],
        )
        .map_err(e)?
        .check()
        .map_err(e)?;
    std::thread::Builder::new()
        .name("skydive-xi2-monitor".into())
        .spawn(move || {
            let start = Instant::now();
            loop {
                let Ok(event) = x.conn.wait_for_event() else { return };
                let t = start.elapsed().as_secs_f64();
                let raw = match event {
                    Event::XinputRawKeyPress(r) | Event::XinputRawKeyRelease(r) => {
                        Some((r.event_type, r.detail, r.sourceid))
                    }
                    Event::XinputRawButtonPress(r) | Event::XinputRawButtonRelease(r) | Event::XinputRawMotion(r) => {
                        Some((r.event_type, r.detail, r.sourceid))
                    }
                    _ => None,
                };
                if let Some((kind, detail, source)) = raw
                    && let Some(u) = monitor::from_raw(kind, detail, source, &escape, &xtest, t)
                    && tx.send(monitor::Signal::User(u)).is_err()
                {
                    return; // the session ended
                }
            }
        })
        .map_err(|err| format!("monitor thread: {err}"))?;
    Ok(())
}
