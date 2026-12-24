"""The request queue on disk (P-30): requests waiting behind the running task
survive a brain restart, and come back paused (gateway/session.py).

One file per brain port in the data folder (`queue-<port>.json`), owner-only,
replaced atomically on every change. It holds only what a request needs to
run again: its words, its own mode, and for a scheduled routine run that it
was one and the routine's key. Never a push-to-talk pointer (a screen
position that means nothing after a restart) nor a task id (task ids are
numbered per session). The session never hands it a request holding typed
text or a secret.

A file that cannot be read at all (damaged, cut off, of another shape) loads
as no requests, but is first copied beside itself as `queue-<port>.json.bad`
(owner-only), as the app does with routines.json and history.json: the next
save replaces the file, and what it held must not be lost with it. One bad
request in a readable file is dropped on its own.

Only one live session owns the file at a time (`claim`): two sessions that
both restored it could run a request twice. A session refused while another
owns it (an app reconnecting before its old session's close is handled)
waits in line (`wait`). When the file is free (`offer`: the owner let go, or
a waiting session's own queue shrank) each waiting session in line order is
asked whether it takes it; one that cannot yet (every saved request must fit
beside its own) keeps its place, and the file is left as it was.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

VERSION = 1
MAX_SAVED = 5  # gateway/session.py MAX_QUEUED: no more than the queue holds
MAX_TEXT = 10000  # gateway/session.py MAX_REQUEST_CHARS
MAX_RUN_KEY = 512
MODES = frozenset({"dry-run", "background", "drive", "guide"})


@dataclass(frozen=True)
class SavedRequest:
    text: str
    mode: str | None  # its own mode, for that task only
    scheduled: bool = False  # a scheduled routine run (T11.3)
    run_key: str | None = None  # that run's routine (schedules.run_key)

    def row(self) -> dict:
        return {"text": self.text, "mode": self.mode, "scheduled": self.scheduled, "run_key": self.run_key}

    @classmethod
    def read(cls, row: object) -> SavedRequest | None:
        """One saved request, or None when it is not one the session could queue."""
        if not isinstance(row, dict):
            return None
        text, mode, scheduled, key = row.get("text"), row.get("mode"), row.get("scheduled", False), row.get("run_key")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            return None
        if mode is not None and mode not in MODES:
            return None
        if type(scheduled) is not bool:
            return None
        if key is not None and not (isinstance(key, str) and 0 < len(key) <= MAX_RUN_KEY):
            return None
        return cls(text, mode, scheduled, key)


class QueueStore:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        self.owner: str | None = None  # the live session the saved queue belongs to
        self.waiting: dict[str, Callable[[], bool]] = {}  # sessions in line, in order, and how to offer it

    @classmethod
    def for_port(cls, data_dir: str | Path, port: int) -> QueueStore:
        """The brain on `port`: another brain (a test brain on its own port)
        never reads or replaces this one's queue."""
        return cls(Path(data_dir).expanduser() / f"queue-{port}.json")

    # ------------------------------------------------------------ ownership
    def claim(self, session: str) -> bool:
        """`session` takes the saved queue, unless another live session has it."""
        if self.owner not in (None, session):
            return False
        self.waiting.pop(session, None)
        self.owner = session
        return True

    def wait(self, session: str, when_free: Callable[[], bool]) -> None:
        """`session` waits in line for the saved queue, keeping its place when
        it already waits. `when_free` is called when the file is free, and
        tells whether the session took it (claim)."""
        self.waiting.setdefault(session, when_free)

    def release(self, session: str) -> None:
        """`session` is closing (or no longer keeps a queue): it leaves the
        line, and when it owned the saved queue, the file keeps the queue as
        last saved and the waiting sessions are offered it."""
        self.waiting.pop(session, None)
        if self.owner != session:
            return
        self.owner = None
        self.offer()

    def offer(self) -> None:
        """The saved queue is free: each waiting session, in line order, until
        one takes it. One that does not keeps its place."""
        for session, when_free in list(self.waiting.items()):
            if self.owner is not None:
                return
            if self.waiting.get(session) is when_free and when_free():
                return

    def owns(self, session: str) -> bool:
        return self.owner == session

    # ----------------------------------------------------------------- file
    def load(self) -> list[SavedRequest]:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return []
        except OSError:
            return []  # unreadable now (permissions, a folder in its place): not damage, left alone
        try:
            data = json.loads(raw.decode("utf-8"))
            if (
                not isinstance(data, dict)
                or data.get("version") != VERSION
                or not isinstance(data.get("requests"), list)
            ):
                raise ValueError("not a saved queue")
        except (ValueError, RecursionError):
            self._keep_aside(raw)
            return []
        kept = [r for r in map(SavedRequest.read, data["requests"]) if r is not None]
        return kept[:MAX_SAVED]

    def save(self, requests: Iterable[SavedRequest]) -> None:
        """Replace the file atomically; no file when nothing waits."""
        rows = [r.row() for r in requests]
        if not rows:
            with contextlib.suppress(FileNotFoundError):
                self.path.unlink()
            return
        self._write(self.path, json.dumps({"version": VERSION, "requests": rows}, sort_keys=True).encode("utf-8"))

    def _keep_aside(self, raw: bytes) -> None:
        with contextlib.suppress(OSError):
            self._write(self.path.with_name(self.path.name + ".bad"), raw)

    def _write(self, path: Path, data: bytes) -> None:
        # Private like the brain's other stores, which share this folder.
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # A temp file of its own (mkstemp: 0600), and none left behind when the write fails.
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
