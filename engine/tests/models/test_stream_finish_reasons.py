"""A stream with no finish reason, or a non-normal one, is a cut-off.

Chat Completions and Gemini marked only `length` / MAX_TOKENS as cut-offs. A
stream that just stopped (a dropped connection after [DONE]-less SSE, a proxy
that closed early) or one ended by a content filter (content_filter, SAFETY,
RECITATION, ...) was read as finished, so the planner ran its unfinished last
line. Now both are marked truncated and the planner drops that line.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from skydive.agent.tools import COMMAND_TOOLS
from skydive.models.providers import _http, get_provider
from skydive.models.providers.base import Message, ToolSpec
from skydive.system.config import Config

MSGS = [Message("system", "sys"), Message("user", "do it")]
CLICK = ToolSpec("click", "Click", {"type": "object", "properties": {"x": {}, "y": {}}})


def body(events, done=True):
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + ("data: [DONE]\n\n" if done else "")
    return httpx.Response(200, content=text.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture
def serve(monkeypatch):
    def install(events, done=True):
        c = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: body(events, done)))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)

    return install


def collect(provider, tools=()):
    async def go():
        return [c async for c in provider.stream(MSGS, tools=tools, max_tokens=8)]

    return "".join(asyncio.run(go()))


def openrouter(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-test-key")
    return get_provider("openrouter:test", Config())


def gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-test-key")
    return get_provider("gemini:gemini-3.5-pro", Config())


# ---------------------------------------------------------- Chat Completions
@pytest.mark.parametrize("done", [True, False])
def test_chat_completions_without_a_finish_reason_is_a_cut_off(serve, monkeypatch, done):
    serve([{"choices": [{"index": 0, "delta": {"content": "click 40 5"}}]}], done=done)
    p = openrouter(monkeypatch)
    assert collect(p) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == "no_finish_reason"
    assert p.timing.done_at is not None


@pytest.mark.parametrize("reason", ["content_filter", "error", "insufficient_system_resource"])
def test_chat_completions_non_normal_finish_is_a_cut_off(serve, monkeypatch, reason):
    serve([{"choices": [{"index": 0, "delta": {"content": "click 40"}, "finish_reason": reason}]}])
    p = openrouter(monkeypatch)
    assert collect(p) == "click 40"
    assert p.timing.truncated and p.timing.stop_reason == reason


@pytest.mark.parametrize("reason", ["stop", "tool_calls"])
def test_chat_completions_normal_finish_is_not_a_cut_off(serve, monkeypatch, reason):
    serve([{"choices": [{"index": 0, "delta": {"content": "done"}, "finish_reason": reason}]}])
    p = openrouter(monkeypatch)
    collect(p)
    assert not p.timing.truncated and p.timing.stop_reason is None


def test_chat_completions_length_is_still_a_cut_off(serve, monkeypatch):
    serve([{"choices": [{"index": 0, "delta": {"content": "click"}, "finish_reason": "length"}]}])
    p = openrouter(monkeypatch)
    collect(p)
    assert p.timing.truncated and p.timing.stop_reason == "length"


def test_chat_completions_a_finish_on_another_choice_does_not_count(serve, monkeypatch):
    serve(
        [
            {"choices": [{"index": 0, "delta": {"content": "click 40 5"}}]},
            {"choices": [{"index": 1, "delta": {}, "finish_reason": "stop"}]},
        ]
    )
    p = openrouter(monkeypatch)
    collect(p)
    assert p.timing.truncated and p.timing.stop_reason == "no_finish_reason"


def test_chat_completions_tool_calls_without_a_finish_reason_are_not_sent(serve, monkeypatch):
    call = {"index": 0, "function": {"name": "click", "arguments": '{"x": 1, "y": 2}'}}
    serve([{"choices": [{"index": 0, "delta": {"tool_calls": [call]}}]}])
    p = openrouter(monkeypatch)
    assert collect(p, tools=[CLICK]) == ""
    assert p.timing.truncated and p.timing.stop_reason == "no_finish_reason"


def test_a_provider_reused_for_a_second_turn_starts_unfinished(serve, monkeypatch):
    p = openrouter(monkeypatch)
    serve([{"choices": [{"index": 0, "delta": {"content": "done"}, "finish_reason": "stop"}]}])
    collect(p)
    serve([{"choices": [{"index": 0, "delta": {"content": "click 40"}}]}])
    collect(p)
    assert p.timing.truncated and p.timing.stop_reason == "no_finish_reason"


# -------------------------------------------------------------------- Gemini
@pytest.mark.parametrize("done", [True, False])
def test_gemini_without_a_finish_reason_is_a_cut_off(serve, monkeypatch, done):
    serve([{"candidates": [{"content": {"parts": [{"text": "click 40 5"}]}}]}], done=done)
    p = gemini(monkeypatch)
    assert collect(p) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == "no_finish_reason"


@pytest.mark.parametrize("reason", ["SAFETY", "RECITATION", "PROHIBITED_CONTENT", "OTHER", "BLOCKLIST"])
def test_gemini_non_normal_finish_is_a_cut_off(serve, monkeypatch, reason):
    serve([{"candidates": [{"content": {"parts": [{"text": "click 40"}]}, "finishReason": reason}]}])
    p = gemini(monkeypatch)
    assert collect(p) == "click 40"
    assert p.timing.truncated and p.timing.stop_reason == reason


def test_gemini_stop_and_max_tokens_as_before(serve, monkeypatch):
    serve([{"candidates": [{"content": {"parts": [{"text": "done"}]}, "finishReason": "STOP"}]}])
    p = gemini(monkeypatch)
    collect(p)
    assert not p.timing.truncated
    serve([{"candidates": [{"content": {"parts": [{"text": "click"}]}, "finishReason": "MAX_TOKENS"}]}])
    collect(p)
    assert p.timing.truncated and p.timing.stop_reason == "MAX_TOKENS"


def test_gemini_finish_reason_in_a_later_event_counts(serve, monkeypatch):
    serve(
        [
            {"candidates": [{"content": {"parts": [{"text": "done"}]}}]},
            {"candidates": [{"content": {"parts": []}, "finishReason": "STOP"}]},
        ]
    )
    p = gemini(monkeypatch)
    assert collect(p) == "done"
    assert not p.timing.truncated


def test_gemini_native_tool_calls_still_arrive_after_stop(serve, monkeypatch):
    parts = [{"text": "Opening it.\n"}, {"functionCall": {"name": "click", "args": {"x": 120, "y": 340}}}]
    serve([{"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}]}])
    p = gemini(monkeypatch)
    assert collect(p, tools=COMMAND_TOOLS) == "Opening it.\n\nclick 120 340\n"
    assert not p.timing.truncated


@pytest.mark.parametrize(("finish", "reason"), [({}, "no_finish_reason"), ({"finishReason": "SAFETY"}, "SAFETY")])
def test_gemini_native_tool_calls_are_not_sent_after_a_cut_off(serve, monkeypatch, finish, reason):
    parts = [{"functionCall": {"name": "click", "args": {"x": 120, "y": 340}}}]
    serve([{"candidates": [{"content": {"role": "model", "parts": parts}, **finish}]}])
    p = gemini(monkeypatch)
    assert collect(p, tools=COMMAND_TOOLS) == ""
    assert p.timing.truncated and p.timing.stop_reason == reason
