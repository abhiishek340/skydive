"""A page's or window's title is not a command. Seen live: typing a name into
httpbin.org/forms/post asked "target is webarea ... forms/post ...", a send,
because Chrome's focus report named the page, whose title holds its URL,
and "post" is a send word. Buttons, links and groups named Post still ask."""

import pytest

from skydive.control.grammar import parse_line
from skydive.policy.gate import SafetyGate

PAGE = "httpbin.org/forms/post - Google Chrome"


@pytest.mark.parametrize("role", ["AXWebArea", "AXWindow", "AXApplication", "document"])
@pytest.mark.parametrize("line", ['type "Third Test"', "press return", "click 10 10"])
def test_a_document_root_named_by_its_title_is_no_risky_target(role, line):
    assert SafetyGate.floor(parse_line(line), targets=[dict(role=role, title=PAGE)]) == ""


@pytest.mark.parametrize("role", ["AXButton", "AXLink", "AXGroup", "AXMenuItem"])
def test_controls_named_post_still_ask(role):
    reason = SafetyGate.floor(parse_line("press return"), targets=[dict(role=role, title="Post")])
    assert reason.startswith("target is")


def test_a_password_field_under_a_page_still_asks():
    el = dict(role="AXWebArea", title=PAGE)
    secure = dict(role="AXSecureTextField", title="Password")
    assert SafetyGate.floor(parse_line('type "x"'), targets=[el, secure]) != ""
