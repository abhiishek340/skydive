//! What the client binaries say at a terminal: the help, the status lines,
//! the errors with what to do next, and the exit codes. Pure functions, so
//! every line a user can see is tested.
//!
//! Output is plain text without colour codes, so `NO_COLOR`, pipes and log
//! files need nothing special. Status lines go to stdout, errors to stderr.

use std::fmt;

use crate::protocol::{CommandResult, Mode, SessionCreated, TaskUpdated, platform_of};

/// How a run ends, and its process exit code. The one place codes are
/// defined; `--help` and the README print [`EXIT_CODES`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Exit {
    /// The task is done, or the connection check passed.
    Done,
    /// The task did not finish: the brain stopped it, or `--seconds` ran out.
    TaskFailed,
    /// Bad arguments or configuration (including an unsupported mode).
    Usage,
    /// No brain to talk to: not running, no session token, unreachable, too
    /// slow to answer, or gone mid-run.
    CannotConnect,
    /// The brain refused the session: wrong token, a never-touch app, an
    /// incompatible client.
    Refused,
    /// This machine cannot do it: capture, accessibility, input or the stop
    /// monitor could not be set up (permissions, no desktop session, wrong OS).
    Setup,
    /// Stopped: Esc twice (or the Wayland stop shortcut), Ctrl-C, SIGTERM or
    /// the terminal closing. The last line says which (runner::stopped_line).
    Stopped,
}

impl Exit {
    pub const ALL: [Exit; 7] = [
        Exit::Done,
        Exit::TaskFailed,
        Exit::Usage,
        Exit::CannotConnect,
        Exit::Refused,
        Exit::Setup,
        Exit::Stopped,
    ];

    pub fn code(self) -> i32 {
        match self {
            Exit::Done => 0,
            Exit::TaskFailed => 1,
            Exit::Usage => 2,
            Exit::CannotConnect => 3,
            Exit::Refused => 4,
            Exit::Setup => 5,
            // 128 + SIGINT, as shells report a Ctrl-C.
            Exit::Stopped => 130,
        }
    }

    pub fn meaning(self) -> &'static str {
        match self {
            Exit::Done => "the task is done, or the connection check passed",
            Exit::TaskFailed => "the task did not finish: the brain stopped it, or --seconds ran out",
            Exit::Usage => "bad arguments or configuration, including an unsupported mode",
            Exit::CannotConnect => "no brain: not running, no session token, no answer, or gone mid-run",
            Exit::Refused => "the brain refused the session (wrong token, never-touch app, old version)",
            Exit::Setup => "this machine cannot do it: capture, accessibility or input setup failed",
            Exit::Stopped => "stopped: Esc twice (Wayland: stop shortcut), Ctrl-C, SIGTERM or SIGHUP",
        }
    }
}

/// The exit-code table, as `--help` prints it.
pub fn exit_codes() -> String {
    Exit::ALL
        .iter()
        .map(|e| format!("  {:<4} {}", e.code(), e.meaning()))
        .collect::<Vec<_>>()
        .join("\n")
}

/// A run that failed: what happened, the exit code, and what to do about it.
#[derive(Debug, Clone, PartialEq)]
pub struct Failure {
    pub exit: Exit,
    pub message: String,
    /// One line telling the user what to do next. None: the exit code's
    /// default ([`default_hint`]).
    pub hint: Option<String>,
}

impl Failure {
    pub fn new(exit: Exit, message: impl Into<String>) -> Self {
        Failure {
            exit,
            message: message.into(),
            hint: None,
        }
    }

    pub fn with_hint(mut self, hint: impl Into<String>) -> Self {
        self.hint = Some(hint.into());
        self
    }

    pub fn usage(message: impl Into<String>) -> Self {
        Failure::new(Exit::Usage, message)
    }

    pub fn setup(message: impl Into<String>) -> Self {
        Failure::new(Exit::Setup, message)
    }
}

impl fmt::Display for Failure {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

/// The program name from a client name: "skydive-linux/0.1" is "skydive-linux".
pub fn program(client_name: &str) -> &str {
    client_name.split('/').next().unwrap_or(client_name)
}

/// How to start the brain, for the platform of `client_name`.
pub fn start_brain(client_name: &str) -> &'static str {
    match platform_of(client_name) {
        Some("windows") => "start the brain (skydive-brain from the SkyDive install, or `skydive serve`)",
        Some("linux") => "start the brain (`skydive serve`, or the SkyDive AppImage without arguments)",
        _ => "start the brain (`skydive serve`)",
    }
}

/// The hint a failure without its own gets.
pub fn default_hint(exit: Exit, client_name: &str) -> String {
    let prog = program(client_name);
    match exit {
        Exit::Done | Exit::Stopped => String::new(),
        Exit::TaskFailed => "rephrase the request, or run again with --verbose to see each step".into(),
        Exit::Usage => format!("run `{prog} --help` for the flags and examples"),
        Exit::CannotConnect => format!("{}, then run this again", start_brain(client_name)),
        Exit::Refused => "restart the brain, then run this again without --token-file".into(),
        Exit::Setup => {
            "run again with --verbose for details, or add --fake to try the client without this machine's screen".into()
        }
    }
}

/// The lines a failure prints on stderr: what happened, then what to do.
pub fn error_lines(f: &Failure, client_name: &str) -> [String; 2] {
    let hint = f.hint.clone().unwrap_or_else(|| default_hint(f.exit, client_name));
    [format!("error: {}", f.message), format!("hint: {hint}")]
}

// ------------------------------------------------------------- classify

/// The token lookup failed (no published token for a loopback brain).
pub fn no_token(message: String, client_name: &str) -> Failure {
    Failure::new(Exit::CannotConnect, message).with_hint(format!(
        "{}, or pass --token-file PATH if it runs as another user",
        start_brain(client_name)
    ))
}

/// Opening the WebSocket failed.
pub fn connect_failed(message: String, client_name: &str) -> Failure {
    if message.starts_with("handshake failed") {
        return Failure::new(Exit::CannotConnect, message).with_hint(
            "something other than the SkyDive brain answers on that port: check --brain, or restart the brain",
        );
    }
    let exit = if message.starts_with("cannot reach") {
        Exit::CannotConnect
    } else {
        Exit::Usage // the URL itself (not ws://, not loopback, wrong path)
    };
    let f = Failure::new(exit, message);
    match exit {
        Exit::CannotConnect => {
            let hint = format!("{}, then run this again", start_brain(client_name));
            f.with_hint(hint)
        }
        _ => f.with_hint("use --brain ws://127.0.0.1:PORT/v1/session (the brain must run on this machine)"),
    }
}

/// `session.create` was not answered with a session.
pub fn session_refused(message: String, client_name: &str) -> Failure {
    let reason = message.strip_prefix("brain closed the session: ").unwrap_or(&message);
    if reason.starts_with("authentication failed") {
        return Failure::new(Exit::Refused, message).with_hint(
            "the token does not belong to this brain run: drop --token-file to use the one it published, or restart the brain",
        );
    }
    if reason.starts_with("brain_unverified") {
        return Failure::new(Exit::Refused, message).with_hint(
            "another program may be holding the brain's port: stop it, restart the brain, then run this again",
        );
    }
    if reason.starts_with("never touch") {
        return Failure::new(Exit::Refused, message).with_hint(
            "the brain's never-touch list blocks this app: share another app with --private, or change the list",
        );
    }
    if reason.starts_with("invalid session.create") {
        return Failure::new(Exit::Refused, message)
            .with_hint("this client and the brain are different versions: update both, then run this again");
    }
    if message.starts_with("no session.created") {
        return Failure::new(Exit::CannotConnect, "the brain did not answer within 5 s")
            .with_hint("it may be busy starting up or stuck: check its terminal for errors, then run this again");
    }
    // A bare close or a dropped connection while starting.
    Failure::new(Exit::CannotConnect, message).with_hint(format!(
        "check the brain's terminal; if it stopped, {}, then run this again",
        start_brain(client_name)
    ))
}

/// An error once the session was running.
pub fn run_failed(message: String, client_name: &str) -> Failure {
    let setup = ["capture failed", "frame encoding failed", "accessibility read failed"];
    if setup.iter().any(|p| message.starts_with(p)) {
        return Failure::setup(message).with_hint(
            "the screen or the app could not be read: check screen-capture and accessibility permission, then run this again",
        );
    }
    if message.starts_with("the brain stopped reading") {
        return Failure::new(Exit::CannotConnect, message).with_hint(
            "the brain is overloaded or stuck: check its terminal, restart it if needed, then run this again",
        );
    }
    let message = if message == "brain closed the session" || message == "the brain went away" {
        "lost the brain mid-run: it closed the connection or exited".to_string()
    } else if let Some(reason) = message.strip_prefix("brain closed the session: ") {
        format!("lost the brain mid-run: it closed the session ({reason})")
    } else {
        format!("lost the brain mid-run: {message}")
    };
    Failure::new(Exit::CannotConnect, message).with_hint(format!(
        "held keys were released; if the brain stopped, {}, then run the request again",
        start_brain(client_name)
    ))
}

// ------------------------------------------------------------- status lines

/// What a session shares, in words.
pub fn scope_words(private: Option<&str>, all_displays: bool) -> String {
    match private {
        Some(name) => format!("only the windows of {name}"),
        None if all_displays => "the full screen of every display".into(),
        None => "the full screen".into(),
    }
}

pub fn connecting_line(url: &str) -> String {
    format!("connecting to the brain at {url}")
}

pub fn connected_line(created: &SessionCreated, mode: Mode, private: Option<&str>, all_displays: bool) -> String {
    format!(
        "connected to {} (session {}): {} mode, sharing {}",
        created.brain,
        created.session,
        mode.as_str(),
        scope_words(private, all_displays)
    )
}

/// A task id as the brain sends it (a number or a string).
pub fn task_id(t: &TaskUpdated) -> String {
    match &t.task_id {
        serde_json::Value::String(s) => s.clone(),
        other => other.to_string(),
    }
}

/// A task that is not over yet: "task 3 active: Find flights".
pub fn task_line(t: &TaskUpdated) -> String {
    let title = t.title.trim();
    if title.is_empty() {
        format!("task {} {}", task_id(t), t.state)
    } else {
        format!("task {} {}: {}", task_id(t), t.state, title)
    }
}

/// The brain's plain-words reason for how a task ended, if it sent one.
pub fn ending_reason(t: &TaskUpdated) -> Option<&str> {
    t.ending.as_ref().map(|e| e.reason.trim()).filter(|r| !r.is_empty())
}

/// The last stdout line of a task that is done.
pub fn done_line(t: &TaskUpdated) -> String {
    // The model needs the user (status "asked"): its question is not a result.
    if t.ending.as_ref().is_some_and(|e| e.status == "asked") {
        let question = ending_reason(t).unwrap_or("it needs more from you");
        return format!("asked: {question} (answer with a new --text request)");
    }
    match ending_reason(t) {
        // The brain's reason often says "Done: …" itself.
        Some(reason) if reason.to_lowercase().starts_with("done") => reason.to_string(),
        Some(reason) => format!("done: {reason}"),
        None => "done".into(),
    }
}

/// What a stopped task reports: the brain's reason when it sent one (T8.2).
pub fn stop_message(t: &TaskUpdated) -> String {
    match ending_reason(t) {
        Some(reason) => format!("task stopped: {reason}"),
        None => "task stopped".into(),
    }
}

/// `--seconds` ran out.
pub fn timeout_failure(seconds: u64) -> Failure {
    Failure::new(Exit::TaskFailed, format!("the task did not end within {seconds} s")).with_hint(
        "the brain may still be working: give it longer with --seconds N, or run with --verbose to see each step",
    )
}

/// Shorter than `max` characters, with an ellipsis when cut.
pub fn clip(text: &str, max: usize) -> String {
    let text = text.trim();
    if text.chars().count() <= max {
        return text.to_string();
    }
    let cut: String = text.chars().take(max.saturating_sub(1)).collect();
    format!("{}…", cut.trim_end())
}

/// One command's outcome (`--verbose`): "step type "hello": ok (dry-run)".
pub fn step_line(line: Option<&str>, r: &CommandResult) -> String {
    let what = line.map(|l| clip(l, 60)).unwrap_or_else(|| r.cmd_id.clone());
    if r.ok {
        let via = r
            .observed
            .as_ref()
            .and_then(|o| o.get("via"))
            .and_then(|v| v.as_str())
            .unwrap_or("done");
        format!("step {what}: ok ({via})")
    } else {
        format!(
            "step {what}: failed: {}",
            r.error.as_deref().unwrap_or("no reason given")
        )
    }
}

/// A confirmation this headless client declined.
pub fn declined_line(summary: &str) -> String {
    format!(
        "declined: {} (this client cannot ask you, so it says no)",
        clip(summary, 80)
    )
}

// ------------------------------------------------------------- help

/// What `--all-displays` cannot do on a platform, as a help line (with its
/// leading newline), or nothing.
fn all_displays_words(client_name: &str) -> &'static str {
    match platform_of(client_name) {
        Some("linux") => "\n                     (Wayland shares only the display you pick)",
        _ => "",
    }
}

/// What `--private` matches on each platform.
fn private_words(client_name: &str) -> &'static str {
    match platform_of(client_name) {
        Some("windows") => "the executable name, e.g. notepad",
        Some("linux") => "a process, WM_CLASS or AT-SPI name, or pid:N",
        _ => "the app's name",
    }
}

fn stop_words(client_name: &str) -> &'static str {
    match platform_of(client_name) {
        Some("windows") => {
            "  Esc twice or Ctrl-C stops the run; Ctrl-C again forces an exit. Esc twice may
  not reach SkyDive while an administrator window has focus; click another one."
        }
        Some("linux") => {
            "  Esc twice (Wayland: the stop shortcut you confirm) or Ctrl-C stops the run;
  Ctrl-C again forces an exit."
        }
        _ => "  Esc twice or Ctrl-C stops the run; Ctrl-C again forces an exit.",
    }
}

fn example_app(client_name: &str) -> &'static str {
    match platform_of(client_name) {
        Some("windows") => "notepad",
        _ => "gedit",
    }
}

/// `--help`.
pub fn help(client_name: &str, version: &str) -> String {
    let prog = program(client_name);
    let app = example_app(client_name);
    format!(
        "{prog} {version}: the SkyDive command-line client.
Shares your screen with the SkyDive brain on this machine and carries out
the request you give it.

Usage:
  {prog} [--text TEXT] [--mode MODE] [--private APP | --all-displays]
  {pad} [OPTIONS]

Request:
  --text TEXT        what you want done; without it, only check the connection
  --mode MODE        dry-run: plan every step, act on nothing (default)
                     background: act on the --private app, never your pointer
                     guide: explain and point, never act
                     (drive needs the SkyDive app's consent and is refused here)
  --private APP      share only APP's windows (Private mode)
                     (default: the full screen)
                     APP: {private}
  --all-displays     share every display in one picture, as they are
                     arranged (default: display 1 only){all}
  --seconds N        give up when the task has not ended after N s (default 30)

Brain:
  --brain URL        the brain's address, on this machine only
                     (default {brain})
  --token-file PATH  the brain's session token (default: the one it publishes in
                     ~/.skydive/session-PORT.token)

Output:
  -v, --verbose      also show each step, the brain's labels and local notes
  --fake             fake screen, accessibility and input: nothing on this
                     machine is captured or touched
  -h, --help         show this help
  -V, --version      show the version

Stopping:
{stop}
  Either way held keys are released and the brain is told to stop.
  If the brain stops or restarts mid-run, the client lets go of input and
  exits with 3; run the request again once the brain is back.

Exit codes:
{codes}

Examples:
  skydive serve       # first, in another terminal: start the brain
  {prog}       # check the connection
  {prog} --text \"find flights to Lisbon\"
  {prog} --mode background --private {app} --text \"type hello\"
  {prog} --fake --text \"show me a dry run\"   # try it, sharing nothing",
        private = private_words(client_name),
        pad = " ".repeat(prog.len()),
        all = all_displays_words(client_name),
        brain = crate::protocol::DEFAULT_BRAIN_URL,
        stop = stop_words(client_name),
        codes = exit_codes(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const LINUX: &str = "skydive-linux/0.1";
    const WINDOWS: &str = "skydive-windows/0.1";

    fn task(v: serde_json::Value) -> TaskUpdated {
        serde_json::from_value(v).unwrap()
    }

    #[test]
    fn exit_codes_are_distinct_and_documented_once() {
        let mut codes: Vec<i32> = Exit::ALL.iter().map(|e| e.code()).collect();
        assert_eq!(codes, [0, 1, 2, 3, 4, 5, 130]);
        codes.dedup();
        assert_eq!(codes.len(), Exit::ALL.len());
        let table = exit_codes();
        for e in Exit::ALL {
            assert!(table.contains(&format!("  {:<4} {}", e.code(), e.meaning())), "{e:?}");
        }
        for client in [LINUX, WINDOWS] {
            assert!(help(client, "0.1.0").contains(&table), "{client}");
        }
    }

    #[test]
    fn the_readme_lists_the_same_exit_codes() {
        let readme = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../README.md")).unwrap();
        for e in Exit::ALL {
            let row = format!("| {} | {} |", e.code(), e.meaning());
            assert!(readme.contains(&row), "native/README.md lacks the row {row}");
        }
    }

    #[test]
    fn help_documents_every_flag_and_default_with_examples_last() {
        for client in [LINUX, WINDOWS] {
            let h = help(client, "0.1.0");
            let prog = program(client);
            assert!(h.starts_with(&format!("{prog} 0.1.0: ")), "{h}");
            for flag in [
                "--text",
                "--mode",
                "--private",
                "--all-displays",
                "--seconds",
                "--brain",
                "--token-file",
                "--verbose",
                "--fake",
                "--help",
                "--version",
            ] {
                assert!(h.contains(flag), "{client} help lacks {flag}");
            }
            for default in [
                "(default)",
                "default 30",
                crate::protocol::DEFAULT_BRAIN_URL,
                "(default: the full screen)",
                "(default: display 1 only)",
            ] {
                assert!(h.contains(default), "{client} help lacks {default}");
            }
            let examples = h.find("Examples:").unwrap();
            assert!(examples > h.find("Exit codes:").unwrap());
            assert!(h[examples..].contains(&format!("{prog} --fake")));
            let wide: Vec<&str> = h.lines().filter(|l| l.chars().count() > 80).collect();
            assert!(wide.is_empty(), "{client}: lines over 80 columns: {wide:#?}");
        }
        assert!(help(LINUX, "0.1.0").contains("pid:N"));
        assert!(help(WINDOWS, "0.1.0").contains("notepad"));
        assert!(help(WINDOWS, "0.1.0").contains("administrator"));
    }

    #[test]
    fn every_failure_prints_what_happened_then_what_to_do() {
        for e in Exit::ALL {
            if matches!(e, Exit::Done | Exit::Stopped) {
                continue;
            }
            let [first, last] = error_lines(&Failure::new(e, "it broke"), LINUX);
            assert_eq!(first, "error: it broke");
            assert!(last.starts_with("hint: ") && last.len() > 12, "{e:?}: {last}");
        }
        let f = Failure::usage("unknown argument --bogus");
        assert_eq!(
            error_lines(&f, WINDOWS)[1],
            "hint: run `skydive-windows --help` for the flags and examples"
        );
        let own = Failure::setup("x").with_hint("do y");
        assert_eq!(error_lines(&own, LINUX)[1], "hint: do y");
    }

    #[test]
    fn connection_failures_are_told_apart() {
        let f = no_token(
            "no session token for ws://127.0.0.1:8765/v1/session: is the brain running?".into(),
            LINUX,
        );
        assert_eq!(f.exit, Exit::CannotConnect);
        assert!(f.hint.unwrap().contains("skydive serve"));
        let f = connect_failed(
            "cannot reach the brain: Connection refused (os error 61)".into(),
            WINDOWS,
        );
        assert_eq!(f.exit, Exit::CannotConnect);
        assert!(f.hint.unwrap().contains("skydive-brain"));
        let f = connect_failed("the brain must be on this machine (loopback)".into(), LINUX);
        assert_eq!(f.exit, Exit::Usage);
        let f = connect_failed("handshake failed: HTTP error: 404".into(), LINUX);
        assert_eq!(f.exit, Exit::CannotConnect);
        assert!(f.hint.unwrap().contains("something other than"));
    }

    #[test]
    fn refusals_carry_the_brains_reason_and_a_fix() {
        let refused = |m: &str| session_refused(m.into(), LINUX);
        let wrong = refused("brain closed the session: authentication failed: wrong session proof");
        assert_eq!(wrong.exit, Exit::Refused);
        assert!(wrong.message.contains("wrong session proof"));
        assert!(wrong.hint.unwrap().contains("--token-file"));
        let never = refused("brain closed the session: never touch: KeePassXC is on the never-touch list");
        assert_eq!(never.exit, Exit::Refused);
        assert!(never.hint.unwrap().contains("never-touch"));
        assert_eq!(
            refused("brain_unverified: the brain on this port …").exit,
            Exit::Refused
        );
        assert_eq!(
            refused("brain closed the session: invalid session.create or missing consent").exit,
            Exit::Refused
        );
        let slow = refused("no session.created from the brain");
        assert_eq!(
            (slow.exit, slow.message.as_str()),
            (Exit::CannotConnect, "the brain did not answer within 5 s")
        );
        let gone = refused("brain closed the session");
        assert_eq!(gone.exit, Exit::CannotConnect);
        assert!(
            gone.hint.unwrap().contains("skydive serve"),
            "the fix names how to start it"
        );
    }

    #[test]
    fn errors_mid_run_say_the_brain_was_lost_or_the_screen_failed() {
        let lost = run_failed("brain closed the session".into(), LINUX);
        assert_eq!(lost.exit, Exit::CannotConnect);
        assert_eq!(
            lost.message,
            "lost the brain mid-run: it closed the connection or exited"
        );
        let reason = run_failed("brain closed the session: shutting down".into(), LINUX);
        assert_eq!(
            reason.message,
            "lost the brain mid-run: it closed the session (shutting down)"
        );
        let hint = lost.hint.unwrap();
        assert!(hint.contains("released") && hint.contains("skydive serve"), "{hint}");
        let reset = run_failed("Connection reset by peer (os error 54)".into(), WINDOWS);
        assert_eq!(
            reset.message,
            "lost the brain mid-run: Connection reset by peer (os error 54)"
        );
        let capture = run_failed(
            "capture failed 6 times in a row: no frame from the compositor yet".into(),
            LINUX,
        );
        assert_eq!(capture.exit, Exit::Setup);
        let slow = run_failed("the brain stopped reading for 10 s (busy or stuck)".into(), LINUX);
        assert_eq!(slow.exit, Exit::CannotConnect);
        assert!(slow.hint.unwrap().contains("stuck"));
    }

    #[test]
    fn status_lines_are_short_and_plain() {
        let created = SessionCreated {
            session: "s_1".into(),
            brain: "skydive/0.1".into(),
            provider: None,
            decider: None,
            auth: None,
            never_touch: None,
        };
        assert_eq!(connecting_line("ws://x"), "connecting to the brain at ws://x");
        assert_eq!(
            connected_line(&created, Mode::DryRun, None, false),
            "connected to skydive/0.1 (session s_1): dry-run mode, sharing the full screen"
        );
        assert_eq!(
            connected_line(&created, Mode::DryRun, None, true),
            "connected to skydive/0.1 (session s_1): dry-run mode, sharing the full screen of every display"
        );
        assert_eq!(
            connected_line(&created, Mode::Background, Some("gedit"), false),
            "connected to skydive/0.1 (session s_1): background mode, sharing only the windows of gedit"
        );
        let active = task(json!({"task_id": 3, "state": "active", "title": "Find flights"}));
        assert_eq!(task_line(&active), "task 3 active: Find flights");
        let queued = task(json!({"task_id": "t9", "state": "queued", "title": " "}));
        assert_eq!(task_line(&queued), "task t9 queued");
        let done = task(json!({"task_id": 3, "state": "done", "title": "x",
            "ending": {"status": "done", "reason": "Found three flights"}}));
        assert_eq!(done_line(&done), "done: Found three flights");
        let said_done = task(json!({"task_id": 3, "state": "done", "title": "x",
            "ending": {"status": "done", "reason": "Done: dry run finished"}}));
        assert_eq!(done_line(&said_done), "Done: dry run finished");
        assert_eq!(done_line(&active), "done");
        let asked = task(json!({"task_id": 3, "state": "done", "title": "x",
            "ending": {"status": "asked", "reason": "Which file do you mean?"}}));
        assert_eq!(
            done_line(&asked),
            "asked: Which file do you mean? (answer with a new --text request)"
        );
        let blank = task(json!({"task_id": 3, "state": "done", "title": "x",
            "ending": {"status": "asked", "reason": ""}}));
        assert!(done_line(&blank).starts_with("asked: "), "{}", done_line(&blank));
        let stopped = task(json!({"task_id": 1, "state": "stopped", "title": "t",
            "ending": {"status": "timeout", "reason": "Task exceeded its time limit"}}));
        assert_eq!(stop_message(&stopped), "task stopped: Task exceeded its time limit");
        let blank = task(json!({"task_id": 1, "state": "stopped", "title": "t",
            "ending": {"status": "error", "reason": " "}}));
        assert_eq!(stop_message(&blank), "task stopped");
        let t = timeout_failure(30);
        assert_eq!(
            (t.exit, t.message.as_str()),
            (Exit::TaskFailed, "the task did not end within 30 s")
        );
        assert!(t.hint.unwrap().contains("--seconds"));
    }

    #[test]
    fn steps_and_declines_are_clipped() {
        let ok = CommandResult {
            cmd_id: "c_1".into(),
            ok: true,
            at: 0.0,
            error: None,
            observed: Some(json!({"via": "dry-run", "planned": ["mouse_down"]})),
        };
        assert_eq!(step_line(Some("click 10 20"), &ok), "step click 10 20: ok (dry-run)");
        let failed = CommandResult {
            ok: false,
            error: Some("stale_target".into()),
            observed: None,
            ..ok.clone()
        };
        assert_eq!(step_line(None, &failed), "step c_1: failed: stale_target");
        let long = format!("type \"{}\"", "a".repeat(100));
        let line = step_line(Some(&long), &ok);
        assert!(line.chars().count() < 90 && line.contains('…'), "{line}");
        assert_eq!(clip("  short ", 10), "short");
        assert!(declined_line("Send the email to Bob").starts_with("declined: Send the email to Bob ("));
    }
}
