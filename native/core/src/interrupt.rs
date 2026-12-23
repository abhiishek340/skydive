//! Ctrl-C (and the terminal closing) as a clean stop.
//!
//! The first Ctrl-C, SIGTERM or SIGHUP (Windows: Ctrl-C, Ctrl-Break, the
//! console closing) only sets a flag. The runner sees it within one poll,
//! stops everything as Esc twice does (held input released, the brain told
//! with `computer.input.nack` scope `escape`) and exits with 130. A second
//! one exits at once, for a run stuck in a call that does not return.
//!
//! No dependency: the handlers are the C library's `signal` and Win32
//! `SetConsoleCtrlHandler`, which std already links. The handler body only
//! touches atomics (async-signal-safe) and `_exit`.

use std::sync::Once;
use std::sync::atomic::{AtomicU32, Ordering};

static REQUESTS: AtomicU32 = AtomicU32::new(0);
static INSTALL: Once = Once::new();

/// The exit code of a forced exit (a second Ctrl-C).
pub const FORCED_EXIT: i32 = 130;

/// Whether the user asked to stop since the last [`reset`].
pub fn requested() -> bool {
    REQUESTS.load(Ordering::SeqCst) > 0
}

/// Note one stop request. Returns true when it is the second: exit now.
pub fn note() -> bool {
    REQUESTS.fetch_add(1, Ordering::SeqCst) >= 1
}

/// Forget earlier requests (tests).
pub fn reset() {
    REQUESTS.store(0, Ordering::SeqCst);
}

/// Route Ctrl-C to [`note`] for the rest of the process. Idempotent.
pub fn install() {
    INSTALL.call_once(os::install);
}

#[cfg(unix)]
mod os {
    use std::ffi::c_int;

    const SIGHUP: c_int = 1;
    const SIGINT: c_int = 2;
    const SIGTERM: c_int = 15;

    unsafe extern "C" {
        fn signal(sig: c_int, handler: extern "C" fn(c_int)) -> usize;
        fn _exit(code: c_int) -> !;
    }

    extern "C" fn on_signal(_sig: c_int) {
        if super::note() {
            // SAFETY: _exit is async-signal-safe; nothing else runs here.
            unsafe { _exit(super::FORCED_EXIT) }
        }
    }

    pub fn install() {
        for sig in [SIGINT, SIGTERM, SIGHUP] {
            // SAFETY: the handler only uses atomics and _exit. glibc and the
            // BSDs keep a `signal` handler installed after it runs.
            unsafe {
                signal(sig, on_signal);
            }
        }
    }
}

#[cfg(windows)]
mod os {
    type Handler = unsafe extern "system" fn(u32) -> i32;

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn SetConsoleCtrlHandler(handler: Option<Handler>, add: i32) -> i32;
    }

    const CTRL_BREAK_EVENT: u32 = 1;

    /// Runs on a thread of its own, so it may wait.
    unsafe extern "system" fn on_ctrl(kind: u32) -> i32 {
        if super::note() {
            std::process::exit(super::FORCED_EXIT);
        }
        if kind > CTRL_BREAK_EVENT {
            // The console is closing (or the user logs off): Windows ends the
            // process when this returns. Give the runner time to release
            // input and tell the brain; it exits the process itself.
            std::thread::sleep(std::time::Duration::from_secs(3));
        }
        1
    }

    pub fn install() {
        // SAFETY: registers a plain function; it touches atomics only.
        unsafe {
            SetConsoleCtrlHandler(Some(on_ctrl), 1);
        }
    }
}

#[cfg(not(any(unix, windows)))]
mod os {
    pub fn install() {}
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_second_request_forces_the_exit() {
        reset();
        assert!(!requested());
        assert!(!note(), "the first one asks for a clean stop");
        assert!(requested());
        assert!(note(), "the second one exits at once");
        reset();
        assert!(!requested());
        install();
        install(); // idempotent
    }
}
