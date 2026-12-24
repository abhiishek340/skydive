//! A whole client session against a scripted brain in memory, with the fake
//! OS backends. Nothing on this machine is captured or touched.

use std::time::{Duration, Instant};

use serde_json::{Value, json};
use skydive_client_core::backend::{FocusedField, FrontApp, KeysTo};
use skydive_client_core::fakes::{self, FakeHandles};
use skydive_client_core::media;
use skydive_client_core::open::OpenTarget;
use skydive_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use skydive_client_core::protocol::*;
use skydive_client_core::safety::{ConfirmPolicy, Decision, UserEvent, UserEventKind};
use skydive_client_core::secure::SECURE_FIELD;
use skydive_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use skydive_client_core::{Client, ClientConfig};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    /// The next text event from the client (binary frames are returned as `media`).
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (kind, ts, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({"kind": kind as u8, "ts": ts, "seq": seq}))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        let (k, d) = self.next();
        assert_eq!(k, kind, "{d}");
        d
    }
    fn idle(&mut self) -> bool {
        self.0.recv(Duration::from_millis(20)).unwrap().is_none()
    }
}

fn session(mode: Mode, private: bool) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(private.then_some(APP));
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.mode = mode;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert_eq!(create["mode"], json!(mode.as_str()));
    (c, brain, handles)
}

fn command(brain: &mut Brain, c: &mut Client<MemTransport>, cmds: Value) -> Vec<Value> {
    brain.say("computer.commands", json!({ "cmds": cmds }));
    c.pump(T).unwrap();
    brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone()
}

fn button(title: &str, rect: [i64; 4], enabled: bool) -> AxNode {
    AxNode {
        role: "button".into(),
        title: Some(title.into()),
        enabled,
        owner: Some(APP),
        rect,
        ..Default::default()
    }
}

#[test]
fn frames_say_they_were_captured_after_the_inputs_before_them() {
    // The brain's settle counts a frame captured after a command's `at` as
    // showing that command, even when the frame beats the acknowledgement.
    let (mut c, mut brain, _h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let first = brain.expect("media.frame.meta")["captured"].as_f64().unwrap();
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"}]),
    );
    let at = r[0]["at"].as_f64().unwrap();
    assert!(first <= at);
    std::thread::sleep(Duration::from_millis(2));
    assert!(c.capture_once().unwrap());
    let ts = brain.expect("media")["ts"].as_f64().unwrap();
    let captured = brain.expect("media.frame.meta")["captured"].as_f64().unwrap();
    assert!(at < captured && captured <= ts, "{at} < {captured} <= {ts}");
}

#[test]
fn commands_inherit_the_batch_frame_unless_they_name_their_own() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], 1);
    brain.expect(ev::FRAME_META);
    let mut send = |batch| {
        brain.say(ev::COMMANDS, batch);
        c.pump(T).unwrap();
        brain.expect(ev::COMMAND_RESULTS)["results"].take()
    };

    let results = send(json!({"frame_seq": 1, "cmds": [
        {"cmd_id": "batch", "line": "click 10 20"},
        {"cmd_id": "legacy", "line": "click 10 20", "seq": 99},
        {"cmd_id": "own", "line": "click 10 20", "frame_seq": 0, "seq": 1}
    ]}));
    assert_eq!(results[0]["ok"], true, "{results}");
    assert_eq!(results[0]["observed"]["planned"][0], "mouse_move 10.5 20.5");
    assert_eq!(results[1]["ok"], true);
    assert_eq!(results[2]["error"], "no_frame_mapping");

    let results = send(json!({"frame_seq": 99, "cmds": [
        {"cmd_id": "override", "line": "click 10 20", "frame_seq": 1},
        {"cmd_id": "unavailable", "line": "click 10 20", "seq": 1}
    ]}));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["error"], "no_frame_mapping");

    let results = send(json!({"cmds": [
        {"cmd_id": "legacy", "line": "click 10 20", "seq": 1},
        {"cmd_id": "missing", "line": "click 10 20"}
    ]}));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["error"], "no_frame_mapping");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn full_screen_dry_run_plans_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], json!(1));
    let meta = brain.expect("media.frame.meta");
    assert_eq!((meta["width"].clone(), meta.get("region")), (json!(1280), None));
    assert!(brain.idle(), "no element table without a bound target");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c2", "line": "type \"hello\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c3", "line": "say \"hi\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c4", "line": "click 640 360", "frame_seq": 99, "mode": "dry-run"},
            {"cmd_id": "c5", "line": "click 640 360", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c6", "line": "press #1", "frame_seq": 1, "mode": "dry-run", "element": {"table": "t1", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"));
    assert_eq!(
        r[0]["observed"]["planned"],
        json!(["mouse_move 640.5 360.5", "mouse_down left", "mouse_up left"])
    );
    assert_eq!(r[1]["observed"]["planned"], json!(["unicode 5 chars"]));
    assert_eq!(r[2]["observed"]["via"], json!("noop"));
    assert_eq!(r[3]["error"], json!("no_frame_mapping"));
    assert!(r[4]["error"].as_str().unwrap().starts_with("bad_command: mode drive"));
    assert_eq!(r[5]["error"], json!("no_target_app"));
    assert!(h.posted.borrow().is_empty(), "dry-run never posts");
    assert!(h.ax_reads.borrow().is_empty(), "no app is read without a target");
}

#[test]
fn confirmations_are_denied_and_queries_never_read_other_apps() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert_eq!(c.cfg.confirm, ConfirmPolicy::Deny);
    brain.say(
        "confirm.request",
        json!({"confirm_id": "k1", "cmd_id": "c1", "summary": "press return (send)", "countdown_s": 60}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "k1", "approved": false})
    );
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("ax.result"),
        json!({"query_id": "q1", "app": null, "elements": []})
    );
    assert!(h.ax_reads.borrow().is_empty());
}

#[test]
fn private_background_session_acts_on_the_target_without_the_pointer() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend([
        button("Search", [600, 300, 80, 30], true),
        button("Later", [100, 100, 80, 30], false),
    ]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["region"], json!([92.0, 92.0, 816.0, 516.0]));
    assert_eq!(meta["windows"], json!(1));
    let table = brain.expect("ax.elements");
    assert_eq!(table["table"], json!("t1"));
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["enabled"], json!(false));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert_eq!(brain.expect("ax.elements")["unchanged"], json!(true));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "type #1 \"Jev\"", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c3", "line": "press #2", "frame_seq": 2, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 2, "mode": "background", "element": {"table": "t9", "n": 1}},
            {"cmd_id": "c5", "line": "click 10 10", "frame_seq": 2, "mode": "background"},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[1]["observed"]["via"], json!("ax-insert"));
    assert_eq!(r[2]["error"], json!("element_disabled"));
    assert_eq!(r[3]["error"], json!("stale_target"));
    assert_eq!(r[4]["observed"]["via"], json!("pid-events"));
    assert_eq!(h.acted.borrow().len(), 2);
    assert!(h.posted.borrow().iter().all(|(m, _)| *m == Mode::Background));

    // The element moved: the old table no longer holds.
    h.tree.borrow_mut()[0].rect = [10, 10, 80, 30];
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c6", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)}]),
    );
    assert_eq!(r[0]["error"], json!("stale_target"));
    // Queries answer with the target's elements only.
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    let res = brain.expect("ax.result");
    assert_eq!(res["app"], json!("FixtureApp"));
    assert_eq!(res["elements"].as_array().unwrap().len(), 2);
    assert!(h.ax_reads.borrow().iter().all(|b| *b == APP));
}

#[test]
fn private_capture_stops_for_good_when_the_pid_is_reused() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    h.alive.borrow_mut().insert(APP.pid, 999); // same pid, another process
    assert!(!c.capture_once().unwrap());
    h.alive.borrow_mut().insert(APP.pid, APP.start_time);
    assert!(!c.capture_once().unwrap(), "latched");
    assert!(brain.idle(), "nothing sent after the guard tripped");
    assert_eq!(*h.grabs.borrow(), 2);
    assert!(c.log.iter().any(|l| l.contains("pid was reused")));
}

#[test]
fn escape_twice_nacks_and_stops_every_later_command() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(c.on_user_event(esc(1.4)).unwrap(), Decision::KillAll);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": [], "released": []})
    );
    assert!(c.stopped());
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "background"}]),
    );
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.posted.borrow().is_empty());
    assert!(!c.capture_once().unwrap());
}

#[test]
fn guide_mode_refuses_every_acting_command_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::Guide, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    let el = json!({"table": "t1", "n": 1});
    // A brain (buggy or compromised) sending acting lines in guide: every one refused here.
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c2", "line": "press return", "frame_seq": 1},
            {"cmd_id": "c3", "line": "type \"hi\"", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c5", "line": "focus #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c6", "line": "scroll 10 10 0 3", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c7", "line": "say \"It is the blue button\"", "frame_seq": 1, "mode": "guide"},
        ]),
    );
    for res in &r[..6] {
        assert_eq!(res["ok"], json!(false), "{res}");
        assert_eq!(res["error"], json!("bad_command: guide mode never acts"), "{res}");
    }
    assert_eq!(r[6]["observed"]["via"], json!("noop"), "say is not input");
    assert!(h.posted.borrow().is_empty(), "nothing posted in guide");
    assert!(h.acted.borrow().is_empty(), "no accessibility action in guide");
}

#[test]
fn windows_private_session_announces_the_selected_display_before_the_first_frame() {
    use skydive_client_core::backend::{Capture, Frame};
    use skydive_client_core::privacy::{CapturePlan, WindowInfo};

    struct Screens(fakes::FakeCapture);

    impl Capture for Screens {
        fn displays(&self) -> Vec<DisplayInfo> {
            let screen = |id, origin| DisplayInfo {
                id,
                origin,
                ..self.0.display.clone()
            };
            vec![
                screen(1, [0.0, 0.0]),
                screen(3, [1280.0, 0.0]),
                screen(7, [-1280.0, -200.0]),
            ]
        }
        fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
            let d = self.displays().into_iter().find(|d| d.id == display)?;
            Some([d.origin[0], d.origin[1], d.width_pt, d.height_pt])
        }
        fn windows(&self) -> Vec<WindowInfo> {
            vec![WindowInfo {
                owner: APP,
                rect: [-1280.0, -200.0, 1280.0, 800.0],
                on_screen: true,
            }]
        }
        fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.0.grab(display, plan)
        }
    }

    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "test"}));
    let (mut backends, h) = fakes::backends(Some(APP));
    let mut capture = fakes::FakeCapture::new();
    capture.owner = Some(APP);
    backends.capture = Box::new(Screens(capture));
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.scope = CaptureScope::Private {
        display: 7,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    let create: SessionCreate = serde_json::from_value(brain.expect("session.create")).unwrap();
    assert_eq!(create.displays.iter().map(|d| d.id).collect::<Vec<_>>(), [7, 1, 3]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["display"], 7);
    assert_eq!(meta["region"], json!([-1280.0, -200.0, 1280.0, 800.0]));
    brain.expect("ax.elements");
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "p", "line": "click 10 10", "frame_seq": 1, "mode": "dry-run"}]),
    );
    assert_eq!(r[0]["observed"]["planned"][0], "mouse_move -1269.5 -189.5");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn session_create_carries_the_platform() {
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let mut c = Client::new(
        ClientConfig::new("skydive-windows/0.1"),
        client_end,
        fakes::backends(None).0,
    );
    c.start(Duration::from_secs(1)).unwrap();
    assert_eq!(brain.expect("session.create")["platform"], json!("windows"));
    let (_, mut brain2) = {
        let (client_end, brain_end) = mem_pair();
        let mut b = Brain(brain_end);
        b.say("session.created", json!({"session": "s_2", "brain": "skydive/0.1"}));
        let mut c = Client::new(
            ClientConfig::new("skydive-test/0.1"),
            client_end,
            fakes::backends(None).0,
        );
        c.start(Duration::from_secs(1)).unwrap();
        (c, b)
    };
    assert_eq!(
        brain2.expect("session.create").get("platform"),
        None,
        "absent means macos"
    );
}

fn drive_session() -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(None);
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    (c, brain, handles)
}

fn cmd(id: &str, line: &str) -> Value {
    json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "drive"})
}

/// A monitor that hands out one batch of user events per poll, in order.
fn monitor(polls: Vec<Vec<UserEvent>>) -> Box<dyn FnMut() -> Vec<UserEvent>> {
    let mut polls = polls.into_iter();
    Box::new(move || polls.next().unwrap_or_default())
}

const CLICK: UserEvent = UserEvent {
    kind: UserEventKind::MouseDown,
    tag: 0,
    t: 1.0,
};

fn esc(t: f64) -> UserEvent {
    UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    }
}

#[test]
fn escape_twice_releases_what_the_agent_holds() {
    let (mut c, mut brain, h) = drive_session();
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "hold control"), cmd("c2", "hold mouse")]),
    );
    assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
    assert_eq!(h.held.borrow().names(), ["control", "mouse_left"]);
    c.on_user_event(esc(1.0)).unwrap();
    // The first Esc while the agent holds keys is already a takeover: it lets go.
    let first = brain.expect("computer.input.nack");
    assert_eq!(first["scope"], json!("user-input"));
    assert_eq!(first["released"], json!(["control", "mouse_left"]));
    assert_eq!(c.on_user_event(esc(1.3)).unwrap(), Decision::KillAll);
    assert_eq!(brain.expect("computer.input.nack")["scope"], json!("escape"));
    assert!(h.held.borrow().is_empty());
    let posted = h.posted.borrow();
    let tail: Vec<String> = posted.iter().rev().take(2).map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        tail,
        ["key_up control", "mouse_up left"],
        "button up, then the key, actually posted"
    );
}

#[test]
fn a_stop_mid_drag_lets_go_where_the_button_went_down() {
    // Esc twice, a takeover or exit while the agent drags: letting go over
    // whatever the pointer was dragged onto would fire it.
    let lines = ["move 10 72", "hold mouse", "move 640 360"];
    for stop in ["esc", "exit"] {
        let (mut c, mut brain, h) = drive_session();
        let batch: Vec<Value> = lines
            .iter()
            .enumerate()
            .map(|(i, l)| cmd(&format!("c{i}"), l))
            .collect();
        let r = command(&mut brain, &mut c, json!(batch));
        assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
        let down = h.posted.borrow()[0].1.to_string(); // the move before the button went down
        if stop == "esc" {
            c.on_user_event(esc(1.0)).unwrap();
        } else {
            drop(c);
        }
        let posted = h.posted.borrow();
        let tail: Vec<String> = posted.iter().rev().take(2).rev().map(|(_, e)| e.to_string()).collect();
        assert_eq!(tail, [down.as_str(), "mouse_up left"], "{stop}");
        assert!(h.held.borrow().is_empty());
    }
    // The brain's own `release all` ends the drag where the pointer is.
    let (mut c, mut brain, h) = drive_session();
    let mut batch: Vec<Value> = lines
        .iter()
        .enumerate()
        .map(|(i, l)| cmd(&format!("c{i}"), l))
        .collect();
    batch.push(cmd("c9", "release all"));
    command(&mut brain, &mut c, json!(batch));
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(posted.len(), 4, "{posted:?}"); // no move back
    assert_eq!(posted[3], "mouse_up left");
}

#[test]
fn takeover_fires_while_a_batch_runs_and_the_rest_never_runs() {
    let (mut c, mut brain, h) = drive_session();
    // Nothing before c1; the user clicks before c2.
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK]]));
    brain.say(
        "computer.commands",
        json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "press a"), cmd("c3", "press b")]}),
    );
    c.pump(T).unwrap();
    let nack = brain.expect("computer.input.nack");
    assert_eq!(
        nack,
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(results[0]["ok"], json!(true));
    for r in &results[1..] {
        assert_eq!(r["error"], json!("bad_command: interrupted by the user"));
    }
    let keys: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        keys,
        ["key_down shift", "key_up shift"],
        "c2 and c3 never posted, shift let go"
    );
}

#[test]
fn escape_twice_mid_batch_stops_before_the_next_command_in_any_mode() {
    // Background: takeover is off, Esc twice still stops the batch at once.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![esc(1.0), esc(1.2)]]));
    let bg = |id: &str, n: u32| json!({"cmd_id": id, "line": format!("click {n} {n}"), "frame_seq": 1, "mode": "background"});
    brain.say(
        "computer.commands",
        json!({"cmds": [bg("c1", 10), bg("c2", 20), bg("c3", 30)]}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": ["c2", "c3"], "released": []})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(
        results.iter().map(|r| r["ok"].as_bool().unwrap()).collect::<Vec<_>>(),
        [true, false, false]
    );
    assert!(c.stopped());
    assert_eq!(h.posted.borrow().len(), 3, "only c1's move, down and up");
    // Every later batch is refused.
    let r = command(&mut brain, &mut c, json!([bg("c4", 40)]));
    assert_eq!(r[0]["error"], json!("bad_command: stopped by the user"));
    assert_eq!(h.posted.borrow().len(), 3);
}

#[test]
fn the_runner_loop_sees_takeover_while_the_agent_holds_a_key() {
    // Between brain messages nothing is in flight; a held key still makes the agent busy.
    let (mut c, mut brain, h) = drive_session();
    command(&mut brain, &mut c, json!([cmd("c1", "hold control")]));
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt);
    assert_eq!(brain.expect("computer.input.nack")["released"], json!(["control"]));
    assert!(h.held.borrow().is_empty());
    // Nothing held, nothing in flight: a click is the user's own business.
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Ignore);
}

#[test]
fn background_mode_never_takes_over_but_esc_twice_still_stops() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK], vec![CLICK]]));
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c1", "click 10 10"), bg("c2", "click 20 20")]),
    );
    assert!(
        r.iter().all(|r| r["ok"] == json!(true)),
        "the user keeps working elsewhere: {r:?}"
    );
    assert_eq!(h.posted.borrow().len(), 6);
    c.set_user_monitor(monitor(vec![vec![esc(2.0), esc(2.2)]]));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    assert!(c.stopped());
}

/// A Background session that has pressed the Search button once, with the
/// fake reporting `before` as the foreground and an action raising `raises`.
fn pressed_once(before: Option<u64>, raises: Option<u64>) -> (Client<MemTransport>, Brain, FakeHandles, Value) {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    *h.foreground.borrow_mut() = before;
    *h.raises.borrow_mut() = raises;
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    let el = json!({"table": "t1", "n": 1});
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "press #1", "frame_seq": 1, "mode": "background", "element": el}]),
    );
    (c, brain, h, r[0].clone())
}

/// The user clicks while two background clicks run: the nack, if any, and the results.
fn clicks_while_two_run(c: &mut Client<MemTransport>, brain: &mut Brain) -> (Option<Value>, Vec<Value>) {
    c.set_user_monitor(Box::new(|| vec![CLICK]));
    let bg = |id: &str, n: u32| json!({"cmd_id": id, "line": format!("click {n} {n}"), "frame_seq": 1, "mode": "background"});
    brain.say("computer.commands", json!({"cmds": [bg("c2", 10), bg("c3", 20)]}));
    c.pump(T).unwrap();
    let (mut nack, mut results) = (None, vec![]);
    while results.len() < 2 {
        match brain.next() {
            (k, d) if k == "computer.input.nack" => nack = Some(d),
            (k, d) if k == "computer.command.results" => results.extend(d["results"].as_array().unwrap().clone()),
            (k, d) => panic!("{k}: {d}"),
        }
    }
    (nack, results)
}

#[test]
fn a_background_action_that_takes_the_foreground_turns_takeover_on() {
    // upstream #747: a UIA pattern activated the target's window.
    let (mut c, mut brain, _, first) = pressed_once(Some(1), Some(2));
    assert_eq!(first["observed"]["via"], json!("ax-press"));
    assert_eq!(first["observed"]["foreground"], json!("taken"));
    let (nack, r) = clicks_while_two_run(&mut c, &mut brain);
    assert_eq!(
        nack,
        Some(json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": []}))
    );
    assert!(
        r.iter()
            .all(|r| r["error"] == json!("bad_command: interrupted by the user")),
        "{r:?}"
    );
}

#[test]
fn background_keeps_takeover_off_while_the_foreground_stays_or_is_unknown() {
    for (before, raises) in [(Some(1), None), (Some(1), Some(1)), (None, Some(2))] {
        let (mut c, mut brain, _, first) = pressed_once(before, raises);
        assert_eq!(first["observed"].get("foreground"), None, "{before:?} {raises:?}");
        let (nack, r) = clicks_while_two_run(&mut c, &mut brain);
        assert_eq!(nack, None, "{before:?} {raises:?}");
        assert!(r.iter().all(|r| r["ok"] == json!(true)), "{before:?} {raises:?}: {r:?}");
    }
}

#[test]
fn a_failed_post_releases_and_so_do_release_all_and_exit() {
    let (mut c, mut brain, h) = drive_session();
    // Windows cuts the post short after the first event of `press control+c`.
    *h.fail_after.borrow_mut() = Some(1);
    let r = command(&mut brain, &mut c, json!([cmd("c1", "press control+c")]));
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.held.borrow().is_empty(), "control was let go");
    assert!(
        h.released.borrow().contains(&vec!["control".to_string()]),
        "{:?}",
        h.released.borrow()
    );
    assert_eq!(h.posted.borrow().last().unwrap().1.to_string(), "key_up control");
    // `release all` lets go of everything.
    command(&mut brain, &mut c, json!([cmd("c2", "hold shift")]));
    let r = command(&mut brain, &mut c, json!([cmd("c3", "release all")]));
    assert_eq!(r[0]["observed"]["released"], json!(["shift"]));
    // Exit (or an error unwinding the client) lets go too.
    command(&mut brain, &mut c, json!([cmd("c4", "hold option")]));
    drop(c);
    assert_eq!(h.released.borrow().last().unwrap(), &vec!["option".to_string()]);
    assert!(h.held.borrow().is_empty());
}

/// A session for `open`: `never_touch` is what session.created lists, and
/// `opener: false` takes the fake launcher away (a client that cannot open).
fn open_session(
    mode: Mode,
    private: bool,
    never_touch: Value,
    opener: bool,
) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, handles) = fakes::backends(private.then_some(APP));
    if !opener {
        backends.open = None;
    }
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.mode = mode;
    cfg.drive_consent = mode == Mode::Drive;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    brain.say(
        "session.created",
        json!({"session": "s_1", "brain": "skydive/0.1", "never_touch": never_touch}),
    );
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    let caps: Vec<&str> = create["capabilities"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap())
        .collect();
    assert_eq!(caps.contains(&OPEN_CAPABILITY), opener, "{caps:?}");
    (c, brain, handles)
}

fn open_line(c: &mut Client<MemTransport>, brain: &mut Brain, name: &str, mode: Mode, front: bool) -> Value {
    let mut cmd = json!({"cmd_id": "c1", "line": format!("open \"{name}\""), "mode": mode.as_str()});
    if front {
        cmd["front"] = json!(true);
    }
    command(brain, c, json!([cmd])).remove(0)
}

fn opened(h: &FakeHandles) -> Vec<(String, bool)> {
    h.opened
        .borrow()
        .iter()
        .map(|(t, front)| {
            let what = match t {
                OpenTarget::App(a) => format!("app {}", a.name),
                OpenTarget::Folder(p) => format!("folder {p}"),
                OpenTarget::Link(u) => format!("link {u}"),
            };
            (what, *front)
        })
        .collect()
}

#[test]
fn a_client_with_a_launcher_says_it_opens_and_one_without_says_it_cannot() {
    let (mut c, mut brain, _) = open_session(Mode::DryRun, false, json!([]), false);
    let r = open_line(&mut c, &mut brain, "Notepad", Mode::DryRun, false);
    assert_eq!(r["observed"], json!({"via": "dry-run", "planned": ["open"]}));
    let (mut c, mut brain, h) = open_session(Mode::Background, true, json!([]), false);
    let r = open_line(&mut c, &mut brain, "Notepad", Mode::Background, false);
    assert_eq!(r["error"], json!("off_target_app"));
    let r = open_line(&mut c, &mut brain, "fixtureapp.exe", Mode::Background, false);
    assert_eq!(
        r["error"],
        json!("bad_command: this client cannot open apps or folders yet")
    );
    assert!(h.posted.borrow().is_empty());
    open_session(Mode::DryRun, false, json!([]), true); // asserts `open` is declared
}

#[test]
fn dry_run_resolves_and_reports_the_kind_and_launches_nothing() {
    let (mut c, mut brain, h) = open_session(Mode::DryRun, false, json!([]), true);
    for (name, kind) in [
        ("Notepad", "app"),
        ("chrome", "app"),
        ("vs code", "app"),
        ("Downloads", "folder"),
        ("~/Documents", "folder"),
        ("https://example.com/a", "url"),
        ("mailto:a@example.com?subject=Hi", "draft"),
    ] {
        let r = open_line(&mut c, &mut brain, name, Mode::DryRun, false);
        assert_eq!(
            r["observed"],
            json!({"via": "dry-run", "planned": ["open"], "open": kind}),
            "{name}"
        );
    }
    for (name, code) in [
        ("Nothing Like It", "open_not_found"),
        ("Music folder", "open_not_found"), // no such folder on this computer
        ("no", "open_not_found"),           // too short for a loose match
        ("file:///etc/passwd", "open_scheme_refused"),
        ("ms-settings:display", "open_scheme_refused"),
        ("https://user@example.com", "open_invalid_url"),
    ] {
        let r = open_line(&mut c, &mut brain, name, Mode::DryRun, false);
        let error = r["error"].as_str().unwrap();
        assert_eq!(error.split(':').next(), Some(code), "{name}: {error}");
    }
    assert!(h.opened.borrow().is_empty());
}

#[test]
fn drive_opens_and_brings_forward() {
    let (mut c, mut brain, h) = open_session(Mode::Drive, false, json!([]), true);
    let r = open_line(&mut c, &mut brain, "chrome", Mode::Drive, false);
    assert_eq!(r["observed"], json!({"via": "launcher", "open": "app"}));
    open_line(&mut c, &mut brain, "Downloads folder", Mode::Drive, false);
    open_line(&mut c, &mut brain, "https://example.com", Mode::Drive, false);
    assert_eq!(
        opened(&h),
        [
            ("app Google Chrome".to_string(), true),
            ("folder /home/example/Downloads".to_string(), true),
            ("link https://example.com".to_string(), true),
        ]
    );
    // A launcher error is the result.
    *h.fail_launch.borrow_mut() = Some("open_failed: ShellExecuteW 0x2".into());
    let r = open_line(&mut c, &mut brain, "Notes", Mode::Drive, false);
    assert_eq!(r["error"], json!("open_failed: ShellExecuteW 0x2"));
    assert!(h.posted.borrow().is_empty(), "open posts no input");
}

#[test]
fn background_opens_only_the_target_and_front_brings_it_forward() {
    let (mut c, mut brain, h) = open_session(Mode::Background, true, json!([]), true);
    let r = open_line(&mut c, &mut brain, "FixtureApp", Mode::Background, false);
    assert_eq!(r["observed"], json!({"via": "launcher", "open": "app"}));
    assert_eq!(opened(&h), [("app FixtureApp".to_string(), false)], "no focus taken");
    // Everything else is refused before anything launches.
    for name in [
        "Notepad",
        "Downloads",
        "~/Documents",
        "https://example.com",
        "mailto:a@example.com",
    ] {
        let r = open_line(&mut c, &mut brain, name, Mode::Background, true);
        assert_eq!(r["error"], json!("off_target_app"), "{name}");
    }
    assert_eq!(h.opened.borrow().len(), 1);
    // A link opens when its handler is the target; a draft never does.
    *h.link_handler.borrow_mut() = fakes::fake_apps().into_iter().find(|a| a.name == "FixtureApp");
    let r = open_line(&mut c, &mut brain, "https://example.com", Mode::Background, false);
    assert_eq!(r["observed"]["open"], json!("url"));
    let r = open_line(&mut c, &mut brain, "mailto:a@example.com", Mode::Background, false);
    assert_eq!(r["error"], json!("off_target_app"));
    // The user's own open brings it forward, and their input takes over from then on.
    let r = open_line(&mut c, &mut brain, "fixtureapp", Mode::Background, true);
    assert_eq!(
        r["observed"],
        json!({"via": "launcher", "open": "app", "foreground": "taken"})
    );
    assert!(h.opened.borrow().last().unwrap().1);
    assert!(
        c.log.iter().any(|l| l.contains("user input now takes over")),
        "{:?}",
        c.log
    );
    // The target answers to its process names too (`--private pid:N`).
    h.process_names.borrow_mut().push("/apps/bin/notepad".into());
    let r = open_line(&mut c, &mut brain, "Notepad", Mode::Background, false);
    assert_eq!(r["observed"]["open"], json!("app"));
}

#[test]
fn never_touch_apps_are_refused_by_name_and_by_what_the_name_resolved_to() {
    let list = json!(["1Password", "Google Chrome", "Mail"]);
    let (mut c, mut brain, h) = open_session(Mode::Drive, false, list, true);
    for name in ["1Password", "1password app", "chro", "Google Chrome", "Mail"] {
        let r = open_line(&mut c, &mut brain, name, Mode::Drive, true);
        assert_eq!(
            r["error"],
            json!("never_touch: that would reach an app the user marked never touch"),
            "{name}"
        );
    }
    // A link whose handler is listed (by any of its names) is refused too.
    let mut mail = fakes::fake_apps().remove(1);
    mail.generic = vec!["Mail Client".into()];
    *h.link_handler.borrow_mut() = Some(mail);
    let r = open_line(&mut c, &mut brain, "mailto:a@example.com", Mode::Drive, false);
    assert_eq!(r["error"].as_str().unwrap().split(':').next(), Some("never_touch"));
    // The same refusals in dry-run, and nothing launched.
    let (mut c, mut brain, _) = open_session(Mode::DryRun, false, json!(["Visual Studio Code"]), true);
    let r = open_line(&mut c, &mut brain, "vs code", Mode::DryRun, false);
    assert_eq!(r["error"].as_str().unwrap().split(':').next(), Some("never_touch"));
    assert!(h.opened.borrow().is_empty());
    // Other apps still open.
    let r = open_line(&mut c, &mut brain, "Notes", Mode::DryRun, false);
    assert_eq!(r["observed"]["open"], json!("app"));
}

#[test]
fn skydive_never_opens_itself() {
    let (mut c, mut brain, h) = open_session(Mode::Drive, false, json!([]), true);
    let r = open_line(&mut c, &mut brain, "SkyDive", Mode::Drive, true);
    assert_eq!(
        r["error"],
        json!("own_window: that would reach SkyDive itself, not the app")
    );
    // This client's own program under another name.
    h.open_apps.borrow_mut().push(skydive_client_core::open::AppEntry {
        name: "Helper".into(),
        launch: "/apps/Helper".into(),
        program: Some("/apps/bin/skydive-test".into()),
        ..Default::default()
    });
    let r = open_line(&mut c, &mut brain, "Helper", Mode::Drive, true);
    assert_eq!(r["error"].as_str().unwrap().split(':').next(), Some("own_window"));
    // A link that would open in it.
    *h.link_handler.borrow_mut() = fakes::fake_apps().into_iter().find(|a| a.name == "SkyDive");
    let r = open_line(&mut c, &mut brain, "https://example.com", Mode::Drive, true);
    assert_eq!(r["error"].as_str().unwrap().split(':').next(), Some("own_window"));
    assert!(h.opened.borrow().is_empty());
}

#[test]
fn guide_never_opens() {
    let (mut c, mut brain, h) = open_session(Mode::Guide, false, json!([]), true);
    let r = open_line(&mut c, &mut brain, "Notes", Mode::Guide, true);
    assert_eq!(r["error"], json!("bad_command: guide mode never acts"));
    assert!(h.opened.borrow().is_empty());
}

#[test]
fn client_state_never_names_another_app() {
    let (mut c, mut brain, _) = session(Mode::DryRun, true);
    let other = FrontApp {
        binding: Some(TargetBinding { pid: 7, start_time: 7 }),
        name: "notepad".into(),
        title: Some("Anna - notes.txt".into()),
        ..Default::default()
    };
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(&other)).unwrap();
    let state = brain.expect("client.state");
    assert_eq!(state["frontmost_app"], Value::Null);
    // An explicit null, never a left-out key: each report replaces the one
    // before, and the brain must not keep the target "in front" (spec ClientState).
    assert!(state.get("frontmost_app").is_some(), "frontmost_app is sent as null");
    assert!(state.get("window_title").is_none(), "nor its window title");
    let me = FrontApp {
        binding: Some(APP),
        name: "fixtureapp".into(),
        title: Some("Chat with Anna".into()),
        ..Default::default()
    };
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(&me)).unwrap();
    let state = brain.expect("client.state");
    assert_eq!(state["frontmost_app"], json!("FixtureApp"));
    assert_eq!(state["window_title"], json!("Chat with Anna"));
}

/// A session whose OS tells which app is in front (fakes::FakeForeground).
fn session_with_front(
    mode: Mode,
    private: bool,
    interval: Duration,
) -> (Client<MemTransport>, Brain, FakeHandles, fakes::FakeForeground) {
    session_with_front_and_list(mode, private, interval, json!(null))
}

/// [`session_with_front`] with a never-touch list in `session.created`.
fn session_with_front_and_list(
    mode: Mode,
    private: bool,
    interval: Duration,
    never_touch: Value,
) -> (Client<MemTransport>, Brain, FakeHandles, fakes::FakeForeground) {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, handles) = fakes::backends(private.then_some(APP));
    let front = fakes::FakeForeground::default();
    backends.front = Some(Box::new(front.clone()));
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.mode = mode;
    cfg.state_interval = interval;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    let mut c = Client::new(cfg, client_end, backends);
    // Before the session exists nothing is read or sent.
    assert!(!c.report_state().unwrap());
    assert_eq!(*front.reads.borrow(), 0);
    let mut created = json!({"session": "s_1", "brain": "skydive/0.1"});
    if !never_touch.is_null() {
        created["never_touch"] = never_touch;
    }
    brain.say("session.created", created);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    (c, brain, handles, front)
}

fn app(binding: Option<TargetBinding>, name: &str) -> Option<FrontApp> {
    Some(FrontApp {
        binding,
        name: name.into(),
        ..Default::default()
    })
}

fn titled(binding: Option<TargetBinding>, name: &str, title: &str) -> Option<FrontApp> {
    Some(FrontApp {
        binding,
        name: name.into(),
        title: Some(title.into()),
        ..Default::default()
    })
}

#[test]
fn full_screen_sends_the_window_title_on_change_cleaned_and_capped() {
    let (mut c, mut brain, _h, front) = session_with_front(Mode::DryRun, false, Duration::ZERO);
    *front.front.borrow_mut() = titled(None, "whatsapp", "Anna Lee - WhatsApp");
    assert!(c.report_state().unwrap());
    let state = brain.expect("client.state");
    assert_eq!(state["frontmost_app"], json!("whatsapp"));
    assert_eq!(state["window_title"], json!("Anna Lee - WhatsApp"));
    // Unchanged: nothing more goes out.
    assert!(!c.report_state().unwrap());
    // The title alone changing (another chat in the same app) is a change.
    *front.front.borrow_mut() = titled(None, "whatsapp", "Bob - WhatsApp");
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["window_title"], json!("Bob - WhatsApp"));
    // Control and bidirectional characters go; at most 200 characters.
    let long = format!("Anna\u{1b}[2J\n\u{202e}{}", "é".repeat(500));
    *front.front.borrow_mut() = titled(None, "whatsapp", &long);
    assert!(c.report_state().unwrap());
    let sent = brain.expect("client.state")["window_title"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(sent.starts_with("Anna [2J é"));
    assert_eq!(sent.chars().count(), 200);
    // A title with nothing left, or none at all: the key is left out.
    *front.front.borrow_mut() = titled(None, "whatsapp", " \u{0}\t ");
    assert!(c.report_state().unwrap());
    assert!(brain.expect("client.state").get("window_title").is_none());
    *front.front.borrow_mut() = app(None, "whatsapp");
    assert!(!c.report_state().unwrap(), "no title either way: no change");
    assert!(brain.idle());
}

#[test]
fn a_window_title_change_is_sent_at_most_once_per_interval() {
    let (mut c, mut brain, _h, front) = session_with_front(Mode::DryRun, false, Duration::from_millis(150));
    *front.front.borrow_mut() = titled(None, "code", "main.rs");
    assert!(c.report_state().unwrap());
    brain.expect("client.state");
    // A title that changes on every keystroke is read once per interval.
    for i in 0..5 {
        *front.front.borrow_mut() = titled(None, "code", &format!("● main.rs {i}"));
        assert!(!c.report_state().unwrap(), "within the interval");
    }
    assert!(brain.idle());
    std::thread::sleep(Duration::from_millis(160));
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["window_title"], json!("● main.rs 4"));
    assert_eq!(*front.reads.borrow(), 2);
}

#[test]
fn a_never_touch_apps_window_title_is_never_sent() {
    let list = json!(["KeePassXC", r"C:\Program Files\Vault\vault.exe"]);
    let (mut c, mut brain, _h, front) = session_with_front_and_list(Mode::DryRun, false, Duration::ZERO, list);
    *front.front.borrow_mut() = titled(None, "whatsapp", "Anna Lee - WhatsApp");
    assert!(c.report_state().unwrap());
    assert_eq!(
        brain.expect("client.state")["window_title"],
        json!("Anna Lee - WhatsApp")
    );
    // Listed by the name the session reports.
    *front.front.borrow_mut() = titled(None, "keepassxc", "Passwords.kdbx - KeePassXC");
    assert!(c.report_state().unwrap());
    let state = brain.expect("client.state");
    assert_eq!(state["frontmost_app"], json!("keepassxc"));
    assert!(state.get("window_title").is_none());
    // Listed by another name it answers to (a Windows image path, a WM_CLASS).
    let mut vault = titled(None, "vault", "Anna's logins").unwrap();
    vault.names = skydive_client_core::never_touch::AppNames {
        names: vec!["vault".into()],
        image: Some(r"C:\Program Files\Vault\vault.exe".into()),
    };
    *front.front.borrow_mut() = Some(vault);
    assert!(c.report_state().unwrap());
    let state = brain.expect("client.state");
    assert_eq!(state["frontmost_app"], json!("vault"));
    assert!(state.get("window_title").is_none());
    let mut kp = titled(None, "kp2", "Anna's logins").unwrap();
    kp.names = skydive_client_core::never_touch::AppNames {
        names: vec!["kp2".into(), "keepassxc".into(), "KeePassXC".into()],
        image: None,
    };
    *front.front.borrow_mut() = Some(kp);
    assert!(c.report_state().unwrap());
    assert!(brain.expect("client.state").get("window_title").is_none());
    assert!(brain.idle());
}

#[test]
fn private_mode_never_sends_another_apps_window_title() {
    let (mut c, mut brain, _h, front) = session_with_front(Mode::DryRun, true, Duration::ZERO);
    *front.front.borrow_mut() = titled(Some(TargetBinding { pid: 8, start_time: 8 }), "mail", "Anna - Inbox");
    assert!(c.report_state().unwrap());
    let state = brain.expect("client.state");
    assert_eq!(state["frontmost_app"], Value::Null);
    assert!(state.get("window_title").is_none());
    // Another title in another app: still nothing to say.
    *front.front.borrow_mut() = titled(Some(TargetBinding { pid: 8, start_time: 8 }), "mail", "Bob - Inbox");
    assert!(!c.report_state().unwrap());
    // The same pid with another start time is another instance: not the target.
    let reused = TargetBinding {
        pid: APP.pid,
        start_time: APP.start_time + 1,
    };
    *front.front.borrow_mut() = titled(Some(reused), "fixtureapp", "Anna - Inbox");
    assert!(!c.report_state().unwrap());
    assert!(brain.idle());
    // The target in front: its own title.
    *front.front.borrow_mut() = titled(Some(APP), "fixtureapp", "Chat with Anna");
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["window_title"], json!("Chat with Anna"));
}

#[test]
fn full_screen_reports_the_app_in_front_when_it_changes() {
    let (mut c, mut brain, h, front) = session_with_front(Mode::DryRun, false, Duration::ZERO);
    let notepad = Some(TargetBinding { pid: 9, start_time: 3 });
    *front.front.borrow_mut() = app(notepad, "notepad");
    *front.pointer.borrow_mut() = Some(Point { x: 640.0, y: 360.0 });
    assert!(c.report_state().unwrap());
    let state = brain.expect("client.state");
    assert_eq!(state["frontmost_app"], json!("notepad"));
    assert_eq!(state["pointer"], json!({"x": 640.0, "y": 360.0}));
    assert_eq!(state["held"], json!([]));
    // Unchanged (the pointer moving is no change): nothing more goes out.
    *front.pointer.borrow_mut() = Some(Point { x: 10.0, y: 10.0 });
    assert!(!c.report_state().unwrap());
    assert!(brain.idle());
    // Another app comes to the front.
    *front.front.borrow_mut() = app(None, "firefox");
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("firefox"));
    // No app in front (the desktop, a locked screen): null, once.
    *front.front.borrow_mut() = None;
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["frontmost_app"], Value::Null);
    assert!(!c.report_state().unwrap());
    // A key the agent holds is a change too: the brain checks keys under it.
    h.held
        .borrow_mut()
        .apply(&skydive_client_core::plan::PlannedEvent::KeyDown { key: "shift".into() });
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["held"], json!(["shift"]));
    assert!(brain.idle());
}

#[test]
fn the_app_in_front_is_read_at_most_once_per_interval() {
    let (mut c, mut brain, _h, front) = session_with_front(Mode::DryRun, false, Duration::from_millis(150));
    *front.front.borrow_mut() = app(None, "notepad");
    assert!(c.report_state().unwrap());
    brain.expect("client.state");
    *front.front.borrow_mut() = app(None, "firefox");
    for _ in 0..5 {
        assert!(!c.report_state().unwrap(), "within the interval");
    }
    assert_eq!(*front.reads.borrow(), 1, "the OS was asked once");
    assert!(brain.idle());
    std::thread::sleep(Duration::from_millis(160));
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("firefox"));
    assert_eq!(*front.reads.borrow(), 2);
}

#[test]
fn private_mode_reports_only_the_target_by_its_name() {
    let (mut c, mut brain, _h, front) = session_with_front(Mode::DryRun, true, Duration::ZERO);
    *front.front.borrow_mut() = app(Some(TargetBinding { pid: 7, start_time: 7 }), "keepass");
    *front.pointer.borrow_mut() = Some(Point { x: 1.0, y: 1.0 });
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["frontmost_app"], Value::Null);
    // Another app with another name in front: still null, so no report.
    *front.front.borrow_mut() = app(Some(TargetBinding { pid: 8, start_time: 8 }), "notepad");
    assert!(!c.report_state().unwrap());
    assert!(brain.idle());
    // The target in front: its session name, whatever the reader called it.
    *front.front.borrow_mut() = app(Some(APP), "fixtureapp");
    assert!(c.report_state().unwrap());
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("FixtureApp"));
}

#[test]
fn the_app_in_front_after_commands_reaches_the_brain_before_their_results() {
    // The brain checks the next line against the app the client last
    // reported: a line that brought another app forward is reported first.
    let (mut c, mut brain, _h, front) = session_with_front(Mode::DryRun, false, Duration::from_secs(3600));
    *front.front.borrow_mut() = app(None, "notepad");
    assert!(c.report_state().unwrap());
    brain.expect("client.state");
    *front.front.borrow_mut() = app(None, "firefox");
    brain.say(
        "computer.commands",
        json!({"cmds": [{"cmd_id": "c1", "line": "click 640 360", "frame_seq": 0, "mode": "dry-run"}]}),
    );
    c.pump(T).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("firefox"));
    brain.expect("computer.command.results");
    assert!(brain.idle());
}

#[test]
fn a_client_that_cannot_tell_the_app_in_front_sends_no_state() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    assert!(!c.report_state().unwrap());
    assert!(brain.idle());
}

#[test]
fn a_wait_holds_back_later_commands_and_the_session_stays_responsive() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let ids = |v: Value| -> Vec<Value> {
        let results = v["results"].as_array().unwrap();
        results.iter().map(|r| r["cmd_id"].clone()).collect()
    };
    let start = Instant::now();
    let line = |id: &str, line: &str| json!({"cmd_id": id, "line": line});
    brain.say(
        "computer.commands",
        json!({"cmds": [line("c1", "say \"a\""), line("c2", "wait 150"), line("c3", "say \"b\"")]}),
    );
    c.pump(T).unwrap();
    assert_eq!(ids(brain.expect("computer.command.results")), ["c1"]);
    // Frames, queries and more commands are handled while it waits.
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    brain.expect("ax.result");
    brain.say("computer.commands", json!({"cmds": [line("c4", "say \"c\"")]}));
    c.pump(T).unwrap();
    assert!(brain.idle(), "c4 keeps its place in the queue");
    while c.results.len() < 4 {
        c.pump(Duration::from_secs(5)).unwrap(); // returns when the wait is over, not after 5 s
    }
    let took = start.elapsed();
    assert!(
        took >= Duration::from_millis(150) && took < Duration::from_secs(3),
        "{took:?}"
    );
    assert_eq!(ids(brain.expect("computer.command.results")), ["c2", "c3", "c4"]);
}

#[test]
fn stop_cuts_a_wait_short_and_drops_what_follows() {
    let batch = json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "wait 60"), cmd("c3", "press a")]});
    let (mut c, mut brain, h) = drive_session();
    brain.say("computer.commands", batch.clone());
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    assert_eq!(c.on_user_event(CLICK).unwrap(), Decision::Interrupt);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let refused = brain.expect("computer.command.results")["results"].clone();
    assert_eq!(refused[1]["error"], json!("bad_command: interrupted by the user"));

    // The brain ends the task: nothing is sent back, and Shift comes up.
    brain.say("computer.commands", batch);
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    brain.say("computer.label.updated", json!({"label": "Paused"}));
    std::thread::sleep(Duration::from_millis(80)); // the wait is over too, but the task ended first
    c.pump(T).unwrap();
    c.pump(Duration::ZERO).unwrap();
    assert!(brain.idle());
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    let once = ["key_down shift", "key_up shift"];
    assert_eq!(posted, [once, once].concat(), "never `press a`");
}

// T3.5: a capture or accessibility error is retried within a budget instead
// of ending the run at once.

#[test]
fn a_transient_capture_error_skips_one_frame_and_the_run_goes_on() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    *h.fail_grabs.borrow_mut() = 1;
    assert!(!c.capture_once().unwrap(), "no frame this time");
    assert!(brain.idle(), "nothing is sent for a failed grab");
    assert!(
        c.log.iter().any(|l| l.starts_with("capture failed (1/5)")),
        "{:?}",
        c.log
    );
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
}

#[test]
fn a_capture_error_that_persists_still_ends_the_run() {
    let (mut c, _brain, h) = session(Mode::DryRun, false);
    let budget = skydive_client_core::session::RETRY_BUDGET;
    // A success in between starts the count again.
    *h.fail_grabs.borrow_mut() = budget;
    for _ in 0..budget {
        assert!(!c.capture_once().unwrap());
    }
    assert!(c.capture_once().unwrap());
    *h.fail_grabs.borrow_mut() = budget + 1;
    for _ in 0..budget {
        assert!(!c.capture_once().unwrap());
    }
    let err = c.capture_once().unwrap_err();
    assert!(
        err.starts_with("capture failed 6 times in a row: capture: frame not ready"),
        "{err}"
    );
}

#[test]
fn a_transient_accessibility_error_sends_the_frame_without_a_table() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    *h.fail_reads.borrow_mut() = 1;
    assert!(c.capture_once().unwrap(), "the frame still goes out");
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert!(brain.idle(), "no element table for that frame");
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let table = brain.expect("ax.elements");
    assert_eq!(table["elements"].as_array().unwrap().len(), 1);
}

#[test]
fn a_failed_element_query_is_not_reported_as_no_elements() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.expect("ax.elements");
    *h.fail_reads.borrow_mut() = 1;
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    // No reply: the brain's query times out as unknown, not as an empty app.
    assert!(brain.idle());
    brain.say("ax.query", json!({"query_id": "q2"}));
    c.pump(T).unwrap();
    let reply = brain.expect("ax.result");
    assert_eq!(reply["query_id"], "q2");
    assert_eq!(reply["elements"].as_array().unwrap().len(), 1);
}

#[test]
fn accessibility_errors_that_persist_still_end_the_run() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.expect("ax.elements");
    let budget = skydive_client_core::session::RETRY_BUDGET;
    *h.fail_reads.borrow_mut() = budget + 1;
    for i in 0..budget {
        brain.say("ax.query", json!({"query_id": format!("q{i}")}));
        c.pump(T).unwrap();
    }
    brain.say("ax.query", json!({"query_id": "last"}));
    let err = c.pump(T).unwrap_err();
    assert!(err.starts_with("accessibility read failed 6 times in a row"), "{err}");
}

#[test]
fn key_and_text_lines_need_no_frame_mapping() {
    // Keys and text go where the keyboard focus is, not to a frame pixel: a
    // missing or evicted frame no longer refuses them. Pointer lines still need it.
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "type \"hi\"", "mode": "dry-run"},
            {"cmd_id": "c2", "line": "press cmd+a", "frame_seq": 99, "mode": "dry-run"},
            {"cmd_id": "c3", "line": "hold shift", "mode": "dry-run"},
            {"cmd_id": "c4", "line": "release shift", "frame_seq": 99, "mode": "dry-run"},
            {"cmd_id": "c5", "line": "click 10 10", "mode": "dry-run"},
            {"cmd_id": "c6", "line": "scroll 10 10 0 40", "frame_seq": 99, "mode": "dry-run"},
        ]),
    );
    assert_eq!(r[0]["observed"]["planned"], json!(["unicode 2 chars"]), "{r:?}");
    assert_eq!(r[1]["observed"]["planned"][0], json!("key_down cmd"));
    assert_eq!(r[2]["observed"]["planned"], json!(["key_down shift"]));
    assert_eq!(r[3]["observed"]["planned"], json!(["key_up shift"]));
    assert_eq!(r[4]["error"], json!("no_frame_mapping"));
    assert_eq!(r[5]["error"], json!("no_frame_mapping"));
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn private_pointer_lines_from_a_frame_the_window_moved_since_are_stale() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    let click = |id: &str| json!([{"cmd_id": id, "line": "click 10 10", "frame_seq": 1, "mode": "background"}]);
    // Less than a point is the same place.
    h.windows.borrow_mut()[0].rect = [100.5, 100.0, 800.0, 500.0];
    assert_eq!(command(&mut brain, &mut c, click("c1"))[0]["ok"], json!(true));
    // Moved (the pixels can be identical, so the brain cannot tell).
    h.windows.borrow_mut()[0].rect = [140.0, 100.0, 800.0, 500.0];
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c2", "line": "click 10 10", "frame_seq": 1, "mode": "background"},
            {"cmd_id": "c3", "line": "press return", "frame_seq": 1, "mode": "background"},
        ]),
    );
    assert_eq!(r[0]["error"], json!("stale_target"));
    assert_eq!(r[1]["ok"], json!(true), "keys do not depend on the frame");
    // Gone from the screen: stale too.
    h.windows.borrow_mut()[0].on_screen = false;
    assert_eq!(
        command(&mut brain, &mut c, click("c4"))[0]["error"],
        json!("stale_target")
    );
    // A new frame of the moved window maps again.
    h.windows.borrow_mut()[0].on_screen = true;
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c5", "line": "click 10 10", "frame_seq": 2, "mode": "background"}]),
    );
    assert_eq!(r[0]["ok"], json!(true));
    let moves: Vec<_> = h
        .posted
        .borrow()
        .iter()
        .filter_map(|(_, e)| match e {
            skydive_client_core::plan::PlannedEvent::MouseMove { x, .. } => Some(*x),
            _ => None,
        })
        .collect();
    assert_eq!(moves.len(), 2, "the stale click never posted: {moves:?}");
    assert!(moves[1] > moves[0] + 30.0, "{moves:?}");
}

#[test]
fn unknown_or_malformed_brain_events_are_skipped() {
    let (mut c, mut brain, _h) = session(Mode::DryRun, false);
    brain.say("brain.future.thing", json!({"x": 1}));
    assert_eq!(c.pump(T), Ok(None));
    brain.say(ev::COMMANDS, json!({"cmds": "not a list"}));
    assert_eq!(c.pump(T), Ok(None));
    brain.0.send_text("{not json".into()).unwrap();
    assert_eq!(c.pump(T), Ok(None));
    assert_eq!(
        c.log.iter().filter(|l| l.starts_with("skipped a brain event")).count(),
        3
    );
    // The session goes on.
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "type \"ok\"", "mode": "dry-run"}]),
    );
    assert_eq!(r[0]["ok"], json!(true));
}

#[test]
fn queries_get_no_elements_after_esc_twice_or_a_tripped_guard() {
    let empty = json!({"query_id": "q1", "app": "FixtureApp", "elements": []});
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    c.capture_once().unwrap();
    while !brain.idle() {}
    let reads = h.ax_reads.borrow().len();
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    c.on_user_event(esc(1.0)).unwrap();
    assert_eq!(c.on_user_event(esc(1.4)).unwrap(), Decision::KillAll);
    brain.expect("computer.input.nack");
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(brain.expect("ax.result"), empty);
    assert_eq!(h.ax_reads.borrow().len(), reads, "nothing read after Esc twice");

    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    c.capture_once().unwrap();
    while !brain.idle() {}
    h.alive.borrow_mut().insert(APP.pid, 999); // pid reused: the guard trips
    assert!(!c.capture_once().unwrap());
    let reads = h.ax_reads.borrow().len();
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(brain.expect("ax.result"), empty);
    assert_eq!(h.ax_reads.borrow().len(), reads, "nothing read after the guard tripped");
}

// The change gate (frame_gate, as the macOS client's FrameGate): unchanged
// frames are neither encoded nor sent until the heartbeat, which says `[]`.

/// The next frame's `changed_rect`, or None when nothing was sent.
fn next_rect(c: &mut Client<MemTransport>, brain: &mut Brain) -> Option<Value> {
    if !c.capture_once().unwrap() {
        assert!(brain.idle(), "nothing is sent for a skipped frame");
        return None;
    }
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    while !brain.idle() {} // the element table, in Private mode
    Some(meta["changed_rect"].clone())
}

#[test]
fn a_static_screen_is_encoded_and_sent_only_on_the_heartbeat() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    *h.screen.borrow_mut() = Some(fakes::fixture_pixels());
    c.cfg.heartbeat = Duration::from_millis(300);
    assert_eq!(
        next_rect(&mut c, &mut brain),
        Some(json!([0, 0, 1280, 800])),
        "the first frame"
    );
    for _ in 0..3 {
        assert_eq!(next_rect(&mut c, &mut brain), None);
    }
    assert_eq!(
        (*h.grabs.borrow(), *h.encodes.borrow()),
        (4, 1),
        "skipped frames are not encoded"
    );
    std::thread::sleep(Duration::from_millis(300));
    assert_eq!(
        next_rect(&mut c, &mut brain),
        Some(json!([])),
        "a heartbeat: same picture"
    );
    assert_eq!(
        next_rect(&mut c, &mut brain),
        None,
        "the heartbeat counts from that frame"
    );
    assert_eq!(*h.encodes.borrow(), 2);
}

#[test]
fn a_change_goes_out_at_once_with_its_rect_in_frame_pixels() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    let mut pixels = fakes::fixture_pixels();
    *h.screen.borrow_mut() = Some(pixels.clone());
    assert!(next_rect(&mut c, &mut brain).is_some());
    assert_eq!(next_rect(&mut c, &mut brain), None);
    // A few dark characters typed at (100..130, 600..612) of the 1280 x 800 frame.
    for y in 600..612 {
        pixels[(y * 1280 + 100) * 3..(y * 1280 + 130) * 3].fill(20);
    }
    *h.screen.borrow_mut() = Some(pixels);
    let rect: Vec<i64> = serde_json::from_value(next_rect(&mut c, &mut brain).unwrap()).unwrap();
    let [x, y, w, hh] = rect[..] else { panic!("{rect:?}") };
    assert!(
        x <= 100 && x + w >= 128 && y <= 600 && y + hh >= 610,
        "{rect:?} covers the text"
    );
    assert!(w <= 40 && hh <= 20, "{rect:?} stays small");
    assert_eq!(next_rect(&mut c, &mut brain), None, "nothing changed since");
}

#[test]
fn the_default_fake_screen_changes_on_every_grab() {
    let (mut c, mut brain, _h) = session(Mode::DryRun, false);
    assert!(next_rect(&mut c, &mut brain).is_some());
    let [x, y, w, hh] = fakes::FAKE_CHANGE_RECT.map(i64::from);
    for _ in 0..3 {
        let rect: Vec<i64> = serde_json::from_value(next_rect(&mut c, &mut brain).unwrap()).unwrap();
        assert!(rect[0] <= x && rect[1] <= y && rect[0] + rect[2] >= x + w && rect[1] + rect[3] >= y + hh);
        assert!(rect[2] < 2 * w && rect[3] < 2 * hh, "{rect:?}");
    }
}

#[test]
fn a_change_whose_frame_failed_to_encode_is_covered_by_the_next_frame() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    let mut pixels = fakes::fixture_pixels();
    *h.screen.borrow_mut() = Some(pixels.clone());
    assert!(next_rect(&mut c, &mut brain).is_some());
    pixels[..1280 * 3 * 20].fill(0);
    *h.screen.borrow_mut() = Some(pixels);
    *h.fail_encodes.borrow_mut() = 1;
    assert_eq!(next_rect(&mut c, &mut brain), None, "the change failed to go out");
    assert!(
        c.log.iter().any(|l| l.starts_with("frame encoding failed (1/5)")),
        "{:?}",
        c.log
    );
    // The same picture again: retried at once, as a change of the whole frame.
    assert_eq!(next_rect(&mut c, &mut brain), Some(json!([0, 0, 1280, 800])));
    assert_eq!(next_rect(&mut c, &mut brain), None);
}

#[test]
fn frames_that_keep_failing_to_encode_still_end_the_run() {
    let (mut c, _brain, h) = session(Mode::DryRun, false);
    c.cfg.heartbeat = Duration::ZERO; // every grab is offered
    *h.fail_encodes.borrow_mut() = u32::MAX;
    for _ in 0..skydive_client_core::session::RETRY_BUDGET {
        assert!(!c.capture_once().unwrap());
    }
    let err = c.capture_once().unwrap_err();
    assert!(
        err.starts_with("frame encoding failed 6 times in a row: jpeg: encoder busy"),
        "{err}"
    );
}

#[test]
fn a_new_capture_region_starts_with_a_whole_frame_change() {
    // Private mode follows the target's window; moved, the same pixels show
    // another part of the screen, so they are not "unchanged".
    let (mut c, mut brain, h) = session(Mode::Background, true);
    *h.screen.borrow_mut() = Some(fakes::fixture_pixels());
    assert_eq!(next_rect(&mut c, &mut brain), Some(json!([0, 0, 1280, 800])));
    assert_eq!(next_rect(&mut c, &mut brain), None);
    h.windows.borrow_mut()[0].rect = [150.0, 120.0, 800.0, 500.0];
    assert_eq!(next_rect(&mut c, &mut brain), Some(json!([0, 0, 1280, 800])));
    assert_eq!(next_rect(&mut c, &mut brain), None);
}

#[test]
fn a_cancelled_wait_lets_the_brains_release_run_at_once() {
    // The brain stops while the client waits with the button down: it
    // cancels the wait, then sends its release. The release used to queue
    // behind the wait until the brain gave up on it (3 s).
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let ids = |v: Value| -> Vec<Value> {
        let results = v["results"].as_array().unwrap();
        results.iter().map(|r| r["cmd_id"].clone()).collect()
    };
    brain.say(
        "computer.commands",
        json!({"cmds": [dry("c1", "hold mouse"), dry("c2", "wait 5000")]}),
    );
    c.pump(T).unwrap();
    assert_eq!(ids(brain.expect("computer.command.results")), ["c1"]);
    let start = Instant::now();
    brain.say("computer.commands.cancel", json!({"cmd_ids": ["c2"]}));
    c.pump(T).unwrap();
    let cancelled = brain.expect("computer.command.results")["results"][0].clone();
    assert_eq!(cancelled["cmd_id"], json!("c2"));
    assert_eq!(cancelled["ok"], json!(false));
    assert_eq!(cancelled["error"], json!("bad_command: wait cancelled by the brain"));
    let results = command(&mut brain, &mut c, json!([dry("c3", "release mouse")]));
    assert_eq!(results[0]["cmd_id"], json!("c3"));
    assert_eq!(results[0]["ok"], json!(true));
    assert!(start.elapsed() < Duration::from_secs(1), "{:?}", start.elapsed());
}

#[test]
fn a_cancel_for_another_line_leaves_the_wait_running() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    brain.say(
        "computer.commands",
        json!({"cmds": [dry("c1", "wait 100"), dry("c2", "say \"b\"")]}),
    );
    c.pump(T).unwrap();
    brain.say("computer.commands.cancel", json!({"cmd_ids": ["c2", "c0"]}));
    c.pump(Duration::from_millis(20)).unwrap();
    assert!(brain.idle(), "the wait is not over and c2 is not a running wait");
    while c.results.len() < 2 {
        c.pump(Duration::from_secs(5)).unwrap();
    }
    let results = brain.expect("computer.command.results")["results"].clone();
    assert_eq!(results[0]["ok"], json!(true));
    assert_eq!(results[1]["ok"], json!(true));
}

/// A line with no mode: dry run, as the session's own mode.
fn dry(id: &str, line: &str) -> Value {
    json!({"cmd_id": id, "line": line})
}

// ---------------------------------------------------------------- S-16

/// The text and keys of every event the fake input received.
fn posted_text(h: &FakeHandles) -> String {
    h.posted.borrow().iter().map(|(_, e)| format!("{e:?} ")).collect()
}

fn secure(id: &str, line: &str, mode: &str) -> Value {
    json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": mode, "secure_ok": true})
}

#[test]
fn drive_refuses_text_into_a_focused_password_field_without_the_text() {
    let (mut c, mut brain, h) = drive_session();
    *h.focused.borrow_mut() = FocusedField::Password;
    let r = command(&mut brain, &mut c, json!([cmd("c1", "type \"hunter2\"")]));
    assert_eq!(r[0]["ok"], json!(false));
    assert_eq!(r[0]["error"], json!(SECURE_FIELD));
    assert!(r[0]["error"].as_str().unwrap().starts_with("secure_field:"));
    assert!(!r.iter().any(|v| v.to_string().contains("hunter2")), "{r:?}");
    assert!(h.posted.borrow().is_empty(), "nothing typed");
    assert!(!c.log.iter().any(|l| l.contains("hunter2")), "{:?}", c.log);
    assert_eq!(*h.focus_checks.borrow(), vec![KeysTo::System { app: None }]);
}

#[test]
fn secure_ok_types_into_the_password_field_without_reading_it() {
    let (mut c, mut brain, h) = drive_session();
    *h.focused.borrow_mut() = FocusedField::Password;
    let r = command(&mut brain, &mut c, json!([secure("c1", "type \"hunter2\"", "drive")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    assert!(posted_text(&h).contains("hunter2"), "{}", posted_text(&h));
    assert!(h.focus_checks.borrow().is_empty(), "secure_ok skips the check");
}

#[test]
fn an_ordinary_focused_field_takes_text_and_keys_as_before() {
    let (mut c, mut brain, h) = drive_session();
    let r = command(
        &mut brain,
        &mut c,
        json!([
            cmd("c1", "type \"hello\""),
            cmd("c2", "press a"),
            cmd("c3", "press cmd+v")
        ]),
    );
    assert!(r.iter().all(|v| v["ok"] == json!(true)), "{r:?}");
    assert_eq!(h.focus_checks.borrow().len(), 3);
}

#[test]
fn keys_that_type_or_paste_into_a_password_field_are_refused_and_others_are_not_checked() {
    let (mut c, mut brain, h) = drive_session();
    *h.focused.borrow_mut() = FocusedField::Password;
    for line in [
        "press a",
        "press shift+b",
        "press 1",
        "press space",
        "press alt+p",
        "press a+b",
        "hold a",
        "press ctrl+v",
        "press ctrl+shift+v",
    ] {
        let r = command(&mut brain, &mut c, json!([cmd("k", line)]));
        assert_eq!(r[0]["error"], json!(SECURE_FIELD), "{line}");
    }
    assert!(h.posted.borrow().is_empty(), "{}", posted_text(&h));
    let checks = h.focus_checks.borrow().len();
    for line in [
        "press tab",
        "press return",
        "press escape",
        "press left",
        "press backspace",
        "press f5",
        "press shift",
        "press ctrl+a",
        "press ctrl+c",
    ] {
        let r = command(&mut brain, &mut c, json!([cmd("k", line)]));
        assert_eq!(r[0]["ok"], json!(true), "{line}: {r:?}");
    }
    assert_eq!(h.focus_checks.borrow().len(), checks, "not checked");
}

#[test]
fn a_held_control_makes_v_a_paste_and_a_a_shortcut() {
    let (mut c, mut brain, h) = drive_session();
    *h.focused.borrow_mut() = FocusedField::Password;
    let r = command(&mut brain, &mut c, json!([cmd("h", "hold ctrl")]));
    assert_eq!(r[0]["ok"], json!(true));
    let r = command(&mut brain, &mut c, json!([cmd("v", "press v"), cmd("a", "press a")]));
    assert_eq!(r[0]["error"], json!(SECURE_FIELD), "held Control then V pastes");
    assert_eq!(r[1]["ok"], json!(true), "held Control then A selects all: {r:?}");
    let r = command(&mut brain, &mut c, json!([secure("v2", "press v", "drive")]));
    assert_eq!(r[0]["ok"], json!(true));
}

#[test]
fn background_checks_the_targets_own_focus() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    *h.focused.borrow_mut() = FocusedField::Password;
    let line = |id: &str, l: &str| json!({"cmd_id": id, "line": l, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([line("c1", "type \"hunter2\""), line("c2", "press a")]),
    );
    assert!(r.iter().all(|v| v["error"] == json!(SECURE_FIELD)), "{r:?}");
    assert!(h.posted.borrow().is_empty());
    assert!(h.focus_checks.borrow().iter().all(|k| *k == KeysTo::Target(APP)));
    let r = command(
        &mut brain,
        &mut c,
        json!([secure("c3", "type \"hunter2\"", "background")]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("pid-events"), "{r:?}");
}

/// The Linux client's Background refusal (skydive-linux `input::BACKGROUND_REFUSAL`;
/// that crate's own test runs the session with its real `ElementsOnly`).
const LINUX_BACKGROUND: &str = "bad_command: background mode on Linux acts on elements only (press #N, type #N, focus #N); pointer and keys need drive mode";

/// A Background session whose input never posts keys there (the Linux
/// client): text into a focused password field fails with the Background
/// refusal, not `secure_field`, so the brain never asks a question whose yes
/// could not type anything. The focus is never read and nothing is posted.
#[test]
fn background_that_cannot_post_keys_fails_before_the_password_check() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    *h.never_posts.borrow_mut() = Some(LINUX_BACKGROUND.into());
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    *h.focused.borrow_mut() = FocusedField::Password;
    let line = |id: &str, l: &str| json!({"cmd_id": id, "line": l, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            line("c1", "type \"hunter2\""),
            line("c2", "press a"),
            line("c3", "press ctrl+v"),
            secure("c4", "type \"hunter2\"", "background")
        ]),
    );
    assert!(r.iter().all(|v| v["error"] == json!(LINUX_BACKGROUND)), "{r:?}");
    assert!(!r.iter().any(|v| v.to_string().contains("secure_field")), "{r:?}");
    assert!(h.focus_checks.borrow().is_empty(), "the focus is never read");
    assert!(h.posted.borrow().is_empty(), "{}", posted_text(&h));
    // What comes before it still does: a pointer line read from a frame the
    // client never sent fails on its mapping first.
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "p1", "line": "click 10 20", "frame_seq": 99, "mode": "background"}]),
    );
    assert_eq!(r[0]["error"], json!("no_frame_mapping"), "{r:?}");
}

/// The same session in dry run plans as before: dry run comes before the
/// Background refusal, as it comes before the password check.
#[test]
fn dry_run_still_plans_when_the_input_cannot_post_keys_in_background() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    *h.never_posts.borrow_mut() = Some(LINUX_BACKGROUND.into());
    *h.focused.borrow_mut() = FocusedField::Password;
    let r = command(&mut brain, &mut c, json!([dry("d1", "type \"hi\"")]));
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"), "{r:?}");
    assert!(h.focus_checks.borrow().is_empty());
}

/// Windows Background posts keys to the target: the password check still
/// runs there and refuses with `secure_field`, whatever the fake would refuse
/// in another mode.
#[test]
fn background_that_posts_keys_still_refuses_a_password_field() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    *h.focused.borrow_mut() = FocusedField::Password;
    let line = |id: &str, l: &str| json!({"cmd_id": id, "line": l, "frame_seq": 1, "mode": "background"});
    let r = command(&mut brain, &mut c, json!([line("c1", "type \"hunter2\"")]));
    assert_eq!(r[0]["error"], json!(SECURE_FIELD), "{r:?}");
    assert_eq!(*h.focus_checks.borrow(), vec![KeysTo::Target(APP)]);
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn private_drive_checks_the_system_focus_with_the_target_named() {
    let (client_end, brain_end) = mem_pair();
    let (backends, h) = fakes::backends(Some(APP));
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    *h.focused.borrow_mut() = FocusedField::Password;
    let r = command(&mut brain, &mut c, json!([cmd("c1", "press x")]));
    assert_eq!(r[0]["error"], json!(SECURE_FIELD));
    assert_eq!(*h.focus_checks.borrow(), vec![KeysTo::System { app: Some(APP) }]);
}

#[test]
fn when_the_check_cannot_run_the_line_goes_through_and_the_log_says_why_once() {
    let (mut c, mut brain, h) = drive_session();
    *h.focused.borrow_mut() = FocusedField::Unknown("no AT-SPI here".into());
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "type \"hunter2\""), cmd("c2", "press a")]),
    );
    assert!(r.iter().all(|v| v["ok"] == json!(true)), "{r:?}");
    let said: Vec<&String> = c.log.iter().filter(|l| l.contains("password-field check")).collect();
    assert_eq!(said.len(), 1, "{:?}", c.log);
    assert!(
        said[0].contains("no AT-SPI here") && !said[0].contains("hunter2"),
        "{said:?}"
    );
}

#[test]
fn dry_run_and_element_lines_plan_as_before() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    *h.focused.borrow_mut() = FocusedField::Password;
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "type \"hunter2\"", "frame_seq": 1, "mode": "dry-run"},
               {"cmd_id": "c2", "line": "press a", "frame_seq": 1, "mode": "dry-run"}]),
    );
    assert!(r.iter().all(|v| v["observed"]["via"] == json!("dry-run")), "{r:?}");
    assert!(h.focus_checks.borrow().is_empty());

    // `type #N` puts its text into that element (never a password field: those
    // are never listed), not into the focused one: not checked.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().push(AxNode {
        role: "field".into(),
        title: Some("Name".into()),
        enabled: true,
        owner: Some(APP),
        rect: [600, 300, 200, 30],
        ..Default::default()
    });
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    *h.focused.borrow_mut() = FocusedField::Password;
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "type #1 \"Ada\"", "frame_seq": 1, "mode": "background",
                "element": {"table": "t1", "n": 1}}]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-insert"), "{r:?}");
    assert!(h.focus_checks.borrow().is_empty());
}

// ------------------------------------------------------------------ never touch (P-08)

use skydive_client_core::fakes::FakeWindows;
use skydive_client_core::never_touch::{AppNames, AppWindow};

const NT_REFUSAL: &str = "never_touch: that would reach an app the user marked never touch";

fn app_window(id: u64, name: &str, rect: [f64; 4]) -> AppWindow {
    AppWindow {
        id,
        owner: None,
        pid: Some(id as u32 * 10),
        apps: vec![AppNames {
            names: vec![name.into()],
            image: None,
        }],
        rect,
        visible: true,
        opaque: true,
        click_through: false,
    }
}

/// gedit on the right on top of 1Password on the left (fixture-sized screen).
fn nt_stack() -> Vec<AppWindow> {
    vec![
        app_window(1, "gedit", [700.0, 0.0, 580.0, 800.0]),
        app_window(2, "1password", [0.0, 0.0, 800.0, 600.0]),
    ]
}

/// A session whose client lists windows (`windows: Some`) or cannot (None),
/// with `never_touch` as session.created lists it. Returns the capabilities
/// the client declared.
fn nt_session(
    mode: Mode,
    private: bool,
    windows: Option<FakeWindows>,
    never_touch: Value,
) -> (Client<MemTransport>, Brain, FakeHandles, Vec<String>) {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, handles) = fakes::backends(private.then_some(APP));
    if let Some(w) = windows {
        backends.windows = Some(Box::new(w));
    }
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.mode = mode;
    cfg.drive_consent = mode == Mode::Drive;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    brain.say(
        "session.created",
        json!({"session": "s_1", "brain": "skydive/0.1", "never_touch": never_touch}),
    );
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    let caps = create["capabilities"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap().to_string())
        .collect();
    (c, brain, handles, caps)
}

fn frame_and_meta(c: &mut Client<MemTransport>, brain: &mut Brain) -> u64 {
    assert!(c.capture_once().unwrap(), "{:?}", c.log);
    let seq = brain.expect("media")["seq"].as_u64().unwrap();
    brain.expect(ev::FRAME_META);
    seq
}

#[test]
fn never_touch_is_declared_only_by_a_client_that_lists_windows() {
    let (_, _, _, caps) = nt_session(Mode::DryRun, false, Some(FakeWindows::default()), json!([]));
    assert!(caps.iter().any(|c| c == NEVER_TOUCH_CAPABILITY), "{caps:?}");
    let (_, _, _, caps) = nt_session(Mode::DryRun, false, None, json!([]));
    assert!(!caps.iter().any(|c| c == NEVER_TOUCH_CAPABILITY), "{caps:?}");
}

#[test]
fn nothing_is_captured_or_sent_before_the_list_is_known() {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, h) = fakes::backends(None);
    backends.windows = Some(Box::new(FakeWindows::default()));
    let mut c = Client::new(ClientConfig::new("skydive-test/0.1"), client_end, backends);
    let mut brain = Brain(brain_end);
    assert_eq!(c.capture_once(), Ok(false), "no session.created yet");
    assert_eq!(*h.grabs.borrow(), 0, "not even grabbed");
    assert!(brain.idle());
    // After session.created the first frame goes out.
    brain.say(
        "session.created",
        json!({"session": "s_1", "brain": "skydive/0.1", "never_touch": []}),
    );
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    assert_eq!(c.capture_once(), Ok(true));
}

#[test]
fn every_frame_goes_out_with_the_listed_windows_blacked_out() {
    let w = FakeWindows::default();
    *w.stack.borrow_mut() = nt_stack();
    let (mut c, mut brain, h, _) = nt_session(Mode::DryRun, false, Some(w.clone()), json!(["1Password"]));
    frame_and_meta(&mut c, &mut brain);
    // The fake screen changes only at FAKE_CHANGE_RECT, inside the listed
    // window: blacked out before the change grid, so no change is seen and
    // nothing of it goes out.
    assert_eq!(c.capture_once(), Ok(false));
    assert!(brain.idle());
    assert_eq!(*h.encodes.borrow(), 1);
    // Only what shows of 1Password: left of gedit, and under gedit's edge
    // (never_touch::OCCLUDER_INSET_PT).
    let blacked = h.blacked.borrow();
    assert_eq!(blacked.len(), 2);
    let shows = vec![[0.0, 0.0, 800.0, 8.0], [0.0, 8.0, 708.0, 592.0]];
    assert!(blacked.iter().all(|b| b == &shows), "{blacked:?}");
    // Listed before and after each grab.
    assert_eq!(*w.reads.borrow(), 4);
}

#[test]
fn without_a_list_no_window_is_read_and_nothing_is_blacked_out() {
    let w = FakeWindows::default();
    *w.stack.borrow_mut() = nt_stack();
    let (mut c, mut brain, h, _) = nt_session(Mode::DryRun, false, Some(w.clone()), json!([]));
    frame_and_meta(&mut c, &mut brain);
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 100 100", "frame_seq": 1, "mode": "dry-run"}]),
    );
    assert_eq!(r[0]["ok"], true, "{r:?}");
    assert_eq!(*w.reads.borrow(), 0);
    assert_eq!(h.blacked.borrow().as_slice(), &[Vec::<[f64; 4]>::new()]);
}

#[test]
fn a_listed_window_that_moves_during_the_grab_drops_the_frame() {
    let w = FakeWindows::default();
    *w.stack.borrow_mut() = nt_stack();
    let mut moved = nt_stack();
    moved[1].rect = [0.0, 100.0, 800.0, 700.0];
    // Before the grab: where it was; after: where it went.
    w.script.borrow_mut().extend([nt_stack(), moved]);
    let (mut c, mut brain, h, _) = nt_session(Mode::DryRun, false, Some(w.clone()), json!(["1Password"]));
    assert_eq!(c.capture_once(), Ok(false));
    assert!(brain.idle(), "nothing sent");
    assert_eq!(*h.encodes.borrow(), 0, "not even encoded");
    assert!(
        c.log.iter().any(|l| l.contains("moved during the capture")),
        "{:?}",
        c.log
    );
    // Shrinking (gedit grew over it) is fine: what was painted covers it.
    let mut shrunk = nt_stack();
    shrunk[0].rect = [400.0, 0.0, 880.0, 800.0];
    w.script.borrow_mut().extend([nt_stack(), shrunk]);
    frame_and_meta(&mut c, &mut brain);
}

#[test]
fn a_window_list_that_cannot_be_read_sends_no_frame_and_refuses_input() {
    let w = FakeWindows::default();
    *w.stack.borrow_mut() = nt_stack();
    let (mut c, mut brain, h, _) = nt_session(Mode::Drive, false, Some(w.clone()), json!(["1Password"]));
    frame_and_meta(&mut c, &mut brain);
    *w.fail.borrow_mut() = Some("x11: connection lost".into());
    assert_eq!(c.capture_once(), Ok(false));
    assert!(brain.idle());
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 1000 100", "frame_seq": 1, "mode": "drive"}]),
    );
    assert_eq!(r[0]["error"], NT_REFUSAL);
    assert!(h.posted.borrow().is_empty());
    // A failure that keeps on ends the run, as a capture failure does.
    let mut ended = None;
    for _ in 0..10 {
        if let Err(e) = c.capture_once() {
            ended = Some(e);
            break;
        }
    }
    assert!(ended.unwrap().starts_with("window list failed"), "{:?}", c.log);
}

#[test]
fn a_list_sent_to_a_client_that_cannot_list_windows_stops_frames_and_input() {
    let (mut c, mut brain, h, _) = nt_session(Mode::Drive, false, None, json!(["1Password"]));
    assert_eq!(c.capture_once(), Ok(false));
    assert!(brain.idle());
    assert_eq!(*h.grabs.borrow(), 0);
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "type \"hi\"", "mode": "drive"}]),
    );
    assert_eq!(r[0]["error"], NT_REFUSAL);
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn clicks_on_a_listed_window_are_refused_and_others_posted() {
    let w = FakeWindows::default();
    *w.stack.borrow_mut() = nt_stack();
    let (mut c, mut brain, h, _) = nt_session(Mode::Drive, false, Some(w), json!(["1Password"]));
    frame_and_meta(&mut c, &mut brain);
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 100 100", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c2", "line": "click 900 100", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c3", "line": "scroll 100 100 0 200", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c4", "line": "click 100 700", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c5", "line": "drag 900 100 100 100", "frame_seq": 1, "mode": "drive"},
        ]),
    );
    assert_eq!(r[0]["error"], NT_REFUSAL, "{r:?}");
    assert_eq!(r[1]["ok"], true, "gedit is on top there: {r:?}");
    assert_eq!(r[2]["error"], NT_REFUSAL);
    assert_eq!(r[3]["ok"], true, "below 1Password: the desktop");
    assert_eq!(r[4]["error"], NT_REFUSAL, "a drop on it");
    let posted = h.posted.borrow();
    let points: Vec<String> = posted
        .iter()
        .filter_map(|(_, e)| match e {
            skydive_client_core::plan::PlannedEvent::MouseMove { x, y } => Some(format!("{x} {y}")),
            _ => None,
        })
        .collect();
    assert_eq!(
        points,
        ["900.5 100.5", "100.5 700.5"],
        "nothing of the refused lines posted"
    );
}

#[test]
fn dry_run_refuses_what_the_real_run_would() {
    let w = FakeWindows::default();
    *w.stack.borrow_mut() = nt_stack();
    let (mut c, mut brain, h, _) = nt_session(Mode::DryRun, false, Some(w), json!(["1Password"]));
    frame_and_meta(&mut c, &mut brain);
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 100 100", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c2", "line": "click 900 100", "frame_seq": 1, "mode": "dry-run"},
        ]),
    );
    assert_eq!(r[0]["error"], NT_REFUSAL);
    assert_eq!(r[1]["observed"]["via"], "dry-run");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn keys_are_refused_while_a_listed_window_has_the_focus() {
    let w = FakeWindows::default();
    *w.stack.borrow_mut() = nt_stack();
    let (mut c, mut brain, h, _) = nt_session(Mode::Drive, false, Some(w.clone()), json!(["1Password"]));
    *w.focused.borrow_mut() = Some(2);
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "type \"hunter2\"", "mode": "drive"},
            {"cmd_id": "c2", "line": "press return", "mode": "drive"},
        ]),
    );
    assert_eq!(r[0]["error"], NT_REFUSAL);
    assert_eq!(r[1]["error"], NT_REFUSAL);
    assert!(h.posted.borrow().is_empty());
    *w.focused.borrow_mut() = Some(1);
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c3", "line": "type \"hi\"", "mode": "drive"}]),
    );
    assert_eq!(r[0]["ok"], true, "{r:?}");
}

#[test]
fn a_press_without_a_point_acts_where_the_pointer_is() {
    let w = FakeWindows::default();
    *w.stack.borrow_mut() = nt_stack();
    let (mut c, mut brain, h, _) = nt_session(Mode::Drive, false, Some(w), json!(["1Password"]));
    // No OS pointer reader and no point posted yet: it could land anywhere.
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "hold mouse", "mode": "drive"}]),
    );
    assert_eq!(r[0]["error"], NT_REFUSAL, "{r:?}");
    frame_and_meta(&mut c, &mut brain);
    // After a click over gedit, the agent's pointer is there.
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c2", "line": "click 900 100", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c3", "line": "hold mouse", "mode": "drive"},
            {"cmd_id": "c4", "line": "release mouse", "mode": "drive"},
        ]),
    );
    assert!(r.iter().all(|r| r["ok"] == true), "{r:?}");
    assert!(h.held.borrow().is_empty());
}

#[test]
fn background_input_and_element_actions_on_a_listed_target_are_refused() {
    // The brain refuses a Private session on a listed app; the client checks
    // again with what it sees (its windows match the list).
    let w = FakeWindows::default();
    let mut target = app_window(9, "1password", [100.0, 100.0, 800.0, 500.0]);
    target.pid = Some(APP.pid);
    *w.stack.borrow_mut() = vec![target];
    let (mut c, mut brain, h, _) = nt_session(Mode::Background, true, Some(w.clone()), json!(["1Password"]));
    h.tree.borrow_mut().push(button("Unlock", [600, 300, 80, 30], true));
    frame_and_meta(&mut c, &mut brain);
    brain.expect(ev::AX_ELEMENTS);
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "background"},
            {"cmd_id": "c2", "line": "press #1", "frame_seq": 1, "mode": "background", "element": {"table": "t1", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["error"], NT_REFUSAL, "{r:?}");
    assert_eq!(r[1]["error"], NT_REFUSAL, "{r:?}");
    assert!(h.posted.borrow().is_empty());
    assert!(h.acted.borrow().is_empty());
    // The same session on an app that is not listed acts.
    w.stack.borrow_mut()[0].apps[0].names = vec!["FixtureApp".into()];
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c3", "line": "press #1", "frame_seq": 1, "mode": "background", "element": {"table": "t1", "n": 1}}]),
    );
    assert_eq!(r[0]["ok"], true, "{r:?}");
}
