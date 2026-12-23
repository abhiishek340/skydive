"""spec/secure-key-vectors.json: which lines put text into the focused field (S-16), so that a
client checks for a password field right before it types. The brain's gate
(`types_into_field`), the macOS client (`Executor.entersText`, SecureKeyVectorTests.swift) and the
Windows and Linux clients (`secure::enters_text`, native/core/tests/secure_key_vectors.rs) read the
same file."""

import json
from pathlib import Path

import pytest

from skydive.control.grammar import Command, parse_line
from skydive.policy.gate import types_into_field

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "spec/secure-key-vectors.json").is_file())
CASES = json.loads((ROOT / "spec/secure-key-vectors.json").read_text(encoding="utf-8"))["cases"]


def test_the_vectors_cover_both_answers_held_keys_and_every_line_kind():
    assert {c["enters"] for c in CASES} == {True, False}
    assert any(c["held"] for c in CASES if c["enters"]) and any(c["held"] for c in CASES if not c["enters"])
    verbs = {c["line"].split()[0] for c in CASES}
    assert {"type", "press", "hold", "release", "click"} <= verbs
    assert not any("#" in c["line"] for c in CASES), "element lines are left out (see the file's about)"


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['line']} held={c['held']}")
def test_the_gate_agrees_with_the_vector(case):
    cmd = parse_line(case["line"])
    assert isinstance(cmd, Command), cmd
    assert types_into_field(cmd, case["held"]) is case["enters"]
