"""What the brain enforces for scheduled routine runs (M11, T11.3; upstream #140).

A client that schedules a saved routine (the app's schedule, a launchd job
running skydive-agent) sends it as an explicit routine run with
`scheduled: true`. Nobody is watching such a run, so the brain, not the
client, decides:

- the first scheduled run of each routine is a dry run, whatever mode the
  session is in: the user checks it in History before any scheduled run acts;
- a scheduled run is refused while the client reports the screen locked,
  or when no frame arrived for a while (the Mac may be asleep).

The count of scheduled runs per routine is kept in the data folder
(`scheduled-runs.json`, owner-only), so the first-run rule survives a
restart. A count is keyed by the routine's name plus a short hash of its
plan (`run_key`): a routine deleted and saved again under the same name with
another plan starts at 0, so its first scheduled run is a dry run again.
Names and hashes are kept, nothing else.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from pathlib import Path

from skydive.storage.routines import Routine

STALE_FRAME_S = 30.0  # no frame this long: the screen is not being shared, or the Mac sleeps


def run_key(name: str, routine: Routine | None) -> str:
    """The count's key: `name`, plus a 12-hex hash of the plan (request,
    target and steps) when the routine is known."""
    if not isinstance(routine, Routine):
        return name
    plan = json.dumps(routine.payload(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"{name}#{hashlib.sha256(plan.encode('utf-8')).hexdigest()[:12]}"


class ScheduledRuns:
    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir).expanduser() / "scheduled-runs.json"

    def counts(self) -> dict[str, int]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        # bool is an int in Python: a hand-edited `true` is not a count.
        return {k: v for k, v in data.items() if isinstance(k, str) and type(v) is int and v >= 0}

    def count(self, routine: str) -> int:
        return self.counts().get(routine, 0)

    def record(self, routine: str) -> int:
        """One more scheduled run of `routine`; returns how many ran before it."""
        counts = self.counts()
        before = counts.get(routine, 0)
        counts[routine] = before + 1
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # A temp file of its own (mkstemp: 0600), so two brains writing at
        # once never share one, and none is left behind when the write fails.
        fd, tmp = tempfile.mkstemp(prefix=".scheduled-runs.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(counts, fh, sort_keys=True)
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        return before


def refusal(state: dict, newest_frame_t: float | None, now: float) -> str:
    """Why a scheduled run may not start now, or ""."""
    if state.get("screen_locked") is True:
        return "the screen is locked"
    if newest_frame_t is None or now - newest_frame_t > STALE_FRAME_S:
        return "the screen is not shared, or the Mac is asleep"
    return ""
