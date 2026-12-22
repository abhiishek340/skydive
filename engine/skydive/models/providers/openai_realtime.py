"""One explicit turn per WebSocket. Audio chunks are raw mono PCM16LE at 24 kHz."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import ssl
from collections.abc import AsyncIterable, AsyncIterator, Sequence
from dataclasses import asdict
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import certifi
from websockets.asyncio.client import connect

from skydive.models.providers.base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from skydive.models.providers.openai_responses import image_part
from skydive.system.config import ws_proxy

if TYPE_CHECKING:
    from skydive.system.config import Config


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class OpenAIRealtime:
    supports_images = True
    supports_audio_in = True

    def __init__(
        self,
        model: str = "gpt-realtime-2.1",
        *,
        api_key: str | None = None,
        base_url: str = "https://api.openai.com/v1",
    ) -> None:
        self.model = model
        self.name = f"openai-realtime:{model}"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
        audio: AsyncIterable[bytes] | None = None,
    ) -> AsyncIterator[str]:
        """Supply a finite async iterable of PCM chunks via audio to stream an utterance."""
        self.timing = StreamTiming()
        key = self.api_key or os.environ["OPENAI_API_KEY"]
        url = self.base_url.replace("https://", "wss://", 1) + "/realtime?" + urlencode({"model": self.model})
        async with connect(
            url,
            ssl=ssl.create_default_context(cafile=certifi.where()),
            additional_headers={"Authorization": f"Bearer {key}"},
            proxy=ws_proxy(url),
        ) as ws:
            self.timing.mark_headers()

            async def send(kind: str, **fields: Any) -> None:
                await ws.send(json.dumps({"type": kind, **fields}))

            session = {
                "type": "realtime",
                "output_modalities": ["text"],
                "max_output_tokens": max_tokens,
                "audio": {
                    "input": {
                        "turn_detection": None,
                        "format": {"type": "audio/pcm", "rate": 24000},
                    }
                },
            }
            if tools:
                session["tools"] = [{"type": "function", **asdict(t)} for t in tools]
            instructions = [m.content for m in messages if m.role in ("system", "developer")]
            if instructions:
                session["instructions"] = "\n".join(instructions)
            await send("session.update", session=session)
            for message in messages:
                if message.role in ("system", "developer"):
                    continue
                kind = "output_text" if message.role == "assistant" else "input_text"
                await send(
                    "conversation.item.create",
                    item={
                        "type": "message",
                        "role": message.role,
                        "content": [{"type": kind, "text": message.content}],
                    },
                )
            for frame in images:
                await send(
                    "conversation.item.create",
                    item={
                        "type": "message",
                        "role": "user",
                        "content": [image_part(frame)],
                    },
                )
            size = 0
            if audio is not None:
                async for chunk in audio:
                    if chunk:
                        size += len(chunk)
                        await send(
                            "input_audio_buffer.append",
                            audio=base64.b64encode(chunk).decode("ascii"),
                        )
            if size:
                await send("input_audio_buffer.commit")
            await send("response.create")
            while True:
                event = json.loads(await asyncio.wait_for(ws.recv(), timeout=60))
                if event["type"] == "response.output_text.delta":
                    self.timing.mark_token()
                    yield event["delta"]
                elif event["type"] == "error":
                    raise ProviderError(f"Realtime error: {event['error'].get('code')}")
                elif event["type"] == "response.done":
                    self.timing.mark_done()
                    # Tokens for the cost meter, as live/openai.py reads them;
                    # recorded before the status, so a failed turn is metered too.
                    usage = event["response"].get("usage")
                    if isinstance(usage, dict):
                        self.timing.input_tokens = _count(usage.get("input_tokens"))
                        self.timing.output_tokens = _count(usage.get("output_tokens"))
                    status = event["response"]["status"]
                    if status == "incomplete":
                        # Cut off (a token cap): the brain drops the unfinished line.
                        details = event["response"].get("status_details") or {}
                        self.timing.mark_truncated(str(details.get("reason") or "incomplete"))
                    elif status != "completed":
                        raise ProviderError(f"Realtime response: {status}")
                    return


def create(model: str, config: Config) -> OpenAIRealtime:
    return OpenAIRealtime(
        model,
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
    )
