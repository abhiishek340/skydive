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

import json
import re
from collections.abc import Sequence
from typing import Any

from skydive.models.providers.base import ToolSpec
from skydive.models.providers.openai_compatible import tool_call_line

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


_INVOKE = re.compile(r'<invoke\s+name="([^"]*)"\s*>')
_PARAM = re.compile(r'<parameter\s+name="([^"]*)"\s*>')
# A line of nothing but call tags (a stray `</invoke>`, a parameter outside
# any call, a `<function_calls>` wrapper): it says nothing to run.
_TAGS_ONLY = re.compile(r"\s*(?:</?(?:invoke|parameter|function_calls)\b[^>]*>[^<\n]*)+\s*")
_WHOLE_NUMBER = re.compile(r"-?\d+")
# A parameter "name" that is really its value (`<parameter name="#47">`, seen
# live with nothing after it): an element number or a plain number.
_VALUE_AS_NAME = re.compile(r"#\d+|-?\d+(?:\.\d+)?")


class WrittenCalls:
    """Commands the model wrote as function calls in its text, as the lines
    they stand for. Seen live with a Claude planner offered no tools: a turn
    came back as `<invoke name="open">` and `<parameter name="text">` tags,
    which the grammar reads as prose, so the turn ran nothing. Each complete
    call becomes its command line (tool_call_line, as for a native call); a
    call cut off before `</invoke>` and lines of stray tags pass nothing on.
    Every other line passes through as it came, as it streams."""

    def __init__(self, tools: Sequence[ToolSpec] = COMMAND_TOOLS) -> None:
        self.tools = tools
        self._buf = ""
        self._call: tuple[str, dict[str, str]] | None = None  # inside <invoke>
        self._param: tuple[str, list[str]] | None = None  # a value still open over lines
        self._passing = False  # the current line's start was already passed on
        self._body: list[str] = []  # bare values inside the open call, outside any parameter
        self.empty = 0  # calls written with none of the arguments their tool needs

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        while self._buf:
            nl = self._buf.find("\n")
            if self._passing:
                if nl < 0:
                    out.append(self._buf)
                    self._buf = ""
                    break
                out.append(self._buf[: nl + 1])
                self._buf, self._passing = self._buf[nl + 1 :], False
                continue
            if nl < 0:
                # Part of a line: on its way at once, unless it may be a tag.
                head = self._buf.lstrip()
                if self._call is None and head and not head.startswith("<"):
                    out.append(self._buf)
                    self._buf, self._passing = "", True
                break
            line, self._buf = self._buf[:nl], self._buf[nl + 1 :]
            out.append(self._line(line))
        return "".join(out)

    def flush(self) -> str:
        """The end of the reply: a held partial line as a line; a call never
        closed (the reply was cut off) runs nothing."""
        rest, self._buf = self._buf, ""
        if self._passing:
            self._passing = False
            return rest
        out = self._line(rest) if rest.strip() else ""
        self._call = self._param = None
        self._body = []
        return out.rstrip("\n")

    def _line(self, line: str) -> str:
        s = line.strip()
        if self._call is None and s.startswith("<invoke") and "><" in s:
            # A whole call on one line: one tag per line, then as usual.
            return "".join(self._line(part) for part in re.sub(r">\s*<", ">\n<", s).split("\n"))
        if self._param is not None and self._call is not None:
            key, parts = self._param
            end = line.find("</parameter>")
            close = line.find("</invoke")
            if close >= 0 and (end < 0 or close < end):
                # A parameter never closed ends with its call (seen live: it
                # swallowed the next call into one rejected line).
                parts.append(line[:close])
                self._call[1][key] = "\n".join(parts).strip("\n")
                self._param = None
                return self._line(line[close:])
            if end < 0:
                parts.append(line)
                return ""
            parts.append(line[:end])
            self._call[1][key] = "\n".join(parts)
            self._param = None
            return ""
        if self._call is not None:
            if s.startswith("</invoke"):
                name, args = self._call
                body, self._call, self._body = self._body, None, []
                if not args and len(body) == 1:
                    # The value written bare inside the call (seen live:
                    # `<invoke name="press">`, `#47`, `</invoke>`).
                    return f"{name} {body[0]}\n"
                if not args and body:
                    args = {"": "\n".join(body)}
                if not args:
                    # An empty call (seen live: the same one over and over to
                    # the token limit) says nothing to run.
                    self.empty += 1
                    return ""
                return self._command(name, args) + "\n"
            if m := _PARAM.match(s):
                rest = s[m.end() :]
                end = rest.find("</parameter>")
                value = rest[:end] if end >= 0 else rest
                if not value.strip() and _VALUE_AS_NAME.fullmatch(m.group(1)):
                    self._body.append(m.group(1))
                    return ""
                if end >= 0:
                    self._call[1][m.group(1)] = rest[:end]
                else:
                    self._param = (m.group(1), [rest])
                return ""
            if m := _INVOKE.match(s):
                self._call, self._body = (m.group(1), {}), []  # a new call before the last one closed
            elif s and not s.startswith("<"):
                self._body.append(s)
            return ""
        if m := _INVOKE.match(s):
            self._call, self._body = (m.group(1), {}), []
            return ""
        if _TAGS_ONLY.fullmatch(line):
            return ""
        return line + "\n"

    def _command(self, name: str, args: dict[str, str]) -> str:
        spec = next((t for t in self.tools if t.name == name), None)
        props: dict[str, Any] = (spec.parameters.get("properties") or {}) if spec else {}
        if len(props) == 1 and len(args) == 1 and not set(args) & set(props):
            # One value under another name (`app` for open's `text`).
            args = {next(iter(props)): next(iter(args.values()))}
        values: dict[str, Any] = {}
        for key, value in args.items():
            # A number goes bare unless the tool declares the value as text
            # (`type "2048"`); a call to no listed tool (inspect) declares nothing.
            declared = props.get(key, {}).get("type")
            whole = declared in ("integer", None) and _WHOLE_NUMBER.fullmatch(value.strip())
            values[key] = int(value) if whole else value
        return tool_call_line(name, json.dumps(values), self.tools)


EMPTY_CALLS_FEEDBACK = (
    "Your last reply was tool-call tags with nothing in them, so nothing ran. Write each command as one plain "
    'line, as in the list above (open "https://example.com", click 400 300).'
)
