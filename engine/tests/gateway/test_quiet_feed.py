"""A still screen is not a stopped one. ScreenCaptureKit sends no new frame
for a window that does not change, so the macOS app's heartbeat repeats the
last picture (with that picture's own `captured`) from a timer. Those
heartbeats keep the feed alive; before a model turn the brain asks a client
with the `frame.request` capability for a new picture when the newest is too
old to plan on, and stops in the usual words when none comes. A feed that
really stops is still reported, and clients without the capability are never
asked."""

from __future__ import annotations

import asyncio
import json
import time
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from gateway_client import Client, gateway
from jsonschema import Draft202012Validator
from PIL import Image

from skydive.gateway import wire
from skydive.gateway.session import HEADER
from skydive.models.providers.fake import FakeProvider
from skydive.system.config import Config
from skydive.system.types import Frame

SPEC = json.loads(
    next(
        p / "spec/skydive-protocol.v1.json"
        for p in Path(__file__).resolve().parents
        if (p / "spec/skydive-protocol.v1.json").is_file()
    ).read_text(encoding="utf-8")
)
VALIDATOR = Draft202012Validator(SPEC)
T0 = time.monotonic()


def planner(script: str):
    return patch("skydive.gateway.session.get_provider", lambda *a, **k: FakeProvider(script=script))


def cfg(tmp_path) -> Config:
    return Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10, max_turns=5)


def jpeg(color: str) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (128, 96), color).save(buf, "JPEG")
    return buf.getvalue()


def now() -> float:
    """The client's clock (frame ts and captured)."""
    return time.monotonic() - T0 + 1.0


class StillScreen:
    """A client whose screen does not change: one picture, then heartbeats
    that repeat it with its capture time. `answer` says how it answers
    media.frame.request: "fresh" (a new picture), "repeat" (only the old
    one again) or None (nothing)."""

    def __init__(self, c: Client, answer: str | None = "fresh", start_seq: int = 2):
        self.c, self.answer, self.seq = c, answer, start_seq - 1
        self.image = jpeg("white")
        self.captured = now()
        self.answered = 0
        self.beating = True

    async def send(self, captured: float) -> None:
        self.seq += 1
        await self.c.ws.send(HEADER.pack(1, now(), self.seq) + self.image)
        await self.c.send("media.frame.meta", seq=self.seq, display=1, changed_rect=[], captured=captured)

    async def picture(self) -> None:
        self.captured = now()
        await self.send(self.captured)

    async def run(self, gap: float = 0.1) -> None:
        while True:
            await asyncio.sleep(gap)
            requests = self.c.of("media.frame.request")
            if len(requests) > self.answered:
                self.answered = len(requests)
                if self.answer == "fresh":
                    await self.picture()
                elif self.answer == "repeat":
                    await self.send(self.captured)
            elif self.beating:
                await self.send(self.captured)


def assert_spec(c: Client) -> None:
    for e in c.events:
        errors = [err.message for err in VALIDATOR.iter_errors(e)]
        assert not errors, (e, errors)


def short(monkeypatch) -> None:
    monkeypatch.setattr(wire, "FEED_STALL_S", 0.4)
    monkeypatch.setattr(wire, "FEED_GRACE_S", 0.2)
    monkeypatch.setattr(wire, "PICTURE_FRESH_S", 0.3)
    monkeypatch.setattr(wire, "FRAME_REQUEST_WAIT_S", 0.6)


def ending(view: dict) -> str:
    return view.get("ending", {}).get("reason", "")


def test_heartbeats_with_no_new_picture_are_not_a_stall_and_the_turn_asks_for_one(monkeypatch, tmp_path):
    short(monkeypatch)

    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect(capabilities=["frame.request"])
                screen = StillScreen(c)
                await screen.picture()
                beat = asyncio.create_task(screen.run())
                try:
                    await asyncio.sleep(1.2)  # 3x FEED_STALL_S with no new picture, only heartbeats
                    assert c.session.ring.seq > 8, "heartbeats came"
                    assert not c.of("media.frame.request"), "nobody asks between tasks"
                    old = screen.captured
                    await c.send("input.text.append", text="check the report")
                    view = await c.ended()
                finally:
                    beat.cancel()
                assert view["state"] == "done" and "stopped updating" not in ending(view), view
                assert len(c.of("media.frame.request")) == 1, "one new picture before the turn"
                assert screen.captured > old + 1.0
                assert_spec(c)

    asyncio.run(run())


def test_a_heartbeat_after_the_request_is_not_the_new_picture(monkeypatch, tmp_path):
    short(monkeypatch)

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect(capabilities=["frame.request"])
                screen = StillScreen(c, answer="repeat")
                await screen.picture()
                beat = asyncio.create_task(screen.run())
                try:
                    await asyncio.sleep(0.6)
                    await c.send("input.text.append", text="draft the report")
                    view = await c.ended()
                finally:
                    beat.cancel()
                reason = ending(view)
                assert reason.startswith("The screen stopped updating for "), reason
                assert reason.endswith("check Screen Recording for SkyDive")
                assert c.of("media.frame.request")
                assert not c.of("computer.commands"), "acted on an old picture"
                assert_spec(c)

    asyncio.run(run())


def test_a_client_that_does_not_answer_the_request_stops_the_task(monkeypatch, tmp_path):
    short(monkeypatch)

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect(capabilities=["frame.request"])
                screen = StillScreen(c, answer=None)
                await screen.picture()
                beat = asyncio.create_task(screen.run())
                try:
                    await asyncio.sleep(0.6)
                    await c.send("input.text.append", text="draft the report")
                    view = await c.ended()
                finally:
                    beat.cancel()
                assert ending(view).startswith("The screen stopped updating for "), view
                assert not c.of("computer.commands")

    asyncio.run(run())


def test_a_feed_that_really_stops_is_still_reported(monkeypatch, tmp_path):
    short(monkeypatch)

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect(capabilities=["frame.request"])
                screen = StillScreen(c)
                await screen.picture()
                beat = asyncio.create_task(screen.run())
                await asyncio.sleep(0.3)
                beat.cancel()  # capture stopped: no heartbeat, no answer
                await asyncio.sleep(0.6)
                await c.send("input.text.append", text="draft the report")
                view = await c.ended()
                assert ending(view).startswith("The screen stopped updating for "), view
                assert not c.of("computer.commands")
                assert not c.of("media.frame.request"), "a dead feed stops before asking"

    asyncio.run(run())


def test_a_client_without_the_capability_is_never_asked(monkeypatch, tmp_path):
    short(monkeypatch)

    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect(capabilities=["ax.query"])
                screen = StillScreen(c)
                await screen.picture()
                beat = asyncio.create_task(screen.run())
                try:
                    await asyncio.sleep(1.0)
                    await c.send("input.text.append", text="check the report")
                    view = await c.ended()
                finally:
                    beat.cancel()
                assert view["state"] == "done" and "stopped updating" not in ending(view), view
                assert not c.of("media.frame.request")

    asyncio.run(run())


def test_a_recent_picture_needs_no_request(monkeypatch, tmp_path):
    short(monkeypatch)
    monkeypatch.setattr(wire, "PICTURE_FRESH_S", 5.0)

    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect(capabilities=["frame.request"])
                screen = StillScreen(c)
                await screen.picture()
                beat = asyncio.create_task(screen.run())
                try:
                    await asyncio.sleep(0.5)
                    await c.send("input.text.append", text="check the report")
                    view = await c.ended()
                finally:
                    beat.cancel()
                assert view["state"] == "done", view
                assert not c.of("media.frame.request")

    asyncio.run(run())


def test_picture_lag_counts_only_a_stated_capture_time():
    f = Frame(b"", 1, 1, 10.0, meta={"client_ts": 7.5})
    assert wire.picture_lag(f) is None  # unknown: never taken as a new picture
    f.meta["captured"] = 2.5
    assert wire.picture_lag(f) == 5.0
    f.meta["captured"] = 7.5
    assert wire.picture_lag(f) == 0.0
