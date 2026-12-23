"""Words after a command's arguments are never silently dropped.

Before: "Press Enter to search." ran `press return` and "press delete would remove it"
ran `press delete`. A capitalised sentence is now prose (ignored, like "Type the query
into..."); a lowercase line with extra words is rejected so the model sees why.
"""

import pytest

from skydive.control.grammar import Command, Rejected, parse_line


def parse(line):
    return parse_line(line, width=1000, height=800)


@pytest.mark.parametrize(
    "line",
    [
        "Press Enter to search.",
        "Press Delete to remove the file",
        "Hold Shift while selecting the rows",
        "Release Shift when done",
        "Move 10 20 and then click",
        "Scroll 10 20 0 -3 until the footer shows",
        "Drag 1 2 3 4 to reorder",
    ],
)
def test_capitalised_sentences_are_prose(line):
    assert parse(line) is None


@pytest.mark.parametrize(
    "line",
    [
        "press delete would remove it",
        "press return to submit",
        "hold shift while selecting",
        "release cmd now",
        "hold mouse left now",
        "move 10 20 then click",
        "double 10 20 twice",
        "scroll 10 20 0 -3 slowly",
        "drag 1 2 3 4 carefully",
        "inspect 0 0 10 10 closely",
        "copy 0 0 40 40 as table",
        "wait 500 then press",
    ],
)
def test_extra_words_are_rejected_with_a_reason(line):
    out = parse(line)
    assert isinstance(out, Rejected), out
    assert "unexpected" in out.reason


@pytest.mark.parametrize(
    "line, verb, args",
    [
        ("press return", "press", {"keys": ["return"]}),
        ("press cmd+t", "press", {"keys": ["cmd", "t"]}),
        ("press cmd + shift + t", "press", {"keys": ["cmd", "shift", "t"]}),
        ("Press return", "press", {"keys": ["return"]}),
        ("hold shift", "hold", {"key": "shift", "modifier": True}),
        ("hold mouse right", "hold", {"key": "mouse", "button": "right", "modifier": False}),
        ("release all", "release", {"key": "all"}),
        ("move 10 20", "move", {"x": 10, "y": 20}),
        ("scroll 10 20 0 -3", "scroll", {"x": 10, "y": 20, "dx": 0, "dy": -3}),
        ("drag 1 2 3 4", "drag", {"x1": 1, "y1": 2, "x2": 3, "y2": 4}),
        ("wait 500", "wait", {"ms": 500}),
        ("wait 500 ms", "wait", {"ms": 500}),
        ("click 10 20 right x2", "click", {"x": 10, "y": 20, "button": "right", "count": 2}),
    ],
)
def test_well_formed_lines_still_parse(line, verb, args):
    out = parse(line)
    assert isinstance(out, Command), out
    assert out.verb == verb and out.args == args


@pytest.mark.parametrize(
    "line",
    [
        'type "hunter2" and press return',
        'type "a" "b"',
        'say "done" now',
        'open "Safari" please',
        'note "first" "second"',
        'done "saved" and closed',
        "type 'hello' world",
    ],
)
def test_words_after_quoted_text_are_rejected(line):
    """Before: these typed (or said, opened, noted) the quotes and the words."""
    out = parse(line)
    assert isinstance(out, Rejected), out
    assert "unexpected words after the quoted text" in out.reason


@pytest.mark.parametrize("line", ['Type "hello" into the search box', 'Say "hi" "there"', 'Open "Safari" first'])
def test_capitalised_sentence_with_quoted_words_is_prose(line):
    assert parse(line) is None


@pytest.mark.parametrize(
    "line, verb, text",
    [
        ('type "hunter2"', "type", "hunter2"),
        ("type hello world", "type", "hello world"),
        ('type: "x"', "type", "x"),
        ('type "a \\"b\\" c"', "type", 'a "b" c'),
        ("say 'don't stop'", "say", "don't stop"),
        ("open Safari", "open", "Safari"),
        ('open "Google Chrome"', "open", "Google Chrome"),
        ('done "Opened it."', "done", "Opened it."),
        ("note remember the tab", "note", "remember the tab"),
    ],
)
def test_one_quoted_token_or_unquoted_text_still_parses(line, verb, text):
    out = parse(line)
    assert isinstance(out, Command), out
    assert out.verb == verb and out.args == {"text": text}


class _AnyElement:
    table = None

    def get(self, n):
        return {"role": "AXTextField"}  # `type #N` takes it: only the line's shape is tested


@pytest.mark.parametrize(
    "line",
    [
        'type #2 "a" "b"',
        'type #2 "hunter2" and press "return"',
        'point 10 20 "Save" or "Cancel"',
        'point #3 "Save" "Cancel"',
        'task add "first" then more',
    ],
)
def test_words_after_a_quoted_element_text_label_or_task_are_rejected(line):
    """Before: `type #2 "a" "b"` typed `a" "b` into the field and a label showed `Save" or "Cancel`."""
    out = parse_line(line, width=1000, height=800, elements=_AnyElement())
    assert isinstance(out, Rejected), out


@pytest.mark.parametrize(
    "line, text",
    [('type #2 "a \\"b\\""', 'a "b"'), ("type #2 'don't'", "don't"), ('task add "a" ', "a")],
)
def test_one_quoted_element_text_or_task_still_parses(line, text):
    out = parse_line(line, width=1000, height=800, elements=_AnyElement())
    assert isinstance(out, Command), out
    assert out.args["text"] == text
