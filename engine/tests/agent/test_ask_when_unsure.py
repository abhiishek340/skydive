"""Ask when unsure (T8.4, upstream #132): a "this" or "that" the decider
resolves with low confidence asks before the first action on it."""

import asyncio

import pytest
from test_brain import DISPLAY, make

from skydive.agent.observer import choice_confidence
from skydive.control.ax import AXElement
from skydive.control.mapping import Mapping
from skydive.models.deciders.base import Answer
from skydive.models.deciders.fake import FakeDecider
from skydive.system.config import ConfigError, load_config

# Two blue buttons side by side, in global points (the display is 1512x982 pt).
LEFT = AXElement(role="AXButton", title="Save draft", x=100, y=100, w=120, h=40)
RIGHT = AXElement(role="AXButton", title="Save copy", x=260, y=100, w=120, h=40)


class Grounder(FakeDecider):
    """Picks "Save draft" with probability `p`; risk 0, step_done 0.9."""

    def __init__(self, p):
        super().__init__({"risk": 0, "step_done": 0.9})
        self.p = p

    async def decide(self, questions, *, text="", images=(), state=None):
        out = await super().decide(questions, text=text, images=images, state=state)
        for a in out:
            if a.name == "target":
                labels = questions[0].options
                a.choice = labels[0]
                if self.p is not None:
                    a.probabilities = {labels[0]: self.p, **{x: (1 - self.p) / (len(labels) - 1) for x in labels[1:]}}
        return out


def centre(el):
    m = Mapping.for_frame(frame_of())
    x, y = m.to_shot(el.x + el.w / 2, el.y + el.h / 2)
    return round(x), round(y)


def frame_of():
    from skydive.system.types import Frame

    return Frame(b"", 1280, 831, 0.0, display=DISPLAY)


def unsure_brain(p, script, approve=True, **cfg):
    brain, provider, backend, decider = make(
        script, decider=Grounder(p), dry_run=False, app_response_timeout_s=0.01, early_done_threshold=None, **cfg
    )
    brain.cursor = lambda: (160.0, 120.0)
    brain.ax_chain = lambda x, y: [LEFT, RIGHT]
    asked = []

    async def confirm(cmd, verdict):
        asked.append(verdict)
        return approve

    brain.gate.confirm, brain.gate.live = confirm, True
    brain.events = []
    orig = brain._log

    def log(type_, **fields):
        brain.events.append({"type": type_, **fields})
        orig(type_, **fields)

    brain._log = log
    return brain, provider, backend, asked


def clicks(backend):
    return sum(1 for e in backend.posted if e.kind == "mouse_down")


def test_a_low_confidence_target_asks_before_the_click_and_yes_runs_it():
    x, y = centre(LEFT)
    brain, _, backend, asked = unsure_brain(0.55, [f"click {x} {y}\n", 'done "clicked"\n'])
    result = asyncio.run(brain.run("click this"))
    assert len(asked) == 1 and asked[0].stage == "unsure"
    assert "about 55% sure" in asked[0].reason and "'Save draft'" in asked[0].reason
    assert clicks(backend) == 1 and result.status == "done"
    assert brain.unsure_target is None  # asked once
    choice = [e for e in brain.events if e["type"] == "target_choice"][0]
    assert choice == {"type": "target_choice", "choice": choice["choice"], "p": 0.55, "candidates": 2}
    assert any(e.startswith("target: ") and "0.55" in e for e in result.receipt["evidence"])


def test_no_replans_instead_of_stopping():
    x, y = centre(RIGHT)  # the other candidate counts too: the model may pick it
    brain, provider, backend, asked = unsure_brain(0.55, [f"click {x} {y}\n", 'say "Which button?"\n'], approve=False)
    result = asyncio.run(brain.run("click that"))
    assert len(asked) == 1 and clicks(backend) == 0
    assert result.status == "asked"
    assert "not the element they meant" in provider.calls[1]["messages"][1].content


def test_a_confident_target_acts_without_asking():
    x, y = centre(LEFT)
    brain, _, backend, asked = unsure_brain(0.9, [f"click {x} {y}\n", 'done "clicked"\n'])
    asyncio.run(brain.run("click this"))
    assert asked == [] and clicks(backend) == 1
    assert brain.unsure_target is None


def test_without_a_reported_confidence_nothing_changes():
    x, y = centre(LEFT)
    brain, _, backend, asked = unsure_brain(None, [f"click {x} {y}\n", 'done "clicked"\n'])
    asyncio.run(brain.run("click this"))
    assert asked == [] and clicks(backend) == 1


def test_zero_turns_it_off():
    x, y = centre(LEFT)
    brain, _, backend, asked = unsure_brain(0.3, [f"click {x} {y}\n", 'done "clicked"\n'], act_min_confidence=0)
    asyncio.run(brain.run("click this"))
    assert asked == [] and clicks(backend) == 1


def test_it_asks_with_confirmations_off():
    x, y = centre(LEFT)
    brain, _, backend, asked = unsure_brain(0.55, [f"click {x} {y}\n", 'done "clicked"\n'])
    brain.gate.confirmations = False
    asyncio.run(brain.run("click this"))
    assert len(asked) == 1 and asked[0].stage == "unsure"


def test_a_click_elsewhere_does_not_ask():
    brain, _, backend, asked = unsure_brain(0.55, ["click 900 700\n", 'done "clicked"\n'])
    asyncio.run(brain.run("click this"))
    assert asked == [] and clicks(backend) == 1
    assert brain.unsure_target is not None  # still unsure about the candidates


def test_the_hint_says_it_is_uncertain():
    x, y = centre(LEFT)
    brain, provider, _, _ = unsure_brain(0.55, [f"click {x} {y}\n", 'done "clicked"\n'])
    asyncio.run(brain.run("click this"))
    first = provider.calls[0]["messages"][1].content
    assert "uncertain (about 55%)" in first and "User most likely means" not in first


@pytest.mark.parametrize(
    "answer, p",
    [
        (Answer("target", "choice", choice="a", probabilities={"a": 0.7, "b": 0.3}), 0.7),
        (Answer("target", "choice", choice="a", confidence=0.4), 0.4),
        (Answer("target", "choice", choice="a"), None),
        (Answer("target", "choice", choice="a", probabilities={"a": 1.7}), None),
        (Answer("target", "choice", choice="a", confidence=True), None),
    ],
)
def test_the_choice_confidence(answer, p):
    assert choice_confidence(answer) == p


def test_the_setting_is_checked_and_a_working_folder_cannot_change_it(tmp_path):
    from skydive.system.config import CWD_CONFIG_UNTRUSTED

    for bad in ("-0.1", "1.5", "nan"):
        path = tmp_path / "c.toml"
        path.write_text(f"act_min_confidence = {bad}\n")
        with pytest.raises(ConfigError, match="act_min_confidence"):
            load_config(path)
    (tmp_path / "ok.toml").write_text("act_min_confidence = 0\n")
    assert load_config(tmp_path / "ok.toml").act_min_confidence == 0
    assert "act_min_confidence" in CWD_CONFIG_UNTRUSTED


def test_lines_of_one_streamed_batch_ask_once_and_a_yes_runs_them_all():
    (x1, y1), (x2, y2) = centre(LEFT), centre(RIGHT)
    brain, _, backend, asked = unsure_brain(0.55, [f"click {x1} {y1}\nclick {x2} {y2}\n", 'done "clicked"\n'])
    result = asyncio.run(brain.run("click this"))
    assert len(asked) == 1 and asked[0].stage == "unsure"
    assert clicks(backend) == 2 and result.status == "done"
    assert [e["line"] for e in brain.events if e["type"] == "unsure_settled"] == [f"click {x2} {y2}"]


def test_a_no_in_a_streamed_batch_asks_once_and_runs_none_of_it():
    (x1, y1), (x2, y2) = centre(LEFT), centre(RIGHT)
    brain, _, backend, asked = unsure_brain(
        0.55, [f"click {x1} {y1}\nclick {x2} {y2}\n", 'say "Which button?"\n'], approve=False
    )
    result = asyncio.run(brain.run("click that"))
    assert len(asked) == 1 and clicks(backend) == 0
    assert result.status == "asked"
    assert not any(e["type"] == "unsure_settled" for e in brain.events)


def test_a_settled_line_keeps_the_rest_of_its_verdict():
    from skydive.policy.gate import SafetyGate, Verdict

    base = Verdict("confirm", "the floor asks", stage="floor")
    v = SafetyGate._unsure_stage(base, "unsure which element you meant")
    assert v.stage == "unsure" and v.before_unsure is base
    assert SafetyGate._unsure_stage(Verdict("deny", "no"), "unsure").before_unsure is None
