"""A stopped brain removes its control socket (found during M8: Python 3.12's
asyncio leaves the file, and every brain run left one in ~/.skydive)."""

import asyncio
import socket
import sys
from pathlib import Path

import pytest

from skydive.gateway import hub
from skydive.system.config import Config

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Unix control sockets only")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def home(tmp_path, monkeypatch):
    # A short path: Unix socket paths are limited to about 100 bytes.
    short = Path("/tmp") / f"sd-{tmp_path.name[-8:]}"
    short.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: short))
    yield short
    for f in short.rglob("*"):
        if f.is_file() or f.is_socket():
            f.unlink()
    for d in sorted(short.rglob("*"), reverse=True):
        d.rmdir()
    short.rmdir()


def test_a_stopped_brain_leaves_no_socket_or_token(home, tmp_path):
    port = free_port()
    cfg = Config(data_dir=str(tmp_path / "data"), audit_log=False, cost_log=False)

    async def run():
        task = asyncio.create_task(hub.serve("127.0.0.1", port, cfg))
        path = home / ".skydive" / f"control-{port}.sock"
        for _ in range(200):
            if path.is_socket():
                break
            await asyncio.sleep(0.01)
        assert path.is_socket()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return path

    path = asyncio.run(run())
    assert not path.exists()
    assert not (home / ".skydive" / f"session-{port}.token").exists()


def test_a_socket_another_brain_owns_now_is_left_alone(home):
    d = home / ".skydive"
    d.mkdir(mode=0o700, exist_ok=True)
    path = d / "control-1.sock"
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))
    mine = hub.socket_identity(path)
    s.close()
    path.unlink()
    other = socket.socket(socket.AF_UNIX)
    other.bind(str(path))  # a newer brain took the path
    try:
        hub.remove_socket(path, mine if mine != hub.socket_identity(path) else (0, 0))
        assert path.is_socket()
        hub.remove_socket(path, hub.socket_identity(path))
        assert not path.exists()
    finally:
        other.close()


def test_only_sockets_are_removed(home):
    d = home / ".skydive"
    d.mkdir(mode=0o700, exist_ok=True)
    f = d / "control-2.sock"
    f.write_text("not a socket")
    assert hub.socket_identity(f) is None
    hub.remove_socket(f, None)
    assert f.exists()


async def _wait_for_socket(path):
    for _ in range(300):
        if path.is_socket():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"no control socket at {path}")


def test_a_second_brain_on_the_same_port_leaves_the_first_ones_token_and_socket(home, tmp_path):
    """The second brain fails (port in use) and must not take the running
    brain's token file with it: clients the user runs read that file."""
    import errno

    port = free_port()
    cfg = Config(data_dir=str(tmp_path / "data"), audit_log=False, cost_log=False)
    d = home / ".skydive"

    async def run():
        first = asyncio.create_task(hub.serve("127.0.0.1", port, cfg))
        try:
            await _wait_for_socket(d / f"control-{port}.sock")
            token = (d / f"session-{port}.token").read_text()
            socket_id = hub.socket_identity(d / f"control-{port}.sock")
            with pytest.raises(OSError) as error:
                await asyncio.wait_for(hub.serve("127.0.0.1", port, cfg), 10)
            assert error.value.errno == errno.EADDRINUSE
            assert (d / f"session-{port}.token").read_text() == token
            assert hub.socket_identity(d / f"control-{port}.sock") == socket_id
        finally:
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)

    asyncio.run(run())
    assert not list(d.glob(f"*{port}*"))


def test_a_brain_on_another_loopback_address_of_the_port_is_refused(home, tmp_path):
    """::1 and 127.0.0.1 can both listen on one port, but the control socket
    and token file are per port: a second brain must not replace them."""
    import errno

    port = free_port()
    cfg = Config(data_dir=str(tmp_path / "data"), audit_log=False, cost_log=False)
    d = home / ".skydive"

    async def run():
        first = asyncio.create_task(hub.serve("127.0.0.1", port, cfg))
        try:
            await _wait_for_socket(d / f"control-{port}.sock")
            token = (d / f"session-{port}.token").read_text()
            assert await hub.brain_answers(d / f"control-{port}.sock")
            with pytest.raises(OSError) as error:
                await asyncio.wait_for(hub.serve("::1", port, cfg), 10)
            assert error.value.errno == errno.EADDRINUSE
            assert (d / f"session-{port}.token").read_text() == token
        finally:
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)

    asyncio.run(run())


def test_a_stale_socket_answers_nothing(home):
    d = home / ".skydive"
    d.mkdir(mode=0o700, exist_ok=True)
    path = d / "control-3.sock"
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))  # bound, never listening: what a dead brain leaves
    s.close()
    try:
        assert not asyncio.run(hub.brain_answers(path))
        assert not asyncio.run(hub.brain_answers(d / "control-4.sock"))
    finally:
        path.unlink()


def test_a_windows_endpoint_counts_only_when_its_brain_answers_with_the_token(tmp_path, monkeypatch):
    """Before: any program listening on the endpoint file's old port counted
    as a running brain, so a stale file (the brain was killed) kept every
    later brain from starting. Runs on any OS: Windows' control is TCP."""
    import json as _json

    monkeypatch.setattr(hub.sys, "platform", "win32")  # the probe Windows uses: TCP plus the file's token

    async def run():
        async def hang_up(reader, writer):
            writer.close()

        async def refuse(reader, writer):
            await reader.readline()
            writer.write(b'{"error": "unauthorized"}\n')
            await writer.drain()
            writer.close()

        results = []
        for handler in (hang_up, refuse):
            server = await asyncio.start_server(handler, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            path = tmp_path / f"stale-{handler.__name__}.json"
            path.write_text(_json.dumps({"port": port, "token": "t"}))
            async with server:
                results.append(await hub.brain_answers(path))
        live = tmp_path / "control-live.json"
        control = await hub._start_windows_control(hub.Hub(Config(provider="fake", decider="fake")), live)
        async with control:
            results.append(await hub.brain_answers(live))
        return results

    assert asyncio.run(run()) == [False, False, True]
