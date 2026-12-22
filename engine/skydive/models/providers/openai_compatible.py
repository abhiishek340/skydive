"""OpenAI-compatible Chat Completions streaming: Ollama, LM Studio, vLLM, any
server that speaks /v1/chat/completions; presets (OpenRouter, DeepSeek, user
gateways) and Vercel build on it.

Native tool calls (M6, T6.7): when the brain passes tools, they go out as
OpenAI function tools, and each streamed call comes back as one command line
(`click 120 340`) after the whole reply is in, so it goes through the same
parser and safety gate as text. Adapters say they take tools with
`native_tools` (capabilities.py)."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from skydive.control.grammar import model_space, quote
from skydive.models.providers._http import sse_json
from skydive.models.providers.base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from skydive.policy.redaction import redact
from skydive.system.config import _is_loopback

if TYPE_CHECKING:
    from skydive.system.config import Config

OLLAMA_PORT = 11434
# Thinking off on Ollama. /v1/chat/completions reads `reasoning_effort`
# ("none" turns thinking off; GPT-OSS maps it to "low"); the native /api/chat
# reads `think`. Ollama ignores fields it does not know, so both are sent and
# whichever this Ollama version reads takes effect.
OLLAMA_THINK_OFF = {"reasoning_effort": "none", "think": False}
# Finish reasons that end a reply before the model finished it.
CUTOFF_REASONS = ("length",)
# Finish reasons for a reply the model ended itself. Any other reason
# (content_filter, error, a vendor's own word) is a cut-off too, and so is a
# stream that ends with no finish reason at all.
NORMAL_REASONS = ("stop", "tool_calls", "function_call", "eos")
# Tool arguments that already hold a whole command line.
_LINE_ARGS = ("line", "command")
# A bare argument (a key chord, an element number) is one plain token; anything
# else is quoted, so the parser refuses it instead of reading it loosely.
_BARE = re.compile(r"[A-Za-z0-9+_.\-]{1,40}")


def _arg(value: Any, schema: dict[str, Any] | None = None) -> str:
    schema = schema or {}
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return schema.get("x-prefix", "") + str(value)
    text = str(value)
    if schema.get("x-bare") and _BARE.fullmatch(text):
        return schema.get("x-prefix", "") + text
    return quote(text)


def tool_call_line(name: str, arguments: str, tools: Sequence[ToolSpec] = ()) -> str:
    """One command line for a function call: the verb (the tool's `x-verb`, or
    its name), then its arguments in the order the tool declares them (numbers
    bare, text quoted; `x-bare` tokens and `x-prefix` as the grammar writes
    them: `press cmd+c`, `press #3`)."""
    name = name.strip()
    try:
        args = json.loads(arguments) if arguments.strip() else {}
    except json.JSONDecodeError:
        args = {}
    if not isinstance(args, dict):
        args = {}
    for key in _LINE_ARGS:
        if isinstance(args.get(key), str) and len(args) == 1:
            return args[key].strip()
    spec = next((t for t in tools if t.name == name), None)
    props: dict[str, Any] = (spec.parameters.get("properties") or {}) if spec else {}
    order = list(props) + [k for k in args if k not in props]
    verb = (spec.parameters.get("x-verb") if spec else None) or name
    parts = [verb] + [_arg(args[k], props.get(k)) for k in order if k in args and args[k] is not None]
    return " ".join(parts)


def complete_calls(calls: dict[int, dict[str, str]], tools: Sequence[ToolSpec]) -> list[str] | None:
    """Command lines for buffered calls, in order; None when any named call's
    arguments are not a whole JSON object (a cut-off call)."""
    lines = []
    for _, call in sorted(calls.items()):
        if not call["name"]:
            continue
        raw = call["arguments"]
        if raw.strip():
            try:
                if not isinstance(json.loads(raw), dict):
                    return None
            except json.JSONDecodeError:
                return None
        lines.append(tool_call_line(call["name"], raw, tools))
    return lines


def function_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """ToolSpecs as OpenAI function tools; the x- hints stay on this side."""
    out = []
    for t in tools:
        params = {
            k: v for k, v in (t.parameters or {"type": "object", "properties": {}}).items() if not k.startswith("x-")
        }
        props = params.get("properties")
        if isinstance(props, dict):
            params["properties"] = {
                k: {kk: vv for kk, vv in v.items() if not kk.startswith("x-")} if isinstance(v, dict) else v
                for k, v in props.items()
            }
        out.append(
            {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": params}}
        )
    return out


def build_payload(model: str, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
    out: list[dict] = [{"role": m.role, "content": m.content} for m in messages]
    if images:
        if not out or out[-1]["role"] != "user":
            out.append({"role": "user", "content": ""})
        text = out[-1]["content"]
        parts: list[dict] = [{"type": "image_url", "image_url": {"url": f.data_url()}} for f in images]
        if text:
            parts.append({"type": "text", "text": text})
        out[-1]["content"] = parts
    return {
        "model": model,
        "messages": out,
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "stream_options": {"include_usage": True},
    }


class OpenAICompatibleProvider:
    supports_images = True
    supports_audio_in = False
    vendor = "openai-compatible"
    # Function tools differ by server and model: off unless an adapter or a
    # preset says the endpoint takes them (capabilities.py, presets.py).
    native_tools = False

    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        vendor: str | None = None,
        think_off: bool = False,
        reasoning_effort: str = "",
    ):
        if vendor:
            self.vendor = vendor
        # Ollama thinking models spend seconds thinking before the first
        # command line; off unless config keeps it on (is_ollama, create).
        self.think_off = think_off
        # Config reasoning_effort, only from create() below: the OpenRouter,
        # DeepSeek and Vercel subclasses build their own and never send it.
        self.reasoning_effort = reasoning_effort.strip()
        self.model = model
        self.name = f"{self.vendor}:{model}"
        self._key = api_key
        self.base_url = base_url
        self.timing = StreamTiming()
        self.finished = False
        self.coordinate_space = model_space(model)

    def headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self._key:
            h["authorization"] = f"Bearer {self._key}"
        return h

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = build_payload(self.model, messages, images, max_tokens)
        if self.think_off:
            p.update(OLLAMA_THINK_OFF)
        elif self.reasoning_effort:
            p["reasoning_effort"] = self.reasoning_effort
        return p

    def choice_delta(self, choice: dict) -> dict:
        """The delta of the reply the brain asked for (choice 0), noting a
        cut-off. The finish reason can arrive in an event of its own, after
        the text it ends."""
        if choice.get("index", 0) != 0:
            return {}  # one reply is requested; another choice is never read
        reason = choice.get("finish_reason")
        if reason:
            self.finished = True
            if reason in CUTOFF_REASONS or reason not in NORMAL_REASONS:
                self.timing.mark_truncated(str(reason))
        return choice.get("delta") or {}

    def request(
        self, messages: list[Message], images: Sequence[Frame], tools: Sequence[ToolSpec], max_tokens: int
    ) -> dict:
        p = self.payload(messages, images, max_tokens)
        if tools:
            p["tools"] = function_tools(tools)
            p["tool_choice"] = "auto"
        return p

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self.base_url:
            raise ProviderError(f"no base URL for {self.vendor}")
        self.timing = StreamTiming()
        self.finished = False  # choice 0 sent a finish reason (choice_delta)
        calls: dict[int, dict[str, str]] = {}  # index -> {"name", "arguments"}
        async for ev in sse_json(
            f"{self.base_url}/chat/completions",
            headers=self.headers(),
            payload=self.request(messages, images, tools, max_tokens),
            timing=self.timing,
            base_url=self.base_url,
        ):
            if "error" in ev:
                err = ev["error"]
                msg = err.get("message", "") if isinstance(err, dict) else str(err)
                raise ProviderError(f"{self.vendor} error: {redact(msg)[:200]}")
            for choice in ev.get("choices") or []:
                delta = self.choice_delta(choice)
                text = delta.get("content")
                if text:
                    self.timing.mark_token()
                    yield text
                for tc in delta.get("tool_calls") or []:
                    slot = calls.setdefault(int(tc.get("index", len(calls))), {"name": "", "arguments": ""})
                    fn = tc.get("function") or {}
                    slot["name"] += fn.get("name") or ""
                    slot["arguments"] += fn.get("arguments") or ""
            usage = ev.get("usage")
            if usage:
                self.timing.input_tokens = usage.get("prompt_tokens")
                self.timing.output_tokens = usage.get("completion_tokens")
        if not self.finished and not self.timing.truncated:
            # The stream ended without saying the reply was done.
            self.timing.mark_truncated("no_finish_reason")
        if calls:
            lines = [] if self.timing.truncated else complete_calls(calls, tools)
            if lines is None:
                # A call whose arguments do not parse was cut off: read loosely,
                # `click {"x": 40, "y": 5` would still become a command.
                self.timing.mark_truncated("incomplete_tool_call")
                lines = []
            # Calls are sent only after the whole reply is in: the brain acts on
            # each line at once, and a cut-off reply would otherwise run calls
            # the model never finished. Each call's leading newline would also
            # complete any unfinished text before it, so none follow a cut-off.
            for line in lines:
                self.timing.mark_token()
                yield "\n" + line + "\n"
        self.timing.mark_done()


def is_ollama(vendor: str, base_url: str) -> bool:
    """The `ollama:` spec, or any compatible spec at Ollama's port on this Mac."""
    if vendor == "ollama":
        return True
    try:
        parts = urlsplit(base_url)
        return parts.port == OLLAMA_PORT and _is_loopback(parts.hostname)
    except ValueError:
        return False


def create(model: str, config: Config, vendor: str = "openai-compatible") -> OpenAICompatibleProvider:
    key_vendor = vendor if vendor in config.key_envs else "openai-compatible"
    base_url = config.base_url(vendor)
    think_off = is_ollama(vendor, base_url) and not config.ollama_think(model)
    return OpenAICompatibleProvider(
        model,
        config.api_key(key_vendor),
        base_url,
        vendor=vendor,
        think_off=think_off,
        reasoning_effort=config.reasoning_effort,
    )
