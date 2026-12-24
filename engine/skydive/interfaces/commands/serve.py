"""skydive serve (the brain the app talks to), speech-model and mcp."""

from __future__ import annotations

import argparse
import asyncio
import errno
import os
import sys
from pathlib import Path
from typing import BinaryIO

from skydive.interfaces.commands.args import add_never_touch, config_from_args
from skydive.policy.redaction import redact
from skydive.system.config import Config, split_spec
from skydive.system.keys import APP_KEYS_ENV, KEY_ENV_FOR, key_vendor, usable_decider, vendor_has_key


def decider_note(configured: str, used: str) -> str:
    """Why the safety checker that runs is not the configured one, for
    `skydive serve` and `skydive run` (keys.usable_decider)."""
    if used == "local":
        return f"safety checker {configured} has no key, using the offline 'local' checker"
    # The planner's own model (D-012): it already sees the screen.
    return f"safety checker: using {used} (the planner's model): {configured} has no key"


def serve_notes(cfg: Config) -> list[str]:
    """Adjust cfg for an unattended brain and say what changed, in plain words."""
    from skydive.models.deciders import unknown_decider

    notes = []
    if why := unknown_decider(cfg.decider, cfg):
        # A typo (nope:x) is not a missing key; an unattended brain still serves with the local checker.
        notes.append(f"safety checker {cfg.decider} is refused: {why}: using the offline 'local' checker")
        cfg.decider = "local"
    elif (decider := usable_decider(cfg)) != cfg.decider:
        notes.append(decider_note(cfg.decider, decider))
        cfg.decider = decider
    if (
        not vendor_has_key(cfg, cfg.stt)
        and key_vendor(cfg.provider) == "deepseek"
        and vendor_has_key(cfg, cfg.provider)
    ):
        # Only when DeepSeek is the planner: it already gets the screen, so
        # voice never goes to a company the app did not name.
        notes.append(f"speech-to-text {cfg.stt} has no key, using deepseek:asr")
        cfg.stt = "deepseek:asr"
    from_app = os.environ.get(APP_KEYS_ENV)
    needs = key_vendor(cfg.provider)
    from skydive.models.providers import unknown_vendor

    if why := unknown_vendor(cfg.provider, cfg):
        # A typo (opnai:gpt) is not a missing key for "opnai".
        notes.append(f"model {cfg.provider} is refused: {why}: tasks will fail until you pick another model")
    elif not vendor_has_key(cfg, cfg.provider):
        env = KEY_ENV_FOR.get(needs or "", f"a {needs} key")
        if from_app is not None:
            notes.append(
                f"model {cfg.provider} needs {env}, which is not saved in SkyDive.app: tasks will fail "
                "until you paste it in Settings > Models or pick another model"
            )
        else:
            notes.append(
                f"model {cfg.provider} needs {env}, which is not set: tasks will fail until you export "
                f"{env}=... before skydive serve, or pick another model. Keys saved in "
                "SkyDive.app reach only the SkyDive the app starts"
            )
    elif needs is not None:
        src = cfg.api_key_source(needs)
        supplied = set(filter(None, (from_app or "").split(",")))
        where = "from SkyDive.app (Keychain)" if src in supplied else "from this environment"
        notes.append(f"model {cfg.provider} uses {src}, {where}")
    from skydive.voice.stt import LOCAL_VENDOR, LocalURLError, language_name, loopback_url

    if split_spec(cfg.stt)[0] == LOCAL_VENDOR:
        try:
            notes.append(
                f"speech-to-text {cfg.stt} at {loopback_url(cfg.base_url_unchecked(LOCAL_VENDOR))}: "
                "audio stays on this Mac"
            )
        except LocalURLError as exc:
            notes.append(f"speech-to-text {cfg.stt} is refused: {exc}")
    if cfg.stt_language:
        notes.append(f"spoken language: {language_name(cfg.stt_language)} ({cfg.stt_language})")
    if cfg.receipt_pictures:
        days = cfg.receipt_pictures_keep_days
        notes.append(
            "receipt pictures: on, kept on this machine for Private (one-app) sessions of clients that report "
            "password fields" + (f", removed after {days} days" if days > 0 else "")
        )
    return notes


def interpreter_line(executable: str | None = None, prefix: str | None = None, base_prefix: str | None = None) -> str:
    """One startup line naming the Python that runs this brain, so a log shows
    whether the app used its bundled runtime, a venv, or another Python."""
    import platform

    exe = executable or sys.executable
    prefix = prefix or sys.prefix
    base_prefix = base_prefix or sys.base_prefix
    p = Path(prefix)
    if p.name == "python" and p.parent.name == "brain" and (p.parent / "manifest.json").exists():
        origin = "bundled in SkyDive.app"
    elif prefix != base_prefix:
        origin = f"venv {prefix}"
    else:
        origin = "not bundled"
    return f"brain python: {exe} (Python {platform.python_version()}, {origin})"


def exit_with_app(stdin: BinaryIO | None = None) -> None:
    """SkyDive.app keeps our stdin open; when the app goes away (even a crash
    or force quit) stdin closes and the brain it started exits with it, so a
    stale brain with old keys never outlives the app."""
    import signal
    import threading

    stream = stdin or sys.stdin.buffer

    def watch() -> None:
        try:
            while stream.read(4096):
                pass
        except (OSError, ValueError):
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=watch, name="exit-with-app", daemon=True).start()


def cmd_serve(args: argparse.Namespace) -> int:
    from skydive.gateway.hub import serve

    cfg = config_from_args(args)
    if getattr(args, "runs_dir", None):
        cfg.log_sessions = True
    from skydive.gateway.auth import is_loopback, read_keys_line, read_settings_line, read_token_line

    token = None
    from_app_never_touch: int | None = None
    if os.environ.get("SKYDIVE_SESSION_TOKEN_STDIN") == "1":
        # The app writes this run's session token as the first stdin line
        # (gateway/auth.py), then its keys (S-10), then its settings (P-31),
        # before the exit-with-app watcher takes over stdin. Read first: the
        # notes below report keys.
        try:
            token = read_token_line(sys.stdin.buffer)
            if os.environ.get("SKYDIVE_KEYS_STDIN") == "1":
                listed = {n for n in os.environ.get(APP_KEYS_ENV, "").split(",") if n}
                # Into this process's environment only after it started: not
                # in the environment the OS shows other processes.
                os.environ.update(read_keys_line(sys.stdin.buffer, listed))
            if os.environ.get("SKYDIVE_SETTINGS_STDIN") == "1":
                # Never-touch apps on stdin, not as --never-touch arguments
                # other processes can read; added to the config's list only.
                settings = read_settings_line(sys.stdin.buffer)
                from_app_never_touch = len(settings["never_touch"])
                add_never_touch(cfg, settings["never_touch"])
        except (OSError, ValueError) as exc:
            print(f"error: {redact(str(exc))}", file=sys.stderr)
            return 2
    print(interpreter_line(), flush=True)
    if from_app_never_touch:
        print(f"note: never touch: {len(cfg.never_touch)} apps ({from_app_never_touch} from SkyDive.app)", flush=True)
    for note in serve_notes(cfg):
        print(f"note: {note}", flush=True)
    remote = not is_loopback(args.host)
    allow_unauthenticated = bool(getattr(args, "allow_unauthenticated", False))
    if remote and allow_unauthenticated:
        print("error: --allow-remote needs authenticated clients: drop --allow-unauthenticated", file=sys.stderr)
        return 2
    if remote and not getattr(args, "allow_remote", False):
        print(
            f"error: --host {args.host} would let other machines drive this computer. "
            "Use 127.0.0.1, or add --allow-remote (clients must then authenticate; "
            "prefer an SSH tunnel to 127.0.0.1).",
            file=sys.stderr,
        )
        return 2
    # Every client proves it knows this run's token (server/auth.py) unless the
    # user explicitly allows unauthenticated ones on loopback.
    require_auth = not allow_unauthenticated
    if os.environ.get("SKYDIVE_EXIT_WITH_APP") == "1":
        exit_with_app()
    from skydive.voice import local_speech

    if local_speech.is_local(cfg.stt):
        if why := local_speech.problem(cfg.stt):
            print(f"note: push to talk will not work yet. {why}", flush=True)
        local_speech.preload(cfg.stt)
    if cfg.pointer and cfg.pointer.strip().lower() not in ("off", "none"):
        from skydive.pointer import PointerError, pointer_url

        try:
            print(
                f"pointer lane: {cfg.pointer} at {pointer_url(cfg.pointer, cfg)} "
                "(used only by clients with a target app)",
                flush=True,
            )
        except PointerError as exc:
            print(f"error: {redact(str(exc))}", file=sys.stderr)
            return 2
    print(
        f"brain listening on ws://{args.host}:{args.port}/v1/session (provider={cfg.provider} decider={cfg.decider}"
        f" auth={'required' if require_auth else 'optional'})",
        flush=True,
    )
    try:
        asyncio.run(serve(args.host, args.port, cfg, token=token, require_auth=require_auth))
    except OSError as exc:
        # 48 on macOS, 98 on Linux; Windows sockets report WSAEADDRINUSE (10048).
        if exc.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", None)):
            check = f"netstat -ano | findstr :{args.port}" if sys.platform == "win32" else f"lsof -i :{args.port}"
            print(
                f"error: port {args.port} is already in use. Another SkyDive may be running "
                f"(check with: {check}), or pass --port.",
                file=sys.stderr,
            )
            return 2
        raise
    except KeyboardInterrupt:
        return 0
    return 0


def cmd_speech_model(args: argparse.Namespace) -> int:
    """Short lines SkyDive.app reads. status: "unavailable" (wrong Python), or
    "needs-runtime" if the local-stt extra is missing, then "<spec>
    ready|missing" per model. install: "progress 0.42" lines, then "ready"
    or "error <why>". The local-stt extra ships with the brain; nothing here
    installs Python packages."""
    import signal
    import threading

    from skydive.voice import local_speech

    if args.action == "remove":
        try:
            local_speech.remove(args.model)
        except local_speech.LocalSpeechError as exc:
            print(f"error {redact(str(exc))}", flush=True)
            return 1
        print("missing", flush=True)
        return 0
    runtime = local_speech.runtime_available()
    if args.action == "status":
        if not local_speech.python_supported():
            print("unavailable", flush=True)
            print(local_speech.UNSUPPORTED, file=sys.stderr)
            return 0
        if not runtime:
            print("needs-runtime", flush=True)
        for spec in local_speech.MODELS:
            print(spec, "ready" if runtime and local_speech.installed(spec) else "missing", flush=True)
        return 0
    # Cancel in the app is a SIGTERM: exit through the cleanup, which deletes
    # the partial file.
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    shown = -1

    def progress(p: float) -> None:
        nonlocal shown
        if int(p * 100) > shown:
            shown = int(p * 100)
            print(f"progress {p:.2f}", flush=True)

    try:
        if not local_speech.python_supported():
            raise local_speech.LocalSpeechError(local_speech.UNSUPPORTED)
        if not runtime:
            raise local_speech.LocalSpeechError(local_speech.NO_RUNTIME)
        local_speech.install(args.model, progress)
    except local_speech.LocalSpeechError as exc:
        print(f"error {redact(str(exc))}", flush=True)
        return 1
    print("ready", flush=True)
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from skydive.interfaces.mcp_server import SetupError, run

    try:
        run(args.http)
    except SetupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:  # Ctrl-C ends the server; no traceback
        return 0
    return 0
