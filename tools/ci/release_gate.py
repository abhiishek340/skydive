"""Gate a release on the tagged commit: it must be on main and have passed CI. Stdlib only.

    python3 tools/ci/release_gate.py <owner/repo> <commit-sha>

Run by release.yml before anything is built, with GH_TOKEN set. It asks the GitHub API (through
the gh CLI) two questions and fails with the reason when either answer is no:

- is the commit on main (main is the commit or a descendant of it)?
- did a run of the CI workflow (ci.yml) on exactly this commit succeed?

A tag on a commit that never passed CI, or on a branch that never reached main, builds nothing.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Any

SHA = re.compile(r"^[0-9a-f]{40}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
CI_WORKFLOW = "ci.yml"
CI_EVENTS = ("push", "workflow_dispatch")


def on_main_problem(compare: dict[str, Any]) -> str | None:
    """`compare/main...<sha>`: the commit is on main when main is it or ahead of it."""
    status = compare.get("status")
    if status in ("identical", "behind"):
        return None
    return f"the tagged commit is not on main (compare status: {status})"


def ci_problem(runs: dict[str, Any], sha: str) -> str | None:
    """`actions/workflows/ci.yml/runs?head_sha=<sha>`: one successful run on exactly this commit."""
    found = [r for r in runs.get("workflow_runs", []) if r.get("head_sha") == sha and r.get("event") in CI_EVENTS]
    if any(r.get("status") == "completed" and r.get("conclusion") == "success" for r in found):
        return None
    if not found:
        return "CI never ran on the tagged commit"
    seen = sorted({f"{r.get('status')}/{r.get('conclusion')}" for r in found})
    return f"CI did not pass on the tagged commit (runs: {', '.join(seen)})"


def gh_api(path: str) -> dict[str, Any]:
    out = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout
    data = json.loads(out)
    if not isinstance(data, dict):
        raise ValueError(f"unexpected answer from {path}")
    return data


def problems(repo: str, sha: str, api=gh_api) -> list[str]:
    if not REPO.match(repo):
        return [f"not a repository name: {repo!r}"]
    if not SHA.match(sha):
        return [f"not a full commit sha: {sha!r}"]
    found = []
    if p := on_main_problem(api(f"repos/{repo}/compare/main...{sha}")):
        found.append(p)
    if p := ci_problem(api(f"repos/{repo}/actions/workflows/{CI_WORKFLOW}/runs?head_sha={sha}&per_page=100"), sha):
        found.append(p)
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    found = problems(argv[1], argv[2])
    for p in found:
        print(f"::error::{p}")
    if not found:
        print(f"{argv[2]} is on main and passed CI")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
