"""On-device text recognition when an app exposes few elements (T7.3, #123).

Canvas editors, some Electron apps, remote desktops and PDF viewers expose
little or no accessibility tree, so element commands have nothing to name.
When a target app's table has fewer than `ocr_min_elements` rows, the brain
reads the words on the frame with the OS's own recognizer (Apple Vision on a
Mac brain, through pyobjc-core: no new dependency, no network) and lists them
next to the table as `text` rows, numbered from TEXT_ID_BASE.

A text row is not an accessibility element: the client cannot re-check it
before acting. So `press #1001` becomes a plain click at the centre of the
words (`click X Y`), which the safety gate treats like any pixel click: a
blind click in Background without a model watching asks (D-012), and the
words count as untrusted app text that can only make the gate stricter.
`type`, `focus` and drawing lines on a text row are refused. Text rows never
reach the client as element ids.

The frame the recognizer reads is the one the model sees, so no text leaves
the Mac that the screenshot did not already carry.
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Protocol

from skydive.perception.ranking import fold

TEXT_ID_BASE = 1001
MAX_TEXT_ROWS = 60
MIN_CONFIDENCE = 0.3


@dataclass(frozen=True)
class TextBox:
    text: str
    x: int
    y: int
    w: int
    h: int
    confidence: float


class TextReader(Protocol):
    name: str

    def read(self, jpeg: bytes, width: int, height: int) -> list[TextBox]: ...


class VisionReader:
    """Apple Vision text recognition (VNRecognizeTextRequest), loaded at run
    time from the system framework. `accurate` is slower and reads small text
    better; language correction stays off (labels are not prose)."""

    name = "vision"

    def __init__(self, accurate: bool = True) -> None:
        import objc
        from Foundation import NSData, NSDictionary

        ns: dict[str, Any] = {}
        objc.loadBundle("Vision", ns, bundle_path="/System/Library/Frameworks/Vision.framework", scan_classes=True)
        self._request_cls = ns["VNRecognizeTextRequest"]
        self._handler_cls = ns["VNImageRequestHandler"]
        self._data, self._dict = NSData, NSDictionary
        self.accurate = accurate
        self._lock = threading.Lock()  # one request at a time per reader

    def read(self, jpeg: bytes, width: int, height: int) -> list[TextBox]:
        with self._lock:
            req = self._request_cls.alloc().init()
            req.setRecognitionLevel_(0 if self.accurate else 1)
            req.setUsesLanguageCorrection_(False)
            data = self._data.dataWithBytes_length_(jpeg, len(jpeg))
            handler = self._handler_cls.alloc().initWithData_options_(data, self._dict.dictionary())
            if not handler.performRequests_error_([req], None):
                return []
            out = []
            for obs in req.results() or []:
                cands = obs.topCandidates_(1)
                if not cands:
                    continue
                c = cands[0]
                b = obs.boundingBox()  # normalised, origin bottom-left
                x, w = b.origin.x * width, b.size.width * width
                y, h = (1 - b.origin.y - b.size.height) * height, b.size.height * height
                out.append(
                    TextBox(
                        str(c.string()), round(x), round(y), max(1, round(w)), max(1, round(h)), float(c.confidence())
                    )
                )
            return out


def make_reader(setting: str = "auto") -> TextReader | None:
    """The recognizer for this brain host: Vision on macOS, none elsewhere or
    when `setting` is "off" or the framework cannot be loaded."""
    if setting == "off" or sys.platform != "darwin":
        return None
    try:
        return VisionReader()
    except Exception:
        return None


_readers: dict[str, TextReader | None] = {}
_readers_lock = threading.Lock()


def shared_reader(setting: str = "auto") -> TextReader | None:
    """One recognizer per process (loading Vision takes a moment)."""
    with _readers_lock:
        if setting not in _readers:
            _readers[setting] = make_reader(setting)
        return _readers[setting]


def _clean(s: str) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in s).split())[:200]


def text_rows(boxes: list[TextBox], elements: dict[int, dict], width: int, height: int) -> dict[int, dict]:
    """Rows for recognised words: on the frame, confident enough, not already
    named by an accessibility element they sit on, in reading order, at most
    MAX_TEXT_ROWS, numbered from TEXT_ID_BASE."""
    from skydive.control.grammar import element_names

    kept: list[TextBox] = []
    for b in boxes:
        text = _clean(b.text)
        cx, cy = b.x + b.w // 2, b.y + b.h // 2
        if not text or b.confidence < MIN_CONFIDENCE or not (0 <= cx < width and 0 <= cy < height):
            continue
        under = [
            el for el in elements.values() if el["x"] <= cx < el["x"] + el["w"] and el["y"] <= cy < el["y"] + el["h"]
        ]
        if any(fold(text) in fold(" ".join(element_names(el) + [el.get("value") or ""])) for el in under):
            continue  # the table already has it, with a real element to act on
        kept.append(TextBox(text, b.x, b.y, b.w, b.h, b.confidence))
    kept.sort(key=lambda b: (b.y // 8, b.x))
    return {
        TEXT_ID_BASE + i: {"role": "text", "title": b.text, "x": b.x, "y": b.y, "w": b.w, "h": b.h, "source": "text"}
        for i, b in enumerate(kept[:MAX_TEXT_ROWS])
    }


class TextCache:
    """Text rows per frame: a turn on the same frame reads it once. One per
    element store (so per session), shared by its brains: `read` may start
    while the user is still speaking, and the turn that plans on that frame
    awaits the same read instead of starting its own."""

    def __init__(self, reader: TextReader) -> None:
        self.reader = reader
        # ((seq, width, height, table), jpeg, rows), set in one assignment:
        # reads for two frames may finish on two threads at once.
        self._entry: tuple[tuple[int, int, int, str], bytes, dict[int, dict]] | None = None
        # The read in flight: its key, its picture and its future.
        self._pending: tuple[tuple[int, int, int, str], bytes, asyncio.Future[dict[int, dict]]] | None = None
        self.last_ms = 0.0

    def rows(
        self, jpeg: bytes, seq: int, width: int, height: int, elements: dict[int, dict], table: str = ""
    ) -> dict[int, dict]:
        key = (seq, width, height, table)
        entry = self._entry
        if entry is not None and entry[0] == key:
            return entry[2]
        t0 = time.perf_counter()
        boxes = self.reader.read(jpeg, width, height)
        self.last_ms = (time.perf_counter() - t0) * 1000
        rows = text_rows(boxes, elements, width, height)
        self._entry = (key, jpeg, rows)
        return rows

    async def read(
        self, jpeg: bytes, seq: int, width: int, height: int, elements: dict[int, dict], table: str = ""
    ) -> dict[int, dict]:
        """`rows` off the event loop. A newer frame with the very same picture
        (the client resends an unchanged screen) and the same table reuses the
        rows already read, and a read of it already in flight is awaited, not
        started again. Raises what the reader raised."""
        key = (seq, width, height, table)

        def same(k: tuple[int, int, int, str], picture: bytes) -> bool:
            return k == key or (k[1:] == key[1:] and picture == jpeg)

        entry = self._entry
        if entry is not None and same(entry[0], entry[1]):
            return entry[2]
        pending = self._pending
        if pending is None or pending[2].done() or not same(pending[0], pending[1]):
            future = asyncio.ensure_future(asyncio.to_thread(self.rows, jpeg, seq, width, height, elements, table))
            future.add_done_callback(_retrieved)
            self._pending = pending = (key, jpeg, future)
        # A cancelled turn leaves the read running for the next one.
        return await asyncio.shield(pending[2])


def _retrieved(future: asyncio.Future) -> None:
    """A read nobody awaited (the turn planned on another frame) may fail:
    its error is taken here, never logged as unretrieved."""
    if not future.cancelled():
        future.exception()
