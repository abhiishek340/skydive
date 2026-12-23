//! The generated wire types (src/wire.rs, from tools/protocol/wire_types.py) against
//! spec/skydive-protocol.v1.json and the hand-written types in `protocol` (T12.2):
//! every brain example decodes into its generated type and encodes back to the same JSON,
//! the generated table names every brain event, and wherever a hand-written type reads a
//! field it reads the same value.

use std::collections::BTreeSet;
use std::path::PathBuf;

use serde_json::{Value, json};
use skydive_client_core::protocol::{self, BRAIN_TO_CLIENT, ev};
use skydive_client_core::wire;

fn spec() -> Value {
    let mut dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    loop {
        let p = dir.join("spec/skydive-protocol.v1.json");
        if p.is_file() {
            return serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
        }
        assert!(dir.pop(), "spec/skydive-protocol.v1.json not found");
    }
}

/// Drops nulls (absent and null mean the same to every client) and reads numbers as f64.
fn norm(v: &Value) -> Value {
    match v {
        Value::Object(o) => Value::Object(
            o.iter()
                .filter(|(_, v)| !v.is_null())
                .map(|(k, v)| (k.clone(), norm(v)))
                .collect(),
        ),
        Value::Array(a) => Value::Array(a.iter().map(norm).collect()),
        Value::Number(n) => json!(n.as_f64().unwrap()),
        other => other.clone(),
    }
}

/// Every leaf of `part` is in `whole` with the same value.
fn contained(part: &Value, whole: &Value, path: &str) -> Result<(), String> {
    match (part, whole) {
        (Value::Object(p), Value::Object(w)) => {
            for (k, v) in p {
                let sub = w
                    .get(k)
                    .ok_or_else(|| format!("{path}.{k}: only the hand-written type has it"))?;
                contained(v, sub, &format!("{path}.{k}"))?;
            }
            Ok(())
        }
        (Value::Array(p), Value::Array(w)) if p.len() == w.len() => p
            .iter()
            .zip(w)
            .enumerate()
            .try_for_each(|(i, (a, b))| contained(a, b, &format!("{path}[{i}]"))),
        (a, b) if a == b => Ok(()),
        (a, b) => Err(format!("{path}: hand-written {a} != generated {b}")),
    }
}

/// The hand-written type for an event, re-encoded, or None where `protocol` keeps the event
/// as `BrainEvent::Other`.
fn hand_written(kind: &str, data: &Value) -> Option<Value> {
    fn rt<T: serde::de::DeserializeOwned + serde::Serialize>(data: &Value) -> Value {
        let t: T = serde_json::from_value(data.clone()).expect("hand-written type decodes");
        serde_json::to_value(t).unwrap()
    }
    Some(match kind {
        ev::SESSION_CREATED => rt::<protocol::SessionCreated>(data),
        ev::LABEL_UPDATED => rt::<protocol::LabelUpdated>(data),
        ev::COMMANDS => rt::<protocol::Commands>(data),
        ev::COMMANDS_CANCEL => rt::<protocol::CommandsCancel>(data),
        ev::CONFIRM_REQUEST => rt::<protocol::ConfirmRequest>(data),
        ev::SAY => rt::<protocol::Say>(data),
        ev::ERROR => rt::<protocol::ErrorEvent>(data),
        ev::AX_QUERY => rt::<protocol::AxQuery>(data),
        ev::TASK_UPDATED => rt::<protocol::TaskUpdated>(data),
        _ => return None,
    })
}

fn brain_examples(s: &Value) -> Vec<(String, String, Value)> {
    let mut out = vec![];
    for (name, def) in s["$defs"].as_object().unwrap() {
        if def["x-direction"] != "brain-to-client" {
            continue;
        }
        for kind in def["x-events"].as_array().into_iter().flatten() {
            for example in def["examples"].as_array().into_iter().flatten() {
                out.push((name.clone(), kind.as_str().unwrap().to_string(), example.clone()));
            }
        }
    }
    out
}

#[test]
fn generated_table_names_every_brain_event() {
    let generated: BTreeSet<&str> = wire::BRAIN_EVENTS.iter().map(|(e, _)| *e).collect();
    let hand: BTreeSet<&str> = BRAIN_TO_CLIENT.iter().copied().collect();
    assert_eq!(generated, hand);
    assert_eq!(wire::decode("session.create", &json!({})).unwrap(), None);
}

#[test]
fn every_brain_example_round_trips_through_the_generated_types() {
    let s = spec();
    let examples = brain_examples(&s);
    assert!(examples.len() >= 15);
    let mut compared = BTreeSet::new();
    for (name, kind, example) in examples {
        let decoded = wire::decode(&kind, &example)
            .unwrap_or_else(|e| panic!("{name} {kind}: {e}"))
            .unwrap_or_else(|| panic!("{kind}: not a generated brain event"));
        let back = match &decoded {
            wire::BrainData::AXQuery(v) => serde_json::to_value(v),
            wire::BrainData::ClockReport(v) => serde_json::to_value(v),
            wire::BrainData::CommandsCancel(v) => serde_json::to_value(v),
            wire::BrainData::CommandsEvent(v) => serde_json::to_value(v),
            wire::BrainData::ConfirmClosed(v) => serde_json::to_value(v),
            wire::BrainData::ConfirmRequest(v) => serde_json::to_value(v),
            wire::BrainData::ErrorEvent(v) => serde_json::to_value(v),
            wire::BrainData::FrameRequest(v) => serde_json::to_value(v),
            wire::BrainData::HandsFreeState(v) => serde_json::to_value(v),
            wire::BrainData::InkDraw(v) => serde_json::to_value(v),
            wire::BrainData::LabelUpdated(v) => serde_json::to_value(v),
            wire::BrainData::LiveActivity(v) => serde_json::to_value(v),
            wire::BrainData::LiveState(v) => serde_json::to_value(v),
            wire::BrainData::LiveTranscript(v) => serde_json::to_value(v),
            wire::BrainData::SafetyEvent(v) => serde_json::to_value(v),
            wire::BrainData::SayEvent(v) => serde_json::to_value(v),
            wire::BrainData::SessionCreated(v) => serde_json::to_value(v),
            wire::BrainData::TaskReceipt(v) => serde_json::to_value(v),
            wire::BrainData::TaskUpdated(v) => serde_json::to_value(v),
            wire::BrainData::VoiceHeard(v) => serde_json::to_value(v),
            wire::BrainData::VoiceTranscript(v) => serde_json::to_value(v),
            wire::BrainData::WatchUpdated(v) => serde_json::to_value(v),
        }
        .unwrap();
        assert_eq!(
            norm(&back),
            norm(&example),
            "{name} {kind}: the generated type changes the payload"
        );
        if let Some(hand) = hand_written(&kind, &example) {
            contained(&norm(&hand), &norm(&back), &format!("{name} {kind}")).unwrap_or_else(|e| panic!("{e}"));
            compared.insert(kind);
        }
    }
    // Every event the hand-written client decodes into its own type was compared.
    assert_eq!(compared.len(), 9, "{compared:?}");
}

#[test]
fn generated_types_reject_what_the_spec_rejects() {
    // additionalProperties: false
    assert!(wire::decode("say", &json!({"text": "hi", "extra": 1})).is_err());
    // a closed enum (T12.1)
    assert!(wire::decode("error", &json!({"code": "made_up", "message": "x"})).is_err());
    // a required field
    assert!(wire::decode("confirm.request", &json!({"confirm_id": "c", "summary": "s"})).is_err());
    // task ids are integers or strings
    for id in [json!(7), json!("t7")] {
        let data = json!({"task_id": id, "state": "done", "title": "t"});
        assert!(wire::decode("task.updated", &data).unwrap().is_some());
    }
    assert!(wire::decode("task.updated", &json!({"task_id": 1.5, "state": "done", "title": "t"})).is_err());
}

#[test]
fn a_users_open_carries_front_through_the_generated_type() {
    let data = json!({"cmds": [{"cmd_id": "c", "line": "open \"Safari\"", "mode": "background", "front": true}]});
    match wire::decode("computer.commands", &data).unwrap() {
        Some(wire::BrainData::CommandsEvent(c)) => assert_eq!(c.cmds[0].front, Some(true)),
        other => panic!("{other:?}"),
    }
    // A model's open has no `front`, and the field is a boolean.
    let plain = json!({"cmds": [{"cmd_id": "c", "line": "open \"Safari\"", "mode": "background"}]});
    match wire::decode("computer.commands", &plain).unwrap() {
        Some(wire::BrainData::CommandsEvent(c)) => assert_eq!(c.cmds[0].front, None),
        other => panic!("{other:?}"),
    }
    let bad = json!({"cmds": [{"cmd_id": "c", "line": "open \"Safari\"", "front": "yes"}]});
    assert!(wire::decode("computer.commands", &bad).is_err());
}
