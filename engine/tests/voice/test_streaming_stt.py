"""Streamed transcription text (T9.9).

OpenAI's transcription models stream their text as server-sent events
(transcript.text.delta, then transcript.text.done); whisper-1 ignores the
flag. These tests use a mock transport with that event shape."""

import asyncio
import json
import math
import struct
from unittest.mock import AsyncMock

import httpx
import pytest

from skydive.gateway.session import Session
from skydive.system.config import Config
from skydive.voice import stt as stt_mod

PCM = struct.pack("<1600h", *(int(8000 * math.sin(i / 3)) for i in range(1600)))


def sse(*events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()


def run_stt(monkeypatch, model, body, status=200, on_delta=True):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["body"] = req.content
        headers = {"content-type": "text/event-stream" if b"stream" in req.content else "application/json"}
        return httpx.Response(status, content=body, headers=headers)

    deltas = []

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
            monkeypatch.setattr(stt_mod, "client", lambda _: mock_client)
            rec = stt_mod.make_stt(f"openai:{model}", Config())
            if on_delta:
                rec.on_delta = deltas.append
            return await rec.transcribe(PCM, 16000), rec

    text, rec = asyncio.run(go())
    return text, rec, deltas, seen


def test_a_streaming_model_reports_the_words_as_they_arrive(monkeypatch):
    body = sse(
        {"type": "transcript.text.delta", "delta": "Open"},
        {"type": "transcript.text.delta", "delta": " my mail"},
        {"type": "transcript.text.done", "text": "Open my mail."},
    )
    text, rec, deltas, seen = run_stt(monkeypatch, "gpt-4o-mini-transcribe", body)
    assert rec.streams and rec.last_request["stream"] == "true"
    assert b'name="stream"' in seen["body"]
    assert deltas == ["Open", "Open my mail"]
    assert text == "Open my mail."  # the done event's text wins


def test_without_a_done_event_the_deltas_are_the_text(monkeypatch):
    body = sse(
        {"type": "transcript.text.delta", "delta": "scroll"}, {"type": "transcript.text.delta", "delta": " down"}
    )
    text, _, _, _ = run_stt(monkeypatch, "gpt-transcribe", body)
    assert text == "scroll down"


def test_junk_lines_are_skipped(monkeypatch):
    body = b": keep-alive\n\ndata: not json\n\n" + sse({"type": "transcript.text.done", "text": "next tab"})
    text, _, _, _ = run_stt(monkeypatch, "gpt-4o-transcribe", body)
    assert text == "next tab"


def test_whisper_and_callers_without_a_callback_make_one_plain_request(monkeypatch):
    text, rec, deltas, seen = run_stt(monkeypatch, "whisper-1", json.dumps({"text": "hello"}).encode())
    assert not rec.streams and "stream" not in rec.last_request and text == "hello" and deltas == []
    text, rec, _, seen = run_stt(
        monkeypatch, "gpt-4o-mini-transcribe", json.dumps({"text": "hello"}).encode(), on_delta=False
    )
    assert "stream" not in rec.last_request and text == "hello"


def test_an_error_never_carries_the_key(monkeypatch):
    with pytest.raises(RuntimeError, match="STT HTTP 401") as err:
        run_stt(monkeypatch, "gpt-4o-mini-transcribe", b'{"error": "bad key test-key"}', status=401)
    assert "Bearer" not in str(err.value)


def test_other_vendors_are_not_assumed_to_stream():
    rec = stt_mod.make_stt("groq:whisper-large-v3", Config())
    assert not rec.streams


class Streaming:
    """A speech adapter that streams: calls on_delta, then returns the text."""

    name = "fake-stream"

    def __init__(self):
        self.on_delta = None

    async def transcribe(self, pcm, rate):
        for partial in ("open", "open my", "open my mail"):
            if self.on_delta is not None:
                await self.on_delta(partial)
                await asyncio.sleep(0.2)  # longer than the 150 ms between updates
        return "open my mail"


def push_to_talk(monkeypatch, capable):
    rate = 24_000
    tone = struct.pack(f"<{rate}h", *(int(8000 * math.sin(2 * math.pi * 300 * i / rate)) for i in range(rate)))
    s = Session(Config())
    s.capabilities = {"voice_transcript"} if capable else set()
    s.emit = AsyncMock()
    s.start = AsyncMock()
    import skydive.gateway.voice as gv

    monkeypatch.setattr(gv, "make_stt", lambda spec, cfg: Streaming())

    async def go():
        try:
            await s.voice.listen(tone)
        finally:
            await s.close()

    asyncio.run(go())
    return [c.kwargs for c in s.emit.await_args_list if c.args == ("voice.transcript",)], s


def test_push_to_talk_shows_the_words_as_they_stream_to_a_capable_client(monkeypatch):
    shown, s = push_to_talk(monkeypatch, capable=True)
    assert [x["text"] for x in shown] == ["open", "open my", "open my mail"]
    s.start.assert_awaited_once()  # the request starts from the final text
    assert s.start.await_args.args[0] == "open my mail"


def test_a_client_without_the_capability_gets_none(monkeypatch):
    shown, s = push_to_talk(monkeypatch, capable=False)
    assert shown == [] and s.start.await_args.args[0] == "open my mail"
