//! The command line both client binaries share.
//!
//! ```text
//! skydive-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..."]
//!                  [--mode dry-run|background|drive] [--private NAME] [--seconds N]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder): nothing on this machine is
//! captured or touched. Without `--fake` the OS backends are used once they
//! exist. A headless client denies every confirmation.

use std::time::{Duration, Instant};

use crate::backend::Backends;
use crate::fakes;
use crate::privacy::{CaptureScope, TargetBinding, WindowInfo, private_display};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, DisplayInfo, Mode, TaskUpdated};
use crate::session::{Client, ClientConfig, UserMonitor};
use crate::transport::{Transport, WsTransport};

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub mode: Mode,
    pub private: Option<String>,
    pub fake: bool,
    pub seconds: u64,
    /// The brain's session token. None: read the one a loopback brain
    /// publishes in ~/.skydive (crate::auth::session_token), and fail when
    /// there is none.
    pub session_token: Option<String>,
}

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        mode: Mode::DryRun,
        private: None,
        fake: false,
        seconds: 30,
        session_token: None,
    };
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        let mut value = || it.next().cloned().ok_or(format!("{flag} needs a value"));
        match flag.as_str() {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--mode" => a.mode = Mode::parse(&value()?).ok_or("mode is dry-run, background, guide or drive")?,
            "--private" => a.private = Some(value()?),
            "--seconds" => a.seconds = value()?.parse().map_err(|_| "seconds must be a number")?,
            "--fake" => a.fake = true,
            "--token-file" => {
                let path = value()?;
                let token = std::fs::read_to_string(&path).map_err(|e| format!("--token-file {path}: {e}"))?;
                let token = token.trim().to_string();
                if !crate::auth::valid_token(&token) {
                    return Err(format!("--token-file {path}: not a session token"));
                }
                a.session_token = Some(token);
            }
            "--help" | "-h" => return Err(USAGE.into()),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    // TODO(drive): drive stays refused until (1) a consent flow exists and
    // (2) the drive fixes from the #55 review have run on a real Windows
    // desktop: held keys left out of the modifier guard and released on Esc
    // twice, takeover, a cut-short SendInput and exit (plan::Held,
    // Input::release_all, Client's Drop); takeover firing while a batch runs
    // (Client::poll_user before every command); drive points and keys
    // refused outside the target in Private mode (keys::require_on_target).
    // All are built and tested with fakes; none has run on Windows yet.
    if a.mode == Mode::Drive {
        return Err("drive mode needs the app's consent flow, which this headless client does not have".into());
    }
    if a.text.as_ref().is_some_and(|text| text.trim().is_empty()) {
        return Err("--text needs a non-empty request".into());
    }
    Ok(a)
}

pub const USAGE: &str = "usage: --fake [--brain URL] [--token-file PATH] [--text TEXT] [--mode dry-run|background|guide] [--private NAME] [--seconds N]";

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const TASK_TIMEOUT: &str = "timed out before the task ended";
/// How often a running task samples the screen: the macOS client's 4 fps
/// cap. Only frames that changed, or a heartbeat (ClientConfig::heartbeat),
/// are encoded and sent (Client::capture_once).
pub const FRAME_INTERVAL: Duration = Duration::from_millis(250);
/// The longest one read from the brain waits.
const POLL: Duration = Duration::from_millis(100);

/// The binaries' exit code for a run: 0 when the task finished (or there was
/// no task, only a connection check), 1 with the reason on stderr otherwise.
/// Lines already went to stdout, so a failed task still shows its results.
pub fn exit_code(result: Result<(), String>) -> i32 {
    match result {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("error: {e}");
            1
        }
    }
}

pub fn main(client_name: &str, real: fn() -> Result<Backends, String>) -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let a = match parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    let backends = if a.fake {
        fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0
    } else {
        match real() {
            Ok(b) => b,
            Err(e) => {
                eprintln!("{e}");
                return 2;
            }
        }
    };
    exit_code(run_with_output(client_name, &a, backends, RunHooks::fake(), |line| {
        println!("{line}")
    }))
}

/// The display Private mode captures: the one showing most of the bound
/// app's top window. On Windows a window that is on no display is an error.
/// Elsewhere display 1 stands in until the window shows (B-R3): an X11
/// window counts as on screen only once it has painted after the redirect,
/// and the portal stream is one display.
fn select_private_display(
    windows_host: bool,
    target: TargetBinding,
    displays: &[DisplayInfo],
    windows: &[WindowInfo],
    name: &str,
) -> Result<u32, String> {
    match displays {
        [] if windows_host => Err("no display".into()),
        [] => Ok(1),
        [only] => Ok(only.id),
        many => match private_display(target, many, windows) {
            Some(id) => Ok(id),
            None if windows_host => Err(format!("no visible window of {name:?} on any display")),
            None => Ok(many[0].id),
        },
    }
}

/// What an OS binary adds to [`run`]: the real Private-mode target and the
/// user-input monitor (low-level hooks on Windows).
pub struct RunHooks {
    /// The app instance `--private NAME` binds to.
    pub target: TargetBinding,
    /// User input from the OS monitor. The session owns it and polls it
    /// between brain messages and before every command (Esc twice stops
    /// everything, other input takes over).
    pub user_events: UserMonitor,
}

impl RunHooks {
    /// The hooks of a `--fake` run: the fake target and no user input.
    pub fn fake() -> Self {
        RunHooks {
            target: FAKE_TARGET,
            user_events: Box::new(Vec::new),
        }
    }
}

/// Connect, send one request, answer the brain until the task ends or time is up.
/// A timeout or a task the brain stopped is an error; its lines are dropped
/// (the binaries use [`run_with_output`], which prints them first).
pub fn run(client_name: &str, a: &Args, backends: Backends) -> Result<Vec<String>, String> {
    run_with(client_name, a, backends, RunHooks::fake())
}

/// [`run`] with a real target and a user-input monitor.
pub fn run_with(client_name: &str, a: &Args, backends: Backends, hooks: RunHooks) -> Result<Vec<String>, String> {
    let mut lines = Vec::new();
    run_with_output(client_name, a, backends, hooks, |line| lines.push(line))?;
    Ok(lines)
}

/// [`run_with`] that hands each line to `output` as it comes, so command
/// results and replies stay visible even when the task fails.
pub fn run_with_output(
    client_name: &str,
    a: &Args,
    backends: Backends,
    hooks: RunHooks,
    mut output: impl FnMut(String),
) -> Result<(), String> {
    // Don't submit a task the client would abandon at once.
    if a.text.is_some() && a.seconds == 0 {
        return Err(TASK_TIMEOUT.into());
    }
    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = a.mode;
    if let Some(name) = &a.private {
        // Select once. Capture still checks the bound instance on every frame.
        let display = select_private_display(
            cfg.platform.as_deref() == Some("windows"),
            hooks.target,
            &backends.capture.displays(),
            &backends.capture.windows(),
            name,
        )?;
        cfg.scope = CaptureScope::Private {
            display,
            binding: hooks.target,
            name: name.clone(),
        };
    }
    // A brain on this machine publishes its session token; prove we know it
    // (crate::auth). No token for a loopback brain fails closed before
    // connecting. A brain elsewhere has no token here: no handshake.
    cfg.session_token = crate::auth::session_token(&a.brain, a.session_token.as_deref())?;
    let t = WsTransport::connect(&a.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, t, backends);
    c.set_user_monitor(hooks.user_events);
    let created = c.start(Duration::from_secs(5))?;
    output(format!("session {} with {}", created.session, created.brain));
    c.capture_once()?;
    let outcome = match &a.text {
        None => Ok(()), // a connection check
        Some(text) => {
            c.send_text(text)?;
            let start = Instant::now();
            wait_for_task(&mut c, Duration::from_secs(a.seconds), || start.elapsed())
        }
    };
    // Exit: let go of anything the agent still holds (the Drop does it too,
    // for error paths; this one reports what was released).
    let released = c.release_input();
    for r in &c.results {
        output(format!(
            "{} ok={} {}",
            r.cmd_id,
            r.ok,
            r.error.as_deref().unwrap_or_default()
        ));
    }
    for s in &c.said {
        output(format!("say: {s}"));
    }
    if c.stopped() {
        output("stopped: Esc pressed twice".into());
    }
    if !released.is_empty() {
        output(format!("released: {}", released.join(", ")));
    }
    outcome
}

/// Answer the brain until the task ends. `Ok` when it is done or the user
/// pressed Esc twice (their own stop, reported as a line); an error when the
/// brain stopped it or `budget` ran out. Polls take the remaining budget, so a
/// huge `--seconds` never overflows an `Instant`.
/// What a stopped task reports: the brain's reason when it sent one (T8.2).
fn stop_message(t: &TaskUpdated) -> String {
    match &t.ending {
        Some(e) if !e.reason.trim().is_empty() => format!("task stopped: {}", e.reason.trim()),
        _ => "task stopped".to_string(),
    }
}

fn wait_for_task<T: Transport>(
    c: &mut Client<T>,
    budget: Duration,
    mut elapsed: impl FnMut() -> Duration,
) -> Result<(), String> {
    let mut last_frame = Duration::ZERO;
    loop {
        let now = elapsed();
        let remaining = budget.saturating_sub(now);
        if remaining.is_zero() {
            break;
        }
        // Wake for the next frame on time instead of up to a poll late.
        let next_frame = (last_frame + FRAME_INTERVAL).saturating_sub(now);
        c.poll_user()?;
        if c.stopped() {
            return Ok(());
        }
        let event = c.pump(remaining.min(POLL).min(next_frame))?;
        if c.stopped() {
            return Ok(()); // Esc twice while a batch ran
        }
        if let Some(BrainEvent::TaskUpdated(t)) = event {
            match t.state.as_str() {
                "done" => return Ok(()),
                "stopped" => return Err(stop_message(&t)),
                _ => {}
            }
        }
        // A read can cross both the refresh interval and the task timeout.
        let now = elapsed();
        if now >= budget {
            break;
        }
        if now.saturating_sub(last_frame) >= FRAME_INTERVAL {
            c.capture_once()?;
            last_frame = elapsed();
        }
    }
    Err(TASK_TIMEOUT.into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn private_mode_picks_the_display_showing_the_app_on_every_platform() {
        let app = TargetBinding { pid: 42, start_time: 1 };
        let display = |id, x| DisplayInfo {
            id,
            width_pt: 1280.0,
            height_pt: 800.0,
            scale: 1.0,
            origin: [x, 0.0],
        };
        let two = [display(1, 0.0), display(2, 1280.0)];
        let on_second = [WindowInfo {
            owner: app,
            rect: [1400.0, 100.0, 600.0, 400.0],
            on_screen: true,
        }];
        let not_painted = [WindowInfo {
            owner: app,
            rect: [1400.0, 100.0, 600.0, 400.0],
            on_screen: false,
        }];
        for windows_host in [true, false] {
            // B-R3: Linux followed display 1 even with the app on display 2.
            assert_eq!(
                select_private_display(windows_host, app, &two, &on_second, "App"),
                Ok(2)
            );
            assert_eq!(select_private_display(windows_host, app, &two[..1], &[], "App"), Ok(1));
        }
        // Not shown yet: Windows refuses, Linux starts on display 1 as before.
        assert!(select_private_display(true, app, &two, &not_painted, "App").is_err());
        assert_eq!(select_private_display(false, app, &two, &not_painted, "App"), Ok(1));
        assert!(select_private_display(true, app, &[], &[], "App").is_err());
        assert_eq!(select_private_display(false, app, &[], &[], "App"), Ok(1));
    }

    #[test]
    fn refresh_only_while_the_task_is_pending() {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let check = |states: &[&str], seconds, expected, frames| {
            let (transport, mut brain) = mem_pair();
            let (backends, h) = fakes::backends(Some(FAKE_TARGET));
            let mut cfg = ClientConfig::new("test");
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding: FAKE_TARGET,
                name: "Fixture".into(),
            };
            let mut c = Client::new(cfg, transport, backends);
            let created = json!({"session": "s_1", "brain": "test"});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                .unwrap();
            c.start(Duration::from_secs(1)).unwrap();
            c.capture_once().unwrap();
            for (i, state) in states.iter().enumerate() {
                let task = json!({"task_id": 1, "state": state, "title": "test"});
                brain
                    .send_text(encode(ev::TASK_UPDATED, Some("s_1"), 1.0, i as u64 + 2, &task))
                    .unwrap();
            }
            // The first read reaches the one-second refresh boundary.
            let budget = Duration::from_secs(seconds);
            let mut clock = [0, 1, 1, 1].into_iter().map(Duration::from_secs);
            let outcome = wait_for_task(&mut c, budget, || clock.next().unwrap_or(budget));
            assert_eq!(outcome, expected);
            assert_eq!(*h.grabs.borrow(), frames);
            assert_eq!(h.ax_reads.borrow().len(), frames as usize);
        };
        check(&["done"], u64::MAX, Ok(()), 1);
        check(&["stopped"], 2, Err("task stopped".into()), 1);
        check(&["active"], 1, Err(TASK_TIMEOUT.into()), 1);
        check(&["active", "done"], 2, Ok(()), 2);
    }

    /// Frames grabbed, encoded and sent per minute while a task runs, on a
    /// static and on a changing fake screen. Real time (it measures the
    /// runner's cadence and the heartbeat): run with
    /// `cargo test -p skydive-client-core --lib frames_per_minute -- --ignored --nocapture`;
    /// SKYDIVE_FRAME_BENCH_SECONDS shortens it (default 60).
    #[test]
    #[ignore]
    fn frames_per_minute() {
        use crate::protocol::{encode, ev};
        use crate::transport::{Incoming, mem_pair};
        use serde_json::json;

        let secs = std::env::var("SKYDIVE_FRAME_BENCH_SECONDS")
            .ok()
            .and_then(|s| s.parse().ok())
            .unwrap_or(60);
        for screen in ["static", "changing"] {
            let (transport, mut brain) = mem_pair();
            let (backends, h) = fakes::backends(None);
            if screen == "static" {
                *h.screen.borrow_mut() = Some(fakes::fixture_pixels());
            }
            let mut c = Client::new(ClientConfig::new("bench"), transport, backends);
            let created = json!({"session": "s_1", "brain": "test"});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                .unwrap();
            c.start(Duration::from_secs(1)).unwrap();
            let start = Instant::now();
            c.capture_once().unwrap();
            let outcome = wait_for_task(&mut c, Duration::from_secs(secs), || start.elapsed());
            assert_eq!(outcome, Err(TASK_TIMEOUT.into()));
            let took = start.elapsed().as_secs_f64();
            let mut sent = 0u32;
            while let Ok(Some(m)) = brain.recv(Duration::ZERO) {
                sent += matches!(m, Incoming::Binary(_)) as u32;
            }
            let (grabs, encodes) = (*h.grabs.borrow(), *h.encodes.borrow());
            assert_eq!(encodes, sent, "every encoded frame went out");
            let per_min = |n: u32| n as f64 * 60.0 / took;
            println!(
                "{screen}: {took:.1}s, grabbed {grabs} ({:.1}/min), encoded and sent {sent} ({:.1}/min)",
                per_min(grabs),
                per_min(sent)
            );
        }
    }

    #[test]
    fn a_stopped_task_reports_the_brains_reason() {
        let task = |ending: serde_json::Value| -> TaskUpdated {
            let mut t = serde_json::json!({"task_id": 1, "state": "stopped", "title": "t"});
            if !ending.is_null() {
                t["ending"] = ending;
            }
            serde_json::from_value(t).unwrap()
        };
        assert_eq!(stop_message(&task(serde_json::Value::Null)), "task stopped");
        let timed_out = serde_json::json!({"status": "timeout", "reason": "Task exceeded its time limit"});
        assert_eq!(
            stop_message(&task(timed_out)),
            "task stopped: Task exceeded its time limit"
        );
        let blank = serde_json::json!({"status": "error", "reason": " "});
        assert_eq!(stop_message(&task(blank)), "task stopped");
    }

    #[test]
    fn a_loopback_brain_without_a_published_token_is_never_contacted() {
        // No brain publishes a token for port 1: the run stops before it
        // connects, instead of talking to whatever answers the port.
        let url = "ws://127.0.0.1:1/v1/session";
        let a = parse_args(&s(&["--fake", "--brain", url])).unwrap();
        let err = run("skydive-test/0.1", &a, fakes::backends(None).0).unwrap_err();
        assert_eq!(err, format!("no session token for {url}: is the brain running?"));
    }

    #[test]
    fn dry_run_is_the_default_and_drive_is_refused() {
        let a = parse_args(&s(&["--fake", "--text", "hi"])).unwrap();
        assert_eq!(
            (a.mode, a.fake, a.brain.as_str()),
            (Mode::DryRun, true, DEFAULT_BRAIN_URL)
        );
        assert!(parse_args(&s(&["--text", "  "])).is_err());
        assert!(parse_args(&s(&["--mode", "drive"])).is_err());
        assert!(parse_args(&s(&["--mode"])).is_err());
        assert!(parse_args(&s(&["--bogus"])).is_err());
        assert_eq!(
            parse_args(&s(&["--mode", "background", "--private", "FixtureApp"]))
                .unwrap()
                .private
                .as_deref(),
            Some("FixtureApp")
        );
    }
}
