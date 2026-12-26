"""What a push-to-talk recording asks for, before anything is planned.

  heard_speech(pcm, rate)   False for silence: nothing is transcribed (or sent
                            to a cloud speech service) for a recording without
                            a single loud enough moment
  clean_transcript(text)    drops the non-speech tags speech-to-text writes for
                            noise ("[BLANK_AUDIO]", "(coughing)", "[gunshot]", "♪")
  is_stop(text)             True when the whole utterance is a stop word
                            ("stop", "arrête", "توقف" ...): the session stops
                            the running task instead of starting a new one

  yes_or_no(text)           True or False when the whole utterance is a short
                            yes or no ("yes", "send it", "no", "cancel"), else
                            None: a spoken answer to an open confirmation (T9.5)

Stop words are whole utterances only, so "stop the timer" stays a task.
"""

from __future__ import annotations

import re
import unicodedata

from skydive.voice.vad import rms_dbfs

# Quieter than this in every 30 ms window: digital or near silence. Far below
# speech from any microphone (about -40 to -15 dBFS), so a quiet speaker
# still gets through; a noisy room does too and is left to the transcript check.
SILENCE_DBFS = -55.0
_WINDOW_S = 0.03


def heard_speech(pcm: bytes, rate: int) -> bool:
    step = max(2, int(rate * _WINDOW_S) * 2)
    return any(rms_dbfs(pcm[i : i + step]) > SILENCE_DBFS for i in range(0, len(pcm), step))


# [BLANK_AUDIO], [ Silence ], (coughs), (music), *laughs*, ♪ ... ♪
_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[♪♫]+")


def clean_transcript(text: str) -> str:
    """The spoken words only; "" when the transcript holds nothing but noise tags."""
    words = _TAGS.sub(" ", text or "")
    if not any(unicodedata.category(ch)[0] in "LN" for ch in words):
        return ""
    return " ".join(words.split())


def _norm(text: str) -> str:
    """Lower case, no punctuation except ' and -, no combining marks (Arabic
    short vowels, decomposed accents), single spaces."""
    s = unicodedata.normalize("NFD", text.replace("’", "'").lower())
    s = "".join(
        " " if unicodedata.category(ch)[0] == "P" and ch not in "'-" else ch
        for ch in s
        if unicodedata.category(ch) != "Mn"
    )
    return " ".join(s.split()).strip(" '-")


_STOP_WORDS = {
    # English
    "stop",
    "stop it",
    "stop now",
    "stop that",
    "stop stop",
    "cancel",
    "cancel that",
    "cancel it",
    "abort",
    "halt",
    "never mind",
    "nevermind",
    "freeze",
    # French
    "arrête",
    "arrete",
    "arrêtez",
    "arretez",
    "arrête-toi",
    "arrête toi",
    "arrête ça",
    "stoppe",
    "annule",
    "annuler",
    # Spanish, Portuguese
    "para",
    "pare",
    "detente",
    "alto",
    "cancela",
    "basta",
    "parar",
    # German
    "stopp",
    "abbrechen",
    "aufhören",
    "hör auf",
    # Arabic (with and without the article and hamza forms)
    "توقف",
    "وقف",
    "قف",
    "أوقف",
    "اوقف",
    "كفى",
    "إلغاء",
    "الغاء",
    "ألغ",
    "الغ",
    # Hindi, Chinese, Japanese, Korean, Russian
    "रुको",
    "बंद करो",
    "रुक जाओ",
    "停",
    "停止",
    "停下",
    "别动",
    "取消",
    "止めて",
    "やめて",
    "ストップ",
    "止まれ",
    "멈춰",
    "그만",
    "정지",
    "стоп",
    "остановись",
    "хватит",
    "отмена",
}
_STOP_WORDS = {_norm(w) for w in _STOP_WORDS}
_POLITE = r"hey|ok|okay|please|skydive|s'il te plait|por favor|bitte|من فضلك"
_LEAD = re.compile(rf"^(?:(?:{_POLITE})\s+)+")
_TRAIL = re.compile(rf"(?:\s+(?:{_POLITE}))+$")


def is_stop(text: str) -> bool:
    s = _norm(clean_transcript(text))
    s = _TRAIL.sub("", _LEAD.sub("", s)).strip()
    if s in _STOP_WORDS:
        return True
    # "stop, stop" / "arrête arrête"
    parts = s.split()
    return len(parts) in (2, 3) and len(set(parts)) == 1 and parts[0] in _STOP_WORDS


# Spoken answers to a confirmation (T9.5): whole utterances only, English
# and Spanish. Anything else, or both at once, is no answer.
_YES = {
    "yes",
    "yeah",
    "yep",
    "yup",
    "sure",
    "ok",
    "okay",
    "confirm",
    "confirmed",
    "approve",
    "approved",
    "do it",
    "go ahead",
    "go",
    "send it",
    "send",
    "yes send it",
    "yes do it",
    "yes please",
    "correct",
    "right",
    "si",
    "sí",
    "vale",
    "claro",
    "hazlo",
    "adelante",
    "envialo",
    "envíalo",
    "confirmo",
}
_NO = {
    "no",
    "nope",
    "nah",
    "cancel",
    "cancel it",
    "no cancel",
    "no cancel it",
    "don't",
    "dont",
    "do not",
    "don't do it",
    "no thanks",
    "no thank you",
    "never",
    "deny",
    "not that",
    "wait",
    "cancela",
    "cancelar",
    "no lo hagas",
    "espera",
    # Holding it back is a no: nothing runs until the person says otherwise.
    "no wait",
    "wait no",
    "hold on",
    "hang on",
    "not yet",
    "wait a second",
    "wait a moment",
}
_YES = {_norm(w) for w in _YES}
_NO = {_norm(w) for w in _NO}


# A hesitation before an answer does not change it: "actually, wait", "um, yes".
_HESITATION = re.compile(r"^(?:(?:actually|um+|uh+|hmm+|oh|well)\s+)+")


def yes_or_no(text: str) -> bool | None:
    """True for a spoken yes, False for a no, None for anything else."""
    s = _norm(clean_transcript(text))
    if s in _YES:
        return True
    if s in _NO:
        return False
    s = _HESITATION.sub("", _TRAIL.sub("", _LEAD.sub("", s)).strip()).strip()
    if len(s.split()) > 4:
        return None
    return True if s in _YES else False if s in _NO else None
