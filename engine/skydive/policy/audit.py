"""Append-only, redacted audit log of the safety policy (M5, T5.8).

Every policy decision and every confirmation answer becomes one JSON line.
Each line carries the SHA-256 of the line before it (`prev`) and its own
(`hash`, over the line's canonical JSON without `hash`), so editing,
removing or reordering a line breaks the chain. A clean shutdown writes an
`end` record with the count; a log without one was cut short (or its brain
is still running, or stopped without closing it).

One file per brain run (data_dir/audit/<started>-<pid>-<random>.jsonl): two
brains never interleave one chain. Directory 0700, files 0600.

Retention (P-03): a new log may prune its folder by age (`keep_days`) and
total size (`keep_mb`). Only whole files of earlier runs go, oldest first,
never the new log itself or one written in the last day (another brain may
still be writing it): every file kept still verifies end to end. The new
log's `prune` record names what was removed, so a removal is on record too.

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
MAX_NAMED = 50  # removed files a prune record names (it always gives the count)
RECENT_S = 86400  # a log written this recently is kept: another brain may still be writing it


def digest(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _capped(value: Any) -> Any:
    if isinstance(value, str):
        return _encodable(value[:MAX_TEXT])
    if isinstance(value, (list, tuple)):
        return [_capped(v) for v in value]
    if isinstance(value, dict):
        return {_encodable(str(k)): _capped(v) for k, v in value.items()}
    return value


def _encodable(text: str) -> str:
    """`text` with what UTF-8 cannot encode (a lone surrogate from app text)
    written as a backslash escape, so the record hashes and writes."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


class AuditLog:
    """Thread-safe: one brain's sessions share it."""

    def __init__(
        self,
        directory: str | Path,
        *,
        name: str | None = None,
        keep_days: int = 0,
        keep_mb: int = 0,
        now: float | None = None,
    ):
        """`keep_days`, `keep_mb`: prune earlier runs' logs older than that
        many days, then the oldest until the folder fits that many MiB
        (0: no limit). `now` is for tests."""
        d = Path(directory)
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        stem = name or f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{secrets.token_hex(3)}"
        self.path = d / f"{stem}.jsonl"
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_APPEND | os.O_WRONLY, 0o600)
        # newline="\n": the same bytes on every system (Windows text mode wrote \r\n).
        self._fh: TextIO | None = os.fdopen(fd, "a", encoding="utf-8", newline="\n")
        self._lock = threading.Lock()
        self._prev = GENESIS
        self._seq = 0
        self.record("start", pid=os.getpid())
        if keep_days > 0 or keep_mb > 0:
            removed = prune(d, keep_days=keep_days, keep_mb=keep_mb, keep=self.path, now=now)
            if removed:
                self.record("prune", removed=len(removed), files=[f.name for f in removed[:MAX_NAMED]])

    def record(self, kind: str, **fields: Any) -> None:
        """Append one record. Never raises into the gate: an audit write that
        fails is reported on stderr and the decision stands."""
        with self._lock:
            if self._fh is None:
                return
            try:
                line, rec = self._line(kind, fields)
            except Exception as exc:
                # Fields that cannot be scrubbed or serialized: a record that
                # says so still goes on the chain, without them.
                line, rec = self._line(kind, {"unrecorded": f"fields could not be serialized ({type(exc).__name__})"})
            try:
                self._fh.write(line)
                self._fh.flush()
            except Exception as exc:
                import sys

                why = exc.strerror if isinstance(exc, OSError) else type(exc).__name__
                print(f"audit log write failed: {why}", file=sys.stderr, flush=True)
                return
            self._prev, self._seq = rec["hash"], self._seq + 1

    def _line(self, kind: str, fields: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        rec = {"seq": self._seq, "t": round(time.time(), 3), "kind": _encodable(kind), **_capped(scrub(fields))}
        rec["prev"] = self._prev
        rec["hash"] = digest(rec)
        return json.dumps(rec, ensure_ascii=True, separators=(",", ":")) + "\n", rec

    def close(self) -> None:
        if self._fh is None:
            return
        self.record("end", records=self._seq + 1)
        with self._lock:
            self._fh.close()
            self._fh = None


def prune(
    directory: str | Path,
    *,
    keep_days: int = 0,
    keep_mb: int = 0,
    keep: Path | None = None,
    now: float | None = None,
    suffix: str = ".jsonl",
    what: str = "audit log",
) -> list[Path]:
    """Remove whole `.jsonl` logs from `directory`: those last written more
    than `keep_days` ago, then the oldest until the folder's logs total at
    most `keep_mb` MiB (0 turns either limit off). `keep` (the running log)
    is never removed, nor one written in the last day (another brain running
    at the same time owns it), nor anything but a plain file: links and
    folders stay.
    `suffix` and `what` let another folder of whole files use the same rule
    (receipt pictures, storage/pictures.py): only names ending in `suffix`
    count, and `what` names them in an error.
    Returns what was removed, oldest first. Never raises: a file that cannot
    be removed is reported on stderr and counted as kept."""
    now = time.time() if now is None else now
    logs: list[tuple[float, str, int, Path]] = []
    total = 0
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []
    for entry in entries:
        try:
            if not entry.name.endswith(suffix) or not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        total += st.st_size
        path = Path(entry.path)
        if keep is not None and path.name == keep.name:
            continue
        logs.append((st.st_mtime, entry.name, st.st_size, path))
    logs.sort()
    cutoff = now - keep_days * 86400 if keep_days > 0 else None
    budget = keep_mb * 1024 * 1024 if keep_mb > 0 else None
    removed: list[Path] = []
    for mtime, _, size, path in logs:
        if mtime > now - RECENT_S:
            break  # this one and every later one may belong to a brain still running
        too_old = cutoff is not None and mtime < cutoff
        too_big = budget is not None and total > budget
        if not (too_old or too_big):
            break  # oldest first: nothing later is older, and the folder already fits
        try:
            path.unlink()
        except OSError as exc:
            import sys

            print(f"{what} prune failed for {path.name}: {exc.strerror}", file=sys.stderr, flush=True)
            continue
        total -= size
        removed.append(path)
    return removed


@dataclass
class Check:
    path: Path
    ok: bool
    records: int
    problem: str = ""


def _records(path: Path) -> Iterator[tuple[int, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        yield from enumerate(fh, 1)


def _written_forms(rec: dict[str, Any]) -> tuple[str, ...]:
    """The bytes AuditLog writes for `rec`: ASCII JSON, or UTF-8 JSON as
    logs before the ASCII change were written."""
    return tuple(json.dumps(rec, ensure_ascii=a, separators=(",", ":")) + "\n" for a in (True, False))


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
            if line.endswith("\r\n"):
                line = line[:-2] + "\n"  # written on Windows before lines were always \n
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
            if line not in _written_forms(rec):
                # The hash covers the parsed record, so a key given twice (a
                # reader sees the first value, the parser keeps the last) or
                # added spacing would otherwise pass: a line is exactly what
                # the log writes.
                return Check(p, False, count, f"line {n} was changed (not as the log writes it)")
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
