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
restart. Routine names are kept, nothing else.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

STALE_FRAME_S = 30.0  # no frame this long: the screen is not being shared, or the Mac sleeps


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
        return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, int) and v >= 0}

    def count(self, routine: str) -> int:
        return self.counts().get(routine, 0)

    def record(self, routine: str) -> int:
        """One more scheduled run of `routine`; returns how many ran before it."""
        counts = self.counts()
        before = counts.get(routine, 0)
        counts[routine] = before + 1
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(counts, fh, sort_keys=True)
        os.replace(tmp, self.path)
        return before


def refusal(state: dict, newest_frame_t: float | None, now: float) -> str:
    """Why a scheduled run may not start now, or ""."""
    if state.get("screen_locked") is True:
        return "the screen is locked"
    if newest_frame_t is None or now - newest_frame_t > STALE_FRAME_S:
        return "no recent screen frame (the Mac may be asleep or not sharing the screen)"
    return ""
