//! The overlay's X11 calls (B-R5, Linux only): one override-redirect window
//! per RandR monitor, with a 32-bit ARGB visual (see-through under a
//! compositing manager) and an empty input shape (XFixes), so clicks and
//! keys go to the windows under it and it never takes the focus. Drawn with
//! PutImage from the core's premultiplied canvas on its own thread and X
//! connection (core `ThreadOverlay`). The decisions are in `crate::overlay`.
//!
//! Never run on real Linux by its author: type-checked from macOS
//! (`make check-linux`).

use skydive_client_core::overlay::{Canvas, PixelRect, Screen, Surface, ThreadOverlay};
use x11rb::connection::{Connection, RequestConnection};
use x11rb::protocol::shape;
use x11rb::protocol::xfixes::ConnectionExt as _;
use x11rb::protocol::xproto::{
    AtomEnum, ColormapAlloc, ConfigureWindowAux, ConnectionExt as _, CreateGCAux, CreateWindowAux, ImageFormat,
    ImageOrder, PropMode, StackMode, VisualClass, Window, WindowClass,
};
use x11rb::wrapper::ConnectionExt as _;

use crate::display::DisplayServer;
use crate::overlay::{self, X11Support};
use crate::x11::{X11, e};

/// One overlay window.
struct Win {
    id: Window,
    gc: u32,
    surface: Surface,
    shown: bool,
}

pub struct X11Screen {
    x: X11,
    visual: u32,
    colormap: u32,
    msb_first: bool,
    compositor: u32,
    wins: Vec<Win>,
}

/// The 32-bit TrueColor visual of the screen, if any, drawn with 32 bits per pixel.
fn argb_visual(x: &X11) -> Option<u32> {
    let setup = x.conn.setup();
    let bpp32 = setup
        .pixmap_formats
        .iter()
        .any(|f| f.depth == 32 && f.bits_per_pixel == 32);
    if !bpp32 {
        return None;
    }
    setup.roots[x.screen]
        .allowed_depths
        .iter()
        .filter(|d| d.depth == 32)
        .flat_map(|d| d.visuals.iter())
        .find(|v| v.class == VisualClass::TRUE_COLOR && v.red_mask == 0x00ff_0000)
        .map(|v| v.visual_id)
}

impl X11Screen {
    fn connect() -> Result<(X11Screen, bool), String> {
        let x = X11::connect()?;
        let selection = overlay::compositor_selection(x.screen);
        let compositor = x
            .conn
            .intern_atom(false, selection.as_bytes())
            .map_err(e)?
            .reply()
            .map_err(e)?
            .atom;
        let visual = argb_visual(&x);
        let xfixes = x
            .conn
            .xfixes_query_version(5, 0)
            .ok()
            .and_then(|c| c.reply().ok())
            .is_some_and(|v| v.major_version >= 2);
        let mut screen = X11Screen {
            visual: visual.unwrap_or_default(),
            colormap: 0,
            msb_first: x.conn.setup().image_byte_order == ImageOrder::MSB_FIRST,
            compositor,
            wins: Vec::new(),
            x,
        };
        overlay::usable(
            DisplayServer::X11,
            X11Support {
                compositor: screen.composited(),
                argb: visual.is_some(),
                xfixes,
            },
        )?;
        let colormap = screen.x.conn.generate_id().map_err(e)?;
        screen
            .x
            .conn
            .create_colormap(ColormapAlloc::NONE, colormap, screen.x.root, screen.visual)
            .map_err(e)?
            .check()
            .map_err(e)?;
        screen.colormap = colormap;
        Ok((screen, overlay::FULL_SCREEN_KEPT_OUT))
    }

    /// A compositing manager runs now: an ARGB window is see-through.
    fn composited(&self) -> bool {
        self.x
            .conn
            .get_selection_owner(self.compositor)
            .ok()
            .and_then(|c| c.reply().ok())
            .is_some_and(|r| r.owner != x11rb::NONE)
    }

    fn make(&self, surface: Surface) -> Result<Win, String> {
        let c = &self.x.conn;
        let [x, y, ..] = surface.bounds;
        let [w, h] = surface.size;
        let id = c.generate_id().map_err(e)?;
        c.create_window(
            32,
            id,
            self.x.root,
            x as i16,
            y as i16,
            w.clamp(1, u16::MAX as u32) as u16,
            h.clamp(1, u16::MAX as u32) as u16,
            0,
            WindowClass::INPUT_OUTPUT,
            self.visual,
            &CreateWindowAux::new()
                .override_redirect(1)
                .colormap(self.colormap)
                .border_pixel(0)
                .background_pixel(0),
        )
        .map_err(e)?
        .check()
        .map_err(e)?;
        // An empty input region: every click and the pointer go through.
        let region = c.generate_id().map_err(e)?;
        c.xfixes_create_region(region, &[]).map_err(e)?;
        c.xfixes_set_window_shape_region(id, shape::SK::INPUT, 0, 0, region)
            .map_err(e)?;
        c.xfixes_destroy_region(region).map_err(e)?;
        c.change_property8(
            PropMode::REPLACE,
            id,
            AtomEnum::WM_NAME,
            AtomEnum::STRING,
            b"SkyDive overlay",
        )
        .map_err(e)?;
        c.change_property8(
            PropMode::REPLACE,
            id,
            AtomEnum::WM_CLASS,
            AtomEnum::STRING,
            b"skydive-overlay\0SkyDive\0",
        )
        .map_err(e)?;
        let gc = c.generate_id().map_err(e)?;
        c.create_gc(gc, id, &CreateGCAux::new()).map_err(e)?;
        c.flush().map_err(e)?;
        Ok(Win {
            id,
            gc,
            surface,
            shown: false,
        })
    }

    fn destroy_all(&mut self) {
        for w in self.wins.drain(..) {
            let _ = self.x.conn.free_gc(w.gc);
            let _ = self.x.conn.destroy_window(w.id);
        }
        let _ = self.x.conn.flush();
    }
}

impl Drop for X11Screen {
    fn drop(&mut self) {
        self.destroy_all();
        let _ = self.x.conn.free_colormap(self.colormap);
        let _ = self.x.conn.flush();
    }
}

impl Screen for X11Screen {
    fn surfaces(&mut self) -> Vec<Surface> {
        // The compositor went away: an ARGB window would cover the screen.
        if !self.composited() {
            self.destroy_all();
            return Vec::new();
        }
        let now = overlay::surfaces(&self.x.monitors());
        let current: Vec<Surface> = self.wins.iter().map(|w| w.surface).collect();
        if now != current {
            self.destroy_all();
            for s in now {
                if let Ok(w) = self.make(s) {
                    self.wins.push(w);
                }
            }
        }
        self.wins.iter().map(|w| w.surface).collect()
    }

    fn present(&mut self, i: usize, canvas: &Canvas, dirty: PixelRect) -> Result<(), String> {
        let w = self.wins.get_mut(i).ok_or("overlay: no such window")?;
        let c = &self.x.conn;
        let [cw, ch] = w.surface.size;
        if canvas.width != cw || canvas.height != ch {
            return Err("overlay: canvas size differs from its window".into());
        }
        let x0 = dirty[0].min(cw);
        let x1 = (dirty[0] + dirty[2]).min(cw);
        let y1 = (dirty[1] + dirty[3]).min(ch);
        if x1 > x0 {
            let band = overlay::rows_per_request(x1 - x0, c.maximum_request_bytes());
            let mut y = dirty[1].min(ch);
            while y < y1 {
                let rows = band.min(y1 - y);
                let mut data = Vec::with_capacity(((x1 - x0) * rows * 4) as usize);
                for r in y..y + rows {
                    let o = (r as usize * cw as usize + x0 as usize) * 4;
                    data.extend_from_slice(&canvas.data[o..o + (x1 - x0) as usize * 4]);
                }
                let data = overlay::to_server_order(&data, self.msb_first);
                c.put_image(
                    ImageFormat::Z_PIXMAP,
                    w.id,
                    w.gc,
                    (x1 - x0) as u16,
                    rows as u16,
                    x0 as i16,
                    y as i16,
                    0,
                    32,
                    &data,
                )
                .map_err(e)?;
                y += rows;
            }
        }
        if !w.shown {
            c.map_window(w.id).map_err(e)?;
            w.shown = true;
        }
        // Above windows mapped since (menus, other override-redirect windows).
        c.configure_window(w.id, &ConfigureWindowAux::new().stack_mode(StackMode::ABOVE))
            .map_err(e)?;
        c.flush().map_err(e)
    }

    fn hide(&mut self, i: usize) {
        if let Some(w) = self.wins.get_mut(i)
            && w.shown
        {
            let _ = self.x.conn.unmap_window(w.id);
            let _ = self.x.conn.flush();
            w.shown = false;
        }
    }

    fn pump(&mut self) {
        // Errors and events nobody asked for: drained so they never pile up.
        while let Ok(Some(_)) = self.x.conn.poll_for_event() {}
    }
}

/// Start the overlay thread, or say why there is none (Wayland is never
/// asked; X11 without a compositor, an ARGB visual or XFixes has none).
/// The full-screen capture (the root window) would show it, so the session
/// draws only in Private mode.
pub fn start() -> Result<ThreadOverlay, String> {
    ThreadOverlay::spawn(X11Screen::connect)
}
