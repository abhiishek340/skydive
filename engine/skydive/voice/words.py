"""Custom words for speech-to-text (M9, T9.4; upstream #146).

Names, products and jargon the recognizer mishears ("Kubernetes" split in
two, a colleague's name). The user lists them in `custom_words`:

- Backends that take a prompt get them as one: the `prompt` field of
  OpenAI-compatible transcription (OpenAI, Groq, local Whisper servers),
  and a line of Gemini's instructions. Others (DeepSeek, the on-device
  models) ignore them.
- Every transcript is then corrected: a word, or a run of words, within a
  small edit distance of a custom word, with the same first letter, is
  replaced by the custom spelling. Short words need an exact match (apart
  from case): "Jeff" is never turned into "Jev".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

MAX_WORDS = 100
MAX_WORD_CHARS = 40
MIN_FUZZY_CHARS = 5  # shorter custom words are only fixed for case and spacing

_TOKEN = re.compile(r"[^\W_][\w'’-]*", re.UNICODE)


def checked_words(value: object) -> list[str]:
    """The config's `custom_words`: strings, stripped, de-duplicated (case
    ignored), at most MAX_WORDS of at most MAX_WORD_CHARS printable
    characters. Raises ValueError otherwise."""
    if not isinstance(value, list) or not all(isinstance(w, str) for w in value):
        raise ValueError("custom_words must be a list of strings")
    out: list[str] = []
    seen: set[str] = set()
    for raw in value:
        word = " ".join(raw.split())
        if not word:
            continue
        if len(word) > MAX_WORD_CHARS or not word.isprintable():
            raise ValueError(f"custom word {word[:20]!r} must be 1 to {MAX_WORD_CHARS} printable characters")
        if word.casefold() not in seen:
            seen.add(word.casefold())
            out.append(word)
    if len(out) > MAX_WORDS:
        raise ValueError(f"custom_words holds at most {MAX_WORDS} words")
    return out


def prompt_text(words: Sequence[str]) -> str:
    """The words as a transcription prompt (OpenAI-compatible `prompt`)."""
    return ", ".join(words)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c) and not c.isspace() and c not in "-'’")


def _distance(a: str, b: str, limit: int) -> int:
    """Levenshtein distance, stopping early once it passes `limit`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def _close(heard: str, word: str) -> bool:
    h, w = _fold(heard), _fold(word)
    if not h or not w:
        return False
    if h == w:
        return True
    if len(w) < MIN_FUZZY_CHARS or h[0] != w[0]:
        return False
    return _distance(h, w, 2) <= (1 if len(w) < 10 else 2)


def correct(text: str, words: Sequence[str]) -> str:
    """`text` with near mishearings of `words` replaced by their spelling.
    Runs of up to as many words as the custom word has (plus one, for a
    word heard split in two) are tried, longest first."""
    if not text or not words:
        return text
    tokens = list(_TOKEN.finditer(text))
    out: list[str] = []
    pos = 0
    i = 0
    while i < len(tokens):
        replaced = False
        for word in sorted(words, key=lambda w: -len(w)):
            span = len(word.split()) + 1
            for n in range(min(span, len(tokens) - i), 0, -1):
                start, end = tokens[i].start(), tokens[i + n - 1].end()
                heard = text[start:end]
                if not re.fullmatch(r"[\w'’\- ]+", heard):
                    continue  # never across punctuation
                if _close(heard, word):
                    out.append(text[pos:start] + word)
                    pos, i, replaced = end, i + n, True
                    break
            if replaced:
                break
        if not replaced:
            i += 1
    out.append(text[pos:])
    return "".join(out)
