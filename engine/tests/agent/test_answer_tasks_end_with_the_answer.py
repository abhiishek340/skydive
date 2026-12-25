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
    # (the overlapped planner call is made, then dropped) The user reads plain words.
    assert result.summary == "Done (checked on the screen): Open TextEdit"


def test_which_requests_ask_for_an_answer():
    from skydive.agent.runtime import asks_for_answer

    for task in ("tell me how tall it is", "What is on my calendar?", "how many unread emails", "¿cuál es la capital?"):
        assert asks_for_answer(task), task
    for task in ("Send the weekly report", "Open TextEdit and type hello", "search amazon for white socks"):
        assert not asks_for_answer(task), task


def test_an_answer_given_in_a_reading_turn_ends_the_question_task():
    # Seen live: Google Maps showed 39 min, the planner answered and wrote done,
    # step_done refused it, and the run read the same page three more times.
    from skydive.models.deciders.fake import FakeDecider

    scripts = ['open "https://maps.example/dir"\n', 'answer "39 min"\ndone "It is 39 min."\n', 'done "again"\n']
    brain, provider, _, _ = make(scripts, decider=FakeDecider({"risk": 0, "step_done": 0.1}), max_turns=3)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("What is the driving time from Salt Lake City to Park City?"))
    assert result.status == "done" and "39 min" in result.summary
    assert len(provider.calls) == 2


def test_an_action_tasks_done_is_still_checked_on_screen():
    from skydive.models.deciders.fake import FakeDecider

    scripts = ['click 10 10\ndone "clicked"\n', 'done "clicked"\n']
    brain, provider, _, _ = make(scripts, decider=FakeDecider({"risk": 0, "step_done": 0.1}), max_turns=2)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("Press the blue button"))
    assert result.status != "done"
