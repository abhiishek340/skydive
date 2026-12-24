"""skydive doctor: permissions, keys, local servers, voice and the pointer
lane, with plain-word fixes. Sends no frames and no audio; key values are
never printed."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from skydive import __version__
from skydive.interfaces.commands.args import config_from_args
from skydive.policy.redaction import redact
from skydive.system.config import Config, _is_loopback, split_spec

if TYPE_CHECKING:
    import subprocess

    import httpx

from skydive.models.providers import unknown_vendor
from skydive.system.keys import (
    APP_ID,
    APP_PROVIDERS,
    KEY_ENV_FOR,
    app_keychain_service,
    key_vendor,
    usable_decider,
    vendor_has_key,
)

DEFAULT_PING_MODELS = {
    "openai": "openai:gpt-6-luna",
    "anthropic": "anthropic:claude-haiku-5-5",
    "gemini": "gemini:gemini-3.1-flash-lite",
    "openrouter": "openrouter:google/gemini-3.1-flash-lite",
    "deepseek": "deepseek:deepseek-flash",
}


def _perm_checks_windows() -> list[tuple[str, str, str]]:
    """Windows has no TCC-style permission prompts; report what applies."""
    rows = []
    try:
        import ctypes

        elevated = False
        if sys.platform == "win32":
            elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        elevated = False
    rows.append(("Screen capture", "ok", "capture (no permission prompt on Windows)"))
    rows.append(
        (
            "Input injection",
            "ok" if elevated else "limited",
            "--live" + ("" if elevated else " (elevated targets need running as administrator)"),
        )
    )
    try:
        import sounddevice  # noqa: F401

        rows.append(("Microphone", "ok", "--voice (optional extra installed)"))
    except Exception:
        rows.append(("Microphone", "not checked", "--voice needs pip install 'skydive[voice]'"))
    return rows


def _perm_checks_macos() -> list[tuple[str, str, str]]:
    rows = []
    try:
        import Quartz as Q

        rows.append(("Screen Recording", "ok" if Q.CGPreflightScreenCaptureAccess() else "MISSING", "capture"))
        rows.append(
            (
                "Input Monitoring",
                "ok" if Q.CGPreflightListenEventAccess() else "MISSING",
                "user-input interrupt, Esc x2",
            )
        )
        rows.append(("Post events", "ok" if Q.CGPreflightPostEventAccess() else "MISSING", "--live injection"))
    except Exception as exc:
        rows.append(("Quartz", f"ERROR {exc}", ""))
    from skydive.control.ax import is_trusted

    rows.append(("Accessibility", "ok" if is_trusted() else "MISSING", "reading controls, --live input"))
    try:
        import AVFoundation as AV

        status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
        names = {0: "not asked yet", 1: "restricted", 2: "DENIED", 3: "ok"}
        rows.append(("Microphone", names.get(int(status), str(status)), "--voice"))
    except Exception as exc:
        rows.append(("Microphone", f"unknown ({type(exc).__name__})", "--voice"))
    return rows


def _perm_checks() -> list[tuple[str, str, str]]:
    if sys.platform == "win32":
        return _perm_checks_windows()
    return _perm_checks_macos()


def _ping_specs(cfg: Config) -> list[str]:
    from skydive.models.providers import VENDORS

    # Match adapters, not keys: Gemini Live shares a key with the text adapter.
    selected, _ = split_spec(cfg.provider)
    return [
        cfg.provider if VENDORS.get(selected) == VENDORS[vendor] else default
        for vendor, default in DEFAULT_PING_MODELS.items()
        if cfg.api_key(vendor)
    ]


async def ping_model(spec: str, cfg: Config) -> tuple[bool, str]:
    from skydive.models.providers import get_provider
    from skydive.models.providers.base import Message

    try:
        p = get_provider(spec, cfg)
        t0 = time.perf_counter()
        first = None
        text = ""
        async for chunk in p.stream([Message("user", "Reply with the single word: ok")], max_tokens=20):
            if first is None:
                first = (time.perf_counter() - t0) * 1000
            text += chunk
        total = (time.perf_counter() - t0) * 1000
        if not text.strip():
            return False, "FAIL no text returned within the 20-token ping limit"
        return True, f"ok  first token {first or 0:.0f} ms, total {total:.0f} ms, reply {text.strip()[:20]!r}"
    except Exception as exc:
        return False, f"FAIL {type(exc).__name__}: {str(exc)[:160]}"


def _local_server_status(r: httpx.Response, url: str) -> str:
    if r.status_code != 200:
        return f"HTTP {r.status_code} ({url})"
    try:
        payload = r.json()
    except Exception:
        return f"unexpected response ({url})"
    if not isinstance(payload, dict) or "data" not in payload:
        return f"unexpected response ({url})"
    data = payload["data"]
    if data is None:
        return f"reachable at {url} (0 models)"
    if not isinstance(data, list):
        return f"unexpected response ({url})"
    return f"reachable at {url} ({len(data)} models)"


async def _local_servers(cfg: Config, transport: httpx.AsyncBaseTransport | None = None) -> list[tuple[str, str]]:
    import httpx

    out = []
    # Loopback servers skip HTTP(S)_PROXY: a proxy cannot reach this Mac's localhost.
    async with (
        httpx.AsyncClient(timeout=0.5, trust_env=False, transport=transport) as local_c,
        httpx.AsyncClient(timeout=0.5, transport=transport) as remote_c,
    ):
        for vendor in ("ollama", "lmstudio", "vllm"):
            try:
                url = cfg.base_url(vendor)
            except ValueError as exc:
                out.append((vendor, f"misconfigured: {exc}"))
                continue
            c = local_c if _is_loopback(urlsplit(url).hostname) else remote_c
            try:
                r = await c.get(f"{url}/models")
                out.append((vendor, _local_server_status(r, url)))
            except Exception:
                out.append((vendor, f"not running ({url})"))
    return out


LOCAL_SERVERS = {
    "ollama": ("Ollama", "ollama serve"),
    "lmstudio": ("LM Studio", "start the server in LM Studio"),
    "vllm": ("vLLM", "vllm serve <model>"),
}


def _local_up(local: list[tuple[str, str]]) -> set[str]:
    """Local servers that answered with at least one model: a server with none cannot run a turn."""
    return {v for v, s in local if s.startswith("reachable") and not s.endswith("(0 models)")}


def _run_quiet(argv: list[str]) -> subprocess.CompletedProcess[str] | None:
    import subprocess

    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None


def app_selection(
    run: Callable[[list[str]], subprocess.CompletedProcess[str] | None] = _run_quiet,
) -> tuple[str | None, bool | None]:
    """(provider picked in SkyDive.app, is its key saved in the Keychain).

    Reads the app's settings and asks the Keychain whether an item exists
    (`security find-generic-password` without -g/-w: attributes only, the key
    is never read or printed, and there is no prompt)."""
    r = run(["/usr/bin/defaults", "read", APP_ID, "provider"])
    if r is None or r.returncode != 0 or not r.stdout.strip():
        return None, None
    name = r.stdout.strip()
    account = KEY_ENV_FOR.get(APP_PROVIDERS.get(name.lower(), ""))
    if account is None:
        return name, None
    k = run(["/usr/bin/security", "find-generic-password", "-s", app_keychain_service(), "-a", account])
    return name, (None if k is None else k.returncode == 0)


def selected_key_report(cfg: Config, app_provider: str | None, app_key_saved: bool | None) -> list[str]:
    """Plain words: the selected model, and whether its key is available. Never a key value."""
    lines = []
    needs = key_vendor(cfg.provider)
    if why := unknown_vendor(cfg.provider, cfg):
        lines.append(f"Selected model: {cfg.provider}. FAIL: {why}.")  # a typo, not a missing key
    elif needs is None:
        lines.append(f"Selected model: {cfg.provider} (needs no key)")
    else:
        env = " or ".join(cfg.key_envs.get(needs, [])) or f"a {needs} key"
        src = cfg.api_key_source(needs)
        lines.append(
            f"Selected model: {cfg.provider}. Its key {env} is available here (from ${src})."
            if src
            else f"Selected model: {cfg.provider}. FAIL: its key {env} is NOT set in this terminal, so every "
            "request to SkyDive started here fails."
        )
    if app_provider:
        account = KEY_ENV_FOR.get(APP_PROVIDERS.get(app_provider.lower(), ""))
        if account is None:
            lines.append(f"SkyDive.app uses {app_provider}, which needs no key.")
        elif app_key_saved:
            lines.append(
                f"SkyDive.app uses {app_provider}. Its key {account} is saved in the Keychain and goes "
                "only to the SkyDive the app starts. SkyDive started here reads this terminal instead."
            )
        elif app_key_saved is False:
            lines.append(
                f"FAIL: SkyDive.app uses {app_provider}, but no {account} is saved in the app yet, so every "
                "request in the app fails. Paste it in SkyDive > Settings > Models."
            )
        else:
            lines.append(f"SkyDive.app uses {app_provider}; could not check the Keychain for {account}.")
    return lines


PERM_PANES = {
    "Screen Recording": (
        "Privacy_ScreenCapture",
        "Screen & System Audio Recording",
        "SkyDive cannot see the screen.",
    ),
    "Accessibility": ("Privacy_Accessibility", "Accessibility", "SkyDive cannot press buttons or type in live mode."),
    "Input Monitoring": (
        "Privacy_ListenEvent",
        "Input Monitoring",
        "Esc twice (the stop key) and stop-on-touch do not work.",
    ),
    "Post events": ("Privacy_Accessibility", "Accessibility", "live mode cannot post clicks or keys."),
}


def _host_app() -> str:
    """Plain name of the app that owns this terminal's permissions."""
    term = os.environ.get("TERM_PROGRAM", "")
    return {
        "Apple_Terminal": "Terminal",
        "iTerm.app": "iTerm",
        "vscode": "Visual Studio Code (or Cursor)",
        "WezTerm": "WezTerm",
        "ghostty": "Ghostty",
        "WarpTerminal": "Warp",
    }.get(term, term or "your terminal app")


def doctor_fixes(
    perms: list[tuple[str, str, str]],
    key_vendors: set[str],
    local_up: set[str],
    cfg: Config,
    host_app: str = "your terminal app",
    app: tuple[str | None, bool | None] = (None, None),
) -> list[str]:
    """Plain-word fixes for what `doctor` found. Empty list = nothing to fix.

    `app` is app_selection(): the provider picked in SkyDive.app and whether
    its key is saved. A keyed provider with no key fails every request, so it
    is always a fix, never "All good"."""
    fixes: list[str] = []
    for name, status, _why in perms:
        if name == "Microphone":
            if status == "DENIED":
                fixes.append(
                    f"Microphone is blocked for {host_app}. Only needed for --voice. Turn it on in "
                    "System Settings > Privacy & Security > Microphone, then restart the app."
                )
            continue
        if status == "ok" or name not in PERM_PANES:
            continue
        pane, label, effect = PERM_PANES[name]
        fixes.append(
            f"{name} is off, so {effect} Open System Settings > Privacy & Security > {label}, turn on "
            f"{host_app}, then quit and reopen it. Shortcut: "
            f"open 'x-apple.systempreferences:com.apple.preference.security?{pane}'"
        )
    vendor, _ = split_spec(cfg.provider)
    usable = bool(key_vendors) or bool(local_up)
    if not usable and sys.platform == "win32":
        fixes.append(
            "No model is reachable. Set $env:OPENROUTER_API_KEY in PowerShell or start Ollama. "
            "For an offline demo run skydive run --provider fake:demo --text hi"
        )
    elif not usable:
        fixes.append(
            "No model is reachable: no API key in the environment and no local server running. Pick one: "
            "export OPENROUTER_API_KEY=... (one key, many models), start Ollama (ollama serve), or "
            "use your ChatGPT plan: install the Codex CLI, run codex login, then --provider chatgpt:. "
            "Using the app instead? Paste the key in SkyDive.app > Settings > Models; the app hands it "
            "only to the SkyDive it starts, not to this terminal. To try it with no model at all: "
            "skydive run --provider fake:demo --text hi"
        )
    elif why := unknown_vendor(cfg.provider, cfg):
        fixes.append(f"The configured model {cfg.provider} names no provider: {why}. Check the spelling.")
    elif not vendor_has_key(cfg, cfg.provider):
        # The key's vendor, not the spec's: claude:... and openai-responses:...
        # need the Anthropic and OpenAI keys the app's providers use.
        needs = key_vendor(cfg.provider) or vendor
        env = KEY_ENV_FOR.get(needs, f"the {needs} key")
        alt = next((DEFAULT_PING_MODELS[v] for v in DEFAULT_PING_MODELS if v in key_vendors), None)
        hint = f", or use a model you have a key for: --provider {alt}" if alt else ""
        fix = f"The configured model {cfg.provider} needs {env}, which is not set. Set {env} in your environment{hint}."
        app_name = app[0]
        if app_name and APP_PROVIDERS.get(app_name.lower()) != needs:
            fix += f" This is only for SkyDive started in this terminal: SkyDive.app uses {app_name}."
        fixes.append(fix)
    elif vendor in LOCAL_SERVERS and vendor not in local_up:
        name, start = LOCAL_SERVERS[vendor]
        try:
            where = f" at {cfg.base_url(vendor)}"
        except ValueError:
            where = ""
        alt = next((f"--provider {v}:<model>" for v in LOCAL_SERVERS if v in local_up), None)
        alt = alt or next(
            (f"--provider {DEFAULT_PING_MODELS[v]}" for v in DEFAULT_PING_MODELS if v in key_vendors), None
        )
        hint = f", or use a model that is ready: {alt}" if alt else ""
        fixes.append(
            f"The configured model {cfg.provider} runs on {name}, which is not serving any model{where}. "
            f"Start it ({start}) and load a model{hint}."
        )
    app_name, app_key_saved = app
    app_account = KEY_ENV_FOR.get(APP_PROVIDERS.get((app_name or "").lower(), ""))
    if app_name and app_account and app_key_saved is False:
        fixes.append(
            f"SkyDive.app uses {app_name}, which needs {app_account}, but none is saved in the app, so "
            f"every request in the app fails. Paste the key in SkyDive > Settings > Models, or pick "
            "Local there to use Ollama on this Mac with no key."
        )
    return fixes


def doctor_notes(cfg: Config) -> list[str]:
    """Things that work but could be better. Not problems."""
    notes = []
    if not vendor_has_key(cfg, cfg.decider):
        used = usable_decider(cfg)
        if used == "local":
            notes.append(
                f"The safety checker {cfg.decider} has no key, so SkyDive uses the offline 'local' checker. "
                "That works, but Drive is refused and finished tasks cannot be checked on screen; set "
                "OPENAI_API_KEY, or use a model that takes images, for a checker that sees the screen."
            )
        else:
            notes.append(
                f"The safety checker {cfg.decider} has no key, so SkyDive checks with {used}, the planner's "
                "own model. A separate model (OPENAI_API_KEY) would be a more independent check."
            )
    return notes


def pointer_check(cfg: Config, probe: Callable[..., Coroutine[Any, Any, str]] | None = None) -> tuple[str, str | None]:
    """(status line, fix or None) for the pointer lane. Sends no frames."""
    if not cfg.pointer or cfg.pointer.strip().lower() in ("off", "none"):
        return "off (optional: SKYDIVE_POINTER=dexter and SKYDIVE_DEXTER_URL=ws://host:port/ws)", None
    from skydive.pointer import PointerError, pointer_url
    from skydive.pointer.dexter import cleartext_remote
    from skydive.pointer.dexter import probe as dexter_probe

    try:
        url = pointer_url(cfg.pointer, cfg)
    except PointerError as exc:
        return f"MISCONFIGURED: {exc}", f"The pointer lane is on but {exc}."
    try:
        status = asyncio.run((probe or dexter_probe)(url, cfg.api_key("dexter")))
    except PointerError as exc:
        return f"NOT REACHABLE: {exc}", (
            f"The pointer lane is on but no dexter-server answers at {url}. Start one (on a Mac: "
            "dexter-server serve --host 127.0.0.1 --port 8770 --device mlx), fix SKYDIVE_DEXTER_URL, "
            "or unset SKYDIVE_POINTER."
        )
    line = f"{url} ok, {status}"
    if cleartext_remote(url):
        line += " (WARNING: ws:// to another host sends app frames unencrypted; use wss:// or an SSH tunnel)"
    return line + ". Frames flow only from a client with a target app.", None


LOCAL_STT_START = (
    "whisper-server --host 127.0.0.1 --port 8178 --inference-path /v1/audio/transcriptions -l auto -m <model.bin>"
)


def voice_check(cfg: Config, probe: Callable[..., Coroutine[Any, Any, str]] | None = None) -> tuple[str, str | None]:
    """(status line, fix or None) for speech-to-text. Sends no audio."""
    from skydive.voice.stt import LOCAL_VENDOR, language_name, probe_local

    vendor, _ = split_spec(cfg.stt)
    lang = f", language {language_name(cfg.stt_language)}" if cfg.stt_language else ", language auto"
    if vendor == "fake":
        return f"{cfg.stt} (scripted, no audio is sent anywhere){lang}", None
    if vendor != LOCAL_VENDOR:
        where = "sent to " + (cfg.base_url(vendor) or vendor)
        key = key_vendor(cfg.stt)
        missing = key is not None and cfg.api_key(key) is None
        line = f"{cfg.stt}, audio is {where}{lang}" + (" (key missing)" if missing else "")
        fix = None
        if missing and key is not None:
            fix = (
                f"Voice uses {cfg.stt}, which needs {KEY_ENV_FOR.get(key, 'a ' + key + ' key')}. Set it, or keep "
                "the voice on this Mac with a local Whisper server: --stt whisper-local (README: Voice that stays on your Mac)."
            )
        return line, fix
    base = cfg.base_url_unchecked(LOCAL_VENDOR)
    status = asyncio.run((probe or probe_local)(base))
    line = f"{cfg.stt}, audio stays on this Mac: {status}{lang}"
    if status.startswith("answers"):
        return line, None
    if status.startswith("REFUSED"):
        return line, (
            f"The local speech-to-text URL is not on this Mac ({base}). Set "
            "SKYDIVE_WHISPER_LOCAL_BASE_URL=http://127.0.0.1:8178/v1."
        )
    return line, (
        f"Voice is set to stay on this Mac, but no local Whisper server answers at {base}. "
        f"Start one (README: Voice that stays on your Mac): {LOCAL_STT_START}"
    )


def chatgpt_plan_check(
    cfg: Config, find: Callable[..., str | None] | None = None, status: Callable[[str], str] | None = None
) -> tuple[str, str | None]:
    """(status line, fix or None) for "Use my ChatGPT plan". Runs only
    `codex login status` and reports its category: never a token, never the
    CLI's own output, and Codex's credential files are never opened."""
    from skydive.models.providers import chatgpt

    codex = (find or chatgpt.find_codex)(cfg)
    selected = split_spec(cfg.provider)[0] in ("chatgpt", "codex")
    if not codex:
        if chatgpt.ownership_issue():
            line = "Codex CLI lookup skipped (file ownership checks unavailable on this platform)"
            hint = "SkyDive cannot verify Codex CLI file ownership. Choose another provider."
            return line, hint if selected else None
        return (
            "Codex CLI not found (optional: lets SkyDive use your ChatGPT plan, provider chatgpt:)",
            chatgpt.INSTALL_HINT if selected else None,
        )
    state = (status or chatgpt.login_status)(codex)
    words = {
        "chatgpt": "signed in with ChatGPT",
        "api-key": "signed in with an API key (not a ChatGPT plan)",
        "signed-out": "not signed in",
        "unknown": "sign-in state unknown",
    }[state]
    line = f"Codex CLI at {codex}, {words}" + ("; selected" if selected else "; use it with --provider chatgpt:")
    fix = None
    if selected and state in ("signed-out", "unknown"):
        fix = f"The ChatGPT plan is selected but the Codex CLI is {words}. {chatgpt.SIGN_IN_HINT}"
    return line, fix


def agent_accounts_check(detect: Callable[[], dict[str, str]] | None = None) -> list[str]:
    """`codex login status`, `claude auth status` and `agy login --status`, at
    once, each with a deadline; categories only, no credential file opened."""
    from skydive.models import accounts

    return accounts.summary((detect or accounts.detect)())


def _port_open(host: str, port: int) -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def cmd_doctor(args: argparse.Namespace) -> int:
    if getattr(args, "bundle", None) is not None:
        return save_bundle(args)
    return _doctor(args)


def save_bundle(args: argparse.Namespace) -> int:
    """doctor --bundle (T10.3): the report, permissions, the brain log tail and
    the last run's timings in one redacted zip. No pings: nothing leaves."""
    import contextlib
    import io
    import time
    from pathlib import Path

    from skydive.system.diagnostics import build_bundle, default_brain_log

    cfg = config_from_args(args)
    args.ping = False
    report = io.StringIO()
    with contextlib.redirect_stdout(report):
        _doctor(args)
    path = Path(args.bundle or f"skydive-diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.zip").expanduser()
    entries = build_bundle(
        path,
        doctor_text=report.getvalue(),
        permission_checks=_perm_checks(),
        brain_log=Path(args.brain_log).expanduser() if getattr(args, "brain_log", None) else default_brain_log(),
        runs_dir=cfg.runs_path,
    )
    print(f"Saved {path}")
    print("Inside (keys redacted, typed text masked): " + ", ".join(entries))
    print("Nothing was uploaded. Attach the file to a bug report if you want to.")
    return 0


def _doctor(args: argparse.Namespace) -> int:
    cfg = config_from_args(args)
    print(f"skydive {__version__} doctor\n")
    print("Permissions (granted to the app that runs this terminal):")
    perms = _perm_checks()
    for name, status, why in perms:
        print(f"  {name:<17} {status:<14} {why}")
    try:
        from skydive.perception.displays import cursor_position, list_displays

        print("\nDisplays:")
        unit = "px" if sys.platform == "win32" else "pt"
        for d in list_displays():
            main = " main" if d.is_main else ""
            print(
                f"  id {d.display_id}{main}: origin ({d.x:.0f},{d.y:.0f}) {d.width_pt:.0f}x{d.height_pt:.0f} {unit} @{d.scale:g}x"
            )
        cx, cy = cursor_position()
        print(f"  cursor at ({cx:.0f},{cy:.0f})")
    except Exception as exc:
        print(f"\nDisplays: error {redact(str(exc))}")
    print("\nProvider keys (env var names only, values never printed):")
    for vendor in (
        "openai",
        "anthropic",
        "gemini",
        "openrouter",
        "deepseek",
        "vercel",
        "openai-compatible",
        "typesafe",
    ):
        src = cfg.api_key_source(vendor)
        status = f"found in ${src}" if src else "missing (" + " | ".join(cfg.key_envs.get(vendor, [])) + ")"
        print(f"  {vendor:<18} {status}")
    print("\nLocal OpenAI-compatible servers:")
    local = asyncio.run(_local_servers(cfg))
    for vendor, status in local:
        print(f"  {vendor:<18} {status}")
    print(f"\nConfigured: provider={cfg.provider} decider={cfg.decider} stt={cfg.stt}")
    selection = (None, None) if sys.platform == "win32" else app_selection()
    for line in selected_key_report(cfg, *selection):
        print(line)
    # The port serve listens on: --port, else SKYDIVE_PORT, else 8765 (cli.add_port).
    port = getattr(args, "port", None) or 8765
    brain_up = _port_open("127.0.0.1", port)
    by_hand = "skydive serve" if port == 8765 else f"skydive serve --port {port}"
    if sys.platform == "win32":
        how = f"start with {by_hand}"
    else:
        how = f"SkyDive.app starts one by itself; by hand: {by_hand}"
    print(f"Brain on 127.0.0.1:{port}: " + ("running" if brain_up else f"not running ({how})"))
    failed_pings = []
    if args.ping:
        print("\nPing (tiny text requests, provider charges may apply):")
        specs = args.ping_spec or _ping_specs(cfg)
        for spec in specs:
            ok, message = asyncio.run(ping_model(spec, cfg))
            print(f"  {spec:<40} {message}")
            if not ok:
                failed_pings.append(spec)
    point_line, point_fix = pointer_check(cfg)
    print(f"Pointer lane: {point_line}")
    voice_line, voice_fix = voice_check(cfg)
    print(f"Voice (speech-to-text): {voice_line}")
    plan_line, plan_fix = chatgpt_plan_check(cfg)
    print(f"ChatGPT plan: {plan_line}")
    print("Agent CLIs signed in on this Mac (their own status command only):")
    for line in agent_accounts_check():
        print(f"  {line}")
    keys = {v for v in KEY_ENV_FOR if cfg.api_key(v)}
    up = _local_up(local)
    if "signed in with ChatGPT" in plan_line:
        up.add("chatgpt")  # the user's ChatGPT plan is a usable model with no key
    fixes = doctor_fixes(perms, keys, up, cfg, _host_app(), selection)
    if failed_pings:
        fixes.append(f"Check the ping results above for {', '.join(failed_pings)}. Verify the model name and access.")
    if point_fix:
        fixes.append(point_fix)
    if voice_fix:
        fixes.append(voice_fix)
    if plan_fix:
        fixes.append(plan_fix)
    for note in doctor_notes(cfg):
        print(f"\nNote: {note}")
    if not fixes:
        print('\nAll good. Try a safe dry run: skydive run --text "open the Downloads folder"')
    else:
        print(f"\nTo fix ({len(fixes)}):")
        for i, fix in enumerate(fixes, 1):
            print(f"  {i}. {fix}")
    return 0
