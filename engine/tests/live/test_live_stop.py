"""Stopping a task from Live always leaves the session idle and usable (B-P1, T3.1).

Live's `task(op="stop")` is itself a tool call. It used to cancel itself inside
Session.stop(), so the delegated task stayed active and every later request was
"busy". These tests drive the stop through Live's own tool-event path with an
in-memory client that withholds acknowledgements, so a command is in flight.
"""

import asyncio
import json

import pytest
from test_live import jpeg, local_session

from skydive.live.base import LiveEvent
from skydive.system.types import Frame


class Client:
    """Records what the session emits; never acknowledges a command unless asked."""

    def __init__(self, s):
        self.s = s
        self.commands: asyncio.Queue = asyncio.Queue()
        self.labels: list[str] = []
        s.local = False
        s.emit = self.emit

    async def emit(self, kind, **data):
        if kind == "computer.commands":
            self.commands.put_nowait(data["cmds"][0])
        elif kind == "computer.label.updated":
            self.labels.append(data["label"])

    async def ack(self, cmd):
        result = dict(cmd_id=cmd["cmd_id"], at=1, ok=True)
        await self.s.receive(json.dumps(dict(type="computer.command.results", data=dict(results=[result]))))


def fresh_frame(s):
    """A newer action needs a frame strictly newer than the stop."""
    s.ring.push(Frame(jpeg(), 1280, 831, s.clock.now() + 0.1))


def assert_idle(s):
    assert not s.turn_busy(), (s.stopping, s.acting, s.job)
    assert s.task_service.current is None and not s.stopping and not s.acting
    assert not s.pending, s.pending


async def stop_through_live(s, call_id="stop"):
    await s.live._on_event(LiveEvent("tool_call", call_id=call_id, name="task", args={"op": "stop"}))
    await asyncio.gather(*s.live.tasks, return_exceptions=True)
    await asyncio.gather(*s.live._late_replies)


def test_stop_tool_cancels_the_delegated_job_and_the_session_takes_new_work():
    """Upstream #287's scenario: a delegated command is waiting for its result."""

    async def run():
        s, _ = local_session()
        client = Client(s)
        await s.live_start()
        try:
            async with asyncio.timeout(3):
                task = await s.live.tool_task("delegate", "scroll down")
                first = await client.commands.get()
                await stop_through_live(s)
                assert s.live.backend.results == [("task", {"ok": True})]
                assert s.job.cancelled()
                assert_idle(s)
                assert (await s.call("task_status", id=task["task_id"]))["state"] == "stopped"
                assert client.labels[-1] == "Paused"

                fresh_frame(s)
                await s.start("scroll up")
                second = await client.commands.get()
                assert second["cmd_id"] != first["cmd_id"]
                await client.ack(second)
                await s.job
                assert [line for _, _, line in s.acted] == [second["line"]]
                assert_idle(s)
        finally:
            await s.close()

    asyncio.run(run())


def test_repeated_delegate_and_stop_cycles_leave_nothing_behind():
    async def run():
        s, _ = local_session()
        client = Client(s)
        await s.live_start()
        loops = list(s.live.loops)
        try:
            async with asyncio.timeout(5):
                for i in range(3):
                    fresh_frame(s)
                    await s.live.tool_task("delegate", "scroll down")
                    await client.commands.get()
                    await stop_through_live(s, call_id=f"stop-{i}")
                    assert_idle(s)
                    assert not s.live.tasks, s.live.tasks  # no orphaned tool calls or watchers
                assert client.labels.count("Paused") == 3
                assert [r for r in s.live.backend.results if r[0] == "task"] == [("task", {"ok": True})] * 3
                # Live itself kept running: its event, frame and audio loops were not touched.
                assert s.live is not None and s.live.loops == loops
                assert all(not t.done() for t in loops)
        finally:
            await s.close()
        assert all(t.done() for t in loops)  # and close() ends them

    asyncio.run(run())


def test_a_stop_whose_caller_is_cancelled_still_resets_the_session():
    """Session.stop() itself is cancellation-safe, whoever calls it."""

    async def run():
        s, _ = local_session()
        client = Client(s)
        await s.live_start()
        try:
            async with asyncio.timeout(3):
                await s.live.tool_task("delegate", "scroll down")
                await client.commands.get()
                job = s.job
                # A job that ignores the first cancellation keeps stop() waiting.
                stopper = asyncio.create_task(s.stop())
                await asyncio.sleep(0)
                stopper.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await stopper
                await asyncio.gather(job, return_exceptions=True)
                assert_idle(s)
                await asyncio.gather(*s._background)  # the "Paused" notice runs on its own
                assert client.labels[-1] == "Paused"
        finally:
            await s.close()

    asyncio.run(run())


def test_two_stops_at_once_leave_one_consistent_state():
    async def run():
        s, _ = local_session()
        client = Client(s)
        await s.live_start()
        try:
            async with asyncio.timeout(3):
                task = await s.live.tool_task("delegate", "scroll down")
                await client.commands.get()
                await s.live._on_event(LiveEvent("tool_call", call_id="a", name="task", args={"op": "stop"}))
                await s.live._on_event(LiveEvent("tool_call", call_id="b", name="task", args={"op": "stop"}))
                await asyncio.gather(*s.live.tasks, return_exceptions=True)
                await asyncio.gather(*s.live._late_replies, *s._background)
                assert_idle(s)
                assert (await s.call("task_status", id=task["task_id"]))["state"] == "stopped"
                # Every stop call got an answer, even the one cancelled before it ran.
                replies = [r for r in s.live.backend.results if r[0] == "task"]
                assert len(replies) == 2 and ("task", {"ok": True}) in replies
                assert set(map(str, replies)) <= {
                    str(("task", {"ok": True})),
                    str(("task", {"ok": False, "error": "stopped by the user"})),
                }
        finally:
            await s.close()

    asyncio.run(run())


def test_stop_with_nothing_running_is_harmless():
    async def run():
        s, _ = local_session()
        client = Client(s)
        await s.live_start()
        try:
            async with asyncio.timeout(3):
                await stop_through_live(s)
                await stop_through_live(s, call_id="again")
                assert_idle(s)
                assert s.live.backend.results == [("task", {"ok": True}), ("task", {"ok": True})]
                assert client.labels == ["Paused"]  # labels are sent on change only
        finally:
            await s.close()

    asyncio.run(run())


def test_a_tool_call_cancelled_before_it_ran_still_gets_an_answer():
    """The model waits for every call's result; a stop must not leave one unanswered."""

    async def run():
        s, _ = local_session()
        Client(s)
        await s.live_start()
        try:
            async with asyncio.timeout(3):
                await s.live._on_event(LiveEvent("tool_call", call_id="say-1", name="say", args={"text": "hi"}))
                s.live.cancel_tools()  # before the say call got to run
                await asyncio.gather(*s.live.tasks, return_exceptions=True)
                await asyncio.gather(*s.live._late_replies)
                assert s.live.backend.results == [("say", {"ok": False, "error": "stopped by the user"})]
                assert not s.live._replied and not s.live.tasks
        finally:
            await s.close()

    asyncio.run(run())


def test_a_call_the_model_withdrew_gets_no_reply():
    async def run():
        s, _ = local_session()
        Client(s)
        await s.live_start()
        try:
            async with asyncio.timeout(3):
                await s.live._on_event(LiveEvent("tool_call", call_id="say-2", name="say", args={"text": "hi"}))
                await s.live._on_event(LiveEvent("tool_cancel", args={"ids": ["say-2"]}))
                await asyncio.gather(*s.live.tasks, return_exceptions=True)
                await asyncio.gather(*s.live._late_replies)
                assert s.live.backend.results == []
        finally:
            await s.close()

    asyncio.run(run())
