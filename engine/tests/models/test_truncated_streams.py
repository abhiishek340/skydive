"""T3.2: every provider reports a reply cut off by the vendor (`StreamTiming.truncated`)
and ends the stream normally, so the brain can drop the unfinished last line and
go on to the next turn instead of failing the task."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from skydive.models.providers import _http, get_provider
from skydive.models.providers.base import Frame, Message, ProviderError, ToolSpec
from skydive.models.providers.gemini_computer_use import GeminiComputerUseProvider
from skydive.models.providers.openai_realtime import OpenAIRealtime
from skydive.models.providers.openai_responses import OpenAIResponses
from skydive.system.config import Config

MSGS = [Message("system", "sys"), Message("user", "do it")]
FRAME = Frame(b"jpg", 1440, 900, 0.0)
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


def cfg(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return Config()


def collect(provider, images=(), tools=()):
    async def go():
        return [c async for c in provider.stream(MSGS, images=images, tools=tools, max_tokens=8)]

    return "".join(asyncio.run(go()))


# Anthropic: the cut-off reply still ends with message_stop (#722).


def anthropic_events(reason):
    return [
        {"type": "message_start", "message": {"usage": {"input_tokens": 12}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click 40 "}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "5"}},
        {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 8}},
        {"type": "message_stop"},
    ]


@pytest.mark.parametrize("reason", ["max_tokens", "model_context_window_exceeded"])
def test_anthropic_cut_off_is_reported_not_raised(serve, monkeypatch, reason):
    serve(anthropic_events(reason))
    p = get_provider("anthropic:test", cfg(monkeypatch, ANTHROPIC_API_KEY="fake-test-key"))
    assert collect(p) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == reason
    assert p.timing.output_tokens == 8 and p.timing.done_at is not None


def test_anthropic_end_turn_is_not_a_cut_off(serve, monkeypatch):
    serve(anthropic_events("end_turn"))
    p = get_provider("anthropic:test", cfg(monkeypatch, ANTHROPIC_API_KEY="fake-test-key"))
    collect(p)
    assert not p.timing.truncated and p.timing.stop_reason is None


# Chat Completions: Ollama, LM Studio, OpenRouter, DeepSeek (#470).


@pytest.mark.parametrize(
    "spec,env",
    [
        ("openrouter:test", {"OPENROUTER_API_KEY": "fake-test-key"}),
        ("deepseek:test", {"DEEPSEEK_API_KEY": "fake-test-key"}),
        ("ollama:test", {}),
    ],
)
def test_chat_completions_length_finish_in_its_own_event(serve, monkeypatch, spec, env):
    serve(
        [
            {"choices": [{"index": 0, "delta": {"content": "click 40 5"}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]},
            {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 8}},
        ]
    )
    p = get_provider(spec, cfg(monkeypatch, **env))
    assert collect(p) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == "length"
    assert p.timing.output_tokens == 8


def test_chat_completions_stop_finish_is_not_a_cut_off(serve, monkeypatch):
    serve([{"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]}])
    p = get_provider("openrouter:test", cfg(monkeypatch, OPENROUTER_API_KEY="fake-test-key"))
    assert collect(p) == "done"
    assert not p.timing.truncated


def test_a_cut_off_second_choice_neither_streams_nor_cuts_the_first(serve, monkeypatch):
    serve(
        [
            {"choices": [{"index": 0, "delta": {"content": "done"}}]},
            {"choices": [{"index": 1, "delta": {"content": "click 40 5"}}]},
            {"choices": [{"index": 1, "delta": {}, "finish_reason": "length"}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        ]
    )
    p = get_provider("openrouter:test", cfg(monkeypatch, OPENROUTER_API_KEY="fake-test-key"))
    assert collect(p) == "done"
    assert not p.timing.truncated


# Vercel AI Gateway: buffered tool calls (#364).


def vercel(monkeypatch):
    return get_provider("vercel:google/test", cfg(monkeypatch, AI_GATEWAY_API_KEY="fake-test-key"))


def test_vercel_sends_no_tool_call_after_a_cut_off(serve, monkeypatch):
    call = {"index": 0, "function": {"name": "done", "arguments": "{}"}}
    serve(
        [
            {"choices": [{"delta": {"content": "click 40 5"}}]},
            {"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": "length"}]},
        ]
    )
    p = vercel(monkeypatch)
    # A call's leading newline would also have completed the cut-off text.
    assert collect(p, tools=[CLICK]) == "click 40 5"
    assert p.timing.truncated


@pytest.mark.parametrize("args", ['{"x": 40, "y": 5', '{"x": 40, "y": 5}]', "[40, 5]"])
def test_vercel_a_call_with_unfinished_arguments_cuts_the_whole_batch(serve, monkeypatch, args):
    calls = [
        {"index": 0, "function": {"name": "click", "arguments": '{"x": 1, "y": 2}'}},
        {"index": 1, "function": {"name": "click", "arguments": args}},
    ]
    serve([{"choices": [{"delta": {"tool_calls": calls}, "finish_reason": "tool_calls"}]}])
    p = vercel(monkeypatch)
    assert collect(p, tools=[CLICK]) == ""
    assert p.timing.truncated and p.timing.stop_reason == "incomplete_tool_call"


def test_vercel_complete_calls_still_arrive_as_command_lines(serve, monkeypatch):
    calls = [
        {"index": 0, "function": {"name": "click", "arguments": '{"x": 1, "y": 2}'}},
        {"index": 1, "function": {"name": "done", "arguments": ""}},
    ]
    serve([{"choices": [{"delta": {"tool_calls": calls}, "finish_reason": "tool_calls"}]}])
    p = vercel(monkeypatch)
    assert collect(p, tools=[CLICK]) == "\nclick 1 2\n\ndone\n"
    assert not p.timing.truncated


# Gemini and Gemini Computer Use.


def test_gemini_max_tokens_finish(serve, monkeypatch):
    serve(
        [
            {"candidates": [{"content": {"parts": [{"text": "click 40 5"}]}, "finishReason": "MAX_TOKENS"}]},
            {"usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 8}},
        ]
    )
    p = get_provider("gemini:gemini-3.5-pro", cfg(monkeypatch, GEMINI_API_KEY="fake-test-key"))
    assert collect(p) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == "MAX_TOKENS"


def test_gemini_stop_finish_is_not_a_cut_off(serve, monkeypatch):
    serve([{"candidates": [{"content": {"parts": [{"text": "done"}]}, "finishReason": "STOP"}]}])
    p = get_provider("gemini:gemini-3.5-pro", cfg(monkeypatch, GEMINI_API_KEY="fake-test-key"))
    collect(p)
    assert not p.timing.truncated


def test_gemini_computer_use_drops_a_cut_off_sentence(serve):
    serve(
        [
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "I will now open the settings and"}]},
                        "finishReason": "MAX_TOKENS",
                    }
                ]
            }
        ]
    )
    p = GeminiComputerUseProvider(model="gemini-4-neon", api_key="fake-test-key")
    # Buffered text becomes a whole `say` line: the brain could not tell it was cut.
    assert collect(p, images=[FRAME]) == ""
    assert p.timing.truncated


def test_gemini_computer_use_speaks_an_uncut_sentence(serve):
    serve([{"candidates": [{"content": {"parts": [{"text": "All set."}]}, "finishReason": "STOP"}]}])
    p = GeminiComputerUseProvider(model="gemini-4-neon", api_key="fake-test-key")
    assert collect(p, images=[FRAME]) == 'say "All set."\n'
    assert not p.timing.truncated


# OpenAI Responses and Realtime: an incomplete response is not an error.


def responses_stream(events):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: body(events, done=False)))
    return patch("httpx.AsyncClient", return_value=client)


def test_responses_incomplete_is_a_cut_off_not_an_error():
    events = [
        {"type": "response.output_text.delta", "delta": "click 40 5"},
        {
            "type": "response.incomplete",
            "response": {
                "incomplete_details": {"reason": "max_output_tokens"},
                "usage": {"input_tokens": 9, "output_tokens": 8},
            },
        },
    ]
    with responses_stream(events):
        p = OpenAIResponses(api_key="fake-test-key")
        assert collect(p) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == "max_output_tokens"
    assert p.timing.output_tokens == 8 and p.timing.done_at is not None


def test_responses_failure_is_still_an_error():
    events = [{"type": "response.failed", "response": {}}]
    with responses_stream(events), pytest.raises(ProviderError, match="response.failed"):
        collect(OpenAIResponses(api_key="fake-test-key"))


# OpenAI Responses: native function calls (P-07), the same rules as Vercel above.


def fn_call(index, name, args, call_id="call_1"):
    """The documented stream for one function call: the added item, argument
    deltas, the arguments done event and the finished item."""
    item = {"type": "function_call", "id": f"fc_{index}", "call_id": call_id, "name": name}
    half = len(args) // 2
    return [
        {"type": "response.output_item.added", "output_index": index, "item": {**item, "arguments": ""}},
        {
            "type": "response.function_call_arguments.delta",
            "output_index": index,
            "item_id": item["id"],
            "delta": args[:half],
        },
        {
            "type": "response.function_call_arguments.delta",
            "output_index": index,
            "item_id": item["id"],
            "delta": args[half:],
        },
        {
            "type": "response.function_call_arguments.done",
            "output_index": index,
            "item_id": item["id"],
            "arguments": args,
        },
        {"type": "response.output_item.done", "output_index": index, "item": {**item, "arguments": args}},
    ]


COMPLETED = {"type": "response.completed", "response": {"usage": {"input_tokens": 9, "output_tokens": 8}}}


def test_responses_sends_function_tools_and_returns_calls_as_command_lines(monkeypatch):
    from skydive.agent.tools import COMMAND_TOOLS

    sent = []
    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": {"type": "reasoning", "id": "rs_0"}},
        {"type": "response.output_text.delta", "delta": 'say "on it"\n'},
        *fn_call(1, "click", '{"y": 5, "x": 40}'),
        *fn_call(2, "press_element", '{"n": 3}', "call_2"),
        COMPLETED,
    ]

    def handle(request):
        sent.append(json.loads(request.content))
        return body(events, done=False)

    c = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(_http, "client", lambda base_url="": c)
    p = OpenAIResponses(api_key="fake-test-key")
    assert collect(p, tools=COMMAND_TOOLS) == 'say "on it"\n\nclick 40 5\n\npress #3\n'
    assert not p.timing.truncated and p.timing.output_tokens == 8
    tools = {t["name"]: t for t in sent[0]["tools"]}
    assert sent[0]["tool_choice"] == "auto" and len(tools) == len(COMMAND_TOOLS)
    press = tools["press_element"]
    assert press["type"] == "function" and press["strict"] is False and "function" not in press
    assert press["parameters"] == {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    assert "x-" not in json.dumps(sent[0]["tools"])  # the line hints stay on this side


def test_responses_without_tools_sends_none(monkeypatch):
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        return body([{"type": "response.output_text.delta", "delta": "done"}, COMPLETED], done=False)

    c = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(_http, "client", lambda base_url="": c)
    assert collect(OpenAIResponses(api_key="fake-test-key")) == "done"
    assert "tools" not in sent[0] and "tool_choice" not in sent[0]


def test_responses_call_whole_in_the_done_item_still_arrives(serve):
    item = {"type": "function_call", "id": "fc_0", "call_id": "c", "name": "click", "arguments": '{"x": 1, "y": 2}'}
    serve([{"type": "response.output_item.done", "output_index": 0, "item": item}, COMPLETED], done=False)
    assert collect(OpenAIResponses(api_key="fake-test-key"), tools=[CLICK]) == "\nclick 1 2\n"


def test_responses_sends_no_call_after_a_cut_off(serve):
    cut = {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}}
    serve([{"type": "response.output_text.delta", "delta": "click 40 5"}, *fn_call(1, "done", "{}"), cut], done=False)
    p = OpenAIResponses(api_key="fake-test-key")
    assert collect(p, tools=[CLICK]) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == "max_output_tokens"


@pytest.mark.parametrize("args", ['{"x": 40, "y": 5', "[40, 5]"])
def test_responses_a_call_with_unfinished_arguments_cuts_the_whole_batch(serve, args):
    events = fn_call(0, "click", '{"x": 1, "y": 2}')
    added, delta = fn_call(1, "click", args)[:2]
    serve([*events, added, {**delta, "delta": args}, COMPLETED], done=False)
    p = OpenAIResponses(api_key="fake-test-key")
    assert collect(p, tools=[CLICK]) == ""
    assert p.timing.truncated and p.timing.stop_reason == "incomplete_tool_call"


def test_responses_declares_native_tools():
    from skydive.models.providers.capabilities import capabilities_of

    assert capabilities_of(OpenAIResponses(api_key="fake-test-key")).tools


def realtime(*events):
    ws = AsyncMock()
    ws.recv.side_effect = [json.dumps(e) for e in events]
    connect = patch("skydive.models.providers.openai_realtime.connect")
    return ws, connect


def test_realtime_incomplete_is_a_cut_off():
    ws, connect = realtime(
        {"type": "response.output_text.delta", "delta": "click 40 5"},
        {
            "type": "response.done",
            "response": {"status": "incomplete", "status_details": {"reason": "max_output_tokens"}},
        },
    )
    with connect as c:
        c.return_value.__aenter__.return_value = ws
        p = OpenAIRealtime(api_key="fake-test-key")
        assert collect(p) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == "max_output_tokens"


def test_realtime_failed_is_still_an_error():
    ws, connect = realtime({"type": "response.done", "response": {"status": "failed"}})
    with connect as c:
        c.return_value.__aenter__.return_value = ws
        with pytest.raises(ProviderError, match="failed"):
            collect(OpenAIRealtime(api_key="fake-test-key"))
