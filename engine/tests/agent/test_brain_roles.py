"""T4.2: Brain is composed of role classes, each in its own module.

The roles still share BrainState (set in its __init__): these tests pin the
structure and exercise each role through its own class.
"""

import asyncio
import inspect
import pathlib

from test_brain import make

import skydive.agent.runtime as runtime
from skydive.agent.dispatcher import Dispatcher
from skydive.agent.observer import Observer
from skydive.agent.planner import Planner
from skydive.agent.recovery import Recovery
from skydive.agent.runtime import Brain
from skydive.agent.state import BrainState
from skydive.agent.verifier import Verifier
from skydive.control.grammar import parse_line
from skydive.system.types import Frame

ROLES = (Observer, Planner, Dispatcher, Verifier, Recovery)


def own_methods(cls) -> set[str]:
    return {n for n, v in vars(cls).items() if inspect.isfunction(v)}


def test_runtime_stays_small():
    assert len(pathlib.Path(runtime.__file__).read_text().splitlines()) < 500


def test_each_method_lives_in_one_role():
    assert all(issubclass(Brain, r) and issubclass(r, BrainState) for r in ROLES)
    seen: dict[str, str] = {}
    for cls in (*ROLES, BrainState, Brain):
        for name in own_methods(cls):
            assert name not in seen, f"{name} in {seen[name]} and {cls.__name__}"
            seen[name] = cls.__name__
    assert {"_turn", "_dispatch", "_settle", "_plan", "interrupt"} <= set(seen)


def test_observer_plans_where_a_line_lands():
    brain, *_ = make(['done "x"\n'])
    brain.table = {"elements": {1: {"role": "AXTextField", "frame": [0, 0, 100, 40], "title": "Search"}}}
    plan = Observer._plan(brain, parse_line("hold shift"))
    assert plan == {"targets": [], "held": frozenset()}
    assert Observer._plan(brain, parse_line("press return"))["held"] == frozenset({"shift"})


def test_verifier_ignores_small_changes():
    brain, *_ = make(['done "x"\n'])
    f = Frame(b"", 1000, 500, 0.0)
    f.meta["changed_rect"] = [0, 0, 50, 50]
    assert Verifier._small_change(brain, f)


def test_recovery_blocks_a_third_copy_of_the_same_actions():
    brain, *_ = make(['done "x"\n'])
    click = parse_line("click 1 1", width=1280, height=831)
    assert not Recovery._repeats(brain, click)  # no repeat streak yet
    brain._turn_actions, brain._prev_actions, brain._repeat_streak = [], ["click 1 1"], 1
    assert Recovery._repeats(brain, click)


def test_dispatcher_refuses_acting_lines_in_guide_mode():
    brain, *_ = make(['done "x"\n'], guide=True)
    assert Dispatcher.refuses(brain, parse_line("click 10 10", width=1280, height=831))
    assert not Dispatcher.refuses(brain, parse_line('point 10 10 "here"', width=1280, height=831))


def test_planner_runs_one_turn():
    brain, provider, backend, _ = make(['click 10 10\ndone "ok"\n'])
    brain.task = "click"
    n, stopped = asyncio.run(Planner._turn(brain, 1))
    assert n == 2 and not stopped and len(provider.calls) == 1
