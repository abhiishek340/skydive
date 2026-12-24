"""The request queue survives a brain restart (P-30): requests waiting behind
the running task are kept in the brain's data folder and come back paused,
so nothing runs on its own after a restart. Only what a request needs is
kept (its words, its mode, a scheduled run's routine), never a request that
holds typed text or a secret, and a damaged file is kept aside as .bad."""

import asyncio
import json
import os
import stat
import sys

import pytest
from test_session_turn_fixes import Scripted, fake_brain, settle

from skydive.gateway.hub import Hub
from skydive.gateway.schedules import run_key
from skydive.gateway.session import MAX_QUEUED, QUEUE_RESTORE, Session
from skydive.storage.queue import QueueStore, SavedRequest
from skydive.storage.routines import Routine
from skydive.system.config import Config

POSIX = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


def new_session(tmp_path, store, events):
    cfg = Config(provider="fake:demo", data_dir=str(tmp_path / "data"))
    s = Session(cfg, None, queue_store=store)

    async def emit(kind, **data):
        events.append((kind, data))

    s.emit = emit
    s.brain = fake_brain
    script = Scripted(s)
    s._run_plan = script.run_plan
    return s, script


async def connect(s, capabilities=(QUEUE_RESTORE,)):
    await s.create({"mode": "dry-run", "capabilities": list(capabilities)})
    await settle()


def saved(store):
    return json.loads(store.path.read_text(encoding="utf-8"))


def task_views(events):
    """The newest task.updated per title."""
    out = {}
    for kind, data in events:
        if kind == "task.updated":
            out[data["title"]] = data
    return out


# ------------------------------------------------------------------ the store
def test_the_store_keeps_only_what_a_request_needs(tmp_path):
    store = QueueStore(tmp_path / "queue-1.json")
    store.save([SavedRequest("reply to Anna", None), SavedRequest("run weekly report", "dry-run", True, "abc")])
    assert saved(store) == {
        "version": 1,
        "requests": [
            {"text": "reply to Anna", "mode": None, "scheduled": False, "run_key": None},
            {"text": "run weekly report", "mode": "dry-run", "scheduled": True, "run_key": "abc"},
        ],
    }
    assert store.load() == [
        SavedRequest("reply to Anna", None),
        SavedRequest("run weekly report", "dry-run", True, "abc"),
    ]
    assert [p.name for p in tmp_path.iterdir()] == ["queue-1.json"]  # no temp file left behind


@POSIX
def test_the_store_is_owner_only(tmp_path):
    store = QueueStore(tmp_path / "new" / "queue-1.json")
    store.save([SavedRequest("reply to Anna", None)])
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(store.path.parent).st_mode) == 0o700


def test_an_empty_queue_leaves_no_file(tmp_path):
    store = QueueStore(tmp_path / "queue-1.json")
    store.save([SavedRequest("reply to Anna", None)])
    store.save([])
    assert not store.path.exists() and store.load() == []
    store.save([])  # nothing to remove: fine


@pytest.mark.parametrize(
    "raw", [b"{not json", b"[1, 2]", b'{"version": 2, "requests": []}', b'{"version": 1}', b"\xff\xfe"]
)
def test_a_damaged_file_is_kept_aside_as_bad(tmp_path, raw):
    store = QueueStore(tmp_path / "queue-1.json")
    store.path.write_bytes(raw)
    assert store.load() == []
    bad = tmp_path / "queue-1.json.bad"
    assert bad.read_bytes() == raw
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(bad).st_mode) == 0o600
    store.save([SavedRequest("reply to Anna", None)])  # the next save replaces it; the copy stays
    assert bad.read_bytes() == raw and store.load() == [SavedRequest("reply to Anna", None)]


def test_one_bad_request_is_dropped_on_its_own(tmp_path):
    store = QueueStore(tmp_path / "queue-1.json")
    good = {"text": "reply to Anna", "mode": None, "scheduled": False, "run_key": None}
    rows = [
        good,
        {**good, "text": ""},
        {**good, "text": "   "},
        {**good, "text": 7},
        {**good, "text": "x" * 10001},
        {**good, "mode": "warp"},
        {**good, "scheduled": "yes"},
        {**good, "run_key": 3},
        "file the receipts",
        {**good, "text": "file the receipts", "mode": "background"},
    ]
    store.path.write_text(json.dumps({"version": 1, "requests": rows}), encoding="utf-8")
    assert store.load() == [SavedRequest("reply to Anna", None), SavedRequest("file the receipts", "background")]
    assert not (tmp_path / "queue-1.json.bad").exists()


def test_no_more_than_the_queue_holds_is_restored(tmp_path):
    store = QueueStore(tmp_path / "queue-1.json")
    store.save([SavedRequest(f"later {i}", None) for i in range(MAX_QUEUED + 3)])
    assert [r.text for r in store.load()] == [f"later {i}" for i in range(MAX_QUEUED)]


def test_an_unreadable_file_is_left_alone(tmp_path):
    store = QueueStore(tmp_path / "queue-1.json")
    store.path.mkdir()  # reading fails with an OSError: not damage, nothing to keep aside
    assert store.load() == []
    assert not (tmp_path / "queue-1.json.bad").exists()


def test_the_queue_file_is_per_port_in_the_data_folder(tmp_path):
    assert QueueStore.for_port(tmp_path, 8765).path == tmp_path / "queue-8765.json"


# ------------------------------------------------------- the session's queue
def test_a_waiting_request_survives_a_restart_paused(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        events: list = []
        a, script_a = new_session(tmp_path, store, events)
        await connect(a)
        await a.start("running", user=True)
        await settle()
        await a.start("reply to Anna", user=True, pointer={"x": 10.0, "y": 20.0})
        rows = saved(store)["requests"]
        assert rows == [{"text": "reply to Anna", "mode": None, "scheduled": False, "run_key": None}]
        await a.close()  # the brain or the app went away: the queue stays on disk
        assert saved(store)["requests"] == rows

        events.clear()
        b, script_b = new_session(tmp_path, store, events)
        await connect(b)
        await settle(60)
        assert script_b.started == []  # nothing runs on its own after a restart
        view = task_views(events)["reply to Anna"]
        assert view["state"] == "queued" and view["paused"] is True and view["origin"] == "user"
        assert [q.text for q in b.queue] == ["reply to Anna"] and b.queue[0].pointer is None
        assert "[waiting" in b.tasks.summary()
        # The user resumes it from the list.
        await b._on_task({"task_id": view["task_id"]}, "task.activate")
        await settle()
        assert script_b.started == ["reply to Anna"]
        assert not store.path.exists()  # started: no longer waiting
        script_b.finish("reply to Anna")
        await settle()
        await b.close()

    asyncio.run(go())


def test_a_restored_request_keeps_its_own_mode(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", "guide")])
        events: list = []
        s, script = new_session(tmp_path, store, events)
        s.modes = {"dry-run", "guide"}
        await connect(s)
        s.modes = {"dry-run", "guide"}
        await s._on_task({"task_id": s.queue[0].task_id}, "task.activate")
        await settle()
        assert script.started == ["reply to Anna"] and script.modes == ["guide"]
        assert s.session_mode == "dry-run"
        script.finish("reply to Anna")
        await settle()
        await s.close()

    asyncio.run(go())


def test_a_new_request_while_paused_runs_but_the_restored_ones_wait(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None)])
        events: list = []
        s, script = new_session(tmp_path, store, events)
        await connect(s)
        await s.start("book a table", user=True)
        await settle()
        assert script.started == ["book a table"]
        script.finish("book a table")
        await settle(60)
        assert script.started == ["book a table"]  # the restored request still waits for the user
        assert task_views(events)["reply to Anna"]["paused"] is True
        await s.close()

    asyncio.run(go())


def test_a_stop_clears_the_saved_queue(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        events: list = []
        s, _script = new_session(tmp_path, store, events)
        await connect(s)
        await s.start("running", user=True)
        await settle()
        await s.start("reply to Anna", user=True)
        assert store.path.exists()
        await s.stop()
        await settle()
        assert not store.path.exists()
        await s.close()

    asyncio.run(go())


def test_dismissing_and_reordering_are_saved(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        events: list = []
        s, script = new_session(tmp_path, store, events)
        await connect(s)
        await s.start("running", user=True)
        await settle()
        a = await s.start("a", user=True)
        await s.start("b", user=True)
        c = await s.start("c", user=True)
        await s._on_task({"task_id": c["task_id"]}, "task.activate")  # first in line
        await s._on_task({"task_id": a["task_id"]}, "task.dismiss")
        assert [r["text"] for r in saved(store)["requests"]] == ["c", "b"]
        script.finish("running")
        await settle()
        assert [r["text"] for r in saved(store)["requests"]] == ["b"]
        await s.stop()
        await s.close()

    asyncio.run(go())


@pytest.mark.parametrize(
    "text",
    [
        "type hunter2 in the password field",
        "log in with key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789",
        "open https://bob:secret@example.com",
    ],
)
def test_a_request_with_typed_text_or_a_secret_is_never_written(tmp_path, text):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        events: list = []
        s, _script = new_session(tmp_path, store, events)
        await connect(s)
        await s.start("running", user=True)
        await settle()
        await s.start("reply to Anna", user=True)
        await s.start(text, user=True)
        assert [q.text for q in s.queue] == ["reply to Anna", text]  # it still waits in this session
        body = store.path.read_text(encoding="utf-8")
        assert [r["text"] for r in json.loads(body)["requests"]] == ["reply to Anna"]
        assert "hunter2" not in body and "sk-ant" not in body and "secret" not in body
        await s.stop()
        await s.close()

    asyncio.run(go())


def test_a_scheduled_run_keeps_its_origin_and_is_checked_again_when_resumed(tmp_path):
    async def go():
        routine = Routine.read({"request": "send the weekly report", "target": "Mail", "steps": [{"action": "plan"}]})
        key = run_key("run weekly report", routine)
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("run weekly report", None, True, key)])
        events: list = []
        s, script = new_session(tmp_path, store, events)
        await connect(s)
        assert s.queue[0].scheduled and s.queue[0].run_key == key
        s.routines = {}  # deleted while the brain was down
        await s._on_task({"task_id": s.queue[0].task_id}, "task.activate")
        await settle()
        assert script.started == []
        view = task_views(events)["run weekly report"]
        assert view["state"] == "stopped" and "deleted" in view["notes"][-1]
        assert not store.path.exists()
        await s.close()

    asyncio.run(go())


def test_a_client_without_the_capability_neither_reads_nor_writes_the_queue(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None)])
        before = store.path.read_bytes()
        events: list = []
        s, _script = new_session(tmp_path, store, events)
        await connect(s, capabilities=())
        assert not s.queue
        await s.start("running", user=True)
        await settle()
        await s.start("file the receipts", user=True)
        await s.stop()
        await s.close()
        assert store.path.read_bytes() == before

    asyncio.run(go())


def test_only_one_live_session_holds_the_saved_queue(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None)])
        events: list = []
        a, _ = new_session(tmp_path, store, events)
        b, _ = new_session(tmp_path, store, events)
        await connect(a)
        await connect(b)
        assert [q.text for q in a.queue] == ["reply to Anna"] and not b.queue  # never run twice
        await b.start("running", user=True)
        await settle()
        await b.start("file the receipts", user=True)
        assert [r["text"] for r in saved(store)["requests"]] == ["reply to Anna"]  # b does not overwrite it
        await b.stop()
        await b.close()
        await a.close()
        c, _ = new_session(tmp_path, store, events)
        await connect(c)
        assert [q.text for q in c.queue] == ["reply to Anna"]
        await c.close()

    asyncio.run(go())


def test_a_restored_request_that_cannot_start_is_not_left_waiting(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", "background")])  # this client cannot run Background
        events: list = []
        s, script = new_session(tmp_path, store, events)
        await connect(s)
        task_id = s.queue[0].task_id
        with pytest.raises(ValueError):
            await s._on_task({"task_id": task_id}, "task.activate")
        await settle()
        assert script.started == [] and not s.queue and task_id not in s.tasks.waiting
        view = task_views(events)["reply to Anna"]
        assert view["state"] == "stopped" and view["notes"][-1].startswith("Not started")
        assert "reply to Anna" not in s.tasks.summary()  # the planner no longer sees it as queued
        assert not store.path.exists()
        await s.close()

    asyncio.run(go())


def test_the_hub_gives_its_sessions_the_brains_queue(tmp_path):
    store = QueueStore(tmp_path / "queue-1.json")
    hub = Hub(Config(provider="fake:demo", data_dir=str(tmp_path)), queue_store=store)
    assert hub.queue_store is store
    assert Hub(Config(provider="fake:demo")).queue_store is None  # tests and embedded hubs keep nothing


def test_over_a_real_socket_the_saved_queue_comes_back_paused_after_each_restart(tmp_path):
    from test_protocol_lifecycle import BASE, handshake, raw_hub, spec_errors

    path = tmp_path / "queue-1.json"
    QueueStore(path).save([SavedRequest("reply to Anna", None)])

    async def one_brain_run():
        """A brain starts, the app connects and leaves: what it was sent."""
        store = QueueStore(path)
        hub = Hub(Config(provider="fake:demo", decider="local", data_dir=str(tmp_path)), queue_store=store)
        async with raw_hub(hub) as connect:
            ws = await connect()
            ev, closed = await handshake(ws, {**BASE, "capabilities": [QUEUE_RESTORE]})
            assert closed is None and ev["type"] == "session.created"
            async with asyncio.timeout(5):
                while (msg := json.loads(await ws.recv()))["type"] != "task.updated":
                    pass
            assert not spec_errors(msg), spec_errors(msg)
            await ws.close()
            async with asyncio.timeout(5):
                while hub.sessions or store.owner is not None:
                    await asyncio.sleep(0.01)
        return msg["data"]

    for _ in range(2):  # the closed session's stop never clears the saved queue
        view = asyncio.run(one_brain_run())
        assert view["title"] == "reply to Anna" and view["state"] == "queued" and view["paused"] is True
        assert [r.text for r in QueueStore(path).load()] == ["reply to Anna"]


def test_a_guard_trip_keeps_the_saved_queue(tmp_path):
    """Only a user's stop clears the saved queue: the frame guard ending the
    session's work is not one, so what waited comes back after a restart."""

    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        events: list = []
        s, _script = new_session(tmp_path, store, events)
        await connect(s)
        await s.start("running", user=True)
        await settle()
        await s.start("reply to Anna", user=True)
        await s.stop_for_guard()
        await settle()
        assert not s.queue  # nothing more runs in this session
        assert [r.text for r in store.load()] == ["reply to Anna"]
        await s.start("file the receipts", user=True)  # the session's later work is not saved over it
        await settle()
        assert [r.text for r in store.load()] == ["reply to Anna"]
        await s.close()
        assert [r.text for r in store.load()] == ["reply to Anna"]

    asyncio.run(go())


def test_a_second_session_takes_the_saved_queue_once_the_first_lets_go(tmp_path):
    """A reconnect before the old session's close is handled: the new
    session gets the saved queue, paused, once the old one lets go, and its
    own queue is saved from then on."""

    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None)])
        events: list = []
        a, _ = new_session(tmp_path, store, events)
        b, script_b = new_session(tmp_path, store, events)
        await connect(a)
        await connect(b)
        assert not b.queue
        await b.start("running", user=True)
        await settle()
        await b.start("file the receipts", user=True)
        await a.close()
        await settle()
        assert store.owns(b.id)
        assert [q.text for q in b.queue] == ["file the receipts", "reply to Anna"]
        assert task_views(events)["reply to Anna"]["paused"] is True
        assert [r.text for r in store.load()] == ["file the receipts", "reply to Anna"]
        script_b.finish("running")
        await settle(60)
        # Its own request runs in turn; what came back waits for the user, as after a restart.
        assert script_b.started == ["running", "file the receipts"]
        await b.close()
        assert [r.text for r in store.load()] == ["reply to Anna"]

    asyncio.run(go())


def test_a_session_without_the_capability_never_takes_the_saved_queue_later(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None)])
        events: list = []
        a, _ = new_session(tmp_path, store, events)
        b, _ = new_session(tmp_path, store, events)
        await connect(a)
        await connect(b, capabilities=())
        await a.close()
        await settle()
        assert store.owner is None and not b.queue
        await b.close()
        assert [r.text for r in store.load()] == ["reply to Anna"]

    asyncio.run(go())


def test_starting_a_paused_request_while_busy_runs_it_next(tmp_path):
    """Start on a paused request while a task runs: it is no longer paused
    and goes next; the other paused ones still wait for the user."""

    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None), SavedRequest("file the receipts", None)])
        events: list = []
        s, script = new_session(tmp_path, store, events)
        await connect(s)
        await s.start("book a table", user=True)
        await settle()
        receipts = next(q.task_id for q in s.queue if q.text == "file the receipts")
        await s._on_task({"task_id": receipts}, "task.activate")
        await settle()
        views = task_views(events)
        assert "paused" not in views["file the receipts"] and views["reply to Anna"]["paused"] is True
        assert [q.text for q in s.queue] == ["file the receipts", "reply to Anna"]
        script.finish("book a table")
        await settle(60)
        assert script.started == ["book a table", "file the receipts"]
        script.finish("file the receipts")
        await settle(60)
        assert script.started == ["book a table", "file the receipts"]  # the other still waits
        assert task_views(events)["reply to Anna"]["paused"] is True
        await s.close()

    asyncio.run(go())


def test_a_started_paused_request_waits_again_when_the_running_task_fails(tmp_path):
    """A failure pauses what waits so the user looks first: a request started
    before the failure waits for the user again too."""

    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None)])
        events: list = []
        s, script = new_session(tmp_path, store, events)
        await connect(s)
        await s.start("book a table", user=True)
        await settle()
        await s._on_task({"task_id": s.queue[0].task_id}, "task.activate")
        script.finish("book a table", status="failed")
        await settle(60)
        assert script.started == ["book a table"]
        assert task_views(events)["reply to Anna"]["paused"] is True
        await s.close()

    asyncio.run(go())


def test_a_second_sessions_own_requests_still_run_once_it_takes_the_saved_queue(tmp_path):
    """The saved queue that comes back behind a session's own requests waits
    for the user; the requests asked in this session do not: they run in
    turn as they would have without the hand-over."""

    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None)])
        events: list = []
        a, _ = new_session(tmp_path, store, events)
        b, script_b = new_session(tmp_path, store, events)
        await connect(a)
        await connect(b)
        await b.start("running", user=True)
        await settle()
        await b.start("file the receipts", user=True)
        await a.close()
        await settle()
        views = task_views(events)
        assert "paused" not in views["file the receipts"]
        assert views["reply to Anna"]["paused"] is True
        script_b.finish("running")
        await settle(60)
        assert script_b.started == ["running", "file the receipts"]
        script_b.finish("file the receipts")
        await settle(60)
        assert script_b.started == ["running", "file the receipts"]  # what came back still waits
        assert task_views(events)["reply to Anna"]["paused"] is True
        await b.close()

    asyncio.run(go())


async def full_waiting_session(tmp_path, store, events, saved_count=2):
    """`a` owns the saved queue; `b` asked for so much of its own that the
    saved requests would not fit beside it: b waits in line."""
    a, _ = new_session(tmp_path, store, events)
    b, script_b = new_session(tmp_path, store, events)
    await connect(a)
    await connect(b)
    await b.start("running", user=True)
    await settle()
    for i in range(MAX_QUEUED + 1 - saved_count):
        await b.start(f"own request {i}", user=True)
    return a, b, script_b


def test_a_second_session_with_a_full_queue_never_loses_the_saved_requests(tmp_path):
    """Taking the saved queue behind a session's own requests: it is taken
    only when every saved request fits beside them. Until then the session
    stays in line and the file is left as it was."""

    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None), SavedRequest("book a table", None)])
        before = store.path.read_bytes()
        events: list = []
        a, b, _ = await full_waiting_session(tmp_path, store, events)
        await a.close()
        await settle()
        assert store.owner is None and b.id in store.waiting  # still in line
        assert [q.text for q in b.queue] == [f"own request {i}" for i in range(MAX_QUEUED - 1)]
        assert store.path.read_bytes() == before
        await b.close()
        assert store.path.read_bytes() == before and not store.waiting

    asyncio.run(go())


def test_a_waiting_session_takes_the_saved_queue_once_it_has_room(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None), SavedRequest("book a table", None)])
        events: list = []
        a, b, script_b = await full_waiting_session(tmp_path, store, events)
        await a.close()
        await settle()
        assert not store.owns(b.id)
        script_b.finish("running")  # own request 0 starts: the queue shrinks by one, room for both
        await settle(60)
        assert store.owns(b.id) and b.id not in store.waiting
        own = [f"own request {i}" for i in range(1, MAX_QUEUED - 1)]
        assert [q.text for q in b.queue] == [*own, "reply to Anna", "book a table"]
        assert [r.text for r in store.load()] == [*own, "reply to Anna", "book a table"]
        views = task_views(events)
        assert views["reply to Anna"]["paused"] is True and views["book a table"]["paused"] is True
        assert all("paused" not in views[t] for t in own)  # the session's own still run in turn
        for text in ["own request 0", *own]:
            script_b.finish(text)
            await settle(60)
        assert script_b.started == ["running", "own request 0", *own]  # what came back waits for the user
        assert [r.text for r in store.load()] == ["reply to Anna", "book a table"]
        await b.close()

    asyncio.run(go())


def test_a_dismissed_request_makes_room_too(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None), SavedRequest("book a table", None)])
        events: list = []
        a, b, _ = await full_waiting_session(tmp_path, store, events)
        await a.close()
        await settle()
        await b._on_task({"task_id": b.queue[-1].task_id}, "task.dismiss")
        await settle()
        assert store.owns(b.id)
        assert [q.text for q in b.queue][-2:] == ["reply to Anna", "book a table"]
        await b.stop()
        await b.close()

    asyncio.run(go())


def test_a_waiting_session_never_writes_the_file(tmp_path):
    """While another session owns the saved queue, or while this one waits
    for room, nothing it does to its own queue touches the file."""

    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None), SavedRequest("book a table", None)])
        before = store.path.read_bytes()
        events: list = []
        a, b, _ = await full_waiting_session(tmp_path, store, events)
        assert store.owns(a.id)
        ids = [q.task_id for q in b.queue]
        await b._on_task({"task_id": ids[-1]}, "task.activate")  # reorder
        await b._on_task({"task_id": ids[0]}, "task.dismiss")
        await b.start("one more", user=True)
        assert store.path.read_bytes() == before  # a owns it
        await a.close()
        await settle()
        assert not store.owns(b.id) and store.path.read_bytes() == before  # b waits for room
        await b.stop()  # b's own requests go; then the saved ones fit, and come back paused
        await settle()
        assert store.owns(b.id)
        assert [q.text for q in b.queue] == ["reply to Anna", "book a table"]
        assert task_views(events)["reply to Anna"]["paused"] is True
        assert [r.text for r in store.load()] == ["reply to Anna", "book a table"]
        await b.close()

    asyncio.run(go())


def test_a_session_that_disconnects_while_waiting_leaves_the_line(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None), SavedRequest("book a table", None)])
        before = store.path.read_bytes()
        events: list = []
        a, b, _ = await full_waiting_session(tmp_path, store, events)
        assert b.id in store.waiting
        await b.close()
        assert b.id not in store.waiting
        await a.close()
        await settle()
        assert store.owner is None and not store.waiting and store.path.read_bytes() == before
        c, _ = new_session(tmp_path, store, events)
        await connect(c)
        assert store.owns(c.id) and [q.text for q in c.queue] == ["reply to Anna", "book a table"]
        await c.close()

    asyncio.run(go())


def test_a_session_first_in_line_without_room_lets_a_later_one_take_it(tmp_path):
    async def go():
        store = QueueStore(tmp_path / "data" / "queue-1.json")
        store.save([SavedRequest("reply to Anna", None), SavedRequest("book a table", None)])
        events: list = []
        a, b, script_b = await full_waiting_session(tmp_path, store, events)
        c, _ = new_session(tmp_path, store, events)
        await connect(c)
        assert list(store.waiting) == [b.id, c.id]
        await a.close()
        await settle()
        assert store.owns(c.id) and [q.text for q in c.queue] == ["reply to Anna", "book a table"]
        assert list(store.waiting) == [b.id]
        script_b.finish("running")  # room in b now, but c has the saved queue: never run twice
        await settle(60)
        assert not store.owns(b.id) and "reply to Anna" not in [q.text for q in b.queue]
        await b.stop()
        await b.close()
        await c.close()

    asyncio.run(go())
