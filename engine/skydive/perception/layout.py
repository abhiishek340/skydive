"""All displays in one frame (T7.5, #126).

A client may send every display in one frame, as the displays are arranged,
with each display's rectangle in the frame (`media.frame.meta.displays`).
Coordinates stay frame pixels: the client maps them to global points as for
any frame. The brain names the displays in the prompt and checks staleness
per display: a change only on displays none of this turn's lines aim at
does not make the plan stale.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

MAX_DISPLAYS = 16


def checked_displays(value: Any, width: int | None, height: int | None) -> list[dict]:
    """`displays` from frame metadata, validated. Raises ValueError when
    malformed: 1 to 16 entries, unique ids, rects of positive size inside the
    frame (when its size is known)."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_DISPLAYS:
        raise ValueError("invalid displays")
    out: list[dict] = []
    seen: set[int] = set()
    for d in value:
        if not isinstance(d, dict) or set(d) - {"id", "rect", "pointer"}:
            raise ValueError("invalid display entry")
        did, rect, pointer = d.get("id"), d.get("rect"), d.get("pointer", False)
        if type(did) is not int or not 0 <= did <= 0xFFFFFFFF or did in seen or not isinstance(pointer, bool):
            raise ValueError("invalid display entry")
        if not (isinstance(rect, list) and len(rect) == 4 and all(type(v) is int and v >= 0 for v in rect)):
            raise ValueError("invalid display rect")
        x, y, w, h = rect
        if w <= 0 or h <= 0 or (width and x + w > width) or (height and y + h > height):
            raise ValueError("display rect outside the frame")
        seen.add(did)
        out.append({"id": did, "rect": [x, y, w, h], "pointer": pointer})
    return out


def _inside(rect: list[int], x: float, y: float) -> bool:
    return rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]


def display_at(displays: Iterable[dict], x: float, y: float) -> int | None:
    return next((d["id"] for d in displays if _inside(d["rect"], x, y)), None)


def touched(displays: Iterable[dict], rect: list[int]) -> set[int]:
    """Displays a changed rect [x, y, w, h] overlaps."""
    x, y, w, h = rect
    return {
        d["id"]
        for d in displays
        if d["rect"][0] < x + w
        and x < d["rect"][0] + d["rect"][2]
        and d["rect"][1] < y + h
        and y < d["rect"][1] + d["rect"][3]
    }


def displays_line(displays: list[dict], *, grid: bool, width: int, height: int) -> str:
    """The prompt's description of an all-displays frame, in the model's
    coordinate space."""

    def pt(x: int, y: int) -> str:
        if grid:
            x, y = round(x * 1000 / max(1, width)), round(y * 1000 / max(1, height))
        return f"{x},{y}"

    parts = []
    for i, d in enumerate(displays, 1):
        x, y, w, h = d["rect"]
        where = f"display {i} from {pt(x, y)} to {pt(x + w - 1, y + h - 1)}"
        parts.append(where + (" (the pointer is here)" if d.get("pointer") else ""))
    return (
        f"This screenshot shows all {len(displays)} displays side by side, as they are arranged "
        f"(black areas are on no display): " + "; ".join(parts) + ". Coordinates are in the whole screenshot."
    )


def elsewhere(displays: Any, rect: Any, points: Iterable[tuple[float, float]]) -> bool:
    """True when a frame's change is only on displays none of `points` (this
    turn's lines) is on: not a reason to stop the plan. False whenever it
    cannot tell: one display, no change rect, no points yet."""
    if not (isinstance(displays, list) and len(displays) >= 2 and isinstance(rect, list) and len(rect) == 4):
        return False
    points = list(points)
    if not points:
        return False
    aimed = {display_at(displays, x, y) for x, y in points}
    hit = touched(displays, rect)
    return bool(hit) and not (hit & aimed)


MAX_SECURE_RECTS = 32


def checked_secure_rects(value: Any, width: int | None, height: int | None) -> list[tuple[int, int, int, int]]:
    """`secure_rects` from frame metadata: the client's password-field
    rectangles, [x, y, w, h] in frame pixels. Untrusted client data, so
    junk is ignored rather than refused: entries that are not four integers
    or have no area are dropped, the rest are clipped to the frame (when
    its size is known), and at most MAX_SECURE_RECTS entries are read.
    Returns (x0, y0, x1, y1) boxes, right and bottom edges exclusive."""
    if not isinstance(value, list):
        return []
    out: list[tuple[int, int, int, int]] = []
    for r in value[:MAX_SECURE_RECTS]:
        if not (isinstance(r, list) and len(r) == 4 and all(type(v) is int for v in r)):
            continue
        x, y, w, h = r
        if w <= 0 or h <= 0:
            continue
        x0, y0, x1, y1 = max(0, x), max(0, y), x + w, y + h
        if width:
            x1 = min(x1, width)
        if height:
            y1 = min(y1, height)
        if x1 > x0 and y1 > y0:
            out.append((x0, y0, x1, y1))
    return out
