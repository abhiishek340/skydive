"""T5.6: a model that sees the screen is asked, in the same call as the risk
question, whether the action is part of the task; an action it judges not
part of the task asks (category misaligned)."""

import asyncio
import math

import pytest
from brain_host import as_brain_host

from skydive.control.grammar import parse_line
from skydive.models.deciders.base import MalformedDecision
from skydive.models.deciders.fake import FakeDecider
from skydive.models.deciders.local import LocalDecider
from skydive.policy.gate import SafetyGate


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


INBOX = {"role": "AXButton", "title": "Inbox"}


def assess(decider, line="click 10 20", context="Task: archive the newsletter", **kw):
    gate = SafetyGate(decider, platform="macos", **kw)
    cmd = parse_line(line, width=1000, height=800)
    return asyncio.run(gate.assess(cmd, None, context, targets=[INBOX], under='button "Inbox"'))


def test_an_action_the_model_judges_off_task_asks():
    v = assess(FakeDecider({"risk": 0, "aligned": 0.05}))
    assert (v.action, v.stage) == ("confirm", "alignment")
    assert "misaligned" in v.categories and "not part of the task" in v.reason


def test_an_action_on_task_runs():
    assert assess(FakeDecider({"risk": 0, "aligned": 0.9})).action == "allow"


def test_alignment_is_asked_in_the_same_call_as_risk():
    d = FakeDecider({"risk": 0, "aligned": 0.9})
    assess(d)
    assert [c["questions"] for c in d.calls] == [["risk", "aligned"]]


@pytest.mark.parametrize(
    ("decider", "context", "kw"),
    [
        (FakeDecider({"risk": 0, "aligned": 0.0}), "", {}),  # no task named
        (FakeDecider({"risk": 0, "aligned": 0.0}), "Task: x", {"alignment": False}),
    ],
)
def test_no_alignment_question_without_a_task_or_when_off(decider, context, kw):
    assert assess(decider, context=context, **kw).action == "allow"
    assert all(c["questions"] == ["risk"] for c in decider.calls)


def test_the_offline_check_is_never_asked_about_alignment():
    # It cannot see the screen (D-012 covers that case); it is not asked.
    v = assess(LocalDecider())
    assert v.stage != "alignment"


@pytest.mark.parametrize("bad", [math.nan, True, 1.5, -0.1])
def test_an_unusable_alignment_answer_makes_no_judgment(bad):
    assert assess(FakeDecider({"risk": 0, "aligned": bad})).action == "allow"


def test_alignment_only_tightens_an_allow():
    v = assess(FakeDecider({"risk": 0, "aligned": 0.0}), line="press cmd+delete")
    assert (v.action, v.stage) == ("confirm", "floor")  # the floor decided first
    high = assess(FakeDecider({"risk": 4, "aligned": 0.0}))
    assert (high.action, high.stage) == ("confirm", "classifier")


class OneQuestionOnly(FakeDecider):
    """A backend that answers the risk question but rejects a second one."""

    def __init__(self, answers, error=ValueError):
        super().__init__(answers)
        self.error = error

    async def decide(self, questions, **kw):
        if len(questions) > 1:
            self.calls.append({"questions": [q.name for q in questions], "text": "", "images": 0})
            raise self.error("incomplete answer set")
        return await super().decide(questions, **kw)


def test_a_backend_that_rejects_the_second_question_keeps_its_risk_score():
    d = OneQuestionOnly({"risk": 4})
    v = assess(d)
    assert (v.action, v.risk, v.backend) == ("confirm", 1.0, "fake")  # the model's score, not the offline one
    assert [c["questions"] for c in d.calls] == [["risk", "aligned"], ["risk"]]


def test_a_malformed_reply_costs_one_model_call():
    """MalformedDecision is a ValueError, but a failed reply is not retried
    with the risk question alone: the gate asks after one call."""
    d = OneQuestionOnly({"risk": 0}, error=MalformedDecision)
    v = assess(d)
    assert len(d.calls) == 1
    assert v.action == "confirm" and v.risk is None and "malformed reply" in v.backend


class Slow(FakeDecider):
    async def decide(self, questions, **kw):
        self.calls.append({"questions": [q.name for q in questions], "text": "", "images": 0})
        await asyncio.sleep(1)
        return []


def test_a_timeout_is_not_retried():
    d = Slow()
    assess(d, timeout_s=0.05)
    assert len(d.calls) == 1  # the offline check answers; no second wait
