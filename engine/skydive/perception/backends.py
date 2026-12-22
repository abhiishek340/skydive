"""Screen grab backends. Each returns a PIL image already at the target size.

- ScreenCaptureKit (macOS 14+): SCScreenshotManager with an SCContentFilter
  that can exclude apps by bundle id. The GPU scales to the target size, so a
  5K display costs about the same as a 1280 px one.
- mss: portable fallback (CGWindowListCreateImage on macOS). Scales on CPU.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

from PIL import Image

from skydive.perception.change_gate import downscale, fit_size
from skydive.system.types import DisplayGeometry

if TYPE_CHECKING:
    from skydive.policy.never_touch import NeverTouch


class CaptureError(RuntimeError):
    pass


class CaptureBackend(Protocol):
    """What the capturer needs from a screen grabber."""

    name: str

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image: ...


def _cgimage_to_pil(cgimage: Any) -> Image.Image:
    import Quartz as Q

    w = Q.CGImageGetWidth(cgimage)
    h = Q.CGImageGetHeight(cgimage)
    bpr = Q.CGImageGetBytesPerRow(cgimage)
    data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(cgimage))
    img = Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", bpr, 1)
    return img.convert("RGB")


def _wait(fn: Callable[[Callable[..., None]], object], timeout: float = 5.0) -> tuple[Any, ...]:
    """Call an ObjC API that takes a completion handler; block for its result."""
    done = threading.Event()
    box: dict[str, tuple[Any, ...]] = {}

    def handler(*args: Any) -> None:
        box["args"] = args
        done.set()

    fn(handler)
    if not done.wait(timeout):
        raise CaptureError("ScreenCaptureKit timed out")
    return box["args"]


class SCKBackend:
    name = "screencapturekit"

    def __init__(
        self,
        exclude_bundle_ids: list[str] | None = None,
        shows_cursor: bool = True,
        never_touch: list[str] | None = None,
    ):
        import ScreenCaptureKit  # noqa: F401  (import check)

        from skydive.policy.never_touch import NeverTouch

        self.exclude = set(exclude_bundle_ids or [])
        self.never_touch = NeverTouch(never_touch or [])
        self.shows_cursor = shows_cursor
        self._filter = None
        self._filter_display: int | None = None
        self._filter_at = 0.0

    def _content(self) -> Any:
        import ScreenCaptureKit as SCK

        content, error = _wait(
            lambda h: (
                SCK.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                    False, True, h
                )
            )
        )
        if content is None:
            raise CaptureError(f"no shareable content (Screen Recording permission?): {error}")
        return content

    def _get_filter(self, display: DisplayGeometry) -> Any:
        import ScreenCaptureKit as SCK

        now = time.monotonic()
        if self._filter is not None and self._filter_display == display.display_id and now - self._filter_at < 5.0:
            return self._filter
        content = self._content()
        sc_display = next((d for d in content.displays() if int(d.displayID()) == display.display_id), None)
        if sc_display is None:
            raise CaptureError(f"display {display.display_id} not shareable")
        apps = [
            a
            for a in content.applications()
            if a.bundleIdentifier() in self.exclude
            or self.never_touch.matches(str(a.bundleIdentifier() or ""))
            or self.never_touch.matches(str(a.applicationName() or ""))
        ]
        self._filter = SCK.SCContentFilter.alloc().initWithDisplay_excludingApplications_exceptingWindows_(
            sc_display, apps, []
        )
        self._filter_display = display.display_id
        self._filter_at = now
        return self._filter

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        import ScreenCaptureKit as SCK

        filt = self._get_filter(display)
        w, h = fit_size(int(display.width_pt * display.scale), int(display.height_pt * display.scale), max_edge)
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(w)
        cfg.setHeight_(h)
        cfg.setShowsCursor_(self.shows_cursor)
        cfg.setScalesToFit_(True)
        image, error = _wait(
            lambda hnd: SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(filt, cfg, hnd)
        )
        if image is None:
            raise CaptureError(f"capture failed: {error}")
        img = _cgimage_to_pil(image)
        if self.never_touch:
            # The filter refreshes every few seconds: a never-touch app opened
            # since is blacked out here, on every frame (policy/never_touch.py).
            black_out(img, display, never_touch_windows(self.never_touch))
        return img


def never_touch_windows(nt: NeverTouch) -> list[tuple[float, float, float, float]]:
    """On-screen windows (Quartz global points x, y, w, h) of apps on the
    never-touch list, matched by owner name and bundle id."""
    import Quartz as Q
    from AppKit import NSRunningApplication

    info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, 0)
    out = []
    for w in info or []:
        name, pid = str(w.get("kCGWindowOwnerName") or ""), w.get("kCGWindowOwnerPID")
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if pid else None
        bundle = str(app.bundleIdentifier() or "") if app is not None else ""
        if not (nt.matches(name) or nt.matches(bundle)):
            continue
        b = w.get("kCGWindowBounds") or {}
        out.append((float(b.get("X", 0)), float(b.get("Y", 0)), float(b.get("Width", 0)), float(b.get("Height", 0))))
    return out


def black_out(img: Image.Image, display: DisplayGeometry, windows: list[tuple[float, float, float, float]]) -> None:
    """Paint each window (global points) black on a frame of `display`, in place."""
    from PIL import ImageDraw

    if not windows:
        return
    sx, sy = img.width / max(1.0, display.width_pt), img.height / max(1.0, display.height_pt)
    draw = ImageDraw.Draw(img)
    for x, y, w, h in windows:
        x0, y0 = (x - display.x) * sx, (y - display.y) * sy
        x1, y1 = x0 + w * sx, y0 + h * sy
        if x1 <= 0 or y1 <= 0 or x0 >= img.width or y0 >= img.height:
            continue
        draw.rectangle((int(x0) - 1, int(y0) - 1, int(x1) + 1, int(y1) + 1), fill=(0, 0, 0))


class MSSBackend:
    name = "mss"

    def __init__(self) -> None:
        import mss

        # mss objects are thread-affine on Windows (capture runs on the
        # Capturer thread), so create one per grab instead of sharing it.
        self._mss = mss.MSS

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        region = {
            "left": int(display.x),
            "top": int(display.y),
            "width": int(display.width_pt),
            "height": int(display.height_pt),
        }
        with self._mss() as sct:
            shot = sct.grab(region)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return downscale(img, max_edge)


def make_backend(
    prefer: str = "auto", exclude_bundle_ids: list[str] | None = None, never_touch: list[str] | None = None
) -> CaptureBackend:
    """The screen grabber. With never-touch apps, only ScreenCaptureKit, which
    can leave them out and black them out; any other backend is refused."""
    errors = []
    if never_touch and (sys.platform != "darwin" or prefer == "mss"):
        raise CaptureError("never_touch needs ScreenCaptureKit on macOS: this capture could show those apps")
    if sys.platform == "win32":
        if exclude_bundle_ids:
            raise CaptureError("--exclude-app requires macOS. Windows captures the entire selected display.")
        if prefer in ("sck", "screencapturekit"):
            raise CaptureError("sck is macOS-only; use --capture-backend mss on Windows")
        if prefer == "auto":
            prefer = "mss"
    if prefer in ("auto", "sck", "screencapturekit"):
        try:
            return SCKBackend(exclude_bundle_ids, never_touch=never_touch)
        except Exception as exc:  # pyobjc missing or macOS < 14
            errors.append(f"sck: {exc}")
            if never_touch:
                raise CaptureError(f"never_touch needs ScreenCaptureKit: {exc}") from exc
    if prefer in ("auto", "mss"):
        try:
            return MSSBackend()
        except Exception as exc:
            errors.append(f"mss: {exc}")
    raise CaptureError("; ".join(errors) or f"unknown capture backend {prefer}")
