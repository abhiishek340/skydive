//! The critical user journeys, end to end: this client core (fake OS
//! backends) against the real brain (`native/scripts/fake_brain.py`, scripted
//! model, no network, no key) over a loopback WebSocket. Each journey checks
//! what the user would see: task states and endings, what reached the app,
//! the errors shown.
//!
//! Runs when SKYDIVE_PYTHON points at a Python with the brain installed
//! (`make test-clients` and the rust-* CI jobs set it); skipped otherwise.

mod common;

use std::time::{Duration, Instant};

use common::{BrainOpts, FakeBrain, brain, scripted, start};
use skydive_client_core::backend::{AxAction, Backends};
use skydive_client_core::fakes::{self, FakeHandles};
use skydive_client_core::open::OpenTarget;
use skydive_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use skydive_client_core::protocol::{BrainEvent, Mode, TaskUpdated};
use skydive_client_core::safety::{ConfirmPolicy, UserEvent, UserEventKind};
use skydive_client_core::transport::WsTransport;
use skydive_client_core::{Client, ClientConfig};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_secs(5);

/// One client session: the client, its fake backends and every brain event it got.
struct Run {
    c: Client<WsTransport>,
    h: FakeHandles,
    events: Vec<BrainEvent>,
}

fn dry_run(b: &FakeBrain) -> ClientConfig {
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.session_token = Some(b.token.clone());
    cfg
}

/// Background mode in Private mode on the fixture app.
fn private(b: &FakeBrain, app: &str) -> ClientConfig {
    let mut cfg = dry_run(b);
    cfg.mode = Mode::Background;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: app.into(),
    };
    cfg
}

fn node(role: &str, title: &str, rect: [i64; 4]) -> AxNode {
    AxNode {
        role: role.into(),
        title: Some(title.into()),
        enabled: true,
        owner: Some(APP),
        rect,
        ..Default::default()
    }
}

/// The fixture app's text field, under the point the scripts click.
fn message_field() -> AxNode {
    node("field", "Message", [540, 340, 200, 40])
}

fn connect(b: &FakeBrain, cfg: ClientConfig, tree: Vec<AxNode>) -> Result<Run, String> {
    connect_with(b, cfg, tree, |_| {})
}

/// `connect`, with the fake backends changed first (`|b| b.open = None`: a
/// client that cannot open).
fn connect_with(
    b: &FakeBrain,
    cfg: ClientConfig,
    tree: Vec<AxNode>,
    change: impl FnOnce(&mut Backends),
) -> Result<Run, String> {
    let target = cfg.scope.binding();
    let (mut backends, h) = fakes::backends(target);
    change(&mut backends);
    h.tree.borrow_mut().extend(tree);
    let t = WsTransport::connect(&b.url, T)?;
    let mut c = Client::new(cfg, t, backends);
    c.start(T)?;
    Ok(Run {
        c,
        h,
        events: Vec::new(),
    })
}

fn open(b: &FakeBrain, cfg: ClientConfig, tree: Vec<AxNode>) -> Run {
    let mut r = connect(b, cfg, tree).expect("the session opens");
    r.c.capture_once().unwrap();
    r
}

impl Run {
    /// Pump brain events, sending a fresh frame now and then as a client
    /// does, until `pred` holds (it sees the run and the newest event).
    /// Panics with what the user saw on timeout.
    fn poll(&mut self, what: &str, pred: impl Fn(&Run, Option<&BrainEvent>) -> bool) -> Option<BrainEvent> {
        let deadline = Instant::now() + Duration::from_secs(20);
        let mut frame = Instant::now();
        while Instant::now() < deadline {
            let ev = self.c.pump(Duration::from_millis(50)).unwrap();
            if let Some(e) = &ev {
                self.events.push(e.clone());
            }
            if pred(self, ev.as_ref()) {
                return ev;
            }
            if frame.elapsed() > Duration::from_millis(250) {
                self.c.capture_once().unwrap();
                frame = Instant::now();
            }
        }
        panic!(
            "no {what}: tasks {:?} said {:?} log {:?} results {:?}",
            self.tasks(),
            self.c.said,
            self.c.log,
            self.c.results
        );
    }

    /// Until an event matches.
    fn until(&mut self, what: &str, pred: impl Fn(&BrainEvent) -> bool) -> BrainEvent {
        self.poll(what, |_, e| e.is_some_and(&pred)).unwrap()
    }

    /// Until the task titled `title` is in `state`.
    fn task(&mut self, title: &str, state: &str) -> TaskUpdated {
        let ev = self.until(
            &format!("task {title:?} {state}"),
            |e| matches!(e, BrainEvent::TaskUpdated(t) if t.title == title && t.state == state),
        );
        let BrainEvent::TaskUpdated(t) = ev else { unreachable!() };
        t
    }

    /// Pump for `d` more, sending frames, without waiting for anything.
    fn settle(&mut self, d: Duration) {
        let deadline = Instant::now() + d;
        while Instant::now() < deadline {
            if let Some(ev) = self.c.pump(Duration::from_millis(50)).unwrap() {
                self.events.push(ev);
            }
            self.c.capture_once().unwrap();
        }
    }

    /// Every task state the user saw, in order, without repeats.
    fn tasks(&self) -> Vec<(String, String)> {
        let mut out: Vec<(String, String)> = Vec::new();
        for e in &self.events {
            if let BrainEvent::TaskUpdated(t) = e {
                let seen = (t.title.clone(), t.state.clone());
                let last = out.iter().rev().find(|(title, _)| *title == t.title);
                if last != Some(&seen) {
                    out.push(seen);
                }
            }
        }
        out
    }

    fn errors(&self) -> Vec<(String, String)> {
        self.events
            .iter()
            .filter_map(|e| match e {
                BrainEvent::Error(x) => Some((x.code.clone(), x.message.clone())),
                _ => None,
            })
            .collect()
    }

    fn lines(&self) -> Vec<String> {
        self.events
            .iter()
            .filter_map(|e| match e {
                BrainEvent::Commands(c) => Some(c.cmds.iter().map(|c| c.line.clone()).collect::<Vec<_>>()),
                _ => None,
            })
            .flatten()
            .collect()
    }

    /// The lines that act (not the model's `done` and `say`).
    fn actions(&self) -> Vec<String> {
        let words = ["done ", "say "];
        self.lines()
            .into_iter()
            .filter(|l| !words.iter().any(|w| l.starts_with(w)))
            .collect()
    }

    fn escape_twice(&mut self) {
        let t = self.c.now();
        for dt in [0.0, 0.3] {
            let esc = UserEvent {
                kind: UserEventKind::KeyDown { escape: true },
                tag: 0,
                t: t + dt,
            };
            self.c.on_user_event(esc).unwrap();
        }
    }
}

fn ending(t: &TaskUpdated) -> (String, String) {
    let e = t.ending.as_ref().expect("a finished task says how it ended");
    (e.status.clone(), e.reason.clone())
}

// ------------------------------------------------------------ 1. typed request

/// The user types a request; the model plans; every command is acknowledged
/// and lands in the target app; the task ends done, with the model's words.
#[test]
fn a_typed_request_is_planned_acted_and_done() {
    let script = "click 640 360\ntype \"hello there\"\ndone \"typed the greeting\"\n";
    let Some(b) = scripted(script) else { return };
    let mut r = open(&b, private(&b, "FixtureApp"), vec![message_field()]);
    r.c.send_text("say hello in the message box").unwrap();
    let active = r.task("say hello in the message box", "active");
    assert!(active.ending.is_none(), "a running task has no ending yet");
    let done = r.task("say hello in the message box", "done");
    let (status, reason) = ending(&done);
    assert_eq!(status, "done", "{reason}");
    assert!(reason.contains("Typed the greeting"), "{reason}");
    assert_eq!(r.actions(), ["click 640 360", "type \"hello there\""]);
    assert!(r.c.results.len() >= 2, "{:?}", r.c.results);
    assert!(
        r.c.results.iter().all(|x| x.ok),
        "every command acknowledged: {:?}",
        r.c.results
    );
    let posted = r.h.posted.borrow();
    assert!(!posted.is_empty(), "the click and the text reached the app");
    assert!(posted.iter().all(|(m, _)| *m == Mode::Background));
    assert!(r.errors().is_empty(), "{:?}", r.errors());
}

// ---------------------------------------------------------------- 2. the queue

/// A second request while one runs waits as a queued task and starts only
/// after the first has ended.
#[test]
fn a_second_request_waits_and_runs_after_the_first() {
    let Some(b) = scripted("wait 1500\ndone \"waited\"\n") else {
        return;
    };
    let mut r = open(&b, dry_run(&b), vec![]);
    r.c.send_text("first").unwrap();
    r.task("first", "active");
    r.c.send_text("second").unwrap();
    r.task("second", "queued");
    r.task("second", "done");
    let seen = r.tasks();
    let at = |title: &str, state: &str| {
        seen.iter()
            .position(|(t, s)| t == title && s == state)
            .unwrap_or_else(|| panic!("{title} never {state}: {seen:?}"))
    };
    assert!(at("first", "done") < at("second", "active"), "{seen:?}");
    assert!(at("second", "queued") < at("first", "done"), "{seen:?}");
    assert!(r.errors().is_empty(), "{:?}", r.errors());
}

// ---------------------------------------------------------------- 3. stop

/// Esc twice mid-task: nothing more runs, the held key is let go, the
/// waiting request never starts, and the user sees both tasks stopped.
#[test]
fn stop_mid_task_releases_held_input_and_cancels_the_queue() {
    let script = "hold shift\nwait 10000\nrelease shift\ndone \"held shift\"\n";
    let Some(b) = scripted(script) else { return };
    let mut r = open(&b, private(&b, "FixtureApp"), vec![message_field()]);
    r.c.send_text("hold shift for a while").unwrap();
    r.task("hold shift for a while", "active");
    r.poll("the held key", |r, _| !r.h.held.borrow().names().is_empty());
    assert_eq!(r.h.held.borrow().names(), ["shift"]);
    r.c.send_text("then type a word").unwrap();
    r.task("then type a word", "queued");

    r.escape_twice();
    r.until("Paused", |e| matches!(e, BrainEvent::Label(l) if l.label == "Paused"));
    let first = r.task("hold shift for a while", "stopped");
    assert_eq!(ending(&first).0, "stopped", "{first:?}");
    let queued = r.task("then type a word", "stopped");
    let (status, reason) = ending(&queued);
    assert_eq!(status, "stopped");
    assert!(reason.contains("you stopped"), "{reason}");
    assert!(r.h.held.borrow().names().is_empty(), "nothing stays held");
    assert!(
        r.h.released.borrow().iter().any(|names| names == &["shift"]),
        "the stop let go of shift: {:?}",
        r.h.released.borrow()
    );

    // Nothing more reaches the app, and the waiting request never started.
    let posted = r.h.posted.borrow().len();
    r.settle(Duration::from_millis(800));
    assert_eq!(r.h.posted.borrow().len(), posted, "nothing posted after the stop");
    assert!(
        !r.tasks().contains(&("then type a word".into(), "active".into())),
        "{:?}",
        r.tasks()
    );
    assert!(r.c.stopped());
}

// ------------------------------------------------------------ 4. confirmation

// The fixture frame never changes, so the model says done on its next turn
// (a press and done in one reply would fail the done check and repeat).
const SEND: &str = "press #1\n---\ndone \"sent the message\"\n";

fn send_button() -> AxNode {
    node("button", "Send", [600, 300, 80, 30])
}

/// Pressing Send asks first. A no: nothing reaches the app and the task does
/// not end done.
#[test]
fn a_risky_action_asks_and_a_no_posts_nothing() {
    let Some(b) = scripted(SEND) else { return };
    let mut cfg = private(&b, "FixtureApp");
    cfg.confirm = ConfirmPolicy::Deny;
    let mut r = open(&b, cfg, vec![send_button()]);
    r.c.send_text("send it").unwrap();
    r.until("the question", |e| matches!(e, BrainEvent::ConfirmRequest(_)));
    r.poll("the task's end", |r, _| {
        r.tasks()
            .iter()
            .any(|(title, s)| title == "send it" && (s == "done" || s == "stopped"))
    });
    assert!(r.c.log.iter().any(|l| l.starts_with("confirm false")), "{:?}", r.c.log);
    assert!(r.h.acted.borrow().is_empty(), "{:?}", r.h.acted.borrow());
    assert!(r.h.posted.borrow().is_empty());
    assert!(
        r.actions().is_empty(),
        "the denied line never went out: {:?}",
        r.lines()
    );
    let last = r.events.iter().rev().find_map(|e| match e {
        BrainEvent::TaskUpdated(t) if t.title == "send it" => Some(t.clone()),
        _ => None,
    });
    let (status, reason) = ending(&last.unwrap());
    assert_ne!(status, "done", "{reason}");
}

/// The same request, approved: the press reaches the Send button and the task ends done.
#[test]
fn a_risky_action_asks_and_a_yes_runs_it() {
    let Some(b) = scripted(SEND) else { return };
    let mut cfg = private(&b, "FixtureApp");
    cfg.confirm = ConfirmPolicy::Approve;
    let mut r = open(&b, cfg, vec![send_button()]);
    r.c.send_text("send it").unwrap();
    let asked = r.until("the question", |e| matches!(e, BrainEvent::ConfirmRequest(_)));
    if let BrainEvent::ConfirmRequest(q) = asked {
        assert!(q.summary.contains("Send"), "the user sees what is asked: {}", q.summary);
    }
    let done = r.task("send it", "done");
    assert_eq!(ending(&done).0, "done");
    assert_eq!(r.actions(), ["press #1"]);
    assert!(r.c.log.iter().any(|l| l.starts_with("confirm true")), "{:?}", r.c.log);
    assert_eq!(*r.h.acted.borrow(), [("Send".to_string(), AxAction::Press)]);
}

// ------------------------------------------------------- 5. never-touch, Private

/// A Private session on a never-touch app is refused at the start, and so is
/// a whole-screen session from a client that cannot black those apps out.
#[test]
fn a_never_touch_app_cannot_be_shared() {
    let Some(b) = start(BrainOpts {
        never_touch: vec!["1Password"],
        ..Default::default()
    }) else {
        return;
    };
    // The user is told why, in the brain's words.
    let err = connect(&b, private(&b, "1Password"), vec![]).err().expect("refused");
    // The "never touch" prefix is what cli::session_refused reads (exit 4 and its hint).
    assert!(err.starts_with("brain closed the session: never touch: "), "{err}");
    assert!(err.contains("never-touch list"), "{err}");
    let err = connect(&b, dry_run(&b), vec![]).err().expect("refused");
    assert!(err.contains("cannot black out never-touch apps"), "{err}");
    // Another app is fine.
    connect(&b, private(&b, "FixtureApp"), vec![]).expect("a Private session on another app");
}

/// One request in a Private session on the fixture app, with 1Password on
/// the never-touch list; returns the run once the task has ended, and how.
fn private_request(script: &str, request: &str) -> Option<(Run, TaskUpdated)> {
    let b = start(BrainOpts {
        script: Some(script),
        never_touch: vec!["1Password"],
        ..Default::default()
    })?;
    let mut r = open(&b, private(&b, "FixtureApp"), vec![message_field()]);
    r.c.send_text(request).unwrap();
    let ev = r.until("the task's end", |e| {
        matches!(e, BrainEvent::TaskUpdated(t) if t.title == request && (t.state == "done" || t.state == "stopped"))
    });
    let BrainEvent::TaskUpdated(t) = ev else { unreachable!() };
    drop(b);
    Some((r, t))
}

/// In a Private session the model cannot open a never-touch app: the line
/// never reaches the client, nothing is posted, and the task stops.
#[test]
fn a_never_touch_app_is_never_opened() {
    let Some((r, t)) = private_request("open \"1Password\"\ndone \"opened\"\n", "look up the wifi code") else {
        return;
    };
    assert_eq!(ending(&t).0, "stopped", "{t:?}");
    assert!(r.lines().is_empty(), "the open never went out: {:?}", r.lines());
    assert!(r.h.posted.borrow().is_empty());
    // The ending says why, not a generic "command failed or denied": the
    // line, the app and the list that blocked it.
    let errors = r.errors();
    assert_eq!(errors.len(), 1, "{errors:?}");
    let (code, message) = &errors[0];
    assert_eq!(code, "stopped", "{message}");
    assert!(message.contains("open \"1Password\""), "{message}");
    assert!(message.contains("never-touch list"), "{message}");
    assert!(!message.contains("command failed"), "{message}");
    assert_eq!(&ending(&t).1, message, "the ending and the error say the same");
}

/// Private mode stays on its target: opening another app is refused by the
/// client, whether the model plans it or the user types it as an instant
/// command. Nothing is posted, nothing outside the target is read, and the
/// user is told why.
#[test]
fn private_mode_stays_on_the_target_app() {
    let planned = "open \"Notes\"\ndone \"opened\"\n";
    let Some((r, _)) = private_request(planned, "find what I wrote yesterday") else {
        return;
    };
    let opens: Vec<_> = r.lines().into_iter().filter(|l| l.starts_with("open")).collect();
    assert!(!opens.is_empty(), "{:?}", r.lines());
    let refused =
        r.c.results
            .iter()
            .filter(|x| x.error.as_deref() == Some("off_target_app"))
            .count();
    assert_eq!(refused, opens.len(), "every open was refused: {:?}", r.c.results);
    assert!(r.h.posted.borrow().is_empty());
    assert!(r.h.ax_reads.borrow().iter().all(|t| *t == APP));

    let Some((r, t)) = private_request("done \"nothing\"\n", "open my notes") else {
        return;
    };
    let (status, reason) = ending(&t);
    assert_eq!(status, "error");
    assert!(reason.contains("it is outside the shared app"), "{reason}");
    assert_eq!(
        r.errors().first().map(|e| e.0.as_str()),
        Some("instant"),
        "{:?}",
        r.errors()
    );
    assert!(r.h.posted.borrow().is_empty());
}

/// One typed request to a Windows or Linux client in a Private session on
/// the fixture app; `opener: false` is a client without a launcher.
fn typed_open(b: &FakeBrain, client: &str, request: &str, opener: bool) -> (Run, String, String) {
    let mut cfg = ClientConfig {
        client_name: client.into(),
        platform: ClientConfig::new(client).platform,
        ..private(b, "FixtureApp")
    };
    cfg.confirm = ConfirmPolicy::Deny;
    let mut r = connect_with(b, cfg, vec![message_field()], |bk| {
        if !opener {
            bk.open = None;
        }
    })
    .expect("the session opens");
    r.c.capture_once().unwrap();
    r.c.send_text(request).unwrap();
    let ev = r.until("the task's end", |e| {
        matches!(e, BrainEvent::TaskUpdated(t) if t.title == request && (t.state == "done" || t.state == "stopped"))
    });
    let BrainEvent::TaskUpdated(t) = ev else { unreachable!() };
    let (status, reason) = ending(&t);
    (r, status, reason)
}

/// A Windows or Linux client without a launcher (it does not declare
/// `open`): a typed "open" ends saying so, not as a blocked safety check,
/// and nothing reaches the client.
#[test]
fn an_open_typed_to_a_client_without_a_launcher_says_it_cannot_open() {
    let Some(b) = scripted("done \"nothing\"\n") else {
        return;
    };
    for client in ["skydive-windows/0.1", "skydive-linux/0.1"] {
        for request in ["open FixtureApp", "open Notes"] {
            let (r, status, reason) = typed_open(&b, client, request, false);
            assert_eq!(status, "error", "{client} {request}: {reason}");
            assert!(
                reason.contains("this client cannot open apps"),
                "{client} {request}: {reason}"
            );
            assert!(!reason.contains("safety check"), "{reason}");
            assert!(r.lines().is_empty(), "nothing went to the client: {:?}", r.lines());
            assert!(r.h.posted.borrow().is_empty() && r.h.acted.borrow().is_empty());
        }
    }
}

/// A Windows or Linux client with a launcher declares `open`: "open
/// FixtureApp" reaches it and opens the shared app, brought forward because
/// the user asked; "open Notes" is outside the shared app and nothing opens.
#[test]
fn an_open_typed_to_a_client_with_a_launcher_opens_the_shared_app() {
    let Some(b) = scripted("done \"nothing\"\n") else {
        return;
    };
    for client in ["skydive-windows/0.1", "skydive-linux/0.1"] {
        let (r, status, reason) = typed_open(&b, client, "open FixtureApp", true);
        assert_eq!(status, "done", "{client}: {reason}");
        assert_eq!(r.lines(), ["open \"FixtureApp\""], "{client}");
        let opened = r.h.opened.borrow().clone();
        assert_eq!(opened.len(), 1, "{opened:?}");
        assert!(
            matches!(&opened[0], (OpenTarget::App(a), true) if a.name == "FixtureApp"),
            "{opened:?}"
        );
        assert!(r.h.posted.borrow().is_empty());

        let (r, status, reason) = typed_open(&b, client, "open Notes", true);
        assert_eq!(status, "error", "{client}: {reason}");
        assert!(reason.contains("it is outside the shared app"), "{client}: {reason}");
        assert!(r.h.opened.borrow().is_empty());
    }
}

/// A name nothing matches goes back as `open_not_found`; the brain then
/// hands the request to the model (here a scripted one that gives up).
#[test]
fn an_open_of_an_unknown_name_is_not_found() {
    let Some(b) = scripted("done \"nothing\"\n") else {
        return;
    };
    let (r, status, reason) = typed_open(&b, "skydive-linux/0.1", "open Nothing Like It", true);
    assert!(r.h.opened.borrow().is_empty());
    let refused: Vec<_> = r.c.results.iter().filter_map(|x| x.error.clone()).collect();
    assert_eq!(refused, ["open_not_found"], "{status}: {reason}");
}

// ------------------------------------------------------------- 6. instant

/// "scroll down" runs at once, without a model: this brain's model needs a
/// key that is not set, and the scroll still runs and the task ends done.
#[test]
fn an_instant_command_needs_no_model() {
    let Some(b) = start(BrainOpts {
        provider: Some("openrouter:test/planner"),
        ..Default::default()
    }) else {
        return;
    };
    let mut r = open(&b, dry_run(&b), vec![]);
    r.c.send_text("scroll down").unwrap();
    let done = r.task("scroll down", "done");
    assert_eq!(ending(&done).0, "done", "{done:?}");
    assert!(!r.actions().is_empty());
    assert!(r.actions().iter().all(|l| l.starts_with("scroll")), "{:?}", r.lines());
    assert!(r.c.results.iter().all(|x| x.ok), "{:?}", r.c.results);
    assert!(r.errors().is_empty(), "{:?}", r.errors());
}

// ------------------------------------------------------------- 7. session auth

/// Only a client that knows this brain run's token gets a session; a wrong
/// or missing proof is refused and nothing is acted on.
#[test]
fn a_wrong_proof_is_refused_and_the_right_one_accepted() {
    let Some(b) = brain() else { return };
    let mut wrong = dry_run(&b);
    wrong.session_token = Some("0".repeat(64));
    let err = connect(&b, wrong, vec![]).err().expect("a wrong proof is refused");
    assert!(err.contains("authentication failed: wrong session proof"), "{err}");
    let mut none = dry_run(&b);
    none.session_token = None;
    let err = connect(&b, none, vec![]).err().expect("no proof is refused");
    assert!(err.contains("authentication failed"), "{err}");
    let r = connect(&b, dry_run(&b), vec![]).expect("the right proof opens the session");
    assert!(r.c.session.as_deref().is_some_and(|s| s.starts_with("s_")));
}

// ------------------------------------------------- 8. restart and config errors

/// The brain restarts on the same port (with a new token): the open session
/// ends with a clear error, the old token is refused, and a new session works.
#[test]
fn the_client_reconnects_after_the_brain_restarts() {
    let Some(a) = brain() else { return };
    let port = a.port;
    let old_token = a.token.clone();
    let mut r = open(&a, dry_run(&a), vec![]);
    r.c.send_text("scroll down").unwrap();
    r.task("scroll down", "done");
    a.stop();
    let err = (0..100)
        .find_map(|_| r.c.pump(Duration::from_millis(50)).err())
        .expect("the session ends when the brain goes away");
    assert!(err.starts_with("brain closed the session"), "{err}");

    let Some(b) = start(BrainOpts {
        port,
        ..Default::default()
    }) else {
        return;
    };
    assert_eq!(b.port, port);
    let mut stale = dry_run(&b);
    stale.session_token = Some(old_token);
    let err = connect(&b, stale, vec![])
        .err()
        .expect("the old run's token is refused");
    assert!(err.contains("wrong session proof"), "{err}");
    let mut r = open(&b, dry_run(&b), vec![]);
    r.c.send_text("scroll down").unwrap();
    assert_eq!(ending(&r.task("scroll down", "done")).0, "done");
}

/// A model without its key: the user is told which key is missing, no task
/// hangs, and the session stays usable.
#[test]
fn a_missing_key_is_reported_and_the_session_stays_usable() {
    let Some(b) = start(BrainOpts {
        provider: Some("openrouter:test/planner"),
        ..Default::default()
    }) else {
        return;
    };
    let mut r = open(&b, dry_run(&b), vec![]);
    r.c.send_text("reply to the last email").unwrap();
    let err = r.until("the error", |e| matches!(e, BrainEvent::Error(_)));
    let BrainEvent::Error(err) = err else { unreachable!() };
    assert_eq!(err.code, "missing_key", "{err:?}");
    assert!(err.message.contains("OPENROUTER_API_KEY"), "{}", err.message);
    r.c.send_text("scroll down").unwrap();
    assert_eq!(ending(&r.task("scroll down", "done")).0, "done");
}

/// A model that cannot be set up (here a scripted model whose script file
/// cannot be read): the error says which model and why, in plain words, not
/// "Invalid event or busy session"; the session stays usable.
#[test]
fn an_unreadable_model_script_is_reported() {
    let missing = common::repo().join(".scratch/fake-brain/no-such-script.txt");
    let Some(b) = start(BrainOpts {
        provider: Some("fake:scripted"),
        env: vec![("SKYDIVE_FAKE_SCRIPT_FILE", missing.display().to_string())],
        ..Default::default()
    }) else {
        return;
    };
    let mut r = open(&b, dry_run(&b), vec![]);
    r.c.send_text("do something").unwrap();
    let err = r.until("the error", |e| matches!(e, BrainEvent::Error(_)));
    let BrainEvent::Error(err) = err else { unreachable!() };
    assert_eq!(err.code, "task", "{err:?}");
    assert!(err.message.starts_with("Cannot use fake:scripted"), "{err:?}");
    assert!(err.message.contains("cannot read"), "{err:?}");
    assert!(!err.message.contains("Traceback"), "{err:?}");
    assert!(r.tasks().is_empty(), "no task was left running: {:?}", r.tasks());
    r.c.send_text("scroll down").unwrap();
    assert_eq!(ending(&r.task("scroll down", "done")).0, "done");
}
