"""Seen live: "open the Eiffel Tower article and tell me how tall it is" ended
as soon as step_done judged the open article done, with no height. A request
for an answer now ends with the planner's own words."""

import asyncio

from test_brain import make


def test_a_question_task_gets_the_planners_answer():
    scripts = ['open "https://en.wikipedia.org/wiki/Eiffel_Tower"\n', 'done "It is 330 m tall."\n']
    brain, provider, _, _ = make(scripts)  # step_done answers 0.9: the shortcut would have ended it
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("Open the Eiffel Tower article and tell me how tall it is"))
    assert len(provider.calls) == 2
    assert "330 m" in result.summary


def test_an_action_task_may_still_end_on_the_screen_check():
    scripts = ['open "TextEdit"\n', 'done "opened"\n']
    brain, provider, _, _ = make(scripts)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("Open TextEdit"))
    assert "step_done" in result.summary  # (the overlapped planner call is made, then dropped)


def test_which_requests_ask_for_an_answer():
    from skydive.agent.runtime import asks_for_answer

    for task in ("tell me how tall it is", "What is on my calendar?", "how many unread emails", "¿cuál es la capital?"):
        assert asks_for_answer(task), task
    for task in ("Send the weekly report", "Open TextEdit and type hello", "search amazon for white socks"):
        assert not asks_for_answer(task), task
