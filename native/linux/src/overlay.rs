//! The overlay's Linux decisions, pure (B-R5). `x11_overlay` makes the X11
//! calls: an override-redirect window with a 32-bit ARGB visual and an empty
//! input shape (XFixes) per RandR monitor, drawn with PutImage from the
//! core's premultiplied canvas (skydive_client_core::overlay).
//!
//! - Wayland: no overlay (a client cannot place a window above others or
//!   make it click-through without a compositor protocol for it).
//! - X11 without a compositor: no overlay (an ARGB window is not see-through
//!   there; it would cover the screen).
//! - X11 with one: an overlay, kept out of Private mode's capture (only the
//!   target's own window pixmaps are read) but not out of the full-screen
//!   capture, which reads the root window and so every mapped window. The
//!   session then shows nothing in full screen (core overlay docs).

use skydive_client_core::overlay::Surface;

use crate::display::DisplayServer;

/// What the X server offers for an overlay.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct X11Support {
    /// A compositing manager owns `_NET_WM_CM_S<screen>`.
    pub compositor: bool,
    /// A 32-bit TrueColor visual (ARGB), drawn into with 32 bits per pixel.
    pub argb: bool,
    /// The XFixes extension (version 2 or later: window shape regions).
    pub xfixes: bool,
}

/// Why there is no overlay, or Ok when one can be made.
pub fn usable(server: DisplayServer, x: X11Support) -> Result<(), &'static str> {
    match server {
        DisplayServer::Wayland => Err("overlay: none on Wayland"),
        DisplayServer::None => Err("overlay: no graphical session"),
        DisplayServer::X11 if !x.compositor => Err("overlay: no compositing manager, so no see-through window"),
        DisplayServer::X11 if !x.argb => Err("overlay: no 32-bit visual"),
        DisplayServer::X11 if !x.xfixes => Err("overlay: no XFixes, so the window could not let clicks through"),
        DisplayServer::X11 => Ok(()),
    }
}

/// Whether a full-screen X11 capture (the root window) keeps the overlay
/// out: never. Private mode reads only the target's windows, so it does.
pub const FULL_SCREEN_KEPT_OUT: bool = false;

/// The compositor's selection for screen `n`.
pub fn compositor_selection(screen: usize) -> String {
    format!("_NET_WM_CM_S{screen}")
}

/// One surface per RandR monitor (`[x, y, w, h]`, root pixels, which are the
/// X11 client's global points), whole pixels, scale 1.
pub fn surfaces(monitors: &[[f64; 4]]) -> Vec<Surface> {
    monitors
        .iter()
        .filter(|m| m[2] >= 1.0 && m[3] >= 1.0)
        .map(|&[x, y, w, h]| {
            let (w, h) = (w.round(), h.round());
            Surface {
                bounds: [x.round(), y.round(), w, h],
                size: [w as u32, h as u32],
                scale: 1.0,
            }
        })
        .collect()
}

/// Canvas rows (premultiplied B, G, R, A bytes) as a 32-bit ZPixmap for a
/// server of this byte order: LSBFirst takes them as they are, MSBFirst
/// wants each pixel's bytes the other way round.
pub fn to_server_order(bgra: &[u8], msb_first: bool) -> Vec<u8> {
    if !msb_first {
        return bgra.to_vec();
    }
    bgra.chunks_exact(4).flat_map(|p| [p[3], p[2], p[1], p[0]]).collect()
}

/// Rows per PutImage request so each stays under `max_request` bytes (the
/// server's limit, BIG-REQUESTS included); at least one.
pub fn rows_per_request(width: u32, max_request: usize) -> u32 {
    const HEADER: usize = 24;
    let row = (width as usize * 4).max(1);
    (max_request.saturating_sub(HEADER) / row).clamp(1, u16::MAX as usize) as u32
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_overlay_only_on_x11_with_a_compositor_argb_and_xfixes() {
        let all = X11Support {
            compositor: true,
            argb: true,
            xfixes: true,
        };
        assert_eq!(usable(DisplayServer::X11, all), Ok(()));
        assert!(usable(DisplayServer::Wayland, all).is_err());
        assert!(usable(DisplayServer::None, all).is_err());
        for missing in [
            X11Support {
                compositor: false,
                ..all
            },
            X11Support { argb: false, ..all },
            X11Support { xfixes: false, ..all },
        ] {
            assert!(usable(DisplayServer::X11, missing).is_err(), "{missing:?}");
        }
        assert_eq!(compositor_selection(0), "_NET_WM_CM_S0");
    }

    #[test]
    fn the_root_capture_never_keeps_it_out() {
        // The full-screen capture reads the root window (x11::X11Capture::full),
        // which shows every mapped window: the session must not draw there.
        const { assert!(!FULL_SCREEN_KEPT_OUT) };
    }

    #[test]
    fn one_surface_per_monitor_in_root_pixels() {
        assert_eq!(
            surfaces(&[
                [0.0, 0.0, 1920.0, 1080.0],
                [1920.0, 0.0, 2560.0, 1440.0],
                [0.0, 0.0, 0.0, 10.0]
            ]),
            vec![
                Surface {
                    bounds: [0.0, 0.0, 1920.0, 1080.0],
                    size: [1920, 1080],
                    scale: 1.0
                },
                Surface {
                    bounds: [1920.0, 0.0, 2560.0, 1440.0],
                    size: [2560, 1440],
                    scale: 1.0
                },
            ]
        );
    }

    #[test]
    fn pixels_go_in_the_servers_byte_order_and_requests_stay_small() {
        let px = [1u8, 2, 3, 4, 5, 6, 7, 8];
        assert_eq!(to_server_order(&px, false), px);
        assert_eq!(to_server_order(&px, true), [4, 3, 2, 1, 8, 7, 6, 5]);
        assert_eq!(rows_per_request(1920, 262_140), (262_140 - 24) / 7680);
        assert_eq!(rows_per_request(100_000, 1000), 1, "at least one row");
    }
}
