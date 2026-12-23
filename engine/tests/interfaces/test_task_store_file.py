"""tasks.sqlite as a file: damaged, cut off, an older or foreign schema, two
processes writing at once. A task store that cannot be read is moved aside
(kept for the user) and a new one started, never a traceback on every run."""

import sqlite3
import threading
from contextlib import closing

from skydive.storage.tasks import TaskStore


def test_a_round_trip(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", session="a")) as s:
        t = s.add("first", activate=True)
        s.note("a note")
        s.done(t.id)
    with closing(TaskStore(tmp_path / "tasks.sqlite", session="b")) as s:
        assert [(x.title, x.status) for x in s.list()] == [("first", "done")]
        assert s.notes(t.id) == ["a note"]


def kept_aside(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("tasks.sqlite.bad"))


def test_a_file_that_is_not_a_database_is_moved_aside(tmp_path):
    path = tmp_path / "tasks.sqlite"
    path.write_bytes(b"this is not sqlite at all\x00\xff" * 100)
    with closing(TaskStore(path)) as s:  # never raises
        assert s.add("works again").id == 1
    assert len(kept_aside(tmp_path)) == 1


def test_a_cut_off_database_is_moved_aside(tmp_path):
    path = tmp_path / "tasks.sqlite"
    with closing(TaskStore(path)) as s:
        for i in range(300):
            s.add(f"task {i}" * 20)
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 3])
    with closing(TaskStore(path)) as s:
        s.add("after")
        s.note("n")
        assert s.list()[-1].title == "after"


def test_a_tasks_table_of_another_shape_is_moved_aside(tmp_path):
    path = tmp_path / "tasks.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, name TEXT)")
        db.execute("INSERT INTO tasks (name) VALUES ('old')")
        db.commit()
    with closing(TaskStore(path)) as s:
        t = s.add("new")
        assert s.get(t.id).title == "new"
    assert len(kept_aside(tmp_path)) == 1


def test_an_empty_file_is_a_new_store(tmp_path):
    path = tmp_path / "tasks.sqlite"
    path.write_bytes(b"")
    with closing(TaskStore(path)) as s:
        assert s.add("x").id == 1
    assert kept_aside(tmp_path) == []


def test_two_processes_writing_at_once(tmp_path):
    path = tmp_path / "tasks.sqlite"
    TaskStore(path).close()
    errors = []

    def worker(i):
        try:
            with closing(TaskStore(path, session=str(i))) as s:
                for n in range(50):
                    t = s.add(f"{i}-{n}")
                    s.note_for(t.id, "n")
                    s.done(t.id)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    with closing(TaskStore(path)) as s:
        assert len(s.list()) == 200
