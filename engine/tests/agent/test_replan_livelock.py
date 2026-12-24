"""Seen live on amazon.com with a model checker: the page never stops moving,
the replan watch said "needs_replan" on every turn, and every turn was stopped
before its first line ran (15 turns, nothing done). A turn right after one
stopped for needs_replan now runs unwatched."""

import asyncio

from test_brain import make

from skydive.models.deciders.fake import FakeDecider


def test_the_turn_after_a_replan_stop_runs_unwatched():
    scripts = ['open "Notes"\n', 'open "Mail"\n', 'open "Maps"\n', 'open "Safari"\n']
    not_done = FakeDecider({"risk": 0, "step_done": 0.1})  # keep going: every turn is seen
    brain, provider, backend, _ = make(scripts, decider=not_done, max_turns=4, replan_check=True)
    brain.cfg.dry_run = False
    watched: list[int] = []

    async def always_replan(request_t):
        # As on a page that keeps changing: the checker always says re-plan.
        watched.append(len(provider.calls))
        brain.feedback.append("The screen changed unexpectedly; re-plan from the new screenshot.")
        brain._replanned_last_turn = True
        brain.interrupt("needs_replan")

    brain._replan_watch = always_replan
    asyncio.run(brain.run("open Notes"))
    assert len(provider.calls) == 4
    assert watched == [1, 3], watched  # turns 2 and 4 ran with no watch
    ran = [t.split(" (")[0] for t in brain.confirmed if "skipped" not in t]
    assert ran == ['open "Mail"', 'open "Safari"'], brain.confirmed
