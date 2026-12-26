"""Every spoken request leaves its outcome in the run log (never its words),
so a request that started nothing can be told apart from one that never
arrived. Seen live: two of twelve spoken requests started no task and left
no trace."""

import asyncio
import math
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

from skydive.gateway.session import Session
from skydive.system.config import Config

RATE = 24_000
TONE = struct.pack(f"<{RATE}h", *(int(8000 * math.sin(2 * math.pi * 300 * i / RATE)) for i in range(RATE)))
SILENCE = bytes(RATE * 2)


class Log:
    def __init__(self):
        self.events = []

    def event(self, kind, **fields):
        self.events.append((kind, fields))

    def outcomes(self):
        return [f["outcome"] for k, f in self.events if k == "voice"]


def session(stt="fake:open my mail"):
    s = Session(Config(stt=stt))
    s.mode = "background"
    s.emit = AsyncMock()
    s.start = AsyncMock()
    s.telemetry = Log()
    return s


def run(s, coro):
    try:
        return asyncio.run(coro)
    finally:
        asyncio.run(s.close())


def test_a_request_that_starts_says_so_without_its_words():
    s = session()
    run(s, s.voice.listen(TONE))
    assert s.telemetry.outcomes() == ["started"]
    fields = [f for k, f in s.telemetry.events if k == "voice"][0]
    assert fields["chars"] == len("open my mail") and "text" not in fields
    s.start.assert_awaited_once()


def test_silence_is_logged_as_no_speech():
    s = session()
    run(s, s.voice.listen(SILENCE))
    assert s.telemetry.outcomes() == ["no_speech"]
    s.start.assert_not_called()


def test_a_release_with_no_audio_is_logged():
    s = session()
    run(s, s.voice.end(None))
    assert s.telemetry.outcomes() == ["no_audio"]


def test_a_release_while_transcribing_is_logged_as_busy():
    s = session()

    async def go():
        s.voice.transcription = asyncio.get_running_loop().create_future()  # still transcribing
        s.voice.feed(TONE)
        await s.voice.end(None)
        s.voice.transcription.cancel()

    run(s, go())
    assert s.telemetry.outcomes() == ["busy"]


def test_a_tripped_screen_guard_says_why_nothing_started():
    s = session()
    s.frame_guard = SimpleNamespace(tripped="frames held")
    run(s, s.voice.listen(TONE))
    assert s.telemetry.outcomes() == ["guard_tripped"]
    s.start.assert_not_called()
    errors = [c.kwargs for c in s.emit.await_args_list if c.args == ("error",)]
    assert errors and "nothing started" in errors[-1]["message"]
