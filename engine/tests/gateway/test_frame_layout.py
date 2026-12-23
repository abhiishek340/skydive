"""A frame whose all-displays layout (`media.frame.meta` `displays`) is broken
is dropped: it never becomes the newest frame and no model sees it. The
client hears why in plain words, the previous good frame stays, and a client
that only sends broken frames ends in the usual stopped-screen words."""

from __future__ import annotations

import asyncio
from io import BytesIO
from unittest.mock import patch

import pytest
from gateway_client import Client, gateway
from PIL import Image
from test_quiet_feed import assert_spec

from skydive.gateway import wire
from skydive.gateway.session import HEADER
from skydive.models.providers.fake import FakeProvider
from skydive.system.config import Config

W, H = 128, 96  # every test frame's size
LEFT = {"id": 1, "rect": [0, 8, 56, 80], "pointer": True}
RIGHT = {"id": 2, "rect": [64, 0, 64, 96]}  # an 8 px gap after LEFT
GOOD = {"display": 1, "region": [-1512, -200, 3000, 1100], "displays": [LEFT, RIGHT]}
GENERIC = "SkyDive could not handle that request"

BROKEN = {
    "outside the frame": {"displays": [LEFT, dict(RIGHT, rect=[64, 0, 65, 96])]},
    "below the frame": {"displays": [dict(LEFT, rect=[0, 8, 56, 89]), RIGHT]},
    "overlapping": {"displays": [LEFT, dict(RIGHT, rect=[40, 0, 88, 96])]},
    "zero width": {"displays": [dict(LEFT, rect=[0, 8, 0, 80]), RIGHT]},
    "negative height": {"displays": [dict(LEFT, rect=[0, 8, 56, -80]), RIGHT]},
    "17 displays": {"displays": [{"id": i, "rect": [i * 7, 0, 7, 7]} for i in range(17)]},
    "pointer display not listed": {"display": 9, "displays": [dict(LEFT, pointer=False), RIGHT]},
    "two pointers": {"displays": [LEFT, dict(RIGHT, pointer=True)]},
    "empty region": {"region": [-1512, -200, 0, 1100], "displays": [LEFT, RIGHT]},
}


def jpeg(color: str) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (W, H), color).save(buf, "JPEG")
    return buf.getvalue()


WHITE, RED = jpeg("white"), jpeg("red")


def cfg(tmp_path) -> Config:
    return Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10, max_turns=5)


async def picture(
    c: Client, seq: int, image: bytes, meta: dict, captured: float | None = None, lag: float = 0.0
) -> None:
    """One frame, then its meta `lag` seconds later (a client is never instant)."""
    await c.ws.send(HEADER.pack(1, 1.0 + seq, seq) + image)
    if lag:
        await asyncio.sleep(lag)
    extra = {} if captured is None else {"captured": captured}
    await c.send("media.frame.meta", seq=seq, changed_rect=[], **{"display": 1, **meta, **extra})


async def settled(c: Client, seq: int) -> None:
    """Until the brain has handled the meta for `seq` (a later meta is a fence)."""
    await c.send("media.frame.meta", seq=seq)
    await asyncio.sleep(0.05)


class Seeing(FakeProvider):
    """A scripted model that keeps every picture it was shown."""

    seen: list[bytes] = []

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        Seeing.seen.extend(bytes(f.jpeg) for f in images)
        async for chunk in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
            yield chunk


def planner(script: str | list[str]):
    return patch("skydive.gateway.session.get_provider", lambda *a, **k: Seeing(script=script))


@pytest.mark.parametrize("shape", sorted(BROKEN))
def test_a_broken_layout_drops_the_frame_and_keeps_the_previous_one(shape, tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            await picture(c, 2, WHITE, GOOD)
            await picture(c, 3, RED, BROKEN[shape])
            err = await c.wait("error")
            await settled(c, 2)
            ring = c.session.ring
            assert ring.newest().seq == 2 and ring.newest().jpeg == WHITE, shape
            assert all(f.seq != 3 for f in ring.latest(64)), "the broken frame is gone"
            assert ring.newest().meta["displays"] == [LEFT, dict(RIGHT, pointer=False)]
            assert err["code"] == "bad_event" and err["message"] != GENERIC, err
            assert err["message"].startswith("SkyDive dropped a screen picture"), err
            assert len(c.of("error")) == 1
            # The next good frame is taken as usual.
            await picture(c, 4, WHITE, GOOD)
            await settled(c, 4)
            assert ring.newest().seq == 4 and len(c.of("error")) == 1
            assert_spec(c)

    asyncio.run(run())


@pytest.mark.parametrize("lag", [0.0, 0.02])
def test_the_model_never_sees_a_dropped_frame(tmp_path, lag):
    async def run():
        Seeing.seen = []
        with planner(["wait 50\n", 'done "ok"\n']):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await picture(c, 2, WHITE, GOOD)
                await picture(c, 3, RED, BROKEN["overlapping"])
                await c.wait("error")
                await c.send("input.text.append", text="check the report")
                # Broken frames keep coming while the task runs.
                for seq in range(4, 8):
                    await picture(c, seq, RED, BROKEN["two pointers"], lag=lag)
                view = await c.ended()
                assert view["state"] == "done", view
                assert Seeing.seen and RED not in Seeing.seen, "a dropped frame reached the model"
                assert all(f.jpeg != RED for f in c.session.ring.latest(64))

    asyncio.run(run())


def test_valid_multi_display_frames_are_still_taken(tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            ring = c.session.ring
            # A negative origin (global points), gaps, and the pointer in a gap.
            await picture(c, 2, WHITE, GOOD)
            await picture(c, 3, WHITE, dict(GOOD, displays=[dict(LEFT, pointer=False), RIGHT]))
            # Three displays edge to edge with the Mac app's one-pixel rounding sliver.
            row = [{"id": 1, "rect": [0, 0, 43, 96]}, {"id": 2, "rect": [43, 0, 43, 96]}]
            row.append({"id": 3, "rect": [85, 0, 43, 96], "pointer": True})
            await picture(c, 4, WHITE, {"display": 3, "region": [0, 0, 3000, 2250], "displays": row})
            await settled(c, 4)
            assert not c.of("error"), c.of("error")
            got = {f.seq: f.meta for f in ring.latest(64)}
            assert got[2]["region"] == [-1512, -200, 3000, 1100] and len(got[2]["displays"]) == 2
            assert [d["pointer"] for d in got[3]["displays"]] == [False, False]
            assert ring.newest().seq == 4 and len(ring.newest().meta["displays"]) == 3

    asyncio.run(run())


def short(monkeypatch) -> None:
    monkeypatch.setattr(wire, "FEED_STALL_S", 0.4)
    monkeypatch.setattr(wire, "FEED_GRACE_S", 0.3)
    monkeypatch.setattr(wire, "PICTURE_FRESH_S", 0.3)
    monkeypatch.setattr(wire, "FRAME_REQUEST_WAIT_S", 0.6)


@pytest.mark.parametrize(("capabilities", "lag"), [([], 0.0), ([], 0.02), (["frame.request"], 0.0)])
def test_only_broken_frames_end_in_the_stopped_screen_words(monkeypatch, tmp_path, capabilities, lag):
    short(monkeypatch)

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect(capabilities=capabilities)
                await picture(c, 2, WHITE, GOOD)
                await settled(c, 2)

                async def broken() -> None:
                    seq = 3
                    while True:
                        await picture(c, seq, RED, BROKEN["overlapping"], captured=1.0 + seq, lag=lag)
                        seq += 1
                        await asyncio.sleep(0.05)

                feed = asyncio.create_task(broken())
                try:
                    await asyncio.sleep(0.6)  # past FEED_STALL_S with only broken frames
                    await c.send("input.text.append", text="draft the report")
                    view = await c.ended()
                finally:
                    feed.cancel()
                reason = view.get("ending", {}).get("reason", "")
                assert reason.startswith("The screen stopped updating for "), view
                assert reason.endswith("check Screen Recording for SkyDive")
                assert not c.of("computer.commands"), "acted on a broken or old picture"
                assert c.session.ring.newest().seq == 2

    asyncio.run(run())


def test_an_all_displays_frame_waits_for_its_meta(tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()  # single-display frames: each counts as it comes
            ring = c.session.ring
            await c.ws.send(HEADER.pack(1, 2.0, 2) + WHITE)
            await asyncio.sleep(0.05)
            assert ring.newest().seq == 2
            await c.send("media.frame.meta", seq=2, **GOOD)  # now all displays
            await c.ws.send(HEADER.pack(1, 3.0, 3) + RED)
            await c.send("client.state", held=[])  # another event does not let it in
            await asyncio.sleep(0.05)
            assert ring.newest().seq == 2, "not the newest before its meta is checked"
            await c.ws.send(HEADER.pack(1, 4.0, 4) + WHITE)  # frame 3's meta never came
            await asyncio.sleep(0.05)
            assert ring.newest().seq == 3 and ring.newest().jpeg == RED
            await c.send("media.frame.meta", seq=4, changed_rect=[], **GOOD)
            await asyncio.sleep(0.05)
            assert ring.newest().seq == 4 and len(ring.newest().meta["displays"]) == 2
            await c.ws.send(HEADER.pack(1, 4.5, 4) + WHITE)  # an old sequence is still refused
            assert (await c.wait("error"))["message"] == GENERIC
            # Back to one display: frames count as they come again.
            await picture(c, 5, WHITE, {"display": 1})
            await c.ws.send(HEADER.pack(1, 6.0, 6) + WHITE)
            await asyncio.sleep(0.05)
            assert ring.newest().seq == 6

    asyncio.run(run())
