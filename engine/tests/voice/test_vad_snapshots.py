"""No whole-utterance copy between partials (T9.2).

Based on upstream PR #674 by @Theskr142 (its measurements and cases,
written for SkyDive's detector)."""

import asyncio
import math
import struct

from skydive.voice import vad as vad_module
from skydive.voice import voice as voice_module
from skydive.voice.stt import FakeSTT
from skydive.voice.vad import EnergyVAD
from skydive.voice.voice import VoicePipeline

RATE = 16_000
CHUNK = RATE * 30 // 1000  # 30 ms


def tone(ms, amp=8000):
    n = RATE * ms // 1000
    return struct.pack(f"<{n}h", *(int(amp * math.sin(2 * math.pi * 440 * i / RATE)) for i in range(n)))


def chunks(audio):
    return [audio[i : i + CHUNK * 2] for i in range(0, len(audio), CHUNK * 2)]


def speech_then_silence(seconds):
    second = bytes(RATE * 2)  # one second of PCM16 silence
    return chunks(second + tone(seconds * 1000) + second)


def events(stream, snapshot):
    v = EnergyVAD(rate=RATE)
    out = [(e.kind, e.pcm) for c in stream for e in v.feed(c, snapshot=snapshot(c))]
    out += [(e.kind, e.pcm) for e in v.flush()]
    return out, v


def test_without_snapshots_speech_events_carry_no_copy_and_the_end_is_the_same():
    stream = speech_then_silence(3)
    always, v_always = events(stream, lambda c: True)
    never, v_never = events(stream, lambda c: False)
    assert [k for k, _ in always] == [k for k, _ in never]  # same events, same order
    assert [p for k, p in always if k == "end"] == [p for k, p in never if k == "end"]  # same audio
    # Only the speech event of the chunk that ends the utterance carries audio (the end's copy).
    assert sum(1 for k, p in never if k == "speech" and p) == 1
    assert v_never.snapshots == 1  # only the end
    assert v_always.snapshots > 90
    assert v_never.copied * 20 < v_always.copied


def test_a_chunk_that_ends_the_utterance_shares_one_copy():
    v = EnergyVAD(rate=RATE)
    out = []
    for c in speech_then_silence(1):
        out += v.feed(c, snapshot=True)
    speech_then_end = [i for i, e in enumerate(out) if e.kind == "end"]
    i = speech_then_end[0]
    assert out[i - 1].kind == "speech" and out[i - 1].pcm is out[i].pcm


def test_the_pipeline_copies_only_for_partials(monkeypatch):
    made = []

    class Counting(EnergyVAD):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(voice_module, "EnergyVAD", Counting)
    stream = speech_then_silence(5)

    async def go():
        async def feed():
            for c in stream:
                yield c, RATE

        # partial_every_s far above the test's run time: only the first chunk
        # after start may take a partial.
        pipe = VoicePipeline(FakeSTT("scroll down a bit"), None, partial_every_s=60)
        await pipe.run(feed())
        return pipe

    pipe = asyncio.run(go())
    assert any(e.kind == "final" for e in pipe.events)
    v = made[0]
    voiced_chunks = sum(1 for c in stream if vad_module.rms_dbfs(c) > -45)
    assert voiced_chunks > 150
    assert v.snapshots <= 3  # the first partial, and the end
