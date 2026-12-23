"""Retention for a folder of logs: whole files only, by age then by size.

Shared by the run logs (system/telemetry.py `prune_runs`). The audit log's
retention (policy/audit.py `prune`) follows the same rules.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Collection
from pathlib import Path

RECENT_S = 86400  # a log written this recently is kept: another brain may still be writing it


def prune_files(
    directory: str | Path,
    *,
    matches: Callable[[str], bool],
    keep_days: int = 0,
    keep_mb: int = 0,
    keep_names: Collection[str] = (),
    now: float | None = None,
    what: str = "log",
) -> list[Path]:
    """Remove whole files of `directory` whose name `matches`: those last
    written more than `keep_days` ago, then the oldest until those files
    total at most `keep_mb` MiB (0 turns either limit off). A file named in
    `keep_names` (a log still being written) is never removed but counts
    toward the size, nor one written in the last RECENT_S (another brain
    may own it), nor anything but a plain file: links and folders stay,
    and nothing outside `directory` is looked at.
    Returns what was removed, oldest first. Never raises: a file that cannot
    be removed is reported on stderr (as `what`) and counted as kept."""
    now = time.time() if now is None else now
    files: list[tuple[float, str, int, Path]] = []
    total = 0
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []
    for entry in entries:
        try:
            if not matches(entry.name) or not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        total += st.st_size
        if entry.name in keep_names:
            continue
        files.append((st.st_mtime, entry.name, st.st_size, Path(entry.path)))
    files.sort()
    cutoff = now - keep_days * 86400 if keep_days > 0 else None
    budget = keep_mb * 1024 * 1024 if keep_mb > 0 else None
    removed: list[Path] = []
    for mtime, _, size, path in files:
        if mtime > now - RECENT_S:
            break  # this one and every later one may belong to a brain still running
        too_old = cutoff is not None and mtime < cutoff
        too_big = budget is not None and total > budget
        if not (too_old or too_big):
            break  # oldest first: nothing later is older, and the folder already fits
        try:
            path.unlink()  # a link put in its place since is removed itself, never its target
        except OSError as exc:
            print(f"{what} prune failed for {path.name}: {exc.strerror}", file=sys.stderr, flush=True)
            continue
        total -= size
        removed.append(path)
    return removed
