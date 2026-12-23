"""No TCP, external services or real OS input. Exercise actual WebSocket frames."""

import asyncio
import json
from contextlib import asynccontextmanager
from io import BytesIO

import pytest
from brain_host import as_brain_host
from mcp import Client
from PIL import Image
from ws_test_server import socket_dir, ws_connection

from skydive.control.grammar import parse_line
from skydive.gateway.hub import Hub
from skydive.gateway.session import HEADER, Session
from skydive.gateway.wire import WireGate, stale
from skydive.interfaces.mcp_server import build
from skydive.models.deciders.fake import FakeDecider
from skydive.models.providers.fake import FakeProvider
from skydive.system.config import Config

# Use a shortcut that triggers the real platform's confirmation rule.
# A Mac delete shortcut the gate always asks about; the tests using it run as a
# Mac brain (brain_host.as_brain_host), on every runner.
DELETE = "press cmd+delete"


def frame(seq=17, color="white"):
    buf = BytesIO()
    Image.new("RGB", (128, 96), color).save(buf, "JPEG")
    return HEADER.pack(1, 0.5, seq) + buf.getvalue()


async def send(ws, kind, **data):
    await ws.send(json.dumps(dict(type=kind, data=data)))


async def until(ws, kind, **fields):
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            assert event["session"] and event["id"] and event["ts"] >= 0
            data = event["data"]
            if event["type"] == kind and fields.items() <= data.items():
                return data
            assert event["type"] != "computer.commands", event


@asynccontextmanager
async def client(mode="dry-run", **create):
    hub = Hub(Config(provider="fake", decider="fake", stt="fake:search"))
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(
                ws,
                "session.create",
                mode=mode,
                modes=["dry-run", "background", "drive"],
                **create,
            )
            await until(ws, "session.created", brain="skydive/0.1")
            await until(ws, "computer.label.updated", label="Listening")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            yield ws, s


async def ack(ws, c, ok=True):
    await send(
        ws,
        "computer.command.results",
        results=[dict(cmd_id=c["cmd_id"], at=1, ok=ok, error="" if ok else "stale_target")],
    )


def test_streaming_and_audio(monkeypatch):
    ready = asyncio.Event()

    class Planner(FakeProvider):
        async def stream(self, *a, **kw):
            yield "click 4"
            yield " 6\n"
            await ready.wait()
            yield 'done "ok"'

    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: Planner())

    async def run():
        async with client() as (ws, s):
            # Not silence: the brain skips transcribing a silent recording.
            await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 40)
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="search")
            await until(ws, "computer.safety.started")
            await until(ws, "computer.safety.finished", outcome="allow")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["seq"] == 17 and c["target"] == dict(x=4, y=6, display=7)
            await ack(ws, c)
            assert (await until(ws, "clock.report"))["disp"] >= 0
            ready.set()
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", state="done")

    asyncio.run(run())


@pytest.mark.parametrize(
    "bad",
    [
        HEADER.pack(2, 0, 2) + b"x",
        HEADER.pack(2, float("nan"), 2) + b"xx",
        b"\x02\x00",
    ],
    ids=["odd_pcm", "bad_time", "short_header"],
)
def test_rejected_recording_never_transcribes_a_fragment(monkeypatch, bad):
    # Upstream #292 (@Theskr142): the audio after a bad chunk used to be
    # transcribed on its own, as if it were the whole request.
    calls = []

    async def transcribe(self, pcm, rate):
        calls.append(pcm)
        return "search"

    monkeypatch.setattr("skydive.voice.stt.FakeSTT.transcribe", transcribe)

    async def run():
        async with client() as (ws, s):
            # One press, with valid audio both before and after the fault.
            await ws.send(HEADER.pack(2, 0, 1) + b"head")
            await ws.send(bad)
            await until(ws, "error", code="bad_event")
            assert not s.voice.buffer
            await ws.send(HEADER.pack(2, 0, 3) + b"tail")
            await send(ws, "input.audio.end")
            error = await until(ws, "error", code="audio")
            assert "Could not read the audio" in error["message"] and len(error["message"]) <= 40  # macOS overlay
            assert not calls and not s.voice.buffer and not s.tasks.list()

            await ws.send(HEADER.pack(2, 0, 4) + b"next")
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="search")
            assert calls == [b"next"]

    asyncio.run(run())


@pytest.mark.parametrize("reset", ["escape", "live"])
def test_rejected_recording_can_be_abandoned_before_release(reset):
    async def run():
        async with client() as (ws, s):
            await ws.send(HEADER.pack(2, 0, 1) + b"x")
            await until(ws, "error", code="bad_event")
            if reset == "escape":
                await send(ws, "computer.input.nack", scope="escape", cmd_ids=[])
                await until(ws, "computer.label.updated", label="Paused")
            else:
                s.cfg.grounder = ""
                await send(ws, "live.start", provider="fake:fixture")
                await until(ws, "live.state", on=True)
                await send(ws, "live.stop")
                await until(ws, "live.state", on=False)
            await ws.send(HEADER.pack(2, 0, 2) + b"\x00\x10\x00\xf0" * 40)
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="search")

    asyncio.run(run())


def test_nack_stops_pending_and_requires_fresh_frame():
    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="test")
            await until(ws, "computer.commands")
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            await until(ws, "task.updated", state="stopped")
            assert not s.pending and s.job.done()
            await send(ws, "input.text.append", text="retry")
            await until(ws, "computer.label.updated", label="Thinking")
            # The ring stamps frames with SessionClock.now(), which on Windows
            # only ticks every ~15.6 ms: wait one tick so this frame is newer.
            await asyncio.sleep(0.02)
            await ws.send(frame(18))
            assert (await until(ws, "computer.commands"))["cmds"][0]["seq"] == 18

    asyncio.run(run())


def test_held_modifier_runs_without_confirmation_but_delete_asks(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            # Holding keys is not irreversible: no prompt (a prompt would
            # stall here until the 3 s timeout).
            lines = ["hold cmd", "press q", "release cmd"]
            work = asyncio.create_task(s.call("act", lines=lines))
            for line in lines:
                command = (await until(ws, "computer.commands"))["cmds"][0]
                assert command["line"] == line
                await ack(ws, command)
            assert all("denied" not in r for r in await work)
            assert not s.held
            # Deleting still asks, and a no is a no.
            work = asyncio.create_task(s.call("act", lines=[DELETE]))
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]

    asyncio.run(run())


def test_confirmations_off_never_asks():
    async def run():
        async with client("background", confirmations=False) as (ws, s):
            assert s.confirmations is False and s.capture_mode == "screen"
            work = asyncio.create_task(s.call("act", lines=[DELETE]))
            command = (await until(ws, "computer.commands"))["cmds"][0]
            assert command["line"] == DELETE
            await ack(ws, command)
            assert (await work) == [f"{DELETE} (ok)"]

    asyncio.run(run())


def test_consent_confirmation_and_revocation(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client() as (ws, s):
            with pytest.raises(ValueError):
                await s.call("set_mode", mode="drive")
            await send(ws, "client.state", drive_consent=True)
            await send(ws, "bad")
            await until(ws, "error")
            await s.call("set_mode", mode="drive")
            work = asyncio.create_task(s.call("act", lines=[DELETE]))
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[0]
            work = asyncio.create_task(s.call("act", lines=[DELETE]))
            await until(ws, "confirm.request")
            await send(ws, "client.state", drive_consent=False)
            with pytest.raises(ValueError):
                await work
            await until(ws, "computer.label.updated", label="Paused")
            assert not s.pending

    asyncio.run(run())


def test_drive_consent_omitted_from_planner_hints():
    async def run():
        async with client() as (ws, s):
            await send(ws, "client.state", drive_consent=False, frontmost_app="Notes")
            await asyncio.sleep(0.05)
            hints = "\n".join(s.brain(planning=False).hints)
            assert "drive_consent" not in hints
            assert "Notes" in hints

    asyncio.run(run())


def test_stale_replans(monkeypatch):
    planner = FakeProvider(script=["click 2 3\npress space\n", 'done "new"'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)

    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="test")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await ws.send(frame(18, "red"))
            await ack(ws, c, False)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["seq"] == 18 and c["line"] == 'done "new"'
            await ack(ws, c)
            await until(ws, "task.updated", state="done")

    asyncio.run(run())


def test_wire_gate_honors_risk_check_off_in_dry_run_only():
    decider = FakeDecider({"risk": 4})
    s = Session(Config(decider="fake", risk_check="off"))
    try:
        s.cmd_id = "c_test"
        assert s.mode == "dry-run"
        gate = WireGate(s, decider)
        assert gate.mode == "off"
        verdict = asyncio.run(gate.check(parse_line('type "hello"')))
        assert verdict.action == "allow" and decider.calls == []
    finally:
        s.tasks.close()


@pytest.mark.parametrize("mode", ["background", "drive"])
def test_wire_gate_still_asks_in_live_modes_with_risk_check_off(mode):
    # A config file must not turn off the send/delete/pay confirmation when input is real.
    decider = FakeDecider({"risk": 4})
    s = Session(Config(decider="fake", risk_check="off"))
    try:
        s.cmd_id = "c_test"
        s.mode = mode
        gate = WireGate(s, decider)
        assert gate.mode == "mutating" and gate.live
        asked = []

        async def confirm(cmd, verdict):
            asked.append(cmd.raw)
            return False

        gate.confirm = confirm
        verdict = asyncio.run(gate.check(parse_line("click 10 10")))
        assert decider.calls and asked == ["click 10 10"]
        assert verdict.action == "deny" and "not confirmed" in verdict.reason
    finally:
        s.tasks.close()


def test_a_truncated_or_broken_frame_is_refused_and_a_whole_one_keeps_its_full_size():
    # The size check decodes at reduced scale (draft): it must still read the
    # image to its end, so a cut-off or garbled frame never reaches the ring.
    import random

    from skydive.gateway.session import _jpeg_size

    buf = BytesIO()
    rng = random.Random(3)
    im = Image.effect_noise((1440, 900), 60).convert("RGB")
    im.save(buf, "JPEG", quality=80)
    jpeg = buf.getvalue()
    assert _jpeg_size(jpeg) == (1440, 900)
    for cut in (len(jpeg) // 2, len(jpeg) - 16):
        with pytest.raises(OSError):
            _jpeg_size(jpeg[:cut])
    s = Session(Config())
    try:
        s.media(frame())
        with pytest.raises(OSError):
            s.media(HEADER.pack(1, 0.5, 18) + jpeg[: len(jpeg) // 2])
        assert s.ring.newest().seq == 17 and (s.ring.newest().width, s.ring.newest().height) == (128, 96)
    finally:
        s.tasks.close()

    def full_decode_refuses(data: bytes) -> bool:
        try:
            with Image.open(BytesIO(data), formats=["JPEG"]) as im:
                im.load()
        except OSError:
            return True
        return False

    # Garbled frames: refused exactly when a full-size decode refuses them.
    for _ in range(12):
        garbled = bytearray(jpeg)
        for _ in range(64):
            garbled[rng.randrange(600, len(garbled) - 4)] = rng.randrange(256)
        try:
            _jpeg_size(bytes(garbled))
            refused = False
        except OSError:
            refused = True
        assert refused == full_decode_refuses(bytes(garbled))


def test_region_freshness():
    s = Session(Config())
    s.media(frame())
    old = s.ring.newest()
    cmd = parse_line("click 5 5")
    s.media(frame(18))
    assert not stale(cmd, old, s.ring.newest(), old.t + 2)
    s.media(frame(19, "red"))
    assert not stale(cmd, old, s.ring.newest(), old.t + 1)
    assert stale(cmd, old, s.ring.newest(), old.t + 2)
    s.tasks.close()


def test_brain_rejects_browser_origins_and_bad_handshakes(monkeypatch, tmp_path):
    from pathlib import Path

    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve as listen
    from websockets.exceptions import ConnectionClosedError, InvalidStatus

    from skydive.gateway import hub as server

    async def run():
        ready = asyncio.get_running_loop().create_future()

        @asynccontextmanager
        async def capture_port(*args, **kwargs):
            async with listen(*args, **kwargs) as listener:
                ready.set_result(listener.sockets[0].getsockname()[1])
                yield listener

        monkeypatch.setattr(server, "listen", capture_port)
        monkeypatch.setattr(server, "socket_path", lambda port: Path(directory) / "test.sock")
        task = asyncio.create_task(
            server.serve("127.0.0.1", 0, Config(audit_log=False, data_dir=str(tmp_path)))
        )  # no audit file in the real home, and no prune of its run logs
        try:
            uri = f"ws://127.0.0.1:{await asyncio.wait_for(ready, 5)}/v1/session"
            with pytest.raises(InvalidStatus) as error:
                await connect(uri, origin="https://example.invalid", proxy=None)
            assert error.value.response.status_code == 403
            for bad in (b"{}", '{"type":"session.create","data":null}', "[" * 2000):
                async with connect(uri, proxy=None) as ws:
                    await ws.send(bad)
                    with pytest.raises(ConnectionClosedError):
                        await ws.recv()
                    assert ws.close_code == 1008
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    with socket_dir() as directory:
        asyncio.run(run())


def test_http_auth(monkeypatch):
    import secrets

    import httpx

    monkeypatch.delenv("SKYDIVE_MCP_TOKEN", raising=False)
    with pytest.raises(ValueError, match="SKYDIVE_MCP_TOKEN"):
        build(http=True).streamable_http_app()
    token = secrets.token_hex(32)
    monkeypatch.setenv("SKYDIVE_MCP_TOKEN", token)

    async def run():
        app = build(http=True).streamable_http_app()
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8766") as c,
        ):
            auth = ("Authorization", "Bearer " + token)
            for headers in (
                [],
                [("Authorization", "Bearer wrong")],
                [auth, auth],
                [("Authorization", "Basic " + token)],
                [("Authorization", token)],
                [("Authorization", "Bearer  " + token)],
                [("Authorization", "Bearer " + token + "x")],
            ):
                assert (await c.post("/mcp", headers=headers)).status_code == 401
            listed = await c.post(  # the scheme in any case (RFC 9110), as some clients send it
                "/mcp",
                headers=[("authorization", "bearer " + token), ("Accept", "application/json, text/event-stream")],
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert listed.status_code == 200
            response = await c.post(
                "/mcp",
                headers=[auth, ("Accept", "application/json, text/event-stream")],
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert response.status_code == 200 and "skydive_observe" in response.text

    asyncio.run(run())


def test_sdk_tools():
    async def run():
        async with (
            client() as (ws, s),
            Client(build(s)) as c,
        ):
            tools = (await c.list_tools()).tools
            assert len(tools) == 9 and all(t.description and t.input_schema for t in tools)
            assert (await c.call_tool("skydive_observe", {})).content[1].mime_type == "image/jpeg"
            assert (await c.call_tool("skydive_set_mode", {"mode": "drive"})).is_error
            q = dict(name="ok", kind="predicate", instructions="Ready?")
            assert "probability" in (await c.call_tool("skydive_decide", {"questions": [q]})).content[0].text
            assert "denied" in (await c.call_tool("skydive_act", {"lines": ['type "sudo test"']})).content[0].text
            assert (await c.call_tool("skydive_act", {"lines": ["click 500 500"]})).is_error
            result = await c.call_tool("skydive_run_task", {"text": "hello"})
            key = json.loads(result.content[0].text)["task_id"]
            await until(ws, "computer.commands")
            assert not (await c.call_tool("skydive_stop", {})).is_error
            assert "stopped" in (await c.call_tool("skydive_task_status", {"id": key})).content[0].text
            assert "hello" in (await c.call_tool("skydive_tasks", {})).content[0].text

    asyncio.run(run())


def test_local_observe_uses_capture_settings(monkeypatch):
    from base64 import b64decode

    from skydive.perception.capturer import Capturer
    from skydive.perception.change_gate import downscale
    from skydive.system.types import DisplayGeometry

    screen = Image.new("RGB", (128, 96), "white")
    display = DisplayGeometry(1, 0, 0, 128, 96, 1)

    class Backend:
        name = "synthetic"

        def grab(self, display, max_edge):
            return downscale(screen, max_edge)

    def capture_one(self):
        self.capture_once()
        return self

    monkeypatch.setattr("skydive.perception.displays.pick_display", lambda _: display)
    monkeypatch.setattr("skydive.perception.backends.make_backend", lambda *_: Backend())
    monkeypatch.setattr(Capturer, "start", capture_one)

    async def run():
        cfg = Config(
            fps=1.0,
            max_edge=64,
            jpeg_quality=50,
            change_threshold=4.0,
            heartbeat_s=5.0,
        )
        session = Session(cfg)
        async with Client(build(session)) as client:
            result = await client.call_tool("skydive_observe", {})
        assert not result.is_error
        with Image.open(BytesIO(b64decode(result.content[1].data))) as image:
            assert image.size == (64, 48)
        assert session.capture.fps == cfg.fps
        assert session.capture.jpeg_quality == cfg.jpeg_quality
        assert session.capture.gate.threshold == cfg.change_threshold
        assert session.capture.gate.heartbeat_s == cfg.heartbeat_s

    asyncio.run(run())


def test_fallback_starts_capture_and_simulates(monkeypatch, tmp_path):
    from skydive.interfaces.mcp_server import Bridge
    from skydive.perception.capturer import Capturer
    from skydive.system.types import DisplayGeometry, Frame

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("skydive.interfaces.mcp_server.socket_path", lambda _: "unused")
    monkeypatch.setattr("skydive.interfaces.mcp_server.load_config", lambda: Config(provider="fake", decider="fake"))
    display = DisplayGeometry(1, 0, 0, 128, 96, 1)
    monkeypatch.setattr("skydive.perception.displays.pick_display", lambda _: display)
    monkeypatch.setattr("skydive.perception.backends.make_backend", lambda *_: None)

    def fake_start(self):
        self.ring.push(Frame(frame()[13:], 128, 96, 0, display=display))
        return self

    monkeypatch.setattr(Capturer, "start", fake_start)

    async def run():
        bridge = Bridge()
        try:
            assert (await bridge.call("observe"))["mode"] == "dry-run"
            assert "simulated" in (await bridge.call("act", lines=["click 2 3"]))[0]
            for mode in ("background", "drive"):
                with pytest.raises(ValueError):
                    await bridge.call("set_mode", mode=mode)
        finally:
            await bridge.close()

    asyncio.run(run())


def test_confirmation_approval_and_task_events(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    # A background task needs a non-scripted planner (fake: runs in dry-run only),
    # so stand one in under a real-looking spec.
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: FakeProvider())
    monkeypatch.setenv(
        "OPENROUTER_API_KEY", "test-key"
    )  # stand-in planner: no real key, but a task's start checks that one is set (missing_key)

    async def run():
        async with client("background") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            work = asyncio.create_task(s.call("act", lines=[DELETE]))
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["mode"] == "background" and c["frame_seq"] == 17
            await ack(ws, c)
            assert (await work) == [f"{DELETE} (ok)"]
            task = s.tasks.add("one")
            await send(ws, "task.dismiss", task_id=task.id)
            await until(ws, "task.updated", state="stopped")
            await send(ws, "task.activate", task_id=task.id)
            await until(ws, "task.updated", state="active")
            await until(ws, "computer.commands")
            await send(ws, "task.finish", task_id=task.id)
            await until(ws, "task.updated", state="done")

    asyncio.run(run())


def test_malformed_media_does_not_end_session():
    async def run():
        async with client() as (ws, s):
            for bad in (
                b"bad",
                HEADER.pack(1, float("nan"), 18) + frame(18)[HEADER.size :],
                '{"type":"client.state","data":{"held":null}}',
                '{"type":"client.state","data":[]}',
                "[" * 2000 + "]" * 2000,
                frame(16),
                HEADER.pack(2, 1, 2) + b"x",
                HEADER.pack(1, 1, 18) + b"bad",
            ):
                await ws.send(bad)
                await until(ws, "error", code="bad_event")
            await ws.send(frame(18))
            await send(ws, "input.text.append", text="continue")
            assert (await until(ws, "computer.commands"))["cmds"][0]["seq"] == 18

    asyncio.run(run())


def test_inspect_overlay_and_say():
    async def run():
        async with client() as (ws, s):
            result = asyncio.create_task(s.call("act", lines=["inspect 1 2 30 40", 'say "look"']))
            ink = await until(ws, "ink.draw", shape="rect")
            assert ink["params"]["w"] == 30
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "say", text="look")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            assert len(await result) == 2

    asyncio.run(run())


def test_port_probes_do_not_log_handshake_tracebacks(monkeypatch, tmp_path):
    """The app checks the port with a bare connect-and-close; plain HTTP
    clients send Connection: close. Neither is worth a traceback in
    brain.log. Since websockets 17 no failed handshake logs an error, a
    malformed request included; its traceback is still there at debug level."""
    import logging
    from pathlib import Path

    from websockets.asyncio.server import serve as listen

    from skydive.gateway import hub as server

    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Keep()
    log = server.ws_logger()
    level = log.level
    log.addHandler(handler)

    async def run():
        ready = asyncio.get_running_loop().create_future()

        @asynccontextmanager
        async def capture_port(*args, **kwargs):
            async with listen(*args, **kwargs) as listener:
                ready.set_result(listener.sockets[0].getsockname()[1])
                yield listener

        monkeypatch.setattr(server, "listen", capture_port)
        monkeypatch.setattr(server, "socket_path", lambda port: Path(directory) / "test.sock")
        task = asyncio.create_task(
            server.serve("127.0.0.1", 0, Config(audit_log=False, data_dir=str(tmp_path)))
        )  # no audit file in the real home, and no prune of its run logs
        try:
            port = await asyncio.wait_for(ready, 5)

            async def send(data: bytes) -> None:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                if data:
                    writer.write(data)
                    await writer.drain()
                    await reader.read(100)
                writer.close()
                await writer.wait_closed()

            await send(b"")  # BrainProcess.listening: connect, close
            await send(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            await asyncio.sleep(0.2)
            assert [r.getMessage() for r in records] == []
            await send(b"NOT HTTP\r\n\r\n")  # a broken client, not a probe
            await asyncio.sleep(0.2)
            assert [r.getMessage() for r in records] == []
            log.setLevel(logging.DEBUG)  # websockets reads the level per connection
            await send(b"NOT HTTP\r\n\r\n")
            broken: list[logging.LogRecord] = []
            for _ in range(50):
                broken = [r for r in records if r.getMessage() == "! no valid HTTP request"]
                if broken:
                    break
                await asyncio.sleep(0.02)
            assert broken and broken[0].exc_info is not None
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    try:
        with socket_dir() as directory:
            asyncio.run(run())
    finally:
        log.removeHandler(handler)
        log.setLevel(level)


@pytest.mark.parametrize(
    "stt, label",
    [
        ("openai:gpt-4o-mini-transcribe", "OpenAI"),
        ("groq:whisper-large-v3-turbo", "Groq"),
        ("gemini:gemini-3.5-flash-lite", "Gemini"),
        ("deepseek:asr", "DeepSeek"),
    ],
)
def test_missing_speech_key_names_the_configured_vendor(monkeypatch, stt, label):
    async def run():
        async with client() as (ws, s):
            s.cfg.stt = stt
            monkeypatch.setattr(Config, "api_key", lambda self, vendor: None)
            # Not silence: the brain never transcribes a silent recording.
            await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 40)
            await send(ws, "input.audio.end")
            message = (await until(ws, "error", code="audio"))["message"]
            assert message.startswith(f"No key for {label} speech to text.") and message.endswith(
                "pick on-device speech in Settings > Voice."
            )

    asyncio.run(run())


def test_push_to_talk_over_the_cap_says_so_and_sends_nothing(monkeypatch):
    """Past 120 s (DeepSeek's cap, and the most the brain keeps) push to talk
    used to answer every extra chunk with "Invalid event or busy session".
    Now the rest is dropped quietly, the end says so plainly, and no audio
    leaves the Mac."""
    from skydive.voice import stt as stt_mod

    sent = []
    monkeypatch.setattr(stt_mod, "client", lambda *_a, **_k: sent.append(1))  # any request would land here

    async def run():
        async with client() as (ws, s):
            s.cfg.stt = "deepseek:asr"
            monkeypatch.setattr(Config, "api_key", lambda self, vendor: "test-key" if vendor == "deepseek" else None)
            # 121 s at 24 kHz, 16-bit mono: audible, sent in chunks like the app does.
            chunk = b"\x00\x10\x00\xf0" * 12000  # 1 s
            for i in range(121):
                await ws.send(HEADER.pack(2, i * 1000, i + 1) + chunk)
            await send(ws, "input.audio.end")
            message = (await until(ws, "error", code="audio"))["message"]
            assert message == "Over 120 s of speech, so nothing was sent. Say it in shorter parts, or type it."
            # The next push to talk works again.
            assert not s.voice.overflow and not s.voice.buffer

    asyncio.run(run())
    assert sent == []


@pytest.mark.parametrize("display", [{}, 1, {"id": True}, {"id": -1}, {"id": 2**32}])
def test_session_create_rejects_malformed_displays(display):
    async def run():
        session = Session(Config())
        try:
            with pytest.raises(ValueError):
                await session.create({"modes": ["dry-run"], "displays": [display]})
        finally:
            await session.close()

    asyncio.run(run())
