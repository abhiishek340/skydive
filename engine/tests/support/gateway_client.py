"""A real client of the real gateway for failure-mode tests: a Hub served on a
test socket, one connected WebSocket whose events are read in the
background (acknowledging commands unless told not to), and a raw HTTP
server that plays a model service failing in a chosen way."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from io import BytesIO
from typing import Any

from PIL import Image
from ws_test_server import socket_dir, ws_endpoint

from skydive.gateway.hub import Hub
from skydive.gateway.session import HEADER, Session
from skydive.system.config import Config

ENDED = ("done", "stopped")


def frame(seq: int, color: str = "white") -> bytes:
    buf = BytesIO()
    Image.new("RGB", (128, 96), color).save(buf, "JPEG")
    return HEADER.pack(1, 0.5, seq) + buf.getvalue()


class Client:
    """One connected client. `events` holds every brain event in order."""

    def __init__(self, ws: Any, hub: Hub):
        self.ws, self.hub = ws, hub
        self.events: list[dict] = []
        self.ack = True  # acknowledge each command ok
        self.closed: BaseException | None = None
        self.session: Session | None = None
        self._new = asyncio.Event()
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                event = json.loads(raw)
                self.events.append(event)
                self._new.set()
                if event["type"] == "computer.commands" and self.ack:
                    for c in event["data"]["cmds"]:
                        await self.send("computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
        except Exception as exc:  # the socket closed: tests look at `closed`
            self.closed = exc
            self._new.set()

    async def send(self, kind: str, **data: Any) -> None:
        await self.ws.send(json.dumps(dict(type=kind, data=data)))

    def of(self, kind: str, **fields: Any) -> list[dict]:
        return [e["data"] for e in self.events if e["type"] == kind and fields.items() <= e["data"].items()]

    async def wait(self, kind: str, timeout: float = 5, **fields: Any) -> dict:
        async with asyncio.timeout(timeout):
            while True:
                if found := self.of(kind, **fields):
                    return found[0]
                if self.closed is not None:
                    raise AssertionError(f"connection closed waiting for {kind}: {self.closed!r}")
                self._new.clear()
                await self._new.wait()

    async def ended(self, task_id: int = 1, timeout: float = 8) -> dict:
        """The task's last task.updated once it is done or stopped, after the
        label went back to Listening."""
        async with asyncio.timeout(timeout):
            while True:
                views = [v for v in self.of("task.updated", task_id=task_id) if v["state"] in ENDED]
                labels = self.of("computer.label.updated")
                if views and labels and labels[-1]["label"] == "Listening":
                    return views[-1]
                self._new.clear()
                await self._new.wait()

    async def send_frame(self, seq: int) -> None:
        await self.ws.send(frame(seq))
        await self.send("media.frame.meta", seq=seq, display=1)

    async def close(self) -> None:
        await self.ws.close()
        self._reader.cancel()
        with suppress(asyncio.CancelledError):
            await self._reader


@asynccontextmanager
async def gateway(cfg: Config, **hub_kwargs: Any):
    """A served Hub; yields a connect(mode=..., **create) coroutine giving a
    Client whose first frame the brain already holds."""
    hub = Hub(cfg, **hub_kwargs)
    clients: list[Client] = []
    with socket_dir() as tmp:
        async with ws_endpoint(hub.websocket, tmp + "/ws") as connect_to:

            async def connect(mode: str = "dry-run", **create: Any) -> Client:
                ws = await connect_to("ws://localhost/v1/session").__aenter__()
                c = Client(ws, hub)
                clients.append(c)
                await c.send("session.create", mode=mode, modes=["dry-run", "background", "drive"], **create)
                created = await c.wait("session.created")
                await c.send_frame(1)
                c.session = next(s for s in hub.sessions if s.id == created["session"])
                await c.session.ring.wait_first()
                return c

            try:
                yield connect
            finally:
                for c in clients:
                    with suppress(Exception):
                        await c.close()


Behaviour = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


class FakeModelServer:
    """A raw HTTP/1.1 server on loopback: every request gets `behaviour`."""

    def __init__(self, behaviour: Behaviour):
        self.behaviour = behaviour
        self.requests = 0
        self.url = ""

    async def __aenter__(self) -> FakeModelServer:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/v1"
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.server.close()

    async def _handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            head = await r.readuntil(b"\r\n\r\n")
            length = 0
            for line in head.split(b"\r\n"):
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":")[1])
            await r.readexactly(length)
            self.requests += 1
            await self.behaviour(r, w)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            with suppress(Exception):
                w.close()


def http_status(code: int, body: str) -> Behaviour:
    async def respond(_r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        data = body.encode()
        w.write(
            f"HTTP/1.1 {code} X\r\ncontent-type: application/json\r\ncontent-length: {len(data)}\r\n"
            "connection: close\r\n\r\n".encode()
            + data
        )
        await w.drain()

    return respond


HANG = None  # an sse() chunk: stop sending and keep the connection open


def sse(chunks: list[str | None], finish: bool = True) -> Behaviour:
    """A chunked event stream of `chunks`; `finish` False drops the
    connection without the final chunk (a reply cut mid-stream)."""

    async def respond(_r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        w.write(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n")
        for c in chunks:
            if c is HANG:
                await asyncio.sleep(3600)
                continue
            data = c.encode()
            w.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
            await w.drain()
        if finish:
            w.write(b"0\r\n\r\n")
            await w.drain()

    return respond


async def hang(_r: asyncio.StreamReader, _w: asyncio.StreamWriter) -> None:
    await asyncio.sleep(3600)


def delta(text: str) -> str:
    return "data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": text}}]}) + "\n\n"
