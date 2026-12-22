"""T5.3, S-01, decision D-012: when no safety model can see the screen, Drive
is refused and blind actions ask in Background. Dry-run, Guide and instant
commands are unchanged; with a model decider nothing changes."""

import asyncio
from types import SimpleNamespace

import pytest
from brain_host import as_brain_host
from test_elements import FIELD, SEARCH, SEND, payload
from test_server import frame, send, until
from ws_test_server import socket_dir, ws_connection

from skydive.control.grammar import parse_line
from skydive.gateway.hub import Hub
from skydive.gateway.session import Session
from skydive.gateway.wire import WireGate
from skydive.models.deciders.fake import FakeDecider
from skydive.models.deciders.local import LocalDecider
from skydive.perception.elements import parse_table
from skydive.policy.gate import DeciderRequired, SafetyGate, blind_action, decider_sees_screen
from skydive.system.config import Config


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


class TextOnly(FakeDecider):
    text_only = True


class Broken(FakeDecider):
    async def decide(self, *_a, **_k):
        raise TimeoutError


def gate(decider, blind=True):
    return SafetyGate(decider, platform="macos", blind_check=blind)


def assess(g, line, elements=None, **kw):
    cmd = parse_line(line, width=1000, height=800, elements=elements)
    return asyncio.run(g.assess(cmd, None, "Task: tidy the inbox", **kw))


TABLE = parse_table(payload(FIELD, SEARCH, SEND))
SEARCH_FIELD = {"role": "AXSearchField", "title": "Search mail"}
TEXT_FIELD = {"role": "AXTextField", "title": "Subject"}


# ------------------------------------------------------- who sees the screen
def test_which_deciders_see_the_screen():
    assert not decider_sees_screen(None)
    assert not decider_sees_screen(LocalDecider())
    assert not decider_sees_screen(TextOnly())
    assert not decider_sees_screen(SimpleNamespace(name="structured", provider=SimpleNamespace(supports_images=False)))
    assert decider_sees_screen(SimpleNamespace(name="structured", provider=SimpleNamespace(supports_images=True)))
    assert decider_sees_screen(FakeDecider())


# ------------------------------------------------------------ blind actions
@pytest.mark.parametrize(
    ("line", "kw", "blind"),
    [
        ("click 10 20", {}, True),
        ("double 10 20", {}, True),
        ("drag 1 2 300 400", {}, True),
        ("hold mouse", {}, True),
        ("release mouse", {}, True),
        ("press return", {"targets": [TEXT_FIELD]}, True),
        ("press space", {"targets": [TEXT_FIELD]}, True),
        ('open "https://example.com"', {}, True),
        ('open "mailto:a@example.com"', {}, True),
        ("press return", {"targets": [SEARCH_FIELD]}, False),
        ('type "hello"', {}, False),
        ("scroll 5 5 0 300", {}, False),
        ("move 1 2", {}, False),
        ('open "Mail"', {}, False),
        ("press cmd+c", {}, False),
    ],
)
def test_blind_actions(line, kw, blind):
    assert bool(blind_action(parse_line(line, width=1000, height=800), **kw)) is blind


def test_element_presses_are_blind_except_on_text_fields():
    assert blind_action(parse_line("press #3", elements=TABLE)) == "a button press"
    assert blind_action(parse_line("press #2", elements=TABLE)) == "a button press"  # a Search *button*
    assert blind_action(parse_line("press #1", elements=TABLE)) == ""  # a text field: only focus moves


def test_release_all_is_blind_only_with_the_mouse_down():
    cmd = parse_line("release all")
    assert blind_action(cmd, mouse_held=True) and not blind_action(cmd)


# --------------------------------------------------- Background, no model
@pytest.mark.parametrize("decider", [None, LocalDecider(), TextOnly()], ids=["none", "local", "text-only"])
def test_without_a_model_a_click_asks(decider):
    v = assess(gate(decider), "click 10 20", targets=[{"role": "AXButton", "title": "Inbox"}], under='button "Inbox"')
    assert (v.action, v.stage) == ("confirm", "floor")
    assert "no safety model can see the screen" in v.reason


@pytest.mark.parametrize(
    ("line", "kw"),
    [
        ('type "hello"', {"targets": [TEXT_FIELD]}),
        ("scroll 5 5 0 300", {}),
        ("move 1 2", {}),
        ("press return", {"targets": [SEARCH_FIELD], "under": 'searchfield "Search mail"'}),
    ],
)
def test_without_a_model_typing_scrolling_and_moving_do_not_ask(line, kw):
    assert assess(gate(LocalDecider()), line, **kw).action == "allow"


def test_without_a_model_focusing_a_text_field_does_not_ask():
    assert assess(gate(LocalDecider()), "press #1", elements=TABLE).action == "allow"


def test_a_failed_model_counts_as_no_model():
    # The decider is configured but fails on this action: the offline
    # keyword check scored it, and no model saw the click.
    v = assess(gate(Broken()), "click 10 20", targets=[{"role": "AXButton", "title": "Inbox"}])
    assert v.action == "confirm" and "no safety model" in v.reason


def test_with_a_model_nothing_changes():
    v = assess(gate(FakeDecider({"risk": 0})), "click 10 20", targets=[{"role": "AXButton", "title": "Inbox"}])
    assert v.action == "allow"


def test_dry_run_is_unchanged():
    # blind_check is off outside the acting modes.
    v = assess(gate(LocalDecider(), blind=False), "click 10 20", targets=[{"role": "AXButton", "title": "Inbox"}])
    assert v.action == "allow"


# ------------------------------------------------------- the wire gate
def wire_session(mode):
    return SimpleNamespace(
        cfg=SimpleNamespace(risk_threshold=0.6, risk_timeout_s=1, risk_check="mutating", risk_fast_path=True),
        mode=mode,
        held=set(),
        state={},
        target_app=None,
        platform="macos",
    )


@pytest.mark.parametrize(
    ("mode", "instant", "on"),
    [
        ("background", False, True),
        ("drive", False, True),
        ("dry-run", False, False),
        ("guide", False, False),
        ("background", True, False),  # instant commands are exempt
    ],
)
def test_the_wire_gate_checks_blind_actions_in_acting_modes_only(mode, instant, on):
    assert WireGate(wire_session(mode), LocalDecider(), instant=instant).blind_check is on


# --------------------------------------------------------- Drive refused
def drive_session(decider):
    s = Session(Config(provider="fake:scripted", decider=decider))
    s.modes, s.consent, s.mode = {"dry-run", "background", "drive"}, True, "drive"
    return s


def test_drive_without_a_model_is_refused():
    with pytest.raises(DeciderRequired):
        drive_session("local").brain()
    assert drive_session("fake").brain() is not None  # a model decider: Drive runs


def test_background_without_a_model_still_runs():
    s = drive_session("local")
    s.mode = "background"
    assert s.brain().gate.blind_check


def test_the_app_hears_why_drive_did_not_start():
    async def run():
        # A real planner spec (a scripted one is refused outside dry-run first);
        # nothing reaches it: the brain is refused before it is built.
        hub = Hub(Config(provider="ollama:llava", decider="local", stt="fake:search"))
        with socket_dir() as tmp:
            async with ws_connection(hub.websocket, tmp + "/ws") as ws:
                await send(
                    ws, "session.create", mode="drive", modes=["dry-run", "background", "drive"], drive_consent=True
                )
                await until(ws, "session.created")
                await ws.send(frame())
                await send(ws, "input.text.append", text="archive the newest email")
                err = await until(ws, "error")
                assert err["code"] == "decider_required"
                assert "safety model that can see the screen" in err["message"]

    asyncio.run(run())


def test_the_cli_refuses_live_without_a_model(tmp_path, monkeypatch, capsys):
    from skydive.interfaces import cli
    from skydive.interfaces.commands import args as args_cmd

    cfg = Config(provider="ollama:llava", decider="local", data_dir=str(tmp_path), runs_dir=str(tmp_path))
    monkeypatch.setattr(args_cmd, "load_config", lambda *_a, **_k: cfg)
    # No --no-tap: Windows refuses that first. The decider check comes before the input monitor starts.
    code = cli.main(["run", "--live", "--yes-live", "--text", "archive the newest email"])
    out = capsys.readouterr().out
    assert code == 2 and "refusing --live" in out and "cannot see the screen" in out
    assert "capture:" not in out  # refused before the screen was captured
