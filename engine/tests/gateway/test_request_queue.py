"""Requests made while a task runs wait in order (T11.1, upstream #142)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from skydive.agent import RunResult
from skydive.gateway.session import MAX_QUEUED, Session
from skydive.system.config import Config


class Scripted:
    """Stands in for the planner: each task ends when the test says how."""

    def __init__(self, session):
        self.s = session
        self.started: list[str] = []
        self.release: dict[str, asyncio.Future] = {}

    async def run_plan(self, b, t, routine):
        self.started.append(t.title)
        fut = self.release.setdefault(t.title, asyncio.get_running_loop().create_future())
        status = await fut
        return b, RunResult(status, summary=t.title)

    def finish(self, title, status="done"):
        fut = self.release.setdefault(title, asyncio.get_running_loop().create_future())
        if not fut.done():
            fut.set_result(status)


def session():
    s = Session(Config(provider="fake:demo"))
    s.mode = "dry-run"
    s.emit = AsyncMock()
    s.brain = lambda *a, **k: SimpleNamespace(cfg=SimpleNamespace(guide=False), said=[], recording=None, cost_task=None)
    script = Scripted(s)
    s._run_plan = script.run_plan
    return s, script


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


def states(s):
    return {t.title: s.describe(t) for t in s.tasks.list()}


def test_requests_wait_and_run_in_order():
    async def go():
        s, script = session()
        try:
            await s.start("first", user=True)
            await settle()
            second = await s.start("second", user=True)
            third = await s.start("third", user=True)
            assert second["state"] == third["state"] == "queued"
            assert "[waiting: runs after this task; do not start it] second" in s.tasks.summary()
            script.finish("first")
            await settle()
            assert script.started == ["first", "second"]
            script.finish("second")
            await settle()
            assert script.started == ["first", "second", "third"]
            script.finish("third")
            await settle()
            view = states(s)
            assert all(v["state"] == "done" for v in view.values())
            assert view["second"]["origin"] == "user" and view["second"]["task_id"] == second["task_id"]
        finally:
            await s.close()

    asyncio.run(go())


def test_the_queue_is_capped():
    async def go():
        s, script = session()
        try:
            await s.start("running", user=True)
            await settle()
            for i in range(MAX_QUEUED):
                await s.start(f"later {i}", user=True)
            with pytest.raises(ValueError, match="already waiting"):
                await s.start("one too many", user=True)
        finally:
            await s.close()

    asyncio.run(go())


def test_a_stop_cancels_the_waiting_requests():
    async def go():
        s, script = session()
        try:
            await s.start("running", user=True)
            await settle()
            await s.start("later", user=True)
            await s.stop()
            await settle()
            view = states(s)["later"]
            assert view["state"] == "stopped" and view["ending"]["reason"] == "Not started: you stopped"
            assert script.started == ["running"] and not s.queue and not s.tasks.waiting
        finally:
            await s.close()

    asyncio.run(go())


def test_after_a_failure_the_rest_wait_for_the_user():
    async def go():
        s, script = session()
        try:
            await s.start("first", user=True)
            await settle()
            later = await s.start("later", user=True)
            script.finish("first", status="error")
            await settle()
            assert script.started == ["first"] and s.queue_paused
            assert states(s)["later"]["state"] == "queued"
            # The user starts it from the task list.
            await s._on_task({"task_id": later["task_id"]}, "task.activate")
            await settle()
            assert script.started == ["first", "later"]
        finally:
            await s.close()

    asyncio.run(go())


def test_activating_a_waiting_request_moves_it_first_and_dismissing_drops_it():
    async def go():
        s, script = session()
        try:
            await s.start("running", user=True)
            await settle()
            a = await s.start("a", user=True)
            b = await s.start("b", user=True)
            c = await s.start("c", user=True)
            await s._on_task({"task_id": c["task_id"]}, "task.activate")
            await s._on_task({"task_id": a["task_id"]}, "task.dismiss")
            assert [q[1] for q in s.queue] == ["c", "b"]
            assert script.started == ["running"]  # the running task was not stopped
            script.finish("running")
            await settle()
            assert script.started == ["running", "c"]
            assert states(s)["a"]["state"] == "stopped"
            assert b["state"] == "queued"
        finally:
            await s.close()

    asyncio.run(go())


def test_only_the_users_own_requests_queue():
    async def go():
        s, script = session()
        try:
            await s.start("running", user=True)
            await settle()
            with pytest.raises(ValueError, match="Busy"):
                await s.start("from an MCP client")  # not the user's: refused as before
        finally:
            await s.close()

    asyncio.run(go())


def test_a_paused_queue_says_so_to_the_client():
    async def go():
        s, script = session()
        try:
            await s.start("first", user=True)
            await settle()
            later = await s.start("later", user=True)
            assert "paused" not in later
            script.finish("first", status="error")
            await settle()
            sent = [c.kwargs for c in s.emit.await_args_list if c.args == ("task.updated",)]
            assert [v.get("paused") for v in sent if v["title"] == "later"][-1] is True
            assert states(s)["later"]["paused"] is True
        finally:
            await s.close()

    asyncio.run(go())


def test_once_the_paused_requests_are_gone_new_ones_run_in_turn_again():
    async def go():
        s, script = session()
        try:
            await s.start("first", user=True)
            await settle()
            later = await s.start("later", user=True)
            script.finish("first", status="error")
            await settle()
            await s._on_task({"task_id": later["task_id"]}, "task.activate")  # the user starts it
            await settle()
            assert not s.queue and not s.queue_paused
            nxt = await s.start("next", user=True)  # made while "later" runs
            assert "paused" not in nxt
            script.finish("later")
            await settle()
            assert script.started == ["first", "later", "next"]
        finally:
            await s.close()

    asyncio.run(go())
