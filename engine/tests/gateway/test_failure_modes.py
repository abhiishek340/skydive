"""Failure modes end with a clear outcome the user can see: an error event in
plain words, the task stopped with its reason, the label back to Listening
and the session still taking work. Never a hang, a silent drop, a traceback
or a stuck "Working". Each test drives the real gateway over a real
WebSocket (gateway_client.py); model services are raw HTTP servers on
loopback that fail on purpose."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest
from brain_host import as_brain_host
from gateway_client import (
    HANG,
    FakeModelServer,
    delta,
    gateway,
    hang,
    http_status,
    sse,
)

from skydive.gateway import session as session_mod
from skydive.gateway import wire
from skydive.models.providers import _http
from skydive.models.providers.fake import FakeProvider
from skydive.system.config import Config


def planner(script: str | list[str]):
    """Patch the session's planner to a scripted one (no HTTP)."""
    return patch("skydive.gateway.session.get_provider", lambda *a, **k: FakeProvider(script=script))


async def still_usable(connect, cfg_script: str = 'done "ok"\n') -> None:
    """A new task on a new connection runs to done: nothing was left stuck."""
    with planner(cfg_script):
        c = await connect()
        await c.send("input.text.append", text="check the report")
        view = await c.ended()
        assert view["state"] == "done", view


def assert_idle(c) -> None:
    s = c.session
    assert not s.turn_busy() and s.status == "Listening" and not s.pending, (s.status, list(s.pending))


# --------------------------------------------- 1. the model service fails


MODEL_FAILURES = [
    ("unreachable", None, "Task failed: could not reach the model service"),
    ("no answer", hang, "Task failed: the model service stopped answering (timed out)"),
    (
        "bad key",
        http_status(401, '{"error": {"message": "Incorrect key", "code": "invalid_api_key"}}'),
        "Task failed: the model service refused the API key; check it in Settings > Models (HTTP 401",
    ),
    (
        "rate limited",
        http_status(429, '{"error": {"message": "Rate limit reached", "code": "rate_limit"}}'),
        "Task failed: the model service is rate limiting requests",
    ),
    ("server error", http_status(500, "internal"), "Task failed: the model service had a server error"),
    (
        "dropped mid-reply",
        sse([delta("click 1"), delta("0 1")], finish=False),
        "Task failed: the connection to the model service dropped in the middle of its reply",
    ),
    ("stalls mid-reply", sse([delta("click 1"), HANG]), "Task failed: the model service stopped answering"),
    (
        "error event mid-stream",
        sse([delta("cli"), 'data: {"error": {"message": "overloaded"}}\n\n']),
        "Task failed: openai-compatible error: overloaded",
    ),
    ("an HTML page", http_status(200, "<html>proxy login</html>"), "Task failed: the model sent 2 empty replies"),
    ("garbage stream", sse(["data: {not json\n\n", "hello\n\n"]), "Task failed: the model sent 2 empty replies"),
]


@pytest.mark.parametrize("name, behaviour, message", MODEL_FAILURES, ids=[f[0] for f in MODEL_FAILURES])
def test_a_failing_model_service_ends_the_task_in_plain_words(monkeypatch, tmp_path, name, behaviour, message):
    monkeypatch.setattr(_http, "_clients", {})
    monkeypatch.setattr(_http, "DEFAULT_TIMEOUT", httpx.Timeout(connect=1.0, read=0.8, write=1.0, pool=1.0))

    async def run():
        server = None
        url = "http://127.0.0.1:9/v1"  # discard port: nothing listens
        if behaviour is not None:
            server = await FakeModelServer(behaviour).__aenter__()
            url = server.url
        cfg = Config(
            provider="openai-compatible:m",
            decider="fake",
            base_urls={"openai-compatible": url},
            data_dir=str(tmp_path),
            max_seconds=10,
        )
        try:
            async with gateway(cfg) as connect:
                c = await connect()
                await c.send("input.text.append", text="draft the report")
                view = await c.ended()
                errors = c.of("error")
                assert len(errors) == 1 and errors[0]["code"] == "error", errors
                assert errors[0]["message"].startswith(message), errors[0]["message"]
                assert "Traceback" not in errors[0]["message"]
                assert view["state"] == "stopped" and view["ending"]["reason"] == errors[0]["message"]
                assert_idle(c)
                # The same session takes the next request (it fails the same way, and ends).
                await c.send("input.text.append", text="draft it again")
                assert (await c.ended(task_id=2))["state"] == "stopped"
                assert_idle(c)
        finally:
            if server is not None:
                await server.__aexit__()

    asyncio.run(run())


# ------------------------------------------- 2. the safety model fails


def decider_cfg(tmp_path, url: str) -> Config:
    return Config(
        provider="fake",
        decider="structured:openai-compatible:m",
        base_urls={"openai-compatible": url},
        data_dir=str(tmp_path),
        max_seconds=10,
    )


@pytest.mark.parametrize(
    "behaviour, why",
    [
        (None, "the safety model could not be reached, so SkyDive asks"),
        (sse([delta("not json at all")]), "the safety model's answer was unusable, so SkyDive asks"),
        (http_status(500, "boom"), "the safety model's answer was unusable, so SkyDive asks"),
    ],
    ids=["unreachable", "malformed", "server error"],
)
def test_a_failing_safety_model_asks_and_says_why(monkeypatch, tmp_path, behaviour, why):
    monkeypatch.setattr(_http, "_clients", {})

    async def run():
        server = await FakeModelServer(behaviour).__aenter__() if behaviour is not None else None
        url = server.url if server is not None else "http://127.0.0.1:9/v1"
        try:
            with planner('click 10 10\ndone "ok"\n'):
                async with gateway(decider_cfg(tmp_path, url)) as connect:
                    c = await connect(mode="background")
                    c.session.target_app = "App"  # a scripted planner acts only for one declared app
                    await c.send("input.text.append", text="clear the draft")
                    ask = await c.wait("confirm.request")
                    assert ask["summary"] == f"click 10 10 — {why}", ask["summary"]
                    await c.send("confirm.reply", confirm_id=ask["confirm_id"], approved=False)
                    view = await c.ended()
                    assert not c.of("computer.commands"), "a declined line never reaches the client"
                    assert view["ending"]["reason"] == "Task stopped: you declined click 10 10"
                    assert c.of("error")[-1]["message"] == "Task stopped: you declined click 10 10"
                    assert_idle(c)
        finally:
            if server is not None:
                await server.__aexit__()

    asyncio.run(run())


# ------------------------------ 3. the client goes away and comes back


class Blocking(FakeProvider):
    """Writes its script, then never finishes the reply."""

    cancelled = 0

    async def stream(self, *a, **k):
        try:
            yield self.scripts[0]
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            Blocking.cancelled += 1
            raise


@pytest.mark.parametrize(
    "script, waits_on",
    [
        ('say "thinking"\n', "say"),  # mid model reply
        ("click 10 10\n", "computer.commands"),  # waiting for the client's acknowledgement
        ("press cmd+delete\n", "confirm.request"),  # waiting for the user's answer
    ],
    ids=["mid-reply", "awaiting ack", "awaiting confirmation"],
)
def test_a_client_that_disconnects_mid_task_leaves_nothing_running(monkeypatch, tmp_path, script, waits_on):
    as_brain_host(monkeypatch, "macos")
    Blocking.cancelled = 0
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        async with gateway(cfg) as connect:
            with patch("skydive.gateway.session.get_provider", lambda *a, **k: Blocking(script=script)):
                c = await connect(mode="background")
                c.session.target_app = "App"
                c.ack = False
                await c.send("input.text.append", text="draft the report")
                await c.wait(waits_on)
                s = c.session
                await c.close()
                async with asyncio.timeout(3):
                    while c.hub.sessions or not s.closed or (s.job is not None and not s.job.done()):
                        await asyncio.sleep(0.02)
            assert Blocking.cancelled == 1, "the model stream was not closed"
            assert not s.pending and not s.turn_busy()
            assert s.task_service.endings[1]["status"] == "stopped"
            await still_usable(connect)

    asyncio.run(run())


def test_a_restarted_brain_takes_the_reconnecting_client(tmp_path):
    # The brain process is replaced: the old hub (and its sessions) is gone,
    # and a client that reconnects to the new one gets a fresh session.
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        with patch("skydive.gateway.session.get_provider", lambda *a, **k: Blocking(script='say "hi"\n')):
            async with gateway(cfg) as connect:
                c = await connect()
                await c.send("input.text.append", text="draft the report")
                await c.wait("say")
                old = c.session
        # Served no more: the brain's session closed with its task stopped.
        assert old.closed and old.job is not None and old.job.done()
        assert old.task_service.endings[1]["status"] == "stopped"
        async with gateway(cfg) as connect:
            await still_usable(connect)

    asyncio.run(run())


# --------------------------------------- 4. acknowledgements go wrong


def test_a_client_that_never_acknowledges_stops_the_task_and_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(wire, "ACK_TIMEOUT_S", 0.3)
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg) as connect:
                c = await connect()
                c.ack = False
                await c.send("input.text.append", text="draft the report")
                view = await c.ended()
                reason = "Task stopped: the app did not confirm that it ran click 10 10 (no reply in 0 s)"
                assert view["ending"]["reason"] == reason
                assert c.of("error")[-1] == {"code": "stopped", "message": reason}
                assert len(c.of("computer.commands")) == 1, "nothing after the unacknowledged line"
                assert_idle(c)
                # An instant command in the same session says it in words too.
                await c.send("input.text.append", text="scroll down")
                assert (await c.ended(task_id=2))["state"] == "stopped"
                assert c.of("error")[-1]["message"] == "“scroll down” did not run: the app did not answer in time"

    asyncio.run(run())


def test_a_confirmation_nobody_answers_stops_the_task_and_says_so(monkeypatch, tmp_path):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr(wire, "CONFIRM_TIMEOUT_S", 0.3)
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        with planner('press cmd+delete\ndone "ok"\n'):
            async with gateway(cfg) as connect:
                c = await connect(mode="background")
                c.session.target_app = "App"
                await c.send("input.text.append", text="clear the draft")
                assert (await c.wait("confirm.request"))["countdown_s"] == 0.3
                view = await c.ended()
                assert view["ending"]["reason"] == "Task stopped: nobody answered the confirmation for press cmd+delete"
                assert not c.of("computer.commands")
                assert_idle(c)

    asyncio.run(run())


def test_duplicate_early_and_stale_acknowledgements_are_ignored(tmp_path):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        with planner('click 10 10\nclick 20 20\ndone "ok"\n'):
            async with gateway(cfg) as connect:
                c = await connect()
                c.ack = False
                result = "computer.command.results"
                # Before any command: an acknowledgement for one that does not exist yet.
                await c.send(result, results=[dict(cmd_id="c_000000000001", at=1, ok=False, error="early")])
                await c.send("input.text.append", text="draft the report")
                answered = 0
                async with asyncio.timeout(8):
                    while not [v for v in c.of("task.updated", task_id=1) if v["state"] in ("done", "stopped")]:
                        cmds = c.of("computer.commands")
                        for item in cmds[answered:]:
                            cid = item["cmds"][0]["cmd_id"]
                            await c.send(result, results=[dict(cmd_id="c_000000000000", at=1, ok=False, error="x")])
                            await c.send(
                                result,
                                results=[dict(cmd_id=cid, at=1, ok=True), dict(cmd_id=cid, at=1, ok=False, error="d")],
                            )
                            await c.send(result, results=[dict(cmd_id=cid, at=1, ok=False, error="late")])
                        answered = len(cmds)
                        await asyncio.sleep(0.01)
                view = await c.ended()
                assert view["state"] == "done" and view["ending"]["reason"].startswith(
                    "Dry Run, nothing was done (planned: ok)"
                )
                assert answered == 3 and not c.of("error")

    asyncio.run(run())


# ---------------------------------------- 5. screen frames stop coming


def test_frames_that_stop_mid_task_stop_it_instead_of_acting_blind(monkeypatch, tmp_path):
    monkeypatch.setattr(wire, "FEED_STALL_S", 0.4)
    monkeypatch.setattr(wire, "FEED_GRACE_S", 0.2)
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=20, max_turns=20)

    async def run():
        with planner([f"click {i} {i}\n" for i in range(10, 40)]):
            async with gateway(cfg) as connect:
                c = await connect()
                c.session.ring.newest().t -= 30  # the last picture is 30 s old: capture stopped
                await c.send("input.text.append", text="draft the report")
                view = await c.ended(timeout=10)
                reason = view["ending"]["reason"]
                assert reason.startswith("Task stopped: the screen stopped updating (no new picture for "), reason
                assert reason.endswith("check that SkyDive may still record the screen")
                assert not c.of("computer.commands"), "acted on an old picture"
                assert_idle(c)
                # An instant command refuses too, in the same words.
                await c.send("input.text.append", text="scroll down")
                assert (await c.ended(task_id=2))["state"] == "stopped"
                assert c.of("error")[-1]["message"].startswith("Task failed: the screen stopped updating")
                # Frames come back: the session works again.
                await c.send_frame(2)
                with planner('done "ok"\n'):
                    await c.send("input.text.append", text="check the report")
                    assert (await c.ended(task_id=3))["state"] == "done"

    asyncio.run(run())


def test_no_frame_after_a_stop_fails_the_next_task_in_plain_words(monkeypatch, tmp_path):
    monkeypatch.setattr(session_mod, "FRESH_FRAME_WAIT_S", 0.3)
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg) as connect:
                c = await connect()
                await c.send("computer.input.nack")  # the user took over: the next step needs a new frame
                await c.wait("computer.label.updated", label="Paused")
                await c.send("input.text.append", text="draft the report")
                view = await c.ended()
                message = (
                    "Task failed: no new screen picture arrived after the stop; "
                    "check that SkyDive may still record the screen"
                )
                assert view["ending"]["reason"] == message and c.of("error")[-1]["message"] == message
                assert_idle(c)

    asyncio.run(run())


# ------------------------------------ 8. invalid and hostile client events


HOSTILE = [
    "hello",
    "[1,2]",
    "null",
    "5",
    json.dumps({"type": "input.text.append"}),
    json.dumps({"type": "input.text.append", "data": []}),
    json.dumps({"type": 5, "data": {}}),
    json.dumps({"type": "x.y", "data": {}}),
    "[" * 100000 + "]" * 100000,
    '{"type":"memory.set","data":' + '{"a":' * 50000 + "1" + "}" * 50000 + "}",
    json.dumps({"type": "input.text.append", "data": {"text": 5}}),
    json.dumps({"type": "computer.command.results", "data": {"results": "x"}}),
    json.dumps({"type": "computer.command.results", "data": {"results": [1]}}),
    json.dumps({"type": "client.state", "data": {"held": ["shift"] * 10000}}),
    json.dumps({"type": "confirm.reply", "data": {}}),
    json.dumps({"type": "task.activate", "data": {"task_id": "nope"}}),
    '{"type":"media.frame.meta","data":{"seq":1e999}}',
    b"",
    b"\x01\x00",
    b"\x01" + b"\x00" * 12 + b"notjpeg",
    b"\x02" + b"\x00" * 12 + b"x",
    b"\x09" + b"\x00" * 20,
]


def test_hostile_events_get_an_error_and_the_session_keeps_working(tmp_path):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        async with gateway(cfg) as connect:
            c = await connect()
            for i, msg in enumerate(HOSTILE):
                await c.ws.send(msg)
                error = await c.wait("error", timeout=3)
                assert error == {"code": "bad_event", "message": "Invalid event or busy session"}, (i, error)
                c.events.clear()
            assert c.closed is None and c.session in c.hub.sessions
            # Plain words where the event was fine but not acceptable.
            await c.send("input.text.append", text="x" * (session_mod.MAX_REQUEST_CHARS + 1))
            too_long = await c.wait("error")
            assert too_long["code"] == "bad_event" and too_long["message"].startswith("That request is too long")
            assert not c.of("task.updated"), "an over-long request never becomes a task"
            c.events.clear()
            await c.send("input.text.append", text="   ")
            assert (await c.wait("error"))["message"] == "Nothing to do: the request is empty"
            with planner('done "ok"\n'):
                await c.send("input.text.append", text="check the report")
                assert (await c.ended())["state"] == "done"

    asyncio.run(run())


def test_a_busy_session_says_so_in_words(tmp_path):
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        with patch("skydive.gateway.session.get_provider", lambda *a, **k: Blocking(script='say "hi"\n')):
            async with gateway(cfg) as connect:
                c = await connect()
                await c.send("input.text.append", text="draft the report")
                await c.wait("say")
                await c.send("answer.insert", text="hello")
                error = await c.wait("error")
                assert error == {"code": "bad_event", "message": "Still busy with a task: stop it first"}

    asyncio.run(run())


FUZZ_VALUES = [None, True, 1, -1, 1e308, "x", "", [], {}, [1], ["a"], {"a": 1}, [[1, 2, 3, 4]], [{"x": 1}], 2**70]
FUZZ_KEYS = {
    "media.frame.meta": ["seq", "display", "displays", "captured", "scale", "windows", "region"],
    "ax.elements": ["table", "elements", "frame", "seq", "w", "h"],
    "routines.set": ["routines"],
    "computer.command.results": ["results"],
    "confirm.reply": ["confirm_id", "approved"],
    "client.state": ["held", "drive_consent", "ax_focus"],
    "draw.event": ["kind", "ids", "by"],
    "task.activate": ["task_id"],
    "task.dismiss": ["task_id"],
    "task.finish": ["task_id"],
    "watch.cancel": ["watch_id"],
    "ax.result": ["query_id"],
    "input.text.append": ["text", "replay", "routine_only", "scheduled", "pointer"],
    "memory.set": ["text"],
    "answer.insert": ["text"],
}


def test_random_event_fields_only_ever_fail_as_a_bad_event(tmp_path):
    # The handler fuzzer: every event type with random field values. A
    # failure is one of the errors the receive loop answers with bad_event
    # (session.BAD_EVENT), never anything that would drop the connection.
    import random

    from skydive.gateway.session import BAD_EVENT, Session

    class Socket:
        request = None

        async def send(self, _message):
            pass

    async def run():
        rng = random.Random(1)
        for kind in Session.HANDLERS:
            if kind == "live.start":
                continue  # starts a Live backend: covered by the live tests
            keys = FUZZ_KEYS.get(kind, ["x"])
            for _ in range(25):
                s = Session(Config(provider="fake:demo", decider="local", data_dir=str(tmp_path)), Socket())
                s.target_app, s.capabilities = "App", {"routines"}
                data = {k: rng.choice(FUZZ_VALUES) for k in keys if rng.random() < 0.8}
                try:
                    await s.receive(json.dumps({"type": kind, "data": data}))
                except BAD_EVENT:
                    pass
                finally:
                    await s.close()

    asyncio.run(run())
