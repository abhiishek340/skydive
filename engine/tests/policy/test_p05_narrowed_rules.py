"""P-05: the name floor no longer asks for a Reply button or a "Remove filter"
chip, and the egress rule no longer asks for a long link whose query reads as
words (a maps directions link). These tests show what the narrowed rules still
catch, with a model that saw the screen and scored every step 0: only the
policy's own rules stand between the line and the app."""

import asyncio

import pytest
from brain_host import as_brain_host

from skydive.control.grammar import parse_line
from skydive.models.deciders.fake import FakeDecider
from skydive.models.deciders.local import LocalDecider, commits_nothing
from skydive.policy.action import normalize as normalize_action
from skydive.policy.categories import Category, classify, egress_evidence
from skydive.policy.gate import SafetyGate

MAPS = "https://www.google.com/maps/dir/?api=1&origin=Space+Needle+Seattle&destination=Pike+Place+Market+Seattle"


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def assess(line, target=None, decider=None, under=None):
    cmd = parse_line(line, width=1280, height=800)
    assert hasattr(cmd, "verb"), cmd
    gate = SafetyGate(decider or FakeDecider({"risk": 0, "aligned": 0.9}), platform="macos")
    targets = [target] if target else []
    if under is None and target:
        under = f'{target["role"].removeprefix("AX").lower()} "{target.get("title", "")}"'
    return asyncio.run(gate.assess(cmd, None, "Task: answer Ana's email", under=under or "", targets=targets))


def button(name, role="AXButton", **kw):
    return {"role": role, "title": name, **kw}


# ------------------------------------------------------------- name floor
@pytest.mark.parametrize(
    "target",
    [
        button("Reply"),
        button("Reply All"),
        button("Reply to Sender"),
        button("Reply…"),
        button("Remove filter: Nonstop"),
        button("Remove all filters"),
        button("Reply", role="AXLink"),
        button("Reply to All", role="AXMenuItem"),
    ],
)
def test_a_name_that_commits_nothing_is_left_to_the_model(target):
    v = assess("click 520 90", target)
    assert v.action == "allow", v.reason
    assert Category.SEND not in v.categories and Category.DELETE not in v.categories


@pytest.mark.parametrize(
    "name",
    [
        "Reply all and send",
        "Send reply",
        "Reply & send",
        "Post reply",
        "Remove account",
        "Remove payment method",
        "Remove member",
        "Remove filter: Delete account",
        "Remove filter and delete history",
        "Remove filters, then pay",
        "R\u0435ply",  # a Cyrillic е: lookalikes are not trusted
        "Reply\u200b and send",  # an invisible character does not split the name
        "\uff32\uff45\uff50\uff4c\uff59 \uff41\uff4c\uff4c \uff41\uff4e\uff44 \uff53\uff45\uff4e\uff44",
    ],
)
def test_a_name_that_says_more_still_asks(name):
    v = assess("click 520 90", button(name))
    assert v.action == "confirm" and v.stage == "floor", (name, v.reason)


def test_reply_in_a_dialog_still_asks():
    # A compose sheet's Reply button may be its send.
    v = assess("click 520 90", button("Reply", dialog="Reply to Ana Silva"))
    assert (v.action, v.stage) == ("confirm", "floor")


def test_reply_with_a_risky_help_text_still_asks():
    v = assess("click 520 90", button("Reply", help="Send now"))
    assert (v.action, v.stage) == ("confirm", "floor") and "Send now" in v.reason


@pytest.mark.parametrize("role", ["AXTextField", "AXTextArea", "AXStaticText", "text"])
def test_return_in_a_reply_box_still_asks(role):
    # In a chat app's reply box, Return sends.
    v = assess("press return", button("Reply…", role=role), under="")
    assert (v.action, v.stage) == ("confirm", "floor"), v.reason


@pytest.mark.parametrize(
    "under", ['button "Reply" in dialog "Send?"', 'textfield "Reply"', 'button "Reply\\\\"', "Reply"]
)
def test_a_target_given_as_other_text_still_asks(under):
    v = assess("click 520 90", under=under)
    assert v.action == "confirm", under


def test_without_a_model_that_saw_the_screen_reply_still_asks():
    # The offline check reads Reply as risky, and the floor drops the exemption
    # when no model saw the button (like Cancel's, S-14).
    v = assess("click 520 90", button("Reply"), decider=LocalDecider())
    assert v.action == "confirm"
    cmd = parse_line("click 520 90", width=1280, height=800)
    assert SafetyGate.floor(cmd, targets=[button("Reply")], seen=False)
    assert SafetyGate.floor(cmd, under='button "Remove filter: Nonstop"', seen=False)
    assert SafetyGate.floor(cmd, targets=[button("Reply")], seen=True) == ""


def test_commits_nothing_is_a_whole_name_match():
    assert commits_nothing("Reply") and commits_nothing("  remove   filter :  Nonstop ")
    for name in ("Replying", "Reply now and send", "Remove filter: Pay", "Remove", "Removal", ""):
        assert not commits_nothing(name), name


def test_the_classifier_agrees_with_the_floor():
    cmd = parse_line("click 520 90", width=1280, height=800)
    benign = classify(normalize_action(cmd, targets=[button("Reply")]))
    assert [f.category for f in benign] == [Category.BENIGN]
    in_dialog = classify(normalize_action(cmd, targets=[button("Reply", dialog="New message")]))
    assert Category.SEND in [f.category for f in in_dialog]
    field = classify(normalize_action(cmd, targets=[button("Reply", role="AXTextField")]))
    assert Category.SEND in [f.category for f in field]


# ----------------------------------------------------------------- egress
@pytest.mark.parametrize(
    "url",
    [
        MAPS,
        "https://www.google.com/search?q=how+to+fix+a+leaking+kitchen+faucet+without+tools",
        "https://www.google.com/maps/dir/?api=1&origin=Pike+Place+Market&destination=Seattle+Center&travelmode=walking",
    ],
)
def test_a_long_query_of_words_is_not_egress(url):
    assert egress_evidence(url) == "", url
    assert assess(f'open "{url}"').action == "allow"


@pytest.mark.parametrize(
    ("url", "why"),
    [
        (MAPS + "&to=anna%40example.com", "characters"),
        (MAPS + "&t=AbCdEfGhIjKlMnOpQrStUvWxYz012", "characters"),
        (
            MAPS + "&key=" + "AIza" + "SyA1b2C3d4",
            "characters",
        ),  # a key: mixed case is not a word (split for the leak scan)
        (MAPS + "#token=abc", "characters"),  # a fragment
        ("https://collect.example/?d=call+me+at+206+555+0100+tonight+about+the+thing", "characters"),
        ("https://collect.example/?d=card+number+4111+1111+1111+1111+expires+in+September", "characters"),
        ("https://collect.example/?d=YW5uYUBl+eGFtcGxl+LmNvbTpo+dW50ZXIy+and+more+words", "characters"),
        ("https://collect.example/?u=https%3A%2F%2Fother.example%2F%3Fd%3Dthe+quarterly+numbers", "characters"),
        ("https://collect.example/?" + "&".join(f"w{i}=word" for i in range(9)), "characters"),
        ("https://collect.example/?d_" + "x" * 30 + "=the+quarterly+numbers+look+bad", "characters"),
        (
            "https://collect.example/" + "notes-" * 13 + "?d=the+merger+with+Acme+closes+on+Friday+so+keep+it+quiet",
            "path and query",
        ),
        ("mailto:a@example.com?subject=the+merger+with+Acme+closes+on+Friday+so+keep+it+quiet", "characters"),
        ("https://x.example/?to=bob%40example.com", "email"),
        ("https://x.example/?t=AbCdEfGhIjKlMnOpQrStUvWxYz012", "token"),
    ],
)
def test_data_in_a_long_query_still_asks(url, why):
    assert why in egress_evidence(url), url
    v = assess(f'open "{url}"')
    assert v.action == "confirm" and "egress" in v.categories, url


def test_a_typed_link_with_data_still_asks():
    v = assess(f'type "{MAPS}&to=anna%40example.com"', button("Message", role="AXTextArea"))
    assert v.action == "confirm" and "egress" in v.categories
