//! Every event this client sends, validated against the whole of
//! spec/skydive-protocol.v1.json (JSON Schema 2020-12, with jsonschema in the
//! brain's Python), not only its keys (tests/spec.rs). And every brain event
//! decodes with fields this client does not know yet, as a newer brain sends.
//!
//! The schema check runs when SKYDIVE_PYTHON points at a Python with the
//! brain's dev dependencies (`make test-clients` sets it); skipped otherwise.

use std::collections::BTreeSet;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::Duration;

use serde_json::{Value, json};
use skydive_client_core::fakes::{self, FakeHandles};
use skydive_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use skydive_client_core::protocol::*;
use skydive_client_core::safety::{ConfirmPolicy, UserEvent, UserEventKind};
use skydive_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use skydive_client_core::{Client, ClientConfig};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_millis(200);

fn spec_path() -> PathBuf {
    let mut dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    loop {
        let p = dir.join("spec/skydive-protocol.v1.json");
        if p.is_file() {
            return p;
        }
        assert!(dir.pop(), "spec/skydive-protocol.v1.json not found");
    }
}

fn spec() -> Value {
    serde_json::from_str(&std::fs::read_to_string(spec_path()).unwrap()).unwrap()
}

/// Validates each envelope against the spec's root schema; returns the
/// errors, one line each. None when SKYDIVE_PYTHON is not set.
fn schema_errors(envelopes: &[String]) -> Option<Vec<String>> {
    let Ok(python) = std::env::var("SKYDIVE_PYTHON") else {
        eprintln!("skipped: set SKYDIVE_PYTHON to a Python with jsonschema installed");
        return None;
    };
    const CHECK: &str = r#"
import json, sys
from jsonschema import Draft202012Validator
spec = json.load(open(sys.argv[1]))
v = Draft202012Validator(spec)
for n, line in enumerate(sys.stdin):
    env = json.loads(line)
    for e in v.iter_errors(env):
        print(f"{env.get('type')} #{n}: {'/'.join(map(str, e.absolute_path))}: {e.message}")
"#;
    let mut child = Command::new(python)
        .arg("-I")
        .arg("-c")
        .arg(CHECK)
        .arg(spec_path())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("start the schema check");
    {
        let mut stdin = child.stdin.take().unwrap();
        for e in envelopes {
            writeln!(stdin, "{e}").unwrap();
        }
    }
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success(), "the schema check failed to run");
    Some(
        String::from_utf8(out.stdout)
            .unwrap()
            .lines()
            .map(str::to_string)
            .collect(),
    )
}

/// The brain's end of an in-memory session: what it says, and every text
/// event the client sent it.
struct Brain {
    t: MemTransport,
    sent: Vec<String>,
}

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.t.send_text(env.to_string()).unwrap();
    }
    /// Collect everything the client sent so far.
    fn drain(&mut self) {
        while let Some(m) = self.t.recv(Duration::from_millis(5)).unwrap() {
            match m {
                Incoming::Text(t) => self.sent.push(t),
                Incoming::Binary(_) => {}
                Incoming::Closed => break,
            }
        }
    }
    fn kinds(&self) -> BTreeSet<String> {
        self.sent
            .iter()
            .map(|t| {
                serde_json::from_str::<Value>(t).unwrap()["type"]
                    .as_str()
                    .unwrap()
                    .to_string()
            })
            .collect()
    }
}

fn session(cfg: ClientConfig, target: Option<TargetBinding>) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, h) = fakes::backends(target);
    let mut brain = Brain {
        t: brain_end,
        sent: Vec::new(),
    };
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    (c, brain, h)
}

fn private_cfg(mode: Mode) -> ClientConfig {
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.mode = mode;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    cfg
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

/// One line of every kind the brain sends, as `computer.commands` items.
fn every_line(mode: &str) -> Value {
    let el = |n| json!({"table": "t1", "n": n});
    let lines = [
        "move 100 100",
        "click 640 360",
        "click 640 360 right x2",
        "double 640 360",
        "drag 10 10 200 200",
        "scroll 640 360 0 -3",
        "type \"hello\"",
        "press ctrl+a",
        "hold shift",
        "release shift",
        "release all",
        "wait 1",
        "open \"FixtureApp\"",
        "open \"Notes\"",
        "open \"Downloads\"",
        "open \"Nothing Like It\"",
        "open \"https://example.com\"",
        "open \"file:///etc/passwd\"",
        "point 640 360 \"the Search button\"",
        "circle 640 360 40",
        "arrow 10 10 200 200",
        "highlight 10 10 100 50",
        "clear",
        "inspect",
        "say \"hi\"",
        "done \"ok\"",
        "not a command at all",
    ];
    let mut cmds: Vec<Value> = lines
        .iter()
        .enumerate()
        .map(|(i, line)| json!({"cmd_id": format!("c{i}"), "line": line, "frame_seq": 1, "mode": mode}))
        .collect();
    for (i, (line, n)) in [
        ("press #1", 1),
        ("type #1 \"Jev\"", 1),
        ("focus #1", 1),
        ("press #2", 2),
        ("press #9", 9),
    ]
    .into_iter()
    .enumerate()
    {
        cmds.push(json!({"cmd_id": format!("e{i}"), "line": line, "frame_seq": 1, "mode": mode, "element": el(n)}));
    }
    // Fields a newer brain adds (front, ax_only, action, image) on a known line.
    cmds.push(
        json!({"cmd_id": "f1", "line": "open \"FixtureApp\"", "frame_seq": 1, "mode": mode, "front": true,
        "ax_only": false, "action": {"verb": "open", "kind": "app", "categories": ["benign"], "asked": false},
        "future_field": {"x": 1}}),
    );
    Value::Array(cmds)
}

/// Drive one session through everything a client sends in `mode`.
fn exercise(cfg: ClientConfig, target: Option<TargetBinding>) -> (Brain, Vec<CommandResult>) {
    let mode = cfg.mode;
    let (mut c, mut brain, h) = session(cfg, target);
    h.tree.borrow_mut().extend([
        button("Search", [600, 300, 80, 30], true),
        button("Later", [100, 100, 80, 30], false),
    ]);
    c.capture_once().unwrap();
    c.capture_once().unwrap(); // an unchanged element table in Private mode
    c.send_text("show me a dry run").unwrap();
    brain.say(ev::COMMANDS, json!({"cmds": every_line(mode.as_str()), "turn": "t1"}));
    for _ in 0..2 {
        c.pump(T).unwrap();
    }
    brain.say(
        ev::CONFIRM_REQUEST,
        json!({"confirm_id": "k1", "cmd_id": null, "summary": "press return (send)", "countdown_s": 60, "voice": false}),
    );
    c.pump(T).unwrap();
    brain.say(ev::AX_QUERY, json!({"query_id": "q1", "app": null}));
    c.pump(T).unwrap();
    let front = |name: &str| skydive_client_core::backend::FrontApp {
        binding: target,
        name: name.into(),
        title: Some("Anna Lee - notepad".into()),
        ..Default::default()
    };
    c.send_state(vec!["shift".into()], Point { x: 1.0, y: 2.0 }, Some(&front("notepad")))
        .unwrap();
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, None).unwrap();
    // A takeover while a batch waits, then Esc twice.
    brain.say(
        ev::COMMANDS,
        json!({"cmds": [{"cmd_id": "w1", "line": "wait 5000", "frame_seq": 1}, {"cmd_id": "w2", "line": "press a", "frame_seq": 1}]}),
    );
    c.pump(T).unwrap();
    let key = |t, escape| UserEvent {
        kind: UserEventKind::KeyDown { escape },
        tag: 0,
        t,
    };
    c.on_user_event(key(1.0, false)).unwrap();
    c.on_user_event(key(2.0, true)).unwrap();
    c.on_user_event(key(2.3, true)).unwrap();
    c.stop_everything().unwrap();
    brain.drain();
    let results = c.results.clone();
    (brain, results)
}

#[test]
fn every_event_the_client_sends_validates_against_the_spec() {
    let mut sent = Vec::new();
    let mut kinds = BTreeSet::new();
    let mut runs = vec![];
    // Full screen in dry-run and guide; Private mode in every mode, with a token.
    for mode in [Mode::DryRun, Mode::Guide] {
        let mut cfg = ClientConfig::new("skydive-linux/0.1");
        cfg.mode = mode;
        runs.push((cfg, None));
    }
    for mode in [Mode::DryRun, Mode::Background, Mode::Guide, Mode::Drive] {
        let mut cfg = private_cfg(mode);
        cfg.drive_consent = mode == Mode::Drive;
        cfg.confirm = ConfirmPolicy::Approve;
        runs.push((cfg, Some(APP)));
    }
    let mut drive = ClientConfig::new("skydive-test/0.1");
    drive.mode = Mode::Drive;
    drive.drive_consent = true;
    runs.push((drive, None));
    for (cfg, target) in runs {
        let (brain, results) = exercise(cfg, target);
        assert!(!results.is_empty());
        kinds.extend(brain.kinds());
        sent.extend(brain.sent);
    }
    // A session.create with a proof (the handshake is checked in session_auth.rs).
    let (client_end, mut brain_end) = mem_pair();
    let mut cfg = private_cfg(Mode::Background);
    cfg.session_token = Some("ab".repeat(32));
    let mut c = Client::new(cfg, client_end, fakes::backends(Some(APP)).0);
    let _ = c.start(Duration::from_millis(10));
    while let Some(Incoming::Text(t)) = brain_end.recv(Duration::from_millis(5)).unwrap() {
        assert!(t.contains("\"auth\""), "{t}");
        sent.push(t);
    }
    for kind in [
        ev::SESSION_CREATE,
        ev::INPUT_TEXT_APPEND,
        ev::FRAME_META,
        ev::AX_ELEMENTS,
        ev::COMMAND_RESULTS,
        ev::CONFIRM_REPLY,
        ev::AX_RESULT,
        ev::CLIENT_STATE,
        ev::INPUT_NACK,
    ] {
        assert!(kinds.contains(kind), "no {kind} was exercised: {kinds:?}");
    }
    let Some(errors) = schema_errors(&sent) else { return };
    assert!(
        errors.is_empty(),
        "{} events, {} invalid:\n{}",
        sent.len(),
        errors.len(),
        errors.join("\n")
    );
}

#[test]
fn every_refusal_uses_an_error_code_the_brain_reads() {
    // A refusal's code is the part before ':' (gateway/wire.py recoverable,
    // agent/receipt.py). The spec lists every code a client sends, with what
    // it means (engine/tests/gateway/test_client_error_codes.py reads the
    // sources of all three clients for them).
    let s = spec();
    let errors = s["x-client-errors"]
        .as_object()
        .expect("x-client-errors maps each code to its meaning");
    for (code, words) in errors {
        let words = words.as_str().unwrap_or_default();
        assert!(
            !words.is_empty() && !words.contains('\n'),
            "{code}: one line of what it means"
        );
    }
    let known: BTreeSet<String> = errors.keys().cloned().collect();
    let vias: BTreeSet<String> = s["x-observed-via"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c.as_str().unwrap().to_string())
        .collect();
    let mut seen = BTreeSet::new();
    for mode in [Mode::DryRun, Mode::Background, Mode::Guide] {
        for private in [false, true] {
            let mut cfg = if private {
                private_cfg(mode)
            } else {
                ClientConfig::new("skydive-test/0.1")
            };
            cfg.mode = mode;
            let (_, results) = exercise(cfg, private.then_some(APP));
            for r in results {
                if let Some(e) = &r.error {
                    let code = e.split(':').next().unwrap().trim().to_string();
                    assert!(known.contains(&code), "{mode:?} private {private}: {} -> {e}", r.cmd_id);
                    seen.insert(code);
                } else {
                    let via = r.observed.as_ref().unwrap()["via"].as_str().unwrap().to_string();
                    assert!(vias.contains(&via), "{mode:?}: {} via {via}", r.cmd_id);
                }
            }
        }
    }
    for code in [
        "bad_command",
        "no_target_app",
        "off_target_app",
        "element_disabled",
        "stale_target",
        "open_not_found",
        "open_scheme_refused",
    ] {
        assert!(seen.contains(code), "never exercised {code}: {seen:?}");
    }
}

/// Adds an unknown field to every object in `v`.
fn with_unknown_fields(v: &Value) -> Value {
    match v {
        Value::Object(o) => {
            let mut o: serde_json::Map<String, Value> =
                o.iter().map(|(k, v)| (k.clone(), with_unknown_fields(v))).collect();
            o.insert("x_from_a_newer_brain".into(), json!({"nested": [1, "two"]}));
            Value::Object(o)
        }
        Value::Array(a) => Value::Array(a.iter().map(with_unknown_fields).collect()),
        other => other.clone(),
    }
}

#[test]
fn every_brain_event_decodes_with_fields_this_client_does_not_know() {
    let s = spec();
    let mut parsed = 0;
    for (name, def) in s["$defs"].as_object().unwrap() {
        if def["x-direction"] != "brain-to-client" {
            continue;
        }
        for kind in def["x-events"].as_array().into_iter().flatten() {
            for example in def["examples"].as_array().into_iter().flatten() {
                let env = json!({"type": kind, "id": "e", "session": "s", "ts": 1.0,
                    "data": with_unknown_fields(example), "trace": "x"});
                let event = BrainEvent::parse(&env.to_string()).unwrap_or_else(|e| panic!("{name} {kind}: {e}"));
                let plain = json!({"type": kind, "id": "e", "session": "s", "ts": 1.0, "data": example});
                assert_eq!(
                    event,
                    BrainEvent::parse(&plain.to_string()).unwrap(),
                    "{name} {kind}: an unknown field changed what was read"
                );
                parsed += 1;
            }
        }
    }
    assert!(parsed >= 20, "{parsed}");
}

#[test]
fn a_newer_brains_commands_run_as_the_line_says() {
    // `front`, `ax_only`, `image`, `action` and fields not in the spec yet:
    // the line runs (dry-run plans it) and the result is the same as without them.
    let (mut c, mut brain, h) = session(ClientConfig::new("skydive-test/0.1"), None);
    c.capture_once().unwrap();
    brain.drain();
    let extra = json!({"front": true, "ax_only": true, "image": {"png": "AA==", "width": 1, "height": 1},
        "action": {"verb": "click", "kind": "pointer", "categories": ["benign"], "asked": false, "risk": 0.1, "new": 1},
        "brand_new": [1]});
    let mut plain = vec![];
    let mut rich = vec![];
    // Notes is one of the fake opener's apps (fakes::fake_apps).
    for (i, line) in ["click 640 360", "open \"Notes\"", "type \"x\"", "copy 0 0 10 10"]
        .iter()
        .enumerate()
    {
        let base = json!({"cmd_id": format!("p{i}"), "line": line, "frame_seq": 1, "mode": "dry-run"});
        let mut more = base.clone();
        more["cmd_id"] = json!(format!("r{i}"));
        for (k, v) in extra.as_object().unwrap() {
            more[k] = v.clone();
        }
        plain.push(base);
        rich.push(more);
    }
    brain.say(ev::COMMANDS, json!({"cmds": plain, "turn": "x"}));
    c.pump(T).unwrap();
    brain.say(ev::COMMANDS, json!({"cmds": rich, "turn": "y", "unknown": true}));
    c.pump(T).unwrap();
    let r = &c.results;
    assert_eq!(r.len(), 8, "{r:?}");
    for i in 0..4 {
        let (p, q) = (&r[i], &r[i + 4]);
        assert_eq!(
            (p.ok, &p.error, &p.observed),
            (q.ok, &q.error, &q.observed),
            "{p:?} vs {q:?}"
        );
    }
    assert!(r[0].ok && r[1].ok, "{r:?}");
    assert!(h.posted.borrow().is_empty());
}
