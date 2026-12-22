//! The client streams nothing to, and acts on nothing from, a brain that has
//! not proved it knows the session token. In memory, with the fake backends.

use std::thread;
use std::time::Duration;

use serde_json::{Value, json};
use skydive_client_core::auth::{self, BRAIN_ROLE, CLIENT_ROLE};
use skydive_client_core::fakes;
use skydive_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use skydive_client_core::{Client, ClientConfig};

const TOKEN: &str = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
const T: Duration = Duration::from_secs(1);

fn say(brain: &mut MemTransport, kind: &str, data: Value) {
    let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
    brain.send_text(env.to_string()).unwrap();
}

fn recv_create(brain: &mut MemTransport) -> Value {
    match brain.recv(T).unwrap() {
        Some(Incoming::Text(t)) => {
            let v: Value = serde_json::from_str(&t).unwrap();
            assert_eq!(v["type"], "session.create");
            v["data"].clone()
        }
        other => panic!("expected session.create, got {other:?}"),
    }
}

/// A brain on its own thread: reads session.create, then answers with
/// `answer(nonce, client proof)` as the `auth` of session.created (None: no auth).
/// `before` events go out first, ahead of session.created.
fn run(
    answer: fn(&str, &str) -> Option<String>,
    before: Vec<(&'static str, Value)>,
) -> (Result<(), String>, fakes::FakeHandles, Vec<String>) {
    let (client_end, mut brain) = mem_pair();
    let worker = thread::spawn(move || {
        let create = recv_create(&mut brain);
        let nonce = create["auth"]["nonce"].as_str().unwrap().to_string();
        let claim = create["auth"]["proof"].as_str().unwrap().to_string();
        assert!(
            auth::verify(TOKEN, CLIENT_ROLE, &nonce, &claim),
            "the client's claim is valid"
        );
        for (kind, data) in before {
            say(&mut brain, kind, data);
        }
        let mut created = json!({"session": "s_1", "brain": "skydive/0.1"});
        if let Some(p) = answer(&nonce, &claim) {
            created["auth"] = json!({ "proof": p });
        }
        // The client may already have hung up (it refused an earlier event).
        let env = json!({"type": "session.created", "id": "evt_b", "session": "s_1", "ts": 1.0, "data": created});
        let _ = brain.send_text(env.to_string());
        // Whatever the client sends next (it must send nothing for a refused brain).
        let mut sent = vec![];
        while let Ok(Some(Incoming::Text(t))) = brain.recv(Duration::from_millis(100)) {
            let v: Value = serde_json::from_str(&t).unwrap();
            sent.push(v["type"].as_str().unwrap().to_string());
        }
        sent
    });
    let (backends, handles) = fakes::backends(None);
    let mut cfg = ClientConfig::new("skydive-test/0.1");
    cfg.session_token = Some(TOKEN.into());
    let mut c = Client::new(cfg, client_end, backends);
    let out = c.start(T).map(|_| ());
    drop(c);
    let sent = worker.join().unwrap();
    (out, handles, sent)
}

#[test]
fn the_right_proof_opens_the_session() {
    let (out, _, _) = run(|nonce, _| Some(auth::proof(TOKEN, BRAIN_ROLE, nonce)), vec![]);
    assert_eq!(out, Ok(()));
}

#[test]
fn a_wrong_missing_or_reflected_proof_is_refused() {
    let answers: [fn(&str, &str) -> Option<String>; 4] = [
        |_, _| Some("0".repeat(64)),
        |_, _| None,
        |_, claim| Some(claim.to_string()), // the client's own proof sent back
        |nonce, _| Some(auth::proof(&"d".repeat(64), BRAIN_ROLE, nonce)),
    ];
    for answer in answers {
        let (out, _, _) = run(answer, vec![]);
        assert!(out.unwrap_err().starts_with("brain_unverified"));
    }
}

#[test]
fn commands_sent_before_the_proof_are_never_run() {
    let cmds = json!({"cmds": [{"cmd_id": "c1", "line": "click 10 10", "mode": "dry-run"}]});
    let (out, handles, sent) = run(|_, _| Some("0".repeat(64)), vec![("computer.commands", cmds)]);
    assert!(out.is_err());
    assert!(handles.posted.borrow().is_empty());
    assert!(sent.is_empty(), "nothing went to an unproven brain: {sent:?}");
}

#[test]
fn without_a_token_there_is_no_handshake() {
    let (client_end, mut brain) = mem_pair();
    say(
        &mut brain,
        "session.created",
        json!({"session": "s_1", "brain": "skydive/0.1"}),
    );
    let mut c = Client::new(
        ClientConfig::new("skydive-test/0.1"),
        client_end,
        fakes::backends(None).0,
    );
    c.start(T).unwrap();
    assert!(recv_create(&mut brain).get("auth").is_none());
}

#[test]
fn a_message_that_does_not_parse_before_the_session_fails_closed() {
    // After the session exists an unknown event is skipped; during the
    // handshake it still ends the start, as a malformed session.created does.
    let right = |nonce: &str, _: &str| Some(auth::proof(TOKEN, BRAIN_ROLE, nonce));
    let (out, _, sent) = run(right, vec![("brain.future.thing", json!({}))]);
    assert_eq!(out, Err("unknown event brain.future.thing".into()));
    assert!(sent.is_empty(), "{sent:?}");
    let (out, _, sent) = run(right, vec![("session.created", json!({"brain": 5}))]);
    assert!(out.unwrap_err().starts_with("bad session.created data"));
    assert!(sent.is_empty(), "{sent:?}");
}
