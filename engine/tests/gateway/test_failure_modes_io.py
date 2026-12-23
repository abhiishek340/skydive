"""Failure modes of the brain's own files, speech to text and Live, through
the real gateway: a full disk or a read-only data folder costs a log, never
the session or the task; a speech or Live backend that fails mid-way ends
with words the user can read and a session that keeps working."""

from __future__ import annotations

import argparse
import asyncio
import errno
import os
import sqlite3
import sys
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from gateway_client import gateway

from skydive.gateway.session import HEADER, Session
from skydive.interfaces import cli
from skydive.live.base import LiveEvent
from skydive.live.fake import FakeLiveBackend
from skydive.models.costs import CostMeter
from skydive.models.providers.fake import FakeProvider
from skydive.policy.audit import AuditLog
from skydive.system.config import Config

SPEECH = HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 400  # not silence: it is transcribed


class DiskFull:
    """A file handle on a full disk."""

    def write(self, _text):
        raise OSError(errno.ENOSPC, "No space left on device")

    def flush(self):
        raise OSError(errno.ENOSPC, "No space left on device")

    def close(self):
        raise OSError(errno.ENOSPC, "No space left on device")


class Metered(FakeProvider):
    """A scripted planner that reports token use, so each turn is charged."""

    async def stream(self, *a, **k):
        async for chunk in super().stream(*a, **k):
            yield chunk
        self.timing.input_tokens, self.timing.output_tokens = 100, 10


def planner(script: str, cls: type[FakeProvider] = FakeProvider):
    return patch("skydive.gateway.session.get_provider", lambda *a, **k: cls(script=script))


async def run_task(c, text: str = "check the report", task_id: int = 1) -> dict:
    await c.send("input.text.append", text=text)
    return await c.ended(task_id=task_id)


# ------------------------------------------------- 6. disk full, read only


def test_a_runs_folder_that_cannot_be_made_costs_the_log_not_the_session(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), runs_dir=str(blocker / "runs"))
    cfg.log_sessions = True

    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg) as connect:
                c = await connect()
                assert c.session.telemetry is None
                assert (await run_task(c))["state"] == "done"

    asyncio.run(run())
    assert "run log off for this session: cannot write" in capsys.readouterr().err


def test_a_run_log_that_fills_the_disk_mid_task_stops_logging_not_the_task(tmp_path, capsys):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path))
    cfg.log_sessions = True

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg) as connect:
                c = await connect()
                c.session.telemetry._fh = DiskFull()
                assert (await run_task(c))["state"] == "done"
                assert (await run_task(c, "check it again", task_id=2))["state"] == "done"

    asyncio.run(run())
    err = capsys.readouterr().err
    assert err.count("run log write failed, logging stopped: No space left on device") == 1, err


def test_an_audit_log_that_fills_the_disk_does_not_stop_the_task(tmp_path, capsys):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path))
    audit = AuditLog(tmp_path / "audit")
    audit._fh = DiskFull()

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg, audit=audit) as connect:
                c = await connect()
                assert (await run_task(c))["state"] == "done"

    asyncio.run(run())
    assert "audit log write failed" in capsys.readouterr().err


def test_a_cost_ledger_that_cannot_be_written_does_not_fail_the_task(tmp_path, capsys):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path))
    meter = CostMeter(cfg, tmp_path / "costs.jsonl")
    (tmp_path / "costs.jsonl").mkdir()  # every append now fails, as on a full or broken disk

    async def run():
        with planner('click 10 10\ndone "ok"\n', Metered):
            async with gateway(cfg, meter=meter) as connect:
                c = await connect()
                view = await run_task(c)
                assert view["state"] == "done", view
                assert not c.of("error")

    asyncio.run(run())
    assert "cost ledger write failed" in capsys.readouterr().err


def test_a_scheduled_run_whose_count_cannot_be_saved_still_runs(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    s = Session(Config(provider="fake", decider="fake", data_dir=str(blocker)))
    s.emit = AsyncMock()

    asyncio.run(s._scheduled_started("Morning", dry_run=True))
    # The run goes on (still the first, dry, run), and nothing misleading reaches the client.
    assert [c.args[0] for c in s.emit.await_args_list] == ["say"]
    assert "scheduled run count not saved" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX permissions, not root")
def test_a_read_only_data_folder_stops_the_brain_with_words_not_a_traceback(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir(mode=0o500)
    config = tmp_path / "skydive.toml"
    config.write_text(f'data_dir = "{data}"\n')
    try:
        with patch("skydive.gateway.hub.listen", side_effect=AssertionError("the brain must not start listening")):
            code = cli.main(["serve", "--config", str(config), "--port", "0", "--provider", "fake"])
    finally:
        data.chmod(0o700)
    err = capsys.readouterr().err
    assert code == 2
    assert f"error: cannot write {data / 'audit'}: Permission denied." in err
    assert "Traceback" not in err


def with_failing_doctor(monkeypatch, fails) -> None:
    """`skydive doctor` runs `fails` instead (any subcommand would do)."""
    parser = cli.build_parser()
    subcommands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    subcommands.choices["doctor"].set_defaults(func=fails)
    monkeypatch.setattr(cli, "build_parser", lambda: parser)


@pytest.mark.parametrize(
    "exc, words",
    [
        (OSError(errno.ENOSPC, "No space left on device", "/data/runs/x.jsonl"), "cannot write /data/runs/x.jsonl"),
        (sqlite3.OperationalError("database or disk is full"), "the task store in the data folder cannot be written"),
    ],
    ids=["disk full", "task store full"],
)
def test_a_full_disk_mid_command_ends_the_cli_with_words(monkeypatch, capsys, exc, words):
    def fails(_args):
        raise exc

    with_failing_doctor(monkeypatch, fails)
    assert cli.main(["doctor"]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"error: {words}") and "Free some disk space" in err


def test_other_cli_errors_still_raise(monkeypatch):
    def fails(_args):
        raise sqlite3.OperationalError("no such table: tasks")

    with_failing_doctor(monkeypatch, fails)
    with pytest.raises(sqlite3.OperationalError):
        cli.main(["doctor"])


# --------------------------------------------- 7. speech and Live fail


class BreaksMidUtterance:
    """Streams the first words, then the connection drops."""

    def __init__(self, exc: Exception):
        self.exc = exc
        self.on_delta = None

    async def transcribe(self, pcm, rate):
        await self.on_delta("open the")
        await asyncio.sleep(0.2)  # past the client's 150 ms between transcript updates
        raise self.exc


class Hears:
    def __init__(self, text: str):
        self.text = text

    async def transcribe(self, pcm, rate):
        return self.text


@pytest.mark.parametrize(
    "exc, message",
    [
        (httpx.ReadError("connection reset"), "Speech service connection failed."),
        (httpx.ReadTimeout("slow"), "Speech service timed out. Try again."),
        (RuntimeError("HTTP 500 from speech host"), "Transcription failed (HTTP 500)."),
    ],
    ids=["dropped", "timed out", "server error"],
)
def test_speech_to_text_failing_mid_utterance_says_so_and_the_next_press_works(monkeypatch, tmp_path, exc, message):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path))

    async def run():
        async with gateway(cfg) as connect:
            c = await connect(capabilities=["voice_transcript"])
            monkeypatch.setattr("skydive.gateway.voice.make_stt", lambda *a: BreaksMidUtterance(exc))
            await c.ws.send(SPEECH)
            await c.send("input.audio.end")
            assert (await c.wait("voice.transcript"))["text"] == "open the"
            assert await c.wait("error") == {"code": "audio", "message": message}
            assert not c.session.voice.busy() and not c.session.turn_busy() and not c.of("task.updated")
            monkeypatch.setattr("skydive.gateway.voice.make_stt", lambda *a: Hears("check the report"))
            with planner('done "ok"\n'):
                await c.ws.send(SPEECH)
                await c.send("input.audio.end")
                assert (await c.ended())["state"] == "done"

    asyncio.run(run())


def test_a_spoken_request_that_is_refused_says_why_like_a_typed_one(monkeypatch, tmp_path):
    # The scripted Demo planner never acts outside dry-run. Typed, the user
    # reads why; spoken, it used to be "Speech recognized. Task did not start."
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path))

    async def run():
        async with gateway(cfg) as connect:
            c = await connect(mode="background")
            monkeypatch.setattr("skydive.gateway.voice.make_stt", lambda *a: Hears("draft the report"))
            await c.ws.send(SPEECH)
            await c.send("input.audio.end")
            spoken = await c.wait("error")
            c.events.clear()
            await c.send("input.text.append", text="draft the report")
            typed = await c.wait("error")
            assert spoken == typed and spoken["code"] == "dry_run_only", spoken
            assert not c.session.turn_busy()

    asyncio.run(run())


def live_cfg(tmp_path) -> Config:
    return Config(provider="fake", decider="fake", live_provider="fake", data_dir=str(tmp_path))


def test_a_live_backend_that_disconnects_turns_live_off_with_its_reason(tmp_path):
    async def run():
        async with gateway(live_cfg(tmp_path)) as connect:
            c = await connect()
            await c.send("live.start")
            await c.wait("live.state", on=True)
            backend = c.session.live.backend
            await backend.q.put(LiveEvent("error", text="closed (1011)"))
            await backend.q.put(LiveEvent("closed"))
            off = await c.wait("live.state", on=False)
            assert off["error"] == "live session closed: closed (1011)"
            assert c.session.live is None and not c.session.turn_busy()
            await c.send("live.start")  # the user can turn it on again
            async with asyncio.timeout(3):
                while len(c.of("live.state", on=True)) < 2:
                    await asyncio.sleep(0.02)

    asyncio.run(run())


def test_a_live_stream_that_ends_quietly_still_turns_live_off(monkeypatch, tmp_path):
    async def quiet_events(self):
        while True:
            ev = await self.q.get()
            if ev.kind == "quit":
                return  # the socket dropped: no "closed" event
            yield ev

    monkeypatch.setattr(FakeLiveBackend, "events", quiet_events)

    async def run():
        async with gateway(live_cfg(tmp_path)) as connect:
            c = await connect()
            await c.send("live.start")
            await c.wait("live.state", on=True)
            await c.session.live.backend.q.put(LiveEvent("quit"))
            off = await c.wait("live.state", on=False)
            assert off["error"] == "live session closed: the Live model's stream ended"
            assert c.session.live is None

    asyncio.run(run())
