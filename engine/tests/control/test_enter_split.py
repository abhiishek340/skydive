"""`type "text\\n"` is one line of text then Enter: read as type + press return,
so the gate judges the Return itself instead of asking about "multiline text"
(seen live: typing a URL into Chrome's address bar asked every time)."""

import pytest
from brain_host import as_brain_host

from skydive.control.grammar import Command, LineParser
from skydive.policy.gate import SafetyGate


def parse_all(text):
    p = LineParser(split_enter=True)  # as the planner reads model lines
    return p.feed(text) + p.flush()


def test_the_shared_parser_keeps_the_line_whole():
    p = LineParser()
    assert [c.raw for c in p.feed('type "q\\n"') + p.flush()] == ['type "q\\n"']


def lines(text):
    return [c.raw for c in parse_all(text) if isinstance(c, Command)]


@pytest.mark.parametrize(
    ("written", "typed"),
    [('type "amazon.com\\n"', "amazon.com"), ('write "hi\\n"', "hi")],
)
def test_one_line_then_enter_becomes_type_and_return(written, typed):
    cmds = [c for c in parse_all(written) if isinstance(c, Command)]
    assert [c.verb for c in cmds] == ["type", "press"]
    assert cmds[0].args["text"] == typed and cmds[1].raw == "press return"
    assert cmds[0].as_written == written  # the model is shown what it wrote
    assert [c.index for c in cmds] == [0, 1]


@pytest.mark.parametrize(
    "written", ['type "a\\nb"', 'type "a\\nb\\n"', 'type "\\n"', 'type "hello"', 'type "a\u2028\\n"']
)
def test_other_text_is_left_whole(written):
    assert len(lines(written)) == 1


def test_later_lines_keep_counting_after_a_split():
    cmds = [c for c in parse_all('type "q\\n"\nwait 500') if isinstance(c, Command)]
    assert [(c.raw, c.index) for c in cmds] == [('type "q"', 0), ("press return", 1), ("wait 500", 2)]


def test_the_split_text_no_longer_trips_the_multiline_floor_but_the_whole_text_does(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    g = SafetyGate(platform="macos")
    typed, _enter = [c for c in parse_all('type "amazon.com\\n"') if isinstance(c, Command)]
    assert g.rule_check(typed) is None
    whole = next(c for c in parse_all('type "line one\\nline two"') if isinstance(c, Command))
    assert g.rule_check(whole).reason == "multiline text presses Return"


def test_typing_into_a_listed_field_then_enter_is_split_too():
    # Seen live: `type #150 "2048\n"` asked "multiline text presses Return".
    import skydive.policy  # noqa: F401  (loads before perception: a known import cycle)
    from skydive.perception.elements import parse_table

    t = parse_table(
        dict(table="t", frame_seq=1, frame=[100, 100], elements=[dict(n=150, role="AXTextField", x=1, y=1, w=20, h=5)])
    )
    p = LineParser(width=100, height=100, elements=t, split_enter=True)
    cmds = [c for c in p.feed('type #150 "abc\\n"') + p.flush() if isinstance(c, Command)]
    assert [(c.verb, c.raw) for c in cmds] == [("el_type", 'type #150 "abc"'), ("press", "press return")]
    assert cmds[0].args["el"] == 150 and cmds[0].args["text"] == "abc"
