"""client.state is a whole report of the client's state, not a patch
(spec/skydive-protocol.v1.json ClientState: "Sent on change", `held` and
`pointer` always present, an optional field absent when there is nothing to
say). Each report replaces the one before: a field the report leaves out is
unknown or none, never the earlier report's value. Above all `frontmost_app`:
in Private mode a client that stops naming the target (another app came in
front) must never leave the brain believing the target is still in front, or
the Private Drive Insert check and the never-touch rule for clients without
the list would let input through. `drive_consent` is a setting the client
changes, not screen state: a report without it leaves consent as it was."""

import asyncio

import pytest
from test_server import client, send

from skydive.control.grammar import parse_line
from skydive.gateway.schedules import refusal
from skydive.gateway.session import Session
from skydive.gateway.wire import WireGate
from skydive.models.deciders.fake import FakeDecider
from skydive.system.config import Config

POINTER = {"x": 1, "y": 1}


def new_session(**cfg):
    return Session(Config(provider="fake:demo", **cfg), None)


def report(s, **fields):
    asyncio.run(s._on_client_state({"held": [], "pointer": POINTER, **fields}, "client.state"))


def test_a_report_without_frontmost_app_forgets_the_earlier_one():
    s = new_session()
    report(s, frontmost_app="Notes")
    assert s.state["frontmost_app"] == "Notes"
    report(s)  # the macOS client left the key out: the target is no longer in front
    assert s.state.get("frontmost_app") is None
    report(s, frontmost_app="Notes")
    report(s, frontmost_app=None)  # an explicit null says the same
    assert s.state.get("frontmost_app") is None


def test_a_report_without_screen_locked_means_the_screen_is_unlocked():
    """The macOS client sends `screen_locked` only while locked: after an
    unlock, scheduled runs must not stay refused for the rest of the session."""
    s = new_session()
    report(s, screen_locked=True)
    assert refusal(s.state, 100.0, 100.0) == "the screen is locked"
    report(s)
    assert refusal(s.state, 100.0, 100.0) == ""


def test_every_optional_field_left_out_is_gone():
    s = new_session()
    report(
        s,
        frontmost_app="Notes",
        screen_locked=True,
        window_title="Chat with Anna",
        ax_focus={"role": "AXTextArea", "title": "Message"},
    )
    assert {"frontmost_app", "screen_locked", "window_title", "ax_focus"} <= set(s.state)
    report(s, held=["shift"], pointer={"x": 5, "y": 6})
    assert s.state == {"held": ["shift"], "pointer": {"x": 5, "y": 6}}


def test_a_report_without_drive_consent_keeps_the_consent():
    s = new_session()
    s.consent = True
    report(s, frontmost_app="Notes")
    assert s.consent is True
    report(s, drive_consent=False)
    assert s.consent is False
    report(s)
    assert s.consent is False
    assert "drive_consent" not in s.state or s.state["drive_consent"] is False


def private_drive_gate(s):
    s.target_app = "gedit"
    s.platform = "linux"
    s.cfg.never_touch = ["keepassxc"]
    s.session_mode = "drive"
    return WireGate(s, FakeDecider({"risk": 0}))


@pytest.mark.parametrize("left", [{}, {"frontmost_app": None}])
def test_the_never_touch_rule_sees_the_target_leave_the_front(monkeypatch, left):
    from brain_host import as_brain_host

    as_brain_host(monkeypatch, "linux")
    s = new_session()
    g = private_drive_gate(s)
    report(s, frontmost_app="gedit")
    assert g.never_touch_rule(parse_line('type "hello"', width=1000, height=800)) == ""
    report(s, **left)
    assert "not known to be in front" in g.never_touch_rule(parse_line('type "hello"', width=1000, height=800))


def test_private_drive_insert_is_refused_once_the_target_left_the_front():
    """The brain's own check before a Private Drive Insert: the client's last
    report must name the shared app. A report that leaves the name out (the
    macOS client did, while another app was in front) is not one that does."""

    async def run():
        async with client("drive", target_app="Notes", drive_consent=True) as (ws, s):
            await send(ws, "client.state", held=[], frontmost_app="Notes", pointer=POINTER)
            await send(ws, "client.state", held=[], pointer={"x": 400, "y": 400})  # another app came in front
            await asyncio.sleep(0.05)
            assert s.state.get("frontmost_app") is None
            events = []

            async def emit(kind, **data):
                events.append((kind, data))

            s.emit = emit
            assert await s.insert_answer("hello") is None
            assert ("error", {"code": "insert", "message": events[0][1]["message"]}) == events[0]
            assert "switch to it first" in events[0][1]["message"]
            assert not s.acted

    asyncio.run(run())
