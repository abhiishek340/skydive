"""Stream text commands from the OpenAI Responses SSE endpoint.

Native tool calls (P-07): when the brain passes tools, they go out as
Responses function tools (`{"type": "function", "name", "description",
"parameters", "strict": false}`), and each streamed `function_call` output item
comes back as one command line after the whole reply is in, exactly as the
OpenAI-compatible adapter does (openai_compatible.py): same line writer, same
cut-off rules, so a call goes through the same parser and safety gate as text."""

from __future__ import annotations

import base64
import os
from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING, Any

from skydive.models.providers._http import sse_json
from skydive.models.providers.base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from skydive.models.providers.openai_compatible import complete_calls, function_tools

if TYPE_CHECKING:
    from skydive.system.config import Config


def image_part(frame: Frame) -> dict[str, str]:
    data = base64.b64encode(frame.jpeg).decode("ascii")
    return {"type": "input_image", "image_url": "data:image/jpeg;base64," + data}


def inputs(messages: Sequence[Message], images: Sequence[Frame]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = [{"role": m.role, "content": m.content} for m in messages]
    if images:
        if not items or items[-1]["role"] != "user":
            items.append({"role": "user", "content": ""})
        text = items[-1]["content"]
        parts = [{"type": "input_text", "text": text}] if text else []
        items[-1]["content"] = parts + [image_part(f) for f in images]
    return items


def response_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """ToolSpecs as Responses function tools: the Chat Completions shape
    (x- hints stripped) with the function fields flattened onto the tool.
    `strict` is off, as Chat Completions has it by default; left out, the
    Responses API would try to rewrite the schema into strict mode."""
    return [{"type": "function", **t["function"], "strict": False} for t in function_tools(tools)]


def _call_slot(calls: dict[int, dict[str, str]], event: dict[str, Any]) -> dict[str, str] | None:
    index = event.get("output_index")
    return calls.get(index) if isinstance(index, int) else None


def note_call(calls: dict[int, dict[str, str]], kind: str, event: dict[str, Any]) -> None:
    """Buffer a streamed function call by its output index: the added item
    starts it, argument deltas extend it, and the done events carry the
    whole arguments string, which replaces the buffered one."""
    if kind in ("response.output_item.added", "response.output_item.done"):
        item = event.get("item")
        index = event.get("output_index")
        if not isinstance(item, dict) or item.get("type") != "function_call" or not isinstance(index, int):
            return
        slot = calls.setdefault(index, {"name": "", "arguments": ""})
        slot["name"] = str(item.get("name") or slot["name"])
        if kind == "response.output_item.done" or item.get("arguments"):
            slot["arguments"] = str(item.get("arguments") or slot["arguments"])
    elif kind == "response.function_call_arguments.delta":
        part = _call_slot(calls, event)
        if part is not None:
            part["arguments"] += str(event.get("delta") or "")
    elif kind == "response.function_call_arguments.done":
        whole = _call_slot(calls, event)
        if whole is not None and isinstance(event.get("arguments"), str):
            whole["arguments"] = event["arguments"]


class OpenAIResponses:
    supports_images = True
    supports_audio_in = False
    native_tools = True  # streamed function calls come back as command lines

    def __init__(
        self, model: str = "gpt-6-luna", *, api_key: str | None = None, base_url: str = "https://api.openai.com/v1"
    ) -> None:
        self.model = model
        self.name = f"openai:{model}"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        body: dict[str, Any] = {
            "model": self.model,
            "input": inputs(messages, images),
            "stream": True,
            "store": False,
            "max_output_tokens": max_tokens,
        }
        if tools:
            body["tools"] = response_tools(tools)
            body["tool_choice"] = "auto"
        key = self.api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ProviderError("no OpenAI API key (set OPENAI_API_KEY)")
        # The pooled client and SSE reader every other adapter uses (_http.py, T6.3):
        # TLS sessions are reused, HTTP errors carry a scrubbed message.
        calls: dict[int, dict[str, str]] = {}  # output index -> {"name", "arguments"}
        async for event in sse_json(
            f"{self.base_url}/responses",
            headers={"Authorization": f"Bearer {key}"},
            payload=body,
            timing=self.timing,
            base_url=self.base_url,
        ):
            kind = event.get("type")
            if kind == "response.output_text.delta":
                self.timing.mark_token()
                yield event["delta"]
            elif kind in ("response.completed", "response.incomplete"):
                response_body = event.get("response") or {}
                if kind == "response.incomplete":
                    # A token cap, not a failure: the complete lines
                    # already ran and the task goes on next turn.
                    details = response_body.get("incomplete_details") or {}
                    self.timing.mark_truncated(str(details.get("reason") or "incomplete"))
                lines = self.call_lines(calls, tools)
                self.timing.mark_done()
                usage = response_body.get("usage") or {}
                self.timing.input_tokens = usage.get("input_tokens")
                self.timing.output_tokens = usage.get("output_tokens")
                for line in lines:
                    yield "\n" + line + "\n"
                return
            elif kind in ("error", "response.failed", "response.refusal.done"):
                raise ProviderError(f"OpenAI Responses: {kind}")
            elif isinstance(kind, str):
                note_call(calls, kind, event)
        raise ProviderError("Responses stream ended prematurely")

    def call_lines(self, calls: dict[int, dict[str, str]], tools: Sequence[ToolSpec]) -> list[str]:
        """Command lines for the buffered calls, sent only once the whole
        reply is in. None follow a cut-off reply (each call's leading newline
        would complete the unfinished text before it), and a call whose
        arguments do not parse cuts the whole batch, as in openai_compatible."""
        if not calls:
            return []
        lines = [] if self.timing.truncated else complete_calls(calls, tools)
        if lines is None:
            self.timing.mark_truncated("incomplete_tool_call")
            return []
        if lines:
            self.timing.mark_token()
        return lines


def create(model: str, config: Config) -> OpenAIResponses:
    return OpenAIResponses(
        model,
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
    )
