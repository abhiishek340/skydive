"""The brain's WebSocket protocol and session lifecycle, driven over a real
socket against spec/skydive-protocol.v1.json: the handshake and its proofs,
session.create in every mode and capability, each client event with good and
bad input, the task lifecycle and its endings, command acknowledgements, the
screen feed, and the owner-only control channel with zero, one and two apps.

Every brain event a test sees is checked against the spec as it arrives."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from unittest.mock import patch

import pytest
from gateway_client import Client, frame, gateway
from jsonschema import Draft202012Validator
from websockets.exceptions import ConnectionClosed
from ws_test_server import socket_dir, ws_endpoint

from skydive.gateway import wire
from skydive.gateway.auth import BRAIN, CLIENT, Authenticator, proof
from skydive.gateway.hub import Hub
from skydive.gateway.session import MAX_QUEUED, MODES
from skydive.models.providers.fake import FakeProvider
from skydive.system.config import Config


def _spec() -> dict:
    for p in Path(__file__).resolve().parents:
        if (p / "spec/skydive-protocol.v1.json").is_file():
            return json.loads((p / "spec/skydive-protocol.v1.json").read_text(encoding="utf-8"))
    raise AssertionError("spec not found")


SPEC = _spec()
VALIDATOR = Draft202012Validator(SPEC)
TOKEN = "c" * 64


def spec_errors(env: dict) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in VALIDATOR.iter_errors(env)]


def nonce(i: int) -> str:
    return f"{i:032x}"


def claim(i: int, token: str = TOKEN) -> dict:
    return {"nonce": nonce(i), "proof": proof(token, CLIENT, nonce(i))}


def planner(script: str | list[str]):
    return patch("skydive.gateway.session.get_provider", lambda *a, **k: FakeProvider(script=script))


class Blocking(FakeProvider):
    """Writes its script, then never finishes the reply."""

    async def stream(self, *a, **k):
        yield self.scripts[0]
        await asyncio.sleep(3600)


def blocking(script: str = 'say "working"\n'):
    return patch("skydive.gateway.session.get_provider", lambda *a, **k: Blocking(script=script))


def cfg(tmp_path, **kw) -> Config:
    base = dict(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)
    base.update(kw)
    return Config(**base)


def assert_spec(c: Client) -> None:
    """Every brain event the client got validates against the spec."""
    for e in c.events:
        assert not spec_errors(e), (e, spec_errors(e))


@asynccontextmanager
async def raw_hub(hub: Hub):
    """A served hub; yields connect() giving a bare websocket."""
    with socket_dir() as tmp:
        async with ws_endpoint(hub.websocket, tmp + "/ws") as connect_to:
            opened = []

            async def connect(path: str = "/v1/session"):
                ws = await connect_to(f"ws://localhost{path}").__aenter__()
                opened.append(ws)
                return ws

            try:
                yield connect
            finally:
                for ws in opened:
                    with suppress(Exception):
                        await ws.close()


async def handshake(ws, data: dict | None = None, raw: str | bytes | None = None):
    """Send a first message; (session.created event, None) or (None, close frame)."""
    await ws.send(raw if raw is not None else json.dumps({"type": "session.create", "data": data}))
    try:
        async with asyncio.timeout(5):
            return json.loads(await ws.recv()), None
    except ConnectionClosed as exc:
        return None, exc.rcvd


BASE = {"mode": "dry-run", "modes": ["dry-run"]}


# ===================================================================== 1. auth


def test_two_authenticated_clients_at_once_each_get_their_own_session_and_proof():
    hub = Hub(Config(provider="fake:demo", decider="local"), Authenticator(TOKEN, required=True))

    async def run():
        async with raw_hub(hub) as connect:
            a, b = await connect(), await connect()
            (ea, ca), (eb, cb) = await asyncio.gather(
                handshake(a, {**BASE, "auth": claim(1)}), handshake(b, {**BASE, "auth": claim(2)})
            )
            assert ca is None and cb is None
            assert ea["data"]["auth"] == {"proof": proof(TOKEN, BRAIN, nonce(1))}
            assert eb["data"]["auth"] == {"proof": proof(TOKEN, BRAIN, nonce(2))}
            assert ea["data"]["session"] != eb["data"]["session"]
            assert len(hub.sessions) == 2
            for e in (ea, eb):
                assert not spec_errors(e)

    asyncio.run(run())


def test_a_proof_replayed_on_a_second_connection_is_refused_even_after_the_first_drops():
    hub = Hub(Config(provider="fake:demo", decider="local"), Authenticator(TOKEN, required=True))

    async def run():
        async with raw_hub(hub) as connect:
            first = await connect()
            ev, closed = await handshake(first, {**BASE, "auth": claim(7)})
            assert ev["type"] == "session.created"
            await first.close()
            async with asyncio.timeout(3):
                while hub.sessions:
                    await asyncio.sleep(0.01)
            again = await connect()
            ev, closed = await handshake(again, {**BASE, "auth": claim(7)})
            assert ev is None and closed.code == 1008 and "replayed" in closed.reason
            assert not hub.sessions

    asyncio.run(run())


def test_a_client_that_drops_reconnects_with_a_new_nonce_and_gets_a_fresh_working_session(tmp_path):
    hub = Hub(cfg(tmp_path), Authenticator(TOKEN, required=True))

    async def run():
        async with raw_hub(hub) as connect:
            first = await connect()
            ev1, _ = await handshake(first, {**BASE, "auth": claim(1)})
            await first.close()
            async with asyncio.timeout(3):
                while hub.sessions:
                    await asyncio.sleep(0.01)
            second = await connect()
            ev2, closed = await handshake(second, {**BASE, "auth": claim(2)})
            assert closed is None and ev2["data"]["session"] != ev1["data"]["session"]
            # The new session takes work.
            c = Client(second, hub)
            await c.send_frame(1)
            with planner('done "ok"\n'):
                await c.send("input.text.append", text="check it")
                assert (await c.ended())["state"] == "done"
            assert_spec(c)

    asyncio.run(run())


@pytest.mark.parametrize(
    "auth_value, words",
    [
        ({"nonce": nonce(1)}, "malformed auth"),
        ({**claim(1), "extra": 1}, "malformed auth"),
        ({"nonce": "AB" * 16, "proof": proof(TOKEN, CLIENT, "AB" * 16)}, "malformed auth"),
        ({"nonce": "ab" * 8, "proof": proof(TOKEN, CLIENT, "ab" * 8)}, "malformed auth"),  # 16 chars: too short
        ({"nonce": nonce(1), "proof": 5}, "malformed auth"),
        ("not-an-object", "malformed auth"),
        ([nonce(1)], "malformed auth"),
        ({"nonce": nonce(1), "proof": proof(TOKEN, BRAIN, nonce(1))}, "wrong session proof"),  # the brain's half
        ({"nonce": nonce(1), "proof": proof(TOKEN, CLIENT, nonce(1)).upper()}, "wrong session proof"),
        ({"nonce": nonce(1), "proof": ""}, "wrong session proof"),
    ],
)
def test_malformed_or_wrong_auth_is_refused_with_1008_and_nothing_else(auth_value, words):
    hub = Hub(Config(provider="fake:demo", decider="local"), Authenticator(TOKEN, required=True))

    async def run():
        async with raw_hub(hub) as connect:
            ev, closed = await handshake(await connect(), {**BASE, "auth": auth_value})
            assert ev is None and closed.code == 1008 and words in closed.reason, closed
            assert not hub.sessions

    asyncio.run(run())


def test_a_wrong_proof_does_not_burn_the_nonce():
    hub = Hub(Config(provider="fake:demo", decider="local"), Authenticator(TOKEN, required=True))

    async def run():
        async with raw_hub(hub) as connect:
            ev, closed = await handshake(await connect(), {**BASE, "auth": claim(3, token="d" * 64)})
            assert ev is None and closed.code == 1008
            ev, closed = await handshake(await connect(), {**BASE, "auth": claim(3)})
            assert closed is None and ev["type"] == "session.created"

    asyncio.run(run())


@pytest.mark.parametrize(
    "first",
    [
        b"\x01binary first",
        "not json",
        "[]",
        '"session.create"',
        json.dumps({"type": "input.text.append", "data": {"text": "hi"}}),
        json.dumps({"type": "session.create", "data": []}),
        json.dumps({"type": "session.create"}),
        json.dumps({"data": BASE}),
        "[" * 100000 + "]" * 100000,
    ],
    ids=["binary", "not-json", "list", "string", "other-event", "data-list", "no-data", "no-type", "deep"],
)
def test_a_first_message_that_is_not_session_create_closes_with_1008(first):
    hub = Hub(Config(provider="fake:demo", decider="local"))

    async def run():
        async with raw_hub(hub) as connect:
            ev, closed = await handshake(await connect(), raw=first)
            assert ev is None and closed.code == 1008
            assert not hub.sessions

    asyncio.run(run())


def test_a_wrong_path_is_closed_before_anything_is_read():
    hub = Hub(Config(provider="fake:demo", decider="local"))

    async def run():
        async with raw_hub(hub) as connect:
            ws = await connect("/v2/session")
            with pytest.raises(ConnectionClosed) as info:
                async with asyncio.timeout(3):
                    await ws.recv()
            assert info.value.rcvd.code == 1008 and "expected /v1/session" in info.value.rcvd.reason

    asyncio.run(run())


def test_a_client_that_never_sends_session_create_is_dropped(monkeypatch):
    import skydive.gateway.hub as hub_mod

    real = asyncio.wait_for
    monkeypatch.setattr(hub_mod.asyncio, "wait_for", lambda aw, t: real(aw, 0.2 if t == 10 else t))
    hub = Hub(Config(provider="fake:demo", decider="local"))

    async def run():
        async with raw_hub(hub) as connect:
            ws = await connect()
            with pytest.raises(ConnectionClosed) as info:
                async with asyncio.timeout(3):
                    await ws.recv()
            assert info.value.rcvd.code == 1008

    asyncio.run(run())


# ========================================================== 2. session.create


def _create_outcome(data: dict, **cfg_kw):
    hub = Hub(Config(provider="fake:demo", decider="local", **cfg_kw))

    async def run():
        async with raw_hub(hub) as connect:
            return await handshake(await connect(), data)

    return asyncio.run(run())


MODE_LIST = sorted(MODES)


@pytest.mark.parametrize("mode", MODE_LIST)
@pytest.mark.parametrize("offered", [[], ["dry-run"], MODE_LIST])
@pytest.mark.parametrize("consent", [None, False, True])
def test_session_create_in_every_mode_and_offer(mode, offered, consent):
    data = {"mode": mode, "modes": offered}
    if consent is not None:
        data["drive_consent"] = consent
    ev, closed = _create_outcome(data)
    ok = mode == "dry-run" or (mode in offered and (mode != "drive" or consent is True))
    if ok:
        assert closed is None and ev["type"] == "session.created", closed
        assert not spec_errors(ev)
    else:
        assert ev is None and closed.code == 1008, ev


@pytest.mark.parametrize(
    "caps, never_touch, sent_routines, sent_never_touch",
    [
        ([], [], False, False),
        (["routines"], [], True, False),
        (["never_touch"], [], False, False),  # nothing to send
        (["never_touch", "routines", "draw", "receipts"], ["1Password"], True, True),
        (["future.capability", 7, None], [], False, False),  # unknown ones are ignored
    ],
)
def test_session_created_reports_what_the_capabilities_ask_for(caps, never_touch, sent_routines, sent_never_touch):
    ev, closed = _create_outcome({**BASE, "capabilities": caps}, never_touch=never_touch)
    assert closed is None, closed
    data = ev["data"]
    assert data.get("routines", False) is sent_routines
    assert ("never_touch" in data) is sent_never_touch
    if sent_never_touch:
        assert data["never_touch"] == never_touch


@pytest.mark.parametrize(
    "extra, refused",
    [
        ({}, "cannot black out never-touch apps"),  # whole screen, client cannot mask
        ({"capabilities": ["never_touch"]}, None),
        ({"target_app": "1Password", "capture": "app"}, "shared app is on the never-touch list"),
        ({"target_app": "1Password 7", "capture": "app", "capabilities": ["never_touch"]}, "never-touch"),
        ({"target_app": "Notes", "capture": "app"}, None),
        ({"target_app": "Notes"}, None),  # older client: a target means app capture
        ({"target_app": "Notes", "capture": "screen"}, "cannot black out"),
    ],
)
def test_never_touch_on_create(extra, refused):
    ev, closed = _create_outcome({**BASE, **extra}, never_touch=["1Password"])
    if refused is None:
        assert closed is None and ev["type"] == "session.created", closed
    else:
        assert ev is None and closed.code == 1008 and closed.reason.startswith("never touch:"), closed
        assert refused in closed.reason


@pytest.mark.parametrize(
    "extra",
    [
        {"displays": "1"},
        {"displays": [{"id": True}]},
        {"displays": [{"id": -1}]},
        {"displays": [{"id": 2**32}]},
        {"displays": [{"id": 1.0}]},
        {"displays": [{}]},
        {"displays": [1]},
        {"modes": "drive"},
        {"modes": None},
        {"mode": "turbo"},
        {"mode": ["dry-run"]},
        {"mode": None},
        {"capture": "window"},
        {"platform": "amiga"},
        {"target_app": 5},
        {"target_app": "Notes\nrm -rf"},
        {"target_app": "x" * 257},
        {"capabilities": "routines"},
    ],
)
def test_session_create_with_an_invalid_field_is_refused_with_1008(extra):
    ev, closed = _create_outcome({**BASE, **extra})
    assert ev is None and closed is not None and closed.code == 1008, (extra, ev)


def test_session_create_takes_every_valid_optional_field():
    data = {
        **BASE,
        "client": "Tests/1",
        "displays": [{"id": 1, "width_pt": 1512, "height_pt": 982, "scale": 2, "origin": [0, 0]}],
        "input_backend": "dry-run",
        "target_app": None,
        "capabilities": SPEC["x-capabilities"],
        "drive_consent": False,
        "capture": "screen",
        "confirmations": False,
        "platform": "linux",
        "app_notes": False,
    }
    assert not spec_errors({"type": "session.create", "data": data})
    ev, closed = _create_outcome(data)
    assert closed is None and not spec_errors(ev)


# ============================================================ 3. task endings


class Failing(FakeProvider):
    async def stream(self, *a, **k):
        raise RuntimeError("the model broke")
        yield ""  # pragma: no cover


def _provider(p):
    return patch("skydive.gateway.session.get_provider", lambda *a, **k: p)


ENDINGS = [
    # status, cfg overrides, provider, how the client ends it, reason check, error code (None: no error event)
    ("done", {}, FakeProvider(script='done "ok"\n'), None, lambda r: r == "Ok", None),
    (
        "asked",
        {},
        FakeProvider(script='say "Which file do you mean?"\n'),
        None,
        lambda r: r == "Which file do you mean?",
        None,
    ),
    (
        "max_turns",
        {"max_turns": 2},
        FakeProvider(script=["click 10 10\n", "click 20 20\n", "click 30 30\n"]),
        None,
        lambda r: r == "Used all 2 turns without finishing",
        "max_turns",
    ),
    (
        "stuck",
        {"max_turns": 10},
        FakeProvider(script="click 10 10\n"),
        None,
        lambda r: r.startswith("The same actions kept repeating: click 10 10"),
        "stuck",
    ),
    (
        "unverified",
        {"max_turns": 1, "_connect": {"mode": "background", "target_app": "App"}},
        FakeProvider(script='click 10 10\ndone "clicked"\n'),
        None,
        lambda r: r.startswith("The model said done, but its last action changed nothing"),
        "unverified",
    ),
    (
        "timeout",
        {"max_seconds": 0.6},
        Blocking(script='say "hm"\n'),
        None,
        lambda r: r == "Hit the time limit",
        "timeout",
    ),
    ("error", {}, Failing(), None, lambda r: "the model broke" in r, "error"),
    ("stopped", {}, Blocking(script='say "hm"\n'), "escape", lambda r: r == "Stopped by you", None),
    ("stopped", {}, Blocking(script='say "hm"\n'), "user-input", lambda r: r == "Stopped by you", None),
]


@pytest.mark.parametrize(
    "status, overrides, provider, nack, reason_ok, code",
    ENDINGS,
    ids=[f"{e[0]}-{e[3] or 'self'}" for e in ENDINGS],
)
def test_every_ending_status_reaches_the_client_with_a_reason(
    tmp_path, status, overrides, provider, nack, reason_ok, code
):
    overrides = dict(overrides)
    create = overrides.pop("_connect", {})

    async def run():
        with _provider(provider):
            async with gateway(cfg(tmp_path, **overrides)) as connect:
                c = await connect(**create)
                await c.send("input.text.append", text="draft the report")
                if nack:
                    await c.wait("say")
                    await c.send("computer.input.nack", scope=nack, cmd_ids=[], released=[])
                    async with asyncio.timeout(5):
                        while not c.of("task.updated", task_id=1, state="stopped"):
                            await asyncio.sleep(0.02)
                    view = c.of("task.updated", task_id=1)[-1]
                    assert c.of("computer.label.updated")[-1]["label"] == "Paused"
                else:
                    view = await c.ended()
                ending = view["ending"]
                assert ending["status"] == status, view
                assert reason_ok(ending["reason"]), ending["reason"]
                assert view["state"] == ("done" if status in ("done", "asked") else "stopped")
                errors = c.of("error")
                if code is None:
                    assert not errors, errors
                else:
                    assert [e["code"] for e in errors] == [code], errors
                    assert errors[0]["message"] == ending["reason"]
                assert not c.session.turn_busy() and not c.session.pending
                assert_spec(c)

    asyncio.run(run())


# ======================================================== 4. task lifecycle


def states(c: Client, task_id: int) -> list[str]:
    return [v["state"] for v in c.of("task.updated", task_id=task_id)]


def test_task_updated_order_for_a_queue_of_requests(tmp_path):
    async def run():
        with planner(['say "a"\nwait 300\ndone "one"\n', 'done "two"\n']):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await c.send("input.text.append", text="first")
                await c.wait("say")
                for text in ("second", "third", "fourth"):
                    await c.send("input.text.append", text=text)
                for task_id in (2, 3, 4):
                    await c.ended(task_id=task_id)
                assert states(c, 1) == ["active", "done"]
                for task_id in (2, 3, 4):
                    assert states(c, task_id) == ["queued", "active", "done"], (task_id, states(c, task_id))
                # Each task's end is told before the next one starts.
                order = [(e["data"]["task_id"], e["data"]["state"]) for e in c.events if e["type"] == "task.updated"]
                ends = [order.index((i, "done")) for i in (1, 2, 3, 4)]
                starts = [order.index((i, "active")) for i in (2, 3, 4)]
                assert all(e < s for e, s in zip(ends, starts, strict=False)), order
                assert_spec(c)

    asyncio.run(run())


def test_the_queue_refuses_one_more_than_max_queued_and_keeps_the_rest(tmp_path):
    async def run():
        with blocking():
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await c.send("input.text.append", text="first")
                await c.wait("say")
                for i in range(MAX_QUEUED + 1):
                    await c.send("input.text.append", text=f"later {i}")
                err = await c.wait("error")
                assert err["code"] == "bad_event", err
                assert len(c.session.queue) == MAX_QUEUED
                assert_spec(c)

    asyncio.run(run())


def test_dismissing_the_running_task_stops_it_and_says_dismissed(tmp_path):
    async def run():
        with blocking():
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await c.send("input.text.append", text="draft the report")
                await c.wait("say")
                await c.send("task.dismiss", task_id=1)
                async with asyncio.timeout(5):
                    while not [
                        v
                        for v in c.of("task.updated", task_id=1)
                        if v.get("ending", {}).get("reason") == "Dismissed by you"
                    ]:
                        await asyncio.sleep(0.02)
                assert not c.session.turn_busy()
                assert c.of("task.updated", task_id=1)[-1]["state"] == "stopped"
                assert_spec(c)

    asyncio.run(run())


def test_finishing_the_running_task_marks_it_done_by_the_user(tmp_path):
    async def run():
        with blocking():
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await c.send("input.text.append", text="draft the report")
                await c.wait("say")
                await c.send("task.finish", task_id="1")  # the spec allows a string id
                async with asyncio.timeout(5):
                    while not [
                        v
                        for v in c.of("task.updated", task_id=1)
                        if v.get("ending", {}).get("reason") == "Marked done by you"
                    ]:
                        await asyncio.sleep(0.02)
                last = c.of("task.updated", task_id=1)[-1]
                assert last["state"] == "done" and last["ending"]["status"] == "done"
                assert_spec(c)

    asyncio.run(run())


def test_reactivating_a_finished_task_runs_it_again_under_the_same_id(tmp_path):
    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await c.send("input.text.append", text="check the report")
                await c.ended()
                c.events.clear()
                await c.send("task.activate", task_id=1)
                view = await c.ended()
                assert states(c, 1) == ["active", "done"] and view["ending"]["status"] == "done"
                assert view["origin"] == "user"  # re-activation keeps the origin
                assert not c.of("task.updated", task_id=2)
                assert_spec(c)

    asyncio.run(run())


def test_reactivating_while_busy_stops_the_running_task_first(tmp_path):
    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await c.send("input.text.append", text="check the report")
                await c.ended()
        # A second session: task 1 done, task 2 blocked, re-activate 1.
        with blocking():
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                with planner('done "ok"\n'):
                    await c.send("input.text.append", text="first")
                    await c.ended()
                with blocking():
                    await c.send("input.text.append", text="second")
                    await c.wait("say")
                with planner('done "again"\n'):
                    await c.send("task.activate", task_id=1)
                    await c.wait("computer.label.updated", label="Paused")
                    await asyncio.sleep(0.05)  # Windows' clock ticks every ~16 ms: arrive after the stop
                    await c.send_frame(2)  # after a stop the next action waits for a new picture
                    async with asyncio.timeout(5):
                        while states(c, 1)[-1:] != ["done"] or len(states(c, 1)) < 4:
                            await asyncio.sleep(0.02)
                assert c.of("task.updated", task_id=2)[-1]["ending"]["reason"] == "Stopped by you"
                assert states(c, 1) == ["active", "done", "active", "done"]
                assert_spec(c)

    asyncio.run(run())


@pytest.mark.parametrize("kind", ["task.activate", "task.dismiss", "task.finish"])
@pytest.mark.parametrize("task_id", [99, "abc", None, [1], 1.5, "9" * 5000])
def test_a_task_action_for_an_unknown_or_malformed_id_is_a_bad_event(tmp_path, kind, task_id):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            await c.send(kind, task_id=task_id)
            err = await c.wait("error")
            assert err["code"] == "bad_event"
            assert c.closed is None and c.session in c.hub.sessions
            assert_spec(c)

    asyncio.run(run())


# =========================================================== 5. mode switches


def test_set_mode_is_refused_mid_task_and_the_task_keeps_its_mode(tmp_path):
    async def run():
        with blocking('click 10 10\nsay "x"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect(target_app="App")
                await c.send("input.text.append", text="draft the report")
                await c.wait("say")
                with pytest.raises(ValueError, match="Busy with a task"):
                    await c.session.call("set_mode", mode="guide")
                assert c.session.mode == "dry-run"
                assert c.of("computer.commands")[0]["cmds"][0]["mode"] == "dry-run"

    asyncio.run(run())


def test_drive_needs_consent_by_every_route(tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            with pytest.raises(ValueError, match="consent"):
                await c.session.call("set_mode", mode="drive")
            with pytest.raises(ValueError, match="consent"):
                await c.session.call("run_task", text="do it", mode="drive")
            # A queued request asking for Drive is refused too.
            with pytest.raises(ValueError, match="consent"):
                await c.session.enqueue("do it", "drive")
            # The client grants consent: set_mode drive now holds.
            await c.send("client.state", held=[], pointer={"x": 1, "y": 1}, drive_consent=True)
            async with asyncio.timeout(3):
                while not c.session.consent:
                    await asyncio.sleep(0.01)
            assert await c.session.call("set_mode", mode="drive") == {"mode": "drive"}
            # Revoked: out of Drive at once.
            await c.send("client.state", held=[], pointer={"x": 1, "y": 1}, drive_consent=False)
            async with asyncio.timeout(3):
                while c.session.mode == "drive":
                    await asyncio.sleep(0.01)
            assert c.session.mode == "dry-run"
            # Consent given as a string is not consent.
            await c.send("client.state", held=[], pointer={"x": 1, "y": 1}, drive_consent="true")
            await asyncio.sleep(0.1)
            assert c.session.consent is False

    asyncio.run(run())


def test_a_mode_not_offered_by_the_client_cannot_be_set(tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            ws_modes = ["dry-run"]
            c = await connect()
            c.session.modes = set(ws_modes)
            for mode in ("background", "guide", "drive", "turbo"):
                with pytest.raises(ValueError, match="not available"):
                    await c.session.call("set_mode", mode=mode)

    asyncio.run(run())


def test_a_task_run_in_its_own_mode_gives_the_session_mode_back(tmp_path):
    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await c.session.call("set_mode", mode="background")
                await c.session.call("run_task", text="check the report", mode="dry-run")
                async with asyncio.timeout(5):
                    while c.session.turn_busy():
                        await asyncio.sleep(0.02)
                assert c.session.mode == "background" and c.session.task_mode is None

    asyncio.run(run())


# ====================================================== 6. every client event


C2B_EXAMPLES = [
    (ev, ex)
    for d in SPEC["$defs"].values()
    if d.get("x-direction") == "client-to-brain"
    for ev in d.get("x-events", [])
    if ev not in ("session.create", "live.start")  # the handshake; Live starts a backend (live tests)
    for ex in d.get("examples", [])
]
SPEC_CODES = set(SPEC["$defs"]["Error"]["properties"]["code"]["enum"])


async def send(c: Client, kind: str, data: dict) -> None:
    """Client.send for data that may have a `kind` field (draw.event)."""
    await c.ws.send(json.dumps({"type": kind, "data": data}))


async def barrier(c: Client) -> list[dict]:
    """Wait until the brain has handled everything sent before this; returns
    the error events that came meanwhile. handsfree.start from a client that
    did not declare hands_free always answers handsfree.state off."""
    before = len(c.of("handsfree.state"))
    errors_before = len(c.of("error"))
    await c.send("handsfree.start")
    async with asyncio.timeout(5):
        while len(c.of("handsfree.state")) == before:
            if c.closed is not None:
                raise AssertionError(f"the brain closed the connection: {c.closed!r}")
            c._new.clear()
            await c._new.wait()
    return c.of("error")[errors_before:]


async def still_works(c: Client, seq: int) -> None:
    await asyncio.sleep(0.05)  # Windows' clock ticks every ~16 ms: a frame after any stop is newer
    await c.send_frame(seq)
    with planner('done "ok"\n'):
        before = len(c.of("task.updated"))
        await c.send("input.text.append", text="check the report")
        async with asyncio.timeout(5):
            while not [v for v in c.of("task.updated")[before:] if v["state"] == "done"]:
                c._new.clear()
                await c._new.wait()


@pytest.mark.parametrize("kind, example", C2B_EXAMPLES, ids=[f"{k}-{i}" for i, (k, _) in enumerate(C2B_EXAMPLES)])
def test_every_spec_example_of_a_client_event_is_handled_without_dropping_the_session(tmp_path, kind, example):
    assert not spec_errors({"type": kind, "data": example})

    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect(target_app="App", capabilities=["routines", "draw"])
            await send(c, kind, example)
            errors = await barrier(c)
            for e in errors:
                assert e["code"] in SPEC_CODES
            if kind == "input.text.append" and example.get("routine_only"):
                assert errors and errors[0]["code"] == "bad_event"  # no such routine in this session
            async with asyncio.timeout(5):
                while c.session.turn_busy():
                    await asyncio.sleep(0.02)
            await still_works(c, 50)
            assert_spec(c)

    asyncio.run(run())


C2B_KINDS = sorted({k for k, _ in C2B_EXAMPLES} | {"live.start"})
WRONG_DATA = [None, [], "x", 1, True]


@pytest.mark.parametrize("kind", C2B_KINDS + ["session.create", "no.such.event", "say", "task.updated"])
@pytest.mark.parametrize("data", WRONG_DATA, ids=[repr(d) for d in WRONG_DATA])
def test_data_that_is_not_an_object_is_a_bad_event(tmp_path, kind, data):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            await c.ws.send(json.dumps({"type": kind, "data": data}))
            errors = await barrier(c)
            assert [e["code"] for e in errors] == ["bad_event"], errors
            assert_spec(c)

    asyncio.run(run())


@pytest.mark.parametrize(
    "raw",
    [
        "{}",
        '{"type": "input.text.append"}',
        '{"data": {"text": "x"}}',
        '{"type": 5, "data": {}}',
        '{"type": null, "data": {}}',
        '{"type": ["input.text.append"], "data": {}}',
        "null",
        "[]",
        '"text"',
        "{",
        "NaN",
        '{"type": "input.text.append", "data": {"text": NaN}}',
        "[" * 50000 + "]" * 50000,
        '{"type":"memory.set","data":' + '{"a":' * 5000 + "1" + "}" * 5000 + "}",
    ],
)
def test_an_envelope_that_is_not_one_is_a_bad_event(tmp_path, raw):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            await c.ws.send(raw)
            errors = await barrier(c)
            assert [e["code"] for e in errors] == ["bad_event"], errors
            await still_works(c, 2)
            assert_spec(c)

    asyncio.run(run())


WRONG_TYPES = {
    "input.text.append": [
        {"text": 5},
        {"text": None},
        {"text": ["a"]},
        {"text": "x", "replay": "yes"},
        {"text": "x", "routine_only": 1},
        {"text": "x", "scheduled": True},
    ],
    "computer.command.results": [
        {"results": "c_1"},
        {"results": [1]},
        {"results": [{"ok": True}]},
        {"results": {"cmd_id": "c"}},
        {},
    ],
    "computer.input.nack": [],  # any nack stops: covered by the stop tests
    "confirm.reply": [{"confirm_id": ["a"], "approved": True}, {"approved": True}, {"confirm_id": {}, "approved": 1}],
    "client.state": [{"held": "cmd"}, {"held": [1]}, {"held": ["k"] * 65}, {"held": None}],
    "media.frame.meta": [
        {"seq": "1"},
        {"seq": 1.5},
        {"seq": True},
        {"seq": 1, "display": -1},
        {"seq": 1, "display": "1"},
        {},
    ],
    "memory.set": [{"text": 1}, {"text": "x" * 2001}, {}],
    "answer.insert": [{"text": 1}, {"text": ""}, {"text": "x" * 100000}, {}],
    "draw.event": [
        {"kind": "exploded"},
        {"kind": "cleared", "by": "robot"},
        {"kind": "moved", "ids": "save"},
        {"kind": "moved", "ids": ["a"] * 33},
        {"kind": "moved", "ids": ["bad id!"]},
    ],
    "routines.set": [{"routines": "x"}],
    "ax.result": [{}, {"query_id": []}],
    "ax.elements": [{"table": "t1"}],  # this session has no target app
    "watch.cancel": [{}],
    "task.activate": [{}, {"task_id": {}}],
}


@pytest.mark.parametrize(
    "kind, data",
    [(k, d) for k, ds in WRONG_TYPES.items() for d in ds],
    ids=[f"{k}-{i}" for k, ds in WRONG_TYPES.items() for i, _ in enumerate(ds)],
)
def test_wrong_field_types_get_a_bad_event_and_never_drop_the_session(tmp_path, kind, data):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            await send(c, kind, data)
            errors = await barrier(c)
            assert [e["code"] for e in errors] == ["bad_event"], (kind, data, errors)
            assert not c.of("task.updated"), "a malformed event never starts a task"
            await still_works(c, 2)
            assert_spec(c)

    asyncio.run(run())


@pytest.mark.parametrize(
    "kind, data",
    [
        ("input.text.append", {"text": "y" * 900_000}),
        ("memory.set", {"text": "m" * 900_000}),
        ("client.state", {"held": [], "pointer": {"x": 1, "y": 1}, "frontmost_app": "A" * 900_000}),
        ("computer.command.results", {"results": [{"cmd_id": f"c_{i}", "ok": True, "at": 1} for i in range(20000)]}),
        ("draw.event", {"kind": "cleared", "by": "user", "ids": ["a"] * 100_000}),
        ("routines.set", {"routines": [{"name": f"r{i}", "plan": {}} for i in range(20000)]}),
    ],
    ids=["text", "memory", "client.state", "results", "draw", "routines"],
)
def test_oversized_payloads_under_the_frame_limit_are_handled_quickly(tmp_path, kind, data):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect(capabilities=["routines"])
            await send(c, kind, data)
            errors = await barrier(c)
            for e in errors:
                assert e["code"] == "bad_event" and len(e["message"]) <= 300
            assert not c.of("task.updated"), "an oversized event never starts a task"
            # client.state is kept, but only 1 KB of it reaches a planner hint.
            await still_works(c, 2)
            assert_spec(c)

    asyncio.run(run())


def test_a_message_over_the_frame_limit_closes_with_1009_and_frees_the_session(tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            s = c.session
            await c.send("memory.set", text="m" * (2 << 20))
            async with asyncio.timeout(5):
                while c.closed is None:
                    await asyncio.sleep(0.02)
                while c.hub.sessions:
                    await asyncio.sleep(0.02)
            assert c.ws.close_code == 1009 and s.closed

    asyncio.run(run())


# ===================================================== 7. command acknowledgements


async def first_command(c: Client) -> str:
    return (await c.wait("computer.commands"))["cmds"][0]["cmd_id"]


RESULT = "computer.command.results"


def test_an_ack_for_an_unknown_id_while_idle_is_ignored_silently(tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            await c.send(
                RESULT, results=[dict(cmd_id="c_999999999999", at=1, ok=True), dict(cmd_id="", at=1, ok=False)]
            )
            assert await barrier(c) == []
            await still_works(c, 2)

    asyncio.run(run())


def test_an_ack_that_comes_after_no_ack_ended_the_task_changes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(wire, "ACK_TIMEOUT_S", 0.3)

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                c.ack = False
                await c.send("input.text.append", text="draft the report")
                cid = await first_command(c)
                view = await c.ended()
                assert view["ending"]["status"] == "stopped"
                assert "The app did not answer click 10 10 within 0 s" in view["ending"]["reason"]
                c.events.clear()
                await c.send(RESULT, results=[dict(cmd_id=cid, at=1, ok=True)])  # late
                assert await barrier(c) == []
                assert not c.of("task.updated")
                c.ack = True
                await still_works(c, 2)
                assert_spec(c)

    asyncio.run(run())


@pytest.mark.parametrize(
    "result, words",
    [
        ({"ok": "true"}, "did not answer"),  # ok must be the JSON true
        ({"ok": 1}, "did not answer"),
        (
            {"ok": False, "error": "stale_target"},  # and no new frame comes within 5 s
            "The screen did not update",
        ),
        (
            {"ok": False, "error": "never_touch"},
            "Click 10 10 did not run: it would reach a never-touch app",
        ),
        ({"ok": False, "error": 5}, "Click 10 10 did not run (5)"),
        ({"ok": False, "error": {"x": 1}}, "Click 10 10 did not run"),
        ({"ok": False, "error": "x" * 5000}, "Click 10 10 did not run (xxx"),
    ],
)
def test_a_failed_or_odd_ack_ends_the_task_in_plain_words(tmp_path, result, words):
    async def run():
        with planner(['click 10 10\ndone "ok"\n']):
            async with gateway(cfg(tmp_path, max_turns=3)) as connect:
                c = await connect()
                c.ack = False
                await c.send("input.text.append", text="draft the report")
                cid = await first_command(c)
                await c.send(RESULT, results=[dict(cmd_id=cid, at=1, **result)])
                view = await c.ended()
                assert view["ending"]["status"] == "stopped", view
                assert words in view["ending"]["reason"], view["ending"]["reason"]
                assert len(view["ending"]["reason"]) <= 300
                assert "Traceback" not in view["ending"]["reason"] and "TypeError" not in view["ending"]["reason"]
                assert not c.session.pending
                assert_spec(c)

    asyncio.run(run())


def test_only_a_command_result_acknowledges_a_command(tmp_path):
    """An ax.result or a confirm.reply that names the pending command's id
    must not stand in for its acknowledgement."""

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                c.ack = False
                await c.send("input.text.append", text="draft the report")
                cid = await first_command(c)
                await c.send("ax.result", query_id=cid, ok=True, at=1)
                await c.send("confirm.reply", confirm_id=cid, approved=True)
                await barrier(c)
                assert cid in c.session.pending, "the command was acknowledged by something else"
                assert not c.of("computer.commands")[1:], "the next line ran without an acknowledgement"
                await c.send(RESULT, results=[dict(cmd_id=cid, at=1, ok=True)])
                c.ack = True
                await c.ended()

    asyncio.run(run())


def test_a_confirm_reply_cannot_answer_an_ax_query(tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect(target_app="App")
            query = asyncio.create_task(c.session.ax_query())
            asked = await c.wait("ax.query")
            await c.send("confirm.reply", confirm_id=asked["query_id"], approved=True)
            await barrier(c)
            assert not query.done(), "a confirm.reply answered an ax.query"
            await c.send("ax.result", query_id=asked["query_id"], elements=[], frame=[128, 96])
            assert await asyncio.wait_for(query, 3) == []

    asyncio.run(run())


# ============================================================= 8. the screen feed


def test_frames_out_of_order_or_repeated_are_refused_and_the_newest_is_kept(tmp_path):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            await c.ws.send(frame(5))
            await barrier(c)
            for seq in (3, 5, 0):
                await c.ws.send(frame(seq))
                errors = await barrier(c)
                assert [e["code"] for e in errors] == ["bad_event"], (seq, errors)
            assert c.session.ring.seq == 5
            # Meta for a frame the brain never kept, or before its frame: ignored.
            await c.send("media.frame.meta", seq=4, display=1)
            await c.send("media.frame.meta", seq=99, display=1)
            assert await barrier(c) == []
            await c.ws.send(frame(6))
            assert await barrier(c) == [] and c.session.ring.seq == 6
            await still_works(c, 7)
            assert_spec(c)

    asyncio.run(run())


def test_a_feed_that_stalls_but_sends_one_frame_in_the_grace_keeps_working(monkeypatch, tmp_path):
    monkeypatch.setattr(wire, "FEED_STALL_S", 0.3)
    monkeypatch.setattr(wire, "FEED_GRACE_S", 2.0)

    async def run():
        with planner('click 10 10\ndone "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                c.session.ring.newest().t -= 30
                await c.send("input.text.append", text="draft the report")
                await asyncio.sleep(0.3)
                await c.send_frame(2)  # within the grace
                view = await c.ended()
                assert "stopped updating" not in view.get("ending", {}).get("reason", ""), view

    asyncio.run(run())


# ========================================================= 9. the control channel


@asynccontextmanager
async def control_socket(hub: Hub):
    with socket_dir() as tmp:
        path = tmp + "/ctl.sock"
        server = await asyncio.start_unix_server(hub.control, path)
        async with server:

            async def ask(req: object) -> dict:
                r, w = await asyncio.open_unix_connection(path, limit=16 << 20)
                w.write((req if isinstance(req, bytes) else json.dumps(req).encode()) + b"\n")
                await w.drain()
                line = await asyncio.wait_for(r.readline(), 10)
                w.close()
                return json.loads(line)

            yield ask


OPS = ["observe", "tasks", "task_status", "set_mode", "stop", "run_task", "act", "decide"]


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="unix control socket")
@pytest.mark.parametrize("op", OPS)
def test_control_without_an_app_is_offline(op):
    hub = Hub(Config(provider="fake", decider="fake"))

    async def run():
        async with control_socket(hub) as ask:
            assert await ask({"op": op}) == {"offline": True}

    asyncio.run(run())


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="unix control socket")
@pytest.mark.parametrize("op", OPS)
def test_control_with_two_apps_refuses_every_op(tmp_path, op):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            a, b = await connect(), await connect()
            async with control_socket(a.hub) as ask:
                assert await ask({"op": op}) == {"error": "connect only one app for MCP control"}
            assert not a.of("task.updated") and not b.of("task.updated")

    asyncio.run(run())


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="unix control socket")
def test_control_with_one_app_runs_every_op(tmp_path):
    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                async with control_socket(c.hub) as ask:
                    seen = await ask({"op": "observe"})
                    v = seen["value"]
                    assert v["seq"] == 1 and v["label"] == "Listening" and v["mode"] == "dry-run" and v["tasks"] == []
                    assert v["jpeg"]
                    assert await ask({"op": "set_mode", "mode": "background"}) == {"value": {"mode": "background"}}
                    assert await ask({"op": "set_mode", "mode": "drive"}) == {
                        "error": "Drive mode needs your consent: turn it on in the app"
                    }
                    assert await ask({"op": "set_mode", "mode": "dry-run"}) == {"value": {"mode": "dry-run"}}
                    started = await ask(
                        {"op": "run_task", "text": "check the report", "decider": "fake", "provider": "openai:gpt"}
                    )
                    assert started["value"]["task_id"] == 1 and started["value"]["origin"] == "model"
                    await c.ended()
                    status = await ask({"op": "task_status", "id": 1})
                    assert status["value"]["state"] == "done" and status["value"]["ending"]["status"] == "done"
                    assert await ask({"op": "task_status", "id": 42}) == {"error": "unknown task"}
                    listed = await ask({"op": "tasks"})
                    assert [t["task_id"] for t in listed["value"]] == [1]
                    acted = await ask({"op": "act", "lines": ['say "hello"']})
                    assert acted["value"] and all(isinstance(x, str) for x in acted["value"]), acted
                    assert await ask({"op": "stop"}) == {"value": {"stopped": True}}
                    decided = await ask(
                        {"op": "decide", "questions": [{"name": "q", "kind": "predicate", "instructions": "Is it?"}]}
                    )
                    assert decided["value"][0]["name"] == "q", decided
                assert_spec(c)

    asyncio.run(run())


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="unix control socket")
@pytest.mark.parametrize(
    "req",
    [
        b"not json",
        b"[]",
        b"5",
        b"",
        {},
        {"op": "nope"},
        {"op": 5},
        {"op": "set_mode"},
        {"op": "set_mode", "mode": ["drive"]},
        {"op": "task_status"},
        {"op": "task_status", "id": "1"},
        {"op": "run_task"},
        {"op": "run_task", "text": 5},
        {"op": "run_task", "text": "x", "bogus": 1},
        {"op": "act"},
        {"op": "act", "lines": "click 1 1"},
        {"op": "decide", "questions": [{"name": "q"}]},
        {"op": "observe", "extra": [1, 2]},
    ],
)
def test_a_malformed_control_request_gets_an_error_and_the_app_keeps_working(tmp_path, req):
    async def run():
        async with gateway(cfg(tmp_path)) as connect:
            c = await connect()
            async with control_socket(c.hub) as ask:
                reply = await ask(req)
                if req == {"op": "observe", "extra": [1, 2]}:
                    assert "value" in reply
                else:
                    assert set(reply) == {"error"} and isinstance(reply["error"], str), reply
                assert not c.session.turn_busy() or c.session.job is not None
            async with asyncio.timeout(5):
                while c.session.turn_busy():
                    await asyncio.sleep(0.02)
            await still_works(c, 2)

    asyncio.run(run())


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="unix control socket")
def test_control_stop_ends_a_running_task_and_run_task_while_busy_is_refused(tmp_path):
    async def run():
        with blocking():
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                async with control_socket(c.hub) as ask:
                    await ask({"op": "run_task", "text": "draft the report"})
                    await c.wait("say")
                    busy = await ask({"op": "run_task", "text": "another"})
                    assert busy == {"error": "Busy with a task: stop it first"}, busy
                    assert await ask({"op": "set_mode", "mode": "background"}) == {
                        "error": "Busy with a task: stop it first"
                    }
                    assert await ask({"op": "stop"}) == {"value": {"stopped": True}}
                    view = c.of("task.updated", task_id=1)[-1]
                    assert view["ending"] == {"status": "stopped", "reason": "Stopped by you"}
                    assert c.of("computer.label.updated")[-1]["label"] == "Paused"
                assert_spec(c)

    asyncio.run(run())


@pytest.mark.parametrize("task_id", [1.0, 1.9, True])
@pytest.mark.parametrize("kind", ["task.activate", "task.dismiss", "task.finish"])
def test_a_task_id_that_is_not_an_integer_or_a_string_never_acts_on_a_task(tmp_path, kind, task_id):
    async def run():
        with planner('done "ok"\n'):
            async with gateway(cfg(tmp_path)) as connect:
                c = await connect()
                await c.send("input.text.append", text="check the report")
                await c.ended()
                c.events.clear()
                await c.send(kind, task_id=task_id)
                errors = await barrier(c)
                assert [e["code"] for e in errors] == ["bad_event"], errors
                assert not c.of("task.updated"), "task 1 was changed by a non-integer id"

    asyncio.run(run())


def test_two_clients_run_tasks_at_once_and_each_hears_only_its_own(tmp_path):
    async def run():
        with planner(['say "a"\nclick 10 10\nwait 200\ndone "ok"\n']):
            async with gateway(cfg(tmp_path)) as connect:
                a, b = await connect(), await connect()
                await asyncio.gather(
                    a.send("input.text.append", text="for a"), b.send("input.text.append", text="for b")
                )
                va, vb = await asyncio.gather(a.ended(), b.ended())
                assert va["title"] == "for a" and vb["title"] == "for b"
                assert {e["session"] for e in a.events} == {a.session.id}
                assert {e["session"] for e in b.events} == {b.session.id}
                # Stopping one leaves the other alone.
                with blocking():
                    await a.send("input.text.append", text="long a")
                    await b.send("input.text.append", text="long b")
                    await a.wait("say", text="working")
                    await b.wait("say", text="working")
                    await a.send("computer.input.nack", scope="escape", cmd_ids=[], released=[])
                    await a.wait("computer.label.updated", label="Paused")
                    assert b.session.turn_busy() and not a.session.turn_busy()
                assert_spec(a)
                assert_spec(b)

    asyncio.run(run())
