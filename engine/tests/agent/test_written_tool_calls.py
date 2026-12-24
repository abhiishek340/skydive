"""A command the model writes as a function call (`<invoke name="open">` and
`<parameter>` tags in its text) runs as the command line it stands for.

Seen live with Claude Sonnet 5.5 planning, no tools offered: about one turn in
twelve came back as such tags, so the turn ran nothing and the task lost it
(three times in one task). The line it becomes is parsed, checked by the
safety gate and run like any line the model wrote."""

import asyncio

from test_brain import make

from skydive.agent.tools import WrittenCalls


def lines(*chunks):
    w = WrittenCalls()
    out = "".join(w.feed(c) for c in chunks) + w.flush()
    return out.splitlines()


def test_a_written_call_becomes_its_command_line():
    text = '\n<invoke name="scroll">\n<parameter name="x">640</parameter>\n<parameter name="y">600</parameter>\n'
    text += '<parameter name="dx">0</parameter>\n<parameter name="dy">700</parameter>\n</invoke>\n'
    assert [x for x in lines(text) if x.strip()] == ["scroll 640 600 0 700"]


def test_a_lone_parameter_under_another_name_fills_the_tools_only_one():
    text = '<invoke name="open">\n<parameter name="app">Safari</parameter>\n</invoke>\n'
    assert [x for x in lines(text) if x.strip()] == ['open "Safari"']


def test_split_across_chunks_and_mixed_with_lines():
    chunks = [
        "click 10 20\n<inv",
        'oke name="type">\n<parameter name="te',
        'xt">hello there</parameter>\n</in',
        "voke>\nwait 500\n",
    ]
    assert [x for x in lines(*chunks) if x.strip()] == ["click 10 20", 'type "hello there"', "wait 500"]


def test_text_over_several_lines_keeps_its_line_breaks():
    text = '<invoke name="type">\n<parameter name="text">one\ntwo</parameter>\n</invoke>\n'
    assert [x for x in lines(text) if x.strip()] == ['type "one\\ntwo"']


def test_stray_tags_and_cut_off_calls_run_nothing():
    stray = '<parameter name="ms">0</parameter>\n</invoke>\n<function_calls>\n</function_calls>\n'
    assert [x for x in lines(stray) if x.strip()] == []
    cut = '<invoke name="click">\n<parameter name="x">5</parameter>\n'
    assert [x for x in lines(cut) if x.strip()] == []


def test_ordinary_text_passes_untouched():
    text = 'open "https://example.com"\nI will look at <b>this</b> next\n'
    assert lines(text) == ['open "https://example.com"', "I will look at <b>this</b> next"]


def test_a_turn_written_as_calls_runs_its_commands():
    script = '<invoke name="wait">\n<parameter name="ms">100</parameter>\n</invoke>\n<invoke name="done">\n'
    script += '<parameter name="text">waited</parameter>\n</invoke>\n'
    brain, _, _, _ = make(script)
    result = asyncio.run(brain.run("wait a moment"))
    assert [t.command for t in result.timings] == ["wait 100", 'done "waited"']
