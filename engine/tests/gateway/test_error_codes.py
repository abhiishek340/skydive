"""The brain's error codes are a closed list, in the spec (T12.1)."""

import ast
import json
from pathlib import Path

from skydive.agent.receipt import ENDINGS

ROOT = Path(__file__).resolve().parents[3]
SPEC = json.loads((ROOT / "spec" / "skydive-protocol.v1.json").read_text())
CODES = set(SPEC["$defs"]["Error"]["properties"]["code"]["enum"])


def emitted_codes():
    """Every code= of an emit("error", ...) call in the brain, and the
    non-literal ones it finds."""
    literal, other = set(), []
    for path in (ROOT / "engine" / "skydive").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant)):
                continue
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", "")
            if node.args[0].value != "error" or name != "emit":  # self.emit(...) or a local emit = s.emit
                continue
            for kw in node.keywords:
                if kw.arg == "code":
                    if isinstance(kw.value, ast.Constant):
                        literal.add(kw.value.value)
                    else:
                        other.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}: {ast.unparse(kw.value)}")
    return literal, other


def test_every_literal_code_is_in_the_spec():
    literal, _ = emitted_codes()
    assert literal, "no error codes found: the scan is broken"
    assert literal <= CODES, f"add to the spec's Error.code enum: {sorted(literal - CODES)}"


def test_the_only_computed_code_is_a_run_ending_and_every_failure_ending_is_listed():
    _, other = emitted_codes()
    assert len(other) == 1 and other[0].startswith("engine/skydive/gateway/session.py:")
    assert other[0].endswith(": result.status")
    # failure_message's endings: everything but done and asked can be a code.
    assert set(ENDINGS) - {"done", "asked"} <= CODES


def test_the_spec_lists_nothing_the_brain_never_sends():
    literal, _ = emitted_codes()
    endings = set(ENDINGS) - {"done", "asked"}
    assert CODES - literal - endings == set()
