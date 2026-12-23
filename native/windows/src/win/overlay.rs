//! The overlay's Win32 calls (B-R5): one layered, click-through, topmost
//! window per monitor that never activates, excluded from capture with
//! SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE), drawn with
//! UpdateLayeredWindow from the core's premultiplied BGRA canvas. Everything
//! it decides is in `crate::overlay` and the core's `overlay`, tested on any
//! OS. It runs on its own thread (core `ThreadOverlay`), which owns the
//! windows and handles their messages.

use std::ffi::c_void;

use skydive_client_core::overlay::{Canvas, PixelRect, Screen, Surface, ThreadOverlay};
use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, POINT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    AC_SRC_ALPHA, AC_SRC_OVER, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION, CreateCompatibleDC,
    CreateDIBSection, DIB_RGB_COLORS, DeleteDC, DeleteObject, HBITMAP, HDC, HGDIOBJ, SelectObject,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::HiDpi::{
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, GetDpiForMonitor, MDT_EFFECTIVE_DPI, SetThreadDpiAwarenessContext,
};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetWindowDisplayAffinity, HWND_TOPMOST, MSG,
    PM_REMOVE, PeekMessageW, RegisterClassExW, SW_HIDE, SW_SHOWNOACTIVATE, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
    SetWindowDisplayAffinity, SetWindowPos, ShowWindow, TranslateMessage, ULW_ALPHA, WINDOW_DISPLAY_AFFINITY,
    WINDOW_EX_STYLE, WNDCLASSEXW, WS_POPUP,
};
use windows::core::w;

use super::capture;
use crate::overlay;

unsafe extern "system" fn wndproc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    match overlay::answer(msg) {
        Some(v) => LRESULT(v),
        // SAFETY: the default procedure for our own window's message.
        None => unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) },
    }
}

/// One overlay window and the bitmap it is drawn from.
struct Win {
    hwnd: HWND,
    dc: HDC,
    bitmap: HBITMAP,
    old: HGDIOBJ,
    bits: *mut u8,
    surface: Surface,
    origin: [i32; 2],
    shown: bool,
}

impl Win {
    /// Create the window over `rect` (physical pixels), set its capture
    /// exclusion, and read it back (`crate::overlay::excluded`).
    fn new(instance: HINSTANCE, rect: [i32; 4], surface: Surface) -> Result<(Win, Option<u32>), String> {
        let [l, t, r, b] = rect;
        let (w, h) = (r - l, b - t);
        // SAFETY: a window of our own class on this thread, a DIB section
        // of exactly w x h 32-bit pixels selected into our own memory DC.
        unsafe {
            let hwnd = CreateWindowExW(
                WINDOW_EX_STYLE(overlay::EX_STYLE),
                w!("SkyDiveOverlay"),
                w!("SkyDive overlay"),
                WS_POPUP,
                l,
                t,
                w,
                h,
                None,
                None,
                Some(instance),
                None,
            )
            .map_err(|e| format!("overlay: window: {e}"))?;
            let _ = SetWindowDisplayAffinity(hwnd, WINDOW_DISPLAY_AFFINITY(overlay::WDA_EXCLUDEFROMCAPTURE));
            let mut read = 0u32;
            let read_back = GetWindowDisplayAffinity(hwnd, &mut read).ok().map(|_| read);
            if let Some(none) = overlay::settle(read_back) {
                let _ = SetWindowDisplayAffinity(hwnd, WINDOW_DISPLAY_AFFINITY(none));
            }
            let info = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: w,
                    biHeight: -h, // top-down rows, as the canvas
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let dc = CreateCompatibleDC(None);
            let mut bits: *mut c_void = std::ptr::null_mut();
            let bitmap = match CreateDIBSection(Some(dc), &info, DIB_RGB_COLORS, &mut bits, None, 0) {
                Ok(b) if !bits.is_null() => b,
                other => {
                    if let Ok(b) = other {
                        let _ = DeleteObject(b.into());
                    }
                    let _ = DeleteDC(dc);
                    let _ = DestroyWindow(hwnd);
                    return Err("overlay: no bitmap".into());
                }
            };
            let old = SelectObject(dc, bitmap.into());
            Ok((
                Win {
                    hwnd,
                    dc,
                    bitmap,
                    old,
                    bits: bits as *mut u8,
                    surface,
                    origin: [l, t],
                    shown: false,
                },
                read_back,
            ))
        }
    }

    fn present(&mut self, canvas: &Canvas, dirty: PixelRect) -> Result<(), String> {
        let [w, h] = self.surface.size;
        if canvas.width != w || canvas.height != h {
            return Err("overlay: canvas size differs from its window".into());
        }
        let stride = w as usize * 4;
        let rows = dirty[1].min(h) as usize..(dirty[1] + dirty[3]).min(h) as usize;
        let cols = (dirty[0].min(w) as usize * 4)..((dirty[0] + dirty[2]).min(w) as usize * 4);
        // SAFETY: `bits` holds w * h * 4 bytes (the DIB section made for
        // this size); rows and columns are clamped to it.
        let bits = unsafe { std::slice::from_raw_parts_mut(self.bits, stride * h as usize) };
        for y in rows {
            let o = y * stride;
            bits[o + cols.start..o + cols.end].copy_from_slice(&canvas.data[o + cols.start..o + cols.end]);
        }
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: 255,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };
        let at = POINT {
            x: self.origin[0],
            y: self.origin[1],
        };
        let size = SIZE {
            cx: w as i32,
            cy: h as i32,
        };
        let from = POINT { x: 0, y: 0 };
        // SAFETY: our own layered window, memory DC and in-scope structs.
        unsafe {
            windows::Win32::UI::WindowsAndMessaging::UpdateLayeredWindow(
                self.hwnd,
                None,
                Some(&at),
                Some(&size),
                Some(self.dc),
                Some(&from),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            )
            .map_err(|e| format!("overlay: draw: {e}"))?;
            if !self.shown {
                let _ = ShowWindow(self.hwnd, SW_SHOWNOACTIVATE);
                self.shown = true;
            }
            // Above windows that went topmost since, never activated.
            let _ = SetWindowPos(
                self.hwnd,
                Some(HWND_TOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
        Ok(())
    }

    fn hide(&mut self) {
        if self.shown {
            // SAFETY: our own window.
            unsafe {
                let _ = ShowWindow(self.hwnd, SW_HIDE);
            }
            self.shown = false;
        }
    }
}

impl Drop for Win {
    fn drop(&mut self) {
        // SAFETY: our own objects, released once.
        unsafe {
            SelectObject(self.dc, self.old);
            let _ = DeleteObject(self.bitmap.into());
            let _ = DeleteDC(self.dc);
            let _ = DestroyWindow(self.hwnd);
        }
    }
}

/// The monitors as `[left, top, right, bottom]` with their effective DPI.
fn monitors() -> Vec<([i32; 4], Option<u32>)> {
    capture::monitors()
        .into_iter()
        .map(|m| {
            let (mut x, mut y) = (0u32, 0u32);
            // SAFETY: a monitor handle from the enumeration, out pointers in scope.
            let dpi = unsafe { GetDpiForMonitor(m.handle, MDT_EFFECTIVE_DPI, &mut x, &mut y) }
                .ok()
                .map(|_| x);
            (m.rect, dpi)
        })
        .collect()
}

pub struct WinScreen {
    instance: HINSTANCE,
    wins: Vec<Win>,
    /// A full-screen capture was said to keep the overlay out: a window
    /// whose exclusion did not hold is never shown.
    must_exclude: bool,
}

impl WinScreen {
    fn new() -> Result<(WinScreen, bool), String> {
        // SAFETY: registers our window class once per process (a second
        // registration fails harmlessly) and sets this thread's DPI awareness.
        let instance = unsafe {
            let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            let instance: HINSTANCE = GetModuleHandleW(None).map_err(|e| format!("overlay: {e}"))?.into();
            let class = WNDCLASSEXW {
                cbSize: size_of::<WNDCLASSEXW>() as u32,
                lpfnWndProc: Some(wndproc),
                hInstance: instance,
                lpszClassName: w!("SkyDiveOverlay"),
                ..Default::default()
            };
            RegisterClassExW(&class);
            instance
        };
        let mut screen = WinScreen {
            instance,
            wins: Vec::new(),
            must_exclude: false,
        };
        let read_backs = screen.build();
        if screen.wins.is_empty() {
            return Err("overlay: no monitor".into());
        }
        let kept_out = overlay::full_screen_kept_out(&read_backs);
        screen.must_exclude = kept_out;
        Ok((screen, kept_out))
    }

    /// One window per monitor now; returns each one's affinity read-back.
    fn build(&mut self) -> Vec<Option<u32>> {
        self.wins.clear();
        let monitors = monitors();
        let surfaces = overlay::surfaces(&monitors);
        let rects = monitors.iter().map(|(r, _)| *r).filter(|[l, t, r, b]| r > l && b > t);
        let mut read_backs = Vec::new();
        for (rect, surface) in rects.zip(surfaces) {
            if let Ok((win, read_back)) = Win::new(self.instance, rect, surface) {
                read_backs.push(read_back);
                if self.must_exclude && !overlay::excluded(read_back) {
                    continue;
                }
                self.wins.push(win);
            }
        }
        read_backs
    }
}

impl Screen for WinScreen {
    fn surfaces(&mut self) -> Vec<Surface> {
        let now = overlay::surfaces(&monitors());
        let current: Vec<Surface> = self.wins.iter().map(|w| w.surface).collect();
        if now != current || self.wins.is_empty() {
            self.build();
        }
        self.wins.iter().map(|w| w.surface).collect()
    }

    fn present(&mut self, i: usize, canvas: &Canvas, dirty: PixelRect) -> Result<(), String> {
        self.wins
            .get_mut(i)
            .ok_or("overlay: no such window")?
            .present(canvas, dirty)
    }

    fn hide(&mut self, i: usize) {
        if let Some(w) = self.wins.get_mut(i) {
            w.hide();
        }
    }

    fn pump(&mut self) {
        let mut msg = MSG::default();
        // SAFETY: this thread's own message queue.
        unsafe {
            while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
    }
}

/// Start the overlay thread. Full screen keeps it out of the frames only
/// where every window's exclusion held; Private mode always does.
pub fn start() -> Result<ThreadOverlay, String> {
    ThreadOverlay::spawn(WinScreen::new)
}
