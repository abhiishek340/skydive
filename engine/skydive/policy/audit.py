"""Append-only, redacted audit log of the safety policy (M5, T5.8).

Every policy decision and every confirmation answer becomes one JSON line.
Each line carries the SHA-256 of the line before it (`prev`) and its own
(`hash`, over the line's canonical JSON without `hash`), so editing,
removing or reordering a line breaks the chain. A clean shutdown writes an
`end` record with the count; a log without one was cut short (or its brain
is still running, or stopped without closing it).

One file per brain run (data_dir/audit/<started>-<pid>-<random>.jsonl): two
brains never interleave one chain. Directory 0700, files 0600.

Redaction: every string goes through system.telemetry.scrub (keys and
token shapes redacted, `type` text masked). Reasons and evidence keep the
app's own names and dialog text, capped: they say why an action asked.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from skydive.system.telemetry import scrub

GENESIS = "0" * 64
MAX_TEXT = 300  # characters kept of a reason or evidence line


def digest(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _capped(value: Any) -> Any:
    if isinstance(value, str):
        return value[:MAX_TEXT]
    if isinstance(value, (list, tuple)):
        return [_capped(v) for v in value]
    if isinstance(value, dict):
        return {k: _capped(v) for k, v in value.items()}
    return value


class AuditLog:
    """Thread-safe: one brain's sessions share it."""

    def __init__(self, directory: str | Path, *, name: str | None = None):
        d = Path(directory)
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        stem = name or f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{secrets.token_hex(3)}"
        self.path = d / f"{stem}.jsonl"
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_APPEND | os.O_WRONLY, 0o600)
        self._fh: TextIO | None = os.fdopen(fd, "a", encoding="utf-8")
        self._lock = threading.Lock()
        self._prev = GENESIS
        self._seq = 0
        self.record("start", pid=os.getpid())

    def record(self, kind: str, **fields: Any) -> None:
        """Append one record. Never raises into the gate: an audit write that
        fails is reported on stderr and the decision stands."""
        with self._lock:
            if self._fh is None:
                return
            rec = {"seq": self._seq, "t": round(time.time(), 3), "kind": kind, **_capped(scrub(fields))}
            rec["prev"] = self._prev
            rec["hash"] = digest(rec)
            try:
                self._fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
                self._fh.flush()
            except OSError as exc:
                import sys

                print(f"audit log write failed: {exc.strerror}", file=sys.stderr, flush=True)
                return
            self._prev, self._seq = rec["hash"], self._seq + 1

    def close(self) -> None:
        if self._fh is None:
            return
        self.record("end", records=self._seq + 1)
        with self._lock:
            self._fh.close()
            self._fh = None


@dataclass
class Check:
    path: Path
    ok: bool
    records: int
    problem: str = ""


def _records(path: Path) -> Iterator[tuple[int, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        yield from enumerate(fh, 1)


def verify(path: str | Path, allow_open: bool = False) -> Check:
    """Check one log: every line parses, `seq` counts up from 0, each `prev`
    is the hash of the line before, each `hash` matches its line, and the
    last record is `end` with the right count (unless `allow_open`: a running
    brain's log has no end yet)."""
    p = Path(path)
    prev, count, last = GENESIS, 0, None
    try:
        for n, line in _records(p):
            if not line.endswith("\n"):
                return Check(p, False, count, f"line {n} is cut off")
            try:
                rec = json.loads(line)
            except ValueError:
                return Check(p, False, count, f"line {n} is not JSON")
            if not isinstance(rec, dict):
                return Check(p, False, count, f"line {n} is not a record")
            if rec.get("seq") != count:
                return Check(p, False, count, f"line {n} has seq {rec.get('seq')!r}, expected {count}")
            if rec.get("prev") != prev:
                return Check(p, False, count, f"line {n} does not follow the line before it (chain broken)")
            if rec.get("hash") != digest(rec):
                return Check(p, False, count, f"line {n} was changed (hash mismatch)")
            if count == 0 and rec.get("kind") != "start":
                return Check(p, False, count, "the log does not begin with its start record")
            prev, count, last = rec["hash"], count + 1, rec
    except OSError as exc:
        return Check(p, False, count, f"cannot read: {exc.strerror}")
    if last is None:
        return Check(p, False, 0, "empty log")
    if last.get("kind") == "end":
        if last.get("records") != count:
            return Check(p, False, count, f"end record counts {last.get('records')!r} records, found {count}")
        return Check(p, True, count)
    if allow_open:
        return Check(p, True, count, "open: no end record yet")
    return Check(p, False, count, "no end record: the log was cut short, or its brain is running or stopped abruptly")
