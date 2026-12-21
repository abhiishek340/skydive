"""InputState (T4.1): the planned pointer, focus and held keys, and where a
held button went down, as one object the planner and dispatcher share."""

from skydive.agent.input_state import InputState, moves_focus
from skydive.control.grammar import Command, parse_line

FIELD = {"role": "AXTextField", "title": "Search"}
BUTTON = {"role": "AXButton", "title": "Delete"}


def line(text: str) -> Command:
    cmd = parse_line(text, width=1280, height=831)
    assert isinstance(cmd, Command), cmd
    return cmd


def test_pointer_follows_pointer_lines():
    s = InputState()
    s.advance(line("move 10 20"), [], False)
    assert s.pointer_at == (10, 20)
    s.advance(line("drag 1 2 30 40"), [], False)
    assert s.pointer_at == (30, 40)
    s.advance(line('type "x"'), [], False)
    assert s.pointer_at == (30, 40)


def test_hold_mouse_records_where_it_presses_once():
    s = InputState()
    s.advance(line("move 5 6"), [], False)
    hold = line("hold mouse")
    s.advance(hold, [], False)
    assert "mouse" in s.planned_held and s.holds_mouse(line("release all"))
    assert s.press_point(hold) == (5, 6)
    assert s.press_point(hold) is None


def test_held_keys_follow_hold_and_release():
    s = InputState()
    s.advance(line("hold shift"), [], False)
    s.advance(line("hold cmd"), [], False)
    assert s.planned_held == {"shift", "cmd"}
    s.advance(line("release shift"), [], False)
    assert s.planned_held == {"cmd"}
    s.advance(line("release all"), [], False)
    assert s.planned_held == set()


def test_focus_stays_on_a_clicked_text_field_but_not_a_button():
    s = InputState()
    s.advance(line("click 10 10"), [FIELD], False)
    assert s.focus == FIELD and s.client_stale
    s.advance(line('type "cats"'), [], False)
    assert s.focus == FIELD  # typing stays in the field
    s.advance(line('type "a\\tb"'), [], False)
    assert s.focus is None  # a Tab may have moved it
    s.advance(line("click 10 10"), [BUTTON], False)
    assert s.focus is None


def test_a_new_turn_starts_from_what_is_held_and_trusts_the_client_again():
    s = InputState(client_stale=True, planned_held={"x"})
    s.new_turn({"shift"})
    assert not s.client_stale and s.planned_held == {"shift"}


def test_take_held_at_forgets_it():
    s = InputState(held_at=(3, 4))
    assert s.take_held_at() == (3, 4) and s.held_at is None


def test_moves_focus():
    assert moves_focus(line("press tab")) and not moves_focus(line("press shift"))
    assert moves_focus(line("hold a")) and not moves_focus(line("hold cmd"))
    assert not moves_focus(line("scroll 1 1 0 10"))
