"""T4.3: Session is split into services (tasks, voice, Live); receive only
dispatches. B-P5: the task list publishes changes only and is pruned."""

import ast
import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from skydive.gateway import session as session_mod
from skydive.gateway.live_service import LiveService
from skydive.gateway.session import Session
from skydive.gateway.tasks import TaskService
from skydive.gateway.voice import MAX_TALK_S, VoiceService
from skydive.system.config import Config


class Sink:
    def __init__(self):
        self.sent = []

    async def emit(self, kind, **data):
        self.sent.append((kind, data))

    def take(self):
        out, self.sent = self.sent, []
        return out


def test_publish_sends_only_tasks_whose_view_changed():
    async def run():
        ts, sink = TaskService(), Sink()
        a = ts.begin("first", user=True)
        ts.end(a.id)
        b = ts.begin("second")
        await ts.publish(sink)
        assert [d["task_id"] for _, d in sink.take()] == [a.id, b.id]
        await ts.publish(sink)
        assert sink.take() == []  # nothing changed: nothing re-sent
        ts.store.note("halfway", b.id)
        await ts.publish(sink)
        assert [(d["task_id"], d["notes"]) for _, d in sink.take()] == [(b.id, ["halfway"])]
        ts.stop_current()
        await ts.publish(sink)
        assert [(d["task_id"], d["state"]) for _, d in sink.take()] == [(b.id, "stopped")]

    asyncio.run(run())


def test_a_routine_offer_is_sent_even_when_the_task_did_not_change():
    async def run():
        ts, sink = TaskService(), Sink()
        t = ts.begin("tidy up", user=True)
        ts.end(t.id)
        await ts.publish(sink)
        sink.take()
        await ts.publish(sink, completed=t.id, candidate=SimpleNamespace(payload=lambda: {"name": "tidy"}))
        ((kind, data),) = sink.take()
        assert kind == "task.updated" and data["routine"] == {"name": "tidy"}
        await ts.publish(sink)
        assert sink.take() == []  # the offer is not repeated

    asyncio.run(run())


def test_finished_tasks_beyond_the_cap_are_forgotten():
    async def run():
        ts, sink = TaskService(keep_finished=2), Sink()
        done = []
        for i in range(5):
            t = ts.begin(f"task {i}", user=True)
            ts.store.note(f"note {i}", t.id)
            if i == 1:
                ts.fail(t.id, "stopped")
            ts.end(t.id)
            done.append(t.id)
        queued = ts.store.add("later")  # not finished: never pruned
        running = ts.begin("running now")
        await ts.publish(sink)
        kept = [t.id for t in ts.store.list()]
        assert kept == [done[3], done[4], queued.id, running.id]
        assert ts.user_tasks == {done[3], done[4]}
        assert not ts.stopped  # task 1 was stopped, and is gone
        assert ts.store.notes(done[0]) == []  # its notes went with it
        assert set(ts._sent) == set(kept)

    asyncio.run(run())


def test_a_pruned_task_cannot_be_reactivated():
    async def run():
        s = Session(Config())
        s.task_service.keep_finished = 1
        s.emit = AsyncMock()
        try:
            old = s.task_service.begin("old")
            s.task_service.end(old.id)
            new = s.task_service.begin("new")
            s.task_service.end(new.id)
            await s.publish_tasks()
            event = {"type": "task.activate", "data": {"task_id": old.id}}
            with pytest.raises(ValueError, match="unknown task"):
                await s.receive(json.dumps(event))
        finally:
            await s.close()

    asyncio.run(run())


def test_a_long_session_publishes_a_bounded_list():
    """Before B-P5 every publish re-sent every task the session ever ran."""

    async def run():
        s = Session(Config())
        sink = Sink()
        s.emit = sink.emit
        try:
            for i in range(120):
                t = s.task_service.begin(f"task {i}")
                s.task_service.end(t.id)
                await s.publish_tasks()
            sink.take()
            await s.publish_tasks()
            assert sink.take() == []
            assert len(s.tasks.list()) == s.task_service.keep_finished
        finally:
            await s.close()

    asyncio.run(run())


def test_receive_dispatches_every_client_event_to_a_handler():
    for kind, name in Session.HANDLERS.items():
        assert callable(getattr(Session, name)), kind

    async def run():
        s = Session(Config())
        try:
            for bad in ({"type": "no.such.event", "data": {}}, {"type": ["live.stop"], "data": {}}):
                with pytest.raises(ValueError, match="unknown event"):
                    await s.receive(json.dumps(bad))
            with pytest.raises(ValueError, match="unknown operation"):
                await s.call("no_such_op")
        finally:
            await s.close()

    asyncio.run(run())


def test_no_session_handler_is_longer_than_sixty_lines():
    """T4.3 acceptance: every event handler and control operation is short."""
    tree = ast.parse(Path(session_mod.__file__).read_text(encoding="utf-8"))
    names = set(Session.HANDLERS.values()) | set(Session.OPS.values()) | {"receive", "call", "media"}
    sizes = {
        n.name: n.end_lineno - n.lineno + 1
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names
    }
    assert set(sizes) == names
    assert max(sizes.values()) <= 60, sizes


def test_session_state_lives_in_its_services():
    s = Session(Config())
    assert isinstance(s.task_service, TaskService) and s.tasks is s.task_service.store
    assert isinstance(s.voice, VoiceService) and isinstance(s.live_service, LiveService)
    agent = SimpleNamespace(backend=SimpleNamespace(name="fake"))
    s.live = agent
    assert s.live_service.agent is agent
    s.live = None
    asyncio.run(s.close())


def test_voice_keeps_the_press_and_drops_it_past_the_cap():
    voice = VoiceService(SimpleNamespace())
    voice.feed(b"\x00\x01" * 10)
    assert len(voice.buffer) == 20 and not voice.dropping
    voice.feed(b"\x00" * (24000 * 2 * MAX_TALK_S))
    assert not voice.buffer and voice.overflow and voice.dropping
    voice.reset()
    voice.bad_chunk()
    assert voice.invalid and voice.dropping and not voice.buffer
    voice.reset()
    assert not voice.dropping


def test_history_expires_through_the_task_service():
    ts = TaskService()
    t = ts.begin("open the game", user=True)
    now = time.monotonic()
    ts.remember(now, "background", "memory on", t, "opened")
    assert ts.history(now, "background", "memory on") == [("open the game", "opened", True)]
    assert ts.history(now, "drive", "memory on") == []  # another mode: dropped for good
    assert ts.history(now, "background", "memory on") == []
    ts.remember(now, "background", "", t, "opened")  # Memory off: nothing kept
    assert ts._history == []
