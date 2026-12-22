"""P-07: native tool calls on the Anthropic adapter. Tools go out as Anthropic
client tools (name, description, input_schema, no `x-` hints); each streamed
tool_use block comes back as the command line it stands for, after the whole
reply, exactly as the OpenAI-compatible adapter returns its calls."""

import asyncio
import json

import httpx
import pytest

from skydive.agent.tools import COMMAND_TOOLS
from skydive.models.providers import _http, get_provider
from skydive.models.providers.anthropic import anthropic_tools
from skydive.models.providers.base import Message, ProviderError
from skydive.models.providers.capabilities import capabilities_of
from skydive.system.config import Config

MSGS = [Message("system", "sys"), Message("user", "do it")]


@pytest.fixture
def serve(monkeypatch):
    seen = []

    def install(events):
        def handler(request):
            seen.append(json.loads(request.content))
            text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
            return httpx.Response(200, content=text.encode(), headers={"content-type": "text/event-stream"})

        c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)
        return seen

    return install


def provider(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-test-key")
    return get_provider("anthropic:test-model", Config())


def collect(p, tools=COMMAND_TOOLS):
    async def go():
        return [c async for c in p.stream(MSGS, tools=tools, max_tokens=64)]

    return "".join(asyncio.run(go()))


def tool_block(index, name, parts, start_input=None):
    """A streamed tool_use block, shaped like the Streaming page's example."""
    events = [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "tool_use", "id": f"toolu_{index}", "name": name, "input": start_input or {}},
        }
    ]
    events += [
        {"type": "content_block_delta", "index": index, "delta": {"type": "input_json_delta", "partial_json": p}}
        for p in parts
    ]
    return events + [{"type": "content_block_stop", "index": index}]


def reply(blocks, reason="tool_use"):
    return [
        {"type": "message_start", "message": {"usage": {"input_tokens": 30}}},
        *blocks,
        {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 20}},
        {"type": "message_stop"},
    ]


def text_block(index, text):
    return [
        {"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}},
        {"type": "ping"},
        {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": index},
    ]


def test_anthropic_declares_native_tools(monkeypatch):
    assert capabilities_of(provider(monkeypatch)).tools


def test_tools_go_out_as_anthropic_client_tools_without_hints(serve, monkeypatch):
    seen = serve(reply(text_block(0, "done"), reason="end_turn"))
    collect(provider(monkeypatch))
    sent = seen[0]["tools"]
    assert sent == anthropic_tools(COMMAND_TOOLS)
    assert [t["name"] for t in sent] == [t.name for t in COMMAND_TOOLS]
    assert all(set(t) == {"name", "description", "input_schema"} for t in sent)
    assert "x-" not in json.dumps(sent)
    press = next(t for t in sent if t["name"] == "press_element")
    assert press["input_schema"] == {
        "type": "object",
        "properties": {"n": {"type": "integer"}},
        "required": ["n"],
    }
    assert "tool_choice" not in seen[0]  # the default, auto


def test_no_tools_sends_no_tools_field(serve, monkeypatch):
    seen = serve(reply(text_block(0, "done"), reason="end_turn"))
    assert collect(provider(monkeypatch), tools=()) == "done"
    assert "tools" not in seen[0]


def test_streamed_tool_use_blocks_become_command_lines_after_the_text(serve, monkeypatch):
    serve(
        reply(
            text_block(0, "Clicking.")
            + tool_block(1, "click", ["", '{"x":', " 120, ", '"y": 340}'])
            + tool_block(2, "press_element", ['{"n": 3}'])
            + tool_block(3, "press", ['{"keys": "cmd+c"}'])
            + tool_block(4, "type", ['{"text": "hi there"}'])
        )
    )
    p = provider(monkeypatch)
    out = collect(p)
    assert out == 'Clicking.\nclick 120 340\n\npress #3\n\npress cmd+c\n\ntype "hi there"\n'
    assert not p.timing.truncated and p.timing.done_at is not None
    assert p.timing.input_tokens == 30 and p.timing.output_tokens == 20


def test_a_call_with_no_input_deltas_still_arrives(serve, monkeypatch):
    serve(reply(tool_block(0, "done", []) + tool_block(1, "wait", [], start_input={"ms": 500})))
    assert collect(provider(monkeypatch)) == "\ndone\n\nwait 500\n"


def test_an_unsafe_argument_stays_quoted_for_the_parser_to_refuse(serve, monkeypatch):
    serve(reply(tool_block(0, "press", ['{"keys": "cmd+c; rm -rf ~"}'])))
    assert collect(provider(monkeypatch)) == '\npress "cmd+c; rm -rf ~"\n'


@pytest.mark.parametrize("reason", ["max_tokens", "model_context_window_exceeded"])
def test_no_call_runs_after_a_cut_off(serve, monkeypatch, reason):
    serve(reply(text_block(0, "click 40 5") + tool_block(1, "done", ["{}"]), reason=reason))
    p = provider(monkeypatch)
    # A call's leading newline would also have completed the cut-off text.
    assert collect(p) == "click 40 5"
    assert p.timing.truncated and p.timing.stop_reason == reason


@pytest.mark.parametrize("args", ['{"x": 40, "y": 5', '{"x": 40, "y": 5}]', "[40, 5]"])
def test_a_call_with_unfinished_input_cuts_the_whole_batch(serve, monkeypatch, args):
    serve(reply(tool_block(0, "click", ['{"x": 1, "y": 2}']) + tool_block(1, "click", [args])))
    p = provider(monkeypatch)
    assert collect(p) == ""
    assert p.timing.truncated and p.timing.stop_reason == "incomplete_tool_call"


@pytest.mark.parametrize("reason", ["end_turn", "refusal", None])
def test_calls_run_only_when_the_reply_stopped_for_tool_use(serve, monkeypatch, reason):
    serve(reply(tool_block(0, "click", ['{"x": 1, "y": 2}']), reason=reason))
    p = provider(monkeypatch)
    assert collect(p) == ""
    assert p.timing.truncated and p.timing.stop_reason == "incomplete_tool_call"


def test_input_deltas_of_other_blocks_are_ignored(serve, monkeypatch):
    stray = {"type": "content_block_delta", "index": 7, "delta": {"type": "input_json_delta", "partial_json": "{"}}
    serve(reply([stray] + tool_block(0, "done", ["{}"])))
    assert collect(provider(monkeypatch)) == "\ndone\n"


def test_an_invalid_input_delta_is_a_provider_error(serve, monkeypatch):
    bad = {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": 5}}
    serve(reply(tool_block(0, "done", []) + [bad]))
    with pytest.raises(ProviderError, match="invalid content block delta"):
        collect(provider(monkeypatch))
