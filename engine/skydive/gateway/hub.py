"""WebSocket sessions and an owner-only local control channel.

POSIX uses a unix socket in ~/.skydive (0700). Windows has no asyncio unix
server, so there the control channel is a loopback TCP port; its port and a
random per-run token go to ~/.skydive/control-<port>.json, protected by the
user profile's ACLs, and every request must carry that token.
"""

from __future__ import annotations

import asyncio
import errno
import hmac
import json
import logging
import os
import secrets
import stat
import sys
import tempfile
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from types import FrameType
from typing import Any

from websockets.asyncio.server import ServerConnection
from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosed, InvalidMessage, InvalidUpgrade

from skydive.agent.external_tools import ExternalTools
from skydive.gateway.auth import Authenticator, AuthError, new_token, remove_token, write_token
from skydive.gateway.session import Session, report_failure
from skydive.gateway.session import log as brain_log
from skydive.models.costs import CostMeter
from skydive.policy.audit import AuditLog
from skydive.policy.never_touch import NeverTouchRefused
from skydive.storage import pictures
from skydive.storage.queue import QueueStore
from skydive.system.config import AUDIT_FOLDER, Config
from skydive.system.telemetry import prune_run_logs

# The longest control request line (MCP and friends): an act of many long
# `type` lines, or a request of MAX_REQUEST_CHARS emoji, is far past
# asyncio's 64 KiB default but well inside this.
CONTROL_LIMIT = 4 << 20
CONTROL_TOO_LARGE = f"the request is too large for the brain's control channel (at most {CONTROL_LIMIT >> 20} MiB)"


def socket_path(port: int) -> Path:
    directory = Path.home() / ".skydive"
    if sys.platform == "win32":
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"control-{port}.json"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.stat()
    if info.st_uid == os.getuid() and info.st_mode & 0o077 and not info.st_mode & 0o022:
        # Made earlier under the default umask: others could read it but never
        # write to it, so nothing can have been planted and tightening is safe.
        directory.chmod(0o700)
        info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("~/.skydive must be private (0700)")
    return directory / f"control-{port}.sock"


class Hub:
    def __init__(
        self,
        cfg: Config,
        auth: Authenticator | None = None,
        audit: AuditLog | None = None,
        meter: CostMeter | None = None,
        tools: ExternalTools | None = None,
        queue_store: QueueStore | None = None,
    ):
        self.cfg = cfg
        # The saved request queue (P-30): serve() keeps one per brain port;
        # tests and embedded hubs keep none.
        self.queue_store = queue_store
        # The external MCP tools (T11.6): one set of servers per brain, shared by its sessions.
        self.tools = tools
        self.meter = meter  # serve() opens the cost ledger; tests and embedded hubs run without
        self.audit = audit  # serve() opens one per brain; tests and embedded hubs run without
        self.sessions: set[Session] = set()
        # None: no token (tests, embedded use); every client is accepted.
        self.auth = auth

    async def websocket(self, ws: ServerConnection) -> None:
        if ws.request is None or ws.request.path != "/v1/session":
            await ws.close(1008, "expected /v1/session")
            return
        s = Session(self.cfg, ws, audit=self.audit, meter=self.meter, tools=self.tools, queue_store=self.queue_store)
        try:
            raw = await asyncio.wait_for(ws.recv(), 10)
            if not isinstance(raw, str):
                raise ValueError
            first = json.loads(raw)
            if not isinstance(first["data"], dict):
                raise ValueError
            if first["type"] != "session.create":
                raise ValueError
            proof = self.auth.check(first["data"]) if self.auth else None
            if proof is None and self.auth is not None:
                brain_log("an unauthenticated client connected: allowed only because of --allow-unauthenticated")
            await s.create(first["data"], auth=proof)
            self.sessions.add(s)
            async for msg in ws:
                try:
                    await s.receive(msg)
                except Exception as exc:
                    if not await report_failure(s.emit, exc):
                        raise
        except AuthError as exc:
            brain_log(f"refused a session: {exc}")
            await ws.close(1008, f"authentication failed: {exc}")
        except NeverTouchRefused as exc:
            brain_log(f"refused a session: {exc}")
            await ws.close(1008, f"never touch: {exc}"[:120])
        except (ValueError, TypeError, KeyError, IndexError, RecursionError, TimeoutError):
            await ws.close(1008, "invalid session.create or missing consent")
        except ConnectionClosed:
            pass
        finally:
            self.sessions.discard(s)
            await s.close()

    async def control(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, token: str | None = None
    ) -> None:
        try:
            try:
                line = await asyncio.wait_for(reader.readline(), 5)
            except ValueError:  # past CONTROL_LIMIT (asyncio.LimitOverrunError)
                raise ValueError(CONTROL_TOO_LARGE) from None
            req = json.loads(line)
            if token is not None:  # Windows loopback port: anyone local can connect
                presented = req.pop("token", None) if isinstance(req, dict) else None
                if not isinstance(presented, str) or not hmac.compare_digest(presented, token):
                    raise ValueError("unauthorized")
            result: dict[str, Any]
            if not self.sessions:
                result = {"offline": True}
            elif len(self.sessions) > 1:
                raise ValueError("connect only one app for MCP control")
            else:
                result = {"value": await next(iter(self.sessions)).call(**req)}
        except ValueError as exc:
            result = {"error": str(exc)}
        except Exception:
            result = {"error": "control request failed"}
        try:
            writer.write(json.dumps(result).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()


class _WindowsControl:
    """Loopback control server plus its endpoint file, removed on exit."""

    def __init__(self, server: asyncio.Server, path: Path):
        self.server = server
        self.path = path

    async def __aenter__(self) -> _WindowsControl:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        self.path.unlink(missing_ok=True)
        self.server.close()
        await self.server.wait_closed()
        return False


async def _start_windows_control(hub: Hub, path: Path) -> _WindowsControl:
    token = secrets.token_hex(32)
    server = await asyncio.start_server(
        lambda r, w: hub.control(r, w, token=token), "127.0.0.1", 0, limit=CONTROL_LIMIT
    )
    path = Path(path)
    tmp = None
    try:
        fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"port": server.sockets[0].getsockname()[1], "token": token}))
        os.replace(tmp, path)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        server.close()
        await server.wait_closed()
        raise
    return _WindowsControl(server, path)


class _ProbeFilter(logging.Filter):
    """Drop websockets' "opening handshake failed" traceback when the peer was
    only checking the port: the macOS app connects and closes to see whether a
    brain is listening, and plain HTTP clients send `Connection: close`. Any
    other handshake failure keeps its traceback. websockets 17 and later log
    rejected handshakes at debug level only and keep this error for unexpected
    failures, so the filter is a guard against that changing back."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.getMessage() != "opening handshake failed" or not record.exc_info:
            return True
        exc = record.exc_info[1]
        probe = isinstance(exc, InvalidUpgrade) or (
            isinstance(exc, InvalidMessage) and isinstance(exc.__cause__, EOFError)
        )
        return not probe


def ws_logger() -> logging.Logger:
    log = logging.getLogger("skydive.gateway.hub.ws")
    if not any(isinstance(f, _ProbeFilter) for f in log.filters):
        log.addFilter(_ProbeFilter())
    return log


def socket_identity(path: Path) -> tuple[int, int] | None:
    """(device, inode) of the control socket at `path`, or None when it is not one."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino) if stat.S_ISSOCK(st.st_mode) else None


def remove_socket(path: Path, owned: tuple[int, int] | None) -> None:
    """Remove the control socket if it is still the one this run created (a
    newer brain on the same port may own the path by now). asyncio leaves the
    file behind on Python 3.12, and a stopped brain used to leave one per run
    in ~/.skydive."""
    if owned is not None and socket_identity(path) == owned:
        with suppress(OSError):
            path.unlink()


async def start_unix_control(hub: Hub, path: Path) -> asyncio.Server:
    """The owner-only control socket (POSIX)."""
    return await asyncio.start_unix_server(hub.control, path, limit=CONTROL_LIMIT)


async def brain_answers(path: Path) -> bool:
    """Whether a running brain serves the control channel at `path` (the
    socket, or on Windows the endpoint file's loopback port). A stale file
    left by a brain that died answers nothing."""
    try:
        if sys.platform == "win32":
            return await _windows_brain_answers(Path(path))
        _, writer = await asyncio.wait_for(asyncio.open_unix_connection(path), 2)
    except (OSError, ValueError, KeyError, TypeError, TimeoutError):
        return False
    writer.close()
    return True


async def _windows_brain_answers(path: Path) -> bool:
    """The endpoint file names a loopback port, which any program may hold
    once the brain that wrote it is gone (killed, crashed, console closed):
    only a brain that accepts the file's token and answers counts."""
    endpoint = json.loads(path.read_text(encoding="utf-8"))
    port, token = int(endpoint["port"]), str(endpoint["token"])
    reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 2)
    try:
        writer.write(json.dumps({"op": "tasks", "token": token}).encode() + b"\n")
        await writer.drain()
        reply = json.loads(await asyncio.wait_for(reader.readline(), 2) or b"null")
    finally:
        writer.close()
    return isinstance(reply, dict) and reply.get("error") != "unauthorized"


def _remove_token_on_sigterm(port: int, token: str, cleanup: Callable[[], None] | None = None) -> None:
    """The app stops its brain with SIGTERM (and exit-with-app sends one), which
    skips `finally`: remove this run's token file (and `cleanup`: its control
    socket) first, then die as before."""
    import signal
    import threading

    if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "SIGTERM"):
        return

    def handler(signum: int, frame: FrameType | None) -> None:
        remove_token(port, token)
        if cleanup is not None:
            cleanup()
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTERM)

    signal.signal(signal.SIGTERM, handler)


async def serve(host: str, port: int, cfg: Config, *, token: str | None = None, require_auth: bool = False) -> None:
    """`token`: this run's session token (from the app's stdin, or None to make
    one). It goes to ~/.skydive/session-<port>.token for clients the user runs.
    `require_auth`: refuse clients without a valid proof (server/auth.py)."""
    token = token or new_token()
    # Receipt pictures past their limits go, whether pictures are on or not (P-25).
    pictures.expire(cfg)
    # Run log retention, at every brain start (also when this brain writes no run logs).
    prune_run_logs(cfg)
    audit = (
        AuditLog(Path(cfg.data_dir) / AUDIT_FOLDER, keep_days=cfg.audit_keep_days, keep_mb=cfg.audit_keep_mb)
        if cfg.audit_log
        else None
    )
    meter = CostMeter(cfg, Path(cfg.data_dir) / "costs.jsonl") if cfg.cost_log else None
    tools = ExternalTools(cfg.mcp_servers) if cfg.mcp_servers else None
    hub = Hub(
        cfg, Authenticator(token, required=require_auth), audit, meter, tools, QueueStore.for_port(cfg.data_dir, port)
    )
    path = socket_path(port)
    owned: list[tuple[int, int] | None] = [None]  # the control socket this run created
    wrote_token = False
    try:
        # A second brain on the same port must fail before it touches the
        # running brain's token file or control socket: the port in use
        # (listen), or a brain on another loopback address of this port
        # still answering on the control channel.
        if await brain_answers(path):
            raise OSError(errno.EADDRINUSE, f"a brain on port {port} already answers at {path}")
        async with listen(hub.websocket, host, port, max_size=8 << 20, origins=[None], logger=ws_logger()):
            write_token(port, token)
            wrote_token = True
            _remove_token_on_sigterm(port, token, lambda: remove_socket(path, owned[0]))
            if sys.platform == "win32":
                control = await _start_windows_control(hub, path)
            else:
                control: _WindowsControl | asyncio.Server = await start_unix_control(hub, path)
                owned[0] = socket_identity(path)
            async with control:
                await asyncio.Future()
    finally:
        if tools is not None:
            with suppress(Exception):
                await tools.close()
        remove_socket(path, owned[0])
        if wrote_token:
            remove_token(port, token)
        if audit is not None:
            audit.close()
