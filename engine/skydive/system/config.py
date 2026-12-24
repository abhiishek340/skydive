"""Typed configuration from TOML + environment + CLI overrides.

Lookup order (later wins): defaults, ~/.config/skydive/config.toml,
./skydive.toml, environment (SKYDIVE_*), CLI flags. The
working-directory file may not set keys, endpoints or safety settings
(CWD_CONFIG_UNTRUSTED).

API keys are never stored in config. Config only names the environment
variable that holds each key, so `secret-run exec --use NAME` style injection
works without the key touching disk.
"""

from __future__ import annotations

import ipaddress
import math
import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

# vendor -> env var names tried in order
DEFAULT_KEY_ENVS: dict[str, list[str]] = {
    "openai": ["OPENAI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    "openrouter": ["OPENROUTER_API_KEY"],
    "deepseek": ["DEEPSEEK_API_KEY"],
    "vercel": ["AI_GATEWAY_API_KEY"],
    "openai-compatible": ["OPENAI_COMPATIBLE_API_KEY"],
    "typesafe": ["TYPESAFE_API_KEY"],
    "dashscope": ["DASHSCOPE_API_KEY"],
    # Bearer key of a dexter-server started with DEXTER_SERVER_KEY (optional).
    "dexter": ["SKYDIVE_DEXTER_KEY"],
}

DEFAULT_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com",
    "vercel": "https://ai-gateway.vercel.sh/v1",
    "ollama": "http://localhost:11434/v1",
    "lmstudio": "http://localhost:1234/v1",
    "vllm": "http://localhost:8000/v1",
    "openai-compatible": "http://localhost:8000/v1",
    # Local Whisper server for speech-to-text (README: Voice that stays on your Mac). Loopback only:
    # audio/stt.py refuses any other host.
    "whisper-local": "http://127.0.0.1:8178/v1",
}

SKYDIVE_ENVS = {
    "SKYDIVE_POINTER": "pointer",
    "SKYDIVE_DEXTER_URL": "dexter_url",
    "SKYDIVE_POINTER_GUARD_BOX": "pointer_guard_box",
    "SKYDIVE_DEXTER_ALLOW_CLEARTEXT": "dexter_allow_cleartext",
}

CWD_CONFIG = Path("skydive.toml")
CONFIG_PATHS = [
    Path.home() / ".config" / "skydive" / "config.toml",
    CWD_CONFIG,
]
# A config file in the working directory can ride along with a cloned repo.
# It may not reroute API traffic, screen frames or voice (provider, stt,
# live_provider, grounder, decider), pick which env vars are
# read as keys, weaken the safety check, or choose a program to run (codex_bin).
# The user config and an explicit --config path keep full trust; environment
# variables still apply.
CWD_CONFIG_UNTRUSTED = frozenset(
    {
        "base_urls",
        "keys",
        "key_envs",
        "decider",
        "risk_check",
        "risk_threshold",
        "risk_timeout_s",
        "risk_fast_path",
        "confirmations",
        # Ask when unsure (M8): a cloned repo must not switch it off.
        "act_min_confidence",
        # Answering a confirmation by voice (M9): the user's choice, not a repo's.
        "voice_confirm",
        # External MCP servers (M11): each names a program to run.
        "mcp_servers",
        # The audit log of safety decisions (M5): a cloned repo must not turn it
        # off, or shorten how long it is kept.
        "audit_log",
        "audit_keep_days",
        "audit_keep_mb",
        # Receipt pictures keep screen content on disk (P-25): a cloned repo
        # must not turn them on, or keep them longer.
        "receipt_pictures",
        "receipt_pictures_keep_days",
        "receipt_pictures_keep_mb",
        # A preset or a fallback names where frames and keys go (M6).
        "presets",
        "fallback",
        # The spend cap and the prices it counts with (M6).
        "costs",
        "daily_budget_usd",
        "cost_log",
        "pointer",
        "dexter_url",
        "dexter_allow_cleartext",
        "codex_bin",
        # Where the screen and the voice go: a cloned repo must not pick
        # another company than the one the user chose.
        "provider",
        "stt",
        # Live mode streams screen frames and the microphone to live_provider,
        # and sends screen crops to the grounder.
        "live_provider",
        "grounder",
        # Session logs and run records: a cloned repo must not turn logging on
        # or point it into a folder it controls, where it could be committed.
        "data_dir",
        "runs_dir",
        "log_sessions",
        # Run log retention: a cloned repo must not delete the user's run logs
        # (nor keep them forever).
        "run_log_keep_days",
        "run_log_keep_mb",
        # Which display is captured, and the frame guard's allowed box.
        "display",
        "pointer_guard_box",
        # Per-app notes go into the planner prompt: a user who turned them off
        # keeps them off whatever a cloned repo says.
        "app_notes",
        # Sent as-is to OpenAI-compatible servers: on a paid endpoint a higher
        # effort bills more reasoning tokens, so a cloned repo may not raise it.
        "reasoning_effort",
        # The same for the ChatGPT plan's Codex turns.
        "codex_effort",
        # A partial transcript is a paid speech-to-text call: a smaller
        # interval bills more of them.
        "partial_every_s",
        # More accessibility rows make every planner prompt bigger (0 = all).
        "element_budget",
    }
)


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    # "[::1]" as written in a URL, "localhost." as a fully qualified name.
    name = host.strip("[]").lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False  # any other name may resolve off this Mac
    # ::ffff:127.0.0.1 is 127.0.0.1 (Python 3.11's is_loopback says no).
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def ws_proxy(url: str) -> Literal[True] | None:
    """`proxy=` for websockets' connect: None (direct) for a loopback host, so
    a local server never sends its key and frames through a proxy (as the
    httpx clients and dexter do); True (the system proxy) otherwise."""
    return None if _is_loopback(urlsplit(url).hostname) else True


def check_base_url(vendor: str, url: str) -> None:
    """Raise ValueError for a provider URL that would leak keys or screenshots.

    Keys and frames go to this URL. Credentials in the URL end up in logs, and
    cleartext http to another host sends both over the network unencrypted.
    The error never echoes the URL, which may hold a credential.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _ = parts.port  # raises on a malformed port
    except ValueError:
        raise ValueError(f"base URL for {vendor!r} is not a valid URL") from None
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError(f"base URL for {vendor!r} must not contain credentials")
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError(f"base URL for {vendor!r} must be an http:// or https:// URL")
    cleartext_ok = os.environ.get("SKYDIVE_ALLOW_CLEARTEXT_BASE_URL") == "1"
    if parts.scheme == "http" and not _is_loopback(host) and not cleartext_ok:
        raise ValueError(
            f"base URL for {vendor!r} uses cleartext http:// to {host!r}, which would send keys and screenshots "
            "unencrypted; use https://, an SSH tunnel to a local port, or set SKYDIVE_ALLOW_CLEARTEXT_BASE_URL=1"
        )


# Turn limits when the user has not set max_turns. A run that acts
# (Background, Drive) gets ACTING_MAX_TURNS: a real web task (search, pick a
# result, add it to the cart) takes more than ten turns, and 4 of 14 real
# Drive runs stopped at 6 before finishing. Dry-run and Guide keep six: they
# act on nothing, so more turns only plan more. The repeat detector (the same
# actions on a still screen, or the same line failing the same way) and Esc
# twice still stop a run that goes nowhere.
DEFAULT_MAX_TURNS = 6
ACTING_MAX_TURNS = 15
ACTING_MODES = ("background", "drive")


RUNS_IN_DATA_DIR = "@data_dir/runs"
# Folders in data_dir with retention of their own: run logs may not go there.
AUDIT_FOLDER = "audit"  # the audit logs (policy/audit.py)
PICTURES_FOLDER = "receipt-pictures"  # receipt pictures (storage/pictures.py)

# The safety checker when none is configured. Without its key, the planner's
# own model checks the screen when it can (keys.usable_decider, D-012).
DEFAULT_DECIDER = "openai:gpt-6-luna"


@dataclass
class Config:
    provider: str = "openrouter:google/gemini-3.1-flash-lite"
    decider: str = DEFAULT_DECIDER
    dry_run: bool = True

    # capture
    max_edge: int = 1280
    fps: float = 4.0
    jpeg_quality: int = 70
    change_threshold: float = 1.5  # mean abs diff (0..255) on a small gray thumbnail
    heartbeat_s: float = 2.0  # keep a frame at least this often even if unchanged
    ring_size: int = 8
    display: int = 0  # 0 = display under the cursor, else CGDirectDisplayID index (1-based)
    exclude_bundle_ids: list[str] = field(default_factory=list)

    # brain
    # 0: the mode's default, ACTING_MAX_TURNS in Background and Drive (and
    # a live terminal run), DEFAULT_MAX_TURNS in Dry-run and Guide. Any other
    # value, from the config file, SKYDIVE_MAX_TURNS or --max-turns, is used
    # in every mode.
    max_turns: int = 0
    max_seconds: float = 120.0
    max_tokens: int = 600
    frames_per_turn: int = 1
    app_response_timeout_s: float = 1.5
    # After a line the client confirmed through accessibility (an AX press,
    # a focused or a read-back value): the app took it, so the screen gets
    # only this long to show it before the next turn (Verifier._settle).
    ax_response_timeout_s: float = 0.3
    coordinate_space: str = "auto"  # how the planner writes X Y: auto (per provider) | pixels | norm1000

    # safety
    risk_threshold: float = 0.6  # normalized 0..1; at or above needs confirmation
    # A model that looks at a screenshot took 1.4-2.5 s per check in live use
    # (Haiku); at 2.5 s some timed out, and the offline fallback then scored a
    # plain Return in the address bar 1.00 and asked. A timeout still asks.
    risk_timeout_s: float = 6.0
    risk_check: str = "mutating"  # "mutating" | "off"
    # First tier of the risk check: `press #N` on, or `type #N` of one plain
    # line into, an ordinary named text field of the accessibility table
    # skips the decider call; pixel lines never do (docs/safety.md layer 4).
    # False: every mutating command waits for the decider.
    risk_fast_path: bool = True
    # Ask before irreversible, high-risk actions (send, delete, pay,
    # credentials). False: never ask; deny rules still apply. A client can
    # turn it off per session (session.create `confirmations: false`).
    confirmations: bool = True
    # Per-app policy (M5, T5.7), tighten only: app name -> {"ask": [...],
    # "deny": [...]} of policy categories (send, delete, pay, credentials,
    # shell, settings, egress, misaligned) or "all" (every input). Each config
    # layer adds to it; none can remove a rule. Asks here hold even with
    # confirmations off. Example:
    #   [app_policy.Mail]
    #   ask = ["send", "delete"]
    #   [app_policy."Bank of Example"]
    #   deny = ["all"]
    app_policy: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    # Append-only, redacted audit log of every policy decision and confirmation
    # answer (data_dir/audit, one file per brain; `skydive audit verify`).
    audit_log: bool = True
    # Audit log retention (P-03): when a brain starts, earlier runs' logs last
    # written more than audit_keep_days ago are removed, then the oldest until
    # the folder fits audit_keep_mb MiB. Whole files only, never the running
    # log; the new log records what went. 0 turns a limit off.
    audit_keep_days: int = 365
    audit_keep_mb: int = 100
    # Receipt pictures (P-25, storage/pictures.py): the screen before a
    # task's first action and after its last, downscaled, owner-only, in
    # data_dir/receipt-pictures, never sent anywhere. Off by default: run
    # logs and history keep no screen content otherwise. Kept only in a
    # Private (one-app) session from a client that reports password fields
    # (capability `secure_rects`); a frame that could show one is skipped. Each brain start removes
    # pictures older than receipt_pictures_keep_days, then the oldest until
    # the folder fits receipt_pictures_keep_mb MiB (0 turns a limit off).
    receipt_pictures: bool = False
    receipt_pictures_keep_days: int = 30
    receipt_pictures_keep_mb: int = 100
    # OpenAI-compatible gateways declared in the config (models/providers/presets.py):
    # [presets.<name>] base_url, key_env, coordinate_space, headers, payload.
    presets: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Planner fallback chain (models/providers/router.py): provider specs tried
    # in order when the planner fails before its first token with a rate limit,
    # a server error, a timeout or a refused connection.
    fallback: list[str] = field(default_factory=list)
    # Model cost (models/costs.py): prices in USD per million tokens per
    # "vendor:model" ([costs."vendor:model"] input = .., output = ..; a Live
    # backend by its name, e.g. "gemini-live:<model>"), a daily cap (0 = none)
    # and the per-call ledger in data_dir/costs.jsonl (planner turns,
    # structured decider calls, Live usage).
    costs: dict[str, dict[str, float]] = field(default_factory=dict)
    daily_budget_usd: float = 0.0
    cost_log: bool = True
    # Native tool calls (agent/tools.py): offer the commands as function tools
    # to planners that take them; their calls run like lines.
    tool_calls: bool = False
    # Perception (M7). element_budget: the most accessibility rows a prompt
    # carries; over it, rows are ranked by the request (perception/ranking.py)
    # and the rest hidden (0 = every row the client sent).
    element_budget: int = 80
    # Set-of-mark overlay (perception/marks.py): number the listed rows on the
    # planner's copy of the frame. Helps small and local vision models.
    marks: bool = False
    # On-device text recognition (perception/ocr.py) when a target app's table
    # has fewer than ocr_min_elements rows: "auto" (Apple Vision on a Mac) or "off".
    ocr: str = "auto"
    ocr_min_elements: int = 10
    # Never-touch apps (policy/never_touch.py): names or bundle ids that never
    # take input and are blacked out of every frame. Each config layer adds to it.
    never_touch: list[str] = field(default_factory=list)
    # Ask when unsure (M8, T8.4): when the decider resolves "this" or "that"
    # with less confidence than this, the first action on any candidate asks
    # the user, even with confirmations off. 0 turns it off.
    act_min_confidence: float = 0.6
    # Compaction (M8, T8.6): the planner's context window in tokens (0: from
    # the adapter or the cached public catalog, else unknown) and the share
    # of it past which the prompt sheds history frames and rows.
    context_tokens: int = 0
    compact_at: float = 0.7
    # Custom words for speech-to-text (M9, T9.4; voice/words.py): names and
    # terms sent as the transcription prompt where the backend takes one, and
    # used to correct near mishearings. At most 100.
    custom_words: list[str] = field(default_factory=list)
    # Answer a confirmation by voice (M9, T9.5): while one is open, a spoken
    # yes or no answers it. Never for payments or credentials (click only).
    voice_confirm: bool = True
    # Hands-free (M9, T9.8): it turns itself off after this many seconds without speech.
    handsfree_quiet_s: float = 600.0
    # Watchers (M11, T11.4): how long a watch runs, and how often it may ask
    # the decider about a changed frame.
    watch_minutes: float = 30.0
    watch_checks_per_minute: int = 6
    # External MCP servers as tools (M11, T11.6; agent/external_tools.py):
    # name -> {command = [...], allow = [tools], trusted = [tools that skip the question]}.
    mcp_servers: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    # pointer lane: the planner writes `point "Click the Apply button"` and a
    # pointer model does the mouse work. Off unless set. SKYDIVE_POINTER and
    # SKYDIVE_DEXTER_URL set these from the environment.
    pointer: str = ""  # "" | "dexter" | "dexter:ws://host:port/ws"
    dexter_url: str = ""
    pointer_max_seconds: float = 20.0
    # When the screen does not show the effect, Dexter presses again. Cap it.
    pointer_max_presses: int = 2
    # "x0,y0,x1,y1" in frame pixels (with a target app the frame is the app
    # crop, so these are crop-relative): refuse any frame lit outside this box
    # (privacy.check). For benches and tests against one fixture app.
    pointer_guard_box: str = ""
    # ws:// to a host that is not this Mac is refused unless this is set.
    dexter_allow_cleartext: bool = False

    # voice
    stt: str = "openai:gpt-4o-mini-transcribe"  # "whisper-local" keeps the audio on this Mac
    # Spoken language as an ISO 639-1 code ("es", "fr", "pt-BR" -> "pt"); ""
    # = detect. Sent to the transcription call and named in the planner prompt.
    stt_language: str = ""
    partial_every_s: float = 1.0

    # live mode (README: Live mode)
    live_provider: str = "gemini-live:gemini-4-live"
    grounder: str = "gemini-computer-use:gemini-3.5-flash-lite"  # "" = AX only
    live_silence_ms: int = 300  # end-of-speech silence before the live model answers

    # ChatGPT plan (provider "chatgpt:"): runs the user's own Codex CLI. Off
    # unless that provider is picked. "" = find a trusted `codex` in the usual
    # install folders, then absolute PATH folders; else an absolute path. Never
    # installed or downloaded by SkyDive, and never set by ./skydive.toml.
    codex_bin: str = ""
    codex_effort: str = "low"  # reasoning effort per planner turn; "" = the model's default

    # Ollama: thinking is off by default so thinking models
    # answer with command lines fast. [ollama] think = true keeps it on for
    # every model; think = ["qwen3-vl:8b"] keeps it on for those models only.
    ollama: dict[str, Any] = field(default_factory=dict)
    # OpenAI-compatible servers (openai-compatible, lmstudio, vllm, and
    # ollama with thinking kept on): sent as `reasoning_effort` when set, e.g.
    # "none" to turn thinking off on a server that thinks by default. "" =
    # not sent. OpenRouter, DeepSeek and Vercel never send it.
    reasoning_effort: str = ""

    # storage
    # Default: the runs folder inside data_dir (never the current folder, where
    # a log could end up committed to someone's repository).
    runs_dir: str = RUNS_IN_DATA_DIR
    log_sessions: bool = False  # serve: write one JSONL timing log per app session to runs_dir
    # Run log retention: at every brain start and after each run is written,
    # run logs last written more than run_log_keep_days ago are removed, then
    # the oldest until the runs folder's logs fit run_log_keep_mb MiB. Whole
    # files only, never the log of a run still going. 0 turns a limit off.
    run_log_keep_days: int = 30
    run_log_keep_mb: int = 100
    data_dir: str = str(Path.home() / ".skydive")
    # Per-app notes (data_dir/app-notes.json, `skydive notes`): sent to the
    # model only for the app they are written for. False: never sent. A
    # client can turn them off per session (session.create `app_notes: false`).
    app_notes: bool = True

    key_envs: dict[str, list[str]] = field(default_factory=lambda: {k: list(v) for k, v in DEFAULT_KEY_ENVS.items()})
    base_urls: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_BASE_URLS))

    # ---- secrets (never stored, read from env at call time) ----
    @property
    def runs_path(self) -> Path:
        """Where run logs go: `runs_dir`, or the runs folder inside `data_dir` by default."""
        if self.runs_dir == RUNS_IN_DATA_DIR:
            return Path(self.data_dir).expanduser() / "runs"
        return Path(self.runs_dir).expanduser()

    def api_key(self, vendor: str) -> str | None:
        for name in self.key_envs.get(vendor, []):
            value = os.environ.get(name)
            if value:
                return value
        return None

    def api_key_source(self, vendor: str) -> str | None:
        """Name of the env var that supplies the key (never the value)."""
        for name in self.key_envs.get(vendor, []):
            if os.environ.get(name):
                return name
        return None

    def base_url(self, vendor: str) -> str:
        url = self.base_url_unchecked(vendor)
        if url:
            check_base_url(vendor, url)
        return url

    def base_url_unchecked(self, vendor: str) -> str:
        """The configured URL before check_base_url. Only for callers with a
        stricter check of their own (whisper-local: loopback only, in
        audio/stt.loopback_url)."""
        env = os.environ.get(f"SKYDIVE_{vendor.upper().replace('-', '_')}_BASE_URL")
        return (env or self.base_urls.get(vendor) or "").rstrip("/")

    def ollama_think(self, model: str) -> bool:
        """True when config keeps Ollama thinking on for `model`."""
        think = self.ollama.get("think", False)
        if isinstance(think, list):
            return model in think
        return think is True

    def set_key_env(self, vendor: str, env_name: str) -> None:
        from skydive.policy.redaction import remember_env

        remember_env(env_name)  # its value is scrubbed from provider errors
        envs = self.key_envs.setdefault(vendor, [])
        if env_name in envs:
            envs.remove(env_name)
        envs.insert(0, env_name)

    def turns_for(self, mode: str) -> int:
        """The turn limit for a run in `mode` (dry-run, background, drive,
        guide). The user's own max_turns wins; otherwise Background and Drive,
        which act, get ACTING_MAX_TURNS and Dry-run and Guide
        DEFAULT_MAX_TURNS."""
        if self.max_turns > 0:
            return self.max_turns
        return ACTING_MAX_TURNS if mode in ACTING_MODES else DEFAULT_MAX_TURNS

    def public_dict(self) -> dict[str, Any]:
        """Config for logs. Contains env var names only, never values."""
        return {f.name: getattr(self, f.name) for f in fields(self)}


def _checked(key: str, current: Any, value: Any) -> Any:
    """Validate one TOML value against the field it sets.

    tomllib keeps strings, numbers and booleans apart, so without this a
    quoted number is stored as a str and only crashes where it is used
    (range(max_turns + 1), deque(maxlen=...), asyncio.timeout(...),
    risk >= threshold). Ints are allowed for float fields: TOML users write
    fps = 4, not 4.0.
    """
    if isinstance(current, bool):
        expected, ok = "a boolean", isinstance(value, bool)
    elif isinstance(current, int):
        expected, ok = "an integer", isinstance(value, int) and not isinstance(value, bool)
    elif isinstance(current, float):
        # TOML has nan and inf: refused, or fps = nan would pass every limit
        # check (nan > ceiling is False) and inf would never time out.
        expected, ok = "a finite number", isinstance(value, (int, float)) and not isinstance(value, bool)
        if ok:
            try:
                value = float(value)
            except OverflowError:  # an int too large for a float
                ok = False
            else:
                ok = math.isfinite(value)
    elif isinstance(current, str):
        expected, ok = "a string", isinstance(value, str)
    elif isinstance(current, list):
        expected, ok = (
            "a list of strings",
            isinstance(value, list) and all(isinstance(item, str) for item in value),
        )
    elif isinstance(current, dict):
        expected, ok = "a table", isinstance(value, dict)
    else:
        return value
    if not ok:
        raise ValueError(f"config {key!r} must be {expected}, got {value!r}")
    return value


def _checked_ollama(value: Any) -> dict[str, Any]:
    """[ollama] table: think = true | false | ["model", ...]."""
    if not isinstance(value, dict):
        raise ValueError(f"config 'ollama' must be a table, got {value!r}")
    think = value.get("think", False)
    if not (isinstance(think, bool) or (isinstance(think, list) and all(isinstance(m, str) for m in think))):
        raise ValueError(f"config 'ollama.think' must be true, false or a list of model names, got {think!r}")
    unknown = sorted(set(value) - {"think"})
    if unknown:
        raise ValueError(f"config 'ollama' has unknown keys: {', '.join(unknown)}")
    return dict(value)


APP_POLICY_RULES = ("ask", "deny")
APP_POLICY_CATEGORIES = frozenset(
    {"send", "delete", "pay", "credentials", "shell", "settings", "egress", "misaligned", "all"}
)


def _checked_app_policy(value: Any) -> dict[str, dict[str, list[str]]]:
    """[app_policy.<App>] tables: ask and deny lists of categories. Anything
    that would loosen the policy (an allow list, a category it cannot name)
    is refused: the policy only tightens."""
    if not isinstance(value, dict):
        raise ValueError(f"config 'app_policy' must be a table of apps, got {value!r}")
    out: dict[str, dict[str, list[str]]] = {}
    for app, rules in value.items():
        if not isinstance(app, str) or not app.strip():
            raise ValueError("config 'app_policy' needs app names")
        if not isinstance(rules, dict):
            raise ValueError(f"config 'app_policy.{app}' must be a table with ask and deny lists")
        loosening = sorted(set(rules) - set(APP_POLICY_RULES))
        if loosening:
            raise ValueError(
                f"config 'app_policy.{app}' only tightens: use ask or deny, not {', '.join(map(repr, loosening))}"
            )
        entry: dict[str, list[str]] = {}
        for rule in APP_POLICY_RULES:
            cats = rules.get(rule, [])
            if not isinstance(cats, list) or not all(isinstance(c, str) for c in cats):
                raise ValueError(f"config 'app_policy.{app}.{rule}' must be a list of categories")
            unknown = sorted({c.strip().lower() for c in cats} - APP_POLICY_CATEGORIES)
            if unknown:
                known = ", ".join(sorted(APP_POLICY_CATEGORIES))
                raise ValueError(f"config 'app_policy.{app}.{rule}' has unknown categories {unknown}; use {known}")
            entry[rule] = sorted({c.strip().lower() for c in cats})
        out[app.strip()] = entry
    return out


def merge_app_policy(base: dict[str, dict[str, list[str]]], more: dict[str, dict[str, list[str]]]) -> None:
    """Add `more` to `base`: rules only accumulate, so a later config layer
    (a working-folder skydive.toml) can tighten the policy but never drop a
    rule the user set."""
    by_key = {k.casefold(): k for k in base}
    for app, rules in more.items():
        key = by_key.setdefault(app.casefold(), app)
        entry = base.setdefault(key, {})
        for rule, cats in rules.items():
            entry[rule] = sorted(set(entry.get(rule, [])) | set(cats))


def _apply_presets(cfg: Config, value: Any) -> None:
    """[presets.<name>] tables: validated, then their base URL and key env
    join the config so the usual URL checks and key lookup apply."""
    from skydive.models.providers import VENDORS
    from skydive.models.providers.presets import user_preset

    if not isinstance(value, dict):
        raise ValueError(f"config 'presets' must be a table of gateways, got {value!r}")
    for name, table in value.items():
        if not isinstance(name, str) or not name.strip() or ":" in name:
            raise ValueError("config 'presets' needs names without a colon")
        if name in VENDORS or name in DEFAULT_KEY_ENVS:
            raise ValueError(f"config 'presets.{name}' would shadow a built-in vendor; pick another name")
        if not isinstance(table, dict):
            raise ValueError(f"config 'presets.{name}' must be a table")
        user_preset(name, table)  # ValueError for anything it cannot honour
        cfg.presets[name] = dict(table)
        cfg.base_urls[name] = table["base_url"].strip().rstrip("/")
        key_env = table.get("key_env")
        if key_env is not None:
            if not isinstance(key_env, str) or not key_env.strip():
                raise ValueError(f"config 'presets.{name}.key_env' must be an env var name")
            from skydive.policy.redaction import remember_env

            remember_env(key_env.strip())  # scrubbed from errors, kept from MCP servers
            cfg.key_envs[name] = [key_env.strip()]


def _apply(cfg: Config, data: dict[str, Any]) -> None:
    names = {f.name for f in fields(cfg)}
    for key, value in data.items():
        key = key.replace("-", "_")
        if key in ("keys", "base_urls"):
            if not isinstance(value, dict) or not all(isinstance(item, str) for item in value.values()):
                raise ValueError(f"config {key!r} must be a table of strings")
            if key == "keys":
                for vendor, env_name in value.items():
                    cfg.set_key_env(vendor, env_name)
            else:
                cfg.base_urls.update(value)
        elif key == "ollama":
            cfg.ollama.update(_checked_ollama(value))
        elif key == "app_policy":
            merge_app_policy(cfg.app_policy, _checked_app_policy(value))
        elif key == "presets":
            _apply_presets(cfg, value)
        elif key == "costs":
            from skydive.models.costs import checked_costs

            cfg.costs.update(checked_costs(value))
        elif key in names:
            setattr(cfg, key, _checked(key, getattr(cfg, key), value))


def _coerce(current: Any, raw: str) -> Any:
    if isinstance(current, bool):
        return raw.lower() in {"1", "true", "yes", "on"}
    if isinstance(current, int):
        return int(raw)
    if isinstance(current, float):
        return float(raw)
    if isinstance(current, list):
        return [p for p in raw.split(",") if p]
    return raw


class ConfigError(ValueError):
    """A config file could not be opened or parsed."""


def _untrusted(data: dict[str, Any]) -> dict[str, Any]:
    """Drop keys a working-directory config may not set, and say which."""
    dropped = [k for k in data if str(k).replace("-", "_") in CWD_CONFIG_UNTRUSTED]
    if dropped:
        print(
            f"warning: ignoring {', '.join(dropped)} from ./skydive.toml (a working-directory "
            "config may not change keys, endpoints or safety checks; use the user config or --config)",
            file=sys.stderr,
            flush=True,
        )
    return {k: v for k, v in data.items() if k not in dropped}


# Limits a working-directory config may lower but not raise (S-13): a cloned
# repo must not make a run longer, its replies bigger or its frames larger or
# more frequent than the user allows.
# Higher means more tokens, more or bigger frames, longer runs, watches, presses
# or listening.
CWD_CONFIG_CEILINGS = (
    "max_tokens",
    "max_turns",
    "fps",
    "max_edge",
    "jpeg_quality",
    "max_seconds",
    "frames_per_turn",
    "watch_minutes",
    "watch_checks_per_minute",
    "pointer_max_presses",
    "handsfree_quiet_s",
)
# The least a working-directory value may be: (lowest, inclusive). Lower is
# not a smaller limit but a broken one (a zero-pixel frame, a zero-second run,
# a zero or negative fps), so it is dropped like a raise. jpeg_quality also
# stops at 100. max_turns has its own rule (0 is the mode's limit).
_CWD_CONFIG_FLOORS: dict[str, tuple[float, bool]] = {
    "max_tokens": (1, True),
    "max_edge": (1, True),
    "jpeg_quality": (1, True),
    "fps": (0, False),
    "max_seconds": (0, False),
    "frames_per_turn": (1, True),
    "watch_minutes": (0, False),
    "watch_checks_per_minute": (1, True),
    "pointer_max_presses": (0, True),
    "handsfree_quiet_s": (0, False),
}


def _below_floor(name: str, asked: float) -> bool:
    if name == "jpeg_quality" and asked > 100:
        return True
    floor = _CWD_CONFIG_FLOORS.get(name)
    if floor is None:
        return False
    lowest, inclusive = floor
    return asked < lowest if inclusive else asked <= lowest


def _only_lowers(cfg: Config, data: dict[str, Any]) -> dict[str, Any]:
    """Drop a working-directory value above the trusted one, or below the
    least that works (_CWD_CONFIG_FLOORS), and say which. max_turns 0 means
    the mode's own limit (DEFAULT_MAX_TURNS, or ACTING_MAX_TURNS in
    Background and Drive): with a trusted 0 the ceiling is the smaller one,
    and a working-directory 0 is a raise unless the trusted limit is already
    at least the larger one."""
    out, raised, broken = {}, [], []
    for key, value in data.items():
        name = str(key).replace("-", "_")
        if name in CWD_CONFIG_CEILINGS:
            trusted = getattr(cfg, name)
            asked = _checked(name, trusted, value)
            ceiling = DEFAULT_MAX_TURNS if name == "max_turns" and trusted == 0 else trusted
            if asked > ceiling or (name == "max_turns" and asked == 0 and 0 < trusted < ACTING_MAX_TURNS):
                raised.append(f"{key} = {value!r}")
                continue
            if _below_floor(name, asked):
                broken.append(f"{key} = {value!r}")
                continue
        out[key] = value
    if raised:
        print(
            f"warning: ignoring {', '.join(raised)} from ./skydive.toml (a working-directory config may lower "
            "these limits, not raise them; use the user config or --config)",
            file=sys.stderr,
            flush=True,
        )
    if broken:
        print(
            f"warning: ignoring {', '.join(broken)} from ./skydive.toml (below the least that still works; "
            "use the user config or --config)",
            file=sys.stderr,
            flush=True,
        )
    return out


def _only_adds_exclusions(cfg: Config, data: dict[str, Any]) -> dict[str, Any]:
    """A working-directory config may hide more apps from capture, never fewer:
    its exclude_bundle_ids joins the trusted list instead of replacing it (an
    empty list would otherwise show a password manager in frames again)."""
    out = {}
    for key, value in data.items():
        if (name := str(key).replace("-", "_")) in ("exclude_bundle_ids", "never_touch"):
            trusted = getattr(cfg, name)
            more = _checked(name, trusted, value)
            value = trusted + [b for b in more if b not in trusted]
        out[key] = value
    return out


def _check_runs_dir(cfg: Config) -> None:
    """Run logs never go in (or under) the audit log folder or the receipt
    pictures folder: each prunes its own folder by its own rule, and run logs
    kept there could be removed by it, an open one too."""
    runs = _real_path(cfg.runs_path)
    for name, what in ((AUDIT_FOLDER, "audit log"), (PICTURES_FOLDER, "receipt pictures")):
        folder = Path(cfg.data_dir) / name
        real = _real_path(folder)
        if runs == real or real in runs.parents:
            raise ConfigError(
                f"runs_dir cannot be the {what} folder {folder} or a folder inside it: its retention would "
                "remove run logs (check --runs-dir, SKYDIVE_RUNS_DIR or the config file)"
            )


def _real_path(path: Path) -> Path:
    """`path` absolute, with links and `..` resolved, compared without case
    where the file system usually ignores it (macOS, Windows)."""
    try:
        real = path.expanduser().resolve()
    except (OSError, RuntimeError):  # a link loop: compare as written
        real = Path(os.path.abspath(path.expanduser()))
    return Path(str(real).casefold()) if sys.platform in ("darwin", "win32") else real


def load_config(path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> Config:
    cfg = Config()
    paths = [Path(path).expanduser()] if path is not None else CONFIG_PATHS
    for p in paths:
        if path is None and not p.is_file():
            continue
        try:
            # Windows PowerShell 5.1 writes a leading BOM with -Encoding UTF8.
            data = tomllib.loads(p.read_bytes().decode("utf-8-sig"))
            if path is None and p == CWD_CONFIG:
                data = _only_lowers(cfg, _only_adds_exclusions(cfg, _untrusted(data)))
            _apply(cfg, data)
        except (OSError, ValueError) as exc:
            detail = exc.strerror if isinstance(exc, OSError) else str(exc)
            raise ConfigError(f"cannot read config {p}: {detail}") from exc
    for f in fields(cfg):
        raw = os.environ.get(f"SKYDIVE_{f.name.upper()}")
        if raw is not None and not isinstance(getattr(cfg, f.name), dict):
            setattr(cfg, f.name, _coerce(getattr(cfg, f.name), raw))
    for env, name in SKYDIVE_ENVS.items():
        if os.environ.get(env):
            setattr(cfg, name, _coerce(getattr(cfg, name), os.environ[env]))
    if overrides:
        try:
            _apply(cfg, {k: v for k, v in overrides.items() if v is not None})
        except ValueError as exc:  # a bad command-line value: an error message, not a traceback
            raise ConfigError(f"{exc} (check the command line)") from exc
    # Path("") is the current directory. Only store notes, tasks or logs
    # there if the user chose it explicitly (e.g. ".").
    if not cfg.data_dir.strip():
        raise ConfigError("data_dir cannot be blank (check SKYDIVE_DATA_DIR or the config file)")
    if not cfg.runs_dir.strip():
        raise ConfigError("runs_dir cannot be blank (check --runs-dir, SKYDIVE_RUNS_DIR or the config file)")
    # Expanded once here: the audit log, cost ledger and task database open
    # Path(cfg.data_dir) as is, which would make a folder named "~".
    cfg.data_dir = str(Path(cfg.data_dir).expanduser())
    if cfg.runs_dir != RUNS_IN_DATA_DIR:
        cfg.runs_dir = str(Path(cfg.runs_dir).expanduser())
    _check_runs_dir(cfg)
    # A zero-length deque silently drops every frame. A turn needs at least one.
    if not 1 <= cfg.ring_size <= sys.maxsize:
        raise ConfigError(f"ring_size must be between 1 and {sys.maxsize} (check SKYDIVE_RING_SIZE or the config file)")
    if cfg.max_turns < 0:
        raise ConfigError(
            "max_turns must be 0 (the mode's default) or more (check --max-turns, SKYDIVE_MAX_TURNS or the config file)"
        )
    if not (math.isfinite(cfg.fps) and cfg.fps > 0):
        raise ConfigError(f"fps must be above 0, got {cfg.fps!r} (check --fps, SKYDIVE_FPS or the config file)")
    if cfg.frames_per_turn < 1:
        raise ConfigError("frames_per_turn must be at least 1 (check SKYDIVE_FRAMES_PER_TURN or the config file)")
    if cfg.ocr not in ("auto", "off"):
        raise ConfigError(f"ocr must be auto or off, got {cfg.ocr!r} (check SKYDIVE_OCR or the config file)")
    if cfg.ocr_min_elements < 0:
        raise ConfigError("ocr_min_elements must be 0 or more (check SKYDIVE_OCR_MIN_ELEMENTS or the config file)")
    if cfg.element_budget < 0:
        raise ConfigError(
            "element_budget must be 0 (every row) or more (check SKYDIVE_ELEMENT_BUDGET or the config file)"
        )
    from skydive.agent.external_tools import checked_servers
    from skydive.voice.words import checked_words  # here: the voice package imports this module

    try:
        cfg.mcp_servers = checked_servers(cfg.mcp_servers)
    except ValueError as exc:
        raise ConfigError(f"{exc} (check the config file)") from exc

    try:
        cfg.custom_words = checked_words(cfg.custom_words)
    except ValueError as exc:
        raise ConfigError(f"{exc} (check the config file)") from exc
    if not (math.isfinite(cfg.watch_minutes) and cfg.watch_minutes > 0) or not 1 <= cfg.watch_checks_per_minute <= 60:
        raise ConfigError(
            "watch_minutes must be above 0 and watch_checks_per_minute between 1 and 60 (check the config file)"
        )
    if cfg.context_tokens < 0:
        raise ConfigError(
            "context_tokens must be 0 (unknown) or more "
            "(check --context-tokens, SKYDIVE_CONTEXT_TOKENS or the config file)"
        )
    if not (math.isfinite(cfg.compact_at) and 0 < cfg.compact_at <= 1):
        raise ConfigError(
            "compact_at must be above 0 and at most 1 (check --compact-at, SKYDIVE_COMPACT_AT or the config file)"
        )
    if not (math.isfinite(cfg.act_min_confidence) and 0 <= cfg.act_min_confidence <= 1):
        raise ConfigError(
            "act_min_confidence must be between 0 (off) and 1 "
            "(check --act-min-confidence, SKYDIVE_ACT_MIN_CONFIDENCE or the config file)"
        )
    for key in (
        "audit_keep_days",
        "audit_keep_mb",
        "receipt_pictures_keep_days",
        "receipt_pictures_keep_mb",
        "run_log_keep_days",
        "run_log_keep_mb",
    ):
        if getattr(cfg, key) < 0:
            raise ConfigError(f"{key} must be 0 (no limit) or more (check SKYDIVE_{key.upper()} or the config file)")
    if cfg.daily_budget_usd < 0 or not math.isfinite(cfg.daily_budget_usd):
        raise ConfigError(
            "daily_budget_usd must be 0 (no cap) or more (check SKYDIVE_DAILY_BUDGET_USD or the config file)"
        )
    return cfg


def split_spec(spec: str) -> tuple[str, str]:
    """ "openrouter:google/gemini-2.5-flash" -> ("openrouter", "google/gemini-2.5-flash")."""
    vendor, sep, rest = spec.partition(":")
    if not sep:
        return vendor.strip().lower(), ""
    return vendor.strip().lower(), rest.strip()
