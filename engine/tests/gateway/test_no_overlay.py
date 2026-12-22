"""B-R5: a client without an overlay answers point and ink lines with observed
via "noop". The brain tells the planner nothing was shown, keeps a standing
hint to answer in words, and refuses later show lines without sending them."""

import asyncio
import json

from brain_host import as_brain_host
from test_elements import FIELD, SEARCH, SEND, client, payload
from test_server import send

from skydive.gateway.wire import NO_OVERLAY_HINT, NOT_SHOWN, shown_nothing
from skydive.models.deciders.fake import FakeDecider
from skydive.models.providers.fake import FakeProvider


class Recording(FakeProvider):
    """The scripted planner, keeping the context of every turn."""

    def __init__(self, script):
        super().__init__(script=script)
        self.contexts = []

    async def stream(self, messages, **kw):
        self.contexts.append("\n".join(str(getattr(m, "content", m)) for m in messages))
        async for chunk in super().stream(messages, **kw):
            yield chunk


async def run(monkeypatch, scripts, via):
    """Run one task; the client answers every line ok, with `via` for show lines."""
    decider = FakeDecider({"risk": 0, "step_done": 1.0})
    monkeypatch.setattr("skydive.models.deciders.fake.create", lambda *_: decider)
    planner = Recording(scripts)
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    as_brain_host(monkeypatch, "linux")
    sent = []
    async with client(decider="fake", platform="linux") as (ws, s):
        await send(ws, "ax.elements", **payload(FIELD, SEARCH, SEND))
        await asyncio.sleep(0.05)
        await send(ws, "input.text.append", text="Where is search?")
        async with asyncio.timeout(5):
            while True:
                event = json.loads(await ws.recv())
                kind, data = event["type"], event["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        sent.append(c["line"])
                        shows = c["line"].split()[0] in ("point", "circle", "arrow", "highlight", "clear")
                        observed = {"via": via if shows else "hid-events"}
                        result = dict(cmd_id=c["cmd_id"], at=1, ok=True, observed=observed)
                        await send(ws, "computer.command.results", results=[result])
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    final = data["state"]
                    break
        return sent, planner.contexts, s, final


def test_a_point_that_shows_nothing_is_reported_and_not_sent_again(monkeypatch):
    scripts = [
        'point 44 18 "Search"\n',
        'circle 44 18 20\nsay "It is the search box at the top"\n',
        'done "told the user"\n',
    ]
    sent, contexts, s, final = asyncio.run(run(monkeypatch, scripts, "noop"))
    assert final == "done"
    assert s.no_overlay is True
    # The point went to the client once; the later circle was refused here.
    # (The brain snaps the point to element #1 under it.)
    assert [line for line in sent if line.startswith(("point", "circle"))] == ['point #1 "Search"']
    assert NOT_SHOWN.split(":")[0] in contexts[1] and NO_OVERLAY_HINT in contexts[1]
    assert NO_OVERLAY_HINT in contexts[2]


def test_a_client_with_an_overlay_is_left_alone(monkeypatch):
    scripts = ['point 44 18 "Search"\n', 'done "shown"\n']
    sent, contexts, s, final = asyncio.run(run(monkeypatch, scripts, "overlay"))
    assert final == "done" and s.no_overlay is False
    assert 'point #1 "Search"' in sent
    assert all(NO_OVERLAY_HINT not in c and "not_shown" not in c for c in contexts)


def test_only_an_explicit_noop_counts_as_nothing_shown():
    assert shown_nothing({"ok": True, "observed": {"via": "noop"}})
    for reply in ({"ok": True}, {"observed": {"via": "overlay"}}, {"observed": "noop"}, {"observed": {}}):
        assert not shown_nothing(reply)
