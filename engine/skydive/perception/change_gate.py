"""Pure-Pillow image helpers: downscale, JPEG encode and change gating."""

from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageStat

THUMB = (96, 60)
# Point samples for small changes (B-P3), as the macOS client's FrameGate: one
# point every ~5 px of a 1280 px frame. The mean over THUMB misses a ticked
# box or a few typed characters, so the verifier saw "no visible change" and
# refused a correct done.
GRID = (256, 160)
POINT_THRESHOLD = 6


def fit_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    """Size with the long edge capped at max_edge, aspect kept, never upscaled."""
    long_edge = max(width, height)
    if long_edge <= max_edge:
        return width, height
    s = max_edge / long_edge
    return max(1, round(width * s)), max(1, round(height * s))


def downscale(img: Image.Image, max_edge: int) -> Image.Image:
    size = fit_size(img.width, img.height, max_edge)
    if size == img.size:
        return img
    return img.resize(size, Image.Resampling.BILINEAR)


def encode_jpeg(img: Image.Image, quality: int = 70) -> bytes:
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def thumbnail(img: Image.Image) -> Image.Image:
    return img.convert("L").resize(THUMB, Image.Resampling.BILINEAR)


def point_grid(gray: Image.Image) -> Image.Image:
    """GRID luma samples, each one pixel near its cell's centre (no averaging,
    so a small change keeps its full contrast)."""
    return gray.resize(GRID, Image.Resampling.NEAREST)


def max_point_diff(a: Image.Image, b: Image.Image) -> int:
    return int(ImageStat.Stat(ImageChops.difference(a, b)).extrema[0][1])


def diff_score(a: Image.Image | None, b: Image.Image) -> float:
    """Mean absolute difference of two gray thumbnails, 0..255. None -> 255."""
    if a is None:
        return 255.0
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


class ChangeGate:
    """Keep a frame when it differs enough from the last kept frame, or when
    `heartbeat_s` has passed so the model never works from a stale view.

    Changed: the mean difference of the gray thumbnails reaches `threshold`,
    or any point of the GRID moved by more than `point_threshold` since the
    last change (B-P3). The point baseline stays until a change is reported,
    so successive small updates add up instead of vanishing into heartbeats."""

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0, point_threshold: int = POINT_THRESHOLD):
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self.point_threshold = point_threshold
        self.last_thumb: Image.Image | None = None
        self.last_grid: Image.Image | None = None
        self.last_kept_t: float | None = None

    def check(self, img: Image.Image, t: float) -> tuple[bool, bool, float]:
        """Return (keep, changed, score); score is the thumbnail mean difference."""
        gray = img.convert("L")
        th = gray.resize(THUMB, Image.Resampling.BILINEAR)
        grid = point_grid(gray)
        score = diff_score(self.last_thumb, th)
        moved = self.last_grid is None or max_point_diff(self.last_grid, grid) > self.point_threshold
        changed = score >= self.threshold or moved
        heartbeat = self.last_kept_t is None or (t - self.last_kept_t) >= self.heartbeat_s
        keep = changed or heartbeat
        if changed:
            self.last_grid = grid
        if keep:
            self.last_thumb = th
            self.last_kept_t = t
        return keep, changed, score
