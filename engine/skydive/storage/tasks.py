"""Task store (SQLite): active / queued / done tasks, notes and history."""

from __future__ import annotations

import builtins
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active','queued','done')),
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER,
  text TEXT NOT NULL,
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER,
  session TEXT,
  kind TEXT NOT NULL,
  text TEXT NOT NULL,
  created REAL NOT NULL
);
"""


@dataclass
class Task:
    id: int
    title: str
    status: str


# The history log is written, never read back by the brain: it keeps the
# newest HISTORY_KEEP lines, so a session that runs for days (one line per
# task added, activated, done or forgotten) does not grow without end. Trimmed
# every HISTORY_TRIM lines, not on each one.
HISTORY_KEEP = 2000
HISTORY_TRIM = 200

# The columns this code reads and writes, per table.
COLUMNS = {
    "tasks": {"id", "title", "status", "created", "updated"},
    "notes": {"id", "task_id", "text", "created"},
    "history": {"id", "task_id", "session", "kind", "text", "created"},
}


def _open(path: str) -> sqlite3.Connection:
    """Open the store and check it: sqlite's own check, then every table this
    code uses has its columns. sqlite3.DatabaseError when it is damaged or
    of another shape (OperationalError, such as a locked or read-only
    database, is not that: it is raised as it is)."""
    # IMMEDIATE: a write takes its lock before it starts, so two writers wait
    # their turn (up to 30 s) instead of failing on a lock upgrade ("database is locked").
    db = sqlite3.connect(path, timeout=30, isolation_level="IMMEDIATE")
    try:
        db.executescript(SCHEMA)
        if path != ":memory:":
            row = db.execute("PRAGMA quick_check").fetchone()
            if not row or row[0] != "ok":
                raise sqlite3.DatabaseError(f"damaged: {row[0] if row else 'no answer'}")
        for table, cols in COLUMNS.items():
            have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}  # a fixed table name, never a value
            if not cols <= have:
                raise sqlite3.DatabaseError(f"table {table} lacks {sorted(cols - have)}")
    except BaseException:
        db.close()
        raise
    return db


def _is_damage(exc: sqlite3.DatabaseError) -> bool:
    return not isinstance(exc, sqlite3.OperationalError)


class TaskStore:
    def __init__(self, path: str | Path = ":memory:", session: str = ""):
        if str(path) != ":memory:":
            # Private like the brain's control socket, which shares this folder.
            Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            self.db = _open(str(path))
        except sqlite3.DatabaseError as exc:
            if str(path) == ":memory:" or not _is_damage(exc):
                raise
            # A damaged store, or one of another shape, would fail every run:
            # keep it beside the new one (the user may want it) and start afresh.
            stamp = time.strftime("%Y%m%d-%H%M%S")
            for suffix in ("", "-wal", "-shm", "-journal"):
                old = Path(f"{path}{suffix}")
                if old.exists():
                    old.replace(f"{path}.bad-{stamp}{suffix}")
            print(f"task store {Path(path).name} could not be read ({exc}); kept it as .bad-{stamp}", file=sys.stderr)
            self.db = _open(str(path))
        self.session = session
        # Requests the user queued behind the running task (T11.1): listed to
        # the planner as waiting, so it never starts them early.
        self.waiting: set[int] = set()

    def close(self) -> None:
        self.db.close()

    def _row(self, r: tuple[int, str, str]) -> Task:
        return Task(r[0], r[1], r[2])

    def add(self, title: str, activate: bool = False, queued: bool = False) -> Task:
        """A new task: active when `activate` or when none is, else queued.
        `queued`: queued even when no task is active (a restored request)."""
        now = time.time()
        status = "queued"
        if not queued and (activate or self.active() is None):
            self._deactivate()
            status = "active"
        cur = self.db.execute(
            "INSERT INTO tasks (title, status, created, updated) VALUES (?,?,?,?)", (title, status, now, now)
        )
        self.db.commit()
        task_id = cur.lastrowid
        if task_id is None:  # sqlite sets it after every INSERT
            raise sqlite3.DatabaseError("no row id after adding a task")
        self.log("task_add", title, task_id)
        return Task(task_id, title, status)

    def _deactivate(self) -> None:
        self.db.execute("UPDATE tasks SET status='queued', updated=? WHERE status='active'", (time.time(),))

    def activate(self, task_id: int) -> Task | None:
        if self.get(task_id) is None:
            return None
        self._deactivate()
        self.db.execute("UPDATE tasks SET status='active', updated=? WHERE id=?", (time.time(), task_id))
        self.db.commit()
        self.log("task_activate", "", task_id)
        return self.get(task_id)

    def done(self, task_id: int) -> Task | None:
        if self.get(task_id) is None:
            return None
        self.db.execute("UPDATE tasks SET status='done', updated=? WHERE id=?", (time.time(), task_id))
        self.db.commit()
        self.log("task_done", "", task_id)
        return self.get(task_id)

    def forget(self, task_ids: list[int]) -> None:
        """Delete these tasks and their notes (the history log keeps its lines)."""
        marks = ",".join("?" * len(task_ids))
        if not marks:
            return
        self.db.execute(f"DELETE FROM notes WHERE task_id IN ({marks})", task_ids)  # placeholders only, never values
        self.db.execute(f"DELETE FROM tasks WHERE id IN ({marks})", task_ids)
        self.db.commit()
        self.log("task_forget", ",".join(map(str, task_ids)))

    def get(self, task_id: int) -> Task | None:
        r = self.db.execute("SELECT id, title, status FROM tasks WHERE id=?", (task_id,)).fetchone()
        return self._row(r) if r else None

    def active(self) -> Task | None:
        r = self.db.execute(
            "SELECT id, title, status FROM tasks WHERE status='active' ORDER BY updated DESC"
        ).fetchone()
        return self._row(r) if r else None

    def list(self, status: str | None = None) -> list[Task]:
        if status:
            rows = self.db.execute("SELECT id, title, status FROM tasks WHERE status=? ORDER BY id", (status,))
        else:
            rows = self.db.execute("SELECT id, title, status FROM tasks ORDER BY id")
        return [self._row(r) for r in rows]

    def note(self, text: str, task_id: int | None = None) -> None:
        if task_id is None:
            a = self.active()
            task_id = a.id if a else None
        self.note_for(task_id, text)

    def note_for(self, task_id: int | None, text: str) -> None:
        """Save to the chosen task. An unassigned note stays unassigned."""
        self.db.execute("INSERT INTO notes (task_id, text, created) VALUES (?,?,?)", (task_id, text, time.time()))
        self.db.commit()

    def notes(self, task_id: int | None = None, limit: int = 10) -> builtins.list[str]:
        if task_id is None:
            rows = self.db.execute("SELECT text FROM notes ORDER BY id DESC LIMIT ?", (limit,))
        else:
            rows = self.db.execute("SELECT text FROM notes WHERE task_id=? ORDER BY id DESC LIMIT ?", (task_id, limit))
        return [r[0] for r in rows][::-1]

    def log(self, kind: str, text: str, task_id: int | None = None) -> None:
        cur = self.db.execute(
            "INSERT INTO history (task_id, session, kind, text, created) VALUES (?,?,?,?,?)",
            (task_id, self.session, kind, text, time.time()),
        )
        row = cur.lastrowid
        if row is not None and row % HISTORY_TRIM == 0:
            self.db.execute("DELETE FROM history WHERE id <= ?", (row - HISTORY_KEEP,))
        self.db.commit()

    def summary(self) -> str:
        lines = []
        for t in self.list():
            if t.id in self.waiting:
                lines.append(f"#{t.id} [waiting: runs after this task; do not start it] {t.title}")
            elif t.status != "done":
                lines.append(f"#{t.id} [{t.status}] {t.title}")
        return "\n".join(lines) if lines else "none"
