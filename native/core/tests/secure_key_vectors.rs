//! spec/secure-key-vectors.json: which lines put text into the focused field
//! (S-16), so that the client checks for a password field right before it
//! types. The brain's gate (engine/tests/policy/test_secure_key_vectors.py)
//! and the macOS client (SecureKeyVectorTests.swift) read the same file.

use serde_json::Value;
use skydive_client_core::lines::parse;
use skydive_client_core::secure::enters_text;

fn cases() -> Vec<Value> {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../spec/secure-key-vectors.json");
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    doc["cases"].as_array().unwrap().clone()
}

#[test]
fn the_rust_rule_agrees_with_the_brain_and_the_macos_client() {
    let cases = cases();
    assert!(cases.len() > 50);
    let mut failures = Vec::new();
    for c in &cases {
        let line = c["line"].as_str().unwrap();
        let held: Vec<String> = c["held"]
            .as_array()
            .unwrap()
            .iter()
            .map(|k| k.as_str().unwrap().to_string())
            .collect();
        let want = c["enters"].as_bool().unwrap();
        match parse(line) {
            Ok(l) if enters_text(&l, &held) == want => {}
            Ok(_) => failures.push(format!("{line:?} held {held:?}: want {want}")),
            Err(e) => failures.push(format!("{line:?}: does not parse: {e}")),
        }
    }
    assert!(failures.is_empty(), "{}", failures.join("\n"));
}
