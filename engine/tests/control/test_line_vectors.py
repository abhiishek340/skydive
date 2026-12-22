"""spec/line-vectors.json: the lines the Python, Rust and Swift parsers must accept or refuse
alike. The file is what tools/protocol/line_vectors.py writes from this grammar, so a grammar
change that alters a line fails here until the vectors (and the clients) follow.
native/core/tests/line_vectors.rs and macos/Tests/SkyDiveCoreTests/LineVectorTests.swift read
the same file."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from skydive.control.grammar import Command, LineParser, Rejected

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "spec/line-vectors.json").is_file())


def load_generator():
    spec = importlib.util.spec_from_file_location("line_vectors", ROOT / "tools/protocol/line_vectors.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["line_vectors"] = mod
    spec.loader.exec_module(mod)
    return mod


GEN = load_generator()
VECTORS = json.loads((ROOT / "spec/line-vectors.json").read_text(encoding="utf-8"))["vectors"]


def test_checked_in_vectors_match_the_grammar():
    current = (ROOT / "spec/line-vectors.json").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert current == GEN.render(GEN.build()), (
        "spec/line-vectors.json is stale: run python3 tools/protocol/line_vectors.py"
    )


def test_check_mode_reports_a_stale_file(tmp_path, monkeypatch, capsys):
    stale = tmp_path / "line-vectors.json"
    stale.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(GEN, "OUT", stale)
    monkeypatch.setattr(GEN, "ROOT", tmp_path)
    assert GEN.main(["--check"]) == 1
    assert "line-vectors.json" in capsys.readouterr().out
    assert stale.read_text(encoding="utf-8") == "{}\n"  # --check writes nothing


def test_the_vectors_cover_every_outcome_and_name_known_clients():
    outcomes = {v["expect"] if isinstance(v["expect"], str) else "command" for v in VECTORS}
    assert outcomes == {"prose", "reject", "command"}
    assert len(VECTORS) > 300
    for v in VECTORS:
        assert set(v.get("skip", {})) <= {"rust", "swift"}, v
        assert ("reason" in v) == (v["expect"] == "reject"), v


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: repr(v["line"][:60]))
def test_streamed_lines_match_the_vector(vector):
    """The same line through the streaming parser the brain uses (fences, prose list)."""
    p = LineParser(elements=GEN.AnyElement())
    out = p.feed(vector["line"] + "\n")
    want = vector["expect"]
    if want == "prose":
        assert out == []
        return
    assert len(out) == 1, out
    got = out[0]
    if want == "reject":
        assert isinstance(got, Rejected) and got.reason == vector["reason"]
    else:
        assert isinstance(got, Command)
        assert got.verb == want["verb"]
        assert {k: v for k, v in got.args.items() if k not in {"element", "table"}} == want["args"]
