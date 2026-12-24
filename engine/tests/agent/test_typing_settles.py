"""The model sees what its typing did, not a moment of it.

Seen live: three lines typed into TextEdit were typed again (select all, type)
turn after turn. Two pictures showed the text before it was all on screen:
  * `inspect` cropped the turn's own picture, taken before the turn acted, so
    `type ...` then `inspect` showed the document empty;
  * the wait before the next turn took the first changed frame after the last
    keystroke, which can show a word half drawn.
Now an inspect after an action waits for the screen to show it and to go
quiet, and crops the newest frame; after typing, the next turn waits for the
screen to go quiet too (FrameRing.wait_quiet).
"""

import asyncio
import time
from io import BytesIO

from PIL import Image
from test_brain import make

from skydive.models.deciders.fake import FakeDecider
from skydive.perception.frame_ring import FrameRing
from skydive.system.types import Frame


def jpeg(color):
    buf = BytesIO()
    Image.new("RGB", (1280, 831), color).save(buf, "JPEG")
    return buf.getvalue()


def frame(clock_t, color="white", changed=True):
    f = Frame(jpeg(color), 1280, 831, clock_t)
    f.changed = changed
    return f


def test_wait_quiet_returns_once_changed_frames_stop():
    async def go():
        ring = FrameRing()
        loop = asyncio.get_running_loop()
        for k in range(4):  # a burst: a changed frame every 50 ms for 150 ms
            loop.call_later(0.05 * k, ring.push, frame(k))
        t0 = time.perf_counter()
        await ring.wait_quiet(0.12, timeout=2.0)
        waited = time.perf_counter() - t0
        assert 0.15 + 0.1 <= waited < 1.0, waited
        t0 = time.perf_counter()
        await ring.wait_quiet(0.12, timeout=2.0)  # already quiet: at most one window
        assert time.perf_counter() - t0 < 0.13
        for k in range(100):  # never quiet: the timeout bounds it
            loop.call_later(0.02 * k, ring.push, frame(10 + k))
        t0 = time.perf_counter()
        await ring.wait_quiet(0.12, timeout=0.3)
        assert time.perf_counter() - t0 < 0.45

    asyncio.run(go())


def test_unchanged_frames_do_not_keep_the_screen_busy():
    async def go():
        ring = FrameRing()
        loop = asyncio.get_running_loop()
        for k in range(10):
            loop.call_later(0.03 * k, ring.push, frame(k, changed=False))
        t0 = time.perf_counter()
        await ring.wait_quiet(0.1, timeout=1.0)
        assert time.perf_counter() - t0 < 0.15

    asyncio.run(go())


def live(script, after_type):
    """A live brain whose screen turns black (frames from `after_type`) once a
    type line runs."""
    brain, provider, backend, _ = make(
        script,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        app_response_timeout_s=1.0,
        early_done_threshold=None,
        max_turns=3,
        dry_run=False,
    )
    brain.ring.push(frame(brain.clock.now()))
    run = brain.executor.execute

    async def execute(cmd, f):
        res = await run(cmd, f)
        if cmd.verb == "type":
            after_type(brain)
        return res

    brain.executor.execute = execute
    cropped = []
    inspect = brain._inspect
    brain._inspect = lambda cmd, f: (cropped.append(f), inspect(cmd, f))
    return brain, provider, cropped


def test_an_inspect_after_typing_crops_the_screen_the_typing_left():
    def after_type(brain):
        loop = asyncio.get_running_loop()
        for k in range(3):  # the text draws over 100 ms; the last frame is the settled one
            loop.call_later(0.05 * k, brain.ring.push, frame(brain.clock.now() + 0.05 * k, "black"))

    brain, _, cropped = live(['type "abc"\ninspect 0 0 100 100\n', 'done "ok"\n'], after_type)
    result = asyncio.run(brain.run("type abc"))
    assert result.status == "done"
    assert len(cropped) == 1
    f = cropped[0]
    assert f is brain.ring.newest()  # the last frame of the burst, not its first
    assert Image.open(BytesIO(f.jpeg)).getpixel((5, 5))[0] < 50  # black: after the typing


def test_an_inspect_before_any_action_crops_the_turns_picture():
    brain, _, cropped = live(["inspect 0 0 100 100\n", 'done "ok"\n'], lambda b: None)
    first = brain.ring.newest()
    asyncio.run(brain.run("look"))
    assert cropped and cropped[0] is first


class Log:
    def __init__(self):
        self.events = []

    def event(self, type_, **fields):
        self.events.append((type_, fields))


def test_the_turn_after_typing_sees_the_text_drawn():
    def after_type(brain):
        loop = asyncio.get_running_loop()
        for k in range(5):  # still drawing for 320 ms after the keystrokes
            loop.call_later(0.08 * k, brain.ring.push, frame(brain.clock.now() + 0.08 * k, "black"))

    brain, _, _ = live(['type "abc"\n', 'done "ok"\n'], after_type)
    log = brain.telemetry = Log()
    before = brain.ring.seq
    asyncio.run(brain.run("type abc"))
    turns = [f for t, f in log.events if t == "turn"]
    assert len(turns) == 2
    assert turns[1]["frame_seq"] == before + 5  # the burst's last frame, not its first


def test_an_inspect_goes_out_with_the_picture_it_cropped_and_an_outline_refusal_says_nothing():
    # Seen live in Finder: after each scroll, `inspect` went to the client with
    # the turn's old picture, the client refused it (stale_target), and the
    # model read "inspect ... failed: the screen changed under that point" and
    # scrolled again, for 15 turns. The zoom is the model's either way.
    def after_scroll(brain):
        brain.ring.push(frame(brain.clock.now() + 0.01, "black"))

    brain, provider, cropped = live(["scroll 640 400 0 300\ninspect 0 0 100 100\n", 'done "ok"\n'], lambda b: None)
    run = brain.executor.execute
    sent = {}

    async def execute(cmd, f):
        res = await run(cmd, f)
        if cmd.verb == "scroll":
            after_scroll(brain)
        if cmd.verb == "inspect":
            sent["frame"] = f
            res.error = "stale_target"
        return res

    brain.executor.execute = execute
    asyncio.run(brain.run("look closer"))
    assert cropped and sent["frame"] is cropped[0]
    seen = provider.calls[1]["messages"][1].content
    text = seen if isinstance(seen, str) else " ".join(b.get("text", "") for b in seen if isinstance(b, dict))
    assert "inspect" not in text or "failed" not in text, text
