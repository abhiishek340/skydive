"""S-10: the app's API keys reach the brain on stdin, after the session token,
never in the brain's starting environment."""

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

from skydive.gateway.auth import MAX_KEYS_LINE, new_token, read_keys_line

FAKE = "sk-test-" + "a" * 24  # not a real key


def line(obj) -> io.BytesIO:
    return io.BytesIO((json.dumps(obj) + "\n").encode())


def test_listed_keys_are_read():
    keys = read_keys_line(
        line({"OPENAI_API_KEY": FAKE, "GEMINI_API_KEY": "g-" + "b" * 20}), {"OPENAI_API_KEY", "GEMINI_API_KEY"}
    )
    assert keys == {"OPENAI_API_KEY": FAKE, "GEMINI_API_KEY": "g-" + "b" * 20}
    assert read_keys_line(line({}), set()) == {}


@pytest.mark.parametrize(
    "obj",
    [
        {"PATH": "/tmp/evil"},  # not a key name
        {"DYLD_INSERT_LIBRARIES_API_KEY": FAKE},  # well formed but not listed by the app
        {"OPENAI_API_KEY": "two\nlines"},
        {"OPENAI_API_KEY": "has space"},
        {"OPENAI_API_KEY": ""},
        {"OPENAI_API_KEY": 5},
        ["OPENAI_API_KEY", FAKE],
    ],
)
def test_anything_else_is_refused_without_echoing_a_value(obj):
    with pytest.raises(ValueError) as err:
        read_keys_line(line(obj), {"OPENAI_API_KEY"})
    assert FAKE not in str(err.value) and "/tmp/evil" not in str(err.value)


def test_a_missing_or_endless_line_is_refused():
    with pytest.raises(ValueError):
        read_keys_line(io.BytesIO(b""), {"OPENAI_API_KEY"})
    with pytest.raises(ValueError):
        read_keys_line(io.BytesIO(b'{"OPENAI_API_KEY": "x"}'), {"OPENAI_API_KEY"})  # no newline: cut off
    with pytest.raises(ValueError):
        read_keys_line(io.BytesIO(b"{" + b" " * MAX_KEYS_LINE + b"}\n"), {"OPENAI_API_KEY"})


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(sys.platform != "darwin", reason="reads another process's environment with ps eww (macOS)")
def test_a_brain_started_like_the_app_gets_the_key_but_not_in_its_environment():
    with socket_dir() as tmp:
        port = free_port()
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
        env.update(
            HOME=str(tmp),
            SKYDIVE_SESSION_TOKEN_STDIN="1",
            SKYDIVE_KEYS_STDIN="1",
            SKYDIVE_APP_KEYS="OPENAI_API_KEY",
            SKYDIVE_EXIT_WITH_APP="1",
            PYTHONUNBUFFERED="1",
        )
        env.pop("SKYDIVE_CONFIG", None)
        p = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "skydive.interfaces.cli",
                "serve",
                "--port",
                str(port),
                "--provider",
                "openai:gpt-test",
                "--decider",
                "local",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=tmp,
        )
        try:
            assert p.stdin is not None and p.stdout is not None
            p.stdin.write(f"{new_token()}\n{json.dumps({'OPENAI_API_KEY': FAKE})}\n".encode())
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
            assert "SKYDIVE_KEYS_STDIN=1" in shown  # ps does show this process's environment
            assert FAKE not in shown  # but not the key
        finally:
            p.stdin.close()  # as when the app goes away
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        out = p.stdout.read().decode()
        assert "model openai:gpt-test uses OPENAI_API_KEY, from SkyDive.app (Keychain)" in out
        assert FAKE not in out


def test_a_bad_key_line_stops_the_brain(tmp_path):
    with socket_dir() as tmp:
        env = {
            **os.environ,
            "HOME": str(tmp),
            "SKYDIVE_SESSION_TOKEN_STDIN": "1",
            "SKYDIVE_KEYS_STDIN": "1",
            "SKYDIVE_APP_KEYS": "OPENAI_API_KEY",
        }
        env.pop("SKYDIVE_CONFIG", None)
        r = subprocess.run(
            [
                sys.executable,
                "-m",
                "skydive.interfaces.cli",
                "serve",
                "--port",
                str(free_port()),
                "--provider",
                "fake:demo",
                "--decider",
                "local",
            ],
            input=f'{new_token()}\n{{"PATH": "/tmp/evil"}}\n'.encode(),
            capture_output=True,
            env=env,
            cwd=Path(tmp),
            timeout=30,
        )
        assert r.returncode == 2
        assert b"unexpected variable 'PATH'" in r.stderr and b"/tmp/evil" not in r.stderr
