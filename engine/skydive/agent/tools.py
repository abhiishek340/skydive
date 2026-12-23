"""The command grammar as native tools (M6, T6.7).

With `tool_calls = true` in the config and a planner that declares
`native_tools` (capabilities.py), the planner is offered one function tool per
command next to the line grammar. A call comes back from the adapter as the
command line it stands for (openai_compatible.tool_call_line), so it is parsed,
checked by the safety gate and run exactly like a line the model wrote.

The `x-` hints never reach the model (openai_compatible.function_tools): they
say how a call is written as a line (`x-verb`, `x-bare` tokens, an `x-prefix`).
"""

from __future__ import annotations

from typing import Any

from skydive.models.providers.base import ToolSpec

_INT = {"type": "integer"}
_TEXT = {"type": "string"}


def _tool(name: str, description: str, props: dict[str, Any], verb: str | None = None) -> ToolSpec:
    params: dict[str, Any] = {"type": "object", "properties": props, "required": list(props)}
    if verb:
        params["x-verb"] = verb
    return ToolSpec(name, description, params)


COMMAND_TOOLS: tuple[ToolSpec, ...] = (
    _tool("click", "Left-click at X Y in the screenshot.", {"x": _INT, "y": _INT}),
    _tool("double", "Double-click at X Y.", {"x": _INT, "y": _INT}),
    _tool("drag", "Drag from X1 Y1 to X2 Y2.", {"x1": _INT, "y1": _INT, "x2": _INT, "y2": _INT}),
    _tool("scroll", "Scroll at X Y by DX DY pixels.", {"x": _INT, "y": _INT, "dx": _INT, "dy": _INT}),
    _tool("move", "Move the pointer to X Y.", {"x": _INT, "y": _INT}),
    _tool("type", "Type text into the focused field.", {"text": _TEXT}),
    _tool(
        "press",
        "Press a key or chord, e.g. return, cmd+c.",
        {"keys": {"type": "string", "x-bare": True}},
    ),
    _tool("hold", "Hold a key or the mouse button down.", {"key": {"type": "string", "x-bare": True}}),
    _tool("release", "Release a held key, the mouse, or all.", {"key": {"type": "string", "x-bare": True}}),
    _tool("wait", "Wait MS milliseconds.", {"ms": _INT}),
    _tool("open", "Open an app, a folder or an http(s) or mailto link.", {"text": _TEXT}),
    _tool(
        "press_element",
        "Press element #N of the element table.",
        {"n": {"type": "integer", "x-prefix": "#"}},
        verb="press",
    ),
    _tool(
        "type_element",
        "Type text into text field #N of the element table.",
        {"n": {"type": "integer", "x-prefix": "#"}, "text": _TEXT},
        verb="type",
    ),
    _tool("say", "Say a short sentence to the user.", {"text": _TEXT}),
    _tool("done", "The task is finished: say what was done.", {"text": _TEXT}),
)

TOOL_HINT = (
    "You can also call the command tools: each call is one command line, run in order after your reply, "
    "through the same checks."
)
