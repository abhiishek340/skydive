"""Typed text after a click or Tab that leaves focus unnamed asks: the field
may be a password field. No element table lists one (the clients never read
or list secure fields), so a click on a password field lands on nothing the
brain can name. Before, `click <password field>` then `type "hunter2"` in one
batch typed the password without asking: the client's focus report only
counts after a line that moved focus has run, and plain text had no target.

Each case runs the real session with the fake planner and a fake decider
scoring every action low; every confirmation is refused. No real model.
"""

import asyncio

from test_gate_round3 import SEARCH, STATE, el, lag, run
from test_server import send

from skydive.agent.input_state import InputState, unnames_focus
from skydive.control.grammar import Command, parse_line

UNKNOWN = "(SkyDive cannot tell what has focus)"
SECURE = dict(role="AXSecureTextField", title="Password")
EMPTY = "click 100 30"  # where the unlisted password field is: no element of the table
OK = el(6, "AXButton", "Next", 60, 80, w=30)


def test_a_click_then_a_password_in_one_batch_asks(monkeypatch):
    ran, asked = run(monkeypatch, [SEARCH], [f'{EMPTY}\ntype "hunter2"\ndone "x"\n'])
    assert asked == [f'type "hunter2" {UNKNOWN}'], asked
    assert EMPTY in ran and 'type "hunter2"' not in ran


def test_a_double_click_then_a_password_in_one_batch_asks(monkeypatch):
    ran, asked = run(monkeypatch, [SEARCH], ['double 100 30\ntype "hunter2"\ndone "x"\n'])
    assert asked == [f'type "hunter2" {UNKNOWN}'] and 'type "hunter2"' not in ran


def test_full_screen_with_no_table_a_click_then_a_word_does_not_ask(monkeypatch):
    """No element table (the whole screen): a click names nothing anyway, so
    it does not count. Plain text goes through as before; spaced text after
    it still asks, as it always did."""
    ran, asked = run(monkeypatch, [], [f'{EMPTY}\ntype "cats"\ndone "x"\n'])
    assert asked == [] and 'type "cats"' in ran
    ran, asked = run(monkeypatch, [], [f'{EMPTY}\ntype "two cats"\ndone "x"\n'])
    assert asked == [f'type "two cats" {UNKNOWN}'] and 'type "two cats"' not in ran


def test_full_screen_a_tab_then_a_password_still_asks(monkeypatch):
    ran, asked = run(monkeypatch, [], [f'{EMPTY}\npress tab\ntype "hunter2"\ndone "x"\n'])
    assert asked == [f'type "hunter2" {UNKNOWN}'] and 'type "hunter2"' not in ran


def test_with_a_table_a_click_on_a_listed_button_then_typing_asks(monkeypatch):
    # Off any listed text field: focus is not named.
    ran, asked = run(monkeypatch, [SEARCH, OK], [f'click {OK["x"] + 2} {OK["y"] + 2}\ntype "hunter2"\ndone "x"\n'])
    assert asked == [f'type "hunter2" {UNKNOWN}'], asked


def test_a_click_on_a_listed_text_field_then_typing_does_not_ask(monkeypatch):
    ran, asked = run(monkeypatch, [SEARCH], ['click 10 54\ntype "Jev"\ndone "x"\n'])
    assert asked == [] and 'type #3 "Jev"' in ran  # sent as element lines (Dispatcher._run_as)


def test_a_tab_then_a_password_in_one_batch_asks(monkeypatch):
    ran, asked = run(monkeypatch, [SEARCH], ['type #3 "bob"\npress tab\ntype "hunter2"\ndone "x"\n'])
    assert asked == [f'type "hunter2" {UNKNOWN}'], asked
    assert "press tab" in ran and 'type "hunter2"' not in ran


def test_text_after_a_typed_tab_on_the_same_line_asks(monkeypatch):
    ran, asked = run(monkeypatch, [SEARCH], ['type #3 "bob\\thunter2"\ndone "x"\n'])
    assert len(asked) == 1 and asked[0].endswith(UNKNOWN), asked
    assert not any(line.startswith("type #3") for line in ran)


def test_a_typed_tab_at_the_end_of_a_line_alone_does_not_ask(monkeypatch):
    ran, asked = run(monkeypatch, [SEARCH], ['type #3 "bob\\t"\ndone "x"\n'])
    assert asked == [] and any(line.startswith("type #3") for line in ran)


def test_a_fresh_report_of_a_password_field_asks_in_the_next_turn(monkeypatch):
    """The batch split by turns: the type is checked once focus is reported."""
    lag(monkeypatch)

    async def report_secure(ws, c, ran):
        if c["line"] == EMPTY:
            await asyncio.sleep(0.05)  # after the server noted the focus move
            await send_state(ws, dict(SECURE, after_cmd=c["cmd_id"]))

    ran, asked = run(
        monkeypatch,
        [SEARCH],
        [f"{EMPTY}\n", 'type "hunter2"\ndone "x"\n'],
        on_cmd=report_secure,
        step_done=0.0,
        delay_s=0.05,
    )
    # It asks because the report names a password field, and never shows the text.
    assert asked == ["type 7 characters (into a password field)"], asked
    assert 'type "hunter2"' not in ran


def test_a_fresh_report_of_an_ordinary_field_lets_the_next_turn_type(monkeypatch):
    lag(monkeypatch)

    async def report_field(ws, c, ran):
        if c["line"] == EMPTY:
            await asyncio.sleep(0.05)
            await send_state(ws, dict(role="AXTextField", title="Name", after_cmd=c["cmd_id"]))

    ran, asked = run(
        monkeypatch,
        [SEARCH],
        [f"{EMPTY}\n", 'type "Jev"\ndone "x"\n'],
        on_cmd=report_field,
        step_done=0.0,
        delay_s=0.05,
        until_ran='type "Jev"',
    )
    assert asked == [] and 'type "Jev"' in ran


def test_with_no_focus_report_the_next_turn_still_asks(monkeypatch):
    # The Rust clients never send a focus report.
    ran, asked = run(monkeypatch, [SEARCH], [f"{EMPTY}\n", 'type "hunter2"\ndone "x"\n'], step_done=0.0, delay_s=0.05)
    assert asked == [f'type "hunter2" {UNKNOWN}'] and 'type "hunter2"' not in ran


async def send_state(ws, focus):
    await send(ws, "client.state", **STATE, ax_focus=focus)


# ------------------------------------------------ the planned state


def line(text):
    return parse_line(text, width=128, height=96)


FIELD = dict(role="AXTextField", title="Name")
BUTTON = dict(role="AXButton", title="OK")


def test_unnames_focus():
    assert unnames_focus(line("click 10 10"), listed=True) and unnames_focus(line("double 10 10"), listed=True)
    assert not unnames_focus(line("click 10 10")) and not unnames_focus(line("double 10 10"))  # no table
    assert unnames_focus(line("press tab")) and unnames_focus(line("press shift+tab"))
    assert unnames_focus(line('type "a\\tb"'))
    assert not unnames_focus(line('type "ab"'))
    assert not unnames_focus(line("press cmd+l")) and not unnames_focus(line('open "Notes"'))


def test_a_click_on_no_text_field_unnames_focus_until_one_is_named():
    s = InputState()
    s.advance(line("click 10 10"), [], False)
    assert s.focus is None and not s.focus_unnamed  # no table: the click names nothing anyway
    s.advance(line("click 10 10"), [], False, listed=True)
    assert s.focus is None and s.focus_unnamed
    s.advance(line("press cmd+l"), [], False)  # another move does not name it
    assert s.focus_unnamed
    s.advance(line("click 10 10"), [FIELD], False, listed=True)
    assert s.focus == FIELD and not s.focus_unnamed
    s.advance(line("click 10 10"), [BUTTON], False, listed=True)
    assert s.focus is None and s.focus_unnamed
    s.new_turn(set())
    assert s.focus_unnamed  # until a focus report counts or focus is named


def test_el_focus_names_focus_again():
    s = InputState(focus_unnamed=True)
    s.advance(Command("el_focus", {"el": 3, "element": FIELD, "table": "t1"}, "focus #3", 0), [], False)
    assert s.focus == FIELD and not s.focus_unnamed
