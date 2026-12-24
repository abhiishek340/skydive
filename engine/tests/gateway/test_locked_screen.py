"""Seen live: a Background task opened Chrome and typed while the Mac sat at
the lock screen (frontmost app loginwindow). Nothing acts on a locked Mac."""

import asyncio

import pytest
from test_instant import client, until
from test_server import send

from skydive.gateway.wire import SCREEN_LOCKED, screen_locked

LOCKED = [dict(screen_locked=True, frontmost_app="loginwindow"), dict(frontmost_app="loginwindow")]


@pytest.mark.parametrize("state", LOCKED)
def test_a_task_on_a_locked_mac_sends_nothing_and_says_why(monkeypatch, state):
    turns = iter(['open "Safari"\n', 'done "ok"\n'])

    class Planner:
        name = "fake:test"
        timing = None

        async def stream(self, *a, **kw):
            yield next(turns)

    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *a, **kw: Planner())
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def run():
        async with client("background", decider="fake") as (ws, s):
            await send(ws, "client.state", held=[], pointer=dict(x=1, y=1), **state)
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="open Safari and check the weather")
            ended = await until(ws, "task.updated", state="stopped")
            assert SCREEN_LOCKED in str(ended)
            await asyncio.wait_for(s.job, 5)

    asyncio.run(run())


def test_an_unlocked_screen_is_not_locked():
    assert not screen_locked({"frontmost_app": "Safari"})
    assert not screen_locked({"screen_locked": False, "frontmost_app": "Code"})
    assert all(screen_locked(s) for s in LOCKED)
