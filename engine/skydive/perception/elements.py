"""Accessibility element tables from the client (`ax.elements`, PROTOCOL.md).

The client reads the target app's accessibility tree into a numbered table
(id, role, name, value, enabled, rect in the frame's pixels) and pushes it
when it changes. The planner gets it next to the screenshot and may act on an
element by id (`press #12`, `type #7 "Jev"`, `focus #3`) instead of guessing
pixels. The client re-reads the element before acting and refuses with
`stale_target` when its role, name or frame changed since the table.

Privacy: tables are accepted from a client that limits capture and input to
one target app (the client reads only that app's process), or, on the whole
screen, from a client that declares `ax.elements.screen`: its tables hold the
frontmost app's elements, name the app, never a never-touch app's (refused
here too) and leave out what another app's window hides. Elements whose
centre is outside the frame are dropped here as well, so nothing the
screenshot does not show reaches a model through the table.
"""

from __future__ import annotations

import asyncio
import time
import unicodedata
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from skydive.control.grammar import element_name, element_role, quote

if TYPE_CHECKING:
    from skydive.perception.ocr import TextCache

MAX_ELEMENTS = 150  # what the prompt may carry; the client sends at most this many
MAX_WIRE_ELEMENTS = 300  # a table longer than this is refused outright
MAX_TEXT = 200
PROMPT_VALUE_CHARS = 60
# How long the first turn of a client that declared `ax.elements` waits for
# its first table (it reads AX a little after the session opens: ~100-200 ms
# measured). Paid once per session at most, and only when no table came yet.
FIRST_TABLE_WAIT_S = 1.0
# How far a re-listed element may sit from where the model saw it (frame px)
# for a line to be sent against the newest table (ElementStore.current_ref).
REBIND_PX = 4
# A whole-screen client that sends the frontmost app's tables, naming it.
SCREEN_TABLES = "ax.elements.screen"
MAX_OWNERS_KEPT = 16  # tables whose app the store remembers (ElementStore.switched)
# help: the AX help text (tooltip); ancestor: the nearest named ancestor of an
# element without a name of its own; dialog: the title and text of the dialog,
# sheet or alert around it. The safety gate reads all three.
TEXT_KEYS = ("title", "label", "placeholder", "id", "value", "help", "ancestor", "dialog")
ACTIONABLE = {
    "AXButton",
    "AXCheckBox",
    "AXRadioButton",
    "AXMenuItem",
    "AXMenuButton",
    "AXPopUpButton",
    "AXLink",
    "AXDisclosureTriangle",
    "AXTab",
    "AXTextField",
    "AXTextArea",
    "AXSearchField",
    "AXComboBox",
    "AXCell",
    "AXRow",
    "AXSlider",
    "AXIncrementor",
    "AXColorWell",
}


# Rows a pixel click may become `press #N` on (`click_target`): one control
# each, where pressing it does what a click on it does. Not rows and cells (a
# click picks a spot inside them), text areas (a click places the caret) or
# combo boxes (a click on the arrow opens them).
SNAP_ROLES = {
    "AXButton",
    "AXCheckBox",
    "AXRadioButton",
    "AXMenuItem",
    "AXMenuButton",
    "AXPopUpButton",
    "AXLink",
    "AXDisclosureTriangle",
    "AXTab",
    "AXTextField",
    "AXSearchField",
}
SNAP_FIELD_ROLES = {"AXTextField", "AXSearchField"}


def _holds(el: dict, x: int, y: int) -> bool:
    return el["x"] <= x < el["x"] + el["w"] and el["y"] <= y < el["y"] + el["h"]


def _inside(inner: dict, outer: dict) -> bool:
    return (
        outer["x"] <= inner["x"]
        and outer["y"] <= inner["y"]
        and inner["x"] + inner["w"] <= outer["x"] + outer["w"]
        and inner["y"] + inner["h"] <= outer["y"] + outer["h"]
    )


def click_target(rows: dict[int, dict], x: int, y: int) -> int | None:
    """The row a left click at x y would press, when that is unambiguous:
    the smallest row under the point with a role in SNAP_ROLES, enabled, and
    every other row under the point either holds it whole (a group, a cell,
    a link around a button) or lies inside it and is not actionable (the
    button's own text or icon). None otherwise: two controls of the same
    size, a row that overlaps it only in part, a disabled one, none."""
    under = [(n, el) for n, el in rows.items() if _holds(el, x, y)]
    snappable = sorted((el["w"] * el["h"], n) for n, el in under if el.get("role") in SNAP_ROLES)
    if not snappable:
        return None
    area, n = snappable[0]
    if len(snappable) > 1 and snappable[1][0] == area:
        return None  # two controls of the same size there: which one is a guess
    el = rows[n]
    if el.get("enabled") is False:
        return None
    for m, other in under:
        if m == n or _inside(el, other):
            continue
        if not _inside(other, el) or other.get("role") in ACTIONABLE:
            return None
    return n


def _clean_text(v: Any) -> str | None:
    """One line of printable text, capped; None when empty or not a string.
    Format characters (zero-width space and joiners, soft hyphen, direction
    marks) are dropped rather than spaced, so "Se\u200bnd" reads as Send for
    the safety gate instead of "Se nd"."""
    if not isinstance(v, str):
        return None
    if v.isascii() and v.isprintable():
        # The common case, without a look at every character: ASCII holds no
        # format characters, and a printable string has nothing to space out.
        return " ".join(v.split())[:MAX_TEXT] or None
    kept = (ch for ch in v if unicodedata.category(ch) != "Cf")
    s = " ".join("".join(ch if ch.isprintable() else " " for ch in kept).split())
    return s[:MAX_TEXT] or None


def _int(v: Any) -> int | None:
    return v if type(v) is int and -(2**31) <= v < 2**31 else None


@dataclass
class ElementTable:
    table: str  # the client's id for this table; element commands carry it back
    frame_seq: int
    width: int  # the frame size the rects are in
    height: int
    elements: dict[int, dict]
    truncated: bool = False
    t: float = field(default_factory=time.monotonic)
    # Words read from the frame when the app exposes few elements (ocr.py),
    # numbered from ocr.TEXT_ID_BASE. Not the client's: never sent to it as ids.
    text: dict[int, dict] = field(default_factory=dict)
    # On the whole screen (no target app): the frontmost app the client read
    # the table from (`ax.elements.screen`). None in a target-app session.
    app: str | None = None
    bundle_id: str | None = None
    pid: int | None = None

    def get(self, n: int) -> dict | None:
        return self.elements.get(n) or self.text.get(n)

    def with_text(self, rows: dict[int, dict]) -> ElementTable:
        """A copy carrying `rows` as its text rows; the store's table is untouched."""
        return replace(self, text=dict(rows))

    def __len__(self) -> int:
        return len(self.elements)

    def fits(self, width: int, height: int) -> bool:
        return (self.width, self.height) == (width, height)

    def lines(self, space: str = "pixels", limit: int = MAX_ELEMENTS, order: list[int] | None = None) -> list[str]:
        """Compact prompt lines: `#2 button "Search" @734,144`.

        The point is the element's centre in the coordinate space the model
        writes (pixels or the 0-1000 grid), so it can match ids to the image.
        `order`: the rows to show, in this order (ranking.rank); default all.
        """
        out = []
        rows = (
            [(n, self.elements[n]) for n in order if n in self.elements]
            if order is not None
            else list(self.elements.items())
        )[:limit] + list(self.text.items())
        for n, el in rows:
            cx, cy = el["x"] + el["w"] // 2, el["y"] + el["h"] // 2
            if space == "norm1000":
                cx, cy = round(cx * 1000 / max(1, self.width)), round(cy * 1000 / max(1, self.height))
            name = element_name(el)
            line = f"#{n} {element_role(el)}"
            if name:
                line += " " + quote(name[:PROMPT_VALUE_CHARS])
            value = el.get("value")
            if value and value != name:
                line += " = " + quote(value[:PROMPT_VALUE_CHARS])
            if el.get("enabled") is False:
                line += " (disabled)"
            out.append(f"{line} @{cx},{cy}")
        return out

    def state_text(self, limit: int = 40) -> str:
        """Names and values for a decision question ("App state ...")."""
        parts = []
        for el in list(self.elements.values())[:limit]:
            name, value = element_name(el), el.get("value")
            if not (name or value):
                continue
            s = f"{element_role(el)} {quote(name[:40])}" if name else element_role(el)
            if value and value != name:
                s += f" = {quote(value[:PROMPT_VALUE_CHARS])}"
            parts.append(s)
        return "; ".join(parts)


def parse_table(data: dict) -> ElementTable:
    """Validate an `ax.elements` payload. Raises ValueError when malformed.

    Keeps elements whose centre lies inside the frame and caps the table at
    MAX_ELEMENTS in the client's order (actionable and enabled first).
    """
    table, seq, frame, els = data.get("table"), data.get("frame_seq"), data.get("frame"), data.get("elements")
    if not (isinstance(table, str) and 0 < len(table) <= 64 and table.isprintable()):
        raise ValueError("invalid element table id")
    frame_seq = _int(seq)
    if frame_seq is None or frame_seq < 0:
        raise ValueError("invalid element table frame_seq")
    if not (isinstance(frame, list) and len(frame) == 2 and all(_int(v) is not None and v > 0 for v in frame)):
        raise ValueError("invalid element table frame size")
    if not isinstance(els, list) or len(els) > MAX_WIRE_ELEMENTS:
        raise ValueError("invalid or oversized element list")
    w, h = frame
    out: dict[int, dict] = {}
    for e in els:
        if not isinstance(e, dict):
            raise ValueError("invalid element")
        n, role = _int(e.get("n")), _clean_text(e.get("role"))
        x, y, ew, eh = (_int(e.get(k)) for k in ("x", "y", "w", "h"))
        if n is None or n < 1 or role is None or x is None or y is None or ew is None or eh is None or n in out:
            raise ValueError("invalid element")
        if ew <= 0 or eh <= 0 or not (0 <= x + ew // 2 < w and 0 <= y + eh // 2 < h):
            continue  # not on the frame: the model cannot see it, so it does not get it
        el: dict[str, Any] = {"role": role[:64], "x": x, "y": y, "w": ew, "h": eh}
        for k in TEXT_KEYS:
            v = _clean_text(e.get(k))
            if v:
                el[k] = v
        if e.get("enabled") is False:
            el["enabled"] = False
        out[n] = el
        if len(out) >= MAX_ELEMENTS:
            break
    capped = len(out) >= MAX_ELEMENTS and len(els) > len(out)
    pid = _int(data.get("pid"))
    if pid is not None and pid < 1:
        raise ValueError("invalid element table pid")
    return ElementTable(
        table,
        frame_seq,
        w,
        h,
        out,
        truncated=data.get("truncated") is True or capped,
        app=_clean_text(data.get("app")),
        bundle_id=_clean_text(data.get("bundle_id")),
        pid=pid,
    )


class ElementStore:
    """The newest table from the client, and a way to wait for one that
    matches a frame (the client reads AX right after it sends the frame)."""

    def __init__(self, *, expected: bool = False) -> None:
        self.latest: ElementTable | None = None
        # The client declared `ax.elements`: before its first table arrives,
        # a turn waits for it (bounded, once) instead of going without.
        self.expected = expected
        self.first_table_timeout = FIRST_TABLE_WAIT_S
        self._first_wait_spent = False
        # table id -> (pid, app) of the tables received lately (whole-screen
        # tables name their app), so a line against an old app's table is caught.
        self._owners: dict[str, tuple[int | None, str | None]] = {}
        self._changed = asyncio.Event()  # frame updates, including unchanged tables
        self._replaced = asyncio.Event()  # Live lookups wait for new contents only
        self.received = 0
        # Words read from the frames these tables go with (perception/ocr.py),
        # for every brain of the session: a read started early is found by
        # the turn (agent/planner.py text_cache).
        self.text_cache: TextCache | None = None

    def put(self, table: ElementTable) -> None:
        self.latest = table
        self._owners[table.table] = (table.pid, table.app)
        while len(self._owners) > MAX_OWNERS_KEPT:
            del self._owners[next(iter(self._owners))]
        self.received += 1
        self._changed.set()
        self._replaced.set()

    def switched(self, table_id: str) -> bool:
        """The table `table_id` (one an element line was written against) came
        from another app than the newest table: on the whole screen another
        app is in front now, and its `#N` must not run (`stale_target`). An
        unknown id counts as switched once the newest table names an app."""
        latest = self.latest
        if latest is None or table_id == latest.table:
            return False
        owner = self._owners.get(table_id)
        if owner is None:
            return latest.pid is not None
        return owner != (latest.pid, latest.app)

    def current_ref(self, table_id: str, n: int, element: dict) -> tuple[str, int]:
        """The newest table's id and number for `element` (row `n` of table
        `table_id`), when that table is older and the newest one, from the
        same app and frame size, lists exactly one element with the same role
        and name within REBIND_PX of where it was; else `(table_id, n)`.
        The client keeps only its last few tables: on a page that keeps
        changing (seen live on amazon.com, a new table four times a second)
        the one a line was written against was gone by the time it was sent,
        and `press #13` failed as stale_target eight times in a row. The
        client still re-reads the element before acting."""
        t = self.latest
        if t is None or t.table == table_id or self.switched(table_id):
            return table_id, n
        role, name = element.get("role"), element_name(element)
        if not role or not name:
            return table_id, n
        x, y, w, h = (element.get(k) for k in ("x", "y", "w", "h"))
        if not all(isinstance(v, int) for v in (x, y, w, h)):
            return table_id, n
        same = [
            (m, e)
            for m, e in t.elements.items()
            if e.get("role") == role
            and element_name(e) == name
            and all(isinstance(e.get(k), int) for k in ("x", "y", "w", "h"))
            and abs(e["x"] - x) <= REBIND_PX
            and abs(e["y"] - y) <= REBIND_PX
            and abs(e["w"] - w) <= REBIND_PX
            and abs(e["h"] - h) <= REBIND_PX
        ]
        return (t.table, same[0][0]) if len(same) == 1 else (table_id, n)

    def receive(self, data: dict) -> None:
        """An `ax.elements` payload: a full table, or `unchanged: true` saying
        the table it names still holds for a newer frame."""
        if data.get("unchanged") is True:
            t, seq, frame = self.latest, _int(data.get("frame_seq")), data.get("frame")
            if t is not None and data.get("table") == t.table and seq is not None and frame == [t.width, t.height]:
                t.frame_seq = max(t.frame_seq, seq)
                self.received += 1
                self._changed.set()
            return
        self.put(parse_table(data))

    def clear(self) -> None:
        self.latest = None

    def for_frame(self, width: int, height: int) -> ElementTable | None:
        t = self.latest
        return t if t is not None and t.fits(width, height) else None

    async def next_table(self, previous: ElementTable | None) -> ElementTable:
        """Wait for new contents. An `unchanged` update only advances frame_seq."""
        while self.latest is None or self.latest is previous:
            self._replaced.clear()
            await self._replaced.wait()
        return self.latest

    async def wait_for(self, seq: int, width: int, height: int, timeout: float = 0.3) -> ElementTable | None:
        """The newest table for this frame size, waiting (bounded) for one
        read at or after frame `seq` when the newest is older.

        Nothing received yet: no wait, unless the client declared it sends
        tables (`expected`); then the first such call waits up to
        first_table_timeout for the first one, and no later call waits again
        if none came."""
        loop = asyncio.get_running_loop()
        first = self.received == 0 and self.expected and not self._first_wait_spent
        end = loop.time() + (max(timeout, self.first_table_timeout) if first else timeout)
        while True:
            t = self.latest
            if t is not None and t.frame_seq >= seq:
                break
            if first and self.received:
                # The first table came, for an older frame: the usual wait from here.
                first, end = False, min(end, loop.time() + timeout)
            left = end - loop.time()
            if left <= 0 or (self.received == 0 and not first):
                break
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), left)
            except TimeoutError:
                break
        if self.received == 0 and self.expected:
            self._first_wait_spent = True
        return self.for_frame(width, height)
