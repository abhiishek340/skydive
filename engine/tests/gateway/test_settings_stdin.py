"""P-31: SkyDive.app's never-touch apps reach the brain on stdin, after the
session token and the keys, never as `--never-touch` arguments that every
process of the user can read with `ps`. The line is checked like the key
line, and the apps only add to the config's list. `--never-touch` still
works for someone running `skydive serve` by hand."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from ws_test_server import socket_dir

from skydive.gateway.auth import (
    BRAIN,
    CLIENT,
    MAX_APP_CHARS,
    MAX_NEVER_TOUCH,
    MAX_SETTINGS_LINE,
    new_token,
    proof,
    read_settings_line,
)
from skydive.interfaces.cli import build_parser
from skydive.interfaces.commands.args import add_never_touch, config_from_args
from skydive.system.config import Config

SECRET_APP = "Private Bank Example"  # stands in for a name the user would not want other processes to see


def line(obj) -> io.BytesIO:
    return io.BytesIO((json.dumps(obj) + "\n").encode())


def test_the_apps_are_read_stripped_and_once():
    got = read_settings_line(line({"never_touch": [" 1Password ", "com.example.bank", "1Password", "Bank of Example"]}))
    assert got == {"never_touch": ["1Password", "com.example.bank", "Bank of Example"]}
    assert read_settings_line(line({"never_touch": []})) == {"never_touch": []}
    assert read_settings_line(line({})) == {"never_touch": []}
    # Any script the app's own list accepts, spaces inside a name included.
    assert read_settings_line(line({"never_touch": ["Банк", "銀行 App"]})) == {"never_touch": ["Банк", "銀行 App"]}


@pytest.mark.parametrize(
    "obj",
    [
        {"never_touch": [SECRET_APP], "exclude_never_touch": [SECRET_APP]},  # only known fields
        {"provider": "openai:gpt"},  # settings the app may not change this way
        {"never_touch": SECRET_APP},  # a string, not a list
        {"never_touch": [5]},
        {"never_touch": [None]},
        {"never_touch": ["   "]},
        {"never_touch": [SECRET_APP + "\nsecond"]},
        {"never_touch": [SECRET_APP + "\u200b"]},  # a format character the app refuses too
        {"never_touch": ["x" * (MAX_APP_CHARS + 1)]},
        {"never_touch": [f"app {i}" for i in range(MAX_NEVER_TOUCH + 1)]},
        [SECRET_APP],
    ],
)
def test_anything_else_is_refused_without_echoing_a_name(obj):
    with pytest.raises(ValueError) as err:
        read_settings_line(line(obj))
    assert SECRET_APP not in str(err.value)


def test_a_missing_cut_off_or_endless_line_is_refused():
    for raw in (b"", b'{"never_touch": []}', b"{" + b" " * MAX_SETTINGS_LINE + b"}\n", b"not json\n"):
        with pytest.raises(ValueError):
            read_settings_line(io.BytesIO(raw))


def test_the_apps_only_add_to_the_configs_list():
    cfg = Config(never_touch=["Keychain Access", "1Password"])
    assert add_never_touch(cfg, ["1Password", SECRET_APP, " "]) == 1
    assert cfg.never_touch == ["Keychain Access", "1Password", SECRET_APP]
    assert add_never_touch(cfg, []) == 0 and cfg.never_touch == ["Keychain Access", "1Password", SECRET_APP]


def test_never_touch_on_the_command_line_still_works_for_serve_by_hand(tmp_path):
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('never_touch = ["Keychain Access"]\n', encoding="utf-8")
    args = build_parser().parse_args(
        ["serve", "--config", str(cfg_file), "--never-touch", "1Password", "--never-touch=com.example.bank"]
    )
    assert config_from_args(args).never_touch == ["Keychain Access", "1Password", "com.example.bank"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def app_env(home: Path) -> dict[str, str]:
    """The environment SkyDive.app gives its brain (BrainLaunch.childEnvironment)."""
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),  # Path.home() on Windows
        SKYDIVE_SESSION_TOKEN_STDIN="1",
        SKYDIVE_KEYS_STDIN="1",
        SKYDIVE_SETTINGS_STDIN="1",
        SKYDIVE_APP_KEYS="",
        SKYDIVE_EXIT_WITH_APP="1",
        PYTHONUNBUFFERED="1",
    )
    env.pop("SKYDIVE_CONFIG", None)
    return env


SERVE = [sys.executable, "-m", "skydive.interfaces.cli", "serve", "--provider", "fake:demo", "--decider", "local"]


def session_never_touch(port: int, token: str) -> list[str]:
    """Open a session (the handshake, with the never_touch capability) and
    return the never-touch list session.created carries."""
    from websockets.sync.client import connect

    nonce = os.urandom(16).hex()
    with connect(f"ws://127.0.0.1:{port}/v1/session", proxy=None, open_timeout=10) as ws:
        create = {
            "client": "skydive-test/0.1",
            "mode": "dry-run",
            "modes": ["dry-run"],
            "displays": [{"id": 1, "width_pt": 1280, "height_pt": 831, "scale": 1.0, "origin": [0, 0]}],
            "capabilities": ["never_touch"],
            "auth": {"nonce": nonce, "proof": proof(token, CLIENT, nonce)},
        }
        ws.send(json.dumps({"type": "session.create", "data": create}))
        deadline = time.time() + 10
        while time.time() < deadline:
            ev = json.loads(ws.recv(timeout=10))
            if ev["type"] == "session.created":
                assert ev["data"]["auth"]["proof"] == proof(token, BRAIN, nonce)
                return ev["data"].get("never_touch", [])
    raise AssertionError("no session.created")


@pytest.mark.skipif(sys.platform != "darwin", reason="reads another process's arguments with ps (macOS)")
def test_a_brain_started_like_the_app_gets_the_apps_but_not_in_its_arguments():
    with socket_dir() as tmp:
        home = Path(tmp)
        (home / ".config" / "skydive").mkdir(parents=True)
        (home / ".config" / "skydive" / "config.toml").write_text('never_touch = ["Keychain Access"]\n')
        port, token = free_port(), new_token()
        p = subprocess.Popen(
            [*SERVE, "--port", str(port)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=app_env(home),
            cwd=tmp,
        )
        try:
            assert p.stdin is not None and p.stdout is not None
            settings = json.dumps({"never_touch": [SECRET_APP, "Keychain Access"]})
            p.stdin.write(f"{token}\n{{}}\n{settings}\n".encode())
            p.stdin.flush()
            deadline = time.time() + 20
            while time.time() < deadline:
                with socket.socket() as s:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        break
                assert p.poll() is None, p.stdout.read().decode()
                time.sleep(0.1)
            else:
                pytest.fail("brain did not start")
            shown = subprocess.run(["ps", "eww", "-p", str(p.pid)], capture_output=True, text=True).stdout
            assert "SKYDIVE_SETTINGS_STDIN=1" in shown  # ps does show this process's environment and arguments
            assert "serve" in shown and "--never-touch" not in shown
            assert SECRET_APP not in shown and "Private" not in shown
            argv = subprocess.run(["ps", "-o", "args=", "-p", str(p.pid)], capture_output=True, text=True).stdout
            assert SECRET_APP not in argv and "--never-touch" not in argv
            # The brain has them: added to the config's list, in that order, once.
            assert session_never_touch(port, token) == ["Keychain Access", SECRET_APP]
        finally:
            p.stdin.close()  # as when the app goes away
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        out = p.stdout.read().decode()
        assert "note: never touch: 2 apps (2 from SkyDive.app)" in out
        assert SECRET_APP not in out


def brain_never_touch(home: Path, extra_args: list[str], settings: str | None) -> list[str]:
    """Start a brain like the app does, with `extra_args` on its command line
    and, when given, `settings` as the stdin line after the keys; return the
    never-touch list its session.created carries."""
    env = app_env(home)
    if settings is None:
        env.pop("SKYDIVE_SETTINGS_STDIN")
    port, token = free_port(), new_token()
    p = subprocess.Popen(
        [*SERVE, "--port", str(port), *extra_args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=home,
    )
    try:
        assert p.stdin is not None and p.stdout is not None
        p.stdin.write(f"{token}\n{{}}\n".encode() + (f"{settings}\n".encode() if settings is not None else b""))
        p.stdin.flush()
        deadline = time.time() + 20
        while time.time() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert p.poll() is None, p.stdout.read().decode()
            time.sleep(0.1)
        else:
            pytest.fail("brain did not start")
        return session_never_touch(port, token)
    finally:
        p.stdin.close()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
        p.stdout.close()


def test_apps_from_stdin_apply_exactly_like_the_flag():
    # Padded, repeated, already in the config file, and in other scripts: the
    # flag and the stdin line give the brain the same list, in the same order.
    apps = [" 1Password ", SECRET_APP, "Keychain Access", "1Password", "com.example.bank", "Банк"]
    with socket_dir() as tmp:
        home = Path(tmp)
        (home / ".config" / "skydive").mkdir(parents=True)
        (home / ".config" / "skydive" / "config.toml").write_text('never_touch = ["Keychain Access"]\n')
        by_flag = brain_never_touch(home, [f"--never-touch={a}" for a in apps], None)
        by_stdin = brain_never_touch(home, [], json.dumps({"never_touch": apps}))
    assert by_flag == ["Keychain Access", "1Password", SECRET_APP, "com.example.bank", "Банк"]
    assert by_stdin == by_flag


def test_a_bad_settings_line_stops_the_brain():
    with socket_dir() as tmp:
        r = subprocess.run(
            [*SERVE, "--port", str(free_port())],
            input=f"{new_token()}\n{{}}\n{json.dumps({'never_touch': [SECRET_APP], 'provider': 'x:y'})}\n".encode(),
            capture_output=True,
            env=app_env(Path(tmp)),
            cwd=Path(tmp),
            timeout=30,
        )
        assert r.returncode == 2
        assert b"settings line has unexpected fields ['provider']" in r.stderr
        assert SECRET_APP.encode() not in r.stderr


def test_a_missing_settings_line_stops_the_brain():
    with socket_dir() as tmp:
        r = subprocess.run(
            [*SERVE, "--port", str(free_port())],
            input=f"{new_token()}\n{{}}\n".encode(),  # an app that sent no settings line: stdin ends
            capture_output=True,
            env=app_env(Path(tmp)),
            cwd=Path(tmp),
            timeout=30,
        )
        assert r.returncode == 2 and b"no complete settings line" in r.stderr
