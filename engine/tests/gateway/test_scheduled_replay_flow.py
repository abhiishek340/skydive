"""A saved routine run on a schedule, end to end through a real session and
the routine replay (T11.3): the first scheduled run of a plan is a dry run,
the next acts in the session's mode, and a plan saved again under the same
name starts over with a dry run. No WebSocket, capture, input or model."""

import asyncio

from test_routine_steps import BUTTON, FIELD, search
from test_routines import app

from skydive.gateway.schedules import ScheduledRuns


async def scheduled(client):
    await client.receive("input.text.append", text="run weekly report", routine_only=True, scheduled=True)
    await asyncio.wait_for(client.session.job, timeout=4)
    return client.data("task.updated")[-1]


def test_the_first_scheduled_replay_is_a_dry_run_and_the_next_acts(tmp_path, monkeypatch):
    plan = search().candidate("done").payload()
    other = dict(plan, request="search for someone else")

    async def run():
        async with app(tmp_path, monkeypatch, mode="background") as c:
            await c.register(plan)
            first = await scheduled(c)
            assert first["state"] == "done"
            assert c.commands and all(cmd["mode"] == "dry-run" for cmd in c.commands)
            assert any("is a dry run" in s["text"] for s in c.data("say"))

            c.commands.clear()
            c.frame(dict(FIELD, n=4), dict(BUTTON, n=5))
            c.after = lambda client: client.frame(dict(BUTTON, n=6))
            second = await scheduled(c)
            assert second["state"] == "done"
            assert c.commands and all(cmd["mode"] == "background" for cmd in c.commands)
            assert c.lines == ['type #4 "Jev"', "press #6"]  # replayed against the changed screen

            # Saved again under the same name with another plan: a dry run again.
            await c.register(other)
            c.commands.clear()
            c.frame(dict(FIELD, n=7), dict(BUTTON, n=8))
            await scheduled(c)
            assert c.commands and all(cmd["mode"] == "dry-run" for cmd in c.commands)
        assert len(ScheduledRuns(tmp_path).counts()) == 2

    asyncio.run(run())
