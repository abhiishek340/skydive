"""Provider contract shared by every model adapter.

A provider streams plain text. The brain parses complete command lines out of
that text while the model is still writing, so adapters must yield text
deltas as soon as they arrive and never buffer the whole reply.

Adapter conventions (all providers, including the OpenAI ones):

- Module exposes `create(model: str, config) -> Provider`. `config` is an
  `skydive.system.config.Config`; use `config.api_key(vendor)` and
  `config.base_url(vendor)` instead of reading env vars directly.
- Set `self.timing` (a `StreamTiming`) at the start of every `stream()` call so
  the brain can split transport time from inference time. Optional: the brain
  falls back to first-token time if it is missing.
- When the vendor reports that the reply was cut off (a token limit, or an
  incomplete response), call `self.timing.mark_truncated(reason)` and end the
  stream normally instead of raising. The brain then drops the unfinished
  last line rather than running it, and tells the model on the next turn.
- Use httpx directly. No vendor SDKs.
- Never log or raise with the API key in the message.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from skydive.system.types import Frame, Message, ToolSpec

__all__ = [
    "Frame",
    "Message",
    "ToolSpec",
    "Provider",
    "StreamTiming",
    "ProviderError",
    "failure_text",
]


class ProviderError(RuntimeError):
    """Raised for HTTP or protocol errors. The message is scrubbed of
    configured keys and token shapes (`skydive.policy.redaction`) as a backstop;
    adapters should still never put a key in it."""

    # The HTTP status when the error is one (the router falls back on 429 and 5xx).
    status: int | None = None

    def __init__(self, *args: object, status: int | None = None) -> None:
        from skydive.policy.redaction import redact

        super().__init__(*(redact(a) if isinstance(a, str) else a for a in args))
        self.status = status


def failure_text(exc: BaseException) -> str:
    """A failed model call in plain words, with the technical detail after
    it in parentheses: what the user reads when a task ends on it. A failure
    this does not recognize stays `Type: message`. Secrets are redacted by
    whoever shows it (receipt.ending_reason)."""
    import httpx  # here: the protocol module stays import-light

    detail = f"{type(exc).__name__}: {exc}".strip().removesuffix(":")
    plain = None
    if isinstance(exc, ProviderError) and exc.status is not None:
        detail = str(exc)  # "HTTP 401 from host: ..."
        if exc.status in (401, 403):
            plain = "the model service refused the API key; check it in Settings > Models"
        elif exc.status == 429:
            plain = "the model service is rate limiting requests or the account is out of credit; wait and try again"
        elif exc.status == 404:
            plain = "the model service does not know this model or address; check the model name"
        elif exc.status >= 500:
            plain = "the model service had a server error; try again shortly"
    elif isinstance(exc, ProviderError):
        return str(exc)  # the adapter's own words ("openai error: overloaded")
    elif isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        plain = "could not reach the model service; check the connection, or that the local server is running"
    elif isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        plain = "the model service stopped answering (timed out)"
    elif isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError)):
        plain = "the connection to the model service dropped in the middle of its reply"
    return f"{plain} ({detail})" if plain else detail


@dataclass
class StreamTiming:
    """Wall-clock marks (time.monotonic seconds) for one streamed request."""

    request_start: float = field(default_factory=time.monotonic)
    headers_at: float | None = None  # response headers received (transport done)
    first_token_at: float | None = None  # first non-empty text delta
    done_at: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    # The vendor said the reply was cut off before the model finished it.
    truncated: bool = False
    stop_reason: str | None = None  # the vendor's word for why, for the run log

    def mark_truncated(self, reason: str) -> None:
        self.truncated = True
        self.stop_reason = reason

    def mark_headers(self) -> None:
        if self.headers_at is None:
            self.headers_at = time.monotonic()

    def mark_token(self) -> None:
        if self.first_token_at is None:
            self.first_token_at = time.monotonic()

    def mark_done(self) -> None:
        self.done_at = time.monotonic()


@runtime_checkable
class Provider(Protocol):
    name: str  # "openai:gpt-6.1-terra"
    supports_images: bool
    supports_audio_in: bool

    def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        """Yield text deltas. Implemented as `async def ... yield`."""
        ...
