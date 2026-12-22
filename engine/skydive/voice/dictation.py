"""Dictation: what a dictation press types (M9, T9.6; upstream #147).

A dictation press is transcribed and typed into the focused field as one
`type` line through the safety gate; it never reaches the planner. Before
typing, the transcript is tidied:

- spoken punctuation becomes the mark ("comma" -> ",", "new line" -> a
  line break, which the gate asks about before typing, since Return can
  send);
- fillers ("um", "uh") are dropped;
- sentences start with a capital, and no space is left before a mark.

English always; Spanish too when the speech language is Spanish. A spoken
mark is a mark wherever it stands, as whole words only; "say comma" types
the word itself.
"""

from __future__ import annotations

import re

MAX_DICTATION_CHARS = 2000  # one press; longer text is refused, not cut

_MARKS_EN = [
    ("new paragraph", "\n\n"),
    ("new line", "\n"),
    ("question mark", "?"),
    ("exclamation mark", "!"),
    ("exclamation point", "!"),
    ("full stop", "."),
    ("period", "."),
    ("comma", ","),
    ("semicolon", ";"),
    ("colon", ":"),
    ("open quote", '"'),
    ("close quote", '"'),
]
_MARKS_ES = [
    ("nuevo párrafo", "\n\n"),
    ("nueva línea", "\n"),
    ("punto y coma", ";"),
    ("dos puntos", ":"),
    ("punto", "."),
    ("coma", ","),
]
_FILLERS = r"um+|uh+|uhm+|erm+|er|hmm+|mm+"
_SAY = re.compile(r"\bsay\s+(\w+)", re.IGNORECASE)  # "say comma": the word itself


def _marks(language: str) -> list[tuple[str, str]]:
    marks = list(_MARKS_EN)
    if (language or "").lower().startswith("es"):
        marks = _MARKS_ES + marks
    return sorted(marks, key=lambda m: -len(m[0]))


def tidy(text: str, language: str = "") -> str:
    """The transcript as dictated text."""
    if not text:
        return ""
    kept: dict[str, str] = {}

    def keep(m: re.Match[str]) -> str:
        key = f"\x00{len(kept)}\x00"
        kept[key] = m.group(1)
        return key

    s = _SAY.sub(keep, text)
    s = re.sub(rf"(?<![\w'])(?:{_FILLERS})(?![\w'])[,.]?", "", s, flags=re.IGNORECASE)
    for spoken, mark in _marks(language):
        s = re.sub(rf"(?<!\w)[,.]?\s*{re.escape(spoken)}(?!\w)[,.]?", mark, s, flags=re.IGNORECASE)
    s = re.sub(r"[ \t]+([,.;:?!])", r"\1", s)  # no space before a mark
    s = re.sub(r"([,.;:?!])(?=[^\s\d,.;:?!\"\n])", r"\1 ", s)  # one space after it
    s = re.sub(r"[ \t]*\n[ \t]*", "\n", s)
    s = re.sub(r"[ \t]{2,}", " ", s).strip(" \t")
    for key, word in kept.items():
        s = s.replace(key, word)
    # A capital at the start, after a sentence end and after a line break.
    s = re.sub(r"(^|[.?!]\s+|\n)([^\W\d_])", lambda m: m.group(1) + m.group(2).upper(), s)
    return s
