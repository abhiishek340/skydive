"""A brain on a loopback port and a client that speaks the protocol to it.

The brain is the real Hub, served the way native/scripts/fake_brain.py and
`skydive serve` serve it: TCP on 127.0.0.1, the session handshake required.
The client follows spec/skydive-protocol.v1.json: it proves the token, checks
the brain's proof, and validates every frame the brain sends against the
spec. Like an app, it acknowledges commands (dry-run: nothing is posted),
answers element queries from its target app and confirmations by its policy.
No model, no key, no network beyond 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager, suppress
from io import BytesIO
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from PIL import Image
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from skydive.gateway.auth import BRAIN, CLIENT, Authenticator, new_token, proof
from skydive.gateway.hub import Hub
from skydive.gateway.session import HEADER
from skydive.system.config import Config

SPEC_PATH = Path(__file__).resolve().parents[3] / "spec" / "skydive-protocol.v1.json"
VALIDATOR = Draft202012Validator(json.loads(SPEC_PATH.read_text(encoding="utf-8")))
WAIT_S = 10.0
FRAME_GAP_S = 0.2


def jpeg(w: int = 1280, h: int = 831, color: str = "white") -> bytes:
    b = BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return b.getvalue()


@asynccontextmanager
async def brain(cfg: Config):
    """Yield (hub, url, token) for a brain on a free loopback port."""
    token = new_token()
    hub = Hub(cfg, Authenticator(token, required=True))
    async with serve(hub.websocket, "127.0.0.1", 0, max_size=8 << 20, origins=[None]) as server:
        port = server.sockets[0].getsockname()[1]
        yield hub, f"ws://127.0.0.1:{port}/v1/session", token


class ProtocolClient:
    """One client session. `events` holds every brain frame, in order."""

    def __init__(
        self,
        ws: Any,
        *,
        approve: bool = False,
        elements: list[dict] | None = None,
        size=(1280, 831),
        observed: dict | None = None,
        captures: bool = False,
    ):
        self.ws = ws
        # Each frame says its pixels were captured as it was sent (`captured`),
        # as a client that grabs every frame afresh would.
        self.captures = captures
        self.approve = approve
        # What each acknowledgement says happened (`observed`), e.g. {"via": "ax-press"}.
        self.observed = observed or {"via": "dry-run"}
        self.elements = elements or []
        self.size = size
        self.events: list[dict] = []
        self.acked: list[dict] = []  # every command this client acknowledged
        self.asked: list[dict] = []  # every confirmation it answered
        self.seq = 0
        self.t0 = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self.t0

    async def send(self, kind: str, **data: Any) -> None:
        ev = {"type": kind, "data": data}
        errors = sorted(VALIDATOR.iter_errors(ev), key=str)
        assert not errors, f"this client sent {kind} off the spec: {errors[0].message}: {ev}"
        await self.ws.send(json.dumps(ev))

    async def frame(self, color: str = "white") -> None:
        """One screen frame and its metadata, as a client streams them."""
        self.seq += 1
        w, h = self.size
        ts = self.now()
        await self.ws.send(HEADER.pack(1, ts, self.seq) + jpeg(w, h, color))
        captured = {"captured": ts} if self.captures else {}
        await self.send("media.frame.meta", seq=self.seq, width=w, height=h, display=1, scale=1.0, **captured)

    async def audio(self, pcm: bytes) -> None:
        await self.ws.send(HEADER.pack(2, self.now(), 0) + pcm)

    async def _answer(self, ev: dict) -> None:
        kind, d = ev["type"], ev["data"]
        if kind == "computer.commands":
            for c in d["cmds"]:
                self.acked.append(c)
                await self.send(
                    "computer.command.results",
                    results=[{"cmd_id": c["cmd_id"], "ok": True, "at": self.now(), "observed": self.observed}],
                )
        elif kind == "ax.query":
            w, h = self.size
            await self.send("ax.result", query_id=d["query_id"], app=d.get("app"), elements=self.elements, frame=[w, h])
        elif kind == "confirm.request":
            self.asked.append(d)
            await self.send("confirm.reply", confirm_id=d["confirm_id"], approved=self.approve)

    async def next(self, timeout: float = WAIT_S) -> dict:
        """The next text frame from the brain (validated, answered)."""
        async with asyncio.timeout(timeout):
            while True:
                msg = await self.ws.recv()
                if isinstance(msg, bytes):
                    continue  # agent voice
                ev = json.loads(msg)
                errors = sorted(VALIDATOR.iter_errors(ev), key=str)
                assert not errors, f"{ev['type']} does not match the spec: {errors[0].message}: {ev}"
                self.events.append(ev)
                await self._answer(ev)
                return ev

    async def until(self, kind: str, timeout: float = WAIT_S, **fields: Any) -> dict:
        """Read until a `kind` event whose data holds `fields`; returns its data."""
        try:
            async with asyncio.timeout(timeout):
                while True:
                    ev = await self.next(timeout)
                    if ev["type"] == kind and fields.items() <= ev["data"].items():
                        return ev["data"]
        except TimeoutError:
            seen = [(e["type"], e["data"]) for e in self.events[-12:]]
            raise AssertionError(f"no {kind} {fields} within {timeout} s; the last events: {seen}") from None

    def seen(self, kind: str) -> list[dict]:
        return [e["data"] for e in self.events if e["type"] == kind]


@asynccontextmanager
async def session(url: str, token: str, *, mode: str = "dry-run", capabilities=(), **opts: Any):
    """Open a session with the handshake (checking the brain's proof) and
    one frame sent; yield the client."""
    create = dict(opts.pop("create", {}))
    async with connect(url, proxy=None, max_size=8 << 20) as ws:
        c = ProtocolClient(ws, **opts)
        nonce = os.urandom(16).hex()
        await c.send(
            "session.create",
            client="skydive-e2e/0.1",
            mode=mode,
            modes=sorted({"dry-run", mode}),
            displays=[{"id": 1, "width_pt": c.size[0], "height_pt": c.size[1], "scale": 1.0, "origin": [0, 0]}],
            capabilities=list(capabilities),
            auth={"nonce": nonce, "proof": proof(token, CLIENT, nonce)},
            **create,
        )
        created = await c.until("session.created")
        assert created["auth"]["proof"] == proof(token, BRAIN, nonce), "the brain proved the token"
        await c.frame()

        async def stream() -> None:  # the screen, a few frames a second, as an app streams it
            while True:
                await asyncio.sleep(FRAME_GAP_S)
                await c.frame()

        frames = asyncio.create_task(stream())
        try:
            yield c
        finally:
            frames.cancel()
            with suppress(asyncio.CancelledError, ConnectionClosed):
                await frames
