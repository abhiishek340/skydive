"""A confirmation whose countdown ran out was not declined by anyone.

Seen live: the Mac app's prompt waits 3 s by default, nobody was looking, and
the task ended "You declined press #16". A reply with `timed_out` now ends the
line as not answered, and the user is told that. A plain no is still "you
declined".

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio
import json

import pytest
from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import DELETE, ack, client, send, until

from skydive.models.deciders.fake import FakeDecider


def run(monkeypatch, reply):
    as_brain_host(monkeypatch, "macos")
    planner(monkeypatch, [[DELETE], ['done "deleted"']], [])
    monkeypatch.setattr("skydive.gateway.session.get_decider", lambda *_: FakeDecider({"step_done": 0.1}))

    async def go():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="delete the selected file")
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], **reply)
            posted = []
            async with asyncio.timeout(20):
                while True:
                    e = json.loads(await ws.recv())
                    if e["type"] == "computer.commands":
                        for c in e["data"]["cmds"]:
                            posted.append(c["line"])
                            await ack(ws, c)
                    if e["type"] == "task.updated" and e["data"].get("state") in ("done", "stopped"):
                        return e["data"], posted

    return asyncio.run(go())


def ending(data):
    return json.dumps(data).lower()


def test_a_countdown_that_ran_out_is_no_answer_not_a_decline(monkeypatch):
    data, posted = run(monkeypatch, {"approved": False, "timed_out": True})
    assert data["state"] == "stopped" and posted == []
    assert "no one answered the confirmation" in ending(data)
    assert "declined" not in ending(data)


def test_a_plain_no_is_still_the_users_decline(monkeypatch):
    data, posted = run(monkeypatch, {"approved": False})
    assert data["state"] == "stopped" and posted == []
    assert "you declined" in ending(data)


@pytest.mark.parametrize("reply", [{"approved": True, "timed_out": True}])
def test_a_yes_marked_timed_out_is_still_a_yes(monkeypatch, reply):
    # Nonsense from a client: an explicit yes is never turned into no answer.
    data, posted = run(monkeypatch, reply)
    assert posted and posted[0] == DELETE
