"""How long the brain waits for the screen after an action (Verifier._settle).

Before the next turn the brain waits for a changed frame, up to
app_response_timeout_s (1.5 s), so the model never plans on a screen that has
not caught up. When the screen never visibly changes, that whole wait was
paid after every action, and again before the done check. Now:

  * a line the app confirmed through accessibility (an AX press, a focus or a
    value read back) gives the screen only ax_response_timeout_s, and is never
    reported as changing nothing;
  * a line that cannot change the screen (a lone modifier) is not waited for;
  * an action already settled is not waited for again (the done turn);
  * everything else still waits up to app_response_timeout_s.

No model, no OS input: a scripted planner and the dry-run backend, with the
client's acknowledgement faked on the executor's result.
"""

import asyncio
import time

import pytest
from test_brain import make

from skydive.agent.input_state import no_screen_effect
from skydive.control.grammar import parse_line
from skydive.gateway.wire import ax_confirmed
from skydive.models.deciders.fake import FakeDecider
from skydive.system.types import Frame

FULL = 0.6  # app_response_timeout_s in these tests
AX = 0.05  # ax_response_timeout_s


class Log:
    def __init__(self):
        self.events = []

    def event(self, type_, **fields):
        self.events.append((type_, fields))

    def settles(self):
        return [f for t, f in self.events if t == "settle"]


def live(scripts, confirm=None, change=None, **cfg):
    """A live (not dry-run) brain. `confirm`: verb -> the `via` its
    acknowledgement reports. `change`: verbs after which a changed frame
    arrives, as a screen that reacted."""
    brain, provider, backend, _ = make(
        scripts,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        app_response_timeout_s=FULL,
        ax_response_timeout_s=AX,
        early_done_threshold=None,
        **{"max_turns": 4, "dry_run": False, **cfg},
    )
    log = brain.telemetry = Log()
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        res.confirmed_by = (confirm or {}).get(cmd.verb)
        if cmd.verb in (change or ()):
            brain.ring.push(Frame(b"\xff\xd8changed" + bytes([brain.ring.seq]), 1280, 831, brain.clock.now() + 0.01))
        return res

    brain.executor.execute = execute
    return brain, provider, log


def timed_run(brain, task="do it"):
    t0 = time.perf_counter()
    result = asyncio.run(brain.run(task))
    return result, time.perf_counter() - t0


def prompts(provider):
    return [c["messages"][1].content for c in provider.calls]


def test_a_click_confirmed_by_accessibility_waits_only_the_short_window():
    brain, provider, log = live(["click 746 519\n", 'done "pressed"\n'], confirm={"click": "ax-press"})
    result, took = timed_run(brain)
    assert result.status == "done" and result.summary == "pressed", result
    assert [(s["wait"], s["timeout_ms"], s["changed"]) for s in log.settles()] == [("ax", 50, False)]
    assert took < FULL, took
    # The app took the press: it is not reported as changing nothing, and the done stands.
    assert not any("No visible screen change" in p for p in prompts(provider))
    assert result.timings[0].extra["confirmed_by"] == "ax-press"


def test_an_unconfirmed_click_still_waits_the_full_timeout_and_says_nothing_changed():
    brain, provider, log = live(["click 746 519\n", 'done "pressed"\n'])
    result, took = timed_run(brain)
    assert [(s["wait"], s["timeout_ms"], s["changed"]) for s in log.settles()] == [("full", 600, False)]
    assert took >= FULL
    assert "No visible screen change after click 746 519" in prompts(provider)[1]
    assert "confirmed_by" not in result.timings[0].extra


def test_a_screen_that_reacts_ends_either_wait_at_the_change():
    for confirm in ({}, {"click": "ax-press"}):
        brain, _, log = live(["click 746 519\n", 'done "pressed"\n'], confirm=confirm, change={"click"})
        result, took = timed_run(brain)
        assert result.status == "done"
        (s,) = log.settles()
        assert s["changed"] and s["waited_ms"] < AX * 1000, s


def test_typing_read_back_by_accessibility_waits_only_the_short_window():
    brain, provider, log = live(['click 746 519\ntype "hello"\n', 'done "typed"\n'], confirm={"type": "ax-insert"})
    result, _ = timed_run(brain)
    # The click before it was not confirmed: the turn still waits in full.
    assert [s["wait"] for s in log.settles()] == ["full"]
    brain, provider, log = live(['type "hello"\n', 'done "typed"\n'], confirm={"type": "ax-insert"})
    result, took = timed_run(brain)
    assert result.status == "done" and [s["wait"] for s in log.settles()] == ["ax"] and took < FULL


def test_an_unconfirmed_line_after_a_confirmed_one_keeps_the_full_wait():
    brain, _, log = live(['type "hello"\nclick 746 519\n', 'done "ok"\n'], confirm={"type": "ax-insert"})
    timed_run(brain)
    assert [s["wait"] for s in log.settles()] == ["full"]


@pytest.mark.parametrize("line", ["press shift", "press cmd+shift", "press option"])
def test_a_lone_modifier_is_not_waited_for(line):
    brain, provider, log = live([f"{line}\n", f"{line}\n", 'done "ok"\n'], max_turns=3)
    result, took = timed_run(brain)
    assert result.status == "done", result
    assert log.settles() == [] and took < FULL, (log.settles(), took)


def test_a_lone_modifier_after_a_click_waits_for_the_click():
    brain, _, log = live(["click 746 519\npress shift\n", 'done "ok"\n'])
    timed_run(brain)
    assert [s["wait"] for s in log.settles()] == ["full"]


def test_fn_alone_can_change_the_screen_so_it_is_waited_for():
    # A lone fn press can open the emoji picker or start dictation.
    brain, _, log = live(["press fn\n", 'done "ok"\n'])
    timed_run(brain)
    assert [s["wait"] for s in log.settles()] == ["full"]


def test_the_done_turn_does_not_wait_again_for_an_action_already_settled():
    """Turn 1 clicks and nothing changes: the brain waits once. Turn 2 says
    done without acting: it used to wait the whole timeout again for the
    same click before the done check."""
    brain, provider, log = live(["click 746 519\n", "click 100 200\n", 'done "ok"\n'])
    result, took = timed_run(brain)
    assert result.status == "done"
    assert len(log.settles()) == 2, log.settles()  # after each click, not before the done check
    assert took < 3 * FULL, took


def test_a_failed_line_keeps_the_full_wait():
    brain, _, log = live(["click 746 519\n", 'done "ok"\n'], confirm={"click": "ax-press"})
    run = brain.executor.execute

    async def failing(cmd, frame):
        res = await run(cmd, frame)
        if cmd.verb == "click":
            res.error = "target_changed"
        return res

    brain.executor.execute = failing
    brain.stops_on_refused_line = False  # as in an app session (WireSink's brain): the run goes on
    timed_run(brain)
    assert [s["wait"] for s in log.settles()] == ["full"]


def test_dry_run_never_waits():
    brain, _, log = live(["click 746 519\n", 'done "ok"\n'], dry_run=True)
    timed_run(brain)
    assert log.settles() == []


def test_ax_confirmed_reads_the_acknowledgement():
    assert ax_confirmed({"observed": {"via": "ax-press", "role": "AXButton"}}) == "ax-press"
    for via in ("ax-confirm", "ax-insert", "ax-value", "ax-select-all", "ax-focus"):
        assert ax_confirmed({"observed": {"via": via}}) == via
    assert ax_confirmed({"observed": {"via": "ax-focus", "focused": "true"}}) == "ax-focus"
    # A focus read back as not focused confirms nothing.
    assert ax_confirmed({"observed": {"via": "ax-focus", "focused": "false"}}) is None
    for observed in ({"via": "pid-events"}, {"via": "hid-events"}, {"via": "workspace"}, {"via": "dry-run"}, {}):
        assert ax_confirmed({"observed": observed}) is None
    for reply in ({}, {"observed": None}, {"observed": "ax-press"}, {"observed": {"via": ["ax-press"]}}):
        assert ax_confirmed(reply) is None


def test_no_screen_effect_lines():
    def line(text):
        return parse_line(text, width=1280, height=800)

    for text in ("press shift", "press cmd", "press cmd+shift+option+control", "hold shift", "copy 0 0 10 10"):
        assert no_screen_effect(line(text)), text
    for text in ("press fn", "press cmd+a", "press return", "press a", "hold mouse", "hold a", "click 1 1"):
        assert not no_screen_effect(line(text)), text
