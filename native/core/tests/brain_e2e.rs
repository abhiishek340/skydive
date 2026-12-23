//! The client against the real Python brain with the scripted fake model
//! (`fake:demo`), over a loopback WebSocket. Fake OS backends: nothing on
//! this machine is captured or touched.
//!
//! Runs when SKYDIVE_PYTHON points at a Python with the brain installed
//! (`make test-clients` sets it); skipped otherwise. The user journeys,
//! one by one, are in journeys.rs.

mod common;

use std::time::{Duration, Instant};

use common::{brain, scripted};
use skydive_client_core::backend::KeysTo;
use skydive_client_core::cli::Exit;
use skydive_client_core::fakes;
use skydive_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use skydive_client_core::protocol::{BrainEvent, Mode};
use skydive_client_core::runner::{Outcome, StopBy};
use skydive_client_core::safety::ConfirmPolicy;
use skydive_client_core::transport::WsTransport;
use skydive_client_core::{Client, ClientConfig};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};

fn run_demo(c: &mut Client<WsTransport>) {
    c.capture_once().unwrap();
    c.send_text("show me a dry run").unwrap();
    let deadline = Instant::now() + Duration::from_secs(20);
    let mut last = Instant::now();
    while Instant::now() < deadline {
        if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(100)).unwrap()
            && t.state == "done"
        {
            return;
        }
        if last.elapsed() > Duration::from_millis(500) {
            c.capture_once().unwrap();
            last = Instant::now();
        }
    }
    panic!("task did not finish: results {:?} log {:?}", c.results, c.log);
}

#[test]
fn dry_run_demo_with_the_real_brain_posts_nothing() {
    let Some(b) = brain() else { return };
    let (backends, h) = fakes::backends(None);
    let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.session_token = Some(b.token.clone());
    let mut c = Client::new(cfg, t, backends);
    let created = c.start(Duration::from_secs(5)).unwrap();
    assert_eq!(created.brain, "skydive/0.1");
    run_demo(&mut c);
    let lines: Vec<&str> = c.results.iter().map(|r| r.cmd_id.as_str()).collect();
    assert!(c.results.len() >= 4, "{lines:?}");
    assert!(c.results.iter().all(|r| r.ok), "{:?}", c.results);
    let click = c.results.iter().find(|r| {
        r.observed
            .as_ref()
            .is_some_and(|o| o["planned"].to_string().contains("mouse_down"))
    });
    assert!(click.is_some(), "the demo click was planned: {:?}", c.results);
    assert!(c.said.iter().any(|s| s.contains("dry run")), "{:?}", c.said);
    assert!(h.posted.borrow().is_empty(), "dry-run posts nothing");
}

#[test]
fn runner_distinguishes_a_connection_check_from_an_unfinished_request() {
    use skydive_client_core::runner::{Args, parse_args, run};

    let Some(b) = brain() else { return };
    let mut args = parse_args(&["--fake".into(), "--brain".into(), b.url.clone()]).unwrap();
    args.session_token = Some(b.token.clone());
    let request = |args: &Args| run("skydive-test/0.1", args, fakes::backends(None).0);
    args.seconds = 0;
    let check = request(&args).unwrap();
    assert!(check.last().unwrap().starts_with("ready: "), "{check:?}");
    args.text = Some("show me a dry run".into());
    let err = request(&args).unwrap_err();
    assert_eq!(
        (err.exit, err.message.as_str()),
        (Exit::TaskFailed, "the task did not end within 0 s")
    );

    // A typed click has no pointer. The brain stops this instant task before it can act,
    // and says why (T8.2).
    args.text = Some("click".into());
    args.seconds = 5;
    let err = request(&args).unwrap_err();
    assert_eq!(err.exit, Exit::TaskFailed);
    assert!(err.message.starts_with("task stopped: "), "{err}");
    assert!(err.message.contains("Point at what to click"), "{err}");
}

#[test]
fn runner_takes_the_largest_seconds_without_overflowing() {
    // --seconds is a budget, not a deadline added to Instant::now().
    let Some(b) = brain() else { return };
    let args: Vec<String> = ["--fake", "--brain", &b.url, "--text", "show me a dry run"]
        .iter()
        .map(|s| s.to_string())
        .collect();
    let mut a = skydive_client_core::runner::parse_args(&args).unwrap();
    a.session_token = Some(b.token.clone());
    a.seconds = u64::MAX;
    let out = skydive_client_core::runner::run("skydive-test/0.1", &a, fakes::backends(None).0).unwrap();
    assert!(out.iter().any(|l| l.starts_with("say: ")), "{out:?}");
}

#[test]
fn the_binaries_runner_finishes_the_demo() {
    let Some(b) = brain() else { return };
    let args: Vec<String> = [
        "--fake",
        "--brain",
        &b.url,
        "--text",
        "show me a dry run",
        "--seconds",
        "20",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    let mut a = skydive_client_core::runner::parse_args(&args).unwrap();
    a.session_token = Some(b.token.clone());
    let out = skydive_client_core::runner::run("skydive-test/0.1", &a, fakes::backends(None).0).unwrap();
    assert_eq!(out[0], format!("connecting to the brain at {}", b.url));
    assert!(out[1].starts_with("connected to skydive/0.1 (session s_"), "{out:?}");
    assert!(out[1].ends_with("dry-run mode, sharing the full screen"), "{out:?}");
    assert!(
        out.iter().any(|l| l.starts_with("task ") && l.contains(" active")),
        "{out:?}"
    );
    assert!(out.iter().any(|l| l.starts_with("say: ")), "{out:?}");
    assert!(out.last().unwrap().to_lowercase().starts_with("done"), "{out:?}");
    assert!(
        !out.iter().any(|l| l.starts_with("step ")),
        "steps only with --verbose: {out:?}"
    );

    // --verbose adds each step; every one went through.
    a.verbose = true;
    let out = skydive_client_core::runner::run("skydive-test/0.1", &a, fakes::backends(None).0).unwrap();
    let steps: Vec<&String> = out.iter().filter(|l| l.starts_with("step ")).collect();
    assert!(steps.len() >= 4, "{out:?}");
    assert!(steps.iter().all(|l| l.contains(": ok (")), "{steps:?}");
    assert!(
        steps
            .iter()
            .any(|l| l.starts_with("step click ") && l.ends_with(": ok (dry-run)")),
        "{steps:?}"
    );
}

#[test]
fn the_runner_stops_on_escape_twice_from_the_monitor() {
    let Some(b) = brain() else { return };
    let args: Vec<String> = [
        "--fake",
        "--brain",
        &b.url,
        "--text",
        "show me a dry run",
        "--seconds",
        "20",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    let mut a = skydive_client_core::runner::parse_args(&args).unwrap();
    a.session_token = Some(b.token.clone());
    // The user presses Esc twice on the monitor's second poll.
    let mut polls = 0;
    let esc = |t| skydive_client_core::safety::UserEvent {
        kind: skydive_client_core::safety::UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    let hooks = skydive_client_core::runner::RunHooks {
        user_events: Box::new(move || {
            polls += 1;
            if polls == 2 { vec![esc(1.0), esc(1.3)] } else { vec![] }
        }),
        ..skydive_client_core::runner::RunHooks::fake()
    };
    let mut out = Vec::new();
    let outcome =
        skydive_client_core::runner::run_with_output("skydive-test/0.1", &a, fakes::backends(None).0, hooks, |l| {
            out.push(l)
        })
        .unwrap();
    assert_eq!(outcome, Outcome::Stopped(StopBy::Escape));
    assert_eq!(outcome.exit().code(), 130);
    assert_eq!(out.last().unwrap(), "stopped: you pressed Esc twice", "{out:?}");
}

/// Every way the binaries' run can fail against a real brain ends with its
/// own exit code and a line saying what to do.
#[test]
fn the_runner_tells_refusals_and_a_lost_brain_apart() {
    use skydive_client_core::runner::{RunHooks, parse_args, run, run_with};

    let Some(b) = common::start(common::BrainOpts {
        never_touch: vec!["1Password"],
        ..Default::default()
    }) else {
        return;
    };
    let args = |extra: &[&str]| {
        let mut v = vec!["--fake".to_string(), "--brain".into(), b.url.clone()];
        v.extend(extra.iter().map(|s| s.to_string()));
        let mut a = parse_args(&v).unwrap();
        a.session_token = Some(b.token.clone());
        a
    };

    // A token from another brain run.
    let mut wrong = args(&[]);
    wrong.session_token = Some("0".repeat(64));
    let f = run("skydive-test/0.1", &wrong, fakes::backends(None).0).unwrap_err();
    assert_eq!(f.exit, Exit::Refused);
    assert!(f.message.contains("wrong session proof"), "{f:?}");
    assert!(f.hint.unwrap().contains("--token-file"));

    // A never-touch app: refused with the brain's reason.
    let a = args(&["--private", "1Password"]);
    let f = run("skydive-test/0.1", &a, fakes::backends(Some(APP)).0).unwrap_err();
    assert_eq!(f.exit, Exit::Refused);
    assert!(f.message.contains("never-touch list"), "{f:?}");

    // The brain goes away while the task runs: input released, exit 3.
    let a = args(&[
        "--private",
        "FixtureApp",
        "--text",
        "show me a dry run",
        "--seconds",
        "20",
    ]);
    let mut brain = Some(b);
    let hooks = RunHooks {
        user_events: Box::new(move || {
            if let Some(b) = brain.take() {
                b.stop();
            }
            vec![]
        }),
        ..RunHooks::fake()
    };
    let f = run_with("skydive-test/0.1", &a, fakes::backends(Some(APP)).0, hooks).unwrap_err();
    assert_eq!(f.exit, Exit::CannotConnect, "{f:?}");
    assert!(f.message.starts_with("lost the brain mid-run"), "{f:?}");
    assert!(f.hint.unwrap().contains("released"));
}

#[test]
fn private_background_demo_with_the_real_brain_stays_on_the_target() {
    let Some(b) = brain() else { return };
    let (backends, h) = fakes::backends(Some(APP));
    h.tree.borrow_mut().push(AxNode {
        role: "button".into(),
        title: Some("Search".into()),
        enabled: true,
        owner: Some(APP),
        rect: [600, 300, 80, 30],
        ..Default::default()
    });
    // The text field the demo clicks before it types.
    h.tree.borrow_mut().push(AxNode {
        role: "field".into(),
        title: Some("Message".into()),
        enabled: true,
        owner: Some(APP),
        rect: [540, 340, 200, 40],
        ..Default::default()
    });
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.session_token = Some(b.token.clone());
    cfg.mode = Mode::Background;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    // This client reports no keyboard focus and cannot approve (Deny). The
    // demo clicks the text field under (640, 360) and types a phrase with
    // spaces: the click names the focus (a "field"), so nothing asks.
    assert_eq!(cfg.confirm, ConfirmPolicy::Deny);
    let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, backends);
    c.start(Duration::from_secs(5)).unwrap();
    run_demo(&mut c);
    assert!(!c.log.iter().any(|l| l.starts_with("confirm ")), "{:?}", c.log);
    assert!(c.results.iter().all(|r| r.ok), "{:?}", c.results);
    let posted = h.posted.borrow();
    assert!(!posted.is_empty(), "background input went to the fake target");
    assert!(posted.iter().all(|(m, _)| *m == Mode::Background));
    assert!(h.ax_reads.borrow().iter().all(|r| *r == APP));
    assert!(!c.log.iter().any(|l| l.starts_with("brain error")), "{:?}", c.log);
}

/// T3.4: a Guide session sends this client the v1 ink lines (it has no
/// `draw` capability). They used to come back as `bad_command: unknown verb`.
/// B-R5: this client has no overlay, so it answers via "noop"; the brain then
/// tells the planner nothing was shown and sends no further ink lines.
#[test]
fn guide_ink_lines_from_the_real_brain_are_acknowledged() {
    let script = "circle 640 360 40\narrow 100 100 600 340\nhighlight 600 330 80 60\nclear\n\
                  say \"The blue button is in the middle.\"\n";
    let Some(b) = scripted(script) else {
        return;
    };
    let (backends, h) = fakes::backends(None);
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.session_token = Some(b.token.clone());
    cfg.mode = Mode::Guide;
    let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, backends);
    c.start(Duration::from_secs(5)).unwrap();
    run_demo(&mut c);
    // The first ink line and the say line reach the client; the other three
    // ink lines stop at the brain once the first showed nothing.
    assert_eq!(c.results.len(), 2, "{:?}", c.results);
    assert_eq!(
        c.results[0].observed.as_ref().and_then(|o| o.get("via")),
        Some(&serde_json::json!("noop")),
        "{:?}",
        c.results
    );
    assert!(c.results.iter().all(|r| r.ok), "{:?}", c.results);
    assert!(
        !c.results
            .iter()
            .any(|r| r.error.as_deref().is_some_and(|e| e.contains("bad_command"))),
        "{:?}",
        c.results
    );
    assert!(c.said.iter().any(|s| s.contains("blue button")), "{:?}", c.said);
    assert!(h.posted.borrow().is_empty(), "drawing posts no input");
}

/// B-R5: with an overlay kept out of its frames, the client answers via
/// "overlay", so the real brain sends every ink line and draws on: nothing is
/// refused as not shown, and the client draws each one.
#[test]
fn guide_ink_lines_from_the_real_brain_are_drawn_on_an_overlay() {
    let script = "circle 640 360 40\narrow 100 100 600 340\nhighlight 600 330 80 60\nclear\n\
                  say \"The blue button is in the middle.\"\n";
    let Some(b) = scripted(script) else {
        return;
    };
    let (mut backends, h) = fakes::backends(None);
    let overlay = fakes::FakeOverlay {
        full_screen: true,
        private: true,
        ..Default::default()
    };
    let drawn = overlay.drawn.clone();
    backends.overlay = Some(Box::new(overlay));
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.session_token = Some(b.token.clone());
    cfg.mode = Mode::Guide;
    let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, backends);
    c.start(Duration::from_secs(5)).unwrap();
    run_demo(&mut c);
    assert_eq!(c.results.len(), 5, "{:?}", c.results);
    assert!(c.results.iter().all(|r| r.ok), "{:?}", c.results);
    let via: Vec<_> = c.results[..4]
        .iter()
        .map(|r| r.observed.as_ref().and_then(|o| o.get("via")).cloned())
        .collect();
    assert!(via.iter().all(|v| v == &Some(serde_json::json!("overlay"))), "{via:?}");
    use skydive_client_core::overlay::Cmd;
    let drawn = drawn.borrow();
    assert_eq!(drawn.len(), 4, "{drawn:?}");
    assert!(matches!(drawn[3], Cmd::Clear));
    assert!(c.said.iter().any(|s| s.contains("blue button")), "{:?}", c.said);
    assert!(h.posted.borrow().is_empty(), "drawing posts no input");
}

/// P-32: a Windows client in full screen reports the app in front
/// (client.state), and the real brain applies that app's policy, written as
/// the user writes it (`Notepad.exe`), to the client's name for it (`notepad`).
#[test]
fn the_app_in_front_a_windows_client_reports_gets_its_policy_from_the_real_brain() {
    // (typed, how the task ended, what the brain said went wrong)
    let typed_with_in_front = |front: Option<&str>| -> Option<(bool, String, Vec<String>)> {
        let b = common::start(common::BrainOpts {
            script: Some("type \"hello\"\ndone \"typed\"\n"),
            deny_apps: vec!["Notepad.exe"],
            ..Default::default()
        })?;
        let (mut backends, _h) = fakes::backends(None);
        let reader = fakes::FakeForeground::default();
        *reader.front.borrow_mut() = front.map(|name| skydive_client_core::backend::FrontApp {
            binding: None,
            name: name.into(),
            ..Default::default()
        });
        backends.front = Some(Box::new(reader));
        let mut cfg = ClientConfig::new("skydive-windows/0.1");
        cfg.session_token = Some(b.token.clone());
        let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
        let mut c = Client::new(cfg, t, backends);
        c.start(Duration::from_secs(5)).unwrap();
        c.capture_once().unwrap();
        c.report_state().unwrap();
        c.send_text("say hello").unwrap();
        let deadline = Instant::now() + Duration::from_secs(20);
        let ended = loop {
            assert!(Instant::now() < deadline, "no end: {:?} {:?}", c.results, c.log);
            if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(100)).unwrap()
                && matches!(t.state.as_str(), "done" | "stopped")
            {
                break t.state;
            }
        };
        let typed = c
            .results
            .iter()
            .any(|r| r.observed.as_ref().is_some_and(|o| o.to_string().contains("unicode")));
        let errors = c.log.iter().filter(|l| l.starts_with("brain error")).cloned().collect();
        Some((typed, ended, errors))
    };
    let Some((typed, ended, errors)) = typed_with_in_front(Some("notepad")) else {
        return;
    };
    assert!(!typed, "the policy for Notepad.exe stopped the typing");
    assert_eq!(ended, "stopped");
    assert!(
        errors
            .iter()
            .any(|e| e.contains("app policy for 'Notepad.exe' denies every input")),
        "{errors:?}"
    );
    for front in [Some("firefox"), None] {
        let (typed, ended, errors) = typed_with_in_front(front).unwrap();
        assert!(
            typed && ended == "done" && errors.is_empty(),
            "{front:?}: no policy, {errors:?}"
        );
    }
}

/// S-16 on Windows: the client finds a password field focused that the brain
/// could not know of, refuses the brain's `type` line with `secure_field`
/// (nothing typed, no text in the refusal), the real brain asks "into a
/// password field", and after the user's answer either sends the line again
/// with `secure_ok` (yes: the client types it without checking again) or
/// ends the task (no: nothing typed). Returns the run, how the task ended
/// and what was typed; None when no brain is available.
fn password_field_run(mode: Mode, approve: bool) -> Option<(Client<WsTransport>, String, fakes::FakeHandles)> {
    password_field_run_with(mode, approve, None)
}

/// [`password_field_run`] with an input that, when `never_posts` is set,
/// posts nothing in Background and refuses with it (the Linux client).
fn password_field_run_with(
    mode: Mode,
    approve: bool,
    never_posts: Option<&str>,
) -> Option<(Client<WsTransport>, String, fakes::FakeHandles)> {
    use skydive_client_core::backend::FocusedField;

    let b = scripted("type \"hunter2\"\ndone \"typed\"\n")?;
    let private = mode == Mode::Background;
    let (backends, h) = fakes::backends(private.then_some(APP));
    *h.focused.borrow_mut() = FocusedField::Password;
    *h.never_posts.borrow_mut() = never_posts.map(String::from);
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.session_token = Some(b.token.clone());
    cfg.mode = mode;
    cfg.drive_consent = mode == Mode::Drive;
    cfg.confirm = if approve {
        ConfirmPolicy::Approve
    } else {
        ConfirmPolicy::Deny
    };
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, backends);
    c.start(Duration::from_secs(5)).unwrap();
    c.capture_once().unwrap();
    c.send_text("log me in").unwrap();
    let deadline = Instant::now() + Duration::from_secs(20);
    let mut last = Instant::now();
    let ended = loop {
        assert!(Instant::now() < deadline, "no end: {:?} {:?}", c.results, c.log);
        if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(100)).unwrap()
            && matches!(t.state.as_str(), "done" | "stopped")
        {
            break t.state;
        }
        if last.elapsed() > Duration::from_millis(500) {
            c.capture_once().unwrap();
            last = Instant::now();
        }
    };
    Some((c, ended, h))
}

fn typed(h: &fakes::FakeHandles) -> String {
    h.posted.borrow().iter().map(|(_, e)| format!("{e:?}")).collect()
}

#[test]
fn a_windows_client_refuses_a_password_field_the_brain_asks_and_a_yes_resends_with_secure_ok() {
    use skydive_client_core::secure::SECURE_FIELD;

    let Some((c, ended, h)) = password_field_run(Mode::Background, true) else {
        return;
    };
    // 1. The client's refusal: nothing typed, no text in it.
    let refused: Vec<_> = c
        .results
        .iter()
        .filter(|r| r.error.as_deref() == Some(SECURE_FIELD))
        .collect();
    assert_eq!(refused.len(), 1, "{:?}", c.results);
    // 2. The brain asked, as for a password field, without the text.
    let asked: Vec<&String> = c.log.iter().filter(|l| l.starts_with("confirm ")).collect();
    assert!(
        asked
            .iter()
            .any(|l| l.starts_with("confirm true") && l.contains("password field")),
        "{asked:?}"
    );
    assert!(!asked.iter().any(|l| l.contains("hunter2")), "{asked:?}");
    // 3. The line came back with `secure_ok`: the client typed it without a second check.
    assert_eq!(*h.focus_checks.borrow(), vec![KeysTo::Target(APP)], "one check only");
    assert!(typed(&h).contains("hunter2"), "{}", typed(&h));
    assert!(c.results.iter().filter(|r| r.ok).count() >= 1, "{:?}", c.results);
    assert_eq!(ended, "done", "{:?} {:?}", c.results, c.log);
    // No result the brain received carries the text.
    assert!(
        !c.results
            .iter()
            .any(|r| serde_json::to_string(r).unwrap().contains("hunter2")),
        "{:?}",
        c.results
    );
}

#[test]
fn a_windows_client_refuses_a_password_field_and_a_no_types_nothing() {
    use skydive_client_core::secure::SECURE_FIELD;

    let Some((c, ended, h)) = password_field_run(Mode::Background, false) else {
        return;
    };
    assert!(
        c.results.iter().any(|r| r.error.as_deref() == Some(SECURE_FIELD)),
        "{:?}",
        c.results
    );
    assert!(
        c.log
            .iter()
            .any(|l| l.starts_with("confirm false") && l.contains("password field")),
        "{:?}",
        c.log
    );
    assert!(h.posted.borrow().is_empty(), "nothing typed: {}", typed(&h));
    assert_eq!(*h.focus_checks.borrow(), vec![KeysTo::Target(APP)]);
    assert_ne!(ended, "done");
}

/// S-16 on Linux Background, which never posts keys: the model's `type`
/// into a focused password field fails with the Background refusal before
/// the client looks for a password field, so the real brain never asks "into
/// a password field" (a yes could not have typed anything) and nothing is
/// typed. Before the fix the client refused with `secure_field`, the brain
/// asked, and after a yes the line failed anyway.
#[test]
fn a_linux_background_client_fails_typing_before_the_password_question() {
    use skydive_client_core::secure::SECURE_FIELD;

    const LINUX_BACKGROUND: &str = "bad_command: background mode on Linux acts on elements only (press #N, type #N, focus #N); pointer and keys need drive mode";
    let Some((c, _ended, h)) = password_field_run_with(Mode::Background, true, Some(LINUX_BACKGROUND)) else {
        return;
    };
    assert!(
        c.results.iter().any(|r| r.error.as_deref() == Some(LINUX_BACKGROUND)),
        "{:?}",
        c.results
    );
    assert!(
        !c.results.iter().any(|r| r.error.as_deref() == Some(SECURE_FIELD)),
        "{:?}",
        c.results
    );
    let asked: Vec<&String> = c.log.iter().filter(|l| l.starts_with("confirm ")).collect();
    assert!(asked.is_empty(), "no question: {asked:?}");
    assert!(h.focus_checks.borrow().is_empty(), "the focus is never read");
    assert!(h.posted.borrow().is_empty(), "nothing typed: {}", typed(&h));
}

/// P-08: a client that lists windows declares `never_touch`, so the real
/// brain accepts its whole-screen session while the user's list is set (a
/// client that cannot is refused: journeys.rs). The client blacks out the
/// listed app's window in its frames, and refuses the model's click on it
/// with `never_touch`. The fake model runs in dry-run only, which refuses
/// what a real run would (as on macOS). Fake model, fake screen and fake
/// input: nothing on this machine is captured or touched.
#[test]
fn a_whole_screen_session_that_blacks_out_never_touch_apps_is_accepted_and_refuses_clicks_on_them() {
    use skydive_client_core::fakes::FakeWindows;
    use skydive_client_core::never_touch::{AppNames, AppWindow};

    let script = "click 100 100\n---\ndone \"clicked\"\n";
    let Some(b) = common::start(common::BrainOpts {
        script: Some(script),
        never_touch: vec!["1Password"],
        ..Default::default()
    }) else {
        return;
    };
    let window = |id: u64, name: &str, rect: [f64; 4]| AppWindow {
        id,
        owner: None,
        pid: Some(id as u32 + 100),
        apps: vec![AppNames {
            names: vec![name.into()],
            image: None,
        }],
        rect,
        visible: true,
        opaque: true,
        click_through: false,
    };
    let windows = FakeWindows::default();
    *windows.stack.borrow_mut() = vec![
        window(1, "1password", [0.0, 0.0, 600.0, 400.0]),
        window(2, "gedit", [0.0, 0.0, 1280.0, 800.0]),
    ];
    let (mut backends, h) = fakes::backends(None);
    backends.windows = Some(Box::new(windows.clone()));
    let mut cfg = ClientConfig::new("skydive-linux/0.1");
    cfg.session_token = Some(b.token.clone());
    let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, backends);
    let created = c
        .start(Duration::from_secs(5))
        .expect("the whole-screen session is accepted");
    assert_eq!(created.never_touch.as_deref(), Some(&["1Password".to_string()][..]));

    c.capture_once().unwrap();
    assert_eq!(
        h.blacked.borrow()[0],
        vec![[0.0, 0.0, 600.0, 400.0]],
        "blacked out in the frame"
    );
    c.send_text("click the button").unwrap();
    let deadline = Instant::now() + Duration::from_secs(20);
    let mut last = Instant::now();
    let ended = loop {
        assert!(Instant::now() < deadline, "no end: {:?} {:?}", c.results, c.log);
        if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(100)).unwrap()
            && matches!(t.state.as_str(), "done" | "stopped")
        {
            break t.state;
        }
        if last.elapsed() > Duration::from_millis(300) {
            c.capture_once().unwrap();
            last = Instant::now();
        }
    };
    let refused: Vec<_> = c
        .results
        .iter()
        .filter(|r| r.error.as_deref() == Some(skydive_client_core::never_touch::REFUSAL))
        .collect();
    assert_eq!(
        refused.len(),
        1,
        "the click on 1Password was refused: {:?} {ended}",
        c.results
    );
    // Every click the client planned landed elsewhere.
    for r in &c.results {
        let planned = r
            .observed
            .as_ref()
            .map(|o| o["planned"].to_string())
            .unwrap_or_default();
        assert!(!planned.contains("mouse_move 100.5 100.5"), "{:?}", c.results);
    }
    assert!(h.posted.borrow().is_empty(), "dry-run posts nothing");
    // The brain stops the task on the client's refusal.
    assert_eq!(ended, "stopped", "{:?}", c.log);
    assert!(
        h.blacked.borrow().iter().all(|b| b == &vec![[0.0, 0.0, 600.0, 400.0]]),
        "every frame: {:?}",
        h.blacked.borrow()
    );
}

#[test]
fn an_all_displays_frame_from_a_rust_client_is_accepted_and_its_clicks_map_per_display() {
    use skydive_client_core::fakes::FakeScreens;
    use skydive_client_core::protocol::DisplayInfo;

    // Two 640x800 displays, the second left of the primary (negative x):
    // one 1280x800 frame, the size of the fake's fixture JPEG, so the brain
    // checks the display rects against the picture it decodes.
    let script = "click 100 400\n---\ndone \"clicked\"\n";
    let Some(b) = scripted(script) else { return };
    let display = |id: u32, x: f64| DisplayInfo {
        id,
        width_pt: 640.0,
        height_pt: 800.0,
        scale: 1.0,
        origin: [x, 0.0],
    };
    let screens = FakeScreens::new(vec![display(1, 0.0), display(2, -640.0)]);
    let (mut backends, h) = fakes::backends(None);
    backends.capture = Box::new(screens.clone());
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.session_token = Some(b.token.clone());
    cfg.all_displays = true;
    let t = WsTransport::connect(&b.url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, backends);
    c.start(Duration::from_secs(5)).unwrap();
    assert!(c.capture_once().unwrap());
    let img = screens.composed.borrow().last().cloned().unwrap();
    assert_eq!((img.width, img.height), (1280, 800), "the fixture's size");
    c.send_text("click the left display").unwrap();
    let deadline = Instant::now() + Duration::from_secs(20);
    let mut last = Instant::now();
    let ended = loop {
        assert!(Instant::now() < deadline, "no end: {:?} {:?}", c.results, c.log);
        if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(100)).unwrap()
            && matches!(t.state.as_str(), "done" | "stopped")
        {
            break t.state;
        }
        if last.elapsed() > Duration::from_millis(300) {
            c.capture_once().unwrap();
            last = Instant::now();
        }
    };
    assert_eq!(ended, "done", "{:?} {:?}", c.results, c.log);
    // The brain checks `displays` against the picture (perception/layout.py)
    // and answers a bad list with a bad_event error: none came.
    assert!(
        !c.log.iter().any(|l| l.starts_with("brain error")),
        "the brain refused the frame metadata: {:?}",
        c.log
    );
    // Frame pixel (100, 400) is on display 2, whose top-left is (-640, 0).
    let click = c
        .results
        .iter()
        .find(|r| {
            r.observed
                .as_ref()
                .is_some_and(|o| o["planned"].to_string().contains("mouse_down"))
        })
        .unwrap_or_else(|| panic!("no click planned: {:?}", c.results));
    assert_eq!(
        click.observed.as_ref().unwrap()["planned"][0],
        "mouse_move -539.5 400.5"
    );
    assert!(c.results.iter().all(|r| r.ok), "{:?}", c.results);
    assert!(h.posted.borrow().is_empty(), "dry-run posts nothing");
    assert!(screens.grabs.borrow().is_empty(), "every frame showed both displays");
}
