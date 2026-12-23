"""Undo of the last typed or changed step (T8.5, upstream #133)."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from brain_host import as_brain_host
from test_brain import make

from skydive.agent.undo import UndoJournal, undo_keys
from skydive.control import quick_commands as instant
from skydive.control.grammar import parse_line
from skydive.gateway.session import Session
from skydive.models.deciders.fake import FakeDecider
from skydive.system.clock import ActionTiming
from skydive.system.config import Config
from skydive.system.types import Frame


def line(text):
    return parse_line(text, width=1280, height=831)


# ---------------------------------------------------------------- journal


def test_typing_is_undone_in_the_app_that_got_it_and_only_once():
    j = UndoJournal()
    j.record(line("click 10 10"), ["benign"], "Notes")
    j.record(line('type "hello there"'), ["benign"], "Notes")
    plan = j.plan("macos")
    assert plan.keys == ("cmd", "z") and plan.app == "Notes" and not plan.refused
    j.commit(plan)  # the undo ran
    # The edit is used up; the click before it has no reliable undo.
    again = j.plan("macos")
    assert again.refused and "a click" in again.message


def test_after_a_send_it_refuses_and_keeps_refusing():
    j = UndoJournal()
    j.record(line('type "on my way"'), ["benign"], "Messages")
    j.record(line("press return"), ["send"], "Messages")
    for _ in range(2):
        plan = j.plan("macos")
        assert plan.refused and "sent something" in plan.message and "Nothing changed" in plan.message


@pytest.mark.parametrize("category, words", [("delete", "deleted"), ("pay", "payment"), ("credentials", "credentials")])
def test_irreversible_steps_are_never_undone(category, words):
    j = UndoJournal()
    j.record(line("click 10 10"), [category], "App")
    plan = j.plan("macos")
    assert plan.refused and words in plan.message


@pytest.mark.parametrize(
    "text, edit",
    [
        ('type "x"', True),
        ("press backspace", True),
        ("press cmd+v", True),
        ("press control+x", True),
        ("press cmd+c", False),
        ("scroll 10 10 0 120", False),
        ('open "Notes"', False),
        ("press return", False),
    ],
)
def test_which_steps_are_edits(text, edit):
    j = UndoJournal()
    j.record(line(text), ["benign"], "App")
    assert j.plan("macos").refused is (not edit)


def test_before_skydive_acts_undo_is_the_plain_shortcut_and_after_it_says_when_nothing_is_left():
    j = UndoJournal()
    assert j.plan("macos") is None
    j.record(line('type "x"'), ["benign"], "Notes")
    plan = j.plan("macos")
    assert not plan.refused
    j.commit(plan)
    left = j.plan("macos")
    assert left.refused and left.message == "Nothing left to undo."


def test_planning_an_undo_keeps_the_edit_until_it_ran():
    j = UndoJournal()
    j.record(line('type "one"'), ["benign"], "Notes")
    j.record(line('type "two"'), ["benign"], "Notes")
    first = j.plan("macos")
    # Planned but not run (refused by the session, denied by the gate): nothing is used up.
    assert j.plan("macos") == first and len(j.entries) == 2
    j.commit(first)
    assert len(j.entries) == 1
    j.commit(first)  # committing the same undo twice takes nothing more
    assert len(j.entries) == 1


def test_typed_text_never_stays_in_the_journal():
    j = UndoJournal()
    j.record(line('type "my secret plan"'), ["benign"], "Notes")
    assert "secret" not in j.entries[-1].line


def test_the_journal_is_short():
    j = UndoJournal(size=3)
    for i in range(10):
        j.record(line(f'type "{i}"'), ["benign"], "Notes")
    assert len(j.entries) == 3


def test_undo_keys_per_platform():
    assert undo_keys("macos") == ("cmd", "z")
    assert undo_keys("windows") == undo_keys("linux") == ("control", "z")


# ------------------------------------------------------------- the phrase


@pytest.mark.parametrize("text", ["undo", "undo that", "Undo it, please", "take that back", "deshacer"])
def test_undo_phrases(text):
    intent = instant.match(text, platform="macos")
    assert intent is not None and intent.kind == "undo" and intent.keys == ("cmd", "z")


# --------------------------------------------------------------- the brain


def test_the_brain_records_what_ran_and_not_what_was_denied_or_simulated(monkeypatch):
    as_brain_host(monkeypatch, "macos")  # cmd+delete is a delete shortcut on a macOS brain
    brain, _, _, _ = make(
        ['type "hello"\npress cmd+delete\n', 'done "ok"\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        dry_run=False,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
    )
    brain.journal = UndoJournal()

    async def decline(cmd, verdict):
        return False

    brain.gate.confirm, brain.gate.live = decline, True
    asyncio.run(brain.run("write hello"))
    # cmd+delete asked and the user declined: it never ran, so it is not in the journal.
    assert [e.kind for e in brain.journal.entries] == ["edit"]

    dry, _, _, _ = make(['type "hello"\n', 'done "ok"\n'])
    dry.journal = UndoJournal()
    asyncio.run(dry.run("write hello"))
    assert not dry.journal.entries and not dry.journal.acted


# ------------------------------------------------------------- the session


def session(target=None, front=None, platform=None):
    s = Session(Config())
    s.target_app = target
    if front:
        s.state["frontmost_app"] = front
    s.platform = platform
    return s


def test_undo_goes_to_the_app_that_got_the_typing():
    s = session(front="Notes", platform="macos")
    s.journal.record(line('type "x"'), ["benign"], "Notes")
    assert s.undo_lines(["press cmd+z"]) == ["press cmd+z"]

    s = session(front="Safari", platform="macos")
    s.journal.record(line('type "x"'), ["benign"], "Notes")
    assert s.undo_lines(["press cmd+z"]) == ['open "Notes"', "press cmd+z"]


def test_undo_refuses_an_app_it_cannot_reach():
    s = session(target="Mail", platform="macos")
    s.journal.record(line('type "x"'), ["benign"], "Notes")
    with pytest.raises(instant.UndoRefused, match="not Mail"):
        s.undo_lines(["press cmd+z"])

    s = session(front="Notepad", platform="windows")
    s.journal.record(line('type "x"'), ["benign"], "Word")
    with pytest.raises(instant.UndoRefused, match="Switch to it"):
        s.undo_lines(["press control+z"])


def test_an_undo_the_session_refuses_keeps_the_edit():
    s = session(target="Mail", platform="macos")
    s.journal.record(line('type "x"'), ["benign"], "Notes")
    with pytest.raises(instant.UndoRefused):
        s.undo_lines(["press cmd+z"])
    assert [e.kind for e in s.journal.entries] == ["edit"] and s.undo_pending is None


def test_the_edit_is_used_up_only_once_the_undo_key_press_ran():
    s = session(front="Notes", platform="macos")
    s.journal.record(line('type "x"'), ["benign"], "Notes")

    class Ran:
        def __init__(self, **extra):
            self.timings = [ActionTiming(1, 1, "press cmd+z", 0, 0, 0, 0, 0, extra=extra)]

    for denied in (Ran(verdict="deny"), Ran(verdict="allow", error="client refused"), Ran()):
        assert s.undo_lines(["press cmd+z"]) == ["press cmd+z"]
        s.undo_ran(denied)
        assert [e.kind for e in s.journal.entries] == ["edit"]  # still there for the next undo
    assert s.undo_lines(["press cmd+z"]) == ["press cmd+z"]
    s.undo_ran(Ran(verdict="allow"))
    assert not s.journal.entries
    assert s.journal.plan("macos").message == "Nothing left to undo."


def test_before_skydive_acts_the_session_keeps_the_plain_shortcut():
    assert session(front="Notes").undo_lines(["press cmd+z"]) == ["press cmd+z"]


def test_a_refused_undo_runs_nothing_and_says_why():
    async def run():
        s = session(front="Messages", platform="macos")
        s.emit = AsyncMock()
        s.ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, s.clock.now()))
        s.journal.record(line("press return"), ["send"], "Messages")
        try:
            described = s.start_instant("undo that", instant.match("undo that", platform="macos"))
            await s.job
            kinds = [c.args[0] for c in s.emit.await_args_list]
            errors = [c.kwargs for c in s.emit.await_args_list if c.args == ("error",)]
            view = s.describe(s.tasks.get(described["task_id"]))
            return kinds, errors, view
        finally:
            await s.close()

    kinds, errors, view = asyncio.run(run())
    assert "computer.commands" not in kinds
    assert errors and "sent something" in errors[0]["message"]
    assert view["ending"]["status"] == "stopped" and "sent something" in view["ending"]["reason"]
