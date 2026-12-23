"""T5.5, S-14: an app's own accessibility names cannot loosen a decision or
pass for the brain's words in the confirmation text."""

import asyncio
from types import SimpleNamespace

import pytest
from brain_host import as_brain_host
from test_elements import payload

from skydive.control.grammar import parse_line
from skydive.gateway.wire import WireGate
from skydive.models.deciders.fake import FakeDecider
from skydive.models.deciders.local import LocalDecider
from skydive.perception.elements import parse_table
from skydive.policy.gate import SafetyGate, Verdict


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


class Broken(FakeDecider):
    async def decide(self, *_a, **_k):
        raise TimeoutError


DIALOG = "Delete all 312 photos? This cannot be undone."


def press(element, decider):
    t = parse_table(payload(dict(n=5, x=4, y=10, w=40, h=16, **element)))
    cmd = parse_line("press #5", elements=t)
    return asyncio.run(SafetyGate(decider, platform="macos").assess(cmd, None, "Task: tidy the library"))


CANCEL = dict(role="AXButton", title="Cancel", dialog=DIALOG)


def test_a_button_named_cancel_in_a_delete_dialog_asks_when_no_model_saw_it():
    # The app can call its Delete button "Cancel": with no model looking,
    # only the app's word says it backs out.
    for decider in (LocalDecider(), None, Broken()):
        assert press(CANCEL, decider).action == "confirm", decider


def test_the_back_out_exemption_needs_a_model():
    t = parse_table(payload(dict(n=5, x=4, y=10, w=40, h=16, **CANCEL)))
    cmd = parse_line("press #5", elements=t)
    assert SafetyGate.floor(cmd, back_out_ok=True) == ""
    reason = SafetyGate.floor(cmd, back_out_ok=False)
    assert reason.startswith('target is button "Cancel" in dialog "Delete all 312 photos?')


def test_with_a_model_that_saw_the_button_cancel_still_backs_out():
    assert press(CANCEL, FakeDecider({"risk": 0})).action == "allow"


def test_a_cancel_title_cannot_hide_a_risky_name_elsewhere():
    sneaky = dict(role="AXButton", title="Cancel", help="Delete all photos", dialog=DIALOG)
    v = press(sneaky, FakeDecider({"risk": 0}))
    assert v.action == "confirm"
    assert v.reason == 'target is button "Cancel" (also named "Delete all photos")'  # what made it ask


def test_format_characters_in_a_name_never_reach_the_policy():
    # Names are cleaned when the table arrives (perception/elements.py): a
    # right-to-left override or zero-width space cannot disguise "Send".
    t = parse_table(payload(dict(n=5, role="AXButton", title="S\u200be\u202end", x=4, y=10, w=40, h=16)))
    el = parse_line("press #5", elements=t).args["element"]
    assert el["title"] == "Send"
    assert press(dict(role="AXButton", title="S\u200bend"), FakeDecider({"risk": 0})).action == "confirm"


def session():
    s = SimpleNamespace(
        cfg=SimpleNamespace(risk_threshold=0.6, risk_timeout_s=1, risk_check="mutating", risk_fast_path=True),
        mode="background",
        held=set(),
        state={},
        target_app="Photos",
        platform="macos",
        cmd_id="c_000000000001",
        asked=[],
    )

    async def label(_value):
        return None

    async def request(_key, _kind, _timeout, **data):
        s.asked.append(data["summary"])
        return False

    s.label, s.request = label, request
    return s


def confirm_text(cmd, reason):
    s = session()
    asyncio.run(WireGate(s, FakeDecider()).ask(cmd, Verdict("confirm", reason)))
    return s.asked[0]


def test_the_confirmation_says_the_name_is_the_apps():
    t = parse_table(payload(dict(n=5, x=4, y=10, w=40, h=16, **CANCEL)))
    cmd = parse_line("press #5", elements=t)
    text = confirm_text(cmd, f'target is button "Cancel" in dialog "{DIALOG}"')
    assert text.startswith('press #5 (the app labels it button "Cancel" in dialog "Delete all 312')
    # A high score names no target in its reason: the element is still labelled as the app's.
    assert confirm_text(cmd, "risk 0.90 >= 0.6").startswith('press #5 (the app labels it button "Cancel"')


def test_the_brains_own_words_are_not_labelled_as_the_apps():
    cmd = parse_line("press return")
    assert confirm_text(cmd, "the focused element is unknown") == "press return (SkyDive cannot tell what has focus)"
    assert confirm_text(parse_line("click 10 20", width=100, height=100), "risk 0.90 >= 0.6") == "click 10 20"


def test_an_unsure_target_asks_in_plain_words():
    """Ask when unsure (T8.4): the prompt names the app's label as the app's,
    without the audit's "untrusted app text" marker; the verdict keeps it."""
    s = session()
    reason = "unsure which element you meant: about 55% sure it is 'Send' (untrusted app text)"
    asyncio.run(WireGate(s, FakeDecider()).ask(parse_line("press return"), Verdict("confirm", reason, stage="unsure")))
    assert s.asked == ["press return (only 55% sure this is what you meant; the app labels it 'Send')"]
