"""Run log retention: run logs (runs/*.jsonl) last written more than
run_log_keep_days ago go, then the oldest until the folder fits
run_log_keep_mb MiB. Whole run logs only, never one still being written,
never a link, a folder or a file not named like a run log. Pruned at every
brain start and after each run is written; the readers of run logs cope
with a log that went."""

from __future__ import annotations

import argparse
import asyncio
import os
import pathlib
import re
import time
from unittest.mock import patch

import pytest
from gateway_client import gateway
from test_voice_local import _fake_capture

from skydive.gateway import hub as hub_mod
from skydive.interfaces import cli
from skydive.interfaces.commands import args as args_cmd
from skydive.interfaces.commands.replay import cmd_replay
from skydive.models.providers.fake import FakeProvider
from skydive.system import diagnostics, telemetry
from skydive.system.clock import SessionClock
from skydive.system.config import Config, ConfigError
from skydive.system.telemetry import RUN_LOG_NAME, Telemetry, prune_run_logs, prune_runs

DAY = 86400
NOW = 1_800_000_000.0
MB = 1024 * 1024


def run_log(folder: pathlib.Path, n: int, age_days: float, size: int = 100, serve: bool = False) -> pathlib.Path:
    """A run log named as the CLI (`20261223-101500-a1b2c3`) or serve (`s_` + 32 hex) names them."""
    folder.mkdir(parents=True, exist_ok=True)
    name = f"s_{n:032x}.jsonl" if serve else f"20260101-{n:06d}-{n:06x}.jsonl"
    path = folder / name
    line = '{"t": 0.1, "type": "turn", "turn": 1, "frame_seq": 1}\n'
    path.write_text(line * (size // len(line) + 1), encoding="utf-8")  # whole records, at least `size` bytes
    t = NOW - age_days * DAY
    os.utime(path, (t, t))
    return path


def age(path: pathlib.Path, days: float, now: float = NOW) -> None:
    t = now - days * DAY
    os.utime(path, (t, t))


# ------------------------------------------------------------- the names


def test_the_names_telemetry_writes_are_run_log_names(tmp_path):
    cli_log = Telemetry(tmp_path, SessionClock())
    serve_log = Telemetry(tmp_path, SessionClock(), session_id="s_" + "ab" * 16)
    for log in (cli_log, serve_log):
        assert RUN_LOG_NAME.fullmatch(log.path.name), log.path.name
        log.close()
    for other in ("costs.jsonl", "audit.jsonl", "notes.jsonl", "20261222-0001.jsonl", "s_short.jsonl", "x.txt"):
        assert not RUN_LOG_NAME.fullmatch(other), other


# ------------------------------------------------------------- age and size


def test_run_logs_older_than_keep_days_go(tmp_path):
    runs = tmp_path / "runs"
    old = [run_log(runs, 1, 45), run_log(runs, 2, 31, serve=True)]
    young = [run_log(runs, 3, 29), run_log(runs, 4, 2, serve=True)]
    removed = prune_runs(runs, keep_days=30, keep_mb=0, now=NOW)
    assert sorted(removed) == sorted(old)
    assert not any(p.exists() for p in old) and all(p.exists() for p in young)


def test_the_size_limit_removes_the_oldest_first_until_the_folder_fits(tmp_path):
    runs = tmp_path / "runs"
    # Four logs of 0.4 MiB, from 20 to 5 days old: 1.6 MiB against a 1 MiB budget.
    paths = [run_log(runs, i, 20 - 5 * i, size=4 * MB // 10) for i in range(4)]
    removed = prune_runs(runs, keep_days=0, keep_mb=1, now=NOW)
    assert removed == paths[:2]  # the two oldest, oldest first
    assert all(p.exists() for p in paths[2:])
    assert sum(p.stat().st_size for p in runs.iterdir()) <= MB


def test_zero_limits_keep_everything(tmp_path):
    runs = tmp_path / "runs"
    ancient = run_log(runs, 1, 5000, size=2 * MB)
    assert prune_runs(runs, keep_days=0, keep_mb=0, now=NOW) == []
    assert ancient.exists()


def test_a_log_written_in_the_last_day_is_kept_whatever_the_limits(tmp_path):
    """Another brain (the app's, or a `skydive run` in a terminal) may be writing it."""
    runs = tmp_path / "runs"
    busy = run_log(runs, 1, 0.5, size=2 * MB)
    assert prune_runs(runs, keep_days=1, keep_mb=1, now=NOW) == []
    assert busy.exists()


# ------------------------------------------------------------- the running task


def test_the_log_of_a_task_still_running_is_never_removed(tmp_path):
    runs = tmp_path / "runs"
    live = Telemetry(runs, SessionClock(), session_id="s_" + "cd" * 16)
    live.event("turn", turn=1, frame_seq=1)
    age(live.path, 400, now=NOW)  # a session idle for a long time: its log is old
    big = live.path.stat().st_size
    with open(live.path, "a", encoding="utf-8") as fh:
        fh.write("x" * (2 * MB - big))
    age(live.path, 400, now=NOW)
    assert prune_runs(runs, keep_days=30, keep_mb=1, now=NOW) == []
    assert live.path.exists()
    live.close()
    assert prune_runs(runs, keep_days=30, keep_mb=1, now=NOW) == [live.path]


def test_a_log_whose_writing_failed_is_still_kept_until_its_run_ends(tmp_path):
    runs = tmp_path / "runs"
    live = Telemetry(runs, SessionClock())
    live._fh.close()
    live._fh = None  # what a full disk leaves behind (Telemetry.event)
    age(live.path, 400, now=NOW)
    assert prune_runs(runs, keep_days=30, keep_mb=0, now=NOW) == []
    live.close()
    assert prune_runs(runs, keep_days=30, keep_mb=0, now=NOW) == [live.path]


def test_an_extra_keep_is_honoured(tmp_path):
    runs = tmp_path / "runs"
    mine = run_log(runs, 1, 400)
    assert prune_runs(runs, keep_days=30, keep_mb=0, keep=[mine], now=NOW) == []
    assert mine.exists()


# ------------------------------------------------------------- only run logs


def test_links_folders_and_other_files_are_never_touched(tmp_path):
    runs = tmp_path / "runs"
    gone = run_log(runs, 1, 400)
    outside = tmp_path / "outside.jsonl"
    outside.write_text("{}\n", encoding="utf-8")
    real_target = run_log(tmp_path / "elsewhere", 2, 400)
    others = [
        runs / "notes.txt",
        runs / "costs.jsonl",
        runs / "20261222-0001.jsonl",  # a hand-made name, not one SkyDive writes
        runs / ("s_" + "ef" * 16 + ".jsonl.bak"),
    ]
    for p in others:
        p.write_text("keep me", encoding="utf-8")
    folder = runs / f"s_{3:032x}.jsonl"
    folder.mkdir()
    for p in [*others, folder, outside]:
        age(p, 400)
    links = []
    for i, target in ((4, outside), (5, real_target)):
        link = runs / f"20260101-{i:06d}-{i:06x}.jsonl"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            continue
        if os.utime in os.supports_follow_symlinks:  # not on Windows: the link keeps today's time there
            os.utime(link, (NOW - 400 * DAY,) * 2, follow_symlinks=False)
        links.append(link)
    removed = prune_runs(runs, keep_days=1, keep_mb=1, now=NOW)
    assert removed == [gone]
    assert all(p.exists() for p in others) and folder.is_dir() and outside.exists() and real_target.exists()
    assert all(link.is_symlink() for link in links)


def test_a_missing_folder_prunes_nothing_and_is_not_made(tmp_path):
    assert prune_runs(tmp_path / "nope", keep_days=1, keep_mb=1, now=NOW) == []
    cfg = Config(data_dir=str(tmp_path / "data"))
    assert prune_run_logs(cfg) == []
    assert not (tmp_path / "data").exists()


def test_a_log_that_cannot_be_removed_is_reported_not_raised(tmp_path, monkeypatch, capsys):
    runs = tmp_path / "runs"
    stuck = run_log(runs, 1, 400)
    gone = run_log(runs, 2, 300)
    real_unlink = pathlib.Path.unlink

    def unlink(self, *a, **k):
        if self == stuck:
            raise PermissionError(13, "Permission denied")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "unlink", unlink)
    assert prune_runs(runs, keep_days=30, keep_mb=0, now=NOW) == [gone]
    assert stuck.exists()
    assert f"run log prune failed for {stuck.name}: Permission denied" in capsys.readouterr().err


# ------------------------------------------------------------- the settings


def test_the_defaults(tmp_path):
    cfg = Config()
    assert (cfg.run_log_keep_days, cfg.run_log_keep_mb) == (30, 100)


def test_prune_run_logs_uses_the_settings_and_the_runs_folder(tmp_path):
    cfg = Config(data_dir=str(tmp_path), runs_dir=str(tmp_path / "elsewhere"), run_log_keep_days=10)
    old = run_log(tmp_path / "elsewhere", 1, 11)
    kept = run_log(tmp_path / "elsewhere", 2, 9)
    assert prune_run_logs(cfg, now=NOW) == [old]
    assert kept.exists()


@pytest.mark.parametrize("key", ["run_log_keep_days", "run_log_keep_mb"])
def test_negative_limits_are_refused(monkeypatch, key):
    from skydive.system import config as config_mod

    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [])
    monkeypatch.setenv(f"SKYDIVE_{key.upper()}", "-1")
    with pytest.raises(ConfigError, match=key):
        config_mod.load_config()


def test_the_settings_load_from_the_user_config(tmp_path, monkeypatch):
    from skydive.system import config as config_mod

    user = tmp_path / "config.toml"
    user.write_text("run_log_keep_days = 7\nrun_log_keep_mb = 5\n", encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [user])
    cfg = config_mod.load_config()
    assert (cfg.run_log_keep_days, cfg.run_log_keep_mb) == (7, 5)


def test_a_working_folder_config_cannot_change_retention(tmp_path, monkeypatch, capsys):
    """A cloned repo's skydive.toml must not delete the user's run logs, nor keep them forever."""
    from skydive.system import config as config_mod

    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "skydive.toml").write_text("run_log_keep_days = 1\nrun_log_keep_mb = 0\n", encoding="utf-8")
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    cfg = config_mod.load_config()
    assert (cfg.run_log_keep_days, cfg.run_log_keep_mb) == (30, 100)
    assert "ignoring run_log_keep_days, run_log_keep_mb from" in capsys.readouterr().err


# ------------------------------------------------------------- when it runs


def test_a_brain_start_prunes_the_runs_folder(tmp_path, monkeypatch):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path / "data"), audit_log=False, cost_log=False)
    old = run_log(cfg.runs_path, 1, 45)
    young = run_log(cfg.runs_path, 2, 2)
    age(old, 45, now=time.time())
    age(young, 2, now=time.time())
    monkeypatch.setattr(hub_mod, "socket_path", lambda port: tmp_path / f"control-{port}.sock")

    async def answers(_path):
        return True  # stop serve() right after its start-up: another brain has the port

    monkeypatch.setattr(hub_mod, "brain_answers", answers)
    with pytest.raises(OSError, match="already answers"):
        asyncio.run(hub_mod.serve("127.0.0.1", 0, cfg, token="ab" * 32))
    assert not old.exists() and young.exists()


def test_a_served_task_prunes_after_it_ends_but_never_a_live_session_log(tmp_path):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), run_log_keep_days=30)
    cfg.log_sessions = True
    old = run_log(cfg.runs_path, 1, 45)
    age(old, 45, now=time.time())

    async def run():
        with patch("skydive.gateway.session.get_provider", lambda *a, **k: FakeProvider(script='done "ok"\n')):
            async with gateway(cfg) as connect:
                idle = await connect()
                c = await connect()
                age(idle.session.telemetry.path, 45, now=time.time())  # open, but quiet for weeks
                await c.send("input.text.append", text="check the report")
                assert (await c.ended(task_id=1))["state"] == "done"
                for _ in range(100):
                    if not old.exists():
                        break
                    await asyncio.sleep(0.02)
                assert not old.exists(), "the ended task's prune removed the old log"
                assert idle.session.telemetry.path.exists(), "a live session's log stays"
                assert c.session.telemetry.path.exists()

    asyncio.run(run())


def test_a_cli_run_prunes_and_keeps_its_own_log(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    _fake_capture(monkeypatch)
    monkeypatch.setattr("skydive.models.providers.get_provider", lambda *_: FakeProvider(script=['done "ok"\n']))
    cfg = Config(provider="fake:scripted", decider="fake", data_dir=str(tmp_path / "data"), max_turns=2)
    cfg.run_log_keep_mb = 1
    monkeypatch.setattr(args_cmd, "load_config", lambda *_: cfg)
    old = run_log(cfg.runs_path, 1, 45)
    big = run_log(cfg.runs_path, 2, 3, size=2 * MB)
    for p, days in ((old, 45), (big, 3)):
        age(p, days, now=time.time())

    cli.main(["run", "--text", "check the report", "--no-tap", "--dry-run"])

    capsys.readouterr()
    left = list(cfg.runs_path.iterdir())
    assert old not in left and big not in left
    assert len(left) == 1 and RUN_LOG_NAME.fullmatch(left[0].name)  # this run's own log


# ------------------------------------------------------------- the readers


def vanish_after_listing(monkeypatch, victim: pathlib.Path):
    """Remove `victim` right after a reader checked it is a file: another
    brain pruned it between the listing and the read."""
    real = pathlib.Path.is_file

    def is_file(self, *a, **k):
        ok = real(self, *a, **k)
        if ok and self.name == victim.name:
            victim.unlink()
        return ok

    monkeypatch.setattr(pathlib.Path, "is_file", is_file)


def test_the_diagnostics_bundle_copes_with_a_log_pruned_while_it_looks(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    newest = run_log(runs, 2, 1)
    older = run_log(runs, 1, 5)
    vanish_after_listing(monkeypatch, newest)
    assert diagnostics.newest_run(runs) == older


def test_the_diagnostics_bundle_copes_with_no_run_logs_left(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    assert diagnostics.newest_run(runs) is None
    assert diagnostics.newest_run(tmp_path / "gone") is None
    assert diagnostics.run_timings(runs / "pruned.jsonl") == diagnostics.NONE


def test_replay_of_the_folder_skips_a_log_pruned_while_it_looks(tmp_path, monkeypatch, capsys):
    runs = tmp_path / "runs"
    newest = run_log(runs, 2, 1)
    older = run_log(runs, 1, 5)
    vanish_after_listing(monkeypatch, newest)
    assert cmd_replay(argparse.Namespace(run=str(runs))) == 0
    assert f"replay {older}" in capsys.readouterr().out


def test_replay_of_a_pruned_log_says_so(tmp_path, capsys):
    gone = tmp_path / "runs" / "20260101-000001-000001.jsonl"
    assert cmd_replay(argparse.Namespace(run=str(gone))) == 1
    err = capsys.readouterr().err
    assert "cannot replay" in err and "No such file" in err


def test_replay_of_an_emptied_folder_says_no_runs(tmp_path, capsys):
    runs = tmp_path / "runs"
    run_log(runs, 1, 400)
    prune_runs(runs, keep_days=30, keep_mb=0, now=NOW)
    assert cmd_replay(argparse.Namespace(run=str(runs))) == 1
    assert f"no runs in {runs}" in capsys.readouterr().out


def test_the_open_log_registry_is_cleared_on_close(tmp_path):
    log = Telemetry(tmp_path, SessionClock())
    assert log.path.name in telemetry.open_run_logs()
    log.close()
    log.close()  # twice is harmless
    assert log.path.name not in telemetry.open_run_logs()
    assert re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}\.jsonl", log.path.name)
