"""End to end: a real `skydive serve` started the way the app starts it (S-03).

The token goes in on stdin; an unauthenticated client and a replayed proof are
refused; the right proof gets the brain's proof back; the token file is
owner-only and removed when the brain exits. Loopback only, no model calls.
"""

import asyncio
import json
import os
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
from ws_test_server import socket_dir

from skydive.gateway.auth import BRAIN, CLIENT, new_token, proof

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX token file modes and signals")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def brain():
    # A short HOME: the control socket under ~/.skydive must fit the unix path limit.
    with socket_dir() as tmp:
        yield from _brain(Path(tmp))


def _brain(tmp_path):
    port, token = free_port(), new_token()
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "SKYDIVE_SESSION_TOKEN_STDIN": "1",
        "SKYDIVE_EXIT_WITH_APP": "1",
        "PYTHONUNBUFFERED": "1",
    }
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
            "fake:demo",
            "--decider",
            "local",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=tmp_path,
    )
    p.stdin.write((token + "\n").encode())
    p.stdin.flush()
    deadline = time.time() + 20
    token_file = tmp_path / ".skydive" / f"session-{port}.token"
    while time.time() < deadline:
        # Ready once it listens and has published its token: the file is
        # written just after the bind, so a slow machine can see the port first.
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0 and token_file.exists():
                break
        assert p.poll() is None, p.stdout.read().decode()
        time.sleep(0.1)
    else:
        p.kill()
        pytest.fail("brain did not start")
    try:
        yield p, port, token, tmp_path
    finally:
        p.stdin.close()  # as when the app goes away
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


async def hello(port, data):
    async with connect(f"ws://127.0.0.1:{port}/v1/session", proxy=None) as ws:
        await ws.send(json.dumps({"type": "session.create", "data": {"mode": "dry-run", "modes": ["dry-run"], **data}}))
        try:
            async with asyncio.timeout(5):
                return json.loads(await ws.recv()), None
        except ConnectionClosed as exc:
            return None, exc


def test_app_started_brain_requires_and_returns_proofs(brain):
    p, port, token, home = brain
    path = home / ".skydive" / f"session-{port}.token"
    assert path.read_text().strip() == token
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    ev, closed = asyncio.run(hello(port, {}))
    assert ev is None and closed.rcvd.code == 1008 and "authentication failed" in closed.rcvd.reason

    nonce = os.urandom(16).hex()
    auth = {"nonce": nonce, "proof": proof(token, CLIENT, nonce)}
    ev, closed = asyncio.run(hello(port, {"auth": auth}))
    assert closed is None and ev["type"] == "session.created"
    assert ev["data"]["auth"] == {"proof": proof(token, BRAIN, nonce)}

    ev, closed = asyncio.run(hello(port, {"auth": auth}))  # the same proof again
    assert ev is None and "replayed" in closed.rcvd.reason


def test_token_file_goes_away_with_the_brain(brain):
    p, port, token, home = brain
    path = home / ".skydive" / f"session-{port}.token"
    assert path.exists()
    p.stdin.close()
    p.wait(10)
    assert not path.exists()
