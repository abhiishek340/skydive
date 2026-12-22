"""The generated wire types (tools/protocol/wire_types.py, T12.2): the checked-in Swift and Rust
files match what the spec generates, so CI fails when the spec changes without them. The
generator refuses schema forms it does not handle instead of guessing a type."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "spec/skydive-protocol.v1.json").is_file())


def load_generator():
    spec = importlib.util.spec_from_file_location("wire_types", ROOT / "tools/protocol/wire_types.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wire_types"] = mod  # dataclasses look their module up while the class is built
    spec.loader.exec_module(mod)
    return mod


GEN = load_generator()
SPEC = json.loads((ROOT / "spec/skydive-protocol.v1.json").read_text(encoding="utf-8"))


def test_checked_in_files_match_the_spec():
    for path, text in GEN.generate(SPEC).items():
        rel = path.relative_to(ROOT).as_posix()
        # a Windows checkout with autocrlf has CRLF line ends; the content is what counts
        current = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        assert current == text, f"{rel} is stale: run python3 tools/protocol/wire_types.py"


def test_check_mode_reports_stale_files(tmp_path, monkeypatch, capsys):
    stale = tmp_path / "Wire.swift"
    stale.write_text("// old\n", encoding="utf-8")
    monkeypatch.setattr(GEN, "SWIFT_OUT", stale)
    monkeypatch.setattr(GEN, "ROOT", tmp_path)
    monkeypatch.setattr(GEN, "RUST_OUT", tmp_path / "wire.rs")
    (tmp_path / "wire.rs").write_text(GEN.generate(SPEC)[GEN.RUST_OUT], encoding="utf-8")
    assert GEN.main(["--check"]) == 1
    assert "Wire.swift" in capsys.readouterr().out
    assert stale.read_text(encoding="utf-8") == "// old\n"  # --check writes nothing


def test_every_brain_event_has_a_generated_type():
    model = GEN.Builder(SPEC).build()
    b2c = {
        ev for d in SPEC["$defs"].values() if d.get("x-direction") == "brain-to-client" for ev in d.get("x-events", [])
    }
    assert set(model.events) == b2c
    # payload types carry the spec's x-swift names
    assert model.events["error"] == "ErrorEvent" and model.events["say"] == "SayEvent"
    codes = model.enums["ErrorEventCode"].values
    assert codes == SPEC["$defs"]["Error"]["properties"]["code"]["enum"]


def tiny(props: dict, **extra) -> dict:
    return {
        "$defs": {
            "Thing": {
                "x-direction": "brain-to-client",
                "x-events": ["thing"],
                "type": "object",
                "additionalProperties": False,
                "properties": props,
                **extra,
            }
        }
    }


def test_optional_nullable_and_shared_forms():
    model = GEN.Builder(
        tiny(
            {
                "a": {"type": "string"},
                "b": {"type": ["number", "null"]},
                "id": {"type": ["integer", "string"]},
                "notes": {"oneOf": [{"type": "array", "items": {"type": "string"}}, {"type": "string"}]},
                "check": {"oneOf": [{"type": "null"}, {"type": "object", "properties": {"p": {"type": "number"}}}]},
                "params": {"type": "object"},
            },
            required=["a", "b", "check"],
        )
    ).build()
    fields = {f.wire: f for f in model.structs["Thing"].fields}
    assert not fields["a"].optional
    assert fields["b"].optional and fields["b"].ty.rust == "f64"
    assert fields["id"].ty.swift == "IntOrString" and fields["notes"].ty.swift == "StringOrStrings"
    assert fields["check"].optional and fields["check"].ty.swift == "ThingCheck"
    assert fields["params"].ty.rust == "Map<String, Value>"
    assert model.structs["Thing"].strict


@pytest.mark.parametrize(
    "prop",
    [
        {"type": ["integer", "boolean"]},
        {"oneOf": [{"type": "integer"}, {"type": "boolean"}]},
        {"enum": [1, 2]},
        {"type": "array"},
        {"type": "null"},
        {"type": "array", "items": {"type": ["string", "null"]}},
        {"type": "tuple"},
    ],
)
def test_unsupported_forms_stop_the_generator(prop):
    with pytest.raises(GEN.SpecError):
        GEN.Builder(tiny({"x": prop})).build()


def test_unsupported_object_keywords_stop_the_generator():
    with pytest.raises(GEN.SpecError):
        GEN.Builder(tiny({"x": {"type": "string"}}, patternProperties={})).build()
    with pytest.raises(GEN.SpecError):
        GEN.Builder(tiny({"x": {"type": "string"}}, additionalProperties={"type": "string"})).build()


def test_case_names_and_keywords():
    assert GEN.case_name("AXQuery") == "axQuery"
    assert GEN.case_name("SayEvent") == "sayEvent"
    assert GEN.camel("dry-run") == "dryRun" and GEN.camel("max_turns") == "maxTurns"
    assert GEN.swift_ident("final") == "`final`" and GEN.rust_ident("type") == "r#type"
