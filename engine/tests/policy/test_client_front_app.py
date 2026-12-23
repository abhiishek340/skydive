"""P-32: a Windows or Linux client session's app reaches the safety gate.

The clients report the bound app (`target_app`) and, in full screen, the app
in front (`client.state` `frontmost_app`) by the name they give apps for
`--private`: the exe stem on Windows (`notepad`), comm or the exe file name
on Linux. The gate's per-app policy and never-touch list name apps as the
user writes them (`Notepad.exe`, a full path), so on those platforms an entry
applies when it names the app as `--private` would (policy/front_app.py),
as in `skydive run` (P-04). No model is called: a fake planner and decider.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from brain_host import as_brain_host
from test_server import frame, send, until
from ws_test_server import socket_dir, ws_connection

from skydive.control.grammar import parse_line
from skydive.gateway.hub import Hub
from skydive.gateway.wire import WireGate
from skydive.models.deciders.fake import FakeDecider
from skydive.models.providers.fake import FakeProvider
from skydive.policy.never_touch import NeverTouchRefused, check_session
from skydive.system.config import Config


def wire_gate(platform, *, front=None, target=None, policy=None, never_touch=(), mode="background", capabilities=()):
    session = SimpleNamespace(
        cfg=SimpleNamespace(
            risk_threshold=0.6,
            risk_timeout_s=1,
            risk_check="mutating",
            risk_fast_path=True,
            app_policy=policy or {},
            never_touch=list(never_touch),
        ),
        mode=mode,
        held=set(),
        capabilities=set(capabilities),
        state={} if front is None else {"held": [], "frontmost_app": front, "pointer": {"x": 1, "y": 1}},
        target_app=target,
        platform=platform,
    )
    return WireGate(session, FakeDecider({"risk": 0}))


def verdict(gate, line):
    cmd = parse_line(line, width=1000, height=800)
    return gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd, None, "Task: x")))


DENY_ALL = {"ask": [], "deny": ["all"]}


@pytest.mark.parametrize(
    "key", ["notepad", "Notepad", "Notepad.exe", "NOTEPAD.EXE", r"C:\Windows\System32\notepad.exe"]
)
def test_a_windows_client_states_front_app_gets_the_policy_however_it_is_written(monkeypatch, key):
    as_brain_host(monkeypatch, "windows")
    g = wire_gate("windows", front="notepad", policy={key: DENY_ALL})
    v = verdict(g, 'type "hello"')
    assert (v.action, v.stage) == ("deny", "app_policy"), key


def test_the_front_app_the_client_reports_now_is_the_one_checked(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    g = wire_gate("windows", front="notepad", policy={"Notepad.exe": DENY_ALL})
    assert verdict(g, 'type "hello"').action == "deny"
    g.s.state["frontmost_app"] = "firefox"  # the user switched apps
    assert verdict(g, 'type "hello"').action == "allow"
    g.s.state = {}  # nothing reported: no app, no policy
    assert verdict(g, 'type "hello"').action == "allow"


@pytest.mark.parametrize("host", ["windows", "linux"])
def test_the_reason_names_the_app_as_the_client_does_when_only_the_case_differs(monkeypatch, host):
    # The gate folds its policy keys; the stop reason still reads the app's own name.
    as_brain_host(monkeypatch, host)
    v = verdict(wire_gate(host, target="FixtureApp", policy={"FixtureApp": DENY_ALL}), "click 10 10")
    assert (v.action, v.stage) == ("deny", "app_policy")
    assert "'FixtureApp'" in v.reason, v.reason


def test_a_windows_private_session_on_the_apps_stem_gets_its_policy(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    g = wire_gate("windows", target="KeePass", policy={"keepass.exe": DENY_ALL})
    assert (verdict(g, 'type "hello"').stage) == "app_policy"


@pytest.mark.parametrize(("front", "key"), [("firefox", "Firefox"), ("gnome-terminal-server", "gnome-terminal-server")])
def test_a_linux_client_states_front_app_gets_its_policy(monkeypatch, front, key):
    as_brain_host(monkeypatch, "linux")
    v = verdict(wire_gate("linux", front=front, policy={key: DENY_ALL}), 'type "hello"')
    assert (v.action, v.stage) == ("deny", "app_policy")


def test_a_linux_policy_entry_names_an_app_whole_not_as_a_windows_path(monkeypatch):
    as_brain_host(monkeypatch, "linux")
    for key in ("firefox.exe", "/usr/lib/firefox/firefox", "fire"):
        assert verdict(wire_gate("linux", front="firefox", policy={key: DENY_ALL}), 'type "hello"').action == "allow"


def test_macos_clients_keep_their_own_matching(monkeypatch):
    # Only Windows and Linux client names are read as exe stems.
    as_brain_host(monkeypatch, "macos")
    g = wire_gate("macos", front="Notes", policy={"Notes.exe": DENY_ALL})
    assert verdict(g, 'type "hello"').action == "allow"


def test_a_never_touch_entry_written_as_an_exe_blocks_input_to_that_app(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    g = wire_gate("windows", target="KeePass", never_touch=["KeePass.exe"])
    assert g.never_touch_rule(parse_line('type "x"', width=1000, height=800))


@pytest.mark.parametrize("front", [None, "firefox"])
@pytest.mark.parametrize("line", ['type "hunter2"', "press enter", "click 10 10"])
def test_private_drive_input_while_the_target_is_not_in_front_is_refused_without_the_clients_list(
    monkeypatch, front, line
):
    """P-08/P-32: in Private mode `frontmost_app` is the target's name, or
    null while another app is in front (or, on Wayland, always: no app in
    front is known). Drive input goes to the app in front, which may be a
    never-touch app that took focus, and a client that cannot list windows
    (Wayland) was never sent the list to refuse it itself."""
    as_brain_host(monkeypatch, "linux")
    g = wire_gate("linux", front=front, target="gedit", never_touch=["keepassxc"], mode="drive")
    if front is None:
        g.s.state = {"held": [], "frontmost_app": None, "pointer": {"x": 1, "y": 1}}
    v = verdict(g, line)
    assert (v.action, v.stage) == ("deny", "hard_deny"), v
    assert "gedit" in v.reason and "never-touch" in v.reason


def test_private_drive_input_into_the_target_in_front_still_runs(monkeypatch):
    as_brain_host(monkeypatch, "linux")
    g = wire_gate("linux", front="gedit", target="gedit", never_touch=["keepassxc"], mode="drive")
    assert verdict(g, 'type "hello"').action == "allow"
    assert not g.never_touch_rule(parse_line("release all", width=1000, height=800))


@pytest.mark.parametrize(
    "case",
    [
        dict(mode="background"),  # input goes into the target's process alone
        dict(mode="drive", capabilities={"never_touch"}),  # the client has the list and refuses it itself
        dict(mode="drive", never_touch=()),  # no list
        dict(mode="drive", target=None),  # full screen: the app in front is reported and checked
    ],
)
def test_the_target_not_in_front_refuses_only_where_nothing_else_keeps_the_list(monkeypatch, case):
    as_brain_host(monkeypatch, "linux")
    args = dict(front="firefox", target="gedit", never_touch=["keepassxc"]) | case
    g = wire_gate("linux", **args)
    assert verdict(g, 'type "hello"').action == "allow", case


def test_a_private_session_on_a_never_touch_app_is_refused_whatever_names_it():
    # The Windows client names the shared app `KeePass`; the list says `KeePass.exe`.
    with pytest.raises(NeverTouchRefused):
        check_session(["KeePass.exe"], target_app="KeePass", capture="app", capabilities=["frames"], platform="windows")
    with pytest.raises(NeverTouchRefused):
        check_session(
            [r"C:\Program Files\KeePass\KeePass.exe"],
            target_app="KeePass",
            capture="app",
            capabilities=["frames"],
            platform="windows",
        )
    check_session(["KeePassXC"], target_app="KeePass", capture="app", capabilities=["frames"], platform="windows")


# ----------------------------------------------------- over the wire
@asynccontextmanager
async def windows_client(app_policy):
    """A whole-screen Windows client session on a brain with `app_policy`."""
    hub = Hub(Config(provider="fake", decider="fake", stt="fake:search", app_policy=app_policy))
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(ws, "session.create", mode="dry-run", modes=["dry-run"], platform="windows")
            await until(ws, "session.created")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            yield ws, s


async def lines_sent(monkeypatch, front, app_policy):
    """Run one task whose fake planner types; the client reported `front` in
    client.state first (None: no report). Returns the lines the client got."""
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": 0.0, "step_done": 1.0}))
    planner = FakeProvider(script=['type "hello"\ndone "typed"'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    got = []
    async with windows_client(app_policy) as (ws, s):
        if front is not None:
            await send(ws, "client.state", held=[], frontmost_app=front, pointer=dict(x=1, y=1))
            await asyncio.sleep(0.05)
        await send(ws, "input.text.append", text="Say hello.")
        async with asyncio.timeout(5):
            while True:
                event = json.loads(await ws.recv())
                kind, data = event["type"], event["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        got.append(c["line"])
                        await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    return got


def test_a_client_state_front_app_drives_the_gate_over_the_wire(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    policy = {"Notepad.exe": DENY_ALL}
    typed = [line for line in asyncio.run(lines_sent(monkeypatch, "notepad", policy)) if line.startswith("type")]
    assert typed == [], "the policy for notepad denied the typing"
    assert any(line.startswith("type") for line in asyncio.run(lines_sent(monkeypatch, "firefox", policy))), (
        "another app in front: no policy"
    )
    assert any(line.startswith("type") for line in asyncio.run(lines_sent(monkeypatch, None, policy))), (
        "no app reported: no policy"
    )
