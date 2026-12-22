"""T6.2: one conformance test for every planner adapter in VENDORS.

Every adapter: the Provider shape (name, image and audio flags, an async
`stream(messages, *, images, tools, max_tokens)`) and valid capabilities.

Every HTTP adapter, through the shared client with a mocked transport and its
vendor's wire format:
- streams the reply's text;
- marks headers, first token and done, and records token usage;
- reports a reply the vendor cut off (StreamTiming.truncated) and ends normally;
- turns an HTTP error into a ProviderError that names the status and never the key.

The websocket adapters (Realtime, Gemini Live) and the Codex CLI adapter have
no HTTP stream to mock here; their transports keep their own tests
(test_openai_adapters.py, test_gemini_live*.py, test_chatgpt_provider.py).
"""

from __future__ import annotations

import asyncio
import inspect
import json

import httpx
import pytest

from skydive.models.providers import VENDORS, _http, get_provider
from skydive.models.providers.base import Frame, Message, ProviderError
from skydive.models.providers.capabilities import capabilities_of
from skydive.system.config import Config

KEY = "fake-conformance-key-0123456789"
TEXT = "click 40 5"
MSGS = [Message("system", "sys"), Message("user", "do it")]
FRAME = Frame(b"jpg", 1440, 900, 0.0)
NO_MODEL = ("fake", "chatgpt", "codex")

ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "vercel": "AI_GATEWAY_API_KEY",
    "openai-compatible": "OPENAI_COMPATIBLE_API_KEY",
}


def chat(cut):
    return [
        {"choices": [{"index": 0, "delta": {"content": TEXT}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "length" if cut else "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 8}},
    ]


def responses(cut):
    end = {"usage": {"input_tokens": 9, "output_tokens": 8}}
    if cut:
        return [
            {"type": "response.output_text.delta", "delta": TEXT},
            {"type": "response.incomplete", "response": {**end, "incomplete_details": {"reason": "max_output_tokens"}}},
        ]
    return [{"type": "response.output_text.delta", "delta": TEXT}, {"type": "response.completed", "response": end}]


def anthropic(cut):
    return [
        {"type": "message_start", "message": {"usage": {"input_tokens": 9}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": TEXT}},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "max_tokens" if cut else "end_turn"},
            "usage": {"output_tokens": 8},
        },
        {"type": "message_stop"},
    ]


def gemini(cut):
    return [
        {"candidates": [{"content": {"parts": [{"text": TEXT}]}, "finishReason": "MAX_TOKENS" if cut else "STOP"}]},
        {"usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 8}},
    ]


# vendor -> (wire format, key vendor, what its stream yields for TEXT: whole reply, cut-off reply)
HTTP = {
    "openai": (responses, "openai", TEXT, TEXT),
    "openai-responses": (responses, "openai", TEXT, TEXT),
    "anthropic": (anthropic, "anthropic", TEXT, TEXT),
    "claude": (anthropic, "anthropic", TEXT, TEXT),
    "gemini": (gemini, "gemini", TEXT, TEXT),
    "google": (gemini, "gemini", TEXT, TEXT),
    # Computer Use turns plain text into a `say` line, and drops a cut-off sentence.
    "gemini-computer-use": (gemini, "gemini", f'say "{TEXT}"\n', ""),
    "openrouter": (chat, "openrouter", TEXT, TEXT),
    "deepseek": (chat, "deepseek", TEXT, TEXT),
    "vercel": (chat, "vercel", TEXT, TEXT),
    "openai-compatible": (chat, "openai-compatible", TEXT, TEXT),
    "ollama": (chat, None, TEXT, TEXT),
    "lmstudio": (chat, None, TEXT, TEXT),
    "vllm": (chat, None, TEXT, TEXT),
}
NOT_HTTP = {"openai-realtime", "realtime", "gemini-live", "chatgpt", "codex", "fake"}


def test_every_vendor_is_covered():
    assert set(VENDORS) == set(HTTP) | NOT_HTTP


def build(vendor, monkeypatch):
    for env in ENV.values():
        monkeypatch.setenv(env, KEY)
    return get_provider(vendor if vendor in NO_MODEL else f"{vendor}:test-model", Config())


@pytest.mark.parametrize("vendor", sorted(VENDORS))
def test_every_adapter_has_the_provider_shape(vendor, monkeypatch):
    p = build(vendor, monkeypatch)
    assert isinstance(p.name, str) and p.name
    assert isinstance(p.supports_images, bool) and isinstance(p.supports_audio_in, bool)
    assert inspect.isasyncgenfunction(type(p).stream)
    params = inspect.signature(type(p).stream).parameters
    for kw in ("images", "tools", "max_tokens"):
        assert kw in params and params[kw].kind is inspect.Parameter.KEYWORD_ONLY, (vendor, kw)
    assert capabilities_of(p).coordinate_space in ("pixels", "norm1000")


def serve(monkeypatch, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)


def sse(events):
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=text.encode(), headers={"content-type": "text/event-stream"})


def collect(p):
    async def go():
        return "".join([c async for c in p.stream(MSGS, images=[FRAME], max_tokens=64)])

    return asyncio.run(go())


@pytest.mark.parametrize("vendor", sorted(HTTP))
def test_it_streams_text_and_marks_its_clocks(vendor, monkeypatch):
    wire, _, expected, _ = HTTP[vendor]
    serve(monkeypatch, lambda _request: sse(wire(cut=False)))
    p = build(vendor, monkeypatch)
    assert collect(p) == expected
    t = p.timing
    assert t.headers_at is not None and t.first_token_at is not None and t.done_at is not None
    assert t.output_tokens == 8 and not t.truncated


@pytest.mark.parametrize("vendor", sorted(HTTP))
def test_a_cut_off_reply_is_reported_not_raised(vendor, monkeypatch):
    wire, _, _, expected = HTTP[vendor]
    serve(monkeypatch, lambda _request: sse(wire(cut=True)))
    p = build(vendor, monkeypatch)
    assert collect(p) == expected
    assert p.timing.truncated and p.timing.stop_reason


@pytest.mark.parametrize("vendor", sorted(HTTP))
def test_an_http_error_is_a_provider_error_without_the_key(vendor, monkeypatch):
    serve(monkeypatch, lambda _request: httpx.Response(503, json={"error": {"message": f"down; your key {KEY}"}}))
    p = build(vendor, monkeypatch)
    with pytest.raises(ProviderError) as err:
        collect(p)
    assert "503" in str(err.value) and KEY not in str(err.value)


@pytest.mark.parametrize("vendor", sorted(v for v, (_, key, _, _) in HTTP.items() if key))
def test_the_key_travels_in_a_header_never_the_url(vendor, monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        return sse(HTTP[vendor][0](cut=False))

    serve(monkeypatch, handler)
    collect(build(vendor, monkeypatch))
    request = seen[0]
    assert KEY not in str(request.url)
    assert any(KEY in value for value in request.headers.values())
