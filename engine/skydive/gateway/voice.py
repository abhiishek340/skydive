"""Push to talk for one session: the audio of the current press, the speech
recognition that turns it into a request, and why nothing started when not."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from skydive.gateway.wire import MissingKey
from skydive.policy.redaction import redact
from skydive.voice.local_speech import LocalSpeechError, is_local
from skydive.voice.stt import AudioTooLong, MissingSTTKey, make_stt
from skydive.voice.utterance import clean_transcript, heard_speech, is_stop
from skydive.voice.words import correct

if TYPE_CHECKING:
    from skydive.gateway.session import Session

# Longest push to talk transcribed (24 kHz PCM16 in the buffer); also DeepSeek's cap.
MAX_TALK_S = 120
RATE = 24000


def _transcription_error(spec: str, exc: Exception) -> str:
    """Keep the reason visible in the app's 40-character overlay."""
    import httpx

    from skydive.voice.voice import stt_failure_reason

    if is_local(spec):
        return "On-device speech failed. Try typing."
    # Local Whisper wraps transport errors with the server address.
    if isinstance(exc.__cause__, httpx.TransportError):
        exc = exc.__cause__
    reason = stt_failure_reason(exc)
    if reason.startswith("HTTP "):
        return f"Transcription failed ({reason})."
    return {
        "timed out": "Speech service timed out. Try again.",
        "no server answered": "Cannot reach the speech service.",
        "network error": "Lost the speech service connection.",
    }.get(reason, "Transcription failed. Try typing.")


class VoiceService:
    def __init__(self, session: Session):
        self.s = session
        self.buffer = bytearray()
        # Push to talk ran past MAX_TALK_S: the rest is dropped and input.audio.end says so.
        self.overflow = False
        # A chunk of this press was invalid: the rest is dropped too, and
        # input.audio.end says so. No fragment of it is ever transcribed.
        self.invalid = False
        self.transcription: asyncio.Task | None = None

    @property
    def dropping(self) -> bool:
        """The rest of this press is dropped until input.audio.end, which says why."""
        return self.invalid or self.overflow

    def reset(self) -> None:
        """Forget the press in progress (Stop, Live starting)."""
        self.buffer.clear()
        self.overflow = False
        self.invalid = False

    def bad_chunk(self) -> None:
        """The audio around a bad chunk is not the whole utterance."""
        self.buffer.clear()
        self.invalid = True

    def feed(self, payload: bytes) -> None:
        if len(self.buffer) + len(payload) > RATE * 2 * MAX_TALK_S:
            # Not an invalid event: the user just talked long. Nothing of
            # this recording is transcribed or sent anywhere.
            self.buffer.clear()
            self.overflow = True
            return
        self.buffer.extend(payload)

    def busy(self) -> bool:
        return self.transcription is not None and not self.transcription.done()

    def _note(self, outcome: str, **fields: object) -> None:
        """How a spoken request ended, in the run log: the outcome and its
        sizes and times, never the words. A press that starts no task always
        leaves one of these, so a lost request can be told from a dropped one
        (seen live: two of twelve spoken requests started nothing and left no
        trace)."""
        telemetry = getattr(self.s, "telemetry", None)
        if telemetry is not None:
            telemetry.event("voice", outcome=outcome, **fields)

    async def end(self, pointer: dict[str, float] | None, dictation: bool = False) -> None:
        """input.audio.end: the talk keys were released. `dictation`: the
        dictation keys were (T9.6): the words are typed, never planned."""
        emit = self.s.emit
        heard_s = round(len(self.buffer) / (RATE * 2), 2)
        if self.invalid:
            # The client shows Thinking on release: say why nothing starts.
            self.invalid = False
            self._note("invalid_audio")
            await emit("error", code="audio", message="Could not read the audio. Try again.")
            return
        if self.overflow:
            self.overflow = False
            self.buffer.clear()
            self._note("too_long")
            await emit(
                "error",
                code="audio",
                message=f"Over {MAX_TALK_S} s of speech, so nothing was sent. Say it in shorter parts, or type it.",
            )
            return
        # Both are ordinary at the talk keys, not protocol errors: a tap
        # shorter than the mic's start-up sends no PCM, and a second
        # utterance can end while the first is transcribing.
        if self.busy():
            self.buffer.clear()  # never prepend it to the next utterance
            self._note("busy", audio_s=heard_s)
            await emit("error", code="audio_busy", message="Still transcribing, try again")
            return
        if not self.buffer:
            self._note("no_audio")
            await emit("error", code="audio_empty", message="No audio: hold the talk keys")
            return
        # Where a spoken "click" lands: the pointer when the talk keys were
        # released (instant commands), for this request only.
        if not dictation:
            self.s.prefetch_screen_text()  # the newest frame, while the speech is transcribed
        self._note("transcribing", audio_s=heard_s)
        self.transcription = asyncio.create_task(self.listen(bytes(self.buffer), dictation, pointer))
        self.buffer.clear()

    async def listen(self, pcm: bytes, dictation: bool = False, pointer: dict[str, float] | None = None) -> None:
        s = self.s
        failure = None
        try:
            # Silence is never transcribed (nor sent to a cloud speech service).
            stt = make_stt(s.cfg.stt, s.cfg)
            if "voice_transcript" in getattr(s, "capabilities", ()) and hasattr(stt, "on_delta"):
                stt.on_delta = self._showing()  # the words as they stream in (T9.9)
            t0 = time.perf_counter()
            speech = heard_speech(pcm, RATE)
            text = await stt.transcribe(pcm, RATE) if speech else ""
            stt_ms = round((time.perf_counter() - t0) * 1000)
            # Speech-to-text writes noise as tags ("[BLANK_AUDIO]", "(coughing)"):
            # those are not a request, so nothing is planned for them.
            text = correct(clean_transcript(text), s.cfg.custom_words)  # T9.4
            if not text:
                self._note("no_speech" if not speech else "no_words", stt_ms=stt_ms)
                await s.emit("error", code="audio", message="No speech heard")
                return
            failure = "Heard you, but the task did not start."
            if is_stop(text):
                # "stop", "arrête", "توقف" ...: stop like Esc twice, even while
                # a task runs (a new task would only be refused as busy).
                failure = "Heard stop, but could not stop the task."
                self._note("stop", stt_ms=stt_ms)
                await s.stop()
                return
            if await s.answer_by_voice(text):
                self._note("confirm_answer", stt_ms=stt_ms)
                return  # a confirmation was open: the transcript was its answer, or none (T9.5)
            if dictation:
                failure = "Heard you, but nothing was typed."
                self._note("dictation", stt_ms=stt_ms, chars=len(text))
                await s.dictate(text)  # typed into the focused field, never planned (T9.6)
                return
            if s.guard_tripped():
                # The privacy guard stopped every frame: nothing may run, and
                # the user is told so instead of hearing nothing back.
                self._note("guard_tripped", stt_ms=stt_ms)
                await s.emit(
                    "error", code="audio", message="Heard you, but the screen check stopped, so nothing started."
                )
                return
            self._note("started", stt_ms=stt_ms, chars=len(text))
            await s.start(text, user=True, pointer=pointer)  # spoken by the user
        except Exception as exc:
            self._note("failed", error=type(exc).__name__)
            await self.failed(exc, failure)

    def _showing(self) -> Callable[[str], Awaitable[None]]:
        """Send the transcript so far to the client, at most every 150 ms."""
        last = [0.0]

        async def show(text: str) -> None:
            now = asyncio.get_running_loop().time()
            if now - last[0] < 0.15:
                return
            last[0] = now
            shown = clean_transcript(text)[:500]
            if shown:
                await self.s.emit("voice.transcript", text=shown)

        return show

    async def _said_like_typed(self, exc: Exception) -> bool:
        """Report `exc` as the receive loop reports a typed request's refusal,
        when it is one with its own words. False when it is not (nothing sent)."""
        from skydive.gateway.session import NoFreshFrame, Refused, report_failure  # session imports this module
        from skydive.gateway.wire import DryRunOnly, ModelUnavailable, ScreenFeedStopped
        from skydive.models.costs import BudgetExceeded
        from skydive.policy.gate import DeciderRequired

        # ModelUnavailable: a misspelt provider (opnai:gpt) says so, spoken or typed.
        worded = (
            DryRunOnly,
            DeciderRequired,
            BudgetExceeded,
            Refused,
            NoFreshFrame,
            ScreenFeedStopped,
            ModelUnavailable,
        )
        return isinstance(exc, worded) and await report_failure(self.s.emit, exc)

    async def failed(self, exc: Exception, failure: str | None) -> None:
        """Say why a press started nothing, in words the overlay can show."""
        s = self.s
        s.last_error = str(exc)
        if isinstance(exc, MissingSTTKey):
            message = (
                f"No key for {exc.vendor_label} speech to text. Add it in Settings > Agent, or pick "
                "on-device speech in Settings > Voice."
            )
        elif isinstance(exc, AudioTooLong):
            # DeepSeek takes 120 s at most: say so instead of failing silently.
            message = (
                f"{math.ceil(exc.seconds)} s is too long: {exc.vendor_label} takes up to {exc.limit_s:.0f} s. "
                "Nothing was sent. Say it in shorter parts, or type it."
            )
        elif isinstance(exc, LocalSpeechError):
            message = redact(str(exc))
        elif isinstance(exc, MissingKey):
            # Speech was recognized; the model has no key. Same code and words
            # as a typed request, so the app can send the user to Settings.
            await s.emit("error", code="missing_key", message=redact(str(exc)))
            return
        elif failure is not None and await self._said_like_typed(exc):
            # Recognized, then refused for a reason a typed request would
            # name too (the Demo model in an acting mode, today's spending
            # cap, a busy session): the same code and words, not a generic
            # "Task did not start".
            return
        else:
            s.last_error = f"{type(exc).__name__}: {exc}"[:300]  # local only, for logs and benches
            message = failure or _transcription_error(s.cfg.stt, exc)
        await s.emit("error", code="audio", message=message)
