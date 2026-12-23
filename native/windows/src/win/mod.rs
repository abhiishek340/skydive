//! The real Windows backends. Compiled on Windows only; every decision they
//! make lives in the OS-neutral modules next to this one, tested on any OS.

pub mod ax;
pub mod capture;
pub mod input;
pub mod jpeg;
pub mod monitor;
pub mod open;
pub mod overlay;
pub mod probe;

use skydive_client_core::backend::{Backends, Overlay};
use skydive_client_core::privacy::TargetBinding;
use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx};
use windows::Win32::UI::HiDpi::{DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetProcessDpiAwarenessContext};

use crate::winlist;

/// Once per process, on the thread that runs the session: per-monitor DPI
/// awareness (every coordinate is a physical pixel) and a COM apartment.
pub fn init() -> Result<(), String> {
    // SAFETY: process-wide settings, called before any window or COM object.
    unsafe {
        // Fails when already set (by a manifest): fine either way.
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let hr = CoInitializeEx(None, COINIT_MULTITHREADED);
        if hr.is_err() {
            return Err(format!("COM: {}", windows::core::Error::from(hr)));
        }
    }
    Ok(())
}

/// The app instance for `--private NAME`: the process of the topmost visible
/// window whose executable is NAME.exe, with the app's name (its exe stem).
pub fn find_target(name: &str) -> Result<(TargetBinding, String), String> {
    winlist::find_target(&probe::windows(), name, &probe::image_path)
}

/// Capture, UI Automation, input, the process probe, `open` and the overlay. `target` is the
/// bound instance in Private mode; None for full screen.
pub fn backends(target: Option<TargetBinding>) -> Result<Backends, String> {
    Ok(Backends {
        capture: Box::new(capture::WinCapture::new(target)?),
        ax: Box::new(ax::WinAx::new()?),
        input: Box::new(input::WinInput::default()),
        probe: Box::new(probe::WinProbe),
        open: Some(Box::new(crate::open::WinOpener::new(
            Box::new(open::System),
            Box::new(open::ShellExecute),
        ))),
        front: Some(Box::new(probe::WinForeground)),
        // EnumWindows lists every top-level window with its z-order: the
        // client declares `never_touch`, blacks those apps out and refuses
        // input aimed at them.
        windows: Some(Box::new(probe::WinWindows)),
        // Layered click-through windows excluded from capture (B-R5). None
        // when they cannot be made: points and ink then show nothing, as
        // before, and the brain tells the planner to answer in words.
        overlay: overlay::start().ok().map(|o| Box::new(o) as Box<dyn Overlay>),
    })
}
