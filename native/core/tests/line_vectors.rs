//! spec/line-vectors.json (generated from the Python grammar by
//! tools/protocol/line_vectors.py): the Rust parser accepts and refuses the
//! same lines. These clients get lines only from the brain, so a line the brain
//! ignores as prose is refused here like a wrong one. Vectors with a `rust`
//! skip (lines the brain cleans first, verbs these clients do not implement)
//! do not apply.

use std::path::PathBuf;

use serde_json::{Map, Value, json};
use skydive_client_core::lines::{Button, Line, parse};

fn vectors() -> Vec<Value> {
    let mut dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    loop {
        let p = dir.join("spec/line-vectors.json");
        if p.is_file() {
            let doc: Value = serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
            return doc["vectors"].as_array().unwrap().clone();
        }
        assert!(dir.pop(), "spec/line-vectors.json not found");
    }
}

fn button(b: Button) -> &'static str {
    match b {
        Button::Left => "left",
        Button::Right => "right",
        Button::Middle => "middle",
    }
}

/// `hold mouse right` is `mouse_right` here and `{key: mouse, button: right}` in Python.
fn key_args(key: &str) -> Value {
    match key.strip_prefix("mouse_") {
        Some(b) => json!({"key": "mouse", "button": b}),
        None => json!({"key": key}),
    }
}

/// The line in the grammar's terms: its verb and the arguments it keeps
/// (None for lines acknowledged without input, which keep only the verb).
fn as_grammar(line: &Line) -> (String, Option<Value>) {
    let (verb, args) = match line {
        Line::Move { x, y } => ("move", json!({"x": x, "y": y})),
        Line::Double { x, y } => ("double", json!({"x": x, "y": y})),
        Line::Click { x, y, button: b, count } => {
            ("click", json!({"x": x, "y": y, "button": button(*b), "count": count}))
        }
        Line::Drag { x1, y1, x2, y2 } => ("drag", json!({"x1": x1, "y1": y1, "x2": x2, "y2": y2})),
        Line::Scroll { x, y, dx, dy } => ("scroll", json!({"x": x, "y": y, "dx": dx, "dy": dy})),
        Line::Type { text } => ("type", json!({ "text": text })),
        Line::Press { keys } => ("press", json!({ "keys": keys })),
        Line::Hold { key } => ("hold", key_args(key)),
        Line::Release { key } => ("release", key_args(key)),
        Line::Wait { ms } => ("wait", json!({ "ms": ms })),
        Line::PressElement { n } => ("el_press", json!({ "el": n })),
        Line::TypeElement { n, text } => ("el_type", json!({"el": n, "text": text})),
        Line::FocusElement { n } => ("el_focus", json!({ "el": n })),
        Line::Open { target } => ("open", json!({ "text": target })),
        Line::NoInput { verb } => return (verb.clone(), None),
        Line::Show(mark) => return (mark.verb().into(), None),
    };
    (verb.into(), Some(args))
}

/// The verb a no-input line keeps: `point X Y` and `point #N` are both `point`.
fn wire_verb(verb: &str) -> &str {
    match verb {
        "point_at" | "el_point" => "point",
        v => v,
    }
}

#[test]
fn the_rust_parser_agrees_with_the_python_grammar() {
    let vectors = vectors();
    assert!(vectors.len() > 300, "only {} vectors", vectors.len());
    let mut failures = Vec::new();
    let mut checked = 0;
    for v in &vectors {
        if v["skip"].get("rust").is_some() {
            continue;
        }
        checked += 1;
        let line = v["line"].as_str().unwrap();
        let parsed = parse(line);
        match (&v["expect"], &parsed) {
            (Value::String(_), Err(_)) => {}
            (Value::String(want), Ok(got)) => failures.push(format!("{line:?}: want {want}, got {got:?}")),
            (Value::Object(_), Err(e)) => failures.push(format!("{line:?}: want {}, got error {e}", v["expect"])),
            (Value::Object(want), Ok(got)) => {
                let want_verb = want["verb"].as_str().unwrap();
                let (verb, args) = as_grammar(got);
                let same_verb = match &args {
                    Some(_) => verb == want_verb,
                    None => verb == wire_verb(want_verb),
                };
                // Every argument the Rust line keeps has Python's value.
                let empty = Map::new();
                let want_args = want["args"].as_object().unwrap_or(&empty);
                let same_args = args
                    .as_ref()
                    .and_then(Value::as_object)
                    .is_none_or(|a| a.iter().all(|(k, val)| want_args.get(k) == Some(val)));
                if !(same_verb && same_args) {
                    failures.push(format!("{line:?}: want {}, got {got:?}", v["expect"]));
                }
            }
            _ => failures.push(format!("{line:?}: bad vector {}", v["expect"])),
        }
    }
    assert!(checked > 250, "only {checked} vectors apply");
    assert!(
        failures.is_empty(),
        "{} of {checked} lines disagree:\n{}",
        failures.len(),
        failures.join("\n")
    );
}
