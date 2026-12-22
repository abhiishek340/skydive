"""Seven policy bypasses a review reproduced (on skydive/m4 at 7600128).
Each test failed before its fix. Offline: no model, no screen.

1. `skydive run --live` checked only pointer events that carry a point:
   `hold mouse` / `release mouse` (no point) and a drag reached a
   never-touch app.
2. In a terminal, Control+J, M and O run the line like Return, and a paste
   can carry a line break; none was a shell finding.
3. A per-app "ask" rule was dropped when an earlier stage already asked and
   confirmations were off.
4. The pre-send check matched an address as a substring (anna@example.com
   in joanna@example.com and anna@example.com.example.net).
5. Egress read only the query and fragment: data in the path or in the
   host labels left of the domain went out unasked.
6. A stage that raised asked with stage "error", and confirmations off
   turned that into an allow.
7. The audit log raised into the gate on text UTF-8 cannot encode.
"""

import asyncio
import json

import pytest

from skydive.control.events import HeldState, OSEvent, plan_events
from skydive.control.grammar import parse_line
from skydive.policy.audit import AuditLog, verify
from skydive.policy.categories import Category, egress_evidence
from skydive.policy.gate import SafetyGate
from skydive.policy.never_touch import REFUSAL, NeverTouch, local_refusal
from skydive.policy.recipient import check_target, names_recipient


# ------------------------------------------ 1: pointerless and drag events
def _barred_left(x, y):
    return ["1Password"] if x < 500 else ["Notes"]


def _front():
    return ["Notes"]


NT = NeverTouch(["1Password"])


@pytest.mark.parametrize("line", ["hold mouse", "release mouse"])
def test_a_pointerless_press_or_release_over_a_never_touch_app_is_refused(line):
    held = HeldState(button="left") if line.startswith("release") else HeldState()
    evs = plan_events(parse_line(line), None, held)
    assert evs and evs[0].x is None
    assert local_refusal(evs, NT, _barred_left, _front, pointer=lambda: (100, 100)) == REFUSAL
    assert local_refusal(evs, NT, _barred_left, _front, pointer=lambda: (900, 100)) == ""


def test_a_pointerless_event_with_an_unknown_pointer_is_refused():
    for ev in (OSEvent("mouse_down"), OSEvent("mouse_up")):
        assert local_refusal([ev], NT, _barred_left, _front) == REFUSAL
        assert local_refusal([ev], NT, _barred_left, _front, pointer=lambda: None) == REFUSAL


def test_a_drag_onto_a_never_touch_app_is_refused():
    drag = [OSEvent("mouse_drag", 100, 100, button="left")]
    assert local_refusal(drag, NT, _barred_left, _front, pointer=lambda: (900, 100)) == REFUSAL
    assert local_refusal([OSEvent("mouse_drag", 900, 100)], NT, _barred_left, _front) == ""


def test_a_pointerless_event_after_a_move_acts_where_the_move_went():
    evs = [OSEvent("mouse_move", 100, 100), OSEvent("mouse_down")]
    assert local_refusal(evs, NT, _barred_left, _front, pointer=lambda: (900, 100)) == REFUSAL


# ------------------------------------------------- 2: terminal line keys
def _cats(gate, line):
    return {f.category for f in gate.findings(parse_line(line))}


@pytest.mark.parametrize("line", ["press control+j", "press control+m", "press control+o", "press cmd+v"])
def test_line_running_keys_and_paste_in_a_terminal_are_shell(line):
    gate = SafetyGate(None, app_name=lambda: "Terminal")
    assert Category.SHELL in _cats(gate, line)


def test_a_key_under_a_held_control_in_a_terminal_is_shell():
    gate = SafetyGate(None, app_name=lambda: "iTerm2")
    gate.held.add("control")
    assert Category.SHELL in _cats(gate, "press j")


def test_the_same_keys_outside_a_terminal_are_not_shell():
    gate = SafetyGate(None, app_name=lambda: "Safari")
    for line in ("press control+j", "press cmd+v", "press control+o"):
        assert Category.SHELL not in _cats(gate, line)


def test_line_running_keys_and_paste_in_a_terminal_ask_with_a_model():
    from skydive.models.deciders.base import Answer

    class Low:
        name, text_only, provider = "fake", False, None

        async def decide(self, qs, text="", images=()):
            return [Answer(name=q.name, kind=q.kind, score=0.0, probability=0.99) for q in qs]

    gate = SafetyGate(Low(), app_name=lambda: "Terminal")
    target = [{"role": "AXTextArea", "title": "shell"}]
    for line in ("press control+j", "press control+m", "press cmd+v"):
        v = asyncio.run(gate.assess(parse_line(line), None, "Task: tidy files", targets=target))
        assert v.action == "confirm" and Category.SHELL in v.categories, (line, v)


# ------------------------------------- 3: app-policy ask, confirmations off
class _Table(dict):
    table = "t"


def test_an_app_policy_ask_holds_when_an_earlier_stage_asked_and_confirmations_are_off():
    els = _Table({5: {"role": "AXButton", "title": "Send"}})
    for conf in (True, False):
        gate = SafetyGate(None, confirmations=conf, app_policy={"Mail": {"ask": ["send"]}}, app_name=lambda: "Mail")
        cmd = parse_line("press #5", elements=els)
        assessed = asyncio.run(gate.assess(cmd))
        final = gate.ordered_verdict(cmd, assessed)
        assert final.action == "confirm", (conf, final)
        assert "app policy" in final.reason


def test_an_app_policy_ask_that_does_not_match_still_lets_confirmations_off_allow():
    els = _Table({5: {"role": "AXButton", "title": "Send"}})
    gate = SafetyGate(None, confirmations=False, app_policy={"Mail": {"ask": ["pay"]}}, app_name=lambda: "Mail")
    cmd = parse_line("press #5", elements=els)
    assert gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd))).action == "allow"


# -------------------------------------------------- 4: whole addresses
@pytest.mark.parametrize("shown", ["joanna@example.com", "anna@example.com.example.net", "xanna@example.com"])
def test_an_address_is_not_matched_inside_another(shown):
    check = check_target("email anna@example.com the report", [{"role": "AXTextField", "label": "To:", "value": shown}])
    assert check is not None and check.outcome == "mismatch", check


@pytest.mark.parametrize(
    "shown",
    ["anna@example.com", "Anna Lee <ANNA@example.com>", "bob@example.com, anna@example.com", "anna@example.com."],
)
def test_the_whole_address_still_matches(shown):
    assert names_recipient(shown, "anna@example.com")


# ------------------------------------------------- 5: path and host data
@pytest.mark.parametrize(
    "url",
    [
        "https://x.io/Anna-Lee-IBAN-DE89370400440532013000-balance-12k-pin-4821",
        "https://anna-lee-iban-de89370400440532013000.x.io/",
        "https://x.io/YW5uYUBleGFtcGxlLmNvbTpodW50ZXIy",
        "https://x.io/anna%40example.com",
        "https://x.io/" + "word-" * 30,
        "https://" + "a-b-c-d-e-f-g-h-" * 4 + ".x.io/",
        "https://anna:hunter2@example.net/",
    ],
)
def test_data_in_the_path_or_host_is_egress(url):
    assert egress_evidence(url), url
    gate = SafetyGate(None)
    assert Category.EGRESS in {f.category for f in gate.findings(parse_line(f'type "{url}"'))}


@pytest.mark.parametrize(
    "url",
    [
        "https://en.wikipedia.org/wiki/List_of_countries_and_dependencies_by_population",
        "https://de.wikipedia.org/wiki/Donaudampfschifffahrtsgesellschaftskapit%C3%A4n",
        "https://stackoverflow.com/questions/12345678/how-to-merge-two-dictionaries-in-a-single-expression-in-python",
        "https://www.amazon.co.uk/Sony-WH-1000XM5-Cancelling-Headphones-Black/dp/B09Y2MYL5C",
        "https://www.nytimes.com/2026/12/21/us/politics/congress-budget-vote-shutdown-deadline.html",
        "https://x.com/someuser/status/1745678901234567890",
        "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
        "https://www.google.com/maps/place/Pike+Place+Market/@47.6097,-122.3422,17z",
        "https://my-project-git-feature-branch-team.vercel.app/",
        "https://storage-account.blob.core.windows.net/container/file.pdf",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "mailto:anna@example.com",
    ],
)
def test_ordinary_links_are_not_egress(url):
    assert egress_evidence(url) == "", url


# ------------------------------------------------- 6: a stage that raised
@pytest.mark.parametrize("line", ["click 10 10", "press return"])
def test_a_stage_that_raised_asks_even_with_confirmations_off(line):
    gate = SafetyGate(None, confirmations=False)
    cmd = parse_line(line)
    assessed = asyncio.run(gate.assess(cmd, targets=[None], under=""))
    assert assessed.stage == "error"
    assert gate.ordered_verdict(cmd, assessed).action == "confirm"


def _raising(*args, **kwargs):
    raise RuntimeError("a stage broke")


def test_a_stage_that_raised_in_a_never_touch_app_denies(monkeypatch):
    # The first thing the pipeline does (reading the action) raises, before
    # the never-touch stage ran.
    gate = SafetyGate(None, confirmations=False, never_touch=["1Password"], app_name=lambda: "1Password")
    monkeypatch.setattr(gate, "findings", _raising)
    cmd = parse_line("click 10 10")
    v = gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd)))
    assert v.action == "deny" and "never-touch" in v.reason


def test_a_stage_that_raised_under_an_app_policy_deny_denies(monkeypatch):
    gate = SafetyGate(None, confirmations=False, app_policy={"Mail": {"deny": ["all"]}}, app_name=lambda: "Mail")
    monkeypatch.setattr(gate, "findings", _raising)
    cmd = parse_line("click 10 10")
    v = gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd)))
    assert v.action == "deny" and "app policy" in v.reason


def test_a_stage_that_raised_with_a_broken_never_touch_check_still_asks(monkeypatch):
    gate = SafetyGate(None, confirmations=False, never_touch=["1Password"], app_name=lambda: "Notes")
    monkeypatch.setattr(gate, "findings", _raising)
    monkeypatch.setattr(gate, "never_touch_rule", _raising)
    cmd = parse_line("click 10 10")
    v = gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd)))
    assert v.action == "confirm" and v.stage == "error"


# ---------------------------------------------------- 7: the audit log
def test_the_audit_log_never_raises_on_text_utf8_cannot_encode(tmp_path):
    log = AuditLog(tmp_path)
    gate = SafetyGate(None, audit=log, app_name=lambda: "Notes\udc80")
    verdict = asyncio.run(gate.check(parse_line("click 10 10")))
    assert verdict.action in ("allow", "confirm", "deny")
    log.record("odd", value=object(), text="x\ud800y")
    log.close()
    assert verify(log.path).ok
    records = [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]
    decision = next(r for r in records if r["kind"] == "decision")
    assert decision["app"].startswith("Notes")
    assert any(r["kind"] == "odd" for r in records)
