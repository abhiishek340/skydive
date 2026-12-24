"""Element tables on the whole screen.

On the whole screen (no target app) a client that declares
`ax.elements.screen` sends the frontmost app's table, naming the app. The
brain takes it, shows the app's name with it, refuses one of a never-touch
app, and never sends a `#N` written against another app's table.

No TCP, no model calls, no OS input: the test plays the client.
"""

import asyncio
from contextlib import asynccontextmanager

import pytest
from test_elements import FIELD, SEARCH, SEND, payload
from test_server import frame, send, until
from ws_test_server import socket_dir, ws_connection

from skydive.control.grammar import parse_line
from skydive.gateway.hub import Hub
from skydive.gateway.wire import WireSink
from skydive.models.providers.fake import FakeProvider
from skydive.perception.elements import ElementStore, parse_table
from skydive.system.config import Config

CHROME = dict(app="Google Chrome", bundle_id="com.google.Chrome", pid=501)
MAIL = dict(app="Mail", bundle_id="com.apple.mail", pid=602)


def screen_payload(*els, owner=CHROME, **kw):
    return dict(payload(*els, **kw), **owner)


@asynccontextmanager
async def screen_client(
    caps=("ax.elements", "ax.elements.screen", "never_touch"), never_touch=(), decider="local", mode="background"
):
    """A whole-screen client (no target app, capture "screen"). A scripted
    model acts only in Dry Run there (`Session.scripted_ok`): the runs below
    use it, and the client still gets every line."""
    hub = Hub(Config(provider="fake", decider=decider, stt="fake:search", never_touch=list(never_touch)))
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(
                ws,
                "session.create",
                mode=mode,
                modes=["dry-run", "background", "drive"],
                capture="screen",
                capabilities=list(caps),
            )
            await until(ws, "session.created")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            yield ws, s


# ------------------------------------------------------- whole-screen tables
def test_a_whole_screen_client_sends_the_frontmost_apps_table():
    async def run():
        async with screen_client() as (ws, s):
            assert s.elements.expected  # its first table is waited for
            await send(ws, "ax.elements", **screen_payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            t = s.elements.latest
            assert t is not None and (t.app, t.bundle_id, t.pid) == ("Google Chrome", "com.google.Chrome", 501)
            assert t.get(1)["placeholder"] == "Search"

    asyncio.run(run())


def test_without_the_capability_no_whole_screen_table_is_taken():
    async def run():
        async with screen_client(caps=("ax.elements", "never_touch")) as (ws, s):
            assert not s.elements.expected  # an older client: no first-table wait
            await send(ws, "ax.elements", **screen_payload(FIELD))
            assert await until(ws, "error")
            assert s.elements.latest is None

    asyncio.run(run())


def test_a_whole_screen_table_names_its_app_unless_it_is_empty():
    async def run():
        async with screen_client() as (ws, s):
            await send(ws, "ax.elements", **payload(FIELD))  # rows, no app
            assert await until(ws, "error")
            assert s.elements.latest is None
            await send(ws, "ax.elements", **screen_payload(FIELD))
            await send(ws, "ax.elements", **payload(table="t2"))  # nothing readable in front: no app, no rows
            await asyncio.sleep(0.05)
            assert s.elements.latest.table == "t2" and len(s.elements.latest) == 0

    asyncio.run(run())


@pytest.mark.parametrize(
    "owner", [dict(app="Bank", pid=700), dict(app="Banking", bundle_id="com.example.bank", pid=701)]
)
def test_a_never_touch_apps_table_is_refused_and_drops_the_last(owner):
    async def run():
        async with screen_client(never_touch=["Bank", "com.example.bank"]) as (ws, s):
            await send(ws, "ax.elements", **screen_payload(FIELD))
            await asyncio.sleep(0.05)
            assert s.elements.latest is not None
            await send(ws, "ax.elements", **screen_payload(SEND, owner=owner, table="t2"))
            assert await until(ws, "error")
            assert s.elements.latest is None  # none of it reaches a model, and no older #N stands

    asyncio.run(run())


def test_a_line_against_the_old_apps_table_is_never_sent():
    async def run():
        async with screen_client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **screen_payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            chrome = s.elements.latest
            cmd = parse_line("press #2", elements=chrome)  # planned while Chrome was in front
            await send(ws, "ax.elements", **screen_payload(SEND, owner=MAIL, table="t2"))  # Mail comes forward
            await asyncio.sleep(0.05)
            s.cmd_id = "c_test"
            res = await WireSink(s).execute(cmd, s.ring.newest())
            assert res.error == "stale_target"
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(until(ws, "computer.commands"), 0.3)  # nothing went to the client
            # A line against Mail's own table still goes out.
            assert not s.elements.switched("t2")

    asyncio.run(run())


def test_the_store_knows_which_app_each_table_came_from():
    store = ElementStore()
    store.put(parse_table(screen_payload(FIELD, table="t1")))
    store.put(parse_table(screen_payload(FIELD, table="t2")))
    assert not store.switched("t1") and not store.switched("t2")  # same app: an older table still holds
    store.put(parse_table(screen_payload(FIELD, owner=MAIL, table="t3")))
    assert store.switched("t1") and store.switched("t2") and not store.switched("t3")
    assert store.switched("t0")  # unknown, while the newest names an app
    target = ElementStore()
    target.put(parse_table(payload(FIELD, table="a")))
    target.put(parse_table(payload(FIELD, table="b")))
    assert not target.switched("a")  # target-app tables name no app: unchanged behaviour
    with pytest.raises(ValueError):
        parse_table(screen_payload(FIELD, owner=dict(app="X", pid=0)))


def test_the_planner_sees_whose_table_it_is(monkeypatch):
    planner = FakeProvider(script=['done "looked"\n'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)

    async def run():
        async with screen_client(decider="fake", mode="dry-run") as (ws, s):
            await send(ws, "ax.elements", **screen_payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="look at the search box")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
            await until(ws, "task.updated", state="done")
            context = planner.calls[0]["messages"][1].content
            assert 'Elements of "Google Chrome", the app in front (accessibility' in context
            assert '#1 textfield "Search"' in context

    asyncio.run(run())
