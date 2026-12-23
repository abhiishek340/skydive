"""A click inside a password field the client reported for the frame
(media.frame.meta `secure_rects`), then plain typed text, asks as
CREDENTIALS in every mode, the whole screen included. Before, on the whole
screen (no element table), `click <password field>` then `type "hunter2"`
in one batch typed the password without asking: no table lists a password
field, and a click with no table names nothing (329a081).

Clicks outside every rectangle change nothing, and junk rectangles are
ignored. Each case runs the real session with the fake planner and a fake
decider scoring every action low; every confirmation is refused. No element
table is sent (the whole screen) unless a case says so. No real model.
Planning: tests/agent/test_type_into_password_field.py.
"""

import asyncio
import json

import pytest
from brain_host import as_brain_host
from test_elements import client, payload
from test_gate_round3 import LOW, SEARCH, STATE, el, run
from test_server import send

from skydive.models.providers.fake import FakeProvider

PASSWORD = [90, 20, 30, 12]  # [x, y, w, h] in the 128 x 96 test frame
INSIDE, EDGE, OUTSIDE = "click 100 30", "double 119 31", "click 40 30"


def asks_credentials(asked: list[str], line: str) -> bool:
    """Asked once, for `line`, as typing into a password field (not as
    unknown focus)."""
    return asked == [f"{line} (into a password field)"]


HIDDEN = "type 7 characters"  # 'type "hunter2"' as a password-field prompt shows it


def test_full_screen_a_click_inside_a_password_field_then_a_word_asks(monkeypatch):
    ran, asked = run(monkeypatch, [], [f'{INSIDE}\ntype "hunter2"\ndone "x"\n'], meta={"secure_rects": [PASSWORD]})
    assert asks_credentials(asked, HIDDEN), asked
    assert INSIDE in ran and 'type "hunter2"' not in ran


def test_full_screen_a_double_click_on_its_last_pixel_asks(monkeypatch):
    ran, asked = run(monkeypatch, [], [f'{EDGE}\ntype "hunter2"\ndone "x"\n'], meta={"secure_rects": [PASSWORD]})
    assert asks_credentials(asked, HIDDEN), asked
    assert EDGE in ran and 'type "hunter2"' not in ran


def test_full_screen_a_click_outside_every_password_field_does_not_ask(monkeypatch):
    ran, asked = run(monkeypatch, [], [f'{OUTSIDE}\ntype "cats"\ndone "x"\n'], meta={"secure_rects": [PASSWORD]})
    assert asked == [] and 'type "cats"' in ran


def test_with_a_table_a_click_inside_asks_as_credentials_not_unknown_focus(monkeypatch):
    ran, asked = run(
        monkeypatch, [SEARCH], [f'{INSIDE}\ntype "hunter2"\ndone "x"\n'], meta={"secure_rects": [PASSWORD]}
    )
    assert asks_credentials(asked, HIDDEN), asked


def test_junk_rectangles_are_ignored_and_the_session_goes_on(monkeypatch):
    junk = [
        "x",
        [90, 20, 30],
        [90, 20, 30, 12, 1],
        [90.5, 20, 30, 12],
        [90, 20, True, 12],
        [90, 20, 0, 12],
        [90, 20, -30, 12],
        [500, 500, 10, 10],  # off the frame
        None,
        {"x": 90},
    ]
    for rects in (junk, {"r": PASSWORD}, "junk"):
        ran, asked = run(monkeypatch, [], [f'{INSIDE}\ntype "cats"\ndone "x"\n'], meta={"secure_rects": rects})
        assert asked == [] and 'type "cats"' in ran, rects


def test_the_session_keeps_the_newest_rects_of_each_frame_clipped():
    async def go():
        async with client() as (ws, s):
            await send(ws, "media.frame.meta", seq=17, display=7, secure_rects=[[100, 90, 50, 50], [1, 1, 0, 0]])
            await asyncio.sleep(0.05)
            f = s.ring.newest()
            assert f.meta["secure_rects"] == [(100, 90, 128, 96)]
            await send(ws, "media.frame.meta", seq=17, display=7, secure_rects=[])  # the field closed
            await asyncio.sleep(0.05)
            assert f.meta["secure_rects"] == []

    asyncio.run(go())


# ------------------------------------- the typed text never reaches the screen
async def every_event(monkeypatch, script, *, meta=None, focus=None, elements=(), approve=False):
    """Every event the brain sends while the fake planner runs `script` once;
    each confirmation answered `approve`."""
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 1.0}))
    planner = FakeProvider(script=[script])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    as_brain_host(monkeypatch, "macos")
    events: list[dict] = []
    async with client(decider="fake", platform="macos") as (ws, _):
        if meta is not None:
            await send(ws, "media.frame.meta", seq=17, display=7, **meta)
        if elements:
            await send(ws, "ax.elements", **payload(*elements))
        if focus is not None:
            await send(ws, "client.state", **STATE, ax_focus=focus)
        await asyncio.sleep(0.05)
        await send(ws, "input.text.append", text="Sign in.")
        async with asyncio.timeout(10):
            while True:
                event = json.loads(await ws.recv())
                events.append(event)
                kind, data = event["type"], event["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                elif kind == "confirm.request":
                    await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=approve)
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    return events


PASSWORD_ASKS = {
    "a click inside a client-reported password field": dict(
        script=f'{INSIDE}\ntype "hunter2"\ndone "x"\n', meta={"secure_rects": [PASSWORD]}, summary=HIDDEN
    ),
    "a focus report of a named password field": dict(
        script='type "hunter2"\ndone "x"\n',
        focus=dict(role="AXSecureTextField", title="Password"),
        summary=HIDDEN,
    ),
    "a listed field named Password": dict(
        script='type #8 "hunter2"\ndone "x"\n',
        elements=[el(8, "AXTextField", "Password", 2, 50, w=60)],
        summary="type #8 7 characters",
    ),
}


@pytest.mark.parametrize("approve", [False, True])
@pytest.mark.parametrize("case", PASSWORD_ASKS)
def test_a_password_field_ask_never_sends_the_typed_text(monkeypatch, case, approve):
    c = dict(PASSWORD_ASKS[case])
    summary = c.pop("summary")
    events = asyncio.run(every_event(monkeypatch, approve=approve, **c))
    asks = [e["data"] for e in events if e["type"] == "confirm.request"]
    assert len(asks) == 1 and asks[0]["summary"].startswith(summary + " ("), asks
    for e in events:
        if e["type"] == "computer.commands" and approve:
            continue  # the approved line itself: the client must type it
        assert "hunter2" not in json.dumps(e), e
    typed = [c["line"] for e in events if e["type"] == "computer.commands" for c in e["data"]["cmds"]]
    assert any("hunter2" in line for line in typed) == approve
