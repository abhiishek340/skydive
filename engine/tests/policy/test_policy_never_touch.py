"""T7.4: never-touch apps (#150). The gate denies any input in them and any
`open` of them; a session that cannot keep them out of frames is refused;
a client that can gets the list; each config layer only adds to it."""

from __future__ import annotations

import asyncio
import json

import pytest
from brain_host import as_brain_host
from PIL import Image

from skydive.control.grammar import parse_line
from skydive.models.deciders.fake import FakeDecider
from skydive.perception.backends import CaptureError, black_out, make_backend
from skydive.policy.gate import SafetyGate
from skydive.policy.never_touch import NeverTouch, NeverTouchRefused, check_session
from skydive.system import config as config_mod
from skydive.system.config import load_config
from skydive.system.types import DisplayGeometry


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


# ----------------------------------------------------------------- matching
@pytest.mark.parametrize(
    ("app", "hit"),
    [
        ("1Password", True),
        ("1password 8", True),
        ("1Password.app", True),
        ("Microsoft Outlook", True),
        ("Mailplane", False),
        ("Mail", False),
        ("com.example.bank", True),
        ("com.example.bank.helper", False),
        ("Notes", False),
        ("", False),
        (None, False),
    ],
)
def test_names_match_as_whole_words_and_bundle_ids_exactly(app, hit):
    nt = NeverTouch(["1Password", "Outlook", "com.example.bank"])
    assert nt.matches(app) is hit


def test_an_empty_list_matches_nothing():
    assert not NeverTouch([]) and not NeverTouch(["", "  "]).matches("Notes")


# --------------------------------------------------------------------- gate
class AppGate(SafetyGate):
    def __init__(self, app, never_touch, **kw):
        super().__init__(FakeDecider({"risk": 0}), platform="macos", never_touch=never_touch, **kw)
        self._app = app

    def app(self):
        return self._app


def verdict(gate, line, **kw):
    cmd = parse_line(line, width=1000, height=800)
    return gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd, None, "Task: x", **kw)))


@pytest.mark.parametrize("line", ["click 10 20", 'type "hello"', "press cmd+c", "scroll 5 5 0 300", "move 4 4"])
def test_every_input_in_a_never_touch_app_is_denied(line):
    v = verdict(AppGate("1Password 8", ["1Password"]), line)
    assert (v.action, v.stage) == ("deny", "hard_deny") and "never-touch" in v.reason


def test_open_of_a_never_touch_app_is_denied_from_any_app():
    v = verdict(AppGate("Notes", ["1Password"]), 'open "1Password"')
    assert (v.action, v.stage) == ("deny", "hard_deny")
    assert verdict(AppGate("Notes", ["1Password"]), 'open "Calendar"').action != "deny"


def test_showing_and_speaking_still_work_and_other_apps_are_untouched():
    assert verdict(AppGate("1Password", ["1Password"]), 'say "it is open"').action == "allow"
    assert verdict(AppGate("Notes", ["1Password"]), 'type "hello"').action == "allow"


def test_no_confirmation_setting_lets_it_through():
    v = verdict(AppGate("1Password", ["1Password"], confirmations=False), "click 10 20")
    assert v.action == "deny"


# ------------------------------------------------------------------ session
def test_a_private_session_on_a_never_touch_app_is_refused():
    with pytest.raises(NeverTouchRefused, match="shared app"):
        check_session(["1Password"], target_app="1Password", capture="app", capabilities=[])
    check_session(["1Password"], target_app="Notes", capture="app", capabilities=[])  # fine


def test_a_whole_screen_client_that_cannot_black_them_out_is_refused():
    with pytest.raises(NeverTouchRefused, match="cannot black out"):
        check_session(["1Password"], target_app=None, capture="screen", capabilities=["draw"])
    check_session(["1Password"], target_app=None, capture="screen", capabilities=["never_touch"])
    check_session([], target_app=None, capture="screen", capabilities=[])  # no list: nothing to keep out


def _session(capabilities, never_touch, target=None):
    from test_server import send, until
    from ws_test_server import socket_dir, ws_connection

    from skydive.gateway.hub import Hub
    from skydive.system.config import Config

    hub = Hub(Config(provider="fake", decider="fake", stt="fake:search", never_touch=never_touch, audit_log=False))

    async def run():
        with socket_dir() as tmp:
            async with ws_connection(hub.websocket, tmp + "/ws") as ws:
                create = dict(mode="dry-run", modes=["dry-run"], capabilities=capabilities)
                if target:
                    create["target_app"] = target
                await send(ws, "session.create", **create)
                try:
                    return await until(ws, "session.created")
                except Exception:
                    return ws.close_reason

    return asyncio.run(run())


def test_a_capable_client_gets_the_list_in_session_created():
    created = _session(["never_touch"], ["1Password", "com.example.bank"])
    assert created["never_touch"] == ["1Password", "com.example.bank"]
    assert "never_touch" not in _session(["never_touch"], [])


def test_the_hub_closes_a_session_it_cannot_honour_with_the_reason():
    reason = _session(["draw"], ["1Password"])
    assert isinstance(reason, str) and reason.startswith("never touch: this client cannot black out")
    assert _session(["draw"], ["1Password"], target="Notes")["session"]  # Private on another app is fine


# ------------------------------------------------------------------- config
def test_each_config_layer_only_adds(tmp_path, monkeypatch):
    user = tmp_path / "user.toml"
    user.write_text('never_touch = ["1Password"]\n', encoding="utf-8")
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "skydive.toml").write_text('never_touch = ["Bank"]\n', encoding="utf-8")
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [user, config_mod.CWD_CONFIG])
    assert load_config().never_touch == ["1Password", "Bank"]
    (folder / "skydive.toml").write_text("never_touch = []\n", encoding="utf-8")
    assert load_config().never_touch == ["1Password"]  # an empty list removes nothing


# --------------------------------------------------------------- CLI capture
def test_a_capture_that_cannot_keep_them_out_is_refused():
    with pytest.raises(CaptureError, match="never_touch"):
        make_backend("mss", never_touch=["1Password"])


def test_black_out_paints_the_window_black_in_frame_pixels():
    img = Image.new("RGB", (200, 100), "white")
    display = DisplayGeometry(1, 100.0, 0.0, 400.0, 200.0, 2.0)  # frame is half size
    black_out(img, display, [(140.0, 20.0, 80.0, 40.0), (900.0, 0.0, 10.0, 10.0)])
    assert img.getpixel((30, 20)) == (0, 0, 0)  # (140-100)/2 + 10 = inside
    assert img.getpixel((5, 5)) == (255, 255, 255)
    assert img.getpixel((70, 60)) == (255, 255, 255)
    assert json.dumps(img.getbbox())  # the image is still a valid frame


# ---------------------------------------------------------- skydive run (CLI)
def test_the_cli_never_posts_input_that_reaches_a_listed_app():
    from skydive.control.events import OSEvent
    from skydive.policy.never_touch import REFUSAL, local_refusal

    nt = NeverTouch(["1Password"])

    def app_at(x, y):
        return ["1Password 8", "com.1password.1password"] if x < 500 else ["Notes"]

    def front():
        return ["Notes"]

    click = [OSEvent("mouse_move", 100, 100), OSEvent("mouse_down", 100, 100), OSEvent("mouse_up", 100, 100)]
    assert local_refusal(click, nt, app_at, front) == REFUSAL
    assert local_refusal([OSEvent("mouse_move", 100, 100)], nt, app_at, front) == ""  # hover only
    # A held button can be let go where the pointer is, away from a listed app.
    assert local_refusal([OSEvent("mouse_up")], nt, app_at, front, pointer=lambda: (900, 100)) == ""
    assert local_refusal([OSEvent("unicode", text="hi")], nt, app_at, lambda: ["1Password"]) == REFUSAL
    assert local_refusal(click, NeverTouch([]), app_at, front) == ""


def test_the_cli_executor_posts_nothing_when_refused():
    from skydive.control.executor import Executor
    from skydive.system.clock import SessionClock

    class Backend:
        posted: list = []

        def post(self, ev):
            self.posted.append(ev)

    b = Backend()
    ex = Executor(b, SessionClock(), live=True)
    ex.refuse = lambda evs: "never_touch: no"
    cmd = parse_line('type "secret"')
    res = asyncio.run(ex.execute(cmd, None))
    assert res.error == "never_touch: no" and not b.posted and not res.injected
