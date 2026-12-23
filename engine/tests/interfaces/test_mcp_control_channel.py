"""The MCP server's control channel to the brain: requests past asyncio's
64 KiB default line (an act of long `type` lines, a request in emoji) reach
the brain, and a request past the channel's limit fails with words, not
"Separator is found, but chunk is longer than limit" or a broken pipe."""

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from skydive.gateway import hub
from skydive.interfaces.mcp_server import Bridge
from skydive.system.config import Config

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Unix control sockets only")


class EchoSession:
    async def call(self, op, **args):
        return {"op": op, "chars": sum(len(line) for line in args.get("lines", []))}


@pytest.fixture
def control(monkeypatch):
    """A brain's control socket on a short path, with one app session."""
    # Unique per run: a name built from the test's name collides with another test run on the same machine.
    short = Path(tempfile.mkdtemp(prefix="sd-mcp-", dir="/tmp"))
    path = short / "control.sock"
    monkeypatch.setattr("skydive.interfaces.mcp_server.socket_path", lambda _port: path)
    monkeypatch.setattr("skydive.interfaces.mcp_server.load_config", lambda: Config(provider="fake", decider="fake"))
    h = hub.Hub(Config(audit_log=False, cost_log=False))
    h.sessions.add(EchoSession())
    yield h, path
    shutil.rmtree(short, ignore_errors=True)


def serve_control(h, path):
    return hub.start_unix_control(h, path)  # as `skydive serve` starts it


def test_an_act_past_64_kib_reaches_the_brain(control):
    h, path = control
    lines = ['type "' + "😀" * 1500 + '"'] * 40  # every emoji is 12 bytes of JSON

    async def run():
        server = await serve_control(h, path)
        bridge = Bridge()
        try:
            async with server:
                return await bridge.call("act", lines=lines)
        finally:
            await bridge.close()

    assert len(json.dumps({"lines": lines})) > 64 << 10
    assert asyncio.run(run()) == {"op": "act", "chars": sum(len(line) for line in lines)}


def test_a_request_past_the_limit_is_refused_in_words(control):
    h, path = control

    async def run():
        server = await serve_control(h, path)
        bridge = Bridge()
        try:
            async with server:
                with pytest.raises(ValueError, match="too large for the brain's control channel"):
                    await bridge.call("act", lines=["x" * (hub.CONTROL_LIMIT + 1)])
                # The brain says so too, to a client that sends one anyway.
                reader, writer = await asyncio.open_unix_connection(path, limit=hub.CONTROL_LIMIT * 2)
                writer.write(b'{"op": "act", "lines": ["' + b"x" * (hub.CONTROL_LIMIT + 1) + b'"]}\n')
                await writer.drain()
                answer = json.loads(await reader.readline())
                writer.close()
                return answer
        finally:
            await bridge.close()

    assert asyncio.run(run()) == {"error": hub.CONTROL_TOO_LARGE}


def test_a_brain_that_hangs_up_is_reported_in_words(control):
    _h, path = control

    async def hang_up(reader, writer):
        writer.close()

    async def run():
        server = await asyncio.start_unix_server(hang_up, path)
        bridge = Bridge()
        try:
            async with server:
                with pytest.raises(ValueError, match="closed the control channel without an answer"):
                    await bridge.call("tasks")
        finally:
            await bridge.close()

    asyncio.run(run())
