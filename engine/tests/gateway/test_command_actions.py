"""Typed actions on computer.commands (T12.3): each line the brain sends carries
`action` (its verb, kind and the gate's categories), additive in v1. The line
stays the instruction; these fields only describe it."""

import asyncio
import json
from pathlib import Path

from jsonschema import Draft202012Validator
from test_gate_fast_path import run_task

from skydive.control import drawing as draw
from skydive.control.grammar import ACTION_KINDS, ELEMENT_VERBS, MUTATING, VERBS, action_kind, parse_line
from skydive.gateway.wire import action_note
from skydive.policy.categories import Category
from skydive.policy.gate import Verdict

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "spec/skydive-protocol.v1.json").is_file())
SPEC = json.loads((ROOT / "spec/skydive-protocol.v1.json").read_text(encoding="utf-8"))
ACTION = SPEC["$defs"]["CommandAction"]
CHECK = Draft202012Validator({"$defs": SPEC["$defs"], "$ref": "#/$defs/CommandAction"})


def test_kinds_and_categories_match_the_spec():
    assert set(ACTION_KINDS.values()) | {"other"} == set(ACTION["properties"]["kind"]["enum"])
    assert {str(c) for c in Category} == set(ACTION["properties"]["categories"]["items"]["enum"])


def test_every_acting_verb_has_a_kind():
    # A verb that changes the outside world never reads as "other".
    for verb in MUTATING:
        assert action_kind(verb) != "other", verb
    assert {action_kind(v) for v in ELEMENT_VERBS} == {"element"}
    assert action_kind("type") == "text" and action_kind("press") == "keys" and action_kind("open") == "app"
    assert {action_kind(v) for v in draw.ALL_DRAW_VERBS} == {"draw"}
    assert action_kind("point_at") == "show" and action_kind("say") == "other"
    assert set(ACTION_KINDS) <= VERBS | ELEMENT_VERBS | {"point_at", "el_point"} | draw.ALL_DRAW_VERBS


def test_note_validates_against_the_spec():
    cmd = parse_line("click 10 20")
    plain = action_note(cmd, Verdict("allow", categories=("benign",), risk=0.02))
    assert plain == {"verb": "click", "kind": "pointer", "categories": ["benign"], "asked": False, "risk": 0.02}
    asked = action_note(
        parse_line("press cmd+return"), Verdict("allow", categories=("send", "send"), risk=1.7, answered=True)
    )
    assert asked["asked"] is True and asked["categories"] == ["send"] and asked["risk"] == 1.0
    fast = action_note(parse_line('type "hi"'), Verdict("allow", fast=True))
    assert fast == {"verb": "type", "kind": "text", "categories": [], "asked": False, "fast": True}
    for note in (plain, asked, fast):
        assert not list(CHECK.iter_errors(note)), note


def test_lines_sent_to_the_client_carry_their_action(monkeypatch):
    sent = []
    asyncio.run(run_task(monkeypatch, 'type #1 "Jev"\npress #2\nclick 60 50\ndone "searched"\n', sent=sent))
    actions = {c["line"]: c.get("action") for c in sent}
    assert actions['type #1 "Jev"']["verb"] == "el_type"
    assert actions['type #1 "Jev"']["kind"] == "element" and actions['type #1 "Jev"']["fast"] is True
    assert actions["press #2"]["kind"] == "element" and "fast" not in actions["press #2"]
    assert actions["press #2"]["risk"] == 0.0  # the decider scored it
    assert actions["click 60 50"]["kind"] == "pointer"  # on no listed element: stays a pixel click
    for line, action in actions.items():
        assert action is not None, line
        assert action["asked"] is False  # nothing asked in this run
        assert not list(CHECK.iter_errors(action)), (line, action)


def test_an_approved_line_says_it_was_asked(monkeypatch):
    # press #3 is the Send button: the floor asks; this client approves.
    sent = []
    ran, _ = asyncio.run(run_task(monkeypatch, 'type #1 "hi"\npress #3\ndone "sent"\n', sent=sent, approve=True))
    assert "press #3" in ran
    action = next(c["action"] for c in sent if c["line"] == "press #3")
    assert action["asked"] is True and "send" in action["categories"]


def test_a_line_resent_after_a_failed_fast_path_carries_the_new_verdict(monkeypatch):
    sent = []

    def reply(c):
        return dict(ok=False, error="ax_focus_failed") if c.get("ax_only") else {}

    asyncio.run(run_task(monkeypatch, 'type #1 "Jev"\ndone "typed"\n', reply=reply, sent=sent))
    typed = [c["action"] for c in sent if c["line"] == 'type #1 "Jev"']
    assert typed[0].get("fast") is True and "fast" not in typed[1] and typed[1]["risk"] == 0.0
