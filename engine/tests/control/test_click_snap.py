"""Pixel clicks on one listed control run as element lines.

The gate judges a line as the model wrote it. A left click on exactly one
listed control is then sent as `press #N`, and text typed right after it into
that field as `type #N "text"` (Dispatcher._run_as), so the step lands even
while the page moves. Ambiguous clicks, double and right clicks, and clicks
in a local run stay pixel clicks.

No TCP, no model calls, no OS input: the test plays the client.
"""

import asyncio
from types import SimpleNamespace

import pytest
from test_elements import FIELD, RESULT, SEARCH, SEND, H, W, payload
from test_server import frame, send, until
from test_whole_screen_tables import screen_client, screen_payload
from ws_test_server import socket_dir, ws_connection

from skydive.agent.observer import Observer
from skydive.agent.receipt import receipt_lines
from skydive.control.grammar import Command, parse_line
from skydive.gateway.hub import Hub
from skydive.gateway.session import Session
from skydive.models.providers.fake import FakeProvider
from skydive.perception.elements import click_target, parse_table
from skydive.system.clock import ActionTiming
from skydive.system.config import Config
from skydive.system.types import Frame


def test_a_whole_screen_run_clicks_and_types_by_element(monkeypatch):
    # The owner's case: Background, whole screen, Chrome in front, a pixel
    # click on the search field and text typed after it.
    planner = FakeProvider(script=['click 44 18\ntype "white socks"\ndone "typed"\n'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)

    async def run():
        async with screen_client(decider="fake", mode="dry-run") as (ws, s):
            await send(ws, "ax.elements", **screen_payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="search amazon for white socks")
            sent = []
            for _ in range(3):
                c = (await until(ws, "computer.commands"))["cmds"][0]
                sent.append(c)
                if c["line"].startswith("type"):
                    await ws.send(frame(18, "red"))  # the field shows the text
                await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
            await until(ws, "task.updated", state="done")
            assert [c["line"] for c in sent] == ["press #1", 'type #1 "white socks"', 'done "typed"']
            assert sent[0]["element"] == dict(table="t1", n=1) and sent[1]["element"] == dict(table="t1", n=1)
            assert "target" in sent[0]  # the overlay still flies to the field

    asyncio.run(run())


def rows(*els):
    return {e["n"]: {k: v for k, v in e.items() if k != "n"} for e in els}


BUTTON = dict(n=1, role="AXButton", title="Add to Cart", x=100, y=100, w=120, h=40)
LABEL = dict(n=2, role="AXStaticText", value="Add to Cart", x=110, y=110, w=80, h=20)
CARD = dict(n=3, role="AXGroup", label="Product", x=50, y=50, w=400, h=300)
LINK = dict(n=4, role="AXLink", title="Socks", x=50, y=50, w=400, h=300)


def test_a_click_snaps_to_the_one_control_under_it():
    # The button's own text inside it and a card around it do not make it ambiguous.
    assert click_target(rows(BUTTON, LABEL, CARD), 150, 115) == 1
    # A link around the button: the smaller control is the one clicked.
    assert click_target(rows(BUTTON, LINK), 150, 115) == 1
    assert click_target(rows(BUTTON), 10, 10) is None  # on nothing listed
    assert click_target(rows(CARD, LABEL), 150, 115) is None  # no control there


@pytest.mark.parametrize(
    "other",
    [
        dict(n=5, role="AXButton", title="Twin", x=100, y=100, w=120, h=40),  # a second control, same size
        dict(n=5, role="AXButton", title="Overlap", x=150, y=90, w=200, h=40),  # overlaps it in part
        dict(n=5, role="AXStaticText", value="Badge", x=200, y=90, w=60, h=30),  # text spilling over its edge
        dict(n=5, role="AXCell", title="Cell", x=180, y=105, w=30, h=20),  # an actionable row inside it
    ],
)
def test_an_ambiguous_click_stays_a_pixel_click(other):
    assert click_target(rows(BUTTON, other), 205, 110) is None


def test_disabled_controls_rows_and_text_areas_are_not_snapped_to():
    assert click_target(rows(dict(BUTTON, enabled=False)), 150, 115) is None
    for role in ("AXRow", "AXCell", "AXTextArea", "AXComboBox", "AXStaticText"):
        assert click_target(rows(dict(BUTTON, role=role)), 150, 115) is None, role
    for role in ("AXTextField", "AXSearchField", "AXLink", "AXCheckBox", "AXPopUpButton"):
        assert click_target(rows(dict(BUTTON, role=role)), 150, 115) == 1, role


def observer(*els, secure=()):
    t = parse_table(payload(*els))
    return SimpleNamespace(table=t, _in_secure_field=Observer._in_secure_field), t


def test_only_a_left_single_click_outside_password_fields_snaps():
    o, t = observer(FIELD, SEARCH)
    snap = Observer._snap_click(o, parse_line("click 44 18", width=W, height=H))
    assert snap.verb == "el_press" and snap.raw == "press #1" and snap.source == "click 44 18"
    assert snap.args["table"] == "t1" and snap.args["element"] == t.get(1)
    for line in ("click 44 18 right", "rightclick 44 18", "click 44 18 x2", "double 44 18", "move 44 18"):
        cmd = parse_line(line, width=W, height=H)
        assert Observer._snap_click(o, cmd) is cmd, line
    f = Frame(jpeg=b"", width=W, height=H, t=0.0, meta={"secure_rects": [[0, 0, 128, 96]]})
    cmd = parse_line("click 44 18", width=W, height=H)
    assert Observer._snap_click(o, cmd, f) is cmd  # a reported password field there: never an element line
    words = Command("click", {"x": 44, "y": 18, "button": "left", "count": 1, "screen_text": "Search"}, "click 44 18")
    assert Observer._snap_click(o, words) is words
    none = SimpleNamespace(table=None, _in_secure_field=Observer._in_secure_field)
    cmd = parse_line("click 44 18", width=W, height=H)
    assert Observer._snap_click(none, cmd) is cmd


def test_text_after_a_snapped_click_into_a_field_goes_to_that_field():
    o, _ = observer(FIELD, SEARCH)
    pressed = Observer._snap_click(o, parse_line("click 44 18", width=W, height=H))
    typed = Observer._type_into(o, parse_line('type "white socks"'), pressed)
    assert typed.verb == "el_type" and typed.raw == 'type #1 "white socks"' and typed.source == 'type "white socks"'
    # Not after a click on a button, and not without a snapped click.
    button = Observer._snap_click(o, parse_line("click 100 18", width=W, height=H))
    assert button.raw == "press #2"
    plain = parse_line('type "x"')
    assert Observer._type_into(o, plain, button) is plain and Observer._type_into(o, plain, None) is plain


@pytest.mark.parametrize("approved", [False, True])
def test_the_gate_judges_the_click_as_written_and_the_element_line_runs(approved):
    # The gate judges the click as the model wrote it (with the button under
    # the point as its target, as for any pixel click); only an allowed line
    # goes, and it goes as press #3.
    async def run():
        hub = Hub(Config(provider="fake", decider="local", stt="fake:search"))
        with socket_dir() as tmp:
            async with ws_connection(hub.websocket, tmp + "/ws") as ws:
                await send(ws, "session.create", mode="background", modes=["dry-run", "background"], target_app="Fx")
                await until(ws, "session.created")
                await ws.send(frame())
                await send(ws, "media.frame.meta", seq=17, display=7)
                s: Session = next(iter(hub.sessions))
                await s.ring.wait_first()
                await send(ws, "ax.elements", **payload(FIELD, SEARCH, SEND, RESULT))
                await asyncio.sleep(0.05)
                work = asyncio.create_task(s.call("act", lines=["click 19 68"]))
                q = await until(ws, "confirm.request")  # nothing went out before the question
                assert q["summary"] == "click 19 68"  # the line as written, as any pixel click is asked
                await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=approved)
                if approved:
                    c = (await until(ws, "computer.commands"))["cmds"][0]
                    assert c["line"] == "press #3" and c["element"] == dict(table="t1", n=3)
                    await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                    assert (await work)[-1] == "click 19 68 (ok)"
                else:
                    assert "denied" in (await work)[-1]

    asyncio.run(run())


def test_the_receipt_shows_what_ran_and_what_was_written():
    t = ActionTiming(turn=1, index=1, command="press #1", frame_t=0.0)
    t.extra.update(verdict="allow", written="click 44 18")
    plain = ActionTiming(turn=1, index=2, command="click 60 50", frame_t=0.0)
    lines = receipt_lines([t, plain])
    assert lines[0]["line"] == "press #1" and lines[0]["written"] == "click 44 18"
    assert "written" not in lines[1]


def test_a_local_run_never_sends_element_lines_it_cannot_run():
    # `skydive run` posts events itself: its executor refuses `#N`, so a click stays a click.
    from skydive.agent.dispatcher import Dispatcher
    from skydive.control.executor import Executor

    o, _ = observer(FIELD, SEARCH)
    o.executor = Executor.__new__(Executor)
    cmd = parse_line("click 44 18", width=W, height=H)
    t = ActionTiming(turn=1, index=1, command=cmd.raw)
    assert Dispatcher._run_as(o, cmd, None, t, None) is cmd and "written" not in t.extra
