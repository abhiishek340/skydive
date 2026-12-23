"""On-device Whisper: a long push to talk is transcribed whole, and a hum
costs a bounded number of decoded tokens. Measured on whisper:small (M4,
other work running): a 2 s 60 Hz hum took 41 s (448 tokens of spaces) before
the cap and 2.3 s after; 45 s of speech came back as 30 words before
splitting and 144 after."""

from types import SimpleNamespace

import pytest

from skydive.voice.local_speech import RATE, WHISPER_WINDOW_S, Model, whisper_parts


class FakeWhisper:
    """onnx-asr's shape: an adapter whose `.asr` decodes in `_decoding`."""

    def __init__(self):
        self.max_lengths = []
        self.lengths = []
        self.asr = SimpleNamespace(_decoding=self._decoding)

    def _decoding(self, features, tokens, max_length=448):
        self.max_lengths.append(max_length)
        return tokens

    def recognize(self, wave, sample_rate, **options):
        self.lengths.append(len(wave))
        self.asr._decoding(None, SimpleNamespace(shape=(1, 1)), 3)  # language detection
        self.asr._decoding(None, SimpleNamespace(shape=(1, 4)))
        return "words"


def whisper_model(asr, kind="whisper"):
    m = Model.__new__(Model)
    m.asr, m.whisper, m.budget = asr, kind == "whisper", 0
    if m.whisper:
        m._cap_decoding()
    return m


def test_each_whisper_pass_decodes_at_most_its_budget():
    asr = FakeWhisper()
    m = whisper_model(asr)
    assert m._recognize([0.0] * (2 * RATE), {}) == "words"
    # Detection keeps its 3 tokens; the transcript gets 16 + 15 per second, not 448.
    assert asr.max_lengths == [3, 4 + 16 + 30]
    asr.max_lengths.clear()
    m._recognize([0.0] * (WHISPER_WINDOW_S * RATE), {})
    assert asr.max_lengths == [3, 448]  # a full window keeps the model's own limit


def test_other_models_are_not_capped():
    asr = FakeWhisper()
    m = whisper_model(asr, kind="nemo-conformer-tdt")
    m._recognize([0.0] * RATE, {})
    assert asr.max_lengths == [3, 448]


def test_a_long_recording_is_cut_at_quiet_moments():
    np = pytest.importorskip("numpy")
    t = np.arange(75 * RATE) / RATE
    wave = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    for gap in (24.0, 50.5):  # pauses between sentences
        wave[int(gap * RATE) : int((gap + 0.4) * RATE)] = 0
    parts = whisper_parts(np, wave)
    assert len(parts) == 3 and all(len(p) <= WHISPER_WINDOW_S * RATE for p in parts)
    assert np.array_equal(np.concatenate(parts), wave)  # nothing lost or repeated
    cuts = np.cumsum([len(p) for p in parts])[:-1] / RATE
    assert 24.0 <= cuts[0] <= 24.4 and 50.5 <= cuts[1] <= 50.9
    assert len(whisper_parts(np, wave[: 10 * RATE])) == 1


def test_whisper_transcribes_every_part_of_a_long_recording():
    np = pytest.importorskip("numpy")
    asr = FakeWhisper()
    m = whisper_model(asr)
    m.np, m.spec, m.options = np, "whisper:small", {}
    pcm = (np.ones(70 * RATE) * 3000).astype(np.int16).tobytes()
    assert m.transcribe(pcm, RATE) == "words words words"
    assert sum(asr.lengths) == 70 * RATE and max(asr.lengths) <= WHISPER_WINDOW_S * RATE
