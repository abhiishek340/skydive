"""Energy VAD with adaptive noise floor and hangover. Pure Python.

The utterance ends after `hangover_ms` of silence. A steady sound below the
speech level (a fan or a hum close to the mic) is not silence to an energy
gate, so on its own it would keep the utterance open until it stops or
`max_utterance_s`. Noise escape: once the sound after the speech has stayed
at least `noise_escape_db` under its loudest part and within
`noise_steady_db` of one level for `noise_escape_ms`, the utterance ends
anyway. Speech rises and falls by more than that from syllable to syllable,
so it is never taken for that noise.
A shorter hangover was measured and dropped: below 500 ms it cut off words
said after a short pause (docs/benchmarks.md, end-of-speech replay).
"""

from __future__ import annotations

import array
import math
import operator
from dataclasses import dataclass, field


def _sum_squares(s: array.array) -> int:
    """The exact sum of the squared samples, in C: math.sumprod (Python 3.12+),
    else map over operator.mul. Both are exact for ints, like a Python loop."""
    sumprod = getattr(math, "sumprod", None)
    if sumprod is not None:
        return int(sumprod(s, s))
    return sum(map(operator.mul, s, s))


def rms_dbfs(pcm: bytes) -> float:
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    if not s:
        return -120.0
    acc = _sum_squares(s) / len(s)
    if acc <= 0:
        return -120.0
    return 20 * math.log10(math.sqrt(acc) / 32768.0)


@dataclass
class VADEvent:
    kind: str  # start | speech | end
    # Whole utterance so far (speech; b"" when feed was asked for no snapshot)
    # or final (end).
    pcm: bytes = b""
    t: float = 0.0  # seconds since stream start


@dataclass
class EnergyVAD:
    rate: int = 16000
    margin_db: float = 12.0  # above the noise floor
    min_db: float = -45.0  # absolute floor for speech
    start_ms: int = 90  # speech needed to open
    hangover_ms: int = 500  # silence needed to close
    noise_escape_ms: int = 750  # steady noise this long after speech closes too (0: off)
    noise_escape_db: float = 10.0  # at least this far below the loudest speech
    noise_steady_db: float = 6.0  # and within this range of levels the whole time
    max_utterance_s: float = 20.0
    noise_db: float = -60.0
    _voiced_samples: int = 0
    _silent_samples: int = 0
    _steady_samples: int = 0  # how long the sound has been steady and quiet
    _steady_lo: float = 0.0  # the range of levels in that run
    _steady_hi: float = 0.0
    _peak_db: float = -120.0  # loudest chunk of this utterance
    _active: bool = False
    _buf: bytearray = field(default_factory=bytearray)
    _pre: list[bytes] = field(default_factory=list)
    _total_samples: int = 0
    # Copies of the utterance handed out, and their bytes (T9.2).
    snapshots: int = 0
    copied: int = 0

    def _snapshot(self) -> bytes:
        self.snapshots += 1
        self.copied += len(self._buf)
        return bytes(self._buf)

    @property
    def _t(self) -> float:
        return self._total_samples / self.rate

    def feed(self, pcm: bytes, snapshot: bool = True) -> list[VADEvent]:
        """Events for one chunk. `snapshot=False`: a speech event carries no
        copy of the utterance (b""), for a caller that will not transcribe a
        partial now; copying the whole utterance on every chunk cost
        hundreds of megabytes over 20 s of speech (T9.2, based on upstream
        PR #674 by @Theskr142). An end event always carries the utterance;
        when one chunk gives both, they share one copy."""
        # Count PCM16 samples so fractional milliseconds survive across chunks.
        if not pcm:
            return []
        samples = len(pcm) // 2
        self._total_samples += samples
        db = rms_dbfs(pcm)
        voiced = db > max(self.min_db, self.noise_db + self.margin_db)
        if not voiced and not self._active:
            self.noise_db = 0.95 * self.noise_db + 0.05 * db
        out: list[VADEvent] = []
        if not self._active:
            self._pre = (self._pre + [pcm])[-10:]
            self._voiced_samples = self._voiced_samples + samples if voiced else 0
            self._peak_db = max(self._peak_db, db) if voiced else -120.0
            if self._voiced_samples * 1000 >= self.start_ms * self.rate:
                self._active = True
                self._silent_samples = 0
                self._steady_samples = 0
                self._buf = bytearray(b"".join(self._pre))
                out.append(VADEvent("start", t=self._t))
            return out
        self._buf.extend(pcm)
        if voiced:
            self._peak_db = max(self._peak_db, db)
        self._silent_samples = 0 if voiced else self._silent_samples + samples
        self._steady(db, voiced, samples)
        speech = VADEvent("speech", t=self._t)
        out.append(speech)
        escaped = self.noise_escape_ms > 0 and self._steady_samples * 1000 >= self.noise_escape_ms * self.rate
        if escaped:
            # That steady sound is the room now: the next request has to rise
            # above it, and the noise alone opens nothing.
            self.noise_db = max(self.noise_db, self._steady_hi)
        ends = (
            self._silent_samples * 1000 >= self.hangover_ms * self.rate
            or escaped
            or len(self._buf) / 2 / self.rate >= self.max_utterance_s
        )
        if snapshot or ends:
            speech.pcm = self._snapshot()
        if ends:
            out.append(VADEvent("end", speech.pcm, self._t))
            self._active = False
            self._voiced_samples = 0
            self._peak_db = -120.0
            self._buf = bytearray()
            self._pre = []
        return out

    def _steady(self, db: float, voiced: bool, samples: int) -> None:
        """Track the run of quiet, steady sound (see the module doc). Silence
        neither extends nor breaks it: the hangover handles silence."""
        if not voiced:
            return
        if db > self._peak_db - self.noise_escape_db:
            self._steady_samples = 0  # speech-loud: not noise
            return
        lo, hi = min(self._steady_lo, db), max(self._steady_hi, db)
        if self._steady_samples and hi - lo <= self.noise_steady_db:
            self._steady_lo, self._steady_hi = lo, hi
            self._steady_samples += samples
        else:  # the first quiet chunk, or the level moved: a new run starts here
            self._steady_lo = self._steady_hi = db
            self._steady_samples = samples

    def flush(self) -> list[VADEvent]:
        if self._active and self._buf:
            self._active = False
            pcm = self._snapshot()
            self._buf = bytearray()
            return [VADEvent("end", pcm, self._t)]
        return []
