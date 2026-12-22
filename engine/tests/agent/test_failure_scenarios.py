"""Scripted failure scenarios (T8.7, the M8 acceptance): the full brain with
the scripted model ends each one in the right state, with its own reason and
a receipt that agrees."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from test_brain import DISPLAY, make

from skydive.agent.receipt import ENDINGS, ending_reason
from skydive.control import quick_commands as instant
from skydive.control.ax import AXElement
from skydive.control.grammar import parse_line
from skydive.control.mapping import Mapping
from skydive.gateway.session import Session
from skydive.models.deciders.base import Answer
from skydive.models.deciders.fake import FakeDecider
from skydive.perception.elements import ElementStore, parse_table
from skydive.system.config import Config
from skydive.system.types import Frame

W, H = 1280, 831


def acting(script, decider=None, **cfg):
    brain, provider, backend, _ = make(
        script,
        decider=decider or FakeDecider({"risk": 0, "step_done": 0.9}),
        dry_run=False,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
        **cfg,
    )
    brain.events = []
    orig = brain._log

    def log(type_, **fields):
        brain.events.append({"type": type_, **fields})
        orig(type_, **fields)

    brain._log = log
    return brain, provider, backend


def answering(brain, *answers):
    it = iter(answers)

    async def confirm(cmd, verdict):
        return next(it, False)

    brain.gate.confirm, brain.gate.live = confirm, True


# ------------------------------------------------------------- scenarios


def model_error():
    brain, provider, _ = acting(["click 10 10\n"])

    async def broken(*a, **k):
        raise RuntimeError("503 Service Unavailable")
        yield ""  # pragma: no cover

    provider.stream = broken
    return brain, "draft the report"  # not "write ...": that is a type command, masked in logs


def out_of_turns():
    # Different clicks each turn (no repeat guard), never done.
    return acting([f"click {10 * i} {10 * i}\n" for i in range(1, 5)], max_turns=3)[0], "find the setting"


def time_limit():
    return acting(["click 10 10\n", "click 20 20\n", "click 30 30\n"], delay=0.05, max_seconds=0.03)[0], "slow"


def stuck():
    return acting(["click 10 10\n"], max_turns=6)[0], "press the button"


def stopped():
    brain, _, _ = acting(["click 10 10\n" + "x" * 300 + "\nclick 20 20\n"], delay=0.01)

    async def stop_soon():
        await asyncio.sleep(0.05)
        brain.killswitch.trigger("Esc twice")

    brain.during = stop_soon
    return brain, "click twice"


def not_verified():
    return acting(['done "sent"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.2}), max_turns=1)[0], "send it"


def asked():
    return acting(['say "Which Anna do you mean?"\n'])[0], "message Anna"


def verified_done():
    return acting(['done "nothing to do"\n'])[0], "check"


def takeover_during_the_done_check():
    class Slow(FakeDecider):
        def __init__(self):
            super().__init__({"risk": 0})
            self.n = 0

        async def decide(self, questions, **kw):
            if questions[0].name != "step_done":
                return await super().decide(questions, **kw)
            self.n += 1
            if self.n == 1:
                brain.interrupt("user input")
            await asyncio.sleep(0.05)
            return [Answer("step_done", "predicate", probability=0.98)]

    brain, _, _ = acting(['done "filled in the form"\n'], decider=Slow())
    return brain, "finish"


TO_BOB = {"n": 1, "role": "AXTextField", "label": "To:", "value": "Bob Smith", "x": 100, "y": 50, "w": 300, "h": 24}
SEND = {"n": 2, "role": "AXButton", "title": "Send", "x": 500, "y": 50, "w": 60, "h": 24}


def wrong_recipient():
    brain, _, _ = acting(["click 530 62\n", 'say "This is not Anna\'s chat. Which one?"\n'])
    store = ElementStore()
    store.put(parse_table({"table": "t", "frame_seq": 10_000, "frame": [W, H], "elements": [TO_BOB, SEND]}))
    brain.elements = store
    answering(brain, True)
    return brain, "tell Anna I'm late"


def unsure_and_declined():
    left = AXElement(role="AXButton", title="Save draft", x=100, y=100, w=120, h=40)
    right = AXElement(role="AXButton", title="Save copy", x=260, y=100, w=120, h=40)

    class Grounder(FakeDecider):
        async def decide(self, questions, **kw):
            out = await super().decide(questions, **kw)
            for a in out:
                if a.name == "target":
                    a.choice = questions[0].options[0]
                    a.probabilities = {o: 0.5 for o in questions[0].options}
            return out

    m = Mapping.for_frame(Frame(b"", W, H, 0.0, display=DISPLAY))
    x, y = m.to_shot(left.x + 60, left.y + 20)
    brain, _, _ = acting([f"click {x} {y}\n", 'say "Which button?"\n'], decider=Grounder({"risk": 0}))
    brain.cursor, brain.ax_chain = (lambda: (160.0, 120.0)), (lambda gx, gy: [left, right])
    answering(brain, False)
    return brain, "click this"


SCENARIOS = [
    ("model error", model_error, "error", "Task failed: RuntimeError: 503"),
    ("out of turns", out_of_turns, "max_turns", "Stopped after 3 turns without finishing"),
    ("time limit", time_limit, "timeout", "Task exceeded its time limit"),
    ("stuck", stuck, "stuck", "Stopped: skipped a third attempt"),
    ("stopped", stopped, "stopped", "Task stopped: Esc twice"),
    ("not verified", not_verified, "unverified", "Task ended without verification"),
    ("asked", asked, "asked", "Waiting for your answer: Which Anna"),
    ("done", verified_done, "done", "Done: nothing to do"),
    ("takeover during the done check", takeover_during_the_done_check, "done", "Done: filled in the form"),
    ("wrong recipient", wrong_recipient, "asked", "Waiting for your answer: This is not Anna"),
    ("unsure, user said no", unsure_and_declined, "asked", "Waiting for your answer: Which button?"),
]


@pytest.mark.parametrize("name, build, status, reason", SCENARIOS, ids=[s[0] for s in SCENARIOS])
def test_each_scenario_ends_in_the_right_state_with_a_receipt(name, build, status, reason):
    brain, task = build()

    async def go():
        run = asyncio.create_task(brain.run(task))
        if during := getattr(brain, "during", None):
            await during()
        return await run

    result = asyncio.run(go())
    assert result.status == status, (name, result.status, result.error)
    assert result.reason.startswith(reason), (name, result.reason)
    assert result.reason == ending_reason(result)
    r = result.receipt
    assert r["status"] == status and r["reason"] == result.reason and r["request"] == task
    assert r["mode"] == "drive" and isinstance(r["lines"], list)
    logged = [e for e in brain.events if e["type"] == "receipt"]
    assert len(logged) == 1 and logged[0]["status"] == status


def test_the_scenarios_cover_every_ending():
    assert {s[2] for s in SCENARIOS} == set(ENDINGS)


def test_the_wrong_recipient_receipt_shows_the_blocked_send():
    brain, task = wrong_recipient()
    result = asyncio.run(brain.run(task))
    blocked = [e for e in result.receipt["lines"] if e["line"] == "click 530 62"]
    assert blocked and blocked[0]["result"].startswith("denied: wrong recipient")
    assert result.receipt["evidence"][0].startswith("mismatch: ")


def test_the_takeover_receipt_has_the_second_verdict():
    brain, task = takeover_during_the_done_check()
    result = asyncio.run(brain.run(task))
    assert result.receipt["done_check"]["p"] == 0.98
    assert any(e["type"] == "done_claim_dropped" for e in brain.events)


def test_a_refused_undo_ends_stopped_with_its_reason():
    """Undo runs no brain: its ending is the receipt the task list keeps."""

    async def run():
        s = Session(Config())
        s.platform = "macos"
        s.emit = AsyncMock()
        s.ring.push(Frame(b"\xff\xd8jpeg", W, H, s.clock.now()))
        s.journal.record(parse_line("press return", width=W, height=H), ["send"], "Messages")
        try:
            view = s.start_instant("undo that", instant.match("undo that", platform="macos"))
            await s.job
            return s.describe(s.tasks.get(view["task_id"]))
        finally:
            await s.close()

    view = asyncio.run(run())
    assert view["state"] == "stopped" and view["ending"]["status"] == "stopped"
    assert view["ending"]["reason"].startswith("I can't undo that: the last thing I did sent something")
