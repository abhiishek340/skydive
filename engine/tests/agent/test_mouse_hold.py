import asyncio

import pytest

from skydive.control.events import HeldState, plan_events, release_all
from skydive.control.grammar import Command, Rejected, parse_line
from skydive.control.mapping import Mapping
from skydive.models.deciders.fake import FakeDecider
from skydive.models.providers.gemini_computer_use import action_to_lines
from skydive.policy.gate import SafetyGate

M = Mapping(1280, 800, 0, 0, 1440, 900)


def test_gemini_mouse_down_up_map_to_hold_release():
    assert action_to_lines("mouse_down", {"x": 500, "y": 500}, width=1280, height=800) == [
        "move 640 400",
        "hold mouse left",
    ]
    assert action_to_lines("mouse_up", {"x": 500, "y": 500}, width=1280, height=800) == [
        "move 640 400",
        "release mouse",
    ]
    assert action_to_lines("mouse_up", {}, width=1280, height=800) == ["release mouse"]
    for line in ("move 640 400", "hold mouse left", "release mouse"):
        assert isinstance(parse_line(line, width=1280, height=800), Command)


def test_mouse_hold_drag_release_events():
    held = HeldState()
    assert plan_events(parse_line("hold mouse"), M, held)[0].kind == "mouse_down"
    assert held.describe() == "mouse:left"
    assert plan_events(parse_line("hold mouse"), M, held) == []
    assert plan_events(parse_line("move 100 100"), M, held)[0].kind == "mouse_drag"
    up = plan_events(parse_line("release mouse"), M, held)
    assert up[0].kind == "mouse_up" and "cursor" in up[0].describe()
    assert plan_events(parse_line("move 100 100"), M, held)[0].kind == "mouse_move"
    plan_events(parse_line("hold mouse right"), M, held)
    assert [e.kind for e in release_all(held)] == ["mouse_up"]
    assert isinstance(parse_line("hold mouse sideways"), Rejected)


def test_mouse_hold_is_risk_checked():
    d = FakeDecider({"risk": 0})
    asyncio.run(SafetyGate(d).check(parse_line("hold mouse")))
    assert d.calls and d.calls[0]["questions"] == ["risk"]


def test_gemini_vendors_registered(monkeypatch):
    from skydive.models.providers import get_provider
    from skydive.system.config import Config

    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert "gemini" in get_provider("gemini-live:gemini-4-live", Config()).name
    assert "gemini" in get_provider("gemini-computer-use:gemini-3.5-flash-lite", Config()).name


def test_click_double_and_drag_refused_while_a_button_is_held():
    """Before: `hold mouse right` then `click 10 10` let the click's left
    mouse_up clear the hold, so right stayed down with nothing to let it go."""
    for line in ("click 10 10", "double 10 10", "drag 1 2 3 4"):
        held = HeldState()
        plan_events(parse_line("hold mouse right"), M, held)
        with pytest.raises(ValueError, match="release mouse first"):
            plan_events(parse_line(line), M, held)
        assert held.button == "right"


def test_executor_keeps_the_hold_when_a_click_is_refused():
    from skydive.control.executor import Executor
    from skydive.control.quartz import DryRunBackend
    from skydive.system.clock import SessionClock
    from skydive.system.types import DisplayGeometry, Frame

    frame = Frame(b"", 1280, 800, 0.0, display=DisplayGeometry(1, 0, 0, 1440, 900))
    executor = Executor(DryRunBackend(), SessionClock())

    async def run():
        await executor.execute(parse_line("hold mouse right"), frame)
        return await executor.execute(parse_line("click 10 10"), frame)

    res = asyncio.run(run())
    assert res.error and "release mouse first" in res.error and not res.events
    assert executor.held.describe() == "mouse:right"
    assert [(e.kind, e.button) for e in executor.release_all()] == [("mouse_up", "right")]


def test_executor_clears_the_hold_only_on_its_own_button(monkeypatch):
    """A mouse_up of another button never lets go of the held one."""
    from skydive.control import executor as ex
    from skydive.control.events import OSEvent
    from skydive.control.quartz import DryRunBackend
    from skydive.system.clock import SessionClock

    executor = ex.Executor(DryRunBackend(), SessionClock())
    executor.held.button = "right"
    monkeypatch.setattr(ex, "plan_events", lambda *_a: [OSEvent("mouse_up", button="left")])
    asyncio.run(executor.execute(parse_line("release mouse"), None))
    assert executor.held.button == "right"
    monkeypatch.setattr(ex, "plan_events", lambda *_a: [OSEvent("mouse_up", button="right")])
    asyncio.run(executor.execute(parse_line("release mouse"), None))
    assert executor.held.button is None
