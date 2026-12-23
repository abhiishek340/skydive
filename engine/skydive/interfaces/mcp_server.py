"""SkyDive MCP tools. The app is the only live input backend."""

import asyncio
import functools
import hmac
import json
import os
import sys
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal, ParamSpec, TypeVar

from mcp import MCPError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ImageContent, TextContent
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from skydive.gateway.hub import CONTROL_LIMIT, CONTROL_TOO_LARGE, Session, socket_path
from skydive.system.config import load_config

Mode = Literal["dry-run", "background", "drive", "guide"]
P = ParamSpec("P")
T = TypeVar("T")


def shows_errors(tool: Callable[P, Coroutine[Any, Any, T]]) -> Callable[P, Coroutine[Any, Any, T]]:
    """Report a failed call to the client as "Error executing tool <name>: <reason>".
    mcp 2 withholds the reason of any exception but ToolError; SkyDive's reasons
    (the brain's refusals, such as drive without consent) are meant for the client."""

    @functools.wraps(tool)
    async def call(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await tool(*args, **kwargs)
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise ToolError(str(exc)) from exc

    return call


class SetupError(ValueError):
    """`skydive mcp` cannot start as asked: said in one line, not a traceback."""


def http_token() -> str:
    token = os.environ.get("SKYDIVE_MCP_TOKEN", "")
    if len(token) < 32 or not token.isascii() or not token.isprintable() or " " in token:
        raise SetupError("Set SKYDIVE_MCP_TOKEN to a random token (32+ printable ASCII characters, no spaces)")
    return token


def http_address(http: str) -> tuple[str, int]:
    """(host, port) of `--http 127.0.0.1:PORT`: loopback only."""
    host, sep, port = http.rpartition(":")
    if not sep or host != "127.0.0.1":
        raise SetupError(f"--http takes 127.0.0.1:PORT (MCP HTTP is loopback only), got {http!r}")
    if not (port.isascii() and port.isdigit()) or not 1 <= int(port) <= 65535:
        raise SetupError(f"--http needs a port from 1 to 65535, got {port!r}")
    return host, int(port)


class LocalHTTP(MCPServer):
    """Stateless streamable HTTP on loopback, behind a bearer token. mcp 2 takes
    the binding and stateless_http per app or run, not per server, so they are
    fixed here."""

    def __init__(self, name: str, host: str, port: int) -> None:
        super().__init__(name)
        self.host, self.port = host, port

    async def run_streamable_http_async(self, **kwargs: Any) -> None:
        kwargs.update(host=self.host, port=self.port, stateless_http=True)
        await super().run_streamable_http_async(**kwargs)

    def streamable_http_app(self, **kwargs: Any) -> Starlette:
        expected = http_token().encode()
        kwargs.update(stateless_http=True, host=self.host)
        app = super().streamable_http_app(**kwargs)

        def authenticate(next_app: ASGIApp) -> ASGIApp:
            async def handle(scope: Scope, receive: Receive, send: Send) -> None:
                if scope["type"] == "http":
                    values = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
                    # The scheme is case-insensitive (RFC 9110 11.1): "bearer" is fine too.
                    scheme, _, presented = values[0].partition(b" ") if len(values) == 1 else (b"", b"", b"")
                    if scheme.lower() != b"bearer" or not hmac.compare_digest(presented, expected):
                        return await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(
                            scope, receive, send
                        )
                await next_app(scope, receive, send)

            return handle

        app.add_middleware(authenticate)
        return app


class Decision(BaseModel):
    name: str
    kind: Literal["predicate", "choice", "score"]
    instructions: str
    options: list[str] | None = None
    levels: int | None = Field(None, ge=2, le=10)


class Bridge:
    def __init__(self) -> None:
        self.local: Session | None = None

    async def close(self) -> None:
        if self.local:
            await self.local.close()
            self.local = None

    @staticmethod
    async def _open_windows(path: str | Path) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, str] | None:
        """(reader, writer, token) for the brain's loopback control port, or
        None when no brain is running (missing, stale or malformed endpoint)."""
        try:
            endpoint = json.loads(Path(path).read_text(encoding="utf-8"))
            port, token = int(endpoint["port"]), endpoint["token"]
            if not isinstance(token, str):
                return None
            reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port, limit=16 << 20), 5)
        except (OSError, ValueError, KeyError, TypeError, TimeoutError):
            return None
        return reader, writer, token

    async def call(self, op: str, **args: Any) -> Any:
        path = socket_path(int(os.getenv("SKYDIVE_PORT", "8765")))
        conn: tuple[asyncio.StreamReader, asyncio.StreamWriter, str | None] | None = None
        if sys.platform == "win32":
            conn = await self._open_windows(path)
        else:
            try:
                reader, writer = await asyncio.open_unix_connection(path, limit=16 << 20)
                conn = reader, writer, None
            except (FileNotFoundError, ConnectionRefusedError):
                pass
        if conn is not None:
            reader, writer, token = conn
            request = dict(op=op, **args)
            if token is not None:
                request["token"] = token
            try:
                line = json.dumps(request).encode() + b"\n"
                if len(line) > CONTROL_LIMIT:
                    raise ValueError(CONTROL_TOO_LARGE)
                try:
                    writer.write(line)
                    await writer.drain()
                    raw = await reader.readline()
                except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError) as exc:
                    # Linux reports a brain that hung up before reading as a reset.
                    raise ValueError("the brain closed the control channel without an answer") from exc
                except (ConnectionError, ValueError) as exc:  # an answer past the read limit, or another failure
                    raise ValueError(f"the brain's control channel failed: {type(exc).__name__}") from exc
                if not raw:
                    raise ValueError("the brain closed the control channel without an answer")
                response = json.loads(raw)
            finally:
                writer.close()
            if token is not None and response.get("error") == "unauthorized":
                response = {}  # endpoint file from an older run: use the local session
            if "error" in response:
                raise ValueError(response["error"])
            if "value" in response:
                await self.close()
                return response["value"]
        if not self.local:
            self.local = Session(load_config())
        return await self.local.call(op, **args)


def build(bridge: Bridge | None = None, host: str = "127.0.0.1", port: int = 8766, *, http: bool = False) -> MCPServer:
    bridge = bridge or Bridge()

    @asynccontextmanager
    async def lifespan(server: MCPServer) -> AsyncIterator[dict]:
        try:
            yield {}
        finally:
            await bridge.close()

    m: MCPServer = LocalHTTP("skydive", host, port) if http else MCPServer("skydive", lifespan=lifespan)

    # structured_output=False: the return annotation is for the type checker; the tool
    # still publishes no output schema and returns plain text and image content.
    @m.tool(structured_output=False)
    @shows_errors
    async def skydive_observe() -> list[TextContent | ImageContent]:
        """Return the latest JPEG, frame sequence, mode, label and task states."""
        data = await bridge.call("observe")
        jpeg = data.pop("jpeg")
        return [
            TextContent(type="text", text=json.dumps(data)),
            ImageContent(type="image", data=jpeg, mime_type="image/jpeg"),
        ]

    @m.tool()
    @shows_errors
    async def skydive_run_task(
        text: str,
        mode: Mode | None = None,
        provider: str | None = None,
        decider: str | None = None,
    ) -> dict:
        """Start a task in `mode`, or in the app's current mode (Background by default; dry-run
        without the app). Poll skydive_task_status with task_id. Drive needs explicit app consent.

        `provider` and `decider` are accepted for compatibility but have no effect: the user's
        configured model plans the task and the user's configured safety decider checks it. Only
        a scripted provider (fake:...) is passed on, and it stays dry-run only."""
        return await bridge.call("run_task", text=text, mode=mode, provider=provider, decider=decider)

    @m.tool()
    @shows_errors
    async def skydive_task_status(id: int) -> dict:
        """Look up one task by numeric ID, including notes and completion state."""
        return await bridge.call("task_status", id=id)

    @m.tool()
    @shows_errors
    async def skydive_tasks() -> list[dict]:
        """List this session's active, queued, done and stopped tasks."""
        return await bridge.call("tasks")

    @m.tool()
    @shows_errors
    async def skydive_act(lines: list[str]) -> list[str]:
        """Run validated command lines in order through safety in the current mode. Coordinates are JPEG pixels."""
        return await bridge.call("act", lines=lines)

    @m.tool()
    @shows_errors
    async def skydive_point(instruction: str) -> list[str]:
        """Hand one short mouse step, e.g. 'Click the "Apply" button', to the pointer lane (Dexter).
        Its clicks, moves and scrolls run through safety in the current mode. Needs SKYDIVE_POINTER
        and a client capturing one target app."""
        quoted = instruction.replace("\\", "\\\\").replace('"', '\\"')
        return await bridge.call("act", lines=[f'point "{quoted}"'])

    @m.tool()
    @shows_errors
    async def skydive_decide(questions: list[Decision]) -> list[dict]:
        """Ask predicate, choice (options) or score (levels) questions about the screen without acting."""
        return await bridge.call("decide", questions=[q.model_dump() for q in questions])

    @m.tool()
    @shows_errors
    async def skydive_stop() -> dict:
        """Cancel the current task and pending commands. A fresh frame is required to resume."""
        return await bridge.call("stop")

    @m.tool()
    @shows_errors
    async def skydive_set_mode(mode: Mode) -> dict:
        """Select a supported input mode while idle. Only the app can grant drive consent."""
        return await bridge.call("set_mode", mode=mode)

    return m


def run(http: str | None) -> None:
    """Raises SetupError for a bad --http or token."""
    if not http:
        build().run()
        return
    host, port = http_address(http)
    http_token()  # before anything starts

    async def serve_http() -> None:
        # A shared local brain must survive individual stateless HTTP requests.
        bridge = Bridge()
        try:
            await build(bridge, host, port, http=True).run_streamable_http_async()
        finally:
            await bridge.close()

    asyncio.run(serve_http())
