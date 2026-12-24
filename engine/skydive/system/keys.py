"""Which API key a model spec needs, and whether it is set.

One answer for every front end: `skydive run`, `skydive doctor`, `skydive
serve` and the app sessions the gateway runs. Only env var names appear
here; key values stay in Config.api_key.
"""

from __future__ import annotations

import os

from skydive.system.config import DEFAULT_DECIDER, Config, split_spec

# The env var named in fixes and notes for each keyed vendor.
KEY_ENV_FOR = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "vercel": "AI_GATEWAY_API_KEY",
}

# Specs that run without a key: local servers, on-device models, scripted
# fakes and agent CLIs that sign in by themselves.
NO_KEY = frozenset(
    {
        "local",
        "heuristic",
        "none",
        "fake",
        "nemotron",
        "ollama",
        "lmstudio",
        "vllm",
        "openai-compatible",
        "whisper-local",
        "chatgpt",
        "codex",
        "parakeet",
        "canary",
        "whisper",
    }
)

# Adapters that share another vendor's key.
SHARED_KEY = {
    "openai-decisions": "openai",
    "decisions": "openai",
    "jev": "typesafe",
    "claude": "anthropic",
    "google": "gemini",
    "gemini-live": "gemini",
    "gemini-computer-use": "gemini",
    "openai-responses": "openai",
    "openai-realtime": "openai",
    "realtime": "openai",
    "qwen": "dashscope",
    "qwen-omni": "dashscope",
}


def key_vendor(spec: str) -> str | None:
    """The vendor whose key a spec needs (None = no key needed)."""
    vendor, rest = split_spec(spec)
    if vendor in NO_KEY:
        return None
    if vendor == "structured":
        return key_vendor(rest)
    if vendor in {"jev", "typesafe"} and rest.startswith("openrouter:"):
        return "openrouter"
    return SHARED_KEY.get(vendor, vendor)


def vendor_has_key(cfg: Config, spec: str) -> bool:
    """True when `spec` needs no key or its key is set."""
    vendor = key_vendor(spec)
    return vendor is None or cfg.api_key(vendor) is not None


def planner_decider(cfg: Config) -> str | None:
    """`structured:<planner spec>` when the planner can be the safety checker:
    its vendor needs a key and has one, and it takes images. None otherwise.

    Keyless planners never qualify: scripted fakes replay fixed lines, a local
    server may run a text-only model, and the ChatGPT plan signs in by itself."""
    from skydive.models.deciders import unknown_decider
    from skydive.models.providers import get_provider

    vendor = key_vendor(cfg.provider)
    if vendor is None or cfg.api_key(vendor) is None:
        return None
    spec = f"structured:{cfg.provider}"
    if unknown_decider(spec, cfg):
        return None
    try:
        provider = get_provider(cfg.provider, cfg)
    except Exception:  # a spec without a model, a vendor missing from this build
        return None
    return spec if getattr(provider, "supports_images", False) is True else None


def usable_decider(cfg: Config, spec: str | None = None) -> str:
    """The decider spec to run: `spec` (default cfg.decider) when its key is
    set. Without it: for the built-in default only, the planner's own model
    (planner_decider, D-012); otherwise the offline 'local' checker. A
    decider the user chose is never swapped for another company's model."""
    chosen = spec or cfg.decider
    if vendor_has_key(cfg, chosen):
        return chosen
    if spec is None and chosen == DEFAULT_DECIDER and (planner := planner_decider(cfg)):
        return planner
    return "local"


# SkyDive.app: provider names in Settings -> brain vendor. Keys live in the
# login Keychain (service ai.skydive.app, account = env var name) and reach
# only the brain the app starts, as that process's environment.
APP_ID = "ai.skydive.app"
APP_PROVIDERS = {
    "openrouter": "openrouter",
    "openai": "openai",
    "anthropic": "anthropic",
    "gemini": "gemini",
    "deepseek": "deepseek",
    "vercel": "vercel",
    "vercel ai gateway": "vercel",
    "local": "ollama",
    "demo": "fake",
}
# Set by SkyDive.app on the brain it starts: the key env var names it supplied
# from the Keychain (names only, never values). Present = the app started us.
APP_KEYS_ENV = "SKYDIVE_APP_KEYS"


def app_keychain_service() -> str:
    return os.environ.get("SKYDIVE_KEYCHAIN_SERVICE") or APP_ID
