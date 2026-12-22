"""OpenAI-compatible gateways as data (M6, T6.4).

A gateway that speaks Chat Completions is a `Preset`: a table row, not a
module. Built in: OpenRouter and DeepSeek (both before were subclasses with
the same headers and payload tweaks). Any other gateway is a `[presets.<name>]`
table in the user's config, with no code:

    [presets.mygateway]
    base_url = "https://gateway.example.com/v1"
    key_env = "MYGATEWAY_API_KEY"
    coordinate_space = "auto"         # auto (by model id), pixels or norm1000
    headers = { x-title = "SkyDive" } # optional
    payload = { top_p = 0.9 }          # optional, merged into each request
    tools = false                     # true: it takes OpenAI function tools (native tool calls)

then `--provider mygateway:<model>`. A user preset registers its base URL and
key env with the config, so the usual checks apply (no credentials in the
URL, no cleartext to another host) and the key is read from the environment
at call time. A working-folder skydive.toml may not define presets: they
reroute screen frames (config.CWD_CONFIG_UNTRUSTED).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from skydive.control.grammar import COORDINATE_SPACES, NORM1000
from skydive.models.providers.base import Frame, Message, ProviderError
from skydive.models.providers.openai_compatible import OpenAICompatibleProvider

if TYPE_CHECKING:
    from skydive.system.config import Config

# Request fields a preset never overrides: the brain owns them.
RESERVED_PAYLOAD = frozenset({"model", "messages", "stream", "max_tokens", "stream_options"})
RESERVED_HEADERS = frozenset({"authorization", "content-type"})


def _frozen(m: Mapping[str, Any] | None) -> Mapping[str, Any]:
    return MappingProxyType(dict(m or {}))


@dataclass(frozen=True)
class Preset:
    vendor: str
    label: str  # the name in messages: "no OpenRouter API key"
    key_required: bool = True
    headers: Mapping[str, str] = field(default_factory=lambda: _frozen(None))
    payload: Mapping[str, Any] = field(default_factory=lambda: _frozen(None))
    coordinate_space: str | None = None  # None: by model id (grammar.model_space)
    tools: bool = False  # the gateway takes OpenAI function tools (native tool calls, T6.7)


BUILTIN: dict[str, Preset] = {
    # One key, most models. Keep latency low: no reasoning tokens unless the
    # model requires them; usage in the stream for the timing and cost meter.
    "openrouter": Preset(
        "openrouter",
        "OpenRouter",
        headers=_frozen({"x-title": "SkyDive"}),
        payload=_frozen({"reasoning": {"enabled": False}, "usage": {"include": True}}),
        tools=True,  # function tools on models that list "tools" (skydive models --tools)
    ),
    # Thinking is on by default at high effort: it would delay the first
    # command and can use up max_tokens before any command is written.
    # Asked for pixels, deepseek-flash often misses vertically; on the 0-1000
    # grid it lands on the target.
    "deepseek": Preset(
        "deepseek",
        "DeepSeek",
        payload=_frozen({"thinking": {"type": "disabled"}}),
        coordinate_space=NORM1000,
    ),
}


class PresetProvider(OpenAICompatibleProvider):
    def __init__(self, model: str, api_key: str | None, base_url: str, preset: Preset, key_env: str):
        super().__init__(model, api_key, base_url, vendor=preset.vendor)
        self.preset = preset
        self.key_env = key_env
        self.native_tools = preset.tools
        if preset.coordinate_space:
            self.coordinate_space = preset.coordinate_space

    def headers(self) -> dict[str, str]:
        if self.preset.key_required and not self._key:
            raise ProviderError(f"no {self.preset.label} API key (set {self.key_env})")
        h = super().headers()
        h.update(self.preset.headers)
        return h

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        p.update(copy.deepcopy(dict(self.preset.payload)))
        return p


def user_preset(vendor: str, table: Mapping[str, Any]) -> Preset:
    """A `[presets.<vendor>]` table as a Preset; ValueError for anything it
    cannot honour (unknown keys, a reserved request field, a bad space)."""
    allowed = {"base_url", "key_env", "key_required", "coordinate_space", "headers", "payload", "label", "tools"}
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ValueError(f"config 'presets.{vendor}' has unknown keys: {', '.join(unknown)}")
    if not isinstance(table.get("base_url"), str) or not table["base_url"].strip():
        raise ValueError(f"config 'presets.{vendor}' needs a base_url")
    headers = table.get("headers", {})
    payload = table.get("payload", {})
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise ValueError(f"config 'presets.{vendor}.headers' must be a table of strings")
    if not isinstance(payload, dict):
        raise ValueError(f"config 'presets.{vendor}.payload' must be a table")
    if bad := sorted(k for k in headers if k.lower() in RESERVED_HEADERS):
        raise ValueError(f"config 'presets.{vendor}.headers' may not set {', '.join(bad)} (the key comes from key_env)")
    if bad := sorted(k for k in payload if k in RESERVED_PAYLOAD):
        raise ValueError(f"config 'presets.{vendor}.payload' may not set {', '.join(bad)}")
    space = table.get("coordinate_space", "auto")
    if space != "auto" and space not in COORDINATE_SPACES:
        raise ValueError(f"config 'presets.{vendor}.coordinate_space' must be auto or one of {COORDINATE_SPACES}")
    key_required = table.get("key_required", True)
    if not isinstance(key_required, bool):
        raise ValueError(f"config 'presets.{vendor}.key_required' must be true or false")
    tools = table.get("tools", False)
    if not isinstance(tools, bool):
        raise ValueError(f"config 'presets.{vendor}.tools' must be true or false")
    label = table.get("label", vendor)
    return Preset(
        vendor,
        label if isinstance(label, str) and label.strip() else vendor,
        key_required=key_required,
        headers=_frozen(headers),
        payload=_frozen(payload),
        coordinate_space=None if space == "auto" else space,
        tools=tools,
    )


def preset_for(vendor: str, config: Config) -> Preset | None:
    if vendor in BUILTIN:
        return BUILTIN[vendor]
    table = config.presets.get(vendor)
    return user_preset(vendor, table) if table is not None else None


def create(model: str, config: Config, vendor: str = "openrouter") -> PresetProvider:
    preset = preset_for(vendor, config)
    if preset is None:
        raise ValueError(f"no preset for {vendor!r}")
    envs = config.key_envs.get(vendor) or [vendor.upper().replace("-", "_") + "_API_KEY"]
    return PresetProvider(model, config.api_key(vendor), config.base_url(vendor), preset, envs[0])
