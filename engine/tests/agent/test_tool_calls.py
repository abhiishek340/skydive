"""T6.7: native tool-call mode next to the line grammar. A call becomes the
command line it stands for and reaches the parser and the safety gate exactly
like a line the model wrote."""

import asyncio
import json

import httpx
import pytest
from brain_host import as_brain_host
from test_elements import payload

from skydive.agent import Brain, BrainConfig
from skydive.agent.tools import COMMAND_TOOLS, TOOL_HINT
from skydive.control.executor import Executor
from skydive.control.grammar import Command, parse_line
from skydive.control.quartz import DryRunBackend
from skydive.models.deciders.fake import FakeDecider
from skydive.models.providers import _http, get_provider
from skydive.models.providers.openai_compatible import function_tools, tool_call_line
from skydive.perception.elements import parse_table
from skydive.perception.frame_ring import FrameRing
from skydive.policy.gate import SafetyGate
from skydive.system.clock import SessionClock
from skydive.system.config import Config
from skydive.system.types import Frame


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


TABLE = parse_table(payload(dict(n=3, role="AXSearchField", title="Search", x=4, y=10, w=40, h=16)))

# tool call -> the line a model would have written for it
CALLS = [
    ("click", {"x": 40, "y": 5}, "click 40 5"),
    ("double", {"x": 1, "y": 2}, "double 1 2"),
    ("drag", {"x1": 1, "y1": 2, "x2": 30, "y2": 40}, "drag 1 2 30 40"),
    ("scroll", {"x": 5, "y": 5, "dx": 0, "dy": 300}, "scroll 5 5 0 300"),
    ("move", {"x": 3, "y": 4}, "move 3 4"),
    ("type", {"text": 'say "hi"\nnow'}, 'type "say \\"hi\\"\\nnow"'),
    ("press", {"keys": "cmd+c"}, "press cmd+c"),
    ("hold", {"key": "shift"}, "hold shift"),
    ("release", {"key": "all"}, "release all"),
    ("wait", {"ms": 300}, "wait 300"),
    ("open", {"text": "https://example.com"}, 'open "https://example.com"'),
    ("press_element", {"n": 3}, "press #3"),
    ("type_element", {"n": 3, "text": "Jev"}, 'type #3 "Jev"'),
    ("say", {"text": "On it."}, 'say "On it."'),
    ("done", {"text": "Searched."}, 'done "Searched."'),
]


def test_every_command_tool_is_tested():
    assert {t.name for t in COMMAND_TOOLS} == {name for name, _, _ in CALLS}


@pytest.mark.parametrize(("name", "args", "line"), CALLS, ids=[c[0] for c in CALLS])
def test_a_call_becomes_the_line_it_stands_for(name, args, line):
    got = tool_call_line(name, json.dumps(args), COMMAND_TOOLS)
    assert got == line
    elements = TABLE if "#" in line else None
    a, b = (
        parse_line(got, width=100, height=100, elements=elements),
        parse_line(line, width=100, height=100, elements=elements),
    )
    assert isinstance(a, Command) and (a.verb, a.args) == (b.verb, b.args)


def test_a_key_that_is_not_one_token_is_quoted_and_refused():
    line = tool_call_line("press", json.dumps({"keys": "cmd+c; rm -rf ~"}), COMMAND_TOOLS)
    assert line.startswith('press "') and not isinstance(parse_line(line, width=100, height=100), Command)


def test_the_hints_never_reach_the_model():
    sent = json.dumps(function_tools(COMMAND_TOOLS))
    assert "x-" not in sent
    press = next(t for t in function_tools(COMMAND_TOOLS) if t["function"]["name"] == "press_element")
    assert press["function"]["parameters"]["properties"]["n"] == {"type": "integer"}


# ---------------------------------------------------------------- the planner
class Recorder:
    supports_images, supports_audio_in, coordinate_space = True, False, "pixels"

    def __init__(self, native_tools):
        self.native_tools = native_tools
        self.name = "rec:m"
        self.seen = []

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.seen.append((messages[0].content, tools))
        yield 'done "ok"'


def brain(provider, gate=None, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"jpg", 100, 100, clock.now()))
    return Brain(
        provider=provider,
        decider=None,
        ring=ring,
        executor=Executor(DryRunBackend(), clock),
        gate=gate or SafetyGate(None),
        clock=clock,
        config=BrainConfig(max_turns=1, verify_done=False, **cfg),
        printer=lambda _: None,
    )


@pytest.mark.parametrize(
    ("asked", "takes", "guide", "offered"),
    [(True, True, False, True), (False, True, False, False), (True, False, False, False), (True, True, True, False)],
)
def test_tools_are_offered_only_when_asked_supported_and_acting(asked, takes, guide, offered):
    p = Recorder(native_tools=takes)
    asyncio.run(brain(p, tool_calls=asked, guide=guide).run("x"))
    prompt, tools = p.seen[0]
    assert bool(tools) is offered and (TOOL_HINT in prompt) is offered


def test_the_config_switch_reaches_the_brain():
    assert BrainConfig.for_mode(Config(tool_calls=True), "drive").tool_calls
    assert not BrainConfig.for_mode(Config(), "drive").tool_calls


# ------------------------------------- end to end: calls and lines, same gate
def chat_reply(tool_calls=None, text=None):
    events = []
    if text:
        events.append({"choices": [{"index": 0, "delta": {"content": text}}]})
    for i, (name, args) in enumerate(tool_calls or []):
        events.append(
            {
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [{"index": i, "function": {"name": name, "arguments": json.dumps(args)}}]
                        },
                    }
                ]
            }
        )
    events.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode())


def gated(monkeypatch, reply):
    """The command lines the safety gate assessed for one planner turn."""
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return reply

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key")
    seen = []

    class Watching(SafetyGate):
        async def assess(self, cmd, *a, **k):
            seen.append(cmd.raw)
            return await super().assess(cmd, *a, **k)

    p = get_provider("openrouter:openai/gpt-x", Config())
    asyncio.run(brain(p, Watching(FakeDecider({"risk": 0}), platform="macos"), tool_calls=True).run("search"))
    return seen, sent


def test_tool_calls_and_text_lines_reach_the_gate_identically(monkeypatch):
    calls, sent = gated(
        monkeypatch,
        chat_reply([("click", {"x": 40, "y": 5}), ("type", {"text": "Jev"}), ("press", {"keys": "return"})]),
    )
    lines, _ = gated(monkeypatch, chat_reply(text='click 40 5\ntype "Jev"\npress return\n'))
    assert calls == lines == ["click 40 5", 'type "Jev"', "press return"]
    assert sent[0]["tool_choice"] == "auto" and {t["function"]["name"] for t in sent[0]["tools"]} >= {"click", "press"}
