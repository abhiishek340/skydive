"""Session authentication between a client and the brain (S-03, DECISIONS D-008).

Each brain run has one random token. The app that starts the brain makes the
token and writes it as the first line of the brain's stdin, the pipe the brain
already watches to exit with the app (cli.exit_with_app); it never appears in
arguments or the environment. A brain started by hand makes its own. Either way
the brain writes it to an owner-only file, ~/.skydive/session-<port>.token, for
clients the user runs (the headless client, a hand-started app).

The handshake proves knowledge of the token both ways, with no new round trip:

  session.create.auth   = {"nonce": N, "proof": HMAC(token, "skydive-client:" + N)}
  session.created.auth  = {"proof": HMAC(token, "skydive-brain:" + N)}

The brain refuses a wrong proof and a nonce it has seen before; the client
refuses to stream anything until the brain's proof checks out, so a process
that grabbed the port first gets no screen, microphone or accessibility text.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import IO, Any

from skydive.system.config import _is_loopback

CLIENT = "skydive-client:"
BRAIN = "skydive-brain:"
_NONCE = re.compile(r"[0-9a-f]{32,128}")
_TOKEN = re.compile(r"[0-9a-f]{64}")
MAX_NONCES = 4096  # per brain run; the oldest are forgotten first


class AuthError(ValueError):
    """The client's proof is missing, malformed, wrong or replayed."""


def new_token() -> str:
    return secrets.token_hex(32)


def valid_token(token: str) -> bool:
    return isinstance(token, str) and bool(_TOKEN.fullmatch(token))


def proof(token: str, role: str, nonce: str) -> str:
    return hmac.new(token.encode(), (role + nonce).encode(), hashlib.sha256).hexdigest()


class Authenticator:
    """Checks session.create proofs for one brain run."""

    def __init__(self, token: str | None, required: bool):
        if token is not None and not valid_token(token):
            raise ValueError("session token must be 64 lowercase hex characters")
        if required and token is None:
            raise ValueError("authentication required without a token")
        self.token = token
        self.required = required
        self._seen: dict[str, None] = {}  # insertion-ordered set

    def check(self, data: dict) -> dict | None:
        """The `auth` object for session.created, or None for an
        unauthenticated client the brain accepts. Raises AuthError to refuse."""
        claim = data.get("auth")
        if claim is None:
            if self.required:
                raise AuthError("this brain requires session authentication")
            return None
        if self.token is None:
            raise AuthError("this brain has no session token")
        if not isinstance(claim, dict) or set(claim) != {"nonce", "proof"}:
            raise AuthError("malformed auth")
        nonce, presented = claim["nonce"], claim["proof"]
        if not (isinstance(nonce, str) and _NONCE.fullmatch(nonce) and isinstance(presented, str)):
            raise AuthError("malformed auth")
        if not hmac.compare_digest(presented, proof(self.token, CLIENT, nonce)):
            raise AuthError("wrong session proof")
        if nonce in self._seen:
            raise AuthError("replayed session proof")
        self._seen[nonce] = None
        if len(self._seen) > MAX_NONCES:
            self._seen.pop(next(iter(self._seen)))
        return {"proof": proof(self.token, BRAIN, nonce)}


def token_path(port: int) -> Path:
    """~/.skydive/session-<port>.token, in the private folder the control
    socket lives in (server.socket_path checks and fixes its mode)."""
    from skydive.gateway.hub import socket_path

    return socket_path(port).parent / f"session-{port}.token"


def write_token(port: int, token: str) -> Path:
    """Write the token owner-only (0600), replacing any earlier file atomically."""
    path = token_path(port)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".session-", suffix=".tmp")
    try:
        if sys.platform != "win32":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(token + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def remove_token(port: int, token: str) -> None:
    """Remove the token file if it is still this run's (a newer brain may own it)."""
    path = token_path(port)
    try:
        if path.read_text(encoding="ascii").strip() == token:
            path.unlink()
    except OSError:
        pass


def read_token_line(stream: IO[Any]) -> str:
    """The first line of `stream` (the app's stdin pipe) as a token."""
    line = stream.readline(200)
    token = line.decode("ascii", "replace").strip() if isinstance(line, bytes) else str(line).strip()
    if not valid_token(token):
        raise ValueError("the app sent no valid session token on stdin")
    return token


# The app's API keys follow the token on stdin as one JSON line (S-10), so
# they are never in the brain's starting environment, which other processes
# of the same user can read (`ps eww`). Only names the app lists in
# SKYDIVE_APP_KEYS, of the form *_API_KEY, with plain printable values.
_KEY_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,59}_API_KEY")
MAX_KEYS_LINE = 64 * 1024
MAX_KEY_CHARS = 8192


def read_keys_line(stream: IO[Any], allowed: set[str]) -> dict[str, str]:
    """The line after the token: {"NAME_API_KEY": "value", ...}. ValueError
    when it is missing, too long or holds anything else; the message never
    carries a value."""
    line = stream.readline(MAX_KEYS_LINE + 1)
    if isinstance(line, str):
        line = line.encode("utf-8", "replace")
    if not line.endswith(b"\n") or len(line) > MAX_KEYS_LINE:
        raise ValueError("the app sent no complete key line on stdin")
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        raise ValueError("the app's key line is not a JSON object") from None
    if not isinstance(data, dict):
        raise ValueError("the app's key line is not a JSON object")
    out: dict[str, str] = {}
    for name, value in data.items():
        if not isinstance(name, str) or not _KEY_NAME.fullmatch(name) or name not in allowed:
            raise ValueError(f"the app's key line names an unexpected variable {str(name)[:64]!r}")
        if not (
            isinstance(value, str) and 0 < len(value) <= MAX_KEY_CHARS and value.isprintable() and " " not in value
        ):
            raise ValueError(f"the app's key line has an invalid value for {name}")
        out[name] = value
    return out


# The app's settings follow the keys on stdin as one more JSON line (P-31):
# today only its never-touch apps, which as `--never-touch` arguments every
# process of the user could read (`ps`). Only known fields, each checked;
# the brain adds the apps to its config's list, never removes one.
MAX_SETTINGS_LINE = 64 * 1024
MAX_NEVER_TOUCH = 256  # the most session.created carries (spec SessionCreated.never_touch)
MAX_APP_CHARS = 256


def read_settings_line(stream: IO[Any]) -> dict[str, list[str]]:
    """The line after the keys: {"never_touch": ["1Password", ...]}, its
    apps stripped and without repeats. ValueError when it is missing, too
    long or holds anything else (another field, a name that is not a
    string, blank, too long or with a control character, too many names);
    the message never carries a name."""
    line = stream.readline(MAX_SETTINGS_LINE + 1)
    if isinstance(line, str):
        line = line.encode("utf-8", "replace")
    if not line.endswith(b"\n") or len(line) > MAX_SETTINGS_LINE:
        raise ValueError("the app sent no complete settings line on stdin")
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        raise ValueError("the app's settings line is not a JSON object") from None
    if not isinstance(data, dict):
        raise ValueError("the app's settings line is not a JSON object")
    if unknown := sorted(str(k)[:64] for k in data if k != "never_touch"):
        raise ValueError(f"the app's settings line has unexpected fields {unknown}")
    apps = data.get("never_touch", [])
    if not isinstance(apps, list) or len(apps) > MAX_NEVER_TOUCH:
        raise ValueError(f"the app's never_touch must be a list of at most {MAX_NEVER_TOUCH} apps")
    out: list[str] = []
    for app in apps:
        name = app.strip() if isinstance(app, str) else ""
        # The app's own rule (BrainTuning.cleanApp): no control or format
        # character (a new line could never match an app).
        if not (0 < len(name) <= MAX_APP_CHARS) or any(unicodedata.category(c) in ("Cc", "Cf") for c in name):
            raise ValueError("the app's never_touch has an invalid app name")
        if name not in out:
            out.append(name)
    return {"never_touch": out}


def is_loopback(host: str) -> bool:
    """A --host that binds this Mac only. One loopback test for the engine:
    the same one that decides proxies and cleartext URLs (system.config)."""
    return _is_loopback(host)
