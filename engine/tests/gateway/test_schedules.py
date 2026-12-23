"""What the brain enforces for scheduled routine runs (T11.3, upstream #140)."""

import asyncio
import os
import stat
import sys
from unittest.mock import AsyncMock

import pytest

from skydive.gateway import session as session_mod
from skydive.gateway.schedules import STALE_FRAME_S, ScheduledRuns, refusal, run_key
from skydive.gateway.session import Session
from skydive.storage.routines import Routine
from skydive.system.config import Config
from skydive.system.types import Frame


def test_the_run_count_survives_and_is_private(tmp_path):
    runs = ScheduledRuns(tmp_path / "data")
    assert runs.count("weekly report") == 0
    assert runs.record("weekly report") == 0
    assert runs.record("weekly report") == 1
    assert ScheduledRuns(tmp_path / "data").count("weekly report") == 2  # a new brain reads it
    if sys.platform != "win32":  # Windows has no POSIX file modes
        assert stat.S_IMODE(os.stat(runs.path).st_mode) == 0o600
    runs.path.write_text("not json")
    assert runs.counts() == {}  # a damaged file counts as no runs: the next one is a dry run again


def test_refusals():
    assert refusal({"screen_locked": True}, 10.0, 11.0) == "the screen is locked"
    assert "the screen is not shared" in refusal({}, None, 11.0)
    assert "the screen is not shared" in refusal({}, 0.0, STALE_FRAME_S + 1)
    assert refusal({"screen_locked": False}, 10.0, 11.0) == ""


def session(tmp_path, monkeypatch):
    s = Session(Config(data_dir=str(tmp_path / "data")))
    s.emit = AsyncMock()
    s.start = AsyncMock()
    monkeypatch.setattr(session_mod.routines, "match", lambda *a, **k: True)
    return s


def scheduled(s, **extra):
    async def go():
        try:
            await s._on_text({"text": "weekly report", "routine_only": True, "scheduled": True, **extra}, "")
        finally:
            await s.close()

    asyncio.run(go())


def fresh_frame(s):
    s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now()))


def test_the_first_scheduled_run_is_a_dry_run_and_the_next_acts(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch)
    fresh_frame(s)
    scheduled(s)
    assert s.start.await_args.kwargs == {"mode": "dry-run", "user": True, "scheduled": True}
    says = [c.kwargs["text"] for c in s.emit.await_args_list if c.args == ("say",)]
    assert says and "is a dry run" in says[0]

    s = session(tmp_path, monkeypatch)
    fresh_frame(s)
    scheduled(s)
    assert s.start.await_args.kwargs == {"mode": None, "user": True, "scheduled": True}


def test_a_queued_scheduled_run_starts_as_scheduled(tmp_path, monkeypatch):
    """A scheduled run that waited in the queue still starts as one, so an
    instant open in it never brings the app forward (nobody asked just now)."""
    s = session(tmp_path, monkeypatch)
    s.start.return_value = {}
    s._scheduled_recheck = lambda entry: ("", False)  # the queue's re-check has its own tests

    async def go():
        try:
            await s._start_queued(session_mod.Queued(1, "open Safari", None, scheduled=True))
            await s._start_queued(session_mod.Queued(2, "open Safari", None))
        finally:
            await s.close()

    asyncio.run(go())
    assert [c.kwargs["scheduled"] for c in s.start.await_args_list] == [True, False]


def test_a_locked_or_unshared_screen_skips_the_run(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch)
    fresh_frame(s)
    s.state["screen_locked"] = True
    scheduled(s)
    s.start.assert_not_called()
    errors = [c.kwargs for c in s.emit.await_args_list if c.args == ("error",)]
    assert errors[0]["code"] == "scheduled_skipped" and "locked" in errors[0]["message"]

    s = session(tmp_path, monkeypatch)  # no frame at all
    scheduled(s)
    s.start.assert_not_called()
    assert ScheduledRuns(tmp_path / "data").count("weekly report") == 0  # a skipped run does not count


def test_scheduled_needs_an_explicit_routine_run(tmp_path, monkeypatch):
    s = session(tmp_path, monkeypatch)

    async def go():
        try:
            with pytest.raises(ValueError, match="only for an explicit routine run"):
                await s._on_text({"text": "weekly report", "scheduled": True}, "")
            with pytest.raises(ValueError):
                await s._on_text({"text": "weekly report", "routine_only": True, "scheduled": "yes"}, "")
        finally:
            await s.close()

    asyncio.run(go())


def plan(request="send the weekly report", target="Mail", steps=({"action": "plan"},)):
    return Routine.read({"request": request, "target": target, "steps": list(steps)})


def test_the_run_key_is_the_name_plus_a_hash_of_the_plan():
    key = run_key("run weekly report", plan())
    assert key.startswith("run weekly report#") and len(key) == len("run weekly report#") + 12
    assert run_key("run weekly report", plan()) == key  # the same plan, the same count
    assert run_key("run weekly report", plan(request="delete the weekly report")) != key
    assert run_key("run weekly report", plan(target="Notes")) != key
    assert run_key("run weekly report", plan(steps=({"action": "plan"},) * 2)) != key
    assert run_key("run weekly report", None) == "run weekly report"  # no routine known: the name alone


def test_another_plan_under_a_used_name_gets_its_own_first_dry_run(tmp_path):
    def run(routine):
        s = Session(Config(data_dir=str(tmp_path / "data")))
        s.emit = AsyncMock()
        s.start = AsyncMock()
        s.routines = {"weekly report": routine}
        fresh_frame(s)

        async def go():
            try:
                await s._on_text({"text": "run weekly report", "routine_only": True, "scheduled": True}, "")
            finally:
                await s.close()

        asyncio.run(go())
        return s.start.await_args.kwargs["mode"]

    assert run(plan()) == "dry-run"
    assert run(plan()) is None  # the second run of the same plan acts
    # Deleted and saved again under the same name with another plan (a restart between counts the same).
    assert run(plan(request="delete the weekly report")) == "dry-run"
    assert run(plan(request="delete the weekly report")) is None
