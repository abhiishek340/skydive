//! The binaries' `cli_main` (flags to exit code) against brains that
//! misbehave on purpose: one that refuses, one that never answers, one that
//! drops mid-run, one that stops the task, and Ctrl-C at each step. Each
//! brain is a WebSocket server on a free loopback port in this process,
//! speaking the real handshake (crate::auth). Fake OS backends: nothing on
//! this machine is captured or touched.

use std::net::{TcpListener, TcpStream};
use std::sync::Mutex;
use std::sync::mpsc::{Receiver, channel};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use skydive_client_core::auth;
use skydive_client_core::cli::Failure;
use skydive_client_core::interrupt::{self, Signal};
use skydive_client_core::runner::{Args, Outcome, cli_main};
use tungstenite::protocol::CloseFrame;
use tungstenite::protocol::frame::coding::CloseCode;
use tungstenite::{Message, WebSocket};

/// Tests that touch the process-wide Ctrl-C flag run one at a time.
static SERIAL: Mutex<()> = Mutex::new(());

fn token() -> String {
    "5e".repeat(32)
}

/// What one scripted brain does once it has read session.create.
type Script = Box<dyn FnOnce(&mut Ws, &str) + Send>;
type Ws = WebSocket<TcpStream>;

struct ScriptedBrain {
    url: String,
    /// Every text event the client sent, in order, once the brain's script ends.
    events: Receiver<Vec<Value>>,
    thread: Option<JoinHandle<()>>,
}

impl ScriptedBrain {
    fn events(mut self) -> Vec<Value> {
        let got = self.events.recv_timeout(Duration::from_secs(10)).unwrap_or_default();
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
        got
    }
}

/// Reads everything the client sends until it closes or `idle` passes.
fn read_rest(ws: &mut Ws, idle: Duration) -> Vec<Value> {
    ws.get_mut().set_read_timeout(Some(idle)).unwrap();
    let mut out = vec![];
    while let Ok(m) = ws.read() {
        if let Message::Text(t) = m {
            out.push(serde_json::from_str(t.as_str()).unwrap());
        }
    }
    out
}

/// A brain that answers the handshake (with a correct proof unless the script
/// refuses first) and then runs `script`.
fn brain(script: Script) -> ScriptedBrain {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let (tx, rx) = channel();
    let thread = std::thread::spawn(move || {
        let (stream, _) = listener.accept().unwrap();
        let mut ws = tungstenite::accept(stream).unwrap();
        let create: Value = loop {
            if let Message::Text(t) = ws.read().unwrap() {
                break serde_json::from_str(t.as_str()).unwrap();
            }
        };
        assert_eq!(create["type"], "session.create");
        let nonce = create["data"]["auth"]["nonce"].as_str().unwrap().to_string();
        let mut events = vec![create];
        script(&mut ws, &nonce);
        events.extend(read_rest(&mut ws, Duration::from_millis(300)));
        let _ = tx.send(events);
    });
    ScriptedBrain {
        url: format!("ws://127.0.0.1:{port}/v1/session"),
        events: rx,
        thread: Some(thread),
    }
}

fn send(ws: &mut Ws, kind: &str, data: Value) {
    let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
    ws.send(Message::text(env.to_string())).unwrap();
}

fn created(ws: &mut Ws, nonce: &str) {
    let proof = auth::proof(&token(), auth::BRAIN_ROLE, nonce);
    send(
        ws,
        "session.created",
        json!({"session": "s_1", "brain": "skydive/0.1", "auth": {"proof": proof}, "never_touch": []}),
    );
}

/// Waits for the client's request, then returns it.
fn request(ws: &mut Ws) -> Value {
    ws.get_mut().set_read_timeout(Some(Duration::from_secs(5))).unwrap();
    loop {
        if let Message::Text(t) = ws.read().unwrap() {
            let v: Value = serde_json::from_str(t.as_str()).unwrap();
            if v["type"] == "input.text.append" {
                return v;
            }
        }
    }
}

fn task(ws: &mut Ws, state: &str, ending: Option<(&str, &str)>) {
    let mut data = json!({"task_id": 1, "state": state, "title": "type hello", "origin": "user"});
    if let Some((status, reason)) = ending {
        data["ending"] = json!({"status": status, "reason": reason});
    }
    send(ws, "task.updated", data);
}

fn token_file() -> String {
    let path = std::env::temp_dir().join(format!("skydive-cli-brains-{}.token", std::process::id()));
    std::fs::write(&path, token()).unwrap();
    path.to_str().unwrap().to_string()
}

fn no_disclosure(_: &Args) -> String {
    String::new()
}

fn no_real(_: &Args, _: &mut dyn FnMut(String)) -> Result<Outcome, Failure> {
    unreachable!("every run here is --fake")
}

/// The binary's main on `url`: (exit code, stdout, stderr).
fn main_on(url: &str, extra: &[&str]) -> (i32, Vec<String>, Vec<String>) {
    let mut args: Vec<String> = ["--fake", "--brain", url, "--token-file", &token_file()]
        .iter()
        .map(|s| s.to_string())
        .collect();
    args.extend(extra.iter().map(|s| s.to_string()));
    let (mut out, mut err) = (vec![], vec![]);
    let code = cli_main(
        "skydive-linux/0.1",
        "0.1.0",
        &args,
        no_disclosure,
        no_real,
        &mut |l| out.push(l),
        &mut |l| err.push(l),
    );
    (code, out, err)
}

fn kinds(events: &[Value]) -> Vec<String> {
    events.iter().map(|e| e["type"].as_str().unwrap().to_string()).collect()
}

const REQUEST: [&str; 4] = ["--text", "type hello", "--seconds", "3"];

#[test]
fn a_task_done_exits_0_and_a_connection_check_too() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    let b = brain(Box::new(|ws, nonce| {
        created(ws, nonce);
        request(ws);
        task(ws, "active", None);
        send(ws, "say", json!({"text": "Typed it."}));
        task(ws, "done", Some(("done", "Typed hello")));
    }));
    let (code, out, err) = main_on(&b.url.clone(), &REQUEST);
    assert_eq!(code, 0, "{out:?} {err:?}");
    assert_eq!(out.last().unwrap(), "done: Typed hello");
    assert!(out.contains(&"say: Typed it.".to_string()), "{out:?}");
    assert!(err.is_empty(), "{err:?}");
    b.events();

    let b = brain(Box::new(created));
    let (code, out, _) = main_on(&b.url.clone(), &[]);
    assert_eq!(code, 0);
    assert!(out.last().unwrap().starts_with("ready: "), "{out:?}");
    assert!(!kinds(&b.events()).contains(&"input.text.append".to_string()));
}

#[test]
fn a_question_from_the_model_is_shown_as_one_not_as_done() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    let b = brain(Box::new(|ws, nonce| {
        created(ws, nonce);
        request(ws);
        task(ws, "active", None);
        send(ws, "say", json!({"text": "Which file do you mean?"}));
        task(ws, "done", Some(("asked", "Which file do you mean?")));
    }));
    let (code, out, err) = main_on(&b.url.clone(), &REQUEST);
    assert_eq!(code, 0, "{out:?} {err:?}");
    assert_eq!(
        out.last().unwrap(),
        "asked: Which file do you mean? (answer with a new --text request)"
    );
    b.events();
}

#[test]
fn a_task_the_brain_stops_or_that_runs_out_of_time_exits_1() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    let b = brain(Box::new(|ws, nonce| {
        created(ws, nonce);
        request(ws);
        task(ws, "active", None);
        task(ws, "stopped", Some(("stuck", "Tried three times and got nowhere")));
    }));
    let (code, _, err) = main_on(&b.url.clone(), &REQUEST);
    assert_eq!(code, 1, "{err:?}");
    assert_eq!(err[0], "error: task stopped: Tried three times and got nowhere");
    b.events();

    // A brain that takes the request and then says nothing more.
    let b = brain(Box::new(|ws, nonce| {
        created(ws, nonce);
        request(ws);
        task(ws, "active", None);
        std::thread::sleep(Duration::from_millis(1500));
    }));
    let started = Instant::now();
    let (code, _, err) = main_on(&b.url.clone(), &["--text", "type hello", "--seconds", "1"]);
    assert_eq!(code, 1, "{err:?}");
    assert_eq!(err[0], "error: the task did not end within 1 s");
    assert!(started.elapsed() < Duration::from_secs(4));
    // Out of time: the brain is told to stop, as with Esc twice.
    let events = b.events();
    let nack = events.iter().find(|e| e["type"] == "computer.input.nack");
    assert_eq!(
        nack.map(|n| n["data"]["scope"].clone()),
        Some(json!("escape")),
        "{events:?}"
    );
}

#[test]
fn a_brain_that_refuses_exits_4_with_its_reason() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    for (reason, hint) in [
        ("authentication failed: wrong session proof", "--token-file"),
        ("never touch: the shared app is on the never-touch list", "never-touch"),
        ("invalid session.create or missing consent", "versions"),
    ] {
        let b = brain(Box::new(move |ws, _| {
            let frame = CloseFrame {
                code: CloseCode::Policy,
                reason: reason.into(),
            };
            ws.close(Some(frame)).unwrap();
            let _ = ws.flush();
        }));
        let (code, out, err) = main_on(&b.url.clone(), &REQUEST);
        assert_eq!(code, 4, "{reason}: {out:?} {err:?}");
        assert_eq!(err[0], format!("error: brain closed the session: {reason}"));
        assert!(err[1].contains(hint), "{err:?}");
        b.events();
    }
    // A brain whose proof is wrong is refused by the client: nothing is sent to it.
    let b = brain(Box::new(|ws, _| {
        send(
            ws,
            "session.created",
            json!({"session": "s_1", "brain": "x", "auth": {"proof": "0".repeat(64)}}),
        );
    }));
    let (code, _, err) = main_on(&b.url.clone(), &REQUEST);
    assert_eq!(code, 4, "{err:?}");
    assert!(err[0].starts_with("error: brain_unverified"), "{err:?}");
    assert_eq!(kinds(&b.events()), ["session.create"]);
}

#[test]
fn a_brain_that_never_answers_exits_3() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    // It takes session.create and says nothing.
    let b = brain(Box::new(|_, _| std::thread::sleep(Duration::from_secs(6))));
    let started = Instant::now();
    let (code, _, err) = main_on(&b.url.clone(), &REQUEST);
    assert_eq!(code, 3, "{err:?}");
    assert_eq!(err[0], "error: the brain did not answer within 5 s");
    assert!(started.elapsed() < Duration::from_secs(8), "{:?}", started.elapsed());
    assert_eq!(kinds(&b.events()), ["session.create"]);

    // Nothing listens on the port.
    let free = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("ws://127.0.0.1:{}/v1/session", free.local_addr().unwrap().port());
    drop(free);
    let (code, _, err) = main_on(&url, &REQUEST);
    assert_eq!(code, 3, "{err:?}");
    assert!(err[0].starts_with("error: cannot reach the brain"), "{err:?}");
}

#[test]
fn a_brain_that_drops_mid_run_exits_3_and_releases() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    // A clean close, a close with a reason, and a socket that just goes away.
    for how in ["close", "reason", "gone"] {
        let b = brain(Box::new(move |ws, nonce| {
            created(ws, nonce);
            request(ws);
            task(ws, "active", None);
            match how {
                "close" => {
                    ws.close(None).unwrap();
                    let _ = ws.flush();
                }
                "reason" => {
                    let frame = CloseFrame {
                        code: CloseCode::Away,
                        reason: "shutting down".into(),
                    };
                    ws.close(Some(frame)).unwrap();
                    let _ = ws.flush();
                }
                _ => {
                    let _ = ws.get_mut().shutdown(std::net::Shutdown::Both);
                }
            }
        }));
        let (code, out, err) = main_on(&b.url.clone(), &REQUEST);
        assert_eq!(code, 3, "{how}: {out:?} {err:?}");
        assert!(err[0].starts_with("error: lost the brain mid-run"), "{how}: {err:?}");
        assert!(err[1].contains("released"), "{err:?}");
        b.events();
    }
}

#[test]
fn ctrl_c_mid_run_exits_130_and_tells_the_brain() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    let b = brain(Box::new(|ws, nonce| {
        created(ws, nonce);
        request(ws);
        task(ws, "active", None);
        send(
            ws,
            "computer.commands",
            json!({"cmds": [{"cmd_id": "c_1", "line": "wait 5000"},
            {"cmd_id": "c_2", "line": "press a"}]}),
        );
        std::thread::sleep(Duration::from_millis(300));
        interrupt::note(); // the user presses Ctrl-C
    }));
    let (code, out, err) = main_on(&b.url.clone(), &["--text", "type hello", "--seconds", "10"]);
    interrupt::reset();
    assert_eq!(code, 130, "{out:?} {err:?}");
    assert_eq!(out.last().unwrap(), "stopped: you pressed Ctrl-C");
    let events = b.events();
    let nack = events
        .iter()
        .find(|e| e["type"] == "computer.input.nack")
        .unwrap_or_else(|| panic!("{events:?}"));
    assert_eq!(nack["data"]["scope"], "escape");
    assert_eq!(nack["data"]["cmd_ids"], json!(["c_1", "c_2"]));
}

#[test]
fn ctrl_c_before_the_request_goes_out_submits_nothing() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    // Ctrl-C while the client waits for session.created: the request must
    // not reach the brain (it would start a task the user just stopped).
    let b = brain(Box::new(|ws, nonce| {
        interrupt::note();
        created(ws, nonce);
    }));
    let (code, out, err) = main_on(&b.url.clone(), &REQUEST);
    interrupt::reset();
    assert_eq!(code, 130, "{out:?} {err:?}");
    assert_eq!(out.last().unwrap(), "stopped: you pressed Ctrl-C");
    let sent = kinds(&b.events());
    assert!(!sent.contains(&"input.text.append".to_string()), "{sent:?}");

    // Ctrl-C before connecting: nothing is contacted at all.
    interrupt::note();
    let (code, out, _) = main_on("ws://127.0.0.1:1/v1/session", &REQUEST);
    interrupt::reset();
    assert_eq!(code, 130);
    assert_eq!(out.last().unwrap(), "stopped: you pressed Ctrl-C");
}

#[test]
fn sigterm_and_the_terminal_closing_say_so_not_ctrl_c() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    for (by, line) in [
        (Signal::Terminate, "stopped: asked to stop"),
        (Signal::Hangup, "stopped: the terminal closed"),
    ] {
        // Mid-task: everything stops as for Ctrl-C, and the last line says why.
        interrupt::reset();
        let b = brain(Box::new(move |ws, nonce| {
            created(ws, nonce);
            request(ws);
            task(ws, "active", None);
            send(
                ws,
                "computer.commands",
                json!({"cmds": [{"cmd_id": "c_1", "line": "wait 5000"}]}),
            );
            std::thread::sleep(Duration::from_millis(300));
            interrupt::note_signal(by);
        }));
        let (code, out, err) = main_on(&b.url.clone(), &["--text", "type hello", "--seconds", "10"]);
        interrupt::reset();
        assert_eq!(code, 130, "{out:?} {err:?}");
        assert_eq!(out.last().unwrap(), line, "{out:?}");
        assert!(b.events().iter().any(|e| e["type"] == "computer.input.nack"));

        // Before connecting: nothing is contacted at all.
        interrupt::note_signal(by);
        let (code, out, _) = main_on("ws://127.0.0.1:1/v1/session", &REQUEST);
        interrupt::reset();
        assert_eq!(code, 130);
        assert_eq!(out.last().unwrap(), line);
    }
    // A Ctrl-C after a SIGTERM: the first one says why.
    interrupt::note_signal(Signal::Terminate);
    interrupt::note_signal(Signal::CtrlC);
    let (_, out, _) = main_on("ws://127.0.0.1:1/v1/session", &REQUEST);
    interrupt::reset();
    assert_eq!(out.last().unwrap(), "stopped: asked to stop");
}

#[cfg(unix)]
#[test]
fn a_real_sighup_and_sigterm_are_told_apart() {
    unsafe extern "C" {
        fn raise(sig: std::ffi::c_int) -> std::ffi::c_int;
    }
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::install();
    for (sig, by) in [(1, Signal::Hangup), (15, Signal::Terminate), (2, Signal::CtrlC)] {
        interrupt::reset();
        // SAFETY: the handler installed above only notes the request (the
        // first one: no exit).
        assert_eq!(unsafe { raise(sig) }, 0);
        assert!(interrupt::requested(), "{sig}");
        assert_eq!(interrupt::signal(), Some(by), "{sig}");
    }
    interrupt::reset();
}

#[test]
fn ctrl_c_while_the_brain_hangs_is_a_stop_not_a_connection_failure() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    // A brain that takes session.create and never answers; the user gives
    // up with Ctrl-C while the client waits.
    let b = brain(Box::new(|_, _| {
        interrupt::note();
        std::thread::sleep(Duration::from_secs(6));
    }));
    let (code, out, err) = main_on(&b.url.clone(), &REQUEST);
    interrupt::reset();
    assert_eq!(code, 130, "{out:?} {err:?}");
    assert_eq!(out.last().unwrap(), "stopped: you pressed Ctrl-C");
    assert!(err.is_empty(), "{err:?}");
    assert_eq!(kinds(&b.events()), ["session.create"]);

    // Something that accepts the connection and never finishes the
    // WebSocket handshake.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("ws://127.0.0.1:{}/v1/session", listener.local_addr().unwrap().port());
    let hang = std::thread::spawn(move || {
        let (_conn, _) = listener.accept().unwrap();
        interrupt::note();
        std::thread::sleep(Duration::from_secs(6));
    });
    let (code, out, err) = main_on(&url, &REQUEST);
    interrupt::reset();
    assert_eq!(code, 130, "{out:?} {err:?}");
    assert_eq!(out.last().unwrap(), "stopped: you pressed Ctrl-C");
    let _ = hang.join();
}

#[test]
fn a_screen_that_cannot_be_captured_exits_5() {
    use skydive_client_core::fakes;
    use skydive_client_core::runner::{RunHooks, parse_args, run_with_output};
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    let b = brain(Box::new(|ws, nonce| {
        created(ws, nonce);
        request(ws);
        task(ws, "active", None);
        std::thread::sleep(Duration::from_secs(3));
    }));
    let args: Vec<String> = [
        "--fake",
        "--brain",
        &b.url,
        "--token-file",
        &token_file(),
        "--seconds",
        "10",
    ]
    .iter()
    .chain(&["--text", "type hello"])
    .map(|s| s.to_string())
    .collect();
    let a = parse_args(&args).unwrap();
    let (backends, h) = fakes::backends(None);
    *h.fail_grabs.borrow_mut() = 1000; // every grab fails, past the retry budget
    let mut out = vec![];
    let f = run_with_output("skydive-linux/0.1", &a, backends, RunHooks::fake(), |l| out.push(l)).unwrap_err();
    assert_eq!(f.exit.code(), 5, "{f:?} {out:?}");
    assert!(f.message.starts_with("capture failed 6 times in a row"), "{f:?}");
    assert!(f.hint.unwrap().contains("permission"));
    b.events();
}

#[test]
fn bad_flags_exit_2_before_any_brain_is_contacted() {
    let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    interrupt::reset();
    for bad in [
        &["--seconds", "-1"][..],
        &["--mode", "drive"],
        &["--mode", "background"],
        &["--text"],
        &["--private", ""],
        &["--text", "hi", "extra"],
        &["--brain", "ws://127.0.0.1:1/other"],
        &["--token-file", "/nonexistent/skydive.token"],
        &["--verbose=1"],
        &["-x"],
    ] {
        let (mut out, mut err) = (vec![], vec![]);
        let args: Vec<String> = bad.iter().map(|s| s.to_string()).collect();
        let code = cli_main(
            "skydive-windows/0.1",
            "0.1.0",
            &args,
            no_disclosure,
            no_real,
            &mut |l| out.push(l),
            &mut |l| err.push(l),
        );
        assert_eq!(code, 2, "{bad:?}: {err:?}");
        assert!(out.is_empty(), "{bad:?}: {out:?}");
        assert_eq!(err.len(), 2, "{bad:?}: {err:?}");
        assert!(err[0].starts_with("error: ") && err[1].starts_with("hint: "), "{err:?}");
    }
}
