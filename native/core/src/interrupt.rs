//! Ctrl-C (and the terminal closing) as a clean stop.
//!
//! The first Ctrl-C, SIGTERM or SIGHUP (Windows: Ctrl-C, Ctrl-Break, the
//! console closing, logoff or shutdown) only sets a flag, and which one came
//! first, so the run says why it stopped. The runner sees it within one poll,
//! stops everything as Esc twice does (held input released, the brain told
//! with `computer.input.nack` scope `escape`) and exits with 130. A second
//! one exits at once, for a run stuck in a call that does not return.
//!
//! No dependency: the handlers are the C library's `signal` and Win32
//! `SetConsoleCtrlHandler`, which std already links. The handler body only
//! touches atomics (async-signal-safe) and `_exit`.

use std::sync::Once;
use std::sync::atomic::{AtomicU8, AtomicU32, Ordering};

static REQUESTS: AtomicU32 = AtomicU32::new(0);
/// The first request's [`Signal`] (its `code`), 0 for none.
static FIRST: AtomicU8 = AtomicU8::new(0);
static INSTALL: Once = Once::new();

/// What asked the run to stop.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Signal {
    /// Ctrl-C (SIGINT; on Windows also Ctrl-Break).
    CtrlC,
    /// The terminal closed (SIGHUP; the Windows console closing).
    Hangup,
    /// Another program asked it to stop (SIGTERM; Windows logoff or shutdown).
    Terminate,
}

impl Signal {
    const ALL: [Signal; 3] = [Signal::CtrlC, Signal::Hangup, Signal::Terminate];

    fn code(self) -> u8 {
        match self {
            Signal::CtrlC => 1,
            Signal::Hangup => 2,
            Signal::Terminate => 3,
        }
    }

    /// Why the run stopped, after "stopped: ".
    pub fn reason(self) -> &'static str {
        match self {
            Signal::CtrlC => "you pressed Ctrl-C",
            Signal::Hangup => "the terminal closed",
            Signal::Terminate => "asked to stop",
        }
    }
}

/// The exit code of a forced exit (a second Ctrl-C).
pub const FORCED_EXIT: i32 = 130;

/// Whether the user asked to stop since the last [`reset`].
pub fn requested() -> bool {
    REQUESTS.load(Ordering::SeqCst) > 0
}

/// What asked first since the last [`reset`], if anything did.
pub fn signal() -> Option<Signal> {
    let code = FIRST.load(Ordering::SeqCst);
    Signal::ALL.into_iter().find(|s| s.code() == code)
}

/// Note one Ctrl-C. Returns true when it is the second request: exit now.
pub fn note() -> bool {
    note_signal(Signal::CtrlC)
}

/// Note one stop request. Returns true when it is the second: exit now.
/// Only atomics: safe in a signal handler.
pub fn note_signal(by: Signal) -> bool {
    let _ = FIRST.compare_exchange(0, by.code(), Ordering::SeqCst, Ordering::SeqCst);
    REQUESTS.fetch_add(1, Ordering::SeqCst) >= 1
}

/// Forget earlier requests (tests).
pub fn reset() {
    REQUESTS.store(0, Ordering::SeqCst);
    FIRST.store(0, Ordering::SeqCst);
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

    extern "C" fn on_signal(sig: c_int) {
        let by = match sig {
            SIGHUP => super::Signal::Hangup,
            SIGTERM => super::Signal::Terminate,
            _ => super::Signal::CtrlC,
        };
        if super::note_signal(by) {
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
    const CTRL_CLOSE_EVENT: u32 = 2;

    /// Runs on a thread of its own, so it may wait.
    unsafe extern "system" fn on_ctrl(kind: u32) -> i32 {
        let by = match kind {
            0 | CTRL_BREAK_EVENT => super::Signal::CtrlC,
            CTRL_CLOSE_EVENT => super::Signal::Hangup,
            _ => super::Signal::Terminate, // logoff, shutdown
        };
        if super::note_signal(by) {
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

    #[test]
    fn the_first_request_says_what_asked() {
        reset();
        assert_eq!(signal(), None);
        assert!(!note_signal(Signal::Terminate));
        assert!(note_signal(Signal::CtrlC), "the second one exits at once");
        assert_eq!(signal(), Some(Signal::Terminate), "the first one says why");
        reset();
        assert_eq!(signal(), None);
        note_signal(Signal::Hangup);
        assert_eq!(signal(), Some(Signal::Hangup));
        reset();
        note();
        assert_eq!(signal(), Some(Signal::CtrlC));
        reset();
        assert_eq!(Signal::Hangup.reason(), "the terminal closed");
        assert_eq!(Signal::Terminate.reason(), "asked to stop");
        assert_eq!(Signal::CtrlC.reason(), "you pressed Ctrl-C");
    }
}
