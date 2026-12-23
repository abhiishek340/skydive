//! The command line both client binaries share: flags, the run, its status
//! lines and its exit code. `--help` text, status-line wording, error hints
//! and exit codes are in [`crate::cli`].
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder): nothing on this machine is
//! captured or touched. A headless client denies every confirmation.
//!
//! If the brain stops or restarts mid-run, the run ends (exit 3) after
//! letting go of held input; it does not reconnect, because the task lived in
//! the old brain and a new brain run has a new session token. Run the request
//! again once the brain is back.

use std::collections::HashMap;
use std::io::Write;
use std::time::{Duration, Instant};

use crate::backend::Backends;
use crate::cli::{self, Exit, Failure};
use crate::fakes;
use crate::interrupt::{self, Signal};
use crate::privacy::{CaptureScope, TargetBinding, WindowInfo, private_display};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, DisplayInfo, Mode};
use crate::session::{Client, ClientConfig, UserMonitor};
use crate::transport::{Transport, WsTransport};

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub mode: Mode,
    pub private: Option<String>,
    /// `--all-displays`: every display in one frame, as they are arranged
    /// (full screen only; crate::displays).
    pub all_displays: bool,
    pub fake: bool,
    pub seconds: u64,
    /// The brain's session token. None: read the one a loopback brain
    /// publishes in ~/.skydive (crate::auth::session_token), and fail when
    /// there is none.
    pub session_token: Option<String>,
    /// Also print each step, the brain's labels and local notes.
    pub verbose: bool,
}

impl Default for Args {
    fn default() -> Self {
        Args {
            brain: DEFAULT_BRAIN_URL.into(),
            text: None,
            mode: Mode::DryRun,
            private: None,
            all_displays: false,
            fake: false,
            seconds: DEFAULT_SECONDS,
            session_token: None,
            verbose: false,
        }
    }
}

/// `--seconds` when not given.
pub const DEFAULT_SECONDS: u64 = 30;

/// What the command line asks for.
#[derive(Debug, Clone, PartialEq)]
pub enum Parsed {
    Run(Args),
    Help,
    Version,
}

/// Parse the flags (after the program name). `--flag=value` works too.
pub fn parse(args: &[String]) -> Result<Parsed, Failure> {
    let mut a = Args::default();
    let mut it = args.iter();
    while let Some(arg) = it.next() {
        let (flag, inline) = match arg.split_once('=') {
            Some((f, v)) if f.starts_with("--") => (f, Some(v.to_string())),
            _ => (arg.as_str(), None),
        };
        let mut value = || {
            inline
                .clone()
                .or_else(|| it.next().cloned())
                .ok_or_else(|| Failure::usage(format!("{flag} needs a value")))
        };
        match flag {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--mode" => {
                let m = value()?;
                a.mode = Mode::parse(&m)
                    .ok_or_else(|| Failure::usage(format!("--mode is dry-run, background or guide, not {m:?}")))?;
            }
            "--private" => a.private = Some(value()?),
            "--seconds" => {
                let n = value()?;
                a.seconds = n
                    .parse()
                    .map_err(|_| Failure::usage(format!("--seconds takes a whole number of seconds, not {n:?}")))?;
            }
            "--token-file" => a.session_token = Some(read_token_file(&value()?)?),
            "--all-displays" if inline.is_none() => a.all_displays = true,
            "--fake" if inline.is_none() => a.fake = true,
            "--verbose" | "-v" if inline.is_none() => a.verbose = true,
            "--help" | "-h" if inline.is_none() => return Ok(Parsed::Help),
            "--version" | "-V" if inline.is_none() => return Ok(Parsed::Version),
            other if other.starts_with('-') => return Err(Failure::usage(format!("unknown flag {arg}"))),
            _ => {
                return Err(Failure::usage(format!("unexpected argument {arg:?}"))
                    .with_hint(format!("put the request after --text, in quotes: --text {arg:?}")));
            }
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
        return Err(Failure::usage(
            "drive mode needs the SkyDive app's consent flow, which this command-line client does not have",
        )
        .with_hint("use --mode background --private APP to act on one app, or the SkyDive app to drive"));
    }
    if a.mode == Mode::Background && a.private.is_none() {
        return Err(Failure::usage("background mode acts on one app, and none was named")
            .with_hint("name the app with --private APP, or use --mode dry-run to plan without acting"));
    }
    if a.all_displays && a.private.is_some() {
        return Err(
            Failure::usage("--all-displays shares every display; Private mode shares one app's windows")
                .with_hint("drop --all-displays to share only the --private app, or drop --private"),
        );
    }
    if a.private.as_ref().is_some_and(|p| p.trim().is_empty()) {
        return Err(Failure::usage("--private needs an app name"));
    }
    if a.text.as_ref().is_some_and(|text| text.trim().is_empty()) {
        return Err(Failure::usage("--text needs a non-empty request"));
    }
    if a.text.is_some() && a.seconds == 0 {
        return Err(Failure::usage("--seconds 0 leaves the task no time").with_hint("use --seconds 1 or more"));
    }
    if let Err(e) = crate::transport::loopback_addr(&a.brain) {
        return Err(Failure::usage(format!("--brain {}: {e}", a.brain))
            .with_hint("use --brain ws://127.0.0.1:PORT/v1/session (the brain must run on this machine)"));
    }
    Ok(Parsed::Run(a))
}

/// [`parse`] for a run; `--help` and `--version` are errors here.
pub fn parse_args(args: &[String]) -> Result<Args, Failure> {
    match parse(args)? {
        Parsed::Run(a) => Ok(a),
        Parsed::Help | Parsed::Version => Err(Failure::usage("--help and --version print and exit")),
    }
}

fn read_token_file(path: &str) -> Result<String, Failure> {
    let hint = "the brain writes its token to ~/.skydive/session-PORT.token; point --token-file at that file";
    let token = std::fs::read_to_string(path)
        .map_err(|e| Failure::usage(format!("--token-file {path}: {e}")).with_hint(hint))?;
    let token = token.trim().to_string();
    if !crate::auth::valid_token(&token) {
        return Err(Failure::usage(format!("--token-file {path}: not a session token")).with_hint(hint));
    }
    Ok(token)
}

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
/// How often a running task samples the screen: the macOS client's 4 fps
/// cap. Only frames that changed, or a heartbeat (ClientConfig::heartbeat),
/// are encoded and sent (Client::capture_once).
pub const FRAME_INTERVAL: Duration = Duration::from_millis(250);
/// The longest one read from the brain waits.
const POLL: Duration = Duration::from_millis(100);
/// How long connecting and `session.created` may take.
const CONNECT_TIMEOUT: Duration = Duration::from_secs(5);

/// How a run that did not fail ended.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    /// The task is done.
    Done,
    /// No `--text`: the connection check passed.
    Checked,
    /// The user stopped it.
    Stopped(StopBy),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StopBy {
    /// Esc twice (or the Wayland stop shortcut) from the input monitor.
    Escape,
    /// Ctrl-C, SIGTERM or the terminal closing: the first one that came.
    Interrupt(Signal),
}

impl StopBy {
    /// A stop request (crate::interrupt): what asked first, Ctrl-C when
    /// nothing was noted (an injected `interrupted` hook).
    fn interrupt() -> Self {
        StopBy::Interrupt(interrupt::signal().unwrap_or(Signal::CtrlC))
    }
}

impl Outcome {
    pub fn exit(self) -> Exit {
        match self {
            Outcome::Done | Outcome::Checked => Exit::Done,
            Outcome::Stopped(_) => Exit::Stopped,
        }
    }
}

/// The line a user stop ends with.
pub fn stopped_line(by: StopBy) -> String {
    match by {
        StopBy::Escape => "stopped: you pressed Esc twice".into(),
        StopBy::Interrupt(signal) => format!("stopped: {}", signal.reason()),
    }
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

/// Private mode on the instance `--private typed` bound to, under the name
/// the client resolved for it (`RunHooks::target_name`), on the display that
/// shows it. Selected once; capture still checks the instance on every frame.
fn private_scope(
    windows_host: bool,
    typed: &str,
    hooks: &RunHooks,
    backends: &Backends,
) -> Result<CaptureScope, Failure> {
    let display = select_private_display(
        windows_host,
        hooks.target,
        &backends.capture.displays(),
        &backends.capture.windows(),
        typed,
    )
    .map_err(|e| Failure::setup(e).with_hint(format!("open {typed} so its window shows, then run this again")))?;
    let name = hooks
        .target_name
        .as_deref()
        .map(str::trim)
        .filter(|n| !n.is_empty())
        .unwrap_or(typed);
    Ok(CaptureScope::Private {
        display,
        binding: hooks.target,
        name: name.to_string(),
    })
}

/// What an OS binary adds to [`run`]: the real Private-mode target, the
/// user-input monitor (low-level hooks on Windows) and the Ctrl-C flag.
pub struct RunHooks {
    /// The app instance `--private NAME` binds to.
    pub target: TargetBinding,
    /// That instance's name, as the client names apps (spec/app-name-vectors.json:
    /// the exe stem on Windows; comm, or the exe file name, on Linux): the
    /// session's `target_app`, so the brain's per-app policy and never-touch
    /// list see `notepad` for `--private Notepad.exe`, a full path or
    /// `pid:N`. None: the name as typed (fake runs).
    pub target_name: Option<String>,
    /// User input from the OS monitor. The session owns it and polls it
    /// between brain messages and before every command (Esc twice stops
    /// everything, other input takes over).
    pub user_events: UserMonitor,
    /// Whether the user pressed Ctrl-C (crate::interrupt), checked every poll.
    pub interrupted: fn() -> bool,
}

fn never() -> bool {
    false
}

impl RunHooks {
    /// The hooks of a `--fake` run: the fake target, no user input, and no
    /// Ctrl-C (tests in one process share the flag).
    pub fn fake() -> Self {
        RunHooks {
            target: FAKE_TARGET,
            target_name: None,
            user_events: Box::new(Vec::new),
            interrupted: never,
        }
    }

    /// The hooks of a real run: Ctrl-C stops it. `target_name`: the bound
    /// instance's name (None without `--private`).
    pub fn real(target: TargetBinding, target_name: Option<String>, user_events: UserMonitor) -> Self {
        RunHooks {
            target,
            target_name,
            user_events,
            interrupted: interrupt::requested,
        }
    }
}

/// Connect, send one request, answer the brain until the task ends or time
/// is up, and return the lines it printed. A timeout or a task the brain
/// stopped is a [`Failure`]; its lines are dropped (the binaries use
/// [`run_with_output`], which prints them as they come).
pub fn run(client_name: &str, a: &Args, backends: Backends) -> Result<Vec<String>, Failure> {
    run_with(client_name, a, backends, RunHooks::fake())
}

/// [`run`] with a real target and a user-input monitor.
pub fn run_with(client_name: &str, a: &Args, backends: Backends, hooks: RunHooks) -> Result<Vec<String>, Failure> {
    let mut lines = Vec::new();
    run_with_output(client_name, a, backends, hooks, |line| lines.push(line))?;
    Ok(lines)
}

/// Prints what happens as it happens, and drains the session's reports so a
/// long run does not keep them (memory stays flat however many frames and
/// commands go by).
struct Report<F: FnMut(String)> {
    out: F,
    verbose: bool,
    client: String,
    /// The task state last printed, to print changes only.
    task: Option<(String, String)>,
    /// Command lines by id until their result arrives (verbose only).
    steps: HashMap<String, String>,
    /// The last local note, so one repeated every frame prints once.
    last_note: Option<String>,
    /// A brain error not printed yet: when the task stops for that same
    /// reason, the error line on stderr says it once.
    pending_error: Option<String>,
}

/// Command lines remembered at most (a brain that never answers some).
const MAX_STEPS: usize = 256;

impl<F: FnMut(String)> Report<F> {
    fn new(out: F, verbose: bool, client: &str) -> Self {
        Report {
            out,
            verbose,
            client: client.to_string(),
            task: None,
            steps: HashMap::new(),
            last_note: None,
            pending_error: None,
        }
    }

    fn line(&mut self, line: String) {
        (self.out)(line)
    }

    fn detail(&mut self, line: String) {
        if self.verbose {
            (self.out)(line)
        }
    }

    /// Print a brain error held back by [`Report::event`].
    fn flush_error(&mut self) {
        if let Some(message) = self.pending_error.take() {
            self.line(format!("brain error: {message}"));
        }
    }

    /// Lines for one brain event, before the session's own reports.
    fn event(&mut self, e: &BrainEvent) {
        match e {
            BrainEvent::TaskUpdated(t) if t.state == "stopped" => {
                if cli::ending_reason(t) != self.pending_error.as_deref() {
                    self.flush_error();
                }
                self.pending_error = None;
                return;
            }
            BrainEvent::Error(_) => {}
            _ => self.flush_error(),
        }
        match e {
            BrainEvent::TaskUpdated(t) if !matches!(t.state.as_str(), "done" | "stopped") => {
                let key = (cli::task_id(t), t.state.clone());
                if self.task.as_ref() != Some(&key) {
                    self.line(cli::task_line(t));
                    self.task = Some(key);
                }
            }
            BrainEvent::Commands(c) if self.verbose => {
                if self.steps.len() > MAX_STEPS {
                    self.steps.clear();
                }
                for cmd in &c.cmds {
                    self.steps.insert(cmd.cmd_id.clone(), cmd.line.clone());
                }
            }
            BrainEvent::ConfirmRequest(r) => self.line(cli::declined_line(&r.summary)),
            BrainEvent::Error(e) => {
                self.flush_error();
                self.pending_error = Some(e.message.trim().to_string());
            }
            BrainEvent::Label(l) => {
                let detail = l.detail.as_deref().map(str::trim).filter(|d| !d.is_empty());
                let line = match detail {
                    Some(d) => format!("label: {} ({d})", l.label),
                    None => format!("label: {}", l.label),
                };
                self.detail(line);
            }
            _ => {}
        }
    }

    /// Print and forget what the session collected since the last call.
    fn drain<T: Transport>(&mut self, c: &mut Client<T>) {
        for s in std::mem::take(&mut c.said) {
            self.line(format!("say: {s}"));
        }
        for r in std::mem::take(&mut c.results) {
            let line = self.steps.remove(&r.cmd_id);
            self.detail(cli::step_line(line.as_deref(), &r));
        }
        c.labels.clear();
        for note in std::mem::take(&mut c.log) {
            // Brain errors and declined confirmations are already lines.
            if note.starts_with("brain error ") || note.starts_with("confirm ") {
                continue;
            }
            if note.starts_with(crate::secure::UNCHECKED) {
                // Typing without the password-field check is said without --verbose (once per reason).
                self.line(format!("note: {note}"));
            } else if self.last_note.as_ref() != Some(&note) {
                self.detail(format!("note: {note}"));
                self.last_note = Some(note);
            }
        }
    }

    fn run_failed(&self, e: String) -> Failure {
        cli::run_failed(e, &self.client)
    }
}

/// [`run_with`] that hands each line to `output` as it comes, so replies and
/// steps stay visible even when the task fails.
pub fn run_with_output(
    client_name: &str,
    a: &Args,
    backends: Backends,
    hooks: RunHooks,
    output: impl FnMut(String),
) -> Result<Outcome, Failure> {
    // Don't submit a task the client would abandon at once.
    if a.text.is_some() && a.seconds == 0 {
        return Err(cli::timeout_failure(0));
    }
    let mut report = Report::new(output, a.verbose, client_name);
    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = a.mode;
    cfg.all_displays = a.all_displays;
    if let Some(name) = &a.private {
        cfg.scope = private_scope(cfg.platform.as_deref() == Some("windows"), name, &hooks, &backends)?;
    }
    report.line(cli::connecting_line(&a.brain));
    // A brain on this machine publishes its session token; prove we know it
    // (crate::auth). No token for a loopback brain fails closed before
    // connecting. A brain elsewhere has no token here: no handshake.
    cfg.session_token =
        crate::auth::session_token(&a.brain, a.session_token.as_deref()).map_err(|e| cli::no_token(e, client_name))?;
    if (hooks.interrupted)() {
        return user_stopped(&mut report);
    }
    // Connecting blocks for up to CONNECT_TIMEOUT. A Ctrl-C meanwhile is the
    // user's stop, whatever the connection did: not a connection failure.
    let t = match WsTransport::connect(&a.brain, CONNECT_TIMEOUT) {
        Ok(t) => t,
        Err(_) if (hooks.interrupted)() => return user_stopped(&mut report),
        Err(e) => return Err(cli::connect_failed(e, client_name)),
    };
    let mut c = Client::new(cfg, t, backends);
    c.set_user_monitor(hooks.user_events);
    let created = match c.start(CONNECT_TIMEOUT) {
        Ok(created) => created,
        Err(_) if (hooks.interrupted)() => return user_stopped(&mut report),
        Err(e) => return Err(cli::session_refused(e, client_name)),
    };
    report.line(cli::connected_line(
        &created,
        a.mode,
        a.private.as_deref(),
        a.all_displays,
    ));
    let outcome = first_frame_and_task(&mut c, a, &mut report, hooks.interrupted);
    if matches!(outcome, Ok(Outcome::Stopped(StopBy::Interrupt(_))))
        || matches!(&outcome, Err(f) if f.exit == Exit::TaskFailed)
    {
        // Ctrl-C or out of time: the brain stops the task too, nothing queued
        // runs, held input is let go of. The brain may be gone already.
        let _ = c.stop_everything();
    }
    // Exit: let go of anything the agent still holds (the Drop does it too,
    // for error paths; this one reports what was released).
    let released = c.release_input();
    report.drain(&mut c);
    report.flush_error();
    if !released.is_empty() {
        report.line(format!("released: {}", released.join(", ")));
    }
    match outcome {
        Ok(Outcome::Checked) => report.line("ready: the brain is reachable; give it a request with --text".into()),
        Ok(Outcome::Stopped(by)) => report.line(stopped_line(by)),
        _ => {}
    }
    outcome
}

/// Ctrl-C before the session started: nothing was submitted, nothing is held.
fn user_stopped<F: FnMut(String)>(report: &mut Report<F>) -> Result<Outcome, Failure> {
    let by = StopBy::interrupt();
    report.line(stopped_line(by));
    Ok(Outcome::Stopped(by))
}

fn first_frame_and_task<T: Transport, F: FnMut(String)>(
    c: &mut Client<T>,
    a: &Args,
    report: &mut Report<F>,
    interrupted: fn() -> bool,
) -> Result<Outcome, Failure> {
    c.capture_once().map_err(|e| report.run_failed(e))?;
    // The app in front before the request: the gate checks the first line against it.
    c.report_state().map_err(|e| report.run_failed(e))?;
    // Ctrl-C while connecting: the request never goes out, so the brain
    // never starts a task the user already stopped; a check-only run (no
    // --text) ends as stopped too, not as a passed check.
    if interrupted() {
        return Ok(Outcome::Stopped(StopBy::interrupt()));
    }
    let Some(text) = &a.text else {
        return Ok(Outcome::Checked);
    };
    c.send_text(text).map_err(|e| report.run_failed(e))?;
    let start = Instant::now();
    wait_for_task(
        c,
        Duration::from_secs(a.seconds),
        || start.elapsed(),
        report,
        interrupted,
    )
}

/// Answer the brain until the task ends. `Ok` when it is done or the user
/// stopped it; a failure when the brain stopped it, went away, or `budget`
/// ran out. Polls take the remaining budget, so a huge `--seconds` never
/// overflows an `Instant`.
fn wait_for_task<T: Transport, F: FnMut(String)>(
    c: &mut Client<T>,
    budget: Duration,
    mut elapsed: impl FnMut() -> Duration,
    report: &mut Report<F>,
    interrupted: fn() -> bool,
) -> Result<Outcome, Failure> {
    let mut last_frame = Duration::ZERO;
    loop {
        let now = elapsed();
        let remaining = budget.saturating_sub(now);
        if remaining.is_zero() {
            break;
        }
        if interrupted() {
            return Ok(Outcome::Stopped(StopBy::interrupt()));
        }
        // Wake for the next frame on time instead of up to a poll late.
        let next_frame = (last_frame + FRAME_INTERVAL).saturating_sub(now);
        c.poll_user().map_err(|e| report.run_failed(e))?;
        if c.stopped() {
            return Ok(Outcome::Stopped(StopBy::Escape));
        }
        let event = c.pump(remaining.min(POLL).min(next_frame));
        if let Ok(Some(e)) = &event {
            report.event(e);
        }
        report.drain(c);
        let event = event.map_err(|e| report.run_failed(e))?;
        if c.stopped() {
            return Ok(Outcome::Stopped(StopBy::Escape)); // Esc twice while a batch ran
        }
        if let Some(BrainEvent::TaskUpdated(t)) = event {
            match t.state.as_str() {
                "done" => {
                    report.line(cli::done_line(&t));
                    return Ok(Outcome::Done);
                }
                "stopped" => return Err(Failure::new(Exit::TaskFailed, cli::stop_message(&t))),
                _ => {}
            }
        }
        // A read can cross both the refresh interval and the task timeout.
        let now = elapsed();
        if now >= budget {
            break;
        }
        if now.saturating_sub(last_frame) >= FRAME_INTERVAL {
            c.capture_once().map_err(|e| report.run_failed(e))?;
            last_frame = elapsed();
        }
        // On change only, read at most every ClientConfig::state_interval.
        c.report_state().map_err(|e| report.run_failed(e))?;
    }
    Err(cli::timeout_failure(budget.as_secs()))
}

/// The real backends' run, given the parsed flags and the output.
pub type RealRun = fn(&Args, &mut dyn FnMut(String)) -> Result<Outcome, Failure>;

/// A client binary: parse the flags, print help or the version, or run with
/// the fake or the real backends. Returns the exit code ([`cli::Exit`]).
/// `out` gets status lines (stdout), `err` errors and notices (stderr).
pub fn cli_main(
    client_name: &str,
    version: &str,
    args: &[String],
    disclosure: fn(&Args) -> String,
    real: RealRun,
    out: &mut dyn FnMut(String),
    err: &mut dyn FnMut(String),
) -> i32 {
    let result = match parse(args) {
        Ok(Parsed::Help) => {
            out(cli::help(client_name, version));
            return Exit::Done.code();
        }
        Ok(Parsed::Version) => {
            out(format!("{} {version}", cli::program(client_name)));
            return Exit::Done.code();
        }
        Ok(Parsed::Run(a)) if a.fake => {
            let backends = fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0;
            let hooks = RunHooks {
                interrupted: interrupt::requested,
                ..RunHooks::fake()
            };
            run_with_output(client_name, &a, backends, hooks, &mut *out)
        }
        Ok(Parsed::Run(a)) => {
            err(disclosure(&a));
            real(&a, out)
        }
        Err(f) => Err(f),
    };
    match result {
        Ok(outcome) => outcome.exit().code(),
        Err(f) => {
            for line in cli::error_lines(&f, client_name) {
                err(line);
            }
            f.exit.code()
        }
    }
}

/// [`cli_main`] on this process: its arguments, stdout and stderr, and
/// Ctrl-C as a clean stop. A closed stdout (`| head`) is not an error.
pub fn program_main(client_name: &str, version: &str, disclosure: fn(&Args) -> String, real: RealRun) -> i32 {
    interrupt::install();
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut out = |line: String| {
        let _ = writeln!(std::io::stdout(), "{line}");
    };
    let mut err = |line: String| {
        let _ = writeln!(std::io::stderr(), "{line}");
    };
    cli_main(client_name, version, &args, disclosure, real, &mut out, &mut err)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::{encode, ev};
    use crate::transport::{MemTransport, mem_pair};
    use serde_json::json;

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

    /// A session on the in-memory transport, started, first frame sent.
    fn session(private: bool) -> (Client<MemTransport>, MemTransport, fakes::FakeHandles) {
        let (transport, mut brain) = mem_pair();
        let (backends, h) = fakes::backends(private.then_some(FAKE_TARGET));
        let mut cfg = ClientConfig::new("test");
        if private {
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding: FAKE_TARGET,
                name: "Fixture".into(),
            };
        }
        let mut c = Client::new(cfg, transport, backends);
        let created = json!({"session": "s_1", "brain": "test"});
        brain
            .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
            .unwrap();
        c.start(Duration::from_secs(1)).unwrap();
        c.capture_once().unwrap();
        (c, brain, h)
    }

    fn send(brain: &mut MemTransport, kind: &str, n: u64, data: serde_json::Value) {
        brain.send_text(encode(kind, Some("s_1"), 1.0, n, &data)).unwrap();
    }

    #[test]
    fn refresh_only_while_the_task_is_pending() {
        let check = |states: &[&str], seconds, expected: Result<Outcome, Failure>, frames| {
            let (mut c, mut brain, h) = session(true);
            for (i, state) in states.iter().enumerate() {
                let task = json!({"task_id": 1, "state": state, "title": "test"});
                send(&mut brain, ev::TASK_UPDATED, i as u64 + 2, task);
            }
            // The first read reaches the one-second refresh boundary.
            let budget = Duration::from_secs(seconds);
            let mut clock = [0, 1, 1, 1].into_iter().map(Duration::from_secs);
            let mut report = Report::new(|_| {}, false, "test");
            let outcome = wait_for_task(&mut c, budget, || clock.next().unwrap_or(budget), &mut report, never);
            assert_eq!(outcome, expected);
            assert_eq!(*h.grabs.borrow(), frames);
            assert_eq!(h.ax_reads.borrow().len(), frames as usize);
        };
        check(&["done"], u64::MAX, Ok(Outcome::Done), 1);
        check(&["stopped"], 2, Err(Failure::new(Exit::TaskFailed, "task stopped")), 1);
        check(&["active"], 1, Err(cli::timeout_failure(1)), 1);
        check(&["active", "done"], 2, Ok(Outcome::Done), 2);
    }

    #[test]
    fn the_output_shows_task_changes_replies_and_the_ending_and_steps_only_when_verbose() {
        for verbose in [false, true] {
            let (mut c, mut brain, _h) = session(false);
            let task = |state: &str| json!({"task_id": 7, "state": state, "title": "Scroll down"});
            send(&mut brain, ev::LABEL_UPDATED, 2, json!({"label": "Thinking"}));
            send(&mut brain, ev::TASK_UPDATED, 3, task("queued"));
            send(&mut brain, ev::TASK_UPDATED, 4, task("active"));
            send(&mut brain, ev::TASK_UPDATED, 5, task("active")); // unchanged: not printed again
            let cmds = json!({"cmds": [{"cmd_id": "c_1", "line": "press a"}]});
            send(&mut brain, ev::COMMANDS, 6, cmds);
            send(&mut brain, ev::SAY, 7, json!({"text": "Scrolled."}));
            send(
                &mut brain,
                ev::CONFIRM_REQUEST,
                8,
                json!({"confirm_id": "k1", "summary": "Delete the file", "countdown_s": 5.0}),
            );
            send(
                &mut brain,
                ev::ERROR,
                9,
                json!({"code": "key", "message": "OPENAI_API_KEY is not set"}),
            );
            let done = json!({"task_id": 7, "state": "done", "title": "Scroll down",
                "ending": {"status": "done", "reason": "Scrolled the page"}});
            send(&mut brain, ev::TASK_UPDATED, 10, done);
            let mut lines = Vec::new();
            let mut report = Report::new(|l| lines.push(l), verbose, "test");
            let start = Instant::now();
            let outcome = wait_for_task(&mut c, Duration::from_secs(5), || start.elapsed(), &mut report, never);
            assert_eq!(outcome, Ok(Outcome::Done));
            let mut expected = vec![
                "task 7 queued: Scroll down",
                "task 7 active: Scroll down",
                "say: Scrolled.",
                "declined: Delete the file (this client cannot ask you, so it says no)",
                "brain error: OPENAI_API_KEY is not set",
                "done: Scrolled the page",
            ];
            if verbose {
                expected.insert(0, "label: Thinking");
                expected.insert(3, "step press a: ok (dry-run)");
            }
            assert_eq!(lines, expected, "verbose {verbose}");
            assert!(c.results.is_empty() && c.said.is_empty() && c.log.is_empty() && c.labels.is_empty());
        }
    }

    #[test]
    fn typing_without_the_password_field_check_is_said_without_verbose() {
        let (mut c, _brain, _h) = session(false);
        c.log
            .push(format!("{} (no AT-SPI): typing without it", crate::secure::UNCHECKED));
        c.log.push("an ordinary note".into());
        let mut lines = Vec::new();
        Report::new(|l| lines.push(l), false, "test").drain(&mut c);
        assert_eq!(
            lines,
            [format!(
                "note: {} (no AT-SPI): typing without it",
                crate::secure::UNCHECKED
            )]
        );
    }

    /// The kinds of the text events the client sent, in order.
    fn sent_kinds(brain: &mut MemTransport) -> Vec<String> {
        let mut kinds = Vec::new();
        while let Ok(Some(m)) = brain.recv(Duration::ZERO) {
            if let crate::transport::Incoming::Text(m) = m {
                let v: serde_json::Value = serde_json::from_str(&m).unwrap();
                kinds.push(v["type"].as_str().unwrap().to_string());
            }
        }
        kinds
    }

    #[test]
    fn the_app_in_front_is_reported_before_the_request_and_while_the_task_runs() {
        let (transport, mut brain) = mem_pair();
        let (mut backends, _h) = fakes::backends(None);
        let front = fakes::FakeForeground::default();
        *front.front.borrow_mut() = Some(crate::backend::FrontApp {
            binding: None,
            name: "notepad".into(),
            ..Default::default()
        });
        backends.front = Some(Box::new(front.clone()));
        let mut cfg = ClientConfig::new("skydive-windows/0.1");
        cfg.state_interval = Duration::ZERO;
        let mut c = Client::new(cfg, transport, backends);
        let created = json!({"session": "s_1", "brain": "test"});
        brain
            .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
            .unwrap();
        c.start(Duration::from_secs(1)).unwrap();
        let mut a = parse_args(&["--text".to_string(), "type hello".to_string()]).unwrap();
        a.seconds = 5;
        // The user brings another app forward while the task runs.
        let switch = |name: &str| {
            *front.front.borrow_mut() = Some(crate::backend::FrontApp {
                binding: None,
                name: name.into(),
                ..Default::default()
            })
        };
        let mut report = Report::new(|_| {}, false, "test");
        send(
            &mut brain,
            ev::TASK_UPDATED,
            2,
            json!({"task_id": 1, "state": "active", "title": "t"}),
        );
        let mut t = Duration::ZERO;
        let mut reads = 0;
        let clock = || {
            reads += 1;
            if reads == 3 {
                switch("firefox");
            }
            t += FRAME_INTERVAL;
            t
        };
        assert_eq!(c.capture_once(), Ok(true));
        c.report_state().unwrap();
        c.send_text(a.text.as_deref().unwrap()).unwrap();
        let outcome = wait_for_task(&mut c, FRAME_INTERVAL * 12, clock, &mut report, never);
        assert_eq!(outcome, Err(cli::timeout_failure(3)));
        drop(report);
        let kinds = sent_kinds(&mut brain);
        assert_eq!(
            kinds.iter().filter(|k| *k == ev::CLIENT_STATE).count(),
            2,
            "notepad, then firefox while the task ran: {kinds:?}"
        );
        // The binaries' path: the first report goes out before the request,
        // so the gate knows the app at the first line.
        let (transport, mut brain) = mem_pair();
        let (mut backends, _h) = fakes::backends(None);
        backends.front = Some(Box::new(front.clone()));
        let mut c = Client::new(ClientConfig::new("skydive-windows/0.1"), transport, backends);
        brain
            .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
            .unwrap();
        c.start(Duration::from_secs(1)).unwrap();
        send(
            &mut brain,
            ev::TASK_UPDATED,
            2,
            json!({"task_id": 1, "state": "done", "title": "t"}),
        );
        let mut report = Report::new(|_| {}, false, "test");
        assert_eq!(first_frame_and_task(&mut c, &a, &mut report, never), Ok(Outcome::Done));
        drop(report);
        let kinds = sent_kinds(&mut brain);
        let state = kinds.iter().position(|k| k == ev::CLIENT_STATE);
        let request = kinds.iter().position(|k| k == ev::INPUT_TEXT_APPEND);
        assert!(state.is_some() && state < request, "{kinds:?}");
    }

    #[test]
    fn private_mode_reports_the_name_the_client_resolved_not_the_text_typed() {
        let (backends, _h) = fakes::backends(Some(FAKE_TARGET));
        let mut hooks = RunHooks::fake();
        for (typed, resolved, expected) in [
            ("Notepad.exe", Some("notepad"), "notepad"),
            (r"C:\Windows\notepad.exe", Some("notepad"), "notepad"),
            ("pid:4242", Some("gedit"), "gedit"),
            ("FixtureApp", None, "FixtureApp"),
        ] {
            hooks.target_name = resolved.map(str::to_string);
            let scope = private_scope(false, typed, &hooks, &backends).unwrap();
            assert_eq!(
                scope,
                CaptureScope::Private {
                    display: 1,
                    binding: FAKE_TARGET,
                    name: expected.into()
                },
                "{typed}"
            );
        }
    }

    #[test]
    fn a_brain_error_that_is_also_the_stop_reason_is_said_once() {
        let stop = |reason: &str| {
            json!({"task_id": 1, "state": "stopped", "title": "click",
                "ending": {"status": "error", "reason": reason}})
        };
        for (error, reason, printed) in [("Point first", "Point first", 0), ("Key missing", "Gave up", 1)] {
            let (mut c, mut brain, _h) = session(false);
            send(&mut brain, ev::ERROR, 2, json!({"code": "x", "message": error}));
            send(&mut brain, ev::TASK_UPDATED, 3, stop(reason));
            let mut lines = Vec::new();
            let mut report = Report::new(|l| lines.push(l), false, "test");
            let start = Instant::now();
            let f = wait_for_task(&mut c, Duration::from_secs(5), || start.elapsed(), &mut report, never).unwrap_err();
            assert_eq!(f.message, format!("task stopped: {reason}"));
            drop(report);
            assert_eq!(lines.len(), printed, "{lines:?}");
        }
    }

    #[test]
    fn a_long_run_keeps_nothing_per_frame_or_command() {
        // Private mode with the target's window gone: every capture notes
        // "no frame", and the brain keeps sending commands. Nothing piles up.
        let (mut c, mut brain, h) = session(true);
        h.windows.borrow_mut().clear();
        for n in 0..500u64 {
            let cmds = json!({"cmds": [{"cmd_id": format!("c_{n}"), "line": "press a"}]});
            send(&mut brain, ev::COMMANDS, n + 2, cmds);
        }
        let mut printed = 0;
        let mut report = Report::new(|_| printed += 1, true, "test");
        let mut t = Duration::ZERO;
        let clock = || {
            t += FRAME_INTERVAL; // every read crosses a frame boundary
            t
        };
        let outcome = wait_for_task(&mut c, FRAME_INTERVAL * 3000, clock, &mut report, never);
        assert_eq!(outcome, Err(cli::timeout_failure(750)));
        // At most the note of the last capture, after the last drain.
        assert!(
            c.results.is_empty() && c.log.len() <= 1,
            "drained as it went: {:?}",
            c.log
        );
        assert!(report.steps.len() <= MAX_STEPS + 1);
        drop(report);
        assert!(printed >= 500, "every step was shown once: {printed}");
    }

    #[test]
    fn ctrl_c_stops_like_esc_twice_and_the_brain_is_told() {
        let (mut c, mut brain, _h) = session(false);
        let cmds = json!({"cmds": [{"cmd_id": "c_1", "line": "wait 5000"}, {"cmd_id": "c_2", "line": "press a"}]});
        send(&mut brain, ev::COMMANDS, 2, cmds);
        c.pump(Duration::from_millis(100)).unwrap(); // c_1 waits, c_2 queued
        fn pressed() -> bool {
            true
        }
        let mut report = Report::new(|_| {}, false, "test");
        let start = Instant::now();
        let outcome = wait_for_task(&mut c, Duration::from_secs(5), || start.elapsed(), &mut report, pressed);
        assert_eq!(outcome, Ok(Outcome::Stopped(StopBy::Interrupt(Signal::CtrlC))));
        assert_eq!(outcome.unwrap().exit(), Exit::Stopped);
        c.stop_everything().unwrap();
        assert!(c.stopped());
        let mut nack = None;
        while let Ok(Some(m)) = brain.recv(Duration::ZERO) {
            if let crate::transport::Incoming::Text(m) = m
                && m.contains(ev::INPUT_NACK)
            {
                nack = Some(m);
            }
        }
        let nack = nack.expect("the brain is told");
        assert!(
            nack.contains("\"escape\"") && nack.contains("c_1") && nack.contains("c_2"),
            "{nack}"
        );
    }

    #[test]
    fn the_brain_going_away_mid_run_ends_with_a_clear_failure() {
        let (mut c, brain, _h) = session(false);
        drop(brain); // the brain exits or restarts
        let mut report = Report::new(|_| {}, false, "skydive-linux/0.1");
        let start = Instant::now();
        let f = wait_for_task(&mut c, Duration::from_secs(5), || start.elapsed(), &mut report, never).unwrap_err();
        assert_eq!(f.exit, Exit::CannotConnect);
        assert!(f.message.starts_with("lost the brain mid-run"), "{}", f.message);
    }

    #[test]
    fn a_slow_brain_that_never_answers_is_a_connection_failure() {
        let (transport, _brain) = mem_pair();
        let mut c = Client::new(ClientConfig::new("test"), transport, fakes::backends(None).0);
        let err = c.start(Duration::from_millis(50)).unwrap_err();
        let f = cli::session_refused(err, "skydive-linux/0.1");
        assert_eq!(
            (f.exit, f.message.as_str()),
            (Exit::CannotConnect, "the brain did not answer within 5 s")
        );
    }

    #[test]
    fn a_loopback_brain_without_a_published_token_is_never_contacted() {
        // No brain publishes a token for port 1: the run stops before it
        // connects, instead of talking to whatever answers the port.
        let url = "ws://127.0.0.1:1/v1/session";
        let a = parse_args(&s(&["--fake", "--brain", url])).unwrap();
        let err = run("skydive-test/0.1", &a, fakes::backends(None).0).unwrap_err();
        assert_eq!(
            err.message,
            format!("no session token for {url}: is the brain running?")
        );
        assert_eq!(err.exit, Exit::CannotConnect);
    }

    #[test]
    fn dry_run_is_the_default_and_drive_is_refused() {
        let a = parse_args(&s(&["--fake", "--text", "hi"])).unwrap();
        assert_eq!(
            (a.mode, a.fake, a.brain.as_str(), a.seconds, a.verbose),
            (Mode::DryRun, true, DEFAULT_BRAIN_URL, 30, false)
        );
        assert!(parse_args(&s(&["--text", "  "])).is_err());
        let drive = parse_args(&s(&["--mode", "drive"])).unwrap_err();
        assert_eq!(drive.exit, Exit::Usage);
        assert!(drive.hint.unwrap().contains("--mode background"));
        assert!(parse_args(&s(&["--mode"])).is_err());
        assert!(parse_args(&s(&["--all-displays"])).unwrap().all_displays);
        assert!(!parse_args(&s(&[])).unwrap().all_displays, "off by default");
        assert!(
            parse_args(&s(&["--all-displays=yes"])).is_err(),
            "a switch takes no value"
        );
        let both = parse_args(&s(&["--all-displays", "--private", "gedit"])).unwrap_err();
        assert_eq!(both.exit, Exit::Usage);
        assert!(both.message.contains("--all-displays"), "{both}");
        assert!(parse_args(&s(&["--bogus"])).is_err());
        assert_eq!(
            parse_args(&s(&["--mode", "background", "--private", "FixtureApp"]))
                .unwrap()
                .private
                .as_deref(),
            Some("FixtureApp")
        );
    }

    #[test]
    fn every_flag_parses_in_both_spellings() {
        let token = std::env::temp_dir().join(format!("skydive-token-{}", std::process::id()));
        std::fs::write(&token, format!("{}\n", "a".repeat(64))).unwrap();
        let token_path = token.to_str().unwrap();
        let url = "ws://127.0.0.1:9000/v1/session";
        let spaced = parse_args(&s(&[
            "--brain",
            url,
            "--text",
            "type hi",
            "--mode",
            "guide",
            "--private",
            "gedit",
            "--seconds",
            "90",
            "--token-file",
            token_path,
            "--fake",
            "--verbose",
        ]))
        .unwrap();
        let joined = parse_args(&s(&[
            &format!("--brain={url}"),
            "--text=type hi",
            "--mode=guide",
            "--private=gedit",
            "--seconds=90",
            &format!("--token-file={token_path}"),
            "--fake",
            "-v",
        ]))
        .unwrap();
        assert_eq!(spaced, joined);
        assert_eq!(
            spaced,
            Args {
                brain: url.into(),
                text: Some("type hi".into()),
                mode: Mode::Guide,
                private: Some("gedit".into()),
                all_displays: false,
                fake: true,
                seconds: 90,
                session_token: Some("a".repeat(64)),
                verbose: true,
            }
        );
        std::fs::write(&token, "nope").unwrap();
        let bad = parse_args(&s(&["--token-file", token_path])).unwrap_err();
        assert!(bad.message.ends_with("not a session token") && bad.hint.is_some());
        std::fs::remove_file(&token).unwrap();
        assert!(parse_args(&s(&["--token-file", token_path])).is_err(), "missing file");
        for help in ["--help", "-h"] {
            assert_eq!(parse(&s(&["--fake", help, "--bogus"])), Ok(Parsed::Help));
        }
        for version in ["--version", "-V"] {
            assert_eq!(parse(&s(&[version])), Ok(Parsed::Version));
        }
    }

    #[test]
    fn bad_flags_say_what_is_wrong() {
        let msg = |v: &[&str]| parse(&s(v)).unwrap_err().message;
        assert_eq!(msg(&["--bogus"]), "unknown flag --bogus");
        assert_eq!(msg(&["--fake=yes"]), "unknown flag --fake=yes");
        assert_eq!(
            msg(&["--seconds", "ten"]),
            "--seconds takes a whole number of seconds, not \"ten\""
        );
        assert_eq!(
            msg(&["--mode", "fast"]),
            "--mode is dry-run, background or guide, not \"fast\""
        );
        assert_eq!(msg(&["--text"]), "--text needs a value");
        assert_eq!(
            msg(&["--mode", "background"]),
            "background mode acts on one app, and none was named"
        );
        assert_eq!(msg(&["--private", " "]), "--private needs an app name");
        assert_eq!(
            msg(&["--text", "hi", "--seconds", "0"]),
            "--seconds 0 leaves the task no time"
        );
        assert!(msg(&["--brain", "ws://10.0.0.2:8765/v1/session"]).contains("on this machine"));
        assert!(msg(&["--brain", "http://127.0.0.1:8765"]).starts_with("--brain http://127.0.0.1:8765: "));
        let stray = parse(&s(&["open", "mail"])).unwrap_err();
        assert_eq!(stray.message, "unexpected argument \"open\"");
        assert!(stray.hint.unwrap().contains("--text"));
        assert!(
            parse(&s(&["--seconds", "0"])).is_ok(),
            "a connection check needs no time"
        );
        assert!(parse(&s(&[])).is_ok());
    }

    fn no_disclosure(_: &Args) -> String {
        "sharing".into()
    }

    fn real_fails(_: &Args, _: &mut dyn FnMut(String)) -> Result<Outcome, Failure> {
        Err(Failure::setup("no graphical session").with_hint("log in to a desktop"))
    }

    fn main_with(args: &[&str]) -> (i32, Vec<String>, Vec<String>) {
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let code = cli_main(
            "skydive-linux/0.1",
            "0.1.0",
            &s(args),
            no_disclosure,
            real_fails,
            &mut |l| out.push(l),
            &mut |l| err.push(l),
        );
        (code, out, err)
    }

    #[test]
    fn the_binary_prints_help_and_version_on_stdout_and_exits_zero() {
        let (code, out, err) = main_with(&["--help"]);
        assert_eq!((code, err.len()), (0, 0));
        assert_eq!(out, [cli::help("skydive-linux/0.1", "0.1.0")]);
        assert_eq!(main_with(&["-V"]), (0, vec!["skydive-linux 0.1.0".to_string()], vec![]));
    }

    #[test]
    fn every_failure_path_ends_with_a_hint_and_its_exit_code() {
        let (code, out, err) = main_with(&["--bogus"]);
        assert_eq!((code, out.len()), (2, 0));
        assert_eq!(
            err,
            [
                "error: unknown flag --bogus",
                "hint: run `skydive-linux --help` for the flags and examples"
            ]
        );
        let (code, _, err) = main_with(&["--fake", "--brain", "ws://127.0.0.1:1/v1/session"]);
        assert_eq!(code, 3);
        assert!(
            err[0].starts_with("error: no session token") && err[1].contains("skydive serve"),
            "{err:?}"
        );
        let (code, out, err) = main_with(&["--mode", "guide"]);
        assert_eq!((code, out.len()), (5, 0));
        assert_eq!(
            err,
            ["sharing", "error: no graphical session", "hint: log in to a desktop"]
        );
    }
}
