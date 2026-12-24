"""Whether a pixel line planned on one frame may go out with a newer one.

The macOS client refuses a pointer line whose frame is older than 1.5 s when
any later frame changed near its point (`FrameHistory.isStale`: a 48 px box
around it). A page that never stops moving (a carousel, an ad, a video) then
refuses every click that waited for a confirmation, however still the target
is, and the model plans the same click again until the task runs out of
turns. The brain holds both frames: when the box around the point looks the
same in the newest frame, on the same layout, the line can be sent with the
newest frame instead (Dispatcher._rebase). Only action lines with a screen
point are rebased; element lines (`#N`) are re-read by the client itself.
"""

from __future__ import annotations

from collections.abc import Iterable
from io import BytesIO

from PIL import Image, ImageChops

from skydive.control.grammar import Command
from skydive.system.types import Frame

# Pixel lines that act at a point of the screenshot.
REBASE_VERBS = frozenset({"click", "double", "drag", "scroll", "move"})
# A frame older than this may be refused by the client (its staleMs).
REBASE_AFTER_S = 1.5
# The client's radius around the point (48 px), as a box in frame pixels.
BOX_PX = 96
# The box counts as unchanged when its gray levels differ by at most this on
# average, and at most this share of its pixels (18 of a whole box) differs
# by more than CHANGED_LEVEL. JPEG noise passes (re-encoding the same page
# moves no pixel that far); a dropdown, a changed word, a ticked checkbox,
# the pointer and even a blinking caret do not: when unsure, the line is not
# sent and the planner looks again.
MAX_MEAN_DIFF = 3.0
MAX_CHANGED_SHARE = 0.002
CHANGED_LEVEL = 32
# Frame metadata that says where the frame's pixels are on the screen.
LAYOUT_KEYS = ("display", "scale", "region", "displays", "windows")


def line_points(cmd: Command) -> list[tuple[int, int]]:
    """The screen points a pixel line acts at, in frame pixels: both ends of
    a drag, else its X Y. Empty for any other line."""
    a = cmd.args
    if cmd.verb not in REBASE_VERBS:
        return []
    if cmd.verb == "drag":
        return [(int(a["x1"]), int(a["y1"])), (int(a["x2"]), int(a["y2"]))]
    if "x" not in a or "y" not in a:
        return []
    return [(int(a["x"]), int(a["y"]))]


def same_layout(old: Frame, new: Frame) -> bool:
    """Both frames map their pixels to the same place on the screen: the same
    size, display, scale, region, display layout and shared windows."""
    if (old.width, old.height) != (new.width, new.height):
        return False
    return all(old.meta.get(k) == new.meta.get(k) for k in LAYOUT_KEYS)


def changed_near(frame: Frame, points: Iterable[tuple[int, int]], radius: int = BOX_PX // 2) -> bool:
    """The client's own rule for a later frame: its changed rectangle touches
    the box around a point. A frame that does not say what changed counts as
    changed; an empty rectangle (a heartbeat) does not."""
    rect = frame.meta.get("changed_rect")
    if not isinstance(rect, list):
        return True
    if not rect:
        return False
    if len(rect) != 4 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rect):
        return True
    x0, y0, w, h = rect
    return any(
        x + radius >= x0 and x - radius <= x0 + w and y + radius >= y0 and y - radius <= y0 + h for x, y in points
    )


def _box(x: int, y: int, width: int, height: int) -> tuple[int, int, int, int] | None:
    if not (0 <= x < width and 0 <= y < height):
        return None
    half = BOX_PX // 2
    return (max(0, x - half), max(0, y - half), min(width, x + half), min(height, y + half))


def region_unchanged(old: Frame, new: Frame, points: Iterable[tuple[int, int]]) -> bool:
    """The boxes around `points` look the same in both frames, on the same
    layout. Anything that cannot be compared (another size or layout, a point
    off the frame, a picture that does not decode) counts as changed."""
    points = list(points)
    if not points or not same_layout(old, new):
        return False
    if old.jpeg == new.jpeg:
        return True
    try:
        with Image.open(BytesIO(old.jpeg)) as a, Image.open(BytesIO(new.jpeg)) as b:
            if a.size != b.size:
                return False
            for x, y in points:
                box = _box(x, y, a.width, a.height)
                if box is None:
                    return False
                hist = ImageChops.difference(a.crop(box).convert("L"), b.crop(box).convert("L")).histogram()
                n = sum(hist)
                if not n:
                    return False
                mean = sum(level * count for level, count in enumerate(hist)) / n
                if mean > MAX_MEAN_DIFF or sum(hist[CHANGED_LEVEL + 1 :]) > MAX_CHANGED_SHARE * n:
                    return False
    except Exception:
        return False
    return True
