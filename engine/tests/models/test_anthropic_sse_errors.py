"""An Anthropic SSE `error` event carries the HTTP status of its error type.

The adapter raised ProviderError with no status for an `error` event, so
router.retryable() never fell back when Anthropic was overloaded or rate
limited mid-stream (the reply had already started with HTTP 200). The type
now maps to its status: overloaded_error 529, rate_limit_error 429,
api_error 500.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from skydive.models.providers import _http, get_provider
from skydive.models.providers.base import Message, ProviderError, StreamTiming
from skydive.models.providers.router import FallbackProvider, retryable
from skydive.system.config import Config


def error_stream(etype):
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
        {"type": "error", "error": {"type": etype, "message": "secret-detail"}},
    ]
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, content=text.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture
def anthropic(monkeypatch):
    def make(etype):
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: error_stream(etype)))
        monkeypatch.setattr(_http, "client", lambda base_url="": client)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-test-key")
        return get_provider("anthropic:test", Config())

    return make


def run(p):
    async def go():
        return "".join([c async for c in p.stream([Message("user", "x")])])

    return asyncio.run(go())


@pytest.mark.parametrize(
    ("etype", "status"), [("overloaded_error", 529), ("rate_limit_error", 429), ("api_error", 500)]
)
def test_retryable_sse_errors_carry_their_status(anthropic, etype, status):
    with pytest.raises(ProviderError) as err:
        run(anthropic(etype))
    assert err.value.status == status and retryable(err.value)
    assert etype in str(err.value)


@pytest.mark.parametrize("etype", ["invalid_request_error", "authentication_error", "permission_error", "weird"])
def test_other_sse_errors_are_not_retried(anthropic, etype):
    with pytest.raises(ProviderError) as err:
        run(anthropic(etype))
    assert err.value.status is None and not retryable(err.value)


class _Backup:
    name = "openrouter:backup"
    supports_images, supports_audio_in, coordinate_space = True, False, "pixels"

    def __init__(self):
        self.timing = StreamTiming()

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        yield "click 1 2"


def test_an_overloaded_anthropic_stream_falls_back(anthropic, capsys):
    chain = FallbackProvider([anthropic("overloaded_error"), _Backup()])
    assert run(chain) == "click 1 2"
    assert chain.fallbacks == [("anthropic:test", "HTTP 529")]
