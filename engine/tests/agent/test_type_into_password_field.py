"""Typing into a focused password field asks (CREDENTIALS), whatever the
text looks like. Before, a typed line's target was the focused element only
when the text held a space or line break, so `type "hunter2"` into a focused
password field went through without asking (e2e: macos/scripts/e2e_fixture.sh
secure)."""

from test_brain import make

from skydive.agent.input_state import InputState
from skydive.control.grammar import parse_line
from skydive.perception.elements import parse_table
from skydive.perception.layout import MAX_SECURE_RECTS, checked_secure_rects
from skydive.policy.categories import Category, secure_field
from skydive.system.types import Frame

PASSWORD = {"role": "AXSecureTextField", "title": "Password"}
SEARCH = {"role": "AXTextField", "title": "Search"}


def plan(focus, text):
    brain, *_ = make('done "x"\n')
    brain.client_focus = lambda: focus
    p = brain._plan(parse_line(f'type "{text}"'))
    return brain, p


def test_secure_field_reads_role_and_subrole():
    assert secure_field(PASSWORD)
    assert secure_field({"role": "AXTextField", "subrole": "AXSecureTextField"})
    assert not secure_field(SEARCH)
    assert not secure_field(None)


def test_plain_text_into_a_focused_password_field_targets_it():
    brain, p = plan(PASSWORD, "hunter2")
    assert p["targets"] == [PASSWORD]
    cats = {f.category for f in brain.gate.findings(parse_line('type "hunter2"'), targets=p["targets"])}
    assert Category.CREDENTIALS in cats


def test_plain_text_into_an_ordinary_field_still_has_no_target():
    _, p = plan(SEARCH, "Jev")
    assert p["targets"] == []


def test_spaced_text_targets_the_focused_field_as_before():
    _, p = plan(SEARCH, "Jev Bob")
    assert p["targets"] == [SEARCH]


def test_plain_text_after_a_click_on_no_text_field_asks_until_focus_is_reported():
    """No table lists a password field, so a click on one lands on nothing
    the brain can name: plain text typed after it asks (focus_unknown) until
    a focus report counts (tests/policy/test_gate_password_after_click.py)."""
    brain, *_ = make('done "x"\n')
    brain.client_focus = lambda: None
    brain._plan(parse_line("click 10 10"))
    assert "focus_unknown" not in brain._plan(parse_line('type "cats"'))  # no table: the click names nothing
    brain.table = parse_table(
        dict(table="t1", frame_seq=1, frame=[128, 96], elements=[dict(n=1, x=0, y=60, w=9, h=9, **SEARCH)])
    )
    brain._plan(parse_line("click 10 10"))
    assert brain._plan(parse_line('type "hunter2"'))["focus_unknown"] is True
    brain.input.new_turn(set())
    brain.client_focus = lambda: SEARCH
    assert "focus_unknown" not in brain._plan(parse_line('type "Jev"'))
    assert not brain.input.focus_unnamed  # the report counted


# ------------------------------------- client password-field rects (frame meta)
SECURE_RECTS = [[90, 20, 30, 12]]  # [x, y, w, h] in frame pixels


def rect_frame(rects) -> Frame:
    f = Frame(jpeg=b"", width=128, height=96, t=0.0, seq=17)
    f.meta["secure_rects"] = checked_secure_rects(rects, f.width, f.height)
    return f


def plan_after(clicks: list[str], text: str, rects=SECURE_RECTS) -> dict:
    brain, *_ = make('done "x"\n')
    brain.client_focus = lambda: None
    f = rect_frame(rects)
    for c in clicks:
        brain._plan(parse_line(c), f)
    return brain._plan(parse_line(f'type "{text}"'), f)


def test_a_click_inside_a_reported_password_field_is_itself_unchanged():
    brain, *_ = make('done "x"\n')
    p = brain._plan(parse_line("click 100 30"), rect_frame(SECURE_RECTS))
    assert p["targets"] == [] and "focus_unknown" not in p


def test_plain_and_spaced_text_after_a_click_inside_target_the_password_field():
    brain, *_ = make('done "x"\n')
    for text in ("hunter2", "two words"):
        p = plan_after(["click 100 30"], text)
        assert [secure_field(t) for t in p["targets"]] == [True], p
        cats = {f.category for f in brain.gate.findings(parse_line(f'type "{text}"'), targets=p["targets"])}
        assert Category.CREDENTIALS in cats


def test_a_later_click_outside_leaves_the_password_field():
    p = plan_after(["click 100 30", "click 40 30"], "cats")
    assert p["targets"] == [] and "focus_unknown" not in p


def test_the_right_and_bottom_edges_are_outside():
    assert plan_after(["click 119 31"], "cats")["targets"]
    for c in ("click 120 25", "click 100 32", "click 89 25"):
        assert plan_after([c], "cats")["targets"] == [], c


def test_no_frame_or_no_rects_changes_nothing():
    brain, *_ = make('done "x"\n')
    brain.client_focus = lambda: None
    brain._plan(parse_line("click 100 30"))
    assert brain._plan(parse_line('type "cats"'))["targets"] == []
    assert plan_after(["click 100 30"], "cats", rects=[])["targets"] == []


def test_the_secure_flag_only_counts_for_clicks():
    s = InputState()
    s.advance(parse_line("press down"), [], False, secure=True)
    assert s.focus is None
    s.advance(parse_line("click 1 1"), [], False, secure=True)
    assert secure_field(s.focus) and not s.focus_unnamed


def test_rects_are_clipped_to_the_frame():
    assert checked_secure_rects([[-5, -5, 20, 20], [120, 90, 50, 50]], 128, 96) == [(0, 0, 15, 15), (120, 90, 128, 96)]


def test_junk_rects_are_dropped_not_refused():
    assert checked_secure_rects("junk", 128, 96) == []
    assert checked_secure_rects(None, 128, 96) == []
    rows = [[1, 2, 3, 4], [1, 2, 3], ["1", 2, 3, 4], [1, 2, 3, False], [1.0, 2, 3, 4], [200, 0, 5, 5], [0, 0, -1, 4]]
    assert checked_secure_rects(rows, 128, 96) == [(1, 2, 4, 6)]


def test_at_most_32_rects_are_read():
    assert MAX_SECURE_RECTS == 32
    many = [[i, 0, 1, 1] for i in range(MAX_SECURE_RECTS + 10)]
    assert len(checked_secure_rects(many, 128, 96)) == MAX_SECURE_RECTS
