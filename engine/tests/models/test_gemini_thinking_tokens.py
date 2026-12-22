"""Gemini output tokens include thinking tokens, which are billed as output.

The adapters read only usageMetadata.candidatesTokenCount, so a thinking
model's thoughtsTokenCount never reached the cost meter and its turns were
under-priced. Output is now candidatesTokenCount + thoughtsTokenCount.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from skydive.models.providers import _http, get_provider
from skydive.models.providers.base import Frame, Message
from skydive.models.providers.gemini import output_tokens
from skydive.models.providers.gemini_computer_use import GeminiComputerUseProvider
from skydive.system.config import Config

MSGS = [Message("system", "sys"), Message("user", "do it")]
FRAME = Frame(b"jpg", 1440, 900, 0.0)


@pytest.fixture
def serve(monkeypatch):
    def install(events):
        text = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
        resp = httpx.Response(200, content=text.encode(), headers={"content-type": "text/event-stream"})
        c = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: resp))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)

    return install


def collect(provider, images=()):
    async def go():
        return [c async for c in provider.stream(MSGS, images=images, max_tokens=50)]

    return "".join(asyncio.run(go()))


USAGE = {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 300}


def reply(text, usage):
    return [{"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}], "usageMetadata": usage}]


@pytest.mark.parametrize(
    ("usage", "billed"),
    [
        ({"candidatesTokenCount": 20, "thoughtsTokenCount": 300}, 320),
        ({"candidatesTokenCount": 20}, 20),
        ({"thoughtsTokenCount": 300}, 300),
        ({"promptTokenCount": 5}, None),
        ({"candidatesTokenCount": 20, "thoughtsTokenCount": None}, 20),
        ({"candidatesTokenCount": True, "thoughtsTokenCount": "7"}, None),
        (None, None),
    ],
)
def test_output_tokens(usage, billed):
    assert output_tokens(usage) == billed


def test_gemini_bills_thinking_tokens_as_output(serve, monkeypatch):
    serve(reply("done", USAGE))
    monkeypatch.setenv("GEMINI_API_KEY", "fake-test-key")
    p = get_provider("gemini:gemini-3.5-flash", Config())
    collect(p)
    assert p.timing.input_tokens == 100 and p.timing.output_tokens == 320


def test_gemini_computer_use_bills_thinking_tokens_as_output(serve):
    serve(reply("All set.", USAGE))
    p = GeminiComputerUseProvider(model="gemini-4-neon", api_key="fake-test-key")
    collect(p, images=[FRAME])
    assert p.timing.input_tokens == 100 and p.timing.output_tokens == 320
