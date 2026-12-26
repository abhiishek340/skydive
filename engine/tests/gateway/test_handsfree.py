"""Hands-free listening (T9.8, upstream #145)."""

import asyncio
import math
import struct
from unittest.mock import AsyncMock

import pytest

from skydive.gateway.handsfree import HandsFree, after_wake_word
from skydive.gateway.session import Session
from skydive.models.deciders.fake import FakeDecider
from skydive.system.config import Config
from skydive.voice.stt import FakeSTT

RATE = 24_000


def tone(seconds):
    n = int(RATE * seconds)
    return struct.pack(f"<{n}h", *(int(8000 * math.sin(2 * math.pi * 300 * i / RATE)) for i in range(n)))


def utterance(seconds=1.0):
    """An utterance with silence around it, in 40 ms chunks."""
    audio = bytes(RATE * 2) + tone(seconds) + bytes(RATE * 2)
    step = RATE * 2 * 40 // 1000
    return [audio[i : i + step] for i in range(0, len(audio), step)]


@pytest.mark.parametrize(
    "text, rest",
    [
        ("SkyDive, open my mail", "open my mail"),
        ("hey skydive scroll down", "scroll down"),
        ("Sky dive: next tab", "next tab"),
        ("ok SkyDive. stop", "stop"),
        ("Hay SkyDive, open my mail", "open my mail"),
        ("HaySkyDive in Calculator", "in Calculator"),
        ("open my mail", None),
        ("I told skydive to stop", None),  # not at the start
        ("SkyDive", None),  # nothing after it
    ],
)
def test_the_wake_word(text, rest):
    assert after_wake_word(text) == rest


def session(stt="fake:open my mail", p=0.9, **cfg):
    s = Session(Config(stt=stt, **cfg))
    s.capabilities = {"hands_free", "voice_confirm"}
    s.emit = AsyncMock()
    s.start = AsyncMock()
    s.stop = AsyncMock()
    decider = FakeDecider({"addressed_to_agent": p})
    s.handsfree.decider = lambda: decider
    return s


def emitted(s, kind):
    return [c.kwargs for c in s.emit.await_args_list if c.args == (kind,)]


def speak(s, start, chunks_list, settle=0.3):
    async def go():
        try:
            await s._on_handsfree(start, "handsfree.start")
            for chunks in chunks_list:
                for c in chunks:
                    s.handsfree.feed(c)
                    await asyncio.sleep(0)
            await asyncio.sleep(settle)
        finally:
            await s.close()

    asyncio.run(go())


def test_a_request_meant_for_skydive_starts_a_task():
    s = session()
    speak(s, {"cloud_ok": True}, [utterance()])
    assert emitted(s, "handsfree.state")[0] == {"on": True, "wake_word": False}
    s.start.assert_awaited_once()
    assert s.start.await_args.args[0] == "open my mail" and s.start.await_args.kwargs == {"user": True}
    assert emitted(s, "voice.heard") == [{"started": True}]


def test_speech_not_meant_for_skydive_is_dropped_and_its_words_never_leave():
    s = session(stt="fake:she said the meeting moved", p=0.1)
    speak(s, {"cloud_ok": True}, [utterance()])
    s.start.assert_not_called()
    assert emitted(s, "voice.heard") == [{"started": False, "reason": "not addressed to SkyDive"}]
    everything = str(s.emit.await_args_list)
    assert "meeting" not in everything


def test_wake_word_mode_needs_the_word():
    s = session(stt="fake:open my mail")
    speak(s, {"cloud_ok": True, "wake_word": True}, [utterance()])
    s.start.assert_not_called()
    assert emitted(s, "voice.heard") == [{"started": False, "reason": "no wake word"}]

    s = session(stt="fake:SkyDive open my mail")
    speak(s, {"cloud_ok": True, "wake_word": True}, [utterance()])
    assert s.start.await_args.args[0] == "open my mail"


def test_stop_stops_and_a_busy_session_is_not_interrupted():
    s = session(stt="fake:stop")
    speak(s, {"cloud_ok": True}, [utterance()])
    # The spoken stop (no arguments); closing the session afterwards calls stop(False) too.
    assert [c.args for c in s.stop.await_args_list][0] == ()
    s.start.assert_not_called()

    s = session()

    async def go():
        s.job = asyncio.get_running_loop().create_future()  # a task is running
        try:
            await s._on_handsfree({"cloud_ok": True}, "handsfree.start")
            for c in utterance():
                s.handsfree.feed(c)
                await asyncio.sleep(0)
            await asyncio.sleep(0.3)
        finally:
            s.job.cancel()
            s.job = None
            await s.close()

    asyncio.run(go())
    s.start.assert_not_called()
    assert emitted(s, "voice.heard") == [{"started": False, "reason": "busy"}]


def test_no_partial_transcripts():
    s = session()
    stt = FakeSTT("open my mail")
    import skydive.gateway.handsfree as hf

    original = hf.make_stt
    hf.make_stt = lambda spec, cfg: stt
    try:
        speak(s, {"cloud_ok": True}, [utterance(3.0)])
    finally:
        hf.make_stt = original
    assert stt.calls == 1  # the whole utterance once, never every second


@pytest.mark.parametrize(
    "start, why",
    [
        ({}, "confirm it in the app"),  # cloud speech without the user's OK
        ({"cloud_ok": False, "wake_word": True}, "confirm it in the app"),
    ],
)
def test_room_audio_never_goes_to_a_cloud_service_without_the_users_ok(start, why):
    s = session()
    speak(s, start, [])
    state = emitted(s, "handsfree.state")[0]
    assert state["on"] is False and why in state["reason"]
    assert not s.handsfree.on


def test_without_a_safety_model_the_wake_word_is_required():
    s = session()
    s.handsfree.decider = lambda: None
    speak(s, {"cloud_ok": True}, [])
    assert "wake word" in emitted(s, "handsfree.state")[0]["reason"]
    s = session()
    s.handsfree.decider = lambda: None
    speak(s, {"cloud_ok": True, "wake_word": True}, [])
    assert emitted(s, "handsfree.state")[0]["on"] is True


def test_a_client_that_did_not_declare_it_cannot_turn_it_on():
    s = session()
    s.capabilities = set()
    speak(s, {"cloud_ok": True}, [])
    assert emitted(s, "handsfree.state") == [{"on": False, "reason": "this client did not declare hands_free"}]


def test_it_turns_itself_off_after_a_quiet_period():
    s = session(handsfree_quiet_s=0.05)
    speak(s, {"cloud_ok": True}, [], settle=0.3)
    off = emitted(s, "handsfree.state")[-1]
    assert off["on"] is False and "no speech" in off["reason"]


def test_audio_goes_to_hands_free_while_it_is_on_and_live_takes_over():
    s = session()
    s.voice.feed = lambda payload: pytest.fail("push to talk got hands-free audio")
    fed = []

    async def go():
        try:
            await s._on_handsfree({"cloud_ok": True}, "handsfree.start")
            s.handsfree.feed = fed.append
            header = struct.pack("<BdI", 2, 1.0, 1)
            s.media(header + b"\x00\x00" * 480)
            assert fed  # routed to hands-free
            s.live_service.start = AsyncMock()
            await s.live_start()
            assert not s.handsfree.on  # Live streams the microphone itself
        finally:
            await s.close()

    asyncio.run(go())


def test_stop_from_the_client():
    s = session()

    async def go():
        try:
            await s._on_handsfree({"cloud_ok": True}, "handsfree.start")
            await s._on_handsfree({}, "handsfree.stop")
            assert not s.handsfree.on
        finally:
            await s.close()

    asyncio.run(go())
    assert emitted(s, "handsfree.state")[-1] == {"on": False, "reason": "turned off"}


def test_late_audio_after_stop_is_dropped():
    h = HandsFree(session())
    h.feed(b"\x00\x00")  # off: nothing queued, nothing raised
    assert h.queue is None


def test_cloud_speech_without_a_key_is_refused_instead_of_listening_deaf(monkeypatch):
    # Every utterance would fail to transcribe, and failed ones are dropped
    # without a word: the user would talk to a microphone that never answers.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    s = session(stt="openai:gpt-4o-mini-transcribe")
    monkeypatch.setattr(s.cfg, "api_key", lambda _vendor: None)
    speak(s, {"cloud_ok": True, "wake_word": True}, [])
    state = emitted(s, "handsfree.state")[0]
    assert state["on"] is False and state["reason"].startswith("No key for OpenAI speech to text")
    assert not s.handsfree.on
