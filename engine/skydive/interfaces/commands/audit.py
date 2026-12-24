"""skydive audit verify: check the safety policy's audit logs (policy/audit.py)."""

from __future__ import annotations

import argparse
from pathlib import Path

from skydive.interfaces.commands.args import config_from_args
from skydive.policy.audit import verify
from skydive.system.config import AUDIT_FOLDER


def cmd_audit(args: argparse.Namespace) -> int:
    paths = [Path(p) for p in args.paths] if args.paths else None
    if paths is None:
        folder = Path(config_from_args(args).data_dir) / AUDIT_FOLDER
        paths = sorted(folder.glob("*.jsonl")) if folder.is_dir() else []
        if not paths:
            print(f"no audit logs in {folder}")
            return 0
    failed = 0
    for path in paths:
        check = verify(path, allow_open=args.allow_open)
        note = f" ({check.problem})" if check.ok and check.problem else ""
        if check.ok:
            print(f"ok    {path.name}: {check.records} records{note}")
        else:
            failed += 1
            print(f"FAIL  {path.name}: {check.problem} (after {check.records} good records)")
    print(f"{len(paths) - failed} of {len(paths)} logs verified")
    return 1 if failed else 0
