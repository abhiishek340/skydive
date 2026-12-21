import asyncio
import json
from contextlib import aclosing

import httpx

from skydive.models.providers import _http
from skydive.models.providers.base import Message
from skydive.models.providers.openai_compatible import OpenAICompatibleProvider


def collect(monkeypatch, body: str) -> list[str]:
    async def stream():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            provider = OpenAICompatibleProvider("test", None, "https://example.invalid")
            return [s async for s in provider.stream([Message("user", "hello")])]

    return asyncio.run(stream())


def test_literal_and_escaped_unicode_separators_preserve_the_same_delta(monkeypatch):
    # Separators str.splitlines (and so HTTPX's aiter_lines) breaks on, sent
    # literally and escaped: only CR and LF end an SSE line.
    text = "A\x0bB\x85C\u2028D\u2029E"
    event = {"choices": [{"delta": {"content": text}}]}
    body = f"data: {json.dumps(event, ensure_ascii=False)}\n\ndata: {json.dumps(event)}\n\n"
    assert collect(monkeypatch, body) == [text, text]


def test_split_utf8_and_crlf_deliver_lines_without_read_ahead():
    seen = []

    async def chunks():
        yield b"data: caf\xc3"
        yield b"\xa9\r"
        assert seen == ["caf\u00e9"]
        yield b"\ndata: 2\rdata: 3\n"
        assert seen == ["caf\u00e9", "2", "3"]
        yield b"data: [DONE]\r"
        raise AssertionError("read past [DONE]")

    async def stream():
        async with aclosing(httpx.Response(200, content=chunks())) as response:
            async for data in _http._sse_data(response):
                seen.append(data)

    asyncio.run(stream())
    assert seen == ["caf\u00e9", "2", "3", None]


def test_multiline_event_keeps_nested_data_and_ignores_comments(monkeypatch):
    body = (
        "event: message\r\n"
        'data: {"choices": [\r\n'
        ": keepalive\r\n"
        'data: {"delta": {"content": "hello"}}\r\n'
        "data:]}\r\n\r\n"
        "data: [DONE]\r\n\r\n"
        'data: {"choices": [{"delta": {"content": "ignored"}}]}\r\n\r\n'
    )
    assert collect(monkeypatch, body) == ["hello"]


def test_blank_line_discards_incomplete_event_and_eof_keeps_last_event(monkeypatch):
    body = 'data: {"choices":\n\ndata: {"choices":\ndata: [{"delta": {"content": "last"}}]}'
    assert collect(monkeypatch, body) == ["last"]


def test_single_line_events_without_blank_separators(monkeypatch):
    body = (
        'data: {"choices": [{"delta": {"content": "one"}}]}\n'
        'data: {"choices": [{"delta": {"content": "two"}}]}\n'
        "data: [DONE]\n"
    )
    assert collect(monkeypatch, body) == ["one", "two"]


def test_bad_line_does_not_hide_next_complete_object(monkeypatch):
    body = 'data: not-json\ndata: {"choices": [{"delta": {"content": "ok"}}]}\n\n'
    assert collect(monkeypatch, body) == ["ok"]
