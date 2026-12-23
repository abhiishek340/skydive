//! SkyDive client for Windows.
//!
//! The session, protocol, safety and privacy rules come from
//! `skydive-client-core`. This crate adds the Windows backends:
//!
//! - capture: Windows.Graphics.Capture. Full screen (the default): one
//!   monitor item. Private mode (opt-in): one item per top-level window of
//!   the bound process (pid plus creation time), composited on black; no
//!   window, no frame ([`frame`], [`winlist`], `win::capture`).
//! - accessibility: UI Automation, one cache request on the target's own
//!   windows; password fields are never read ([`uia`], `win::ax`).
//! - input: UIA patterns (Invoke, Toggle, Select, Value, SetFocus) for
//!   element lines and posted window messages for raw lines in background
//!   mode, never moving the pointer ([`background`]); SendInput tagged with
//!   EVENT_TAG only in drive mode, refused while a modifier is held ([`keys`]).
//! - user monitor: low-level keyboard and mouse hooks; Esc twice stops
//!   everything, user input takes over ([`hooks`], `win::monitor`).
//! - overlay: `point` and the v1 ink lines on a layered, click-through,
//!   topmost window per monitor that never activates, excluded from capture
//!   (WDA_EXCLUDEFROMCAPTURE) ([`overlay`], `win::overlay`).
//!
//! Everything that decides something is OS-neutral and tested on any OS.
//! The `win` module only calls the Windows APIs and is compiled on Windows
//! (checked from a Mac with `make check-windows`).

pub mod background;
pub mod frame;
pub mod hooks;
pub mod keys;
pub mod open;
pub mod overlay;
pub mod uia;
pub mod winlist;

#[cfg(windows)]
pub mod win;

use skydive_client_core::cli::Failure;
use skydive_client_core::runner::{self, Args, Outcome};
#[cfg(windows)]
use skydive_client_core::runner::{FAKE_TARGET, RunHooks};

pub const CLIENT_NAME: &str = "skydive-windows/0.1";

/// Shown before the first frame: what is shared, with whom, and how to stop.
pub fn disclosure(a: &Args) -> String {
    let what = match &a.private {
        Some(name) => format!("only the windows of {name} (Private mode)"),
        None if a.all_displays => "the full screen of every display, in one picture".into(),
        None => "your full screen (display 1)".into(),
    };
    format!(
        "SkyDive is sharing {what} with the brain at {} until this run ends. \
         Windows draws a yellow border around what is shared. Press Esc twice or Ctrl-C to stop everything. \
         Esc twice may not reach SkyDive while a window running as administrator has focus; \
         click another window first, or press Ctrl-C here.",
        a.brain
    )
}

/// The binary: `--fake` runs the fake backends on any OS; otherwise the real
/// Windows backends (Windows only). Returns the exit code (core `cli::Exit`).
pub fn main() -> i32 {
    runner::program_main(CLIENT_NAME, env!("CARGO_PKG_VERSION"), disclosure, real)
}

/// A Windows backend that could not start, with what to do about it.
pub fn setup_failure(message: String) -> Failure {
    let m = message.as_str();
    let hint = if m.starts_with("no visible window of an app named") || m.starts_with("no visible window of") {
        "start the app and keep its window visible (not minimized), then run this again"
    } else if m.contains("Windows.Graphics.Capture is not supported") {
        "screen capture needs Windows 10 version 1903 or later"
    } else if m.starts_with("monitor:") {
        "Esc twice needs keyboard hooks: run it from your own desktop session, not a service"
    } else if m.starts_with("COM:") || m.starts_with("uia") {
        "UI Automation could not start: open a new terminal and run this again"
    } else if m.starts_with("capture:") {
        "the screen could not be captured: check that a monitor is on and unlocked"
    } else if m.contains("Windows only") {
        "run it on Windows, or add --fake to try the client here"
    } else {
        "run again with --verbose for details, or add --fake to try the client without this screen"
    };
    Failure::setup(message).with_hint(hint)
}

#[cfg(windows)]
fn real(a: &Args, output: &mut dyn FnMut(String)) -> Result<Outcome, Failure> {
    win::init().map_err(setup_failure)?;
    let target = a
        .private
        .as_deref()
        .map(win::find_target)
        .transpose()
        .map_err(setup_failure)?;
    let (target, target_name) = target.unzip();
    let backends = win::backends(target).map_err(setup_failure)?;
    let monitor = win::monitor::Monitor::start().map_err(setup_failure)?;
    // The target is unused without --private (full screen binds nothing).
    // The session reports it by its exe stem, not as typed (P-32).
    // The session owns the monitor; the hooks come off when it ends.
    let hooks = RunHooks::real(
        target.unwrap_or(FAKE_TARGET),
        target_name,
        Box::new(move || monitor.drain()),
    );
    runner::run_with_output(CLIENT_NAME, a, backends, hooks, output)
}

#[cfg(not(windows))]
fn real(_: &Args, _: &mut dyn FnMut(String)) -> Result<Outcome, Failure> {
    Err(setup_failure(
        "the real Windows backends run on Windows only; use --fake here".into(),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_disclosure_names_what_is_shared() {
        let full = runner::parse_args(&["--fake".to_string()]).unwrap();
        assert!(disclosure(&full).contains("full screen"));
        assert!(disclosure(&full).contains("Esc twice"));
        assert!(
            disclosure(&full).contains("running as administrator has focus"),
            "the hooks' known gap is said"
        );
        let private = runner::parse_args(&["--private".to_string(), "notepad".to_string()]).unwrap();
        assert!(disclosure(&private).contains("only the windows of notepad"));
        let all = runner::parse_args(&["--all-displays".to_string()]).unwrap();
        assert!(disclosure(&all).contains("every display"), "{}", disclosure(&all));
        assert!(!disclosure(&full).contains("every display"));
    }

    #[test]
    fn real_backends_say_where_they_run() {
        #[cfg(not(windows))]
        {
            let f = real(&runner::parse_args(&[]).unwrap(), &mut |_| {}).unwrap_err();
            assert!(f.message.contains("Windows only") && f.hint.unwrap().contains("--fake"));
        }
    }

    #[test]
    fn every_setup_failure_says_what_to_do() {
        let cases = [
            (
                "no visible window of an app named \"notepad\"; start it first",
                "not minimized",
            ),
            ("no visible window of \"notepad\" on any display", "not minimized"),
            (
                "capture: Windows.Graphics.Capture is not supported here (Windows 10 1903 or later)",
                "1903",
            ),
            ("monitor: cannot install the low-level hooks", "hooks"),
            ("COM: 0x80004005", "UI Automation"),
            ("capture: no monitor", "monitor"),
            (
                "the real Windows backends run on Windows only; use --fake here",
                "--fake",
            ),
            ("something new", "--verbose"),
        ];
        for (message, hint) in cases {
            let f = setup_failure(message.into());
            assert_eq!(f.exit, skydive_client_core::cli::Exit::Setup);
            assert!(f.hint.as_deref().unwrap().contains(hint), "{message}: {:?}", f.hint);
        }
    }
}
