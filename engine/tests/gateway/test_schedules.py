"""What the brain enforces for scheduled routine runs (T11.3, upstream #140)."""

import asyncio
import os
import stat
import sys
from unittest.mock import AsyncMock

import pytest

from skydive.gateway import session as session_mod
from skydive.gateway.schedules import STALE_FRAME_S, ScheduledRuns, refusal
from skydive.gateway.session import Session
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
    assert "no recent screen frame" in refusal({}, None, 11.0)
    assert "no recent screen frame" in refusal({}, 0.0, STALE_FRAME_S + 1)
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
    assert s.start.await_args.kwargs == {"mode": "dry-run", "user": True}
    says = [c.kwargs["text"] for c in s.emit.await_args_list if c.args == ("say",)]
    assert says and "is a dry run" in says[0]

    s = session(tmp_path, monkeypatch)
    fresh_frame(s)
    scheduled(s)
    assert s.start.await_args.kwargs == {"mode": None, "user": True}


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
