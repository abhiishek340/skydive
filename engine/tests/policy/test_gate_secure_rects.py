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

from test_elements import client
from test_gate_round3 import SEARCH, run
from test_server import send

PASSWORD = [90, 20, 30, 12]  # [x, y, w, h] in the 128 x 96 test frame
INSIDE, EDGE, OUTSIDE = "click 100 30", "double 119 31", "click 40 30"


def asks_credentials(asked: list[str], line: str) -> bool:
    """Asked once, for `line`, as typing into a password field (not as
    unknown focus)."""
    return asked == [f"{line} (into a password field)"]


def test_full_screen_a_click_inside_a_password_field_then_a_word_asks(monkeypatch):
    ran, asked = run(monkeypatch, [], [f'{INSIDE}\ntype "hunter2"\ndone "x"\n'], meta={"secure_rects": [PASSWORD]})
    assert asks_credentials(asked, 'type "hunter2"'), asked
    assert INSIDE in ran and 'type "hunter2"' not in ran


def test_full_screen_a_double_click_on_its_last_pixel_asks(monkeypatch):
    ran, asked = run(monkeypatch, [], [f'{EDGE}\ntype "hunter2"\ndone "x"\n'], meta={"secure_rects": [PASSWORD]})
    assert asks_credentials(asked, 'type "hunter2"'), asked
    assert EDGE in ran and 'type "hunter2"' not in ran


def test_full_screen_a_click_outside_every_password_field_does_not_ask(monkeypatch):
    ran, asked = run(monkeypatch, [], [f'{OUTSIDE}\ntype "cats"\ndone "x"\n'], meta={"secure_rects": [PASSWORD]})
    assert asked == [] and 'type "cats"' in ran


def test_with_a_table_a_click_inside_asks_as_credentials_not_unknown_focus(monkeypatch):
    ran, asked = run(
        monkeypatch, [SEARCH], [f'{INSIDE}\ntype "hunter2"\ndone "x"\n'], meta={"secure_rects": [PASSWORD]}
    )
    assert asks_credentials(asked, 'type "hunter2"'), asked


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
