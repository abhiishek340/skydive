"""Hands-free: talk without holding a key (M9, T9.8; upstream #145).

Off by default. The app turns it on with `handsfree.start` after the user
agreed, shows a listening indicator the whole time, and streams the
microphone as it does for push to talk. Every utterance the detector cuts
is transcribed and goes through the addressed-to-agent check before
anything runs; with `wake_word` it must also start with "SkyDive". Speech
that fails either is dropped: the client hears that something was ignored
(`voice.heard`), never what. "stop" stops the task, an open confirmation
takes a spoken yes or no, and anything else starts a task like a spoken
request.

What it does not do, on purpose:
- no partial transcripts: an utterance starts nothing before it ends, and a
  noisy room does not cost a transcription every second;
- no room audio to a cloud speech service unless the app says the user
  accepted that (`cloud_ok`): the consent names where the audio goes;
- it turns itself off after `handsfree_quiet_s` without speech (the app
  also turns it off on screen lock and on Esc twice).

The design of upstream PR #585 by @ThalesMMS (consent naming the speech
server, both voice checks, dropping rejected transcripts without logging,
auto-off) was reviewed; its code was not imported.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from skydive.models.deciders import get_decider
from skydive.models.deciders.base import Decider
from skydive.voice.stt import MissingSTTKey, make_stt, missing_key, voice_stays_local
from skydive.voice.utterance import is_stop
from skydive.voice.voice import VoicePipeline

if TYPE_CHECKING:
    from skydive.gateway.session import Session

RATE = 24_000  # the client's PCM16 rate
QUEUE_CHUNKS = 400  # about 16 s of 40 ms chunks: past it, audio is dropped rather than held
# "Hay": how speech-to-text hears "Hey" before a name (seen live: "HaySkyDive").
WAKE = re.compile(r"^\s*(?:hey|hay|ok|okay|hi)?[\s,]*(?:sky\s?dive)\b[\s,.:!]*", re.IGNORECASE)


def after_wake_word(text: str) -> str | None:
    """The request after the wake word, or None when the utterance does not start with it."""
    m = WAKE.match(text or "")
    if not m:
        return None
    rest = text[m.end() :].strip()
    return rest or None


class HandsFree:
    def __init__(self, session: Session):
        self.s = session
        self.on = False
        self.wake_word = False
        self.queue: asyncio.Queue[bytes | None] | None = None
        self.task: asyncio.Task | None = None
        self.watch: asyncio.Task | None = None
        self.last_speech = 0.0
        self.dropped = 0  # chunks dropped because the queue was full

    def decider(self) -> Decider | None:
        try:
            return get_decider(self.s.cfg.decider, self.s.cfg)
        except Exception:
            return None  # no key or no backend: only the wake word can tell requests apart

    def refusal(self, wake_word: bool, cloud_ok: bool, decider: Decider | None) -> str:
        s = self.s
        if s.live is not None:
            return "Live mode is on: turn it off first"
        if not voice_stays_local(s.cfg) and not cloud_ok:
            return f"Hands-free sends room audio to {s.cfg.stt.split(':')[0]}: confirm it in the app first"
        if decider is None and not wake_word:
            return "No safety model can tell requests from conversation: turn on the wake word"
        return ""

    async def start(self, wake_word: bool, cloud_ok: bool) -> None:
        s = self.s
        if self.on:
            return
        decider = self.decider()
        if why := self.refusal(wake_word, cloud_ok, decider):
            await s.emit("handsfree.state", on=False, reason=why)
            return
        stt = make_stt(s.cfg.stt, s.cfg)  # raises for an unknown spec: the session reports it
        if missing_key(stt):
            # Every utterance would fail to transcribe, and the pipeline drops
            # failed ones without a word: say so now instead of listening deaf.
            label = MissingSTTKey(stt.name).vendor_label
            await s.emit(
                "handsfree.state",
                on=False,
                reason=f"No key for {label} speech to text: add it in Settings > Agent, or pick on-device speech",
            )
            return
        self.on, self.wake_word = True, wake_word
        self.queue = asyncio.Queue(maxsize=QUEUE_CHUNKS)
        self.last_speech = s.clock.now()
        pipe = VoicePipeline(
            stt,
            decider,
            partial_every_s=float("inf"),  # no partial transcripts (see the module doc)
            on_final=self._heard,
            on_ignored=self._ignored,
            words=list(getattr(s.cfg, "custom_words", []) or []),
        )
        self.task = asyncio.create_task(self._run(pipe))
        self.watch = asyncio.create_task(self._quiet())
        await s.emit("handsfree.state", on=True, wake_word=wake_word)

    def feed(self, payload: bytes) -> None:
        if not self.on or self.queue is None:
            return
        try:
            self.queue.put_nowait(payload)
        except asyncio.QueueFull:
            self.dropped += 1  # never block the socket on a slow recognizer

    async def stop(self, reason: str = "turned off", notify: bool = True) -> None:
        if not self.on:
            return
        self.on = False
        tasks = [t for t in (self.task, self.watch) if t is not None and t is not asyncio.current_task()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.task = self.watch = None
        self.queue = None
        if notify:
            await self.s.emit("handsfree.state", on=False, reason=reason)

    async def _chunks(self) -> AsyncIterator[tuple[bytes, int]]:
        q = self.queue
        while self.on and q is not None:
            chunk = await q.get()
            if chunk is None:
                return
            yield chunk, RATE

    async def _run(self, pipe: VoicePipeline) -> None:
        try:
            await pipe.run(self._chunks())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the recognizer or the stream broke: say so and turn off
            await self.stop(f"hands-free stopped: {type(exc).__name__}")

    async def _quiet(self) -> None:
        limit = float(getattr(self.s.cfg, "handsfree_quiet_s", 600.0))
        while self.on:
            await asyncio.sleep(min(5.0, limit))
            if self.on and self.s.clock.now() - self.last_speech >= limit:
                await self.stop(f"no speech for {round(limit / 60)} minutes")
                return

    async def _ignored(self, _text: str) -> None:
        # The text is not logged, shown or kept: only that something was ignored.
        self.last_speech = self.s.clock.now()
        await self.s.emit("voice.heard", started=False, reason="not addressed to SkyDive")

    async def _heard(self, text: str) -> None:
        s = self.s
        self.last_speech = s.clock.now()
        if self.wake_word:
            request = after_wake_word(text)
            if request is None:
                await s.emit("voice.heard", started=False, reason="no wake word")
                return
            text = request
        if is_stop(text):
            await s.stop()
            await s.emit("voice.heard", started=False, reason="stopped")
            return
        if await s.answer_by_voice(text):
            return
        if s.job is not None and not s.job.done():
            await s.emit("voice.heard", started=False, reason="busy")
            return
        if s.guard_tripped():
            return
        try:
            await s.start(text, user=True)  # spoken by the user
        except Exception as exc:
            # Say why, as push to talk does, and keep listening: one request
            # that cannot start (no key, busy, a dry-run-only model) is not
            # a broken microphone.
            await s.emit("voice.heard", started=False, reason="not started")
            await s.voice.failed(exc, "Speech recognized. Task did not start.")
            return
        await s.emit("voice.heard", started=True)
