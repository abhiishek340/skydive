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


def test_calls_with_no_arguments_run_nothing_and_are_counted():
    # Seen live: a reply of nothing but `<invoke name="open"></invoke>`, over
    # and over to the token limit, read as 17 bare `open` lines, each rejected.
    w = WrittenCalls()
    out = w.feed('<invoke name="open">\n</invoke>\n\n<invoke name="scroll">\n</invoke>\n') + w.flush()
    assert out.strip() == "" and w.empty == 2
    w = WrittenCalls()
    assert w.feed('<invoke name="done">\n<parameter name="text">ok</parameter>\n</invoke>\n').strip() == 'done "ok"'
    assert w.empty == 0


def test_a_turn_of_empty_calls_gets_one_plain_line_of_feedback():
    script = ['<invoke name="open">\n</invoke>\n' * 5, 'done "x"\n']
    brain, provider, _, _ = make(script, early_done_threshold=None)
    asyncio.run(brain.run("open something"))
    seen = provider.calls[1]["messages"][1].content
    text = seen if isinstance(seen, str) else " ".join(b.get("text", "") for b in seen if isinstance(b, dict))
    assert text.count("tool-call tags") == 1 and "rejected" not in text, text


def test_numbers_for_a_call_with_no_tool_spec_go_bare_and_declared_text_stays_quoted():
    # Seen live: `<invoke name="inspect">` (no inspect tool) read as
    # `inspect "456" "90" "510" "200"`, which the grammar refused.
    text = '<invoke name="inspect">\n<parameter name="x">456</parameter>\n<parameter name="y">90</parameter>\n'
    text += '<parameter name="w">510</parameter>\n<parameter name="h">200</parameter>\n</invoke>\n'
    assert [x for x in lines(text) if x.strip()] == ["inspect 456 90 510 200"]
    typed = '<invoke name="type">\n<parameter name="text">2048</parameter>\n</invoke>\n'
    assert [x for x in lines(typed) if x.strip()] == ['type "2048"']


def _prompt_text(call):
    seen = call["messages"][1].content
    return seen if isinstance(seen, str) else " ".join(b.get("text", "") for b in seen if isinstance(b, dict))


def test_a_turn_of_only_empty_calls_does_not_use_up_the_task_turns():
    # Seen live: 13 of 434 Sonnet turns in a day were tags with nothing in
    # them, so the turn ran nothing but still counted; tasks that needed every
    # turn (Finder, 2048) ran out. Such a turn gives one back, and the model
    # is told the new total.
    empty = '<invoke name="click">\n</invoke>\n'
    brain, provider, _, _ = make([empty, empty, 'done "x"\n'], max_turns=2, early_done_threshold=None)
    result = asyncio.run(brain.run("click something"))
    assert result.status == "done", result
    assert "Turn 3 of 4" in _prompt_text(provider.calls[2])


def test_only_two_empty_turns_a_task_are_given_back():
    empty = '<invoke name="click">\n</invoke>\n'
    brain, provider, _, _ = make([empty] * 4 + ['done "x"\n'], max_turns=1, early_done_threshold=None)
    result = asyncio.run(brain.run("click something"))
    assert result.status == "max_turns" and len(provider.calls) == 3, (result.status, len(provider.calls))


def test_a_bare_value_inside_a_call_is_its_argument():
    # Seen live (Google Flights): `<invoke name="press">`, `#47`, `</invoke>`.
    assert lines('<invoke name="press">\n#47\n</invoke>\n<invoke name="wait">\n2500\n</invoke>\n') == [
        "press #47",
        "wait 2500",
    ]


def test_a_value_written_as_the_parameters_name_is_the_value():
    # Seen live: `<parameter name="#47">` with no value and no closing tag.
    assert lines('<invoke name="press">\n<parameter name="#47">\n</invoke>\n') == ["press #47"]


def test_an_unclosed_parameter_ends_with_its_call():
    # Seen live: it swallowed the next call into one rejected `press "..."` line.
    out = lines(
        '<invoke name="press">\n<parameter name="key">return\n</invoke>\n'
        '<invoke name="wait">\n<parameter name="ms">2000</parameter>\n</invoke>\n'
    )
    assert out == ["press return", "wait 2000"], out
