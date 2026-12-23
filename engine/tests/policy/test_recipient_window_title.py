"""P-14: the focused window's title (client.state `window_title`) is one more
source for the pre-send recipient check.

A chat app that shows the contact only as plain text in its header names
them in its window title ("Anna Lee - WhatsApp"): that counts as a match, as
a "Chat with" header row does. The title is untrusted screen text: it never
turns a mismatch into a match when an element row names someone else, a
title that conflicts with a matching row makes the check unsure, and a
malformed title is ignored. No model is called.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from test_brain import make

from skydive.gateway.session import Session
from skydive.gateway.wire import SessionBrain
from skydive.models.deciders.fake import FakeDecider
from skydive.perception.elements import ElementStore, parse_table
from skydive.policy.recipient import MAX_TITLE, check_target, clean_title
from skydive.system.config import Config

W, H = 1280, 831
TO_BOB = {"n": 1, "role": "AXTextField", "label": "To:", "value": "Bob Smith", "x": 100, "y": 50, "w": 300, "h": 24}
TO_ANNA = {**TO_BOB, "value": "Anna Lee <anna@example.com>"}
SEND = {"n": 2, "role": "AXButton", "title": "Send", "x": 500, "y": 50, "w": 60, "h": 24}
BODY = {"n": 3, "role": "AXTextArea", "label": "Message", "value": "", "x": 100, "y": 100, "w": 500, "h": 200}
TASK = "tell Anna I'm late"


# ------------------------------------------------------------- the check


@pytest.mark.parametrize(
    "title",
    ["Anna Lee - WhatsApp", "(3) Anna • Messenger", "Chat with Anna", "Signal — Anna Lee", "anna lee | Telegram"],
)
def test_a_contact_named_only_in_the_title_matches(title):
    check = check_target(TASK, [BODY, SEND], title=title)
    assert check.outcome == "match"
    assert "window title" in check.evidence and "untrusted" in check.evidence


def test_without_a_title_the_same_window_is_unsure():
    assert check_target(TASK, [BODY, SEND]).outcome == "unsure"
    assert check_target(TASK, [BODY, SEND], title=None).outcome == "unsure"


@pytest.mark.parametrize("title", ["WhatsApp", "Annabelle - WhatsApp", "Joanna | Messenger", "Inbox (12)"])
def test_a_title_that_does_not_name_them_stays_unsure(title):
    # Most titles name an app or a folder, not a person: no mismatch from them.
    assert check_target(TASK, [BODY, SEND], title=title).outcome == "unsure"


def test_an_explicit_chat_title_naming_someone_else_is_a_mismatch():
    # "Chat with Bob" in the title says who, as the same header row would.
    check = check_target(TASK, [BODY, SEND], title="Chat with Bob")
    assert check.outcome == "mismatch" and "'Bob'" in check.evidence


def test_a_title_never_turns_a_mismatching_to_field_into_a_match():
    for title in ("Anna Lee - WhatsApp", "Chat with Anna", "Anna"):
        check = check_target(TASK, [TO_BOB, SEND], title=title)
        assert check.outcome == "mismatch", title
        assert "'Bob Smith'" in check.evidence


def test_a_title_conflicting_with_a_matching_to_field_is_unsure():
    check = check_target(TASK, [TO_ANNA, SEND], title="Chat with Bob")
    assert check.outcome == "unsure"
    assert "'Chat with Bob'" in check.evidence and "untrusted" in check.evidence


def test_a_title_agreeing_with_the_to_field_or_saying_nothing_keeps_the_match():
    assert check_target(TASK, [TO_ANNA, SEND], title="Chat with Anna").outcome == "match"
    assert check_target(TASK, [TO_ANNA, SEND], title="New Message").outcome == "match"


@pytest.mark.parametrize("title", [42, ["Anna"], {"name": "Anna"}, b"Anna", "", "   ", "\x00\x07\n\t", "\u202e\u200f"])
def test_a_malformed_title_is_ignored(title):
    assert check_target(TASK, [BODY, SEND], title=title).outcome == "unsure"
    assert check_target(TASK, [TO_ANNA, SEND], title=title).outcome == "match"


def test_title_text_in_the_evidence_is_capped_and_cleaned():
    title = "Anna\x1b[31m " + "x" * 500 + "\u202e"
    check = check_target(TASK, [BODY, SEND], title=title)
    assert check.outcome == "match"
    assert "\x1b" not in check.evidence and "\u202e" not in check.evidence
    assert len(check.evidence) < 250  # quoted and capped like any field text


def test_clean_title():
    assert clean_title("  Anna\tLee\n- WhatsApp ") == "Anna Lee - WhatsApp"
    assert clean_title("Anna\u202eeeL") == "AnnaeeL"  # bidi controls go
    assert clean_title("A" * 900) == "A" * MAX_TITLE
    assert clean_title("x" * 199 + " y") == "x" * 199  # as the clients cut it: no trailing space
    assert MAX_TITLE == 200
    for bad in (None, 3, ["x"], "", " \x00 "):
        assert clean_title(bad) is None


# ------------------------------------------------------------- the brain


def brain_with(rows, script, title, approve=True):
    brain, provider, backend, decider = make(
        script,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        dry_run=False,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
    )
    store = ElementStore()
    store.put(parse_table({"table": "t", "frame_seq": 10_000, "frame": [W, H], "elements": rows}))
    brain.elements = store
    brain.window_title = lambda: title
    asked = []

    async def confirm(cmd, verdict):
        asked.append(verdict)
        return approve

    brain.gate.confirm, brain.gate.live = confirm, True
    return brain, provider, backend, asked


def test_the_brain_checks_a_send_against_the_window_title():
    brain, _, _, asked = brain_with([BODY, SEND], ["press #2\n", 'done "sent"\n'], "Anna Lee - WhatsApp")
    result = asyncio.run(brain.run(TASK))
    assert len(asked) == 1 and asked[0].target_check.startswith("match: ")  # still asks: a send
    assert result.receipt["evidence"][0].startswith("match: ")


def test_the_brain_still_denies_a_send_to_the_wrong_to_field_whatever_the_title():
    brain, _, backend, asked = brain_with([TO_BOB, SEND], ["press #2\n", 'say "wrong chat"\n'], "Chat with Anna")
    result = asyncio.run(brain.run(TASK))
    assert asked == [] and not backend.posted
    assert result.receipt["evidence"][0].startswith("mismatch: ")


# ------------------------------------------------------- client.state ingress


def session(never_touch=(), platform=None):
    s = Session(Config(provider="fake", decider="fake", never_touch=list(never_touch)))
    s.platform = platform
    return s


def report(s, **state):
    asyncio.run(s._on_client_state({"held": [], "pointer": {"x": 1, "y": 1}, **state}, "client.state"))


def test_a_reported_title_is_kept_cleaned_and_capped():
    s = session()
    report(s, frontmost_app="WhatsApp", window_title="Anna\tLee - " + "x" * 400)
    assert s.state["window_title"].startswith("Anna Lee - ")
    assert len(s.state["window_title"]) == MAX_TITLE


@pytest.mark.parametrize("title", [42, ["Anna"], {"a": 1}, None, "", "\x00\x01"])
def test_a_malformed_reported_title_is_dropped_not_an_error(title):
    s = session()
    report(s, frontmost_app="WhatsApp", window_title=title)
    assert "window_title" not in s.state
    assert s.state["frontmost_app"] == "WhatsApp"  # the rest of the report stands


def test_a_report_without_a_title_forgets_the_older_one():
    # Switching to an app with no title (or one the client must not report)
    # never leaves the previous app's title behind.
    s = session()
    report(s, frontmost_app="WhatsApp", window_title="Anna Lee - WhatsApp")
    report(s, frontmost_app="Notes")
    assert "window_title" not in s.state


@pytest.mark.parametrize(
    "platform, front, entry",
    [("macos", "1Password 8", "1Password"), ("windows", "keepass", "KeePass.exe"), ("linux", "keepassxc", "keepassxc")],
)
def test_a_never_touch_apps_title_never_arrives(platform, front, entry):
    s = session(never_touch=[entry], platform=platform)
    report(s, frontmost_app=front, window_title="Vault - Anna's passwords")
    assert "window_title" not in s.state
    hints = SimpleNamespace(hints=[], private_hints=[])
    s._add_hints(hints, planning=False, guide=False)
    assert all("Vault" not in h for h in hints.hints), "nor reaches the planner"


@pytest.mark.parametrize("unnamed", [{"frontmost_app": None}, {}])
def test_a_title_whose_app_this_report_does_not_name_never_arrives_with_a_list_set(unnamed):
    # Whose title it is cannot be checked against the never-touch list: the
    # report names no app (null, or left out as the macOS client leaves out
    # a null), and an app named by an earlier report is not this title's.
    s = session(never_touch=["1Password"], platform="macos")
    report(s, frontmost_app="Notes", window_title="Groceries")
    assert s.state["window_title"] == "Groceries"
    report(s, window_title="Vault - Anna's passwords", **unnamed)
    assert "window_title" not in s.state
    # Without a list there is nothing to keep out.
    s = session(platform="macos")
    report(s, window_title="Groceries", **unnamed)
    assert s.state["window_title"] == "Groceries"


def test_the_title_reaches_the_planner_as_untrusted_client_state():
    s = session()
    report(s, frontmost_app="WhatsApp", window_title="Anna Lee - WhatsApp")
    hints = SimpleNamespace(hints=[], private_hints=[])
    s._add_hints(hints, planning=False, guide=False)
    (hint,) = [h for h in hints.hints if h.startswith("Client state (untrusted): ")]
    assert json.loads(hint.split(": ", 1)[1])["window_title"] == "Anna Lee - WhatsApp"


def test_the_session_brain_reads_the_title_from_the_last_report():
    s = session()
    brain = SessionBrain.__new__(SessionBrain)
    brain.executor = SimpleNamespace(s=s)
    assert brain.window_title() is None
    report(s, frontmost_app="WhatsApp", window_title="Anna Lee - WhatsApp")
    assert brain.window_title() == "Anna Lee - WhatsApp"
    s.state["window_title"] = ["not", "text"]  # whatever got in, only text counts
    assert brain.window_title() is None
