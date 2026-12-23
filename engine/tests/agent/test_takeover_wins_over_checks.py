"""A stop or a takeover wins over an in-flight completion check (T8.1).

step_done can take a while. Before, a late high score turned a stopped run
into `done`, a missing verdict made it `unverified`, and after a takeover
the answer about the previous screen was accepted. Now a stop keeps its
reason, and a takeover drops the done claim, gives the unused turn back
and forgets the field the dropped turn planned to type in.

Based on upstream PR #495 by @Theskr142 (the cases it lists; the code is
written for SkyDive's loop).
"""

import asyncio

from test_brain import make

from skydive.models.deciders.base import Answer
from skydive.models.deciders.fake import FakeDecider
from skydive.models.providers.fake import FakeProvider


class SlowCheck(FakeDecider):
    """step_done answers from `scores` (None: no verdict), each after
    `delay_s`; `during(n)` runs as check n starts. Risk is 0."""

    def __init__(self, scores, during=None, delay_s=0.1):
        super().__init__({"risk": 0})
        self.scores = list(scores)
        self.during = during
        self.check_delay = delay_s
        self.checks = 0

    async def decide(self, questions, *, text="", images=(), state=None):
        if not any(q.name == "step_done" for q in questions):
            return await super().decide(questions, text=text, images=images, state=state)
        n = self.checks
        self.checks += 1
        self.calls.append({"questions": [q.name for q in questions], "text": text, "images": len(images)})
        if self.during is not None:
            self.during(n)
        await asyncio.sleep(self.check_delay)
        p = self.scores[n] if n < len(self.scores) else 0.9
        return [Answer(q.name, q.kind, probability=p, backend="fake") for q in questions]


def brain_for(script, decider, **cfg):
    """A brain that acts (dry_run off) and keeps its run log in `brain.events`."""
    brain, provider, backend, _ = make(
        script, decider=decider, dry_run=False, app_response_timeout_s=0.01, **{"max_turns": 4, **cfg}
    )
    brain.events = []
    orig = brain._log

    def log(type_, **fields):
        brain.events.append({"type": type_, **fields})
        orig(type_, **fields)

    brain._log = log
    return brain, provider, backend


def clicks(backend):
    """How many clicks were posted (positions are in display points)."""
    return sum(1 for e in backend.posted if e.kind == "mouse_down")


# ------------------------------------------------------------ early check


def early(during, scores, script=None):
    """Turn 1 clicks; turn 2 starts while step_done judges it (early check)
    and its click waits for the answer."""
    decider = SlowCheck(scores, during=during)
    script = script or ["click 10 10\n", "click 20 20\n", 'done "ok"\n', 'done "ok"\n']
    brain, provider, backend = brain_for(script, decider, verify_done=False)
    return brain, provider, backend, decider


def test_a_stop_during_the_early_check_beats_a_high_score():
    holder = {}
    brain, _, backend, _ = early(lambda n: holder["b"].killswitch.trigger("Esc twice"), [0.98])
    holder["b"] = brain
    result = asyncio.run(brain.run("t"))
    assert result.status == "stopped" and result.summary == "Esc twice"
    assert clicks(backend) == 1  # the held click of the next turn never ran
    assert result.turns == 1


def test_a_stop_during_the_early_check_beats_a_low_or_missing_score():
    for score in (0.1, None):
        holder = {}
        brain, _, backend, _ = early(lambda n, h=holder: h["b"].killswitch.trigger("Esc twice"), [score])
        holder["b"] = brain
        result = asyncio.run(brain.run("t"))
        assert result.status == "stopped" and result.summary == "Esc twice", score
        assert clicks(backend) == 1


def test_a_takeover_during_the_early_check_drops_a_high_score_and_gives_the_turn_back():
    holder = {}

    def take_over(n):
        if n == 0:
            holder["b"].interrupt("user input")

    brain, provider, backend, decider = early(take_over, [0.98, 0.98])
    holder["b"] = brain
    result = asyncio.run(brain.run("t"))
    # The first answer was about the screen before the user acted: not done
    # on it. The held click was dropped and the planner planned again.
    assert result.status == "done"
    # The held click (planned on the screen before the takeover) never ran;
    # the planner's next reply came from a new turn.
    assert clicks(backend) == 1 and len(provider.calls) == 3
    assert decider.checks == 1


def test_a_takeover_during_the_early_check_with_a_low_score_never_runs_the_held_click():
    holder = {}

    def take_over(n):
        if n == 0:
            holder["b"].interrupt("user input")

    script = ["click 10 10\n", "click 20 20\n", 'done "ok"\n']
    brain, provider, backend, _ = early(take_over, [0.1, 0.9, 0.9], script=script)
    holder["b"] = brain
    asyncio.run(brain.run("t"))
    # Turn 2's click was planned on the old screen and held for the answer: never sent.
    # Turn 2's click was planned on the old screen: dropped, the planner asked again.
    assert clicks(backend) == 1 and len(provider.calls) == 3
    assert any(e.get("type") == "done_claim_dropped" for e in log_of(brain))


def test_a_stop_while_the_speculative_stream_closes_still_wins():
    """step_done says done; the user stops while the abandoned planner
    stream is being closed. The run ends stopped, not done."""

    class StopOnClose(FakeProvider):
        def __init__(self, ks, **kw):
            super().__init__(**kw)
            self.ks = ks

        async def stream(self, messages, images=(), max_tokens=1024, tools=()):
            try:
                async for piece in super().stream(messages, images=images, max_tokens=max_tokens, tools=tools):
                    yield piece
            finally:
                if len(self.calls) >= 2:
                    self.ks.trigger("Esc twice")

    decider = SlowCheck([0.98])
    brain, _, backend = brain_for(["click 10 10\n", "x" * 400 + "\nclick 20 20\n"], decider, verify_done=False)
    brain.provider = StopOnClose(
        brain.killswitch, script=["click 10 10\n", "x" * 400 + "\nclick 20 20\n"], delay_s=0.01
    )
    result = asyncio.run(brain.run("t"))
    assert result.status == "stopped" and result.summary == "Esc twice"
    assert clicks(backend) == 1


# ------------------------------------------------------------- done check


def done_check(during, scores, script=None, **cfg):
    """A done turn with nothing left to act on, so step_done judges it."""
    decider = SlowCheck(scores, during=during)
    brain, provider, backend = brain_for(script or ['done "clicked"\n'], decider, early_done_threshold=None, **cfg)
    return brain, provider, backend, decider


def test_a_stop_during_the_done_check_beats_a_high_score():
    holder = {}
    brain, _, _, _ = done_check(lambda n: holder["b"].killswitch.trigger("Esc twice"), [0.98])
    holder["b"] = brain
    result = asyncio.run(brain.run("t"))
    assert result.status == "stopped" and result.summary == "Esc twice"
    assert result.verified_p is None


def test_a_takeover_during_the_done_check_with_no_verdict_is_not_unverified():
    holder = {}

    def take_over(n):
        if n == 0:
            holder["b"].interrupt("user input")

    brain, provider, _, decider = done_check(take_over, [None, 0.9])
    holder["b"] = brain
    result = asyncio.run(brain.run("t"))
    assert result.status == "done" and result.verified_p == 0.9
    assert len(provider.calls) == 2  # the planner looked again after the takeover


def test_a_takeover_during_the_done_check_drops_a_high_score():
    holder = {}

    def take_over(n):
        if n == 0:
            holder["b"].interrupt("user input")

    brain, provider, _, decider = done_check(take_over, [0.98, 0.2, 0.9])
    holder["b"] = brain
    result = asyncio.run(brain.run("t"))
    assert result.status == "done" and result.verified_p == 0.9  # the third check, after the second turn
    assert decider.checks == 3 and len(provider.calls) == 3
    assert any(e.get("type") == "done_claim_dropped" for e in log_of(brain))


def test_a_takeover_on_the_last_turn_gives_the_turn_back():
    holder = {}

    def take_over(n):
        if n == 0:
            holder["b"].interrupt("user input")

    brain, provider, _, _ = done_check(take_over, [0.98, 0.9], max_turns=1)
    holder["b"] = brain
    result = asyncio.run(brain.run("t"))
    # Without the turn back, the run would end max_turns because the user acted.
    assert result.status == "done" and len(provider.calls) == 2
    assert result.turns == 1


def test_without_a_stop_or_takeover_the_checks_decide_as_before():
    brain, _, _, _ = done_check(None, [0.98])
    assert asyncio.run(brain.run("t")).status == "done"
    brain, _, _, _ = done_check(None, [None])
    result = asyncio.run(brain.run("t"))
    assert result.status == "unverified" and "gave no answer" in result.error


# ------------------------------------------------------- first key after


def test_the_first_key_after_a_takeover_is_not_judged_by_the_dropped_turns_field():
    brain, _, backend = brain_for(["press return\n", 'done "ok"\n'], FakeDecider({"risk": 0, "step_done": 0.9}))
    asked = []

    async def confirm(cmd, verdict):
        asked.append(verdict.reason)
        return False

    brain.gate.confirm, brain.gate.live = confirm, True
    # The dropped turn planned to type in a search field; then the user took over.
    brain.input.focus = {"role": "AXTextField", "title": "Search"}
    brain.interrupt("user input")
    asyncio.run(brain.run("t"))
    assert brain.input.focus is None
    assert asked and "focused element is unknown" in asked[0]
    assert not any(e.kind == "key_down" and e.key == "return" for e in backend.posted)


def test_without_a_takeover_the_planned_field_still_counts():
    brain, _, backend = brain_for(["press return\n", 'done "ok"\n'], FakeDecider({"risk": 0, "step_done": 0.9}))
    asked = []

    async def confirm(cmd, verdict):
        asked.append(verdict.reason)
        return False

    brain.gate.confirm, brain.gate.live = confirm, True
    brain.input.focus = {"role": "AXTextField", "title": "Search"}
    asyncio.run(brain.run("t"))
    assert not any("focused element is unknown" in a for a in asked)


def log_of(brain):
    return brain.events
