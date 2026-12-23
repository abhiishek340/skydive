"""The CI gate's own checks (tools/ci/gate.py) and the Windows skip list (engine/tests/conftest.py)."""

from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
GATE_PATH = ROOT / "tools" / "ci" / "gate.py"

pytestmark = pytest.mark.skipif(sys.version_info < (3, 11), reason="gate.py needs tomllib")


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location("ci_gate", GATE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GOOD = """\
name: x
on:
  pull_request:
permissions:
  contents: read
jobs:
  a:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
      - run: echo ok
"""


def problems_of(gate, tmp_path, text):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True, exist_ok=True)
    path = wf / "w.yml"
    path.write_text(text)
    gate.ROOT = tmp_path
    try:
        return gate.workflow_problems(path)
    finally:
        gate.ROOT = ROOT


def test_a_clean_workflow_passes(gate, tmp_path):
    assert problems_of(gate, tmp_path, GOOD) == []


@pytest.mark.parametrize(
    "change, expected",
    [
        (("  pull_request:", "  pull_request_target:"), "pull_request_target"),
        (("@3d3c42e5aac5ba805825da76410c181273ba90b1", "@v7"), "not pinned by full commit SHA"),
        (("    timeout-minutes: 5\n", ""), "has no timeout-minutes"),
        (("  contents: read", "  contents: write"), "top-level permissions must be read-only"),
        (("permissions:\n  contents: read\n", ""), "no top-level permissions"),
        (("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    continue-on-error: true\n"), "continue-on-error"),
    ],
)
def test_each_policy_rule_is_enforced(gate, tmp_path, change, expected):
    problems = problems_of(gate, tmp_path, GOOD.replace(*change))
    assert any(expected in p for p in problems), problems


def test_local_actions_need_no_pin(gate, tmp_path):
    assert (
        problems_of(
            gate,
            tmp_path,
            GOOD.replace("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", "./.github/actions/local"),
        )
        == []
    )


def test_the_repo_workflows_pass_the_policy(gate):
    assert gate.workflows() == []


def test_every_python_dependency_is_pinned_exactly(gate, tmp_path):
    out = tmp_path / "pins.txt"
    assert gate.pins(out) == []
    lines = out.read_text().splitlines()
    assert lines and all("==" in line and ";" not in line for line in lines)


def test_leak_patterns(gate):
    home = "/" + "Users/" + "someone/project"
    assert gate.MACHINE_PATH.search(home)
    assert gate.MACHINE_PATH.search("/" + "home/" + "someone")
    assert not gate.MACHINE_PATH.search("/" + "Users/" + "Shared/x")
    mail = "someone" + "@" + "mail.test"
    assert gate.EMAIL.search(mail) and not gate.EMAIL_OK.search(mail)
    for ok in ("a" + "@" + "example.com", "1+a" + "@" + "users.noreply.github.com"):
        assert gate.EMAIL_OK.search(gate.EMAIL.search(ok).group(0))
    assert not gate.EMAIL.search("cargo-deny" + "@" + "0.22.1")  # a version, not an address
    # Subdomains of the reserved example domains are placeholders too (RFC 2606).
    assert gate.EMAIL_OK.search("a" + "@" + "example.com.example.net")
    assert not gate.EMAIL_OK.search("a" + "@" + "example.com.attacker.test")


def test_conflict_markers_are_found(gate, tmp_path):
    ours, base, mid, theirs = "<" * 7, "|" * 7, "=" * 7, ">" * 7
    text = f"intro\n{ours} HEAD\nmine\n{base} base\nold\n{mid}\nyours\n{theirs} origin/main\nend\n"
    found = gate.conflict_problems(text, "docs/safety.md")
    assert [p.split(": ", 1)[0] for p in found] == ["docs/safety.md:2", "docs/safety.md:4", "docs/safety.md:8"]
    # A bare marker line with nothing after it counts too.
    assert gate.conflict_problems(f"{ours}\nx\n{theirs}\n", "a.py") != []
    # Markdown headings, diff hunks in prose and arrows are not markers.
    clean = f"Title\n{mid}\n\n    {ours} indented in a code block\nx <<<<<<<< y\n{'>' * 8} eight\n-> and >> stay\n"
    assert gate.conflict_problems(clean, "README.md") == []


def test_the_repo_has_no_conflict_markers(gate):
    assert gate.conflicts() == []


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / "ci" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_release_fills_the_cask_version_and_sha256():
    fill = load_script("fill_cask").fill
    cask = 'cask "skydive" do\n  version "0.0.0"\n  sha256 "' + "0" * 64 + '"\nend\n'
    out = fill(cask, "1.2.3", "ab" * 32)
    assert '  version "1.2.3"' in out and '  sha256 "' + "ab" * 32 + '"' in out
    for bad in (("v1.2.3", "ab" * 32), ("1.2.3", "xyz"), ("1.2.3", "AB" * 32)):
        with pytest.raises(SystemExit):
            fill(cask, *bad)
    with pytest.raises(SystemExit):
        fill(cask.replace('  version "0.0.0"\n', ""), "1.2.3", "ab" * 32)


def test_the_real_cask_can_be_filled():
    cask = ROOT / "packaging" / "homebrew" / "skydive.rb"
    if not cask.is_file():
        pytest.skip("no cask in this tree (the public export has none)")
    out = load_script("fill_cask").fill(cask.read_text(), "1.2.3", "cd" * 32)
    assert 'version "1.2.3"' in out and "0" * 64 not in out


def test_windows_skip_list_names_only_tests_that_exist():
    """A stale entry would silently skip nothing; a typo would never skip. Both fail here."""
    conftest = ROOT / "engine" / "tests" / "conftest.py"
    spec = importlib.util.spec_from_file_location("tests_conftest", conftest)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    missing = []
    for node_id, reason in mod.WINDOWS_KNOWN_FAILURES.items():
        assert reason.strip(), node_id
        rel, name = node_id.split("::")
        tree = ast.parse((ROOT / rel).read_text())
        names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if name not in names:
            missing.append(node_id)
    assert missing == []


@pytest.mark.parametrize("key", ["  a:  # the only job\n", "  a :\n"])
def test_a_job_key_written_plainly_still_needs_a_timeout(gate, tmp_path, key):
    """YAML lets a job key carry a comment or a space before the colon. The gate
    must still see the job, or a missing timeout hides behind that spelling."""
    text = GOOD.replace("  a:\n", key).replace("    timeout-minutes: 5\n", "")
    problems = problems_of(gate, tmp_path, text)
    assert any("job a has no timeout-minutes" in p for p in problems), problems


# ------------------------------------------------------------ mypy gate (T4.5)
GATED = [
    "skydive.agent.*",
    "skydive.policy.*",
    "skydive.models.*",
    "skydive.gateway.*",
    "skydive.storage.*",
    "skydive.system.*",
    "skydive.voice.*",
    "skydive.pointer.*",
    "skydive.perception.*",
    "skydive.live.*",
    "skydive.control.*",
    "skydive.interfaces.*",
]


def test_the_gate_reads_the_strict_override(gate):
    assert gate.gated_modules() == GATED


@pytest.mark.parametrize(
    ("path", "gated"),
    [
        ("engine/skydive/gateway/hub.py", True),
        ("engine/skydive/gateway/__init__.py", True),
        ("engine/skydive/models/providers/gemini.py", True),
        ("engine/skydive/agent/runtime.py", True),
        ("engine/skydive/models/deciders/local.py", True),
        ("engine/skydive/modelsx/deciders.py", False),
        ("engine/skydive/interfaces/live_bench.py", True),
        ("engine/skydive/__main__.py", False),
        ("engine/skydive/live/agent.py", True),
        ("engine/skydive/control/grammar.py", True),
        ("engine/skydive/perception/elements.py", True),
        ("engine/skydive/gatewayx/hub.py", False),
    ],
)
def test_gated_paths(gate, path, gated):
    assert gate.is_gated(gate.module_of(path), GATED) is gated


def test_type_problems(gate):
    out = (
        "engine/skydive/gateway/hub.py:12: error: Missing return  [return]\n"
        "engine/skydive/gateway/hub.py:12: note: a note is not an error\n"
        "engine/skydive/__main__.py:3:5: error: Incompatible types  [assignment]\n"
        "Found 2 errors in 2 files (checked 120 source files)\n"
    )
    problems, elsewhere = gate.type_problems(out, 1, GATED)
    assert problems == ["engine/skydive/gateway/hub.py:12: error: Missing return  [return]"]
    assert elsewhere == 1
    assert gate.type_problems("Success: no issues found", 0, GATED) == ([], 0)
    crashed, _ = gate.type_problems("pyproject.toml: invalid config", 2, GATED)
    assert crashed and "did not run" in crashed[0]
    assert gate.type_problems("", 0, [])[0]  # no override: never a silent pass


MYPY = ROOT / ".tools" / "venv" / "bin" / "mypy"


@pytest.mark.skipif(not MYPY.exists(), reason="the pinned mypy is installed by make tools")
def test_an_unannotated_gated_function_fails_the_gate(gate, tmp_path):
    """The strict override and the gate together: mypy itself reports the
    missing annotation, and only the gated package's error fails."""
    (tmp_path / "pyproject.toml").write_text(
        '[tool.mypy]\nfiles = ["skydive"]\n\n[[tool.mypy.overrides]]\nmodule = ["skydive.gateway.*"]\n'
        "check_untyped_defs = true\ndisallow_untyped_defs = true\n",
        encoding="utf-8",
    )
    for pkg in ("skydive", "skydive/gateway", "skydive/other"):
        (tmp_path / pkg).mkdir()
        (tmp_path / pkg / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "skydive/gateway/x.py").write_text("def f(a):\n    return a\n", encoding="utf-8")
    (tmp_path / "skydive/other/y.py").write_text("def g(a):\n    return a\n", encoding="utf-8")
    run = subprocess.run(
        [str(MYPY), "--python-executable", sys.executable, "--no-incremental"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    patterns = gate.gated_modules(tmp_path / "pyproject.toml")
    problems, elsewhere = gate.type_problems(run.stdout + run.stderr, run.returncode, patterns)
    assert len(problems) == 1 and "skydive/gateway/x.py:1" in problems[0] and "no-untyped-def" in problems[0]
    assert elsewhere == 0  # skydive.other is not strict: its unannotated function is fine


def test_the_example_user_is_a_placeholder_path(gate):
    """Like the reserved example domains for email: test paths use the user
    name "example", which is not a real machine's home folder."""
    for ok in ("/Users/example/x", "/home/example/x", "C:\\Users\\example\\x", "c:\\Users\\example"):
        assert not gate.MACHINE_PATH.search(ok), ok
    who = "someone"  # built at run time, so this file holds no machine path itself
    for bad in (f"/Users/{who}/x", f"/home/{who}", f"C:\\Users\\{who}", f"c:/Users/{who}"):
        assert gate.MACHINE_PATH.search(bad), bad
