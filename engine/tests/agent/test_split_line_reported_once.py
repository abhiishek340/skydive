"""A typing line the planner splits (`type "alpha\\nbeta\\ngamma"` read as a
type line per line with press return between them) is reported back to the
model once, as it wrote it. Seen live: each piece reported the whole line, so
the next turn read the text as typed three times, selected all and typed it
again, every time."""

import asyncio

from test_brain import make

from skydive.control.grammar import Command, LineParser


def pieces(line):
    p = LineParser(split_enter=True)
    return [c for c in p.feed(line) + p.flush() if isinstance(c, Command)]


def test_each_piece_knows_how_many_pieces_of_its_line_follow():
    cmds = pieces('type "alpha\\nbeta\\ngamma"')
    assert [c.rest for c in cmds] == [4, 3, 2, 1, 0]
    assert {c.as_written for c in cmds} == {'type "alpha\\nbeta\\ngamma"'}
    assert pieces("click 1 2")[0].rest == 0


def test_the_next_turn_sees_the_split_line_once():
    line = 'type "alpha\\nbeta\\ngamma"'
    brain, provider, _backend, _ = make([line + "\n", 'done "typed"\n'])
    result = asyncio.run(brain.run("type three words"))
    assert result.status == "done"
    ran = [t.command for t in result.timings if not t.command.startswith("done")]
    assert ran == ['type "alpha"', "press return", 'type "beta"', "press return", 'type "gamma"']
    seen = provider.calls[1]["messages"][1].content
    text = seen if isinstance(seen, str) else " ".join(b.get("text", "") for b in seen if isinstance(b, dict))
    assert text.count("alpha") == 1, text
    assert "press return" not in text
