"""Pre-send target check (T8.3, upstream #131).

Re-implements the idea of upstream PR #188 by @giampaolocasolla; these
tests are SkyDive's own.
"""

import asyncio

import pytest
from test_brain import make

from skydive.control.grammar import parse_line
from skydive.models.deciders.fake import FakeDecider
from skydive.perception.elements import ElementStore, parse_table
from skydive.policy.gate import SafetyGate
from skydive.policy.recipient import (
    TargetCheck,
    check_target,
    names_recipient,
    recipient_fields,
    task_recipient,
)

W, H = 1280, 831
TO_BOB = {"n": 1, "role": "AXTextField", "label": "To:", "value": "Bob Smith", "x": 100, "y": 50, "w": 300, "h": 24}
TO_ANNA = {**TO_BOB, "value": "Anna Lee <anna@example.com>"}
SEND = {"n": 2, "role": "AXButton", "title": "Send", "x": 500, "y": 50, "w": 60, "h": 24}
BODY = {
    "n": 3,
    "role": "AXTextArea",
    "label": "Message body",
    "value": "Hi Anna",
    "x": 100,
    "y": 100,
    "w": 500,
    "h": 200,
}


# ------------------------------------------------------------- the task


@pytest.mark.parametrize(
    "task, who",
    [
        ("tell Anna I'm late", "Anna"),
        ("reply to Anna", "Anna"),
        ("send the file to Anna Lee", "Anna Lee"),
        ("let Anna know I'm late", "Anna"),
        ("email anna@example.com the report", "anna@example.com"),
        ("DM @anna about lunch", "@anna"),
        ("message to Anna saying hi", "Anna"),
        ("say hi to Zoë", "Zoë"),
        ("tell Anna to send it to Bob", "Anna"),  # the earliest wins
        ("go to Gmail and email Bob", "Bob"),
        ("write a reply to Anna's message", "Anna"),
        ("Tell Anna Happy birthday", "Anna"),  # a greeting is not a surname
        ("Reply to Anna Lee's email", "Anna Lee"),
    ],
)
def test_the_recipient_the_task_names(task, who):
    assert task_recipient(task) == who


@pytest.mark.parametrize(
    "task",
    [
        "type the text Hello",
        "send the file to the team",
        "reply to the last email",
        "let me know",
        "open Mail",
        "search for Anna",
        "",
    ],
)
def test_tasks_that_name_no_recipient(task):
    assert task_recipient(task) is None
    assert check_target(task, [TO_BOB]) is None


# ---------------------------------------------------------- the screen


def test_only_recipient_and_header_fields_count():
    rows = [
        TO_BOB,
        {"role": "AXStaticText", "title": "Cc: Carol"},
        {"role": "AXStaticText", "title": "Chat with Dana"},
        BODY,  # a message body is not a recipient
        {"role": "AXSearchField", "placeholder": "Search", "value": "Anna"},
        {"role": "AXButton", "title": "Reply to all"},
        {"role": "AXTextArea", "placeholder": "Message to Bob"},  # a compose placeholder
        {"role": "AXTextField", "label": "To:", "value": ""},  # empty: nothing to compare
    ]
    assert recipient_fields(rows) == [("To", "Bob Smith"), ("Cc", "Carol"), ("header", "Dana")]


@pytest.mark.parametrize(
    "who, recipient, ok",
    [
        ("Anna Lee <anna@example.com>", "Anna", True),
        ("Anna Lee", "Anna Lee", True),
        ("Anna Smith", "Anna Lee", True),  # the first name decides; a match never skips a confirmation
        ("Zoe Martin", "Zoë", True),  # accents
        ("Anna's phone", "Anna", True),  # possessive
        ("Annabel Ray", "Anna", False),  # whole words only
        ("Ann", "Anna", False),
        ("anna@example.com", "anna@example.com", True),
        ("bob@example.com", "anna@example.com", False),
        ("Bob Smith", "Anna", False),
    ],
)
def test_matching_a_field(who, recipient, ok):
    assert names_recipient(who, recipient) is ok


def test_the_three_outcomes():
    assert check_target("tell Anna I'm late", [TO_ANNA]).outcome == "match"
    mismatch = check_target("tell Anna I'm late", [TO_BOB, BODY])
    assert mismatch.outcome == "mismatch"
    assert "'Anna'" in mismatch.evidence and "'Bob Smith'" in mismatch.evidence and "untrusted" in mismatch.evidence
    unsure = check_target("tell Anna I'm late", [BODY])
    assert unsure.outcome == "unsure" and "could not check" in unsure.evidence
    # Any field naming the recipient is a match, even beside another.
    assert check_target("reply to Anna", [TO_BOB, {"role": "AXStaticText", "title": "Cc: Anna Lee"}]).outcome == "match"


def test_app_text_in_the_evidence_is_capped():
    long = {**TO_BOB, "value": "Bob " + "x" * 500}
    assert len(check_target("tell Anna hi", [long]).evidence) < 250


# ------------------------------------------------------------- the gate


def send_line():
    table = parse_table({"table": "t", "frame_seq": 1, "frame": [W, H], "elements": [TO_BOB, SEND]})
    return parse_line("press #2", width=W, height=H, elements=table)


def assess(check, **gate_kw):
    decider = FakeDecider({"risk": 0})
    gate = SafetyGate(decider, **gate_kw)

    async def run():
        v = await gate.assess(send_line(), recipient=check)
        return await gate.finalize(send_line(), v)

    return asyncio.run(run()), decider


MISMATCH = TargetCheck(
    "mismatch", "Anna", "the task names 'Anna' but the app shows To 'Bob Smith' (untrusted app text)"
)
MATCH = TargetCheck("match", "Anna", "To 'Anna Lee' matches 'Anna' (untrusted app text)")


def test_a_send_to_the_wrong_recipient_is_denied_even_with_confirmations_off():
    for confirmations in (True, False):
        v, _ = assess(MISMATCH, confirmations=confirmations)
        assert v.action == "deny" and v.stage == "target"
        assert v.reason.startswith("wrong recipient: ") and v.target_check.startswith("mismatch: ")
        assert MISMATCH.evidence in v.evidence


def test_a_match_only_adds_evidence_and_never_skips_the_question():
    without, _ = assess(None)
    v, _ = assess(MATCH)
    assert v.action == without.action == "confirm"  # a send asks either way
    assert v.target_check == f"match: {MATCH.evidence}" and MATCH.evidence in v.evidence
    assert v.stage == without.stage


def test_lines_that_are_not_sends_are_never_checked():
    gate = SafetyGate(FakeDecider({"risk": 0}))
    click = parse_line("click 10 10", width=W, height=H)
    v = asyncio.run(gate.assess(click, recipient=MISMATCH))
    assert v.action == "allow" and not v.target_check


def test_the_check_adds_no_decider_call():
    _, plain = assess(None)
    _, checked = assess(MISMATCH)
    assert len(checked.calls) == len(plain.calls)


# ------------------------------------------------------------ the brain


def brain_with(rows, script, task, approve=True, **cfg):
    brain, provider, backend, decider = make(
        script,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        dry_run=False,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
        **cfg,
    )
    store = ElementStore()
    store.put(parse_table({"table": "t", "frame_seq": 10_000, "frame": [W, H], "elements": rows}))
    brain.elements = store
    asked = []

    async def confirm(cmd, verdict):
        asked.append(verdict)
        return approve

    brain.gate.confirm, brain.gate.live = confirm, True
    return brain, provider, backend, decider, asked


def test_a_blocked_send_replans_instead_of_stopping():
    brain, provider, backend, _, asked = brain_with(
        [TO_BOB, SEND], ["press #2\n", 'say "I could not find Anna\'s chat"\n'], "tell Anna I'm late"
    )
    result = asyncio.run(brain.run("tell Anna I'm late"))
    assert asked == []  # denied before any question
    assert not backend.posted and not any(c.startswith("press #2 (ok") for c in brain.confirmed)
    assert result.status == "asked"  # the model got another turn and said so
    second_prompt = provider.calls[1]["messages"][1].content
    assert "was blocked: wrong recipient" in second_prompt and "Bob Smith" in second_prompt
    line = [e for e in result.receipt["lines"] if e["line"] == "press #2"][0]
    assert line["verdict"] == "deny" and line["result"].startswith("denied: wrong recipient")
    assert result.receipt["evidence"][0].startswith("mismatch: ")


def test_a_matching_send_asks_with_the_evidence_and_the_done_check_looks_for_it():
    # A pixel click on the Send button gets the same check as `press #2`.
    brain, _, backend, decider, asked = brain_with(
        [TO_ANNA, SEND], ["click 530 62\n", 'done "sent"\n'], "tell Anna I'm late"
    )
    result = asyncio.run(brain.run("tell Anna I'm late"))
    assert len(asked) == 1 and asked[0].target_check.startswith("match: ")
    assert any(e.kind == "mouse_down" for e in backend.posted)  # approved, it ran
    done_texts = [c["text"] for c in decider.calls if c["questions"] == ["step_done"]]
    assert done_texts and "Expected evidence: the message or item was sent to 'Anna'" in done_texts[-1]
    assert result.receipt["evidence"][0].startswith("match: ")


def test_a_task_without_a_recipient_is_unchanged():
    brain, _, _, decider, asked = brain_with([TO_BOB, SEND], ["press #2\n", 'done "sent"\n'], "press send")
    result = asyncio.run(brain.run("press send"))
    assert len(asked) == 1 and not asked[0].target_check
    assert result.receipt["evidence"] == []
    assert all("Expected evidence" not in c["text"] for c in decider.calls)


def test_the_app_confirmation_names_the_recipient_check():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from skydive.gateway.wire import WireGate
    from skydive.policy.gate import Verdict
    from skydive.system.config import Config

    session = SimpleNamespace(
        cfg=Config(), mode="background", held=set(), label=AsyncMock(), request=AsyncMock(return_value=True)
    )
    session.cmd_id = "c_000000000001"
    gate = WireGate(session, None)
    verdict = Verdict("confirm", 'target is button "Send"', target_check=f"match: {MATCH.evidence}")
    assert asyncio.run(gate.ask(send_line(), verdict)) is True
    summary = session.request.await_args.kwargs["summary"]
    assert summary.endswith(f"— recipient match: {MATCH.evidence}")
