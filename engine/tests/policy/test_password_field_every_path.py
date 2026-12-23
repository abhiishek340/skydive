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

When the brain cannot know yet (a click then plain text before the client
reported the field), the macOS client checks the focused element itself
right before typing and refuses a `type` line without `secure_ok` with
`secure_field`; the brain then asks the same question and sends the line
again with `secure_ok` after a yes (S-16). The fake client here refuses the
way the macOS one does.

More task cases: tests/policy/test_gate_secure_rects.py and
test_gate_password_after_click.py. Routines: tests/gateway/
test_routine_replay_asks_again.py. Dictation refuses outright:
tests/gateway/test_dictation.py.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from brain_host import as_brain_host
from test_server import frame, send, until
from ws_test_server import socket_dir, ws_connection

from skydive.agent.dispatcher import secure_ok
from skydive.control.grammar import parse_line
from skydive.gateway.hub import Hub
from skydive.gateway.wire import WireGate
from skydive.models.deciders.fake import FakeDecider
from skydive.models.providers.fake import FakeProvider
from skydive.policy.gate import PASSWORD_FIELD
from skydive.system.config import Config

LOW = 0.1 * 4
STATE = dict(held=[], frontmost_app="Safari", pointer=dict(x=1, y=1), drive_consent=True)
PASSWORD = [90, 20, 30, 12]  # [x, y, w, h] in the 128 x 96 test frame
INSIDE = "click 100 30"
SECURE = dict(role="AXSecureTextField", title="Password")
ASKED = "type 7 characters (into a password field)"


@asynccontextmanager
async def session(mode, target=None, confirmations=True, **cfg):
    """A whole-screen session (no element table) unless `target` names the
    shared app (a scripted planner may act only there). `cfg`: more Config
    fields (a run log: log_sessions, runs_dir)."""
    hub = Hub(Config(provider="fake", decider="fake", stt="fake:search", **cfg))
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


def secure_refusal(c: dict) -> str | None:
    """What a macOS client with a password field focused answers for `c`:
    the `secure_field` refusal for a type line without `secure_ok`, else None."""
    if c["line"].startswith("type ") and not c.get("secure_ok"):
        return "secure_field: the focused field is a password field; nothing was typed"
    return None


async def answer(ws, ran, asked, done, *, secure=False, approve=False, sent=None, seen=None, refusal=secure_refusal):
    """The client: acknowledges every line and answers every confirmation
    with `approve` (no by default). `secure`: a password field has focus, so
    it refuses type lines without `secure_ok` like the macOS client
    (`refusal` decides which lines). `sent` collects every command as sent,
    `seen` every event."""
    while not done.is_set():
        try:
            async with asyncio.timeout(0.05):
                event = json.loads(await ws.recv())
        except TimeoutError:
            continue
        kind, data = event["type"], event["data"]
        if seen is not None:
            seen.append(event)
        if kind == "computer.commands":
            for c in data["cmds"]:
                if sent is not None:
                    sent.append(c)
                refused = refusal(c) if secure else None
                if refused:
                    await send(
                        ws,
                        "computer.command.results",
                        results=[dict(cmd_id=c["cmd_id"], at=1, ok=False, error=refused)],
                    )
                    continue
                ran.append(c["line"])
                await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
        elif kind == "confirm.request":
            asked.append(data["summary"])
            await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=approve)


async def drive(
    monkeypatch,
    mode,
    path,
    lines,
    *,
    focus=None,
    meta=None,
    confirmations=True,
    secure=False,
    approve=False,
    out=None,
    risk=LOW,
    turns=None,
    refusal=secure_refusal,
    state=None,
    cfg=None,
    step_done=1.0,
):
    """Runs `lines` by `path`: MCP act, Live act, Insert (its text), or a
    task the user typed or an MCP client started (the fake planner writes
    the lines, in the shared app). `secure`, `approve`, `refusal`: see
    `answer`. `out`: a dict that gets the commands as sent ("sent"), every
    event ("seen") and what the path returned ("result"). `risk`: the fake
    decider's score. `turns`: a task's lines turn by turn instead (the last
    turn says done; a `step_done` below early done lets every turn run).
    `state`: more client.state fields. `cfg`: see `session`."""
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": risk, "step_done": step_done}))
    as_brain_host(monkeypatch, "macos")
    task = path in ("task", "mcp task")
    if task:
        script = [*turns[:-1], [*turns[-1], 'done "x"']] if turns else [[*lines, 'done "x"']]
        planner = FakeProvider(script=["\n".join(turn) + "\n" for turn in script])
        monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    ran: list[str] = []
    asked: list[str] = []
    target = "FixtureApp" if task else None
    async with session(mode, target=target, confirmations=confirmations, **(cfg or {})) as (ws, s):
        if meta is not None:
            await send(ws, "media.frame.meta", seq=17, display=7, **meta)
        await send(ws, "client.state", **{**STATE, **(state or {})}, **({"ax_focus": focus} if focus else {}))
        await asyncio.sleep(0.05)
        done = asyncio.Event()
        out = {} if out is None else out
        out.update(sent=[], seen=[])
        client = asyncio.create_task(
            answer(
                ws,
                ran,
                asked,
                done,
                secure=secure,
                approve=approve,
                sent=out["sent"],
                seen=out["seen"],
                refusal=refusal,
            )
        )
        try:
            async with asyncio.timeout(10):
                if task:
                    await (s.start("Sign in.", user=True) if path == "task" else s.call("run_task", text="Sign in."))
                    assert s.job is not None
                    out["result"] = await s.job
                elif path == "mcp":
                    out["result"] = await s.call("act", lines=lines)
                elif path == "live":
                    out["result"] = await s.live_act(lines)
                else:
                    job = await s.insert_answer(lines[-1].removeprefix('type "').removesuffix('"'))
                    assert job is not None
                    out["result"] = await job
            await asyncio.sleep(0.1)  # the task's last events reach the client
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


# ------------------------------------- the brain cannot tell yet: the client refuses (S-16)
# No focus report and no password-field rectangle for the frame yet (the
# client reads them off the main thread, at most every 0.5 s, after the
# screen changed): on the whole screen, a click then plain text reaches the
# client unasked. The macOS client checks the focused element right before
# typing and refuses with `secure_field`; the brain asks the same question.


def typed_lines(out: dict) -> list[dict]:
    return [c for c in out["sent"] if c["line"].startswith("type ")]


@pytest.mark.parametrize(("path", "mode"), [(p, m) for p, m in EVERY if p != "insert"])
def test_a_secure_field_the_brain_cannot_tell_asks_once_the_client_refuses(monkeypatch, path, mode):
    """The user says no: the line is never sent again and the task ends."""
    out: dict = {}
    ran, asked = asyncio.run(drive(monkeypatch, mode, path, [INSIDE, 'type "hunter2"'], secure=True, out=out))
    assert asked == [ASKED], asked
    assert ran == [INSIDE], ran
    assert [c.get("secure_ok") for c in typed_lines(out)] == [None]  # refused once, never resent


@pytest.mark.parametrize(("path", "mode"), EVERY)
def test_after_a_yes_the_line_goes_again_with_secure_ok(monkeypatch, path, mode):
    lines = ['type "hunter2"'] if path == "insert" else [INSIDE, 'type "hunter2"']
    out: dict = {}
    ran, asked = asyncio.run(drive(monkeypatch, mode, path, lines, secure=True, approve=True, out=out))
    assert asked == [ASKED], asked
    assert ran == [*lines[:-1], 'type "hunter2"'], ran
    assert [c.get("secure_ok") for c in typed_lines(out)] == [None, True]
    # The resent line says the user approved it.
    assert typed_lines(out)[-1]["action"]["asked"] is True


@pytest.mark.parametrize("path", ["task", "mcp"])
def test_a_no_ends_the_task_plainly_and_never_echoes_the_text(monkeypatch, path):
    """The refusal, the question and the ending carry no typed text: only
    the command line itself (to the client that types it) does."""
    out: dict = {}
    lines = [INSIDE, 'type "hunter2"']
    ran, asked = asyncio.run(drive(monkeypatch, "background", path, lines, secure=True, out=out))
    assert asked == [ASKED] and ran == [INSIDE], (ran, asked)
    leaks = [e for e in out["seen"] if "hunter2" in json.dumps(e) and e["type"] != "computer.commands"]
    assert leaks == [], leaks
    if path == "task":
        ended = [e["data"] for e in out["seen"] if e["type"] == "task.updated" and e["data"].get("state") != "running"]
        assert ended and ended[-1]["state"] in ("failed", "stopped"), ended
        assert "declined" in json.dumps(ended[-1]), ended[-1]
    else:
        assert out["result"][-1].startswith('type "hunter2" (') and "(ok)" not in out["result"][-1], out["result"]


def test_a_known_password_field_goes_with_secure_ok_after_a_yes(monkeypatch):
    """The brain already knew (a focus report): after the user's yes the line
    goes once, with secure_ok, so the client does not refuse and ask again."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", "mcp", ['type "hunter2"'], focus=SECURE, secure=True, approve=True, out=out)
    )
    assert asked == [ASKED] and ran == ['type "hunter2"'], (ran, asked)
    assert [c.get("secure_ok") for c in typed_lines(out)] == [True]


def test_a_known_password_field_says_so_whatever_the_risk_score(monkeypatch):
    """A risky score used to ask with the score as the reason, without the
    words "password field"; a yes then left the line without secure_ok and
    the client refused it, so the user was asked twice."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "mcp",
            ['type "hunter2"'],
            focus=SECURE,
            secure=True,
            approve=True,
            out=out,
            risk=0.9 * 4,
        )
    )
    assert asked == [ASKED] and ran == ['type "hunter2"'], (ran, asked)
    assert [c.get("secure_ok") for c in typed_lines(out)] == [True]


def test_a_known_password_field_without_a_risk_score_asks_once_and_says_both(monkeypatch):
    """A decider with no usable score asked with that alone, without the
    words "password field"; a yes then left the line without secure_ok, the
    client refused it, and the user was asked a second time. One question
    now carries both reasons, the password field first."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "mcp",
            ['type "hunter2"'],
            focus=SECURE,
            secure=True,
            approve=True,
            out=out,
            risk=float("nan"),  # an unusable score
        )
    )
    assert asked == [ASKED + " — the safety check gave no usable answer, so SkyDive asks"], asked
    assert ran == ['type "hunter2"'] and [c.get("secure_ok") for c in typed_lines(out)] == [True], ran


def test_a_known_password_field_the_decider_is_unsure_of_says_both(monkeypatch):
    """Ask when unsure replaced the password-field reason with its own: the
    question did not say "password field", and a yes did not cover typing
    into one (asked again after the client's refusal). Its reason now
    follows the password field's, in one question."""
    as_brain_host(monkeypatch, "macos")
    unsure = 'unsure which element you meant: about 60% sure it is field "Password" (untrusted app text)'
    s = SimpleNamespace(
        cfg=Config(provider="fake", decider="fake"),
        mode="background",
        held=set(),
        state={},
        target_app=None,
        platform="macos",
        capabilities=set(),
    )
    g = WireGate(s, FakeDecider({"risk": 0}))
    cmd = parse_line('type "hunter2"', width=1000, height=800)
    v = asyncio.run(g.assess(cmd, None, "Task: x", targets=[SECURE], unsure=unsure))
    assert (v.action, v.stage, v.reason) == ("confirm", "unsure", f"{PASSWORD_FIELD}; {unsure}"), v
    assert v.before_unsure is not None and v.before_unsure.reason == PASSWORD_FIELD
    # The question says both, and never the text.
    asked: list = []

    async def request(key, kind, timeout, **data):
        asked.append(data["summary"])
        return True

    async def label(_):
        pass

    s.request, s.label, s.cmd_id, s.open_confirm = request, label, "c1", None
    assert asyncio.run(g.ask(cmd, v))
    assert asked == [
        ASKED.removesuffix(")") + '; only 60% sure this is what you meant; the app labels it field "Password")'
    ]
    # A yes covers typing into the password field: the line goes with secure_ok.
    assert secure_ok(cmd, replace(v, action="allow", reason=v.reason + " (confirmed by user)"))


def test_ordinary_lines_never_carry_secure_ok(monkeypatch):
    out: dict = {}
    asyncio.run(drive(monkeypatch, "background", "mcp", [INSIDE, 'type "hunter2"'], out=out))
    assert all("secure_ok" not in c for c in out["sent"]), out["sent"]


# ------------------------------------------------- what still types unasked (S-16)
# Pins today's behaviour so a change shows up here; docs/project/backlog.md
# S-16 tracks it: whether the password ask holds with confirmations off is
# a product decision for the user.


def test_known_gap_confirmations_off_types_into_a_password_field_unasked(monkeypatch):
    """With "Ask before sending, deleting or paying" off, every ask but the
    per-app policy, ask-when-unsure and a failed check becomes an allow, the
    password-field ask included."""
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", "mcp", ['type "hunter2"'], focus=SECURE, confirmations=False)
    )
    assert asked == [] and ran == ['type "hunter2"'], (ran, asked)


def test_known_gap_confirmations_off_a_client_refusal_is_resent_unasked(monkeypatch):
    """The same with the client's refusal: confirmations off, the brain
    resends with secure_ok without asking (it does not turn the refusal into
    a stop)."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", "mcp", [INSIDE, 'type "hunter2"'], secure=True, confirmations=False, out=out)
    )
    assert asked == [] and ran == [INSIDE, 'type "hunter2"'], (ran, asked)
    assert [c.get("secure_ok") for c in typed_lines(out)] == [None, True]
