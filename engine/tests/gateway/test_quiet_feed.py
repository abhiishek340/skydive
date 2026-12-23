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

import pytest
from gateway_client import Client, gateway
from jsonschema import Draft202012Validator
from PIL import Image
from test_routine_steps import BUTTON, FIELD, SEND
from test_routines import App

from skydive.gateway import wire
from skydive.gateway.session import HEADER
from skydive.models.deciders.fake import FakeDecider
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


# ------------------------------------------ the direct paths: MCP act, Live act, Insert, instant
# B-M11: these run lines the brain did not plan (the MCP caller, the Live
# model, the user), but each line is still gated and aimed through the newest
# frame: its size, its display mapping and its element table. On a still
# screen that frame may be a heartbeat repeating a picture taken long before,
# so a line that acts on or aims at the screen asks for a new picture first,
# as a model turn does.

PATHS = ["mcp", "live", "insert", "instant"]


async def direct(c: Client, path: str) -> object:
    """Run one batch down `path`; returns its result or the exception it raised."""
    s = c.session
    try:
        if path == "mcp":
            return await s.call("act", lines=["click 10 10"])
        if path == "live":
            return await s.live_act(["click 10 10"])
        if path == "insert":
            job = await s.insert_answer("hello")
            assert job is not None
            return await job
        await c.send("input.text.append", text="scroll down")
        return await c.ended()
    except Exception as exc:
        return exc


def stopped_updating(path: str, c: Client, out: object) -> bool:
    if path == "instant":
        errors = [e["message"] for e in c.of("error")]
        return out["state"] != "done" and any(m.startswith("The screen stopped updating") for m in errors)
    return isinstance(out, wire.ScreenFeedStopped) and str(out).startswith("the screen stopped updating for ")


async def still(connect, answer: str | None = "fresh", capabilities=("frame.request",)) -> tuple[Client, StillScreen]:
    c = await connect("background", target_app="FixtureApp", capabilities=list(capabilities))
    screen = StillScreen(c, answer=answer)
    await screen.picture()
    return c, screen


@pytest.mark.parametrize("path", PATHS)
def test_a_direct_batch_on_an_old_picture_asks_for_a_new_one_and_aims_through_it(monkeypatch, tmp_path, path):
    short(monkeypatch)

    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c, screen = await still(connect)
            beat = asyncio.create_task(screen.run())
            try:
                await asyncio.sleep(0.6)  # the picture is older than PICTURE_FRESH_S
                asked_at = screen.seq
                out = await direct(c, path)
            finally:
                beat.cancel()
            assert not isinstance(out, Exception), out
            assert len(c.of("media.frame.request")) == 1, "one new picture before the batch"
            cmds = [cmd for e in c.of("computer.commands") for cmd in e["cmds"]]
            assert cmds, "the batch ran"
            # Aimed through the new picture, never the heartbeat repeating the old one.
            assert all(cmd["frame_seq"] > asked_at for cmd in cmds), (asked_at, cmds)
            assert_spec(c)

    asyncio.run(run())


@pytest.mark.parametrize("answer", ["repeat", None])
@pytest.mark.parametrize("path", PATHS)
def test_a_direct_batch_with_no_new_picture_stops_and_acts_on_nothing(monkeypatch, tmp_path, path, answer):
    short(monkeypatch)

    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c, screen = await still(connect, answer=answer)
            beat = asyncio.create_task(screen.run())
            try:
                await asyncio.sleep(0.6)
                started = time.monotonic()
                out = await direct(c, path)
                waited = time.monotonic() - started
            finally:
                beat.cancel()
            assert stopped_updating(path, c, out), (out, c.of("error"))
            assert c.of("media.frame.request")
            assert not c.of("computer.commands"), "acted on an old picture"
            assert waited < wire.FRAME_REQUEST_WAIT_S + 1.0, "the wait is bounded"

    asyncio.run(run())


@pytest.mark.parametrize("path", PATHS)
def test_a_direct_batch_on_a_recent_picture_does_not_ask_or_wait(monkeypatch, tmp_path, path):
    short(monkeypatch)
    monkeypatch.setattr(wire, "PICTURE_FRESH_S", 5.0)
    monkeypatch.setattr(wire, "FRAME_REQUEST_WAIT_S", 3.0)

    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c, screen = await still(connect, answer=None)  # a request would wait the whole 3 s
            beat = asyncio.create_task(screen.run())
            try:
                await asyncio.sleep(0.5)
                started = time.monotonic()
                out = await direct(c, path)
                waited = time.monotonic() - started
            finally:
                beat.cancel()
            assert not isinstance(out, Exception), out
            assert not c.of("media.frame.request")
            assert c.of("computer.commands")
            assert waited < 1.5, waited

    asyncio.run(run())


@pytest.mark.parametrize("path", PATHS)
def test_a_direct_batch_from_a_client_without_the_capability_runs_as_before(monkeypatch, tmp_path, path):
    short(monkeypatch)

    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c, screen = await still(connect, capabilities=["ax.query"])
            beat = asyncio.create_task(screen.run())
            try:
                await asyncio.sleep(0.6)
                out = await direct(c, path)
            finally:
                beat.cancel()
            assert not isinstance(out, Exception), out
            assert not c.of("media.frame.request")
            assert c.of("computer.commands")

    asyncio.run(run())


def test_a_batch_that_only_speaks_or_notes_needs_no_new_picture(monkeypatch, tmp_path):
    """Nothing in it acts on or aims at the screen: no request, no wait."""
    short(monkeypatch)

    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c, screen = await still(connect, answer=None)
            beat = asyncio.create_task(screen.run())
            try:
                await asyncio.sleep(0.6)
                out = await c.session.call("act", lines=['say "on it"', 'note "blue"'])
            finally:
                beat.cancel()
            assert out == ['say "on it" (ok)', 'note "blue" (ok)'], out
            assert not c.of("media.frame.request")

    asyncio.run(run())


# ------------------------------------------ Live: a target found by the grounder on the picture
# Live's `@"target"` asks the client's accessibility tree first (read live),
# then a grounding model that looks at the newest frame: that look must be at
# a new picture, not a heartbeat repeating one taken long before.


class Grounder:
    name = "fake"

    def __init__(self) -> None:
        self.frames: list[Frame] = []

    async def locate(self, target: str, frame: Frame) -> tuple[int, int]:
        self.frames.append(frame)
        return 20, 30


async def live_on_still(connect, monkeypatch, answer: str | None) -> tuple[Client, StillScreen, Grounder]:
    c, screen = await still(connect, answer=answer)
    await c.session.live_start("fake:fixture")
    grounder = Grounder()
    monkeypatch.setattr(c.session.live.resolver, "grounder", grounder)
    return c, screen, grounder


def test_live_grounds_a_target_on_a_new_picture(monkeypatch, tmp_path):
    short(monkeypatch)

    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c, screen, grounder = await live_on_still(connect, monkeypatch, "fresh")
            beat = asyncio.create_task(screen.run())
            try:
                await asyncio.sleep(0.6)
                asked_at = screen.seq
                found = await c.session.live.tool_find("the Look up button")
            finally:
                beat.cancel()
                await c.session.live_stop()
            assert found["found"], found
            assert len(c.of("media.frame.request")) == 1
            assert [f.seq > asked_at for f in grounder.frames] == [True], (asked_at, grounder.frames)

    asyncio.run(run())


def test_live_does_not_ground_a_target_on_an_old_picture(monkeypatch, tmp_path):
    short(monkeypatch)

    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c, screen, grounder = await live_on_still(connect, monkeypatch, None)
            beat = asyncio.create_task(screen.run())
            try:
                await asyncio.sleep(0.6)
                # The Live tool call answers the model with the error (LiveAgent._tool).
                with pytest.raises(wire.ScreenFeedStopped):
                    await c.session.live.tool_find("the Look up button")
                with pytest.raises(wire.ScreenFeedStopped):
                    await c.session.live.tool_act(['click @"the Look up button"'])
            finally:
                beat.cancel()
                await c.session.live_stop()
            assert grounder.frames == [], "looked at an old picture"
            assert not c.of("computer.commands")

    asyncio.run(run())


# ------------------------------------------ a saved routine replays without a model turn
# Each replayed step is gated and sent against the newest frame, before any
# model turn could ask: a still screen gets a new picture first here too.


class StillApp(App):
    """The routine tests' synthetic app, with `frame.request`: its pictures
    say when they were captured, and it answers a request with a new one
    when `answer` is set."""

    def __init__(self, tmp_path, answer: bool):
        super().__init__(tmp_path)
        self.answer = answer
        self.requests = 0
        self.fresh_seq: int | None = None

    def picture(self, captured: float) -> None:
        self.frame(FIELD, BUTTON, SEND)
        self.session.ring.newest().meta["captured"] = captured  # client clock: the frame's ts is 0.1

    async def send(self, message):
        kind = json.loads(message)["type"]
        if kind == "computer.commands":
            self.picture(0.1)  # the app reacted: a new picture, before the acknowledgement
        await super().send(message)
        if kind == "media.frame.request":
            self.requests += 1
            if self.answer:
                self.picture(0.1)  # taken now
                self.fresh_seq = self.session.ring.seq


async def replay_on_still(tmp_path, monkeypatch, answer: bool) -> StillApp:
    short(monkeypatch)

    def unexpected(*args):
        pytest.fail("a clean replay must not construct a planner")

    monkeypatch.setattr("skydive.gateway.session.get_provider", unexpected)
    monkeypatch.setattr("skydive.gateway.session.get_decider", lambda *_: FakeDecider({"step_done": 1.0}))
    client = StillApp(tmp_path, answer)
    try:
        await client.session.create(
            dict(
                mode="background",
                modes=["background"],
                target_app="FixtureApp",
                capabilities=["routines", "frame.request"],
            )
        )
        client.picture(-30.0)  # captured 30 s before it was sent: a heartbeat of an old picture
        await client.register()  # type into Search, then press Search
        await client.receive("input.text.append", text="run weekly report")
        await asyncio.wait_for(client.session.job, timeout=4)
    finally:
        await client.session.close()
    return client


def test_a_routine_on_an_old_picture_asks_for_a_new_one_and_replays_on_it(tmp_path, monkeypatch):
    client = asyncio.run(replay_on_still(tmp_path, monkeypatch, answer=True))
    assert client.data("task.updated")[-1]["state"] == "done", client.data("task.updated")[-1]
    assert client.requests == 1
    assert client.lines == ['type #1 "Jev"', "press #2"]
    assert client.commands[0]["frame_seq"] == client.fresh_seq


def test_a_routine_with_no_new_picture_stops_before_its_first_step(tmp_path, monkeypatch):
    client = asyncio.run(replay_on_still(tmp_path, monkeypatch, answer=False))
    view = client.data("task.updated")[-1]
    assert view["state"] != "done", view
    assert client.data("error")[-1]["message"].startswith("The screen stopped updating"), client.data("error")
    assert client.requests == 1
    assert client.lines == [], "acted on an old picture"
