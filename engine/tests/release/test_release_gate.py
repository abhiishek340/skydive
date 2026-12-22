"""tools/ci/release_gate.py: a release builds only from a commit that is on main and passed CI,
and release.yml runs the gate before every build job."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("release_gate", ROOT / "tools" / "ci" / "release_gate.py")
gate = importlib.util.module_from_spec(spec)
sys.modules["release_gate"] = gate
spec.loader.exec_module(gate)

SHA = "a" * 40
OTHER = "b" * 40


def run(conclusion="success", status="completed", sha=SHA, event="push"):
    return {"head_sha": sha, "event": event, "status": status, "conclusion": conclusion}


def fake_api(compare_status="behind", runs=()):
    calls = []

    def api(path):
        calls.append(path)
        if "/compare/" in path:
            return {"status": compare_status}
        return {"workflow_runs": list(runs)}

    return api, calls


@pytest.mark.parametrize("status", ["identical", "behind"])
def test_a_commit_on_main_that_passed_ci_is_released(status):
    api, calls = fake_api(status, [run("failure"), run()])
    assert gate.problems("owner/repo", SHA, api) == []
    assert calls == [
        f"repos/owner/repo/compare/main...{SHA}",
        f"repos/owner/repo/actions/workflows/ci.yml/runs?head_sha={SHA}&per_page=100",
    ]


def test_a_dispatched_ci_run_counts():
    api, _ = fake_api(runs=[run(event="workflow_dispatch")])
    assert gate.problems("owner/repo", SHA, api) == []


@pytest.mark.parametrize("status", ["ahead", "diverged"])
def test_a_commit_off_main_is_refused(status):
    api, _ = fake_api(status, [run()])
    assert gate.problems("owner/repo", SHA, api) == [f"the tagged commit is not on main (compare status: {status})"]


@pytest.mark.parametrize(
    "runs, reason",
    [
        ([], "CI never ran on the tagged commit"),
        ([run(sha=OTHER)], "CI never ran on the tagged commit"),  # another commit's run never counts
        ([run(event="pull_request")], "CI never ran on the tagged commit"),
        (
            [run("failure"), run("cancelled")],
            "CI did not pass on the tagged commit (runs: completed/cancelled, completed/failure)",
        ),
        ([run(None, "in_progress")], "CI did not pass on the tagged commit (runs: in_progress/None)"),
    ],
)
def test_no_successful_ci_run_is_refused(runs, reason):
    api, _ = fake_api(runs=runs)
    assert gate.problems("owner/repo", SHA, api) == [reason]


def test_bad_arguments_never_reach_the_api():
    api, calls = fake_api()
    assert gate.problems("owner/repo", "abc", api) == ["not a full commit sha: 'abc'"]
    assert gate.problems("owner/repo/../x", SHA, api)[0].startswith("not a repository name")
    assert calls == []
    assert gate.main(["release_gate.py"]) == 2


def test_release_yml_runs_the_gate_before_every_build():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert 'python3 tools/ci/release_gate.py "$GITHUB_REPOSITORY" "$GITHUB_SHA"' in text
    for job in ("dmg", "appimage", "msi"):
        head = text.split(f"\n  {job}:\n", 1)[1].split("\n    steps:", 1)[0]
        assert "needs: [gate]" in head, job
