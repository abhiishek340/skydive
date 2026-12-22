"""Undo of the last typed or changed step (M8, T8.5; upstream #133).

The session keeps a short journal of the acting lines that ran, with the
app each went to. "Undo that" then presses the platform's undo shortcut in
that app, through the safety gate like any line, but only when the newest
entry is an edit SkyDive made: typed text, a deleted character, a paste or
a cut. After a send, delete, payment or credential entry, or a step with no
trustworthy undo (a click, a scroll, opening an app), it says what it cannot
undo and does nothing. It never claims to undo a send.

Each undo that ran takes one entry back (plan, then commit once the undo
key press ran: a refused or denied undo keeps it), so a second "undo" goes one edit further,
and stops at the first step it cannot undo; once the edits are used up it
says so. Before SkyDive has acted in the session, "undo" is the plain
shortcut, as before: the user's own last edit.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field

from skydive.control.grammar import Command
from skydive.policy.categories import Category
from skydive.system.platforms import resolve_platform
from skydive.system.telemetry import scrub

JOURNAL_SIZE = 8

# Why an irreversible step cannot be undone, by policy category.
_GONE = {
    Category.SEND: "sent something, which cannot be taken back",
    Category.DELETE: "deleted something, which an undo shortcut may not bring back",
    Category.PAY: "made a payment",
    Category.CREDENTIALS: "entered credentials",
}
_EDIT_KEYS = {("backspace",), ("delete",), ("forwarddelete",)}
_EDIT_CHORDS = {"v", "x"}  # paste and cut with the platform's modifier


@dataclass(frozen=True)
class Entry:
    kind: str  # edit | gone | other
    line: str  # the line as written, typed text and tool arguments masked
    app: str | None  # the app it went to (untrusted), when known
    why: str = ""  # gone or other: what it did, in words


@dataclass(frozen=True)
class UndoPlan:
    """What "undo" should do: press `keys` in `app`, or refuse with `message`."""

    keys: tuple[str, ...] = ()
    app: str | None = None
    message: str = ""
    entry: Entry | None = field(default=None, compare=False)  # the edit it undoes; commit() takes it off

    @property
    def refused(self) -> bool:
        return not self.keys


def undo_keys(platform: str | None) -> tuple[str, ...]:
    return ("cmd", "z") if resolve_platform(platform) == "macos" else ("control", "z")


def _is_edit(cmd: Command) -> bool:
    if cmd.verb in ("type", "el_type"):
        return True
    if cmd.verb == "press":
        keys = tuple(cmd.args.get("keys", ()))
        if keys in _EDIT_KEYS:
            return True
        mods, last = set(keys[:-1]), keys[-1] if keys else ""
        return last in _EDIT_CHORDS and mods in ({"cmd"}, {"control"})
    return False


def _verb_words(cmd: Command) -> str:
    return {
        "click": "a click",
        "double": "a double click",
        "el_press": "a press",
        "el_focus": "moving the focus",
        "drag": "a drag",
        "scroll": "a scroll",
        "open": "opening an app or link",
        "copy": "copying",
        "press": "a key press",
        "hold": "holding a key",
    }.get(cmd.verb, cmd.verb)


class UndoJournal:
    """The newest acting lines of one session, oldest first."""

    def __init__(self, size: int = JOURNAL_SIZE):
        self.entries: deque[Entry] = deque(maxlen=size)
        self.acted = False  # SkyDive ran an acting line in this session

    def record(self, cmd: Command, categories: Iterable[str], app: str | None) -> None:
        """A line that ran (allowed, posted, no error)."""
        self.acted = True
        line = str(scrub(cmd.as_written))[:120]
        cats = set(categories)
        gone = next((why for cat, why in _GONE.items() if cat in cats), None)
        if gone:
            self.entries.append(Entry("gone", line, app, gone))
        elif _is_edit(cmd):
            self.entries.append(Entry("edit", line, app))
        else:
            self.entries.append(Entry("other", line, app, _verb_words(cmd)))

    def plan(self, platform: str | None) -> UndoPlan | None:
        """What "undo" should do now; None before SkyDive acted in the session
        (the plain shortcut, for the user's own edit). It changes nothing:
        commit() takes the edit off once its undo ran, so the next undo goes
        one further back, and an undo that was refused or never ran keeps it."""
        if not self.entries:
            if not self.acted:
                return None
            return UndoPlan(message="There is nothing more I typed that I can undo. Nothing was changed.")
        newest = self.entries[-1]
        if newest.kind == "gone":
            return UndoPlan(message=f"I can't undo that: the last thing I did {newest.why}. Nothing was changed.")
        if newest.kind == "other":
            return UndoPlan(
                message=f"I can't undo that: the last thing I did was {newest.why}, which has no undo I can rely "
                "on. Nothing was changed."
            )
        return UndoPlan(keys=undo_keys(platform), app=newest.app, entry=newest)

    def commit(self, plan: UndoPlan) -> None:
        """The undo `plan` described ran: take its edit off the journal."""
        if plan.entry is None:
            return
        for i in range(len(self.entries) - 1, -1, -1):
            if self.entries[i] is plan.entry:
                del self.entries[i]
                return

    def clear(self) -> None:
        self.entries.clear()
        self.acted = False
