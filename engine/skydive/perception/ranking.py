"""Rank and trim an element table by the request (T7.1, #127).

A big app (a mail client, an IDE, a browser) sends a long table, and the row
the task needs gets lost in the middle of it. Over the row budget, the prompt
carries the rows that best match the task text and the last note, by word and
near-word overlap with each row's names and value; the focused element, rows
in a dialog, rows the task quotes and rows acted on recently are always kept.

Under the budget nothing changes: same rows, same order. Trimming only hides
rows from the prompt. Numbers (`#N`) are never changed, and the parser and the
safety gate keep the whole table, so a line naming a hidden row still parses
and is still checked against that row.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from skydive.control.grammar import element_dialog, element_name, element_names, element_role

DEFAULT_BUDGET = 80
# Words that say nothing about which control to use, in the languages the
# risk-word lists cover. Short on purpose: a missed stop word only adds a
# little noise to a score.
STOP_WORDS = frozenset(
    "a an and at by for from in into it its of on or the this that to with my me please then "
    "le la les un une des du de et en au aux sur pour dans ce cette mon ma mes "
    "el los las una unos y en con para por mi este esta "
    "der die das ein eine und im in mit auf für zu dem den des mein meine "
    "il lo gli una e di da con per su mio mia questo questa "
    "o os as um uma e de do da em com para por meu minha este esta".split()
)
_WORD = re.compile(r"\w+", re.UNICODE)
_QUOTED = re.compile(r"[\"“”«»„]([^\"“”«»„]{1,80})[\"“”«»„]")


def fold(s: str) -> str:
    """Case-folded, accents dropped: "Archivér" reads as "archiver"."""
    s = unicodedata.normalize("NFKD", s.casefold())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def words(s: str) -> set[str]:
    return {w for w in _WORD.findall(fold(s)) if (len(w) > 1 or w.isdigit()) and w not in STOP_WORDS}


def _near(a: str, b: str) -> bool:
    """One word close to another: a shared prefix of four letters or more
    ("archive" and "archived"), or nearly the same spelling ("Arhive")."""
    if min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)):
        return True
    return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.8


@dataclass(frozen=True)
class Request:
    """What the rows are scored against."""

    words: frozenset[str]
    phrases: tuple[str, ...]  # quoted text in the task, folded

    @classmethod
    def of(cls, *texts: str) -> Request:
        ws: set[str] = set()
        phrases: list[str] = []
        for t in texts:
            if not t:
                continue
            ws |= words(t)
            phrases += [fold(p).strip() for p in _QUOTED.findall(t) if p.strip()]
        return cls(frozenset(ws), tuple(phrases))


def row_text(el: dict) -> str:
    names = element_names(el)
    value = el.get("value") or ""
    return " ".join([*names, value] if value and value not in names else names)


def score(el: dict, req: Request) -> float:
    """3 per task word the row's names or value carry, 1.5 per near word,
    plus 2 for the role word itself ("field", "button"); 0 with no overlap.
    A disabled row scores half."""
    have = words(row_text(el))
    s = 0.0
    for w in req.words:
        if w in have:
            s += 3
        elif any(_near(w, h) for h in have):
            s += 1.5
    if element_role(el) in req.words:
        s += 2
    if el.get("enabled") is False:
        s /= 2
    return s


def named_in_task(el: dict, req: Request) -> bool:
    """The task quotes this row's name or value ("click 'Archive'")."""
    if not req.phrases:
        return False
    text = fold(row_text(el))
    return any(p and p in text for p in req.phrases)


def same_element(el: dict, key: tuple[str, str]) -> bool:
    return (str(el.get("role") or ""), element_name(el)) == key


def element_key(el: dict) -> tuple[str, str]:
    """(role, name): how a row is recognised in a newer table, whose numbers
    may differ."""
    return str(el.get("role") or ""), element_name(el)


@dataclass
class Ranked:
    shown: list[int]  # row numbers in prompt order
    dropped: int


def rank(
    elements: dict[int, dict],
    req: Request,
    *,
    budget: int = DEFAULT_BUDGET,
    focus: dict | None = None,
    recent: Iterable[tuple[str, str]] = (),
) -> Ranked:
    """The rows the prompt carries. At or under the budget: every row in the
    client's order. Over it: rows that must stay (the focused element, rows
    in a dialog, rows the task quotes, rows acted on recently), then the best
    scores, at most `budget` in all (the must-stay rows win the budget when
    there are more of them), sorted by score with reading order (top to
    bottom, then left to right) breaking ties."""
    ids = list(elements)
    if budget <= 0 or len(ids) <= budget:
        return Ranked(ids, 0)
    recent = list(recent)
    focus_key = (str(focus.get("role") or ""), element_name(focus)) if focus else None
    order = {n: i for i, n in enumerate(ids)}

    def must(n: int) -> bool:
        el = elements[n]
        return bool(
            (focus_key and same_element(el, focus_key))
            or element_dialog(el)
            or named_in_task(el, req)
            or any(same_element(el, k) for k in recent)
        )

    scores = {n: score(elements[n], req) for n in ids}

    def reading(n: int) -> tuple[float, int, int, int]:
        el = elements[n]
        return (-scores[n], el["y"] // 8, el["x"], order[n])

    kept = sorted((n for n in ids if must(n)), key=reading)[:budget]
    rest = sorted((n for n in ids if n not in set(kept)), key=reading)
    shown = sorted(kept + rest[: budget - len(kept)], key=reading)
    return Ranked(shown, len(ids) - len(shown))


def rank_texts(task: str, notes: Sequence[str] = ()) -> Request:
    """The request text: the task and the newest note (what the planner said
    it was doing last)."""
    return Request.of(task, notes[-1] if notes else "")
