"""skydive replay: print a recorded run with its timing table."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, TextIO

from skydive.policy.redaction import redact


def cmd_replay(args: argparse.Namespace) -> int:
    from skydive.agent import timing_table
    from skydive.system.clock import ActionTiming
    from skydive.system.telemetry import RunRecordError, iter_run

    def emit(text: str, *, file: TextIO = sys.stdout) -> None:
        # Redirected Windows streams may use a code page that can't represent the log.
        try:
            print(text, file=file)
        except UnicodeEncodeError:
            safe = text.encode(file.encoding, errors="backslashreplace").decode(file.encoding)
            print(safe, file=file)

    if args.run is None:
        # The runs folder logs are written to (data_dir/runs unless runs_dir
        # says otherwise), not ./runs in whatever folder this was typed.
        from skydive.system.config import load_config

        path = load_config().runs_path
        if not path.is_dir():
            emit(f"no runs in {path}")
            return 1
    else:
        path = Path(args.run)
    if path.is_dir():
        # Retention (run_log_keep_days, run_log_keep_mb) may remove a log
        # between the listing and its stat: that one is skipped.
        latest: Path | None = None
        newest: tuple[int, str] | None = None
        for entry in path.glob("*.jsonl"):
            try:
                if not entry.is_file():
                    continue
                key = (entry.stat().st_mtime_ns, entry.name)
            except OSError:
                continue
            if newest is None or key > newest:
                newest, latest = key, entry
        if latest is None:
            emit(f"no runs in {path}")
            return 1
        path = latest
    events = []
    incomplete = False
    try:
        for event in iter_run(path):
            events.append(event)
    except RunRecordError as exc:
        if not exc.unterminated or not events:
            emit(f"cannot replay {path}: {redact(str(exc))}", file=sys.stderr)
            return 1
        incomplete = True
        emit(
            f"warning: {path}: {exc} at the end of the log; showing complete records only",
            file=sys.stderr,
        )
    except OSError as exc:
        emit(f"cannot replay {path}: {exc.strerror}", file=sys.stderr)
        return 1
    timings = []
    emit(f"replay {path}")
    for ev in events:
        kind = ev["type"]
        if kind == "session":
            emit(f"session: provider={ev.get('provider')} decider={ev.get('decider')} live={ev.get('live')}")
        elif kind == "turn":
            emit(f"[{ev['t']:7.3f}] turn {ev['turn']} frame #{ev['frame_seq']}")
        elif kind == "turn_done":
            for line in (ev.get("text") or "").splitlines():
                if line.strip():
                    emit(f"           | {line}")
        elif kind == "timing":
            fields: dict[str, Any] = {k: ev.get(k) for k in ActionTiming.__dataclass_fields__}
            timings.append(ActionTiming(**fields))
        elif kind == "run_done":
            emit(f"[{ev['t']:7.3f}] {ev['status']}: {ev.get('summary', '')}")
    if timings:
        emit("\n" + timing_table(timings))
    return 1 if incomplete else 0
