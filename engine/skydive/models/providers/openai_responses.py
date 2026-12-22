"""Stream text commands from the OpenAI Responses SSE endpoint."""

from __future__ import annotations

import base64
import os
from collections.abc import AsyncIterator, Sequence
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from skydive.models.providers._http import sse_json
from skydive.models.providers.base import Frame, Message, ProviderError, StreamTiming, ToolSpec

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


class OpenAIResponses:
    supports_images = True
    supports_audio_in = False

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
        body = {
            "model": self.model,
            "input": inputs(messages, images),
            "stream": True,
            "store": False,
            "max_output_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [{"type": "function", **asdict(t)} for t in tools]
        key = self.api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ProviderError("no OpenAI API key (set OPENAI_API_KEY)")
        # The pooled client and SSE reader every other adapter uses (_http.py, T6.3):
        # TLS sessions are reused, HTTP errors carry a scrubbed message.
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
                self.timing.mark_done()
                usage = response_body.get("usage") or {}
                self.timing.input_tokens = usage.get("input_tokens")
                self.timing.output_tokens = usage.get("output_tokens")
                return
            elif kind in ("error", "response.failed", "response.refusal.done"):
                raise ProviderError(f"OpenAI Responses: {kind}")
        raise ProviderError("Responses stream ended prematurely")


def create(model: str, config: Config) -> OpenAIResponses:
    return OpenAIResponses(
        model,
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
    )
