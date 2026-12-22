"""Anthropic Messages API (streaming SSE) over httpx.

Native tool calls (P-07): when the brain passes tools, they go out as
Anthropic client tools (`name`, `description`, `input_schema`; the `x-` hints
stay on this side, as in openai_compatible.function_tools). Each streamed
`tool_use` block (`content_block_start`, then `input_json_delta` fragments)
comes back as one command line after the whole reply is in, the same way the
OpenAI-compatible adapter returns its calls: through the same parser and
safety gate as text. Calls run only when the stop reason is `tool_use`, as the
streaming docs say; a cut-off reply sends none."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING, Any

from skydive.models.providers._http import sse_json
from skydive.models.providers.base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from skydive.models.providers.openai_compatible import complete_calls, function_tools

if TYPE_CHECKING:
    from skydive.system.config import Config

API_VERSION = "2023-06-01"
# Stop reasons that end a reply before the model finished it.
CUTOFF_REASONS = ("max_tokens", "model_context_window_exceeded")
# An SSE `error` event's type -> the HTTP status Anthropic gives that error.
SSE_ERROR_STATUS = {"overloaded_error": 529, "rate_limit_error": 429, "api_error": 500}
# The stop reason under which the reply's tool_use blocks are to be run.
TOOL_USE = "tool_use"


def anthropic_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """ToolSpecs as Anthropic client tools, with the same `x-`-free schema the
    OpenAI-compatible adapter sends."""
    return [
        {
            "name": f["function"]["name"],
            "description": f["function"]["description"],
            "input_schema": f["function"]["parameters"],
        }
        for f in function_tools(tools)
    ]


def build_payload(model: str, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    convo: list[dict] = []
    for m in messages:
        if m.role == "system":
            continue
        convo.append({"role": m.role, "content": [{"type": "text", "text": m.content}]})
    if images:
        if not convo or convo[-1]["role"] != "user":
            convo.append({"role": "user", "content": []})
        blocks = [
            {"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}} for f in images
        ]
        # Images before the text of the last user turn, as Anthropic recommends.
        convo[-1]["content"] = blocks + convo[-1]["content"]
    payload = {"model": model, "max_tokens": max_tokens, "messages": convo, "stream": True}
    if system:
        payload["system"] = system
    return payload


class AnthropicProvider:
    supports_images = True
    supports_audio_in = False
    native_tools = True  # streamed tool_use blocks come back as command lines

    def __init__(self, model: str, api_key: str | None, base_url: str):
        self.model = model
        self.name = f"anthropic:{model}"
        self._key = api_key
        self.base_url = base_url
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self._key:
            raise ProviderError("no Anthropic API key (set ANTHROPIC_API_KEY)")
        self.timing = StreamTiming()
        headers = {"x-api-key": self._key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        payload = build_payload(self.model, messages, images, max_tokens)
        if tools:
            payload["tools"] = anthropic_tools(tools)  # tool_choice left at its default, auto
        calls: dict[int, dict[str, str]] = {}  # block index -> {"name", "arguments"}
        starts: dict[int, Any] = {}  # block index -> the input its content_block_start carried
        reason: str | None = None
        async for ev in sse_json(
            f"{self.base_url}/messages", headers=headers, payload=payload, timing=self.timing, base_url=self.base_url
        ):
            kind = ev.get("type")
            if kind == "content_block_delta":
                delta = ev.get("delta")
                if not isinstance(delta, dict):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if delta.get("type") == "input_json_delta":
                    part = delta.get("partial_json")
                    if not isinstance(part, str):
                        raise ProviderError("Anthropic sent an invalid content block delta")
                    index = ev.get("index")
                    slot = calls.get(index) if isinstance(index, int) else None
                    if slot is not None:  # only tool_use blocks are collected
                        slot["arguments"] += part
                    continue
                if delta.get("type") != "text_delta":
                    continue
                text = delta.get("text")
                if not isinstance(text, str):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if text:
                    self.timing.mark_token()
                    yield text
            elif kind == "content_block_start":
                block = ev.get("content_block")
                index = ev.get("index")
                if isinstance(block, dict) and block.get("type") == "tool_use" and isinstance(index, int):
                    name = block.get("name")
                    calls[index] = {"name": name if isinstance(name, str) else "", "arguments": ""}
                    starts[index] = block.get("input")
            elif kind == "message_start":
                usage = ev.get("message", {}).get("usage", {})
                self.timing.input_tokens = usage.get("input_tokens")
            elif kind == "message_delta":
                self.timing.output_tokens = ev.get("usage", {}).get("output_tokens")
                # A cut-off reply still ends with message_stop: only the stop
                # reason says the last line may be unfinished.
                delta = ev.get("delta")
                reason = delta.get("stop_reason") if isinstance(delta, dict) else None
                if reason in CUTOFF_REASONS:
                    self.timing.mark_truncated(reason)
            elif kind == "error":
                err = ev.get("error")
                etype = err.get("type") if isinstance(err, dict) else None
                etype = etype if isinstance(etype, str) and etype else "unknown"
                # The status the same error has as an HTTP reply, so the
                # router falls back on an overload or rate limit mid-stream.
                raise ProviderError(f"Anthropic error: {etype}", status=SSE_ERROR_STATUS.get(etype))
            elif kind == "message_stop":
                for line in self._call_lines(calls, starts, reason, tools):
                    self.timing.mark_token()
                    yield "\n" + line + "\n"
                self.timing.mark_done()
                return
        raise ProviderError("Anthropic stream ended before message_stop")

    def _call_lines(
        self,
        calls: dict[int, dict[str, str]],
        starts: dict[int, Any],
        reason: str | None,
        tools: Sequence[ToolSpec],
    ) -> list[str]:
        """Command lines for the reply's tool_use blocks, in block order. No
        lines after a cut-off; none, and the reply marked cut off, when a call's
        input is not a whole JSON object or the reply did not stop for tool use."""
        if not calls or self.timing.truncated:
            return []
        for index, call in calls.items():
            # A block whose input came whole in content_block_start, with no deltas.
            start = starts.get(index)
            if not call["arguments"].strip() and isinstance(start, dict) and start:
                call["arguments"] = json.dumps(start)
        lines = complete_calls(calls, tools) if reason == TOOL_USE else None
        if lines is None:
            # Read loosely, `click {"x": 40, "y": 5` would still become a command;
            # and calls are run only when the model stopped to have them run.
            self.timing.mark_truncated("incomplete_tool_call")
            return []
        return lines


def create(model: str, config: Config) -> AnthropicProvider:
    return AnthropicProvider(model, config.api_key("anthropic"), config.base_url("anthropic"))
