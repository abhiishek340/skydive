"""Session turn bugs from the gateway review: closing on a dead socket, the
push-to-talk pointer, the queue after Live/MCP act and Insert, hands-free
errors, per-task modes, dictation while Live acts, scheduled run counts, and
stops that must not block the receive loop."""

import asyncio
import json
import math
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from websockets.exceptions import ConnectionClosedOK

from skydive.agent import RunResult
from skydive.control import quick_commands
from skydive.gateway.schedules import ScheduledRuns
from skydive.gateway.session import Session
from skydive.gateway.watchers import Watch
from skydive.system.config import Config
from skydive.system.types import Frame


async def settle(n=30):
    for _ in range(n):
        await asyncio.sleep(0)


async def until(cond, timeout=5.0):
    """Wait for `cond()` in real time: background stops and restarts await timers,
    which a slow runner (Windows CI) does not finish within a few loop turns."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond() and loop.time() < end:
        await asyncio.sleep(0.01)
    return cond()


def fake_brain(*_a, **_k):
    async def raw(lines):
        return [f"{line} (ok)" for line in lines]

    return SimpleNamespace(
        cfg=SimpleNamespace(guide=False),
        said=[],
        recording=None,
        cost_task=None,
        confirmed=[],
        timings=[],
        journal=None,
        tool_results=[],
        raw=raw,
    )


class Scripted:
    """Stands in for the planner: each task ends when the test says how, and
    notes the session's mode while it runs."""

    def __init__(self, session):
        self.s = session
        self.started: list[str] = []
        self.modes: list[str] = []
        self.release: dict[str, asyncio.Future] = {}

    async def run_plan(self, b, t, routine):
        self.started.append(t.title)
        self.modes.append(self.s.mode)
        fut = self.release.setdefault(t.title, asyncio.get_running_loop().create_future())
        return b, RunResult(await fut, summary=t.title)

    def finish(self, title, status="done"):
        fut = self.release.setdefault(title, asyncio.get_running_loop().create_future())
        if not fut.done():
            fut.set_result(status)


def session(tmp_path=None, ws=None):
    cfg = Config(provider="fake:demo", **({"data_dir": str(tmp_path / "data")} if tmp_path else {}))
    s = Session(cfg, ws)
    s.emit = AsyncMock()
    s.brain = fake_brain
    script = Scripted(s)
    s._run_plan = script.run_plan
    return s, script


def errors(s):
    return [c.kwargs for c in s.emit.await_args_list if c.args == ("error",)]


# 1 -------------------------------------------------------------- close()
def test_close_on_a_dead_socket_still_cancels_the_job_and_every_watch():
    async def go():
        sock = SimpleNamespace(send=AsyncMock())
        s = Session(Config(), sock)
        s.job = asyncio.create_task(asyncio.sleep(3600))
        await s.enqueue("open notes", None)
        watches = []
        for i in range(2):
            w = Watch(f"w{i}", "a dialog appears", 0.0)
            w.task = asyncio.create_task(asyncio.sleep(3600))
            s.watchers.watches[w.id] = w
            watches.append(w)
        sock.send.side_effect = ConnectionClosedOK(None, None)  # the client went away
        await s.close()  # never raises
        await settle()
        assert s.job.cancelled() and not s.stopping and not s.queue
        assert all(w.task.cancelled() and w.state == "cancelled" for w in watches)

    asyncio.run(go())


# 2 ---------------------------------------------------- the request pointer
def pointers_seen(monkeypatch):
    seen = []

    def plan(intent, w, h, pointer):
        seen.append(pointer)
        return []

    monkeypatch.setattr(quick_commands, "plan", plan)
    monkeypatch.setattr(quick_commands, "pointer_in_frame", lambda x, y, frame, displays: (int(x), int(y)))
    return seen


def test_the_push_to_talk_pointer_is_used_once(monkeypatch):
    seen = pointers_seen(monkeypatch)

    async def go():
        s, _ = session()
        s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now()))
        try:
            await s._on_text({"text": "click", "pointer": {"x": 5, "y": 6}}, "input.text.append")
            await s.job
            await s.start("click")  # an MCP client or a Live delegate: no pointer of its own
            await s.job
            await s.handsfree._heard("click")  # hands-free: no pointer either
            await s.job
        finally:
            await s.close()

    asyncio.run(go())
    assert seen == [(5, 6), None, None]


def test_a_push_to_talk_request_carries_its_pointer_and_the_next_one_none():
    rate = 24_000
    speech = struct.pack(f"<{rate}h", *(int(8000 * math.sin(2 * math.pi * 300 * i / rate)) for i in range(rate)))

    async def go():
        s = Session(Config(stt="fake:open my mail"))
        s.emit = AsyncMock()
        s.start = AsyncMock()
        try:
            s.voice.feed(bytes(rate * 2) + speech + bytes(rate * 2))
            await s.voice.end({"x": 3.0, "y": 4.0})
            await s.voice.transcription
            await s.handsfree._heard("open my mail")
        finally:
            await s.close()
        return [c.kwargs.get("pointer") for c in s.start.await_args_list]

    assert asyncio.run(go()) == [{"x": 3.0, "y": 4.0}, None]


def test_a_queued_request_keeps_its_own_pointer(monkeypatch):
    seen = pointers_seen(monkeypatch)

    async def go():
        s, script = session()
        s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now()))
        try:
            await s.start("first task", user=True)
            await settle()
            await s._on_text({"text": "click", "pointer": {"x": 7, "y": 8}}, "input.text.append")
            await s._on_text({"text": "scroll down"}, "input.text.append")
            assert len(s.queue) == 2
            script.finish("first task")
            await settle(200)
        finally:
            await s.close()

    asyncio.run(go())
    assert seen == [(7, 8), None]


# 3 ------------------------------------------- the queue after act / Insert
@pytest.mark.parametrize("how", ["live", "mcp", "insert"])
def test_a_request_queued_behind_an_act_starts_after_it(how):
    async def go():
        s, script = session(ws=SimpleNamespace(send=AsyncMock()))
        gate = asyncio.Event()

        def slow_brain(*a, **k):
            b = fake_brain()
            plain = b.raw

            async def raw(lines):
                await gate.wait()
                return await plain(lines)

            b.raw = raw
            return b

        s.brain = slow_brain
        try:
            if how == "live":
                acting = asyncio.create_task(s.live_act(["click 1 1"]))
            elif how == "mcp":
                acting = asyncio.create_task(s.call("act", lines=["click 1 1"]))
            else:
                acting = await s.insert_answer("hello")
            await settle()
            queued = await s.start("next one", user=True)
            assert [q[0] for q in s.queue] == [queued["task_id"]]
            s.brain = fake_brain
            gate.set()
            await acting
            await settle(100)
            assert script.started == ["next one"]
            script.finish("next one")
            await settle()
        finally:
            await s.close()

    asyncio.run(go())


# 4 ----------------------------------------------------------- hands-free
def test_a_hands_free_request_that_fails_to_start_keeps_listening():
    async def go():
        s = Session(Config())
        s.emit = AsyncMock()
        s.start = AsyncMock(side_effect=ValueError("busy, stop the active task first"))
        s.handsfree.on = True
        try:
            await s.handsfree._heard("open my mail")  # never raises out of the recognizer
            assert s.handsfree.on
            assert errors(s) and errors(s)[0]["code"] == "audio"
            states = [c.kwargs for c in s.emit.await_args_list if c.args == ("handsfree.state",)]
            assert not any(st.get("on") is False for st in states)
        finally:
            s.handsfree.on = False
            await s.close()

    asyncio.run(go())


# 5 ------------------------------------------------------- per-task modes
def test_a_mode_given_for_one_task_does_not_become_the_sessions():
    async def go():
        s, script = session()
        s.modes = {"dry-run", "background", "drive"}
        s.consent = True
        s.require_key = lambda spec: None
        s.scripted_ok = lambda mode: True

        async def no_local_capture(op, args):  # no real screen capture in tests (and none off macOS)
            return None

        s._local_prepare = no_local_capture
        try:
            await s.call("run_task", text="send the report", mode="drive")
            await settle()
            assert s.mode == "drive"  # the task runs in its own mode
            script.finish("send the report")
            await settle()
            assert script.modes == ["drive"] and s.mode == "dry-run"
            # An instant command with a mode of its own: the same.
            s.start_instant("scroll down", quick_commands.Intent("scroll", dy=360), mode="background")
            await s.job
            await settle()
            assert s.mode == "dry-run"
            # A task stopped before it ran a step also gives the mode back.
            await s.start("another", mode="drive")
            await s.stop()
            await settle()
            assert s.mode == "dry-run"
        finally:
            await s.close()

    asyncio.run(go())


# 6 ------------------------------------------------ dictation during Live act
def test_dictation_waits_while_a_live_act_holds_the_turn():
    async def go():
        s, _ = session()
        s.acting = True  # a Live act is in flight
        try:
            await s.dictate("hello there")
            assert s.job is None
            assert errors(s)[-1]["code"] == "busy"
        finally:
            s.acting = False
            await s.close()

    asyncio.run(go())


def test_live_start_cancels_a_pending_transcription():
    async def go():
        s, _ = session()
        agent = SimpleNamespace(
            backend=SimpleNamespace(name="fake", max_fps=1), close=AsyncMock(), cancel_tools=lambda: None
        )
        s.live_service._make = AsyncMock(return_value=agent)
        s.voice.transcription = asyncio.create_task(asyncio.sleep(3600))
        try:
            await s.live_start("fake:live")
            await settle()
            assert s.voice.transcription.cancelled()
        finally:
            await s.close()

    asyncio.run(go())


# 7 --------------------------------------------------------- scheduled runs
def test_a_queued_scheduled_run_counts_only_once_it_starts(tmp_path):
    async def go():
        s, script = session(tmp_path)
        s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now()))
        runs = ScheduledRuns(s.cfg.data_dir)
        try:
            await s.start("first task", user=True)
            await settle()
            await s.start_scheduled("weekly report")
            assert len(s.queue) == 1 and runs.count("weekly report") == 0
            assert not [c for c in s.emit.await_args_list if c.args == ("say",)]
            script.finish("first task")
            await settle(200)
            assert script.started == ["first task", "weekly report"] and script.modes[1] == "dry-run"
            assert runs.count("weekly report") == 1
            says = [c.kwargs["text"] for c in s.emit.await_args_list if c.args == ("say",)]
            assert says and "is a dry run" in says[0]
            script.finish("weekly report")
            await settle()
        finally:
            await s.close()

    asyncio.run(go())


def test_a_stopped_queued_scheduled_run_does_not_count(tmp_path):
    async def go():
        s, script = session(tmp_path)
        s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now()))
        try:
            await s.start("first task", user=True)
            await settle()
            await s.start_scheduled("weekly report")
            await s.stop()
            await settle()
        finally:
            await s.close()
        assert ScheduledRuns(s.cfg.data_dir).count("weekly report") == 0

    asyncio.run(go())


# 8 ---------------------------------------- stops from the receive loop
def event(kind, **data):
    return json.dumps({"type": kind, "data": data})


def job_that_waits_for_an_ack_when_cancelled(s):
    """A running task whose cleanup waits for the client's acknowledgement,
    which only the receive loop can deliver (like `release mouse`)."""
    s.cmd_id = "c_000000000001"

    async def job():
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await s.request(s.cmd_id, "computer.commands", 5.0, cmds=[])
            raise

    return asyncio.create_task(job())


@pytest.mark.parametrize("trigger", ["nack", "consent", "activate"])
def test_a_stop_from_the_receive_loop_does_not_wait_there(trigger):
    async def go():
        s, script = session()
        s.modes = {"dry-run", "drive"}
        s.consent = True
        s.mode = "drive"
        s.scripted_ok = lambda mode: True
        t = s.tasks.add("running task", activate=True)
        s.task_service.current = t.id
        s.job = job_that_waits_for_an_ack_when_cancelled(s)
        await settle()
        stop_event = {
            "nack": event("computer.input.nack", scope="escape"),
            "consent": event("client.state", held=[], drive_consent=False),
            "activate": event("task.activate", task_id=t.id),
        }[trigger]
        try:
            await asyncio.wait_for(s.receive(stop_event), 0.5)
            if trigger == "consent":
                assert s.mode == "dry-run"  # at once, before the task has wound down
            await settle()
            assert s.turn_busy()  # still stopping: the job waits for its ack
            await s.receive(event("computer.command.results", results=[{"cmd_id": s.cmd_id, "ok": True}]))
            await settle(100)
            if trigger == "activate":
                # The fresh frame a restart waits for: stamped after the stop, as a real client's
                # next frame is (Windows' monotonic clock ticks every ~16 ms, so "now" can equal it).
                s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now() + 0.05))
                assert await until(lambda: script.started == ["running task"]), script.started
                script.finish("running task")
                await settle()
            else:
                assert await until(lambda: not s.turn_busy())
        finally:
            await s.close()

    asyncio.run(go())
