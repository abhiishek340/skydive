"""Session authentication between a client and the brain (S-03, server/auth.py).

A brain the app starts requires every client to prove it knows the run's token;
the brain proves it back in session.created so the client streams nothing to a
process that grabbed the port first.
"""

import asyncio
import io
import json
import os
import stat
import sys
import types

import pytest
from websockets.exceptions import ConnectionClosed
from ws_test_server import socket_dir, ws_connection

from skydive.gateway import auth
from skydive.gateway.auth import BRAIN, CLIENT, Authenticator, AuthError, proof
from skydive.gateway.hub import Hub
from skydive.interfaces import cli
from skydive.interfaces.commands import serve as serve_cmd
from skydive.system.config import Config

TOKEN = "a" * 64
NONCE = "0123456789abcdef" * 2


def claim(token=TOKEN, nonce=NONCE):
    return {"nonce": nonce, "proof": proof(token, CLIENT, nonce)}


# Pinned with Python's hmac; macos/Tests/SkyDiveCoreTests/SessionAuthTests.swift pins the same values.
KNOWN_CLIENT = "fee221d0d157ead54daacecd618a3286e7eea897ef3b5f6d62ab1d442ae2ff19"
KNOWN_BRAIN = "aa3317e0b88462c5c741a80e4d4eefbc6da3e7aa6ac64912451d96a11d491637"


def test_known_vectors_match_the_swift_client():
    assert proof(TOKEN, CLIENT, NONCE) == KNOWN_CLIENT
    assert proof(TOKEN, BRAIN, NONCE) == KNOWN_BRAIN


def test_a_valid_proof_gets_the_brains_proof_back():
    a = Authenticator(TOKEN, required=True)
    assert a.check({"auth": claim()}) == {"proof": proof(TOKEN, BRAIN, NONCE)}


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"auth": None},
        {"auth": "x"},
        {"auth": {"nonce": NONCE}},
        {"auth": {"nonce": NONCE, "proof": "0" * 64}},
        {"auth": {"nonce": "short", "proof": proof(TOKEN, CLIENT, "short")}},
        {"auth": {"nonce": NONCE.upper(), "proof": proof(TOKEN, CLIENT, NONCE.upper())}},
        {"auth": {**claim(), "extra": 1}},
        {"auth": claim(token="b" * 64)},
    ],
)
def test_required_auth_refuses_anything_but_a_valid_proof(data):
    with pytest.raises(AuthError):
        Authenticator(TOKEN, required=True).check(data)


def test_a_replayed_proof_is_refused():
    a = Authenticator(TOKEN, required=True)
    a.check({"auth": claim()})
    with pytest.raises(AuthError, match="replayed"):
        a.check({"auth": claim()})


def test_optional_auth_accepts_no_proof_but_never_a_wrong_one():
    a = Authenticator(TOKEN, required=False)
    assert a.check({}) is None
    with pytest.raises(AuthError):
        a.check({"auth": claim(token="b" * 64)})


def test_bad_tokens_are_refused_up_front():
    for bad in ("", "abc", "A" * 64, "g" * 64):
        with pytest.raises(ValueError):
            Authenticator(bad, required=True)
    with pytest.raises(ValueError):
        Authenticator(None, required=True)


async def _handshake(hub, data):
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await ws.send(json.dumps({"type": "session.create", "data": data}))
            try:
                async with asyncio.timeout(5):
                    return json.loads(await ws.recv()), None
            except ConnectionClosed as exc:
                return None, exc


BASE = {"mode": "dry-run", "modes": ["dry-run"]}


def test_hub_sends_its_proof_in_session_created():
    hub = Hub(Config(provider="fake:demo", decider="local"), Authenticator(TOKEN, required=True))
    ev, closed = asyncio.run(_handshake(hub, {**BASE, "auth": claim()}))
    assert closed is None and ev["type"] == "session.created"
    assert ev["data"]["auth"] == {"proof": proof(TOKEN, BRAIN, NONCE)}


@pytest.mark.parametrize("data", [BASE, {**BASE, "auth": claim(token="b" * 64)}])
def test_hub_refuses_an_unproven_client_before_it_gets_anything(data, capsys):
    hub = Hub(Config(provider="fake:demo", decider="local"), Authenticator(TOKEN, required=True))
    ev, closed = asyncio.run(_handshake(hub, data))
    assert ev is None and closed is not None
    assert closed.rcvd is not None and closed.rcvd.code == 1008
    assert "authentication failed" in closed.rcvd.reason
    assert not hub.sessions
    assert "refused a session" in capsys.readouterr().err


def test_optional_hub_accepts_old_clients_and_says_so(capsys):
    hub = Hub(Config(provider="fake:demo", decider="local"), Authenticator(TOKEN, required=False))
    ev, closed = asyncio.run(_handshake(hub, BASE))
    assert closed is None and ev["type"] == "session.created" and "auth" not in ev["data"]
    assert "unauthenticated client" in capsys.readouterr().err


def test_hub_without_an_authenticator_behaves_as_before():
    ev, closed = asyncio.run(_handshake(Hub(Config(provider="fake:demo", decider="local")), BASE))
    assert closed is None and ev["type"] == "session.created" and "auth" not in ev["data"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_token_file_is_owner_only_and_removed_only_by_its_own_run(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(auth.Path, "home", classmethod(lambda cls: tmp_path))
    path = auth.write_token(8765, TOKEN)
    assert path == tmp_path / ".skydive" / "session-8765.token"
    assert path.read_text() == TOKEN + "\n"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    auth.write_token(8765, "b" * 64)  # a newer brain took the port over
    auth.remove_token(8765, TOKEN)
    assert path.exists()
    auth.remove_token(8765, "b" * 64)
    assert not path.exists()


def test_token_line_from_the_apps_stdin():
    stream = io.BytesIO((TOKEN + "\n").encode() + b"rest of the pipe")
    assert auth.read_token_line(stream) == TOKEN
    assert stream.read() == b"rest of the pipe"  # the exit-with-app watcher keeps reading
    for bad in (b"", b"\n", b"not a token\n", ("A" * 64 + "\n").encode()):
        with pytest.raises(ValueError):
            auth.read_token_line(io.BytesIO(bad))


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "127.0.0.2", "::ffff:127.0.0.1", "localhost."])
def test_loopback_hosts(host):
    assert auth.is_loopback(host)


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "::", "example.com"])
def test_non_loopback_hosts(host):
    assert not auth.is_loopback(host)


def _serve_args(**kw):
    base = dict(host="127.0.0.1", port=8765, allow_unauthenticated=False, allow_remote=False, runs_dir=None)
    base.update(kw)
    return types.SimpleNamespace(**base)


def test_serve_refuses_a_non_loopback_host_without_allow_remote(monkeypatch, capsys):
    monkeypatch.setattr(serve_cmd, "config_from_args", lambda a: Config(provider="fake:demo", decider="local"))
    assert cli.cmd_serve(_serve_args(host="0.0.0.0")) == 2
    assert "--allow-remote" in capsys.readouterr().err


def test_a_remote_brain_never_accepts_unauthenticated_clients(monkeypatch, capsys):
    monkeypatch.setattr(serve_cmd, "config_from_args", lambda a: Config(provider="fake:demo", decider="local"))
    assert cli.cmd_serve(_serve_args(host="0.0.0.0", allow_remote=True, allow_unauthenticated=True)) == 2
    assert "--allow-unauthenticated" in capsys.readouterr().err


def _run_serve(monkeypatch, args, stdin=b""):
    seen = {}

    async def fake_serve(host, port, cfg, *, token=None, require_auth=False):
        seen.update(host=host, token=token, require_auth=require_auth)

    import skydive.gateway.hub as server

    monkeypatch.setattr(server, "serve", fake_serve)
    monkeypatch.setattr(serve_cmd, "config_from_args", lambda a: Config(provider="fake:demo", decider="local"))
    monkeypatch.setattr(serve_cmd, "exit_with_app", lambda stdin=None: None)
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(stdin)))
    rc = cli.cmd_serve(args)
    return rc, seen


def test_serve_takes_the_apps_token_from_stdin_and_requires_auth(monkeypatch):
    monkeypatch.setenv("SKYDIVE_SESSION_TOKEN_STDIN", "1")
    rc, seen = _run_serve(monkeypatch, _serve_args(), stdin=(TOKEN + "\n").encode())
    assert rc in (None, 0) and seen == {"host": "127.0.0.1", "token": TOKEN, "require_auth": True}


def test_serve_refuses_to_start_when_the_app_sent_no_token(monkeypatch, capsys):
    monkeypatch.setenv("SKYDIVE_SESSION_TOKEN_STDIN", "1")
    rc, seen = _run_serve(monkeypatch, _serve_args(), stdin=b"")
    assert rc == 2 and not seen
    assert "session token" in capsys.readouterr().err


def test_every_brain_requires_auth_unless_unauthenticated_clients_are_allowed(monkeypatch):
    monkeypatch.delenv("SKYDIVE_SESSION_TOKEN_STDIN", raising=False)
    _, seen = _run_serve(monkeypatch, _serve_args())
    assert seen["token"] is None and seen["require_auth"] is True  # a hand-started brain makes its own token
    _, seen = _run_serve(monkeypatch, _serve_args(allow_unauthenticated=True))
    assert seen["require_auth"] is False
    _, seen = _run_serve(monkeypatch, _serve_args(host="0.0.0.0", allow_remote=True))
    assert seen["require_auth"] is True
