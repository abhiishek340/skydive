"""One planner line as the policy sees it (M5, T5.1).

`normalize` turns a parsed `Command` and what the brain knows about where it
lands into an `Action`: what kind of input it is, the element it lands on,
the app it goes to, the text it types, the link it opens and the keys that
go down together. Every later stage reads the action, not the line.

App-supplied text (`target`, `app`) is untrusted: it comes from the screen.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from skydive.control.grammar import Command, command_element
from skydive.control.links import SCHEME, link_error

# What each verb is as input. Element verbs act like their pixel twins.
KINDS = {
    "click": "click",
    "double": "click",
    "drag": "drag",
    "scroll": "scroll",
    "move": "move",
    "type": "type",
    "el_type": "type",
    "press": "press",
    "el_press": "press",
    "el_focus": "focus",
    "hold": "hold",
    "release": "release",
    "open": "open",
    "copy": "copy",
    "use": "tool",  # an external MCP tool (T11.6)
}
# Lines that only show, speak or wait: never input.
NON_INPUT = "show"


def unside(key: str) -> str:
    """rightcmd -> cmd: a right-hand modifier counts as the modifier."""
    return key.removeprefix("right") if key.startswith("right") and key != "right" else key


@dataclass(frozen=True)
class Action:
    kind: str  # click, drag, scroll, move, type, press, focus, hold, release, open, copy or show
    raw: str  # the line as parsed (typed text included: never logged as is)
    target: dict[str, Any] | None = None  # the element it lands on (untrusted app text)
    under: str = ""  # the same target in words (`button "Send"`), from the brain
    app: str | None = None  # the app the input goes to (untrusted)
    text: str = ""  # typed text, or the app or folder an `open` names
    url: str = ""  # the link an `open` opens (http, https or mailto)
    chord: frozenset[str] = field(default_factory=frozenset)  # keys down together, held keys included
    mouse_held: bool = False  # a mouse button is down (held by an earlier line)
    verb: str = ""  # the command's own verb (el_press, double, ...)
    element: bool = False  # it names a table element (#N), not a pixel

    @property
    def is_input(self) -> bool:
        return self.kind != NON_INPUT


def _chord(cmd: Command, held: set[str]) -> frozenset[str]:
    if cmd.verb in ("press", "el_press") and "keys" in cmd.args:
        keys = set(cmd.args["keys"])
    elif cmd.verb == "hold" and cmd.args.get("key") != "mouse":
        keys = {cmd.args["key"]}
    else:
        keys = set()
    return frozenset(unside(k) for k in keys | held)


def normalize(
    cmd: Command,
    *,
    under: str = "",
    targets: Sequence[dict] = (),
    app: str | None = None,
    held: Iterable[str] = (),
) -> Action:
    """The action `cmd` is. `targets`: the elements it lands on as the brain
    sees them (element commands carry their own); `held`: keys and buttons
    already down ("mouse" for a mouse button)."""
    held_set = {unside(k) for k in held}
    mouse = "mouse" in held_set
    held_set.discard("mouse")
    element = command_element(cmd)
    target = element if element else (targets[0] if targets else None)
    text = url = ""
    if cmd.verb in ("type", "el_type"):
        text = str(cmd.args.get("text", ""))
    elif cmd.verb == "use":
        # The tool's name, and its arguments as text for the deny and egress checks.
        text = f"{cmd.args.get('tool', '')} {json.dumps(cmd.args.get('input', {}), ensure_ascii=False)}"
    elif cmd.verb == "open":
        name = str(cmd.args.get("text", "")).strip()
        if SCHEME.match(name) and link_error(name) is None:
            url = name
        else:
            text = name
    return Action(
        kind=KINDS.get(cmd.verb, NON_INPUT),
        raw=cmd.raw,
        target=target if isinstance(target, dict) else None,
        under=under,
        app=app if isinstance(app, str) and app.strip() else None,
        text=text,
        url=url,
        chord=_chord(cmd, held_set),
        mouse_held=mouse,
        verb=cmd.verb,
        element=element is not None,
    )
