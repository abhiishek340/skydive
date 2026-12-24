"""Thread-safe ring buffer of timestamped frames with async waiting.

Waiters sleep until a frame is pushed or `notify` says a kept frame changed
(its metadata arrived), instead of polling every 15 ms (T4.6). Both may be
called from any thread: the CLI's capturer pushes from its own.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress

from skydive.system.types import Frame


class FrameRing:
    def __init__(self, size: int = 8):
        self._frames: deque[Frame] = deque(maxlen=size)
        self._lock = threading.Lock()
        self._seq = 0
        # Counts frames marked changed. Unlike a capture time it never ties
        # with a clock reading taken just before (coarse clocks on Windows).
        self.changes = 0
        # When the last changed frame arrived (time.monotonic), for wait_quiet.
        self._changed_at: float | None = None
        self._waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()

    def push(self, frame: Frame, *, seq: int | None = None) -> Frame:
        with self._lock:
            self._seq = self._seq + 1 if seq is None else seq
            frame.seq = self._seq
            self._frames.append(frame)
            if frame.changed:
                self.changes += 1
                self._changed_at = time.monotonic()
        self.notify()
        return frame

    def drop(self, seq: int) -> Frame | None:
        """Take the kept frame `seq` out of the ring (its metadata was refused),
        so no waiter, turn or model sees it again. The sequence stays where it
        is: a client never reuses a number. Returns the frame, or None."""
        with self._lock:
            frame = next((f for f in self._frames if f.seq == seq), None)
            if frame is None:
                return None
            self._frames.remove(frame)
            if frame.changed:
                self.changes -= 1
        self.notify()
        return frame

    def notify(self) -> None:
        """Wake every waiter to check its predicate again: a frame was pushed,
        or a kept frame's metadata changed. Safe from any thread."""
        with self._lock:
            waiters = list(self._waiters)
        for loop, event in waiters:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass  # that loop is closed; its waiter is gone

    def latest(self, n: int = 1) -> list[Frame]:
        with self._lock:
            return list(self._frames)[-n:] if n > 0 else []

    def newest(self) -> Frame | None:
        with self._lock:
            return self._frames[-1] if self._frames else None

    @property
    def seq(self) -> int:
        return self._seq

    async def wait_for(self, predicate: Callable[[Frame], bool], timeout: float, poll: float = 0.25) -> Frame | None:
        """The first kept frame matching `predicate`, waiting up to `timeout`.
        Wakes on `push` and `notify`; `poll` only bounds the wait for a
        change nobody notified (a frame's meta set directly)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        waiter = (loop, asyncio.Event())
        with self._lock:
            self._waiters.add(waiter)
        try:
            while True:
                waiter[1].clear()  # before the check: a push after it still wakes us
                with self._lock:
                    for f in self._frames:
                        if predicate(f):
                            return f
                remaining = deadline - loop.time()
                if remaining <= 0:
                    return None
                try:
                    await asyncio.wait_for(waiter[1].wait(), min(poll, remaining))
                except TimeoutError:
                    pass
        finally:
            with self._lock:
                self._waiters.discard(waiter)

    async def wait_quiet(self, quiet: float, timeout: float) -> None:
        """Until no changed frame has arrived for `quiet` seconds, at most
        `timeout`: the screen has finished drawing what an action started
        (typed text appears a few characters per frame)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        waiter = (loop, asyncio.Event())
        with self._lock:
            self._waiters.add(waiter)
        try:
            while True:
                waiter[1].clear()
                with self._lock:
                    changed_at = self._changed_at
                still = quiet if changed_at is None else quiet - (time.monotonic() - changed_at)
                remaining = deadline - loop.time()
                if still <= 0 or remaining <= 0:
                    return
                if changed_at is None:
                    # Nothing changed yet: wait one quiet window for a first frame.
                    with suppress(TimeoutError):
                        await asyncio.wait_for(waiter[1].wait(), min(still, remaining))
                    with self._lock:
                        if self._changed_at is None:
                            return
                    continue
                with suppress(TimeoutError):
                    await asyncio.wait_for(waiter[1].wait(), min(still, remaining))
        finally:
            with self._lock:
                self._waiters.discard(waiter)

    async def wait_first(self, timeout: float = 5.0) -> Frame | None:
        return await self.wait_for(lambda f: True, timeout)

    async def wait_change_after(self, t: float, timeout: float, client_t: float | None = None) -> Frame | None:
        """First frame marked changed that shows the screen after an action.

        `t` is session time (for a client, when its acknowledgement arrived).
        With `client_t`, when the client posted the input on its own clock, a
        frame whose meta carries `captured` (when its pixels were captured, same
        clock) is judged by that instead: such a frame can reach the brain
        before the acknowledgement does, and one captured before the input
        never counts, however late it arrives."""
        return await self.wait_for(lambda f: f.changed and shows_after(f, t, client_t), timeout)


def shows_after(f: Frame, t: float, client_t: float | None) -> bool:
    captured = f.meta.get("captured")
    if client_t is not None and isinstance(captured, (int, float)) and not isinstance(captured, bool):
        return captured > client_t
    return f.t > t
