"""T3.4: `open` and `copy` need the macOS app; other clients never receive them,
unless a Windows or Linux client declares the `open` capability (it has a launcher).

The Windows and Linux clients refused both as `bad_command`, and in Drive mode
a refused action ended the task. The brain now refuses them before they get
a command id, skips the rest of that turn (its typing was meant for the app
that did not open), and tells the planner on the next turn.

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio

import pytest
from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import client

from skydive.models.deciders.fake import FakeDecider


def run(monkeypatch, platform, mode, turns, host=None, capabilities=None):
    as_brain_host(monkeypatch, host or platform)
    seen, lines = [], []
    planner(monkeypatch, turns, seen)
    # The fixture screen never changes: the stand-in verifier accepts a done.
    monkeypatch.setattr("skydive.gateway.session.get_decider", lambda *_: FakeDecider({"step_done": 0.95}))

    async def request(key, kind, timeout, *, cmds):
        lines.append(cmds[0]["line"])
        return {"ok": True}

    async def go():
        consent = {"drive_consent": True} if mode == "drive" else {}
        if capabilities is not None:
            consent["capabilities"] = capabilities
        async with client(mode, platform=platform, **consent) as (_, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.app_response_timeout_s = 0.01
            monkeypatch.setattr(s, "request", request)
            return await s.brain(planning=True).run("write hello in Notepad")

    return asyncio.run(go()), lines, seen


@pytest.mark.parametrize("platform", ["windows", "linux"])
@pytest.mark.parametrize("mode", ["drive", "background", "dry-run"])
def test_open_is_refused_before_the_client_and_the_task_goes_on(monkeypatch, platform, mode):
    result, lines, seen = run(
        monkeypatch,
        platform,
        mode,
        [['open "Notepad"', 'type "hello"'], ["click 10 10", 'done "typed hello"']],
    )
    # Neither the open nor the typing meant for Notepad reached the client.
    assert lines == ["click 10 10", 'done "typed hello"']
    assert result.status == "done", result.error
    feedback = seen[1][1]
    assert 'open "Notepad" did not run: this client cannot open apps' in feedback
    assert "rest of that turn was skipped" in feedback


def test_copy_is_refused_on_linux(monkeypatch):
    result, lines, seen = run(
        monkeypatch, "linux", "drive", [["copy 10 10 100 100", "press ctrl+v"], ['done "pasted"']]
    )
    assert lines == ['done "pasted"']
    assert "cannot copy pictures to the clipboard" in seen[1][1]


def test_the_macos_app_still_receives_open(monkeypatch):
    _, lines, _ = run(monkeypatch, "macos", "drive", [['open "Notes"', 'done "opened Notes"']])
    assert lines == ['open "Notes"', 'done "opened Notes"']


def test_a_planner_that_keeps_asking_is_stopped(monkeypatch):
    turns = [['open "A"'], ['open "B"'], ['open "C"'], ['open "D"']]
    result, lines, _ = run(monkeypatch, "windows", "drive", turns)
    assert lines == []
    assert result.status == "stopped"
    assert "cannot open" in result.summary


def test_a_client_that_names_no_platform_is_not_refused_on_a_windows_brain(monkeypatch):
    # The macOS app (and the test clients) name no platform: the brain's own
    # OS says nothing about the client's, so open still goes out.
    _, lines, _ = run(monkeypatch, None, "dry-run", [['open "Notes"', 'done "opened Notes"']], host="windows")
    assert lines == ['open "Notes"', 'done "opened Notes"']


@pytest.mark.parametrize("platform", ["windows", "linux"])
@pytest.mark.parametrize("mode", ["background", "dry-run"])
def test_an_instant_open_says_the_client_cannot_open(monkeypatch, platform, mode):
    # "open Notepad" typed to a Windows or Linux client ended "did not run: the
    # safety check blocked it", as if a policy had refused it.
    from test_server import send, until

    as_brain_host(monkeypatch, platform)

    async def go():
        async with client(mode, platform=platform) as (ws, s):
            await send(ws, "input.text.append", text="open Notepad")
            err = await until(ws, "error", code="instant")
            await s.job
            return err["message"], s.acted

    message, acted = asyncio.run(go())
    assert message == "\u201copen Notepad\u201d did not run: this client cannot open apps, folders or links"
    assert not acted


@pytest.mark.parametrize("platform", ["windows", "linux"])
@pytest.mark.parametrize("mode", ["drive", "background", "dry-run"])
def test_a_client_that_declares_open_receives_it(monkeypatch, platform, mode):
    result, lines, seen = run(
        monkeypatch,
        platform,
        mode,
        [['open "Notepad"', 'type "hello"', 'done "typed hello"']],
        capabilities=["ax.query", "open"],
    )
    assert lines == ['open "Notepad"', 'type "hello"', 'done "typed hello"']
    assert result.status == "done", result.error
    # The planner is told it can open (and not copy, which still needs the macOS app).
    prompt = seen[0][0]
    assert 'open "Name"' in prompt and "copy X Y W H" not in prompt
    assert 'write open "Music folder" for the folder' in prompt


def test_open_does_not_let_copy_through(monkeypatch):
    result, lines, seen = run(
        monkeypatch,
        "windows",
        "drive",
        [["copy 10 10 100 100", "press ctrl+v"], ['done "pasted"']],
        capabilities=["open"],
    )
    assert lines == ['done "pasted"']
    assert "cannot copy pictures to the clipboard" in seen[1][1]


def test_without_the_capability_the_prompt_does_not_offer_open(monkeypatch):
    _, _, seen = run(monkeypatch, "linux", "drive", [['done "nothing"']], capabilities=["ax.query"])
    assert 'open "Name"' not in seen[0][0]


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_an_instant_open_goes_to_a_client_that_can_open(monkeypatch, platform):
    from test_server import send, until

    as_brain_host(monkeypatch, platform)

    async def go():
        async with client("dry-run", platform=platform, capabilities=["open"]) as (ws, s):
            await send(ws, "input.text.append", text="open Notepad")
            cmds = (await until(ws, "computer.commands"))["cmds"]
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=cmds[0]["cmd_id"], at=1, ok=True, observed={"via": "dry-run", "open": "app"})],
            )
            await s.job
            return cmds

    cmds = asyncio.run(go())
    assert [c["line"] for c in cmds] == ['open "Notepad"']
    assert cmds[0].get("front") is True, "the user's own open brings the app forward"
