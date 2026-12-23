//! The overlay's Windows decisions, pure (B-R5): the window styles, what its
//! window procedure answers, where each window goes and how thick it draws,
//! and whether the capture keeps it out. `win::overlay` makes the calls:
//! one layered window per monitor, drawn with UpdateLayeredWindow from the
//! core's premultiplied canvas (skydive_client_core::overlay).

use skydive_client_core::overlay::Surface;

/// WS_EX_LAYERED (per-pixel alpha), WS_EX_TRANSPARENT (clicks go through,
/// with LAYERED), WS_EX_TOPMOST, WS_EX_NOACTIVATE (never the foreground),
/// WS_EX_TOOLWINDOW (no taskbar button, not in Alt-Tab).
pub const WS_EX_LAYERED: u32 = 0x0008_0000;
pub const WS_EX_TRANSPARENT: u32 = 0x0000_0020;
pub const WS_EX_TOPMOST: u32 = 0x0000_0008;
pub const WS_EX_NOACTIVATE: u32 = 0x0800_0000;
pub const WS_EX_TOOLWINDOW: u32 = 0x0000_0080;
pub const EX_STYLE: u32 = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW;

/// SetWindowDisplayAffinity values. WDA_EXCLUDEFROMCAPTURE (Windows 10 2004
/// and later): shown on the monitor, absent from every capture, Windows
/// Graphics Capture included. WDA_MONITOR, which older Windows may apply
/// instead, would show the window as a black box in captures.
pub const WDA_NONE: u32 = 0x00;
pub const WDA_MONITOR: u32 = 0x01;
pub const WDA_EXCLUDEFROMCAPTURE: u32 = 0x11;

/// Window messages the overlay answers itself, and its answers.
pub const WM_NCHITTEST: u32 = 0x0084;
pub const WM_MOUSEACTIVATE: u32 = 0x0021;
pub const HTTRANSPARENT: isize = -1;
pub const MA_NOACTIVATE: isize = 3;

/// The window procedure's own answer to `msg`, None for the default one:
/// every hit test falls through to the window below, and a click never
/// activates it (WS_EX_TRANSPARENT and WS_EX_NOACTIVATE say so too).
pub fn answer(msg: u32) -> Option<isize> {
    match msg {
        WM_NCHITTEST => Some(HTTRANSPARENT),
        WM_MOUSEACTIVATE => Some(MA_NOACTIVATE),
        _ => None,
    }
}

/// Whether a window is out of every capture, by what
/// GetWindowDisplayAffinity reads back after WDA_EXCLUDEFROMCAPTURE was
/// set: exactly that value, nothing else (a failed read, WDA_MONITOR).
pub fn excluded(read_back: Option<u32>) -> bool {
    read_back == Some(WDA_EXCLUDEFROMCAPTURE)
}

/// Whether a full-screen capture keeps the overlay out: every one of its
/// windows is excluded. (A Private-mode capture reads only the target's
/// windows, so it keeps the overlay out whatever this says.)
pub fn full_screen_kept_out(read_backs: &[Option<u32>]) -> bool {
    !read_backs.is_empty() && read_backs.iter().all(|r| excluded(*r))
}

/// The affinity to leave on a window whose read-back was `read_back`: one
/// that is not excluded goes back to none, so it can never black out a
/// frame as WDA_MONITOR would.
pub fn settle(read_back: Option<u32>) -> Option<u32> {
    (!excluded(read_back)).then_some(WDA_NONE)
}

/// One overlay surface per monitor: `[left, top, right, bottom]` in physical
/// pixels (the client is per-monitor DPI aware, so global points are
/// physical pixels) and its effective DPI (96 at 100%; unknown: 96).
pub fn surfaces(monitors: &[([i32; 4], Option<u32>)]) -> Vec<Surface> {
    monitors
        .iter()
        .filter(|([l, t, r, b], _)| r > l && b > t)
        .map(|&([l, t, r, b], dpi)| Surface {
            bounds: [l as f64, t as f64, (r - l) as f64, (b - t) as f64],
            size: [(r - l) as u32, (b - t) as u32],
            scale: dpi.filter(|d| *d > 0).unwrap_or(96) as f64 / 96.0,
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::winlist::{self, RawWindow};

    #[test]
    fn the_overlay_window_never_takes_focus_or_input() {
        for flag in [
            WS_EX_LAYERED,
            WS_EX_TRANSPARENT,
            WS_EX_TOPMOST,
            WS_EX_NOACTIVATE,
            WS_EX_TOOLWINDOW,
        ] {
            assert_eq!(EX_STYLE & flag, flag);
        }
        assert_eq!(answer(WM_NCHITTEST), Some(HTTRANSPARENT));
        assert_eq!(answer(WM_MOUSEACTIVATE), Some(MA_NOACTIVATE));
        assert_eq!(answer(0x000F), None, "WM_PAINT: the default");
    }

    #[test]
    fn the_window_lists_see_it_as_click_through_and_see_through() {
        // EnumWindows reads these styles: a never-touch app under the
        // overlay is neither shielded from a click nor shown in the frame.
        let overlay = RawWindow {
            hwnd: 7,
            pid: 1,
            visible: true,
            bounds: [0, 0, 1920, 1080],
            class: "SkyDiveOverlay".into(),
            layered: EX_STYLE & WS_EX_LAYERED != 0,
            transparent: EX_STYLE & WS_EX_TRANSPARENT != 0,
            ..Default::default()
        };
        let stack = winlist::app_windows(&[overlay], &|_| None);
        assert!(stack[0].click_through && !stack[0].opaque);
    }

    #[test]
    fn only_a_confirmed_exclusion_keeps_the_full_screen_capture_clear() {
        assert!(excluded(Some(WDA_EXCLUDEFROMCAPTURE)));
        for r in [None, Some(WDA_NONE), Some(WDA_MONITOR)] {
            assert!(!excluded(r), "{r:?}");
            assert_eq!(settle(r), Some(WDA_NONE), "{r:?}: never left as a black box");
        }
        assert_eq!(settle(Some(WDA_EXCLUDEFROMCAPTURE)), None);
        assert!(full_screen_kept_out(&[Some(0x11), Some(0x11)]));
        assert!(
            !full_screen_kept_out(&[Some(0x11), Some(WDA_MONITOR)]),
            "one monitor's window would show"
        );
        assert!(!full_screen_kept_out(&[]));
    }

    #[test]
    fn one_surface_per_monitor_in_physical_pixels_with_its_scaling() {
        let s = surfaces(&[
            ([0, 0, 1920, 1080], Some(96)),
            ([1920, -200, 4800, 1420], Some(144)),
            ([0, 0, 0, 0], Some(96)),
            ([-1280, 0, 0, 1024], None),
        ]);
        assert_eq!(
            s,
            vec![
                Surface {
                    bounds: [0.0, 0.0, 1920.0, 1080.0],
                    size: [1920, 1080],
                    scale: 1.0
                },
                Surface {
                    bounds: [1920.0, -200.0, 2880.0, 1620.0],
                    size: [2880, 1620],
                    scale: 1.5
                },
                Surface {
                    bounds: [-1280.0, 0.0, 1280.0, 1024.0],
                    size: [1280, 1024],
                    scale: 1.0
                },
            ]
        );
    }
}
