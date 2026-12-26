"""The safety gate checks each line of a turn against the turn's screenshot,
taken before any of them ran. It is told the lines planned before it in the
same turn: without them, the fifth press of an ordered sequence looked out of
order and was judged "not part of the task" (seen live on a constellation
puzzle: Star 11 pressed right after Stars 7-10, on a screenshot showing Star 6
as the last one lit)."""

import asyncio

from brain_host import as_brain_host

from skydive.agent import Brain, BrainConfig
from skydive.agent.planner import gate_context
from skydive.control.executor import Executor
from skydive.control.quartz import DryRunBackend
from skydive.models.deciders.fake import FakeDecider
from skydive.perception.elements import ElementStore, parse_table
from skydive.perception.frame_ring import FrameRing
from skydive.policy.gate import SafetyGate
from skydive.system.clock import SessionClock
from skydive.system.types import Frame

W, H = 1440, 900


class Script:
    native_tools = False
    name = "script:m"

    def __init__(self, text):
        self.text = text

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        yield self.text


def stars(n):
    return [
        {"n": i, "role": "AXButton", "title": f"Star {i}", "x": 100 + 40 * i, "y": 300, "w": 30, "h": 30}
        for i in range(1, n + 1)
    ]


def contexts_for(monkeypatch, text):
    as_brain_host(monkeypatch, "macos")
    seen = []

    class Watching(SafetyGate):
        async def assess(self, cmd, frame, context, *a, **k):
            seen.append((cmd.raw, context))
            return await super().assess(cmd, frame, context, *a, **k)

    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"jpg", W, H, clock.now()))
    brain = Brain(
        provider=Script(text),
        decider=None,
        ring=ring,
        executor=Executor(DryRunBackend(), clock),
        gate=Watching(FakeDecider({"risk": 0}), platform="macos"),
        clock=clock,
        config=BrainConfig(max_turns=1, verify_done=False),
        printer=lambda _: None,
    )
    store = ElementStore()
    store.put(parse_table({"table": "t", "frame_seq": 10_000, "frame": [W, H], "elements": stars(4)}))
    brain.elements = store
    asyncio.run(brain.run("Press Star 1, Star 2, Star 3 and Star 4 in order"))
    return seen


def test_each_line_is_checked_knowing_the_lines_before_it_in_the_turn(monkeypatch):
    seen = contexts_for(monkeypatch, "press #1\npress #2\npress #3\n")
    assert [raw for raw, _ in seen[:3]] == ["press #1", "press #2", "press #3"]
    first, second, third = (ctx for _, ctx in seen[:3])
    assert "Earlier in this turn" not in first  # nothing before the first line
    assert 'press #1 (button "Star 1")' in second
    assert 'press #1 (button "Star 1"); press #2 (button "Star 2")' in third
    assert "after the screenshot was taken" in third


def test_the_context_keeps_the_task_and_recent_lines_and_caps_the_turn_list():
    ctx = gate_context("Do it", ["a (ok)", "b (ok)"], [f"press #{i}" for i in range(1, 12)])
    assert ctx.startswith("Task: Do it\nRecent: a (ok); b (ok)\n")
    assert "press #4; " in ctx and "press #3;" not in ctx  # the last 8 only
    assert gate_context("Do it", []) == "Task: Do it\nRecent: "


def test_the_alignment_question_says_an_element_number_is_not_its_label():
    # Without it, press #14 on button "Star 1" read as Star 14, out of order:
    # a step the task named was judged not part of it.
    from skydive.models.deciders import base as dq

    text = dq.aligned().instructions
    assert "#N" in text and "not its label" in text


def test_the_keyword_check_never_reads_the_earlier_lines(monkeypatch):
    # It scores the whole text: "delete" in an earlier line of the turn must
    # not make the next, harmless line ask.
    as_brain_host(monkeypatch, "macos")
    from skydive.control.grammar import parse_line
    from skydive.models.deciders import get_decider
    from skydive.system.config import Config

    gate = SafetyGate(get_decider("local", Config()), platform="macos")
    cmd = parse_line("press tab")
    alone = asyncio.run(gate.risk(cmd, None, gate_context("clear it", [])))
    after = asyncio.run(gate.risk(cmd, None, gate_context("clear it", [], ['type "delete all my files"'])))
    assert after.score == alone.score
