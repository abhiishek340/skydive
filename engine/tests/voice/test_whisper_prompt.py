"""On-device Whisper reads a short prompt before each utterance: SkyDive's
name, the user's custom words, and (for English speech) a few UI words. Live,
without it, push to talk heard "Hey SkyDive" as "Hayes Guide Live", "text
area" as "Take Stereo" and "star one" as "*1"."""

import pytest

from skydive.voice import local_speech as ls


def test_english_speech_gets_the_name_the_ui_words_and_the_custom_words():
    text = ls.whisper_prompt(["Kubernetes", "Jev"], english=True)
    assert text.startswith("Hey SkyDive.") and "Text area" in text and "radio button" in text
    assert text.endswith("Kubernetes, Jev.")


def test_other_languages_get_no_english_ui_words():
    text = ls.whisper_prompt(["Jev"], english=False)
    assert text == "Hey SkyDive. Jev."
    assert ls.whisper_prompt([], english=False) == "Hey SkyDive."


VOCAB = {"<|startofprev|>": 1, "ĠHey": 2, "ĠSky": 3, "Dive": 4, ".": 5, "Ġ": 6, "S": 7, "k": 8, "y": 9}


def test_prompt_tokens_take_the_longest_match_after_startofprev():
    assert ls.prompt_tokens(VOCAB, "Hey SkyDive.") == [1, 2, 3, 4, 5]


def test_no_prompt_without_a_whisper_vocabulary_or_text():
    assert ls.prompt_tokens({"Ġa": 1}, "a") == []
    assert ls.prompt_tokens(VOCAB, "") == []


def test_a_long_prompt_is_capped():
    vocab = {"<|startofprev|>": 1, "Ġa": 2}
    assert len(ls.prompt_tokens(vocab, " ".join(["a"] * 500))) == ls.PROMPT_MAX_TOKENS + 1


def test_the_byte_table_is_whispers():
    try:
        from onnx_asr.models.whisper import bytes_to_unicode
    except Exception:  # the local-stt extra is not installed (CI), or half there
        pytest.skip("onnx-asr is not installed")
    assert ls._byte_table() == bytes_to_unicode()


def numpy():
    # Only the decoder tests need numpy (the local-stt extra); CI's Python
    # jobs run without it, and the prompt tests above still run there.
    return pytest.importorskip("numpy")


class Inner:
    """onnx-asr's Whisper decoder, faked: it records what it was given and
    appends one token, as decoding a word would."""

    def __init__(self):
        self._tokens = {**VOCAB, "<|en|>": 50, "<|es|>": 51}
        self.calls = []

    def _decoding(self, features, tokens, max_length=448):
        np = numpy()
        self.calls.append((tokens.tolist(), max_length))
        return np.hstack((tokens, np.full((tokens.shape[0], 1), 99, dtype=tokens.dtype)))


def model(words=()):
    m = object.__new__(ls.Model)
    m.np, m.budget, m.words = numpy(), 0, tuple(words)
    m.asr = type("A", (), {})()
    m.asr.asr = Inner()
    m._cap_decoding()
    return m


def test_the_transcription_pass_reads_the_prompt_and_never_returns_it(monkeypatch):
    np = numpy()
    monkeypatch.setattr(ls, "PROMPT_ENGLISH", "")  # keep the fake vocabulary small
    m = model()
    start = np.array([[100, 50, 101, 102]])  # start, English, transcribe, no timestamps
    out = m.asr.asr._decoding(None, start)
    sent, _ = m.asr.asr.calls[-1]
    assert sent[0][:5] == [1, 2, 3, 4, 5]  # <|startofprev|> Hey SkyDive.
    assert sent[0][5:] == [100, 50, 101, 102]
    assert out.tolist() == [[100, 50, 101, 102, 99]]  # the transcript has no prompt in it


def test_the_language_pass_reads_no_prompt():
    np = numpy()
    m = model()
    m.asr.asr._decoding(None, np.array([[100]]), 3)
    assert m.asr.asr.calls[-1] == ([[100]], 3)


def test_ui_words_only_with_english(monkeypatch):
    np = numpy()
    monkeypatch.setattr(ls, "PROMPT_ENGLISH", "Sky.")  # spelled with the fake vocabulary
    m = model()
    m.asr.asr._decoding(None, np.array([[100, 50, 101, 102]]))
    english = m.asr.asr.calls[-1][0][0]
    m.asr.asr._decoding(None, np.array([[100, 51, 101, 102]]))
    spanish = m.asr.asr.calls[-1][0][0]
    assert len(english) > len(spanish)


def test_the_token_budget_counts_from_after_the_prompt(monkeypatch):
    np = numpy()
    monkeypatch.setattr(ls, "PROMPT_ENGLISH", "")
    m = model()
    m.budget = 10
    m.asr.asr._decoding(None, np.array([[100, 50, 101, 102]]))
    sent, max_length = m.asr.asr.calls[-1]
    assert max_length == len(sent[0]) + 10
