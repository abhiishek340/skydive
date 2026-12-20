"""T3.2: a reply cut off at the output limit never runs its unfinished last line.

`click 40 5` cut from `click 40 512` parses and clicks the wrong place; a cut
`do` of `done` must not end the task. The complete lines before the cut run,
and the task goes on next turn with the model told what happened.
"""

import asyncio

from test_brain import _clicks, make


def run(script, truncated, **cfg):
    brain, provider, backend, _ = make(script, verify_done=False, **cfg)
    provider.truncated = truncated if isinstance(truncated, list) else [truncated]
    result = asyncio.run(brain.run("test"))
    return result, provider, backend


def context(provider, call):
    return provider.calls[call]["messages"][-1].content


def test_cut_off_coordinate_never_clicks_and_the_task_continues():
    result, provider, backend = run(["click 10 20\nclick 40 5", 'done "ok"\n'], [True, False])
    assert [t.command for t in result.timings] == ["click 10 20", 'done "ok"']
    assert _clicks(backend) == 1  # the complete line ran; the cut one did not
    assert result.status == "done" and result.turns == 2
    told = context(provider, 1)
    assert "cut off" in told and "'click 40 5' did not run" in told
    assert "no valid command lines" not in told


def test_cut_off_done_does_not_end_the_task():
    result, provider, _ = run(["do", 'done "ok"\n'], [True, False])
    assert result.turns == 2 and result.status == "done"
    assert [t.command for t in result.timings] == ['done "ok"']
    told = context(provider, 1)
    assert "'do' did not run" in told
    assert "no valid command lines" not in told


def test_uncut_last_line_without_newline_still_runs():
    result, _, backend = run("click 10 20\ndone", False)
    assert [t.command for t in result.timings] == ["click 10 20", "done"]
    assert result.status == "done" and _clicks(backend) == 1


def test_a_cut_reply_that_spoke_first_is_not_a_question_to_the_user():
    result, provider, backend = run(['say "Opening it"\nclick 40 5', 'done "ok"\n'], [True, False])
    assert result.status == "done" and result.turns == 2
    assert _clicks(backend) == 0


def test_cut_at_a_line_break_runs_every_line_and_says_so():
    result, provider, backend = run(["click 10 20\n", 'done "ok"\n'], [True, False])
    assert _clicks(backend) == 1 and result.status == "done"
    told = context(provider, 1)
    assert "cut off" in told and "complete lines ran" in told and "did not run" not in told


def test_text_after_done_is_ignored_without_a_cut_off_note():
    result, provider, _ = run('done "ok"\nclick 40 5', True)
    assert result.status == "done" and result.turns == 1
    assert [t.command for t in result.timings] == ['done "ok"']
    assert len(provider.calls) == 1


def test_a_closing_fence_is_not_an_unfinished_line():
    result, provider, _ = run(["```\nclick 10 20\n```", 'done "ok"\n'], [True, False])
    assert [t.command for t in result.timings] == ["click 10 20", 'done "ok"']
    assert "did not run" not in context(provider, 1)


def test_the_run_log_and_console_keep_only_the_size_of_the_unfinished_line():
    brain, provider, _, _ = make(['type "hunter2-sec', 'done "ok"\n'], verify_done=False)
    provider.truncated = [True, False]
    events, printed = [], []
    original = brain._log

    def capture(kind, **data):
        events.append((kind, data))
        return original(kind, **data)

    brain._log = capture
    brain.print = printed.append
    asyncio.run(brain.run("test"))
    cut = [data for kind, data in events if kind == "truncated"]
    assert cut == [{"turn": 1, "reason": "max_tokens", "output_tokens": None, "dropped_chars": 17}]
    assert not any("hunter2" in line for line in printed)
