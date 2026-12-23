"""Typing into a password field asks first on every path that types (S-16):
a task the user typed or an MCP client started (Background, in the shared
app: a scripted planner never runs a task in Drive), and MCP act, Live act
and Insert in Background and Drive on the whole screen (no element table,
the hardest case). The macOS client types into a password field through
Accessibility once a line reaches it, so the brain's gate is the one place
that asks.

What the brain knows: the client's focus report naming a password field
(client.state `ax_focus` role AXSecureTextField), or a click inside a
password field the client reported for the frame (media.frame.meta
`secure_rects`). Each case runs the real session over the socket with a fake
decider scoring every action low; every confirmation is refused, so the
typed line never reaches the client. No real model.

More task cases: tests/policy/test_gate_secure_rects.py and
test_gate_password_after_click.py. Routines: tests/gateway/
test_routine_replay_asks_again.py. Dictation refuses outright:
tests/gateway/test_dictation.py.
"""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from brain_host import as_brain_host
from test_server import frame, send, until
from ws_test_server import socket_dir, ws_connection

from skydive.gateway.hub import Hub
from skydive.models.providers.fake import FakeProvider
from skydive.system.config import Config

LOW = 0.1 * 4
STATE = dict(held=[], frontmost_app="Safari", pointer=dict(x=1, y=1), drive_consent=True)
PASSWORD = [90, 20, 30, 12]  # [x, y, w, h] in the 128 x 96 test frame
INSIDE = "click 100 30"
SECURE = dict(role="AXSecureTextField", title="Password")
ASKED = "type 7 characters (into a password field)"


@asynccontextmanager
async def session(mode, target=None, confirmations=True):
    """A whole-screen session (no element table) unless `target` names the
    shared app (a scripted planner may act only there)."""
    hub = Hub(Config(provider="fake", decider="fake", stt="fake:search"))
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            create = dict(mode=mode, modes=["dry-run", "background", "drive"], drive_consent=True, platform="macos")
            if target:
                create["target_app"] = target
            if not confirmations:
                create["confirmations"] = False
            await send(ws, "session.create", **create)
            await until(ws, "session.created")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            yield ws, s


async def answer(ws, ran, asked, done):
    """The client: acknowledges every line, refuses every confirmation."""
    while not done.is_set():
        try:
            async with asyncio.timeout(0.05):
                event = json.loads(await ws.recv())
        except TimeoutError:
            continue
        kind, data = event["type"], event["data"]
        if kind == "computer.commands":
            for c in data["cmds"]:
                ran.append(c["line"])
                await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
        elif kind == "confirm.request":
            asked.append(data["summary"])
            await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=False)


async def drive(monkeypatch, mode, path, lines, *, focus=None, meta=None, confirmations=True):
    """Runs `lines` by `path`: MCP act, Live act, Insert (its text), or a
    task the user typed or an MCP client started (the fake planner writes
    the lines, in the shared app)."""
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 1.0}))
    as_brain_host(monkeypatch, "macos")
    task = path in ("task", "mcp task")
    if task:
        planner = FakeProvider(script=["\n".join([*lines, 'done "x"']) + "\n"])
        monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    ran: list[str] = []
    asked: list[str] = []
    async with session(mode, target="FixtureApp" if task else None, confirmations=confirmations) as (ws, s):
        if meta is not None:
            await send(ws, "media.frame.meta", seq=17, display=7, **meta)
        await send(ws, "client.state", **STATE, **({"ax_focus": focus} if focus else {}))
        await asyncio.sleep(0.05)
        done = asyncio.Event()
        client = asyncio.create_task(answer(ws, ran, asked, done))
        try:
            async with asyncio.timeout(10):
                if task:
                    await (s.start("Sign in.", user=True) if path == "task" else s.call("run_task", text="Sign in."))
                    assert s.job is not None
                    await s.job
                elif path == "mcp":
                    await s.call("act", lines=lines)
                elif path == "live":
                    await s.live_act(lines)
                else:
                    job = await s.insert_answer(lines[-1].removeprefix('type "').removesuffix('"'))
                    assert job is not None
                    await job
        finally:
            done.set()
            await client
    return [line for line in ran if not line.startswith("done ")], asked


PATHS = ["task", "mcp task", "mcp", "live", "insert"]
# The fake planner may act only in Background with a shared app (D-012: a
# task in Drive needs a real model); the gate is the same WireGate in both.
EVERY = [(p, m) for p in PATHS for m in ("background", "drive") if m == "background" or "task" not in p]


@pytest.mark.parametrize(("path", "mode"), EVERY)
def test_a_focus_report_of_a_password_field_asks(monkeypatch, path, mode):
    ran, asked = asyncio.run(drive(monkeypatch, mode, path, ['type "hunter2"'], focus=SECURE))
    assert asked == [ASKED], asked
    assert not any("hunter2" in line for line in ran), ran


@pytest.mark.parametrize(("path", "mode"), [(p, m) for p, m in EVERY if p != "insert"])
def test_a_click_inside_a_reported_password_field_then_text_asks(monkeypatch, path, mode):
    ran, asked = asyncio.run(
        drive(monkeypatch, mode, path, [INSIDE, 'type "hunter2"'], meta={"secure_rects": [PASSWORD]})
    )
    assert asked == [ASKED], asked
    assert ran == [INSIDE], ran


@pytest.mark.parametrize("path", PATHS)
def test_an_ordinary_field_does_not_ask(monkeypatch, path):
    """The control: the same text into a named search field goes through."""
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", path, ['type "hunter2"'], focus=dict(role="AXSearchField", title="Search"))
    )
    assert asked == [] and ran == ['type "hunter2"'], (ran, asked)


# ------------------------------------------------- what still types unasked (S-16)
# Both pin today's behaviour so a fix shows up here; docs/project/backlog.md
# S-16 tracks them.


def test_known_gap_a_field_the_brain_cannot_tell_is_secure_types_unasked(monkeypatch):
    """No focus report and no password-field rectangle for the frame yet (the
    client reads them off the main thread, at most every 0.5 s, after the
    screen changed): on the whole screen, a click then plain text goes
    through, and the macOS client types it through Accessibility even when
    the focused field is secure. Spaced text would ask (unknown focus)."""
    ran, asked = asyncio.run(drive(monkeypatch, "background", "mcp", [INSIDE, 'type "hunter2"']))
    assert asked == [] and ran == [INSIDE, 'type "hunter2"'], (ran, asked)


def test_known_gap_confirmations_off_types_into_a_password_field_unasked(monkeypatch):
    """With "Ask before sending, deleting or paying" off, every ask but the
    per-app policy, ask-when-unsure and a failed check becomes an allow, the
    password-field ask included."""
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", "mcp", ['type "hunter2"'], focus=SECURE, confirmations=False)
    )
    assert asked == [] and ran == ['type "hunter2"'], (ran, asked)
