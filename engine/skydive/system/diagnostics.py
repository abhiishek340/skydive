"""A diagnostics bundle for bug reports (M10, T10.3; upstream #153).

`skydive doctor --bundle [PATH]` writes one zip with exactly these entries:

  versions.txt     SkyDive, Python and OS versions
  doctor.txt       the doctor report (no pings, so no requests leave the machine)
  permissions.txt  the permission checks
  brain.log        the last 200 lines of the app's brain log
  last-run.txt     the per-action timings of the newest run log

Every entry is scrubbed: keys and token shapes redacted, the argument of
every `type` line masked, and the quoted text of `say`, `note`, `done`,
`answer` and `open` lines masked too (model text can quote the screen). A
missing log or run becomes one "none recorded" line. Nothing is uploaded:
the user saves the file and decides where it goes.

The approach follows upstream PR #394 (the five entries, the extra payload
scrubber, canary tests); the code is SkyDive's.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import zipfile
from collections.abc import Iterable
from pathlib import Path

from skydive import __version__

ENTRIES = ("versions.txt", "doctor.txt", "permissions.txt", "brain.log", "last-run.txt")
LOG_LINES = 200
NONE = "none recorded\n"

# Quoted payloads of lines that can carry screen or user text.
_PAYLOAD = re.compile(r'(\b(?:say|note|done|answer|open)\s+(?:#\d+\s+)?)"(?:[^"\\\n]|\\.)*"?', re.IGNORECASE)


def scrubbed(text: str) -> str:
    """Redacted, typed text masked, and quoted say/note/done/answer/open text masked."""
    from skydive.system.telemetry import scrub  # here: telemetry imports the policy package

    return _PAYLOAD.sub(lambda m: m.group(1) + '"[text]"', str(scrub(text)))


def default_brain_log() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "SkyDive" / "brain.log"
    return Path.home() / ".skydive" / "brain.log"


def log_tail(path: Path, lines: int = LOG_LINES) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            tail = fh.readlines()[-lines:]
    except OSError:
        return NONE
    return "".join(tail) or NONE


def newest_run(runs_dir: Path) -> Path | None:
    """The newest run log, or None. Retention (here or in another brain) may
    remove a log between the listing and its stat: that one is skipped."""
    newest: tuple[float, str, Path] | None = None
    try:
        logs = [p for p in runs_dir.glob("*.jsonl") if p.is_file()]
    except OSError:
        return None
    for p in logs:
        try:
            key = (p.stat().st_mtime, p.name, p)
        except OSError:
            continue
        if newest is None or key > newest:
            newest = key
    return newest[2] if newest else None


def run_timings(path: Path | None) -> str:
    """The run log's `timing` records as a table: one row per action."""
    if path is None:
        return NONE
    rows = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return NONE
    for raw in lines:
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("type") != "timing":
            continue
        clocks = rec.get("clocks") if isinstance(rec.get("clocks"), dict) else {}
        total = clocks.get("total") if isinstance(clocks, dict) else None
        rows.append(f"turn {rec.get('turn', '?')}  {rec.get('command', '')}  total_ms={total}")
    if not rows:
        return NONE
    return f"run log: {path.name}\n" + "\n".join(rows) + "\n"


def versions() -> str:
    mac = platform.mac_ver()[0]
    os_line = f"macOS {mac}" if mac else f"{platform.system()} {platform.release()}"
    return f"skydive {__version__}\npython {platform.python_version()}\n{os_line}\nmachine {platform.machine()}\n"


def permissions(checks: Iterable[tuple[str, str, str]]) -> str:
    return "".join(f"{name}: {status} ({why})\n" for name, status, why in checks) or NONE


def build_bundle(
    path: Path,
    *,
    doctor_text: str,
    permission_checks: Iterable[tuple[str, str, str]],
    brain_log: Path,
    runs_dir: Path,
) -> list[str]:
    """Write the zip at `path`; returns its entry names (ENTRIES, in order)."""
    contents = {
        "versions.txt": versions(),
        "doctor.txt": doctor_text or NONE,
        "permissions.txt": permissions(permission_checks),
        "brain.log": log_tail(brain_log),
        "last-run.txt": run_timings(newest_run(runs_dir)),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name in ENTRIES:
            z.writestr(name, scrubbed(contents[name]))
    return list(ENTRIES)
