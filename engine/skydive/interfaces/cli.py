"""skydive run | doctor | replay | bench | models | serve | speech-model | mcp | notes | audit | update

This module parses the command line. Each command lives in
skydive.interfaces.commands and is imported only when it runs, so
`skydive --version` and `python -m skydive.interfaces.cli notes --json`
stay quick. `skydive run` and `skydive serve` build the brain with the
same pieces the gateway's app sessions use: BrainConfig.for_mode and
system.keys.
"""

from __future__ import annotations

import argparse
import errno
import os
import sqlite3
import sys
from collections.abc import Callable
from importlib import import_module

from skydive import __version__
from skydive.policy.redaction import redact
from skydive.system.config import ConfigError


def _command(module: str, name: str) -> Callable[[argparse.Namespace], int | None]:
    """A subcommand that imports its module when it runs, so the command's
    own module stays the one place to patch or read it."""

    def run(args: argparse.Namespace) -> int | None:
        return getattr(import_module(f"skydive.interfaces.commands.{module}"), name)(args)

    run.__name__ = run.__qualname__ = name
    run.__doc__ = f"skydive.interfaces.commands.{module}.{name}"
    return run


DEFAULT_PORT = 8765
PORT_HELP = f"the brain's port (default: $SKYDIVE_PORT, else {DEFAULT_PORT})"


cmd_run = _command("run", "cmd_run")
cmd_doctor = _command("doctor", "cmd_doctor")
cmd_models = _command("bench", "cmd_models")
cmd_replay = _command("replay", "cmd_replay")
cmd_bench = _command("bench", "cmd_bench")
cmd_serve = _command("serve", "cmd_serve")
cmd_speech_model = _command("serve", "cmd_speech_model")
cmd_mcp = _command("serve", "cmd_mcp")
cmd_notes = _command("notes", "cmd_notes")
cmd_audit = _command("audit", "cmd_audit")


STT_LANGUAGE_HELP = (
    "spoken language as an ISO 639-1 code (es, fr, de, pt-BR, ar, hi, zh, ja, ko, ru ...) "
    "or auto (default): sent to speech-to-text and named in the planner prompt"
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="skydive",
        description="Voice-and-screen computer-use agent for macOS and Windows",
    )
    p.add_argument("--version", action="version", version=f"skydive {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def port_number(text: str) -> int:
        """A TCP port: 1 to 65535 (0 would listen on a random port the token
        file and the startup line do not name)."""
        try:
            port = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid port {text!r}") from None
        if not 1 <= port <= 65535:
            raise argparse.ArgumentTypeError(f"{port} is not a port from 1 to 65535")
        return port

    def add_port(parser: argparse.ArgumentParser) -> None:
        """`--port` for serve and doctor alike: the flag, else SKYDIVE_PORT (as
        the MCP server and the control-socket scripts read it), else 8765. The
        default is a string so argparse checks it like a typed value, and only
        for the command that runs: a bad SKYDIVE_PORT never breaks `skydive run`."""
        default = os.environ.get("SKYDIVE_PORT", "").strip() or str(DEFAULT_PORT)
        parser.add_argument("--port", type=port_number, default=default, help=PORT_HELP)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--config", help="TOML config path")
        sp.add_argument(
            "--key-env",
            action="append",
            metavar="VENDOR=ENV",
            help="read VENDOR's key from env var ENV (e.g. anthropic=MY_CLAUDE_KEY)",
        )
        sp.add_argument("--display", type=int, help="0 = display under cursor (default), N = Nth display")
        sp.add_argument(
            "--exclude-app", action="append", metavar="BUNDLE_ID", help="hide an app from capture (macOS only)"
        )
        sp.add_argument("--capture-backend", default="auto", choices=["auto", "sck", "mss"])

    r = sub.add_parser("run", help="run the agent loop")
    common(r)
    r.add_argument("--provider", help="vendor:model, e.g. openrouter:google/gemini-3.1-flash-lite")
    r.add_argument("--decider", help="local | openai:gpt-6-luna | structured:<provider> | jev | nemotron")
    r.add_argument("--text", help="task text")
    r.add_argument("--voice", action="store_true", help="listen on the microphone")
    r.add_argument("--voice-file", help="use a 16-bit WAV file as the microphone")
    r.add_argument(
        "--stt",
        help="speech-to-text spec, e.g. openai:gpt-4o-mini-transcribe, deepseek:asr, or parakeet:v3 or "
        "whisper-local to keep the audio on this Mac (setup: the README section Voice that stays on your Mac)",
    )
    r.add_argument("--stt-language", metavar="CODE", help=STT_LANGUAGE_HELP)
    mode = r.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="print commands, inject nothing (default)")
    mode.add_argument("--live", action="store_true", help="inject real input")
    r.add_argument("--yes-live", action="store_true", help="skip the interactive live-mode confirmation")
    r.add_argument("--max-turns", type=int, help="turn limit (default: 10 with --live, 6 in dry-run)")
    r.add_argument("--fps", type=float)
    r.add_argument("--runs-dir")
    r.add_argument("--no-tap", action="store_true", help="disable the input monitor (dry-run only)")
    r.add_argument(
        "--no-confirm", action="store_true", help="never ask before sending, deleting, paying or entering credentials"
    )
    r.add_argument("--quiet", action="store_true", help="hide mapped OS events")
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("doctor", help="check permissions, keys and providers")
    common(d)
    d.add_argument("--ping", action="store_true", help="send a tiny request to each provider with a key")
    d.add_argument("--ping-spec", action="append", help="provider spec to ping (repeatable)")
    d.add_argument("--stt", help="check this speech-to-text spec instead of the configured one (e.g. whisper-local)")
    d.add_argument("--stt-language", metavar="CODE", help=STT_LANGUAGE_HELP)
    d.add_argument(
        "--bundle",
        nargs="?",
        const="",
        metavar="PATH",
        help="save a redacted diagnostics zip for a bug report (default: a dated file here); nothing is uploaded",
    )
    d.add_argument("--brain-log", metavar="PATH", help="the brain log to include (default: the app's brain.log)")
    add_port(d)
    d.set_defaults(func=cmd_doctor)

    m = sub.add_parser("models", help="list a provider's public models (OpenRouter, Vercel AI Gateway); no key is sent")
    m.add_argument("--config", help="TOML config path")
    m.add_argument("--provider", dest="catalog_vendor", required=True, choices=["openrouter", "vercel"])
    m.add_argument("--vision", action="store_true", help="only models that take images")
    m.add_argument("--tools", action="store_true", help="only models that call tools")
    m.add_argument("--json", action="store_true", help="machine-readable output (for the app's model picker)")
    m.add_argument("--refresh", action="store_true", help="fetch now instead of using the cache (24 h)")
    m.set_defaults(func=cmd_models)

    rp = sub.add_parser("replay", help="print a recorded run (JSONL) with its timing table")
    rp.add_argument(
        "run", nargs="?", default=None, help="run file or runs directory (latest; default: the configured runs folder)"
    )
    rp.set_defaults(func=cmd_replay)

    b = sub.add_parser("bench", help="measure capture and provider latency, or Live mode vs the planner (bench live)")
    common(b)
    b.add_argument("target", nargs="?", default="capture", choices=["capture", "live"])
    b.add_argument("-n", type=int, default=10)
    b.add_argument("--provider", help="also ping this provider")
    b.add_argument("--provider-n", type=int, default=3)
    lb = b.add_argument_group("bench live (FixtureApp, background mode, scripted WAV request)")
    lb.add_argument("--runs", type=int, default=10)
    lb.add_argument("--modes", default="live,planner", help="comma list: live, planner")
    lb.add_argument(
        "--clients",
        default="headless",
        help="comma list: headless, overlay (the client with the companion overlay the app shows)",
    )
    lb.add_argument("--live-provider", default="gemini-live:gemini-4-live")
    lb.add_argument(
        "--planner", default="gemini-computer-use:gemini-3.5-flash-lite", help="provider for the planner loop"
    )
    lb.add_argument("--decider", help="decider for the safety gate and check (default from config)")
    lb.add_argument("--stt", help="speech-to-text for the planner path")
    lb.add_argument("--skydive", help="path to the native client (default macos/build/skydive-agent)")
    lb.add_argument("--fixture", help="path to FixtureApp.app (default macos/build/FixtureApp.app)")
    lb.add_argument("--wav", help="request WAV (16-bit mono); default: generated with `say`")
    lb.add_argument("--timeout", type=float, default=40.0, help="seconds per run")
    lb.add_argument("--pause", type=float, default=2.0, help="seconds between runs")
    lb.add_argument("--out-dir", help="logs and results.json (default: a temp dir)")
    lb.add_argument("--json", help="also copy results.json here")
    b.set_defaults(func=cmd_bench)

    serve = sub.add_parser("serve", help="listen for v1 app sessions")
    serve.add_argument(
        "--fallback",
        action="append",
        metavar="SPEC",
        help="a planner tried when the chosen one is busy or down (repeatable, in order; replaces the config's list)",
    )
    serve.add_argument("--host", default="127.0.0.1")
    add_port(serve)
    serve.add_argument(
        "--allow-unauthenticated",
        action="store_true",
        help="also accept clients that send no session proof (for clients that cannot authenticate yet; "
        "each such session is logged). Never allowed with --allow-remote",
    )
    serve.add_argument(
        "--allow-remote",
        action="store_true",
        help="listen on a non-loopback --host; every client must then authenticate",
    )
    for key in ("provider", "decider", "stt", "config"):
        serve.add_argument("--" + key)
    serve.add_argument("--stt-language", metavar="CODE", help=STT_LANGUAGE_HELP)
    serve.add_argument("--runs-dir", help="write a JSONL timing log per app session here (local only)")
    serve.add_argument("--pointer", help="pointer lane for `point` lines: dexter or dexter:ws://host:port/ws")
    # The app's brain settings (P-16, P-12): each replaces the config value, never_touch adds to it.
    serve.add_argument(
        "--act-min-confidence",
        type=float,
        metavar="0..1",
        help="ask before acting on 'this' or 'that' resolved with less confidence (0 = off)",
    )
    serve.add_argument(
        "--context-tokens", type=int, metavar="N", help="the planner's context window in tokens (0 = from the catalog)"
    )
    serve.add_argument(
        "--compact-at",
        type=float,
        metavar="0..1",
        help="share of the context window past which the prompt sheds history",
    )
    serve.add_argument(
        "--receipt-pictures",
        choices=["on", "off"],
        help="keep before and after pictures with receipts (Private sessions only; replaces the config value)",
    )
    serve.add_argument(
        "--never-touch",
        action="append",
        metavar="APP",
        help="an app name or bundle id never captured or touched (repeatable; adds to the config's list)",
    )
    serve.set_defaults(func=cmd_serve)
    speech = sub.add_parser("speech-model", help="on-device speech-to-text: download, check or remove the model")
    speech.add_argument("action", choices=["install", "status", "remove"])
    speech.add_argument(
        "model",
        nargs="?",
        default="parakeet:v3",
        choices=["parakeet:v3", "canary:180m-flash", "whisper:small", "whisper:turbo"],
    )
    speech.set_defaults(func=cmd_speech_model)
    mcp = sub.add_parser("mcp", help="expose local brain tools over stdio or HTTP")
    mcp.add_argument("--http", metavar="127.0.0.1:8766")
    mcp.set_defaults(func=cmd_mcp)
    from skydive.system.updates import add_parser as add_update_parser

    add_update_parser(sub)  # skydive update check|download (design: engine/skydive/system/updates.py)

    notes = sub.add_parser("notes", help="per-app notes: instructions the model follows in one app only")
    notes.add_argument("--config", help="TOML config path")
    notes.add_argument("--json", action="store_true", help="one JSON object (SkyDive.app reads it)")
    nsub = notes.add_subparsers(dest="notes_cmd")
    nsub.add_parser("list", help="show every app's notes (the default)")
    na = nsub.add_parser("add", help='add a note for an app: skydive notes add Mail "Sign emails with Best, Sam"')
    na.add_argument("app")
    na.add_argument("text")
    nr = nsub.add_parser("remove", help="forget every note for an app")
    nr.add_argument("app")
    nsub.add_parser("clear", help="forget all notes for all apps")
    notes.set_defaults(func=cmd_notes)

    audit = sub.add_parser("audit", help="check the safety policy's audit logs (hash chain, nothing removed)")
    asub = audit.add_subparsers(dest="audit_cmd", required=True)
    verify = asub.add_parser("verify", help="verify every log in the data folder's audit/, or the given files")
    verify.add_argument("paths", nargs="*", help="audit log files (default: data_dir/audit/*.jsonl)")
    verify.add_argument("--config", help="TOML config path")
    verify.add_argument(
        "--allow-open", action="store_true", help="accept a log without its end record (a running brain)"
    )
    verify.set_defaults(func=cmd_audit)
    return p


# A file the brain could not create or write: the data folder is full,
# read-only, not the user's, or a file is where a folder should be. Said in
# words, not as a traceback.
WRITE_ERRNOS = frozenset(
    getattr(errno, name)
    for name in ("EACCES", "EPERM", "ENOSPC", "EROFS", "EDQUOT", "ENOTDIR", "EEXIST")
    if hasattr(errno, name)
)

SQLITE_WRITE_ERRORS = (
    "unable to open database file",
    "database or disk is full",
    "readonly database",
    "disk I/O error",
)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ConfigError as exc:
        print(f"error: {redact(str(exc))}", file=sys.stderr)
        return 2
    except OSError as exc:
        if exc.errno not in WRITE_ERRNOS or not exc.filename:
            raise
        print(
            f"error: cannot write {exc.filename}: {exc.strerror}. Free some disk space or fix that folder's "
            "permissions, or point data_dir in the config at another folder.",
            file=sys.stderr,
        )
        return 2
    except sqlite3.OperationalError as exc:  # the task store (data_dir/tasks.sqlite)
        if not any(words in str(exc) for words in SQLITE_WRITE_ERRORS):
            raise
        print(
            f"error: the task store in the data folder cannot be written ({exc}). Free some disk space or fix "
            "that folder's permissions, or point data_dir in the config at another folder.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
