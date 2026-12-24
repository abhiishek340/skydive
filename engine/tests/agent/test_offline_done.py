"""B-P10, T3.9: the offline decider never reports a task as verified done.

It cannot look at a screenshot. Its step_done answer used to be 0.5, which
met the done threshold (0.5), so with no decider key every done the model
wrote was reported as verified, and an early check at a threshold of 0.5 could
end a task after any acting turn. It now gives no verdict: the planner reports
done as unverified, does not repeat work that may have succeeded, and an
early check never ends a task.

No model, network or OS input: a scripted planner and the recording backend.
"""

import asyncio

from test_brain import _clicks, _live

from skydive.models.deciders.local import LocalDecider


def test_done_with_the_offline_decider_is_unverified_and_not_repeated():
    brain, provider, backend, _ = _live(['done "the notes are open"\n'], decider=LocalDecider())
    result = asyncio.run(brain.run("open the notes"))
    assert result.status == "unverified" and result.verified_p is None
    assert result.summary == "the notes are open"
    # Plain about why: nothing could look at the screen, not a check that failed.
    assert result.error == (
        "the model said done, but no safety model that can see the screen is set up, so SkyDive could not check it"
    )
    assert len(provider.calls) == 1


def test_a_screen_checker_that_fails_says_it_gave_no_answer():
    """A model checker that errors (a timeout, an outage) is not the offline
    checker: the ending says the check was tried and failed."""
    from skydive.models.deciders.fake import FakeDecider

    class Down(FakeDecider):
        async def decide(self, questions, **kw):
            raise ConnectionError("unreachable")

    brain, provider, _, _ = _live(['done "the notes are open"\n'], decider=Down({}))
    result = asyncio.run(brain.run("open the notes"))
    assert result.status == "unverified" and len(provider.calls) == 1
    assert result.error == "the model said done, but the safety model gave no answer about the screen"


def test_an_early_check_with_the_offline_decider_never_ends_the_task():
    # Even at the lowest threshold the old 0.5 met: the next planner turn runs.
    brain, provider, backend, _ = _live(
        ["click 746 519\n", 'done "opened"\n'], decider=LocalDecider(), early_done_threshold=0.5
    )
    result = asyncio.run(brain.run("open the video"))
    assert len(provider.calls) == 2 and _clicks(backend) == 1
    assert result.status == "unverified" and result.verified_p is None
    assert "verified complete by step_done" not in (result.summary or "")


def test_a_real_verdict_still_verifies():
    # A decider that can see the screen still ends a task verified.
    from skydive.models.deciders.fake import FakeDecider

    brain, provider, _, _ = _live(['done "opened"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.9}))
    result = asyncio.run(brain.run("open the video"))
    assert result.status == "done" and result.verified_p == 0.9
