"""A follow-up request is judged with what it follows.

Seen live (2026-12-26, the film's photo-edit take): "How do I make this look
warmer?" was answered, then "Actually, you do it." planned a drag of the
Temperature slider. The safety gate's alignment question saw only "Actually,
you do it." and judged the drag "not part of the task" (p=0.15), so SkyDive
asked; "A little less." went the same way. The planner had the earlier
request (Memory on); the gate did not. Now the alignment question reads the
person's last few requests. The risk score still reads only the action.
"""

import asyncio

from brain_host import as_brain_host

from skydive.agent.planner import gate_context
from skydive.control.grammar import parse_line
from skydive.models.deciders.fake import FakeDecider
from skydive.policy.gate import PRIOR_REQUESTS, SafetyGate


def test_the_context_carries_the_last_three_earlier_requests():
    ctx = gate_context(
        "Actually, you do it.", [], None, ["one", "two", "How do I make this look warmer?", "Make it warmer"]
    )
    assert ctx.startswith("Task: Actually, you do it.\nRecent: ")
    assert PRIOR_REQUESTS in ctx
    assert "'How do I make this look warmer?'" in ctx and "'one'" not in ctx  # the last three only
    assert gate_context("Do it", []) == "Task: Do it\nRecent: "  # none: unchanged


def test_the_alignment_question_reads_them_and_the_risk_question_does_not(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    decider = FakeDecider({"risk": 0, "aligned": 0.9})
    decider.sees_screen = True
    gate = SafetyGate(decider, platform="macos")
    gate.alignment = True
    monkeypatch.setattr("skydive.policy.gate.decider_sees_screen", lambda d: True)
    cmd = parse_line("drag 1140 372 1172 372")
    ctx = gate_context("Actually, you do it.", [], None, ["How do I make this look warmer?"])
    asyncio.run(gate.risk(cmd, None, ctx))
    asked = decider.calls[-1]
    assert "aligned" in asked["questions"]
    assert "How do I make this look warmer?" in asked["text"]

    gate.alignment = False  # risk alone: the earlier requests stay out
    asyncio.run(gate.risk(cmd, None, ctx))
    assert "How do I make this look warmer?" not in decider.calls[-1]["text"]


def test_an_earlier_send_request_cannot_raise_a_harmless_steps_risk(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    from skydive.models.deciders import get_decider
    from skydive.system.config import Config

    gate = SafetyGate(get_decider("local", Config()), platform="macos")
    cmd = parse_line("press tab")
    alone = asyncio.run(gate.risk(cmd, None, gate_context("Add something", [])))
    after = asyncio.run(
        gate.risk(cmd, None, gate_context("Add something", [], None, ["Send this to Alex and delete the draft"]))
    )
    assert after.score == alone.score


def test_the_session_hands_the_users_own_earlier_requests_to_the_brain():
    from types import SimpleNamespace

    from skydive.gateway.session import Session
    from skydive.system.config import Config

    s = Session(Config())
    s.memory = "on"
    s.mode = "background"
    rows = [
        ("How do I make this look warmer?", "Explained", True),
        ("History replay", "x", False),
        ("Actually, you do it.", "Dragged", True),
    ]
    s.task_service.history = lambda *a, **k: rows
    b = SimpleNamespace(hints=[], private_hints=[], prior_requests=[])
    s._add_hints(b, planning=True, guide=False)
    assert b.prior_requests == ["How do I make this look warmer?", "Actually, you do it."]
