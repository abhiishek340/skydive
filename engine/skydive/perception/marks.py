"""Set-of-mark overlay (T7.2, #125): element numbers drawn on the frame.

With `marks = true`, the planner's copy of the newest frame gets a thin
outline around each element row the prompt lists and a small numbered badge
at its corner, so a model can match `#12` to what it sees instead of reading
coordinates. Only that copy is marked: the safety gate, the verifier, `copy`,
zooms and logs keep the frame as the client sent it.

Badges go outside the element where there is room (above, then below, then
right, then left of it) so they hide as little of it as possible, and never
on top of an earlier badge when another place is free.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from functools import lru_cache
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from skydive.system.types import Frame

MARK = (230, 0, 126)  # magenta: rare in app chrome, readable on light and dark
TEXT = (255, 255, 255)
JPEG_QUALITY = 85


@lru_cache(maxsize=8)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def badge_size(height: int) -> int:
    """Badge text size for a frame height: readable at 1280x800 and on a
    small crop alike."""
    return max(10, min(22, height // 55))


Box = tuple[int, int, int, int]


def _overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def place(rect: Box, size: tuple[int, int], frame: tuple[int, int], taken: Iterable[Box]) -> Box:
    """Where a badge of `size` goes for an element `rect` (x0, y0, x1, y1):
    the first free spot above, below, right of, left of the element, then
    inside its top-left corner; clamped to the frame."""
    (x0, y0, x1, y1), (w, h), (fw, fh) = rect, size, frame
    taken = list(taken)
    spots = [(x0, y0 - h), (x0, y1), (x1, y0), (x0 - w, y0), (x0, y0)]
    clamped = [(min(max(0, x), fw - w), min(max(0, y), fh - h)) for x, y in spots]
    boxes = [(x, y, x + w, y + h) for x, y in clamped]
    for b, (x, y) in zip(boxes, spots, strict=True):
        on_frame = 0 <= x and 0 <= y and x + w <= fw and y + h <= fh
        if on_frame and not any(_overlaps(b, t) for t in taken):
            return b
    return next((b for b in boxes if not any(_overlaps(b, t) for t in taken)), boxes[-1])


def draw_marks(
    jpeg: bytes,
    rows: Iterable[tuple[int, dict]],
    *,
    size: int | None = None,
    placed: list[tuple[int, Box]] | None = None,
) -> bytes:
    """A copy of `jpeg` with each row's outline and number. Rows are
    (number, element) with rects in the frame's pixels. `size`: the badge
    text size (default badge_size); `placed` collects (number, badge box)."""
    with Image.open(BytesIO(jpeg)) as src:
        im = src.convert("RGB")
    draw = ImageDraw.Draw(im)
    font = _font(size or badge_size(im.height))
    pad = max(2, int(font.size) // 5) if isinstance(font, ImageFont.FreeTypeFont) else 2
    taken: list[Box] = []
    for n, el in rows:
        x0, y0 = el["x"], el["y"]
        x1, y1 = x0 + el["w"] - 1, y0 + el["h"] - 1
        draw.rectangle((x0, y0, x1, y1), outline=MARK, width=2)
        label = str(n)
        l, t, r, b = (round(v) for v in draw.textbbox((0, 0), label, font=font))
        badge = (r - l + 2 * pad, b - t + 2 * pad)
        box = place((x0, y0, x1 + 1, y1 + 1), badge, im.size, taken)
        taken.append(box)
        if placed is not None:
            placed.append((n, box))
        draw.rectangle(box, fill=MARK)
        draw.text((box[0] + pad - l, box[1] + pad - t), label, fill=TEXT, font=font)
    out = BytesIO()
    im.save(out, "JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


def marked_frame(frame: Frame, rows: list[tuple[int, dict]]) -> Frame:
    """The planner's copy of `frame` with marks; the frame itself is untouched."""
    return replace(frame, jpeg=draw_marks(frame.jpeg, rows), meta=dict(frame.meta, marked=True))
