"""Live mode: one always-on realtime session (voice + screen) that acts
through SkyDive line commands. See the Live mode section of the README."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from skydive.live.agent import LIVE_PROMPT, TOOLS, LiveAgent
from skydive.live.base import PRICES, LiveBackend, LiveEvent, Usage
from skydive.live.resolve import Found, ProviderGrounder, Resolver, match_ax
from skydive.system.config import split_spec

if TYPE_CHECKING:
    from skydive.system.config import Config

__all__ = [
    "LIVE_PROMPT",
    "TOOLS",
    "LiveAgent",
    "LiveBackend",
    "LiveEvent",
    "Usage",
    "PRICES",
    "Found",
    "ProviderGrounder",
    "Resolver",
    "match_ax",
    "make_backend",
    "DEFAULT_LIVE",
]

DEFAULT_LIVE = "gemini-live:gemini-4-live"
LIVE_VENDORS = {
    "gemini-live": "gemini",
    "gemini": "gemini",
    "openai-realtime": "openai",
    "realtime": "openai",
    "openai": "openai",
    "qwen": "qwen",
    "qwen-omni": "qwen",
    "dashscope": "qwen",
    "fake": "fake",
}


def make_backend(spec: str | None, config: Config, **kw: Any) -> LiveBackend:
    vendor, model = split_spec(spec or DEFAULT_LIVE)
    mod = LIVE_VENDORS.get(vendor)
    if mod is None:
        raise ValueError(f"unknown live provider {vendor!r}; known: {', '.join(sorted(LIVE_VENDORS))}")
    module = importlib.import_module(f"{__name__}.{mod}")
    return module.create(model, config, **kw)
