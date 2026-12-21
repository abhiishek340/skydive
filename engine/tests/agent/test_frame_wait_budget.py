"""FrameRing waits (T4.6): they end at the deadline, never a full poll
later, and wake as soon as a frame is pushed (from any thread) or a kept
frame's metadata is updated and notified, instead of polling every 15 ms."""

import asyncio
import threading
import time

from skydive.perception.frame_ring import FrameRing
from skydive.system.types import Frame


def test_frame_wait_uses_the_remaining_deadline_instead_of_a_full_poll():
    ring = FrameRing()
    t0 = time.monotonic()
    assert asyncio.run(ring.wait_for(lambda frame: True, timeout=0.25, poll=1.0)) is None
    assert 0.2 <= time.monotonic() - t0 < 0.6


def test_a_push_from_another_thread_wakes_the_waiter_at_once():
    ring = FrameRing()

    async def go():
        threading.Timer(0.05, lambda: ring.push(Frame(b"x", 1, 1, 1.0))).start()
        t0 = time.monotonic()
        f = await ring.wait_for(lambda f: True, timeout=2, poll=10)
        return f, time.monotonic() - t0

    f, took = asyncio.run(go())
    assert f is not None and took < 0.5  # not the 10 s poll


def test_a_metadata_update_wakes_the_waiter_when_notified():
    ring = FrameRing()
    frame = ring.push(Frame(b"x", 1, 1, 1.0))

    async def go():
        async def later():
            await asyncio.sleep(0.05)
            frame.meta["captured"] = 2.0
            ring.notify()

        task = asyncio.create_task(later())
        t0 = time.monotonic()
        f = await ring.wait_for(lambda f: "captured" in f.meta, timeout=2, poll=10)
        await task
        return f, time.monotonic() - t0

    f, took = asyncio.run(go())
    assert f is frame and took < 0.5


def test_an_idle_wait_uses_little_cpu():
    ring = FrameRing()
    cpu0 = time.process_time()
    asyncio.run(ring.wait_for(lambda f: False, timeout=1.0))
    # Polling every 15 ms woke the loop about 67 times a second; this wakes 4.
    assert time.process_time() - cpu0 < 0.1
