#!/usr/bin/env python3
"""Write the shared line vectors (spec/line-vectors.json) from the Python grammar.

    python3 tools/protocol/line_vectors.py           # rewrite spec/line-vectors.json
    python3 tools/protocol/line_vectors.py --check   # exit 1 when it differs from the grammar

The Python grammar (engine/skydive/control/grammar.py) is the source. Each vector is one
line and what `parse_line` makes of it, with no screenshot size (a point must not be
negative) and an element table that has every id:

- `"prose"`: not a command (ignored),
- `"reject"`: a command the model got wrong (`reason` is Python's, for people only),
- `{"verb": ..., "args": {...}}`: the command, element lines with `el` (and `text` or
  `label`) instead of the element itself.

`skip` names a client the vector does not apply to, and why. The Rust clients get lines
only from the brain, after it cleaned them, and have no prose: there, "prose" means the
line is refused like "reject". The same vectors run in engine/tests/control/test_line_vectors.py,
native/core/tests/line_vectors.rs and macos/Tests/SkyDiveCoreTests/LineVectorTests.swift.
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "spec" / "line-vectors.json"
sys.path.insert(0, str(ROOT / "engine"))

from skydive.control import drawing as draw  # noqa: E402
from skydive.control.grammar import Command, _clean, parse_line  # noqa: E402

LONG = "a" * 2000

# Grouped by what they check. Keep "delete" out: its meaning depends on the brain's OS.
LINES: list[str] = [
    # --- pointer lines
    "move 10 20",
    "move 10,20",
    "move 10, 20",
    "MOVE 10 20",
    "Move 10 20",
    "move 2.5 3.5",
    "move 10.6 20.5",
    "hover 3 4",
    "mouse_move 3 4",
    "move -1 5",
    "move 10",
    "move",
    "move 10 20 30",
    "move 1e3 2",
    "move 2147483648 0",
    "move the mouse to the button",
    "move 10 20 then click",
    "Move 10 20 and then click",
    "double 5 6",
    "doubleclick 5 6",
    "double_click 3 4",
    "dblclick 1 2",
    "double 5 6 twice",
    "click 10 20",
    "click 10 20 right",
    "click 10 20 middle x3",
    "click 10 20 x2 right",
    "click 10 20 RIGHT",
    "click 1 2 x2 x3",
    "rightclick 3 4",
    "right_click 3 4 left",
    "CLICK 10, 20",
    "click 10 20 x4",
    "click 10 20 x0",
    "click 10 20 sideways",
    "click 10 20 now",
    "Click 10 20 to open it",
    "click",
    "click 1",
    "Click the OK button",
    "click1 2",
    "clíck 1 2",
    "click 1e3 2",
    "click -5 5",
    "drag 1 2 3 4",
    "drag 1 2 3",
    "drag 1 2 3 4 carefully",
    "Drag 1 2 3 4 to reorder",
    "drag -1 2 3 4",
    "drag 1 2 3 -4",
    "drag the file",
    "scroll 100 200 0 -120",
    "scroll 10 20 0 -3 slowly",
    "Scroll 10 20 0 -3 until the footer shows",
    "scroll 0 0 0 2147483648",
    "scroll -1 0 0 3",
    "scroll down",
    # --- type, say, done, note: one quoted token or plain text
    'type "hello"',
    "type hello world",
    "type hello",
    'type: "x"',
    "write 'hi'",
    'type "a \\"b\\" c"',
    'type "it\\\'s"',
    'type "C:\\dir"',
    'type "tab\\there"',
    'type "line\\n"',
    "type 'don't stop'",
    "type 'it's",
    "type 'a'b'",
    "type 'a' 'b'",
    'type "hunter2" and press return',
    'type "a" "b"',
    "type 'hello' world",
    'type "a"b',
    'type "a" b',
    'type "cut off',
    'type "a\\"',
    'type ""',
    "type ''",
    'type "',
    "type",
    'Type "hello" into the search box',
    "Type the query into the box",
    'Type "hello"',
    'type hello "world"',
    'type "\'"',
    "type '\"'",
    'type "héllo 👋"',
    'type "x" ',
    f'type "{LONG}"',
    f'type "{LONG}a"',
    "typeé hello",
    'say "on it"',
    "say 'don't stop'",
    'say "done" now',
    'Say "hi" "there"',
    "say hello there",
    "say",
    'say "unterminated',
    "say: hi",
    'done "Opened it."',
    'done "saved" and closed',
    "finish 'ok'",
    "done",
    "done.",
    "Done.",
    'note "first" "second"',
    "note remember the tab",
    "Note: the tab is open",
    'note: "x"',
    "note 'it's",
    # --- open
    'open "Safari"',
    "open Safari",
    "open 'Notes'",
    'open "Google Chrome"',
    'open "Downloads"',
    "open github.com",
    'open "Safari" please',
    'Open "Safari" first',
    "Open the settings",
    'open ""',
    "open",
    'open "a\\tb"',
    'open "' + "a" * 200 + '"',
    'open "' + "a" * 201 + '"',
    'open "https://example.com"',
    'open "https://example.com/a?b=c#d"',
    'open "mailto:a@example.com?subject=Hi"',
    'open "ftp://example.com"',
    'open "javascript:alert(1)"',
    'open "file:///etc/passwd"',
    'open "https://exa mple.com"',
    'open "https://user@example.com"',
    'open "https://example.com:0"',
    'open "https:///path"',
    'open "https:example.com"',
    'open "https://example.com/%zz"',
    'open "mailto:a@example.com?cc=x@example.com"',
    'open "mailto://a@example.com"',
    'open "C:\\\\Users\\\\example"',
    'open "D:/Projects"',
    'open "c:abc"',
    # --- point: the pointer lane, a place, an element
    'point "Click the Apply button"',
    "point 'Open the menu'",
    'point ""',
    'point "x" now',
    'Point "Click Save"',
    "Point to the button",
    "point 10 20",
    'point 10 20 "Apply"',
    "point 10, 20: 'Apply'",
    "point 10 20 Apply",
    'point 10 20 "a" "b"',
    "point -1 20",
    "point 10",
    "point #3",
    'point #3 "Send"',
    "point #3 Send",
    'point #3 "Save" or "Cancel"',
    "point #0",
    "point #100001",
    "point #3x",
    "point #1234567",
    # --- element lines
    "press #3",
    "click #3",
    "focus #9",
    'type #2 "Jev"',
    'type #2: "Jev"',
    "write #2 'x'",
    "type #2 'don't'",
    "type #2 'it's",
    "type #2 hello",
    'type #2 ""',
    'type #2 "a" "b"',
    'type #2 "hunter2" and press return',
    'type #2 "cut',
    "press #0",
    "press #100000",
    "press #100001",
    "press #0000003",
    "press #03",
    "press #3 x2",
    "press #3 now",
    "click #3 right",
    "right_click #3",
    "focus 3",
    "focus",
    "focus #3 now",
    "Focus the field",
    "press #abc",
    "Press #abc",
    # --- keys
    "press return",
    "press Enter",
    "Press return",
    "press cmd+t",
    "press cmd + shift + t",
    "press cmd+Space",
    "hotkey ctrl + t",
    "key esc",
    "keypress tab",
    "press cmd++",
    "press cmd+,",
    "press cmd+shift+/",
    "press ⌘+c",
    "press plus",
    "press f12",
    "press f13",
    "press pgdn",
    "press rightalt",
    "press rightwin+l",
    "press rightctrl",
    "press ctrl+alt+del",
    "press cmd+shift",
    "press +",
    "press ++",
    "press cmd+",
    "press +cmd",
    "press a++b",
    "press cmd+t now",
    "press return to submit",
    "Press Enter to search.",
    "press foo",
    "press",
    "press ,",
    "press space bar",
    "hold shift",
    "hold Control",
    "hold ctrl",
    "hold a",
    "hold all",
    "hold foo",
    "hold",
    "hold shift while selecting",
    "Hold Shift while selecting the rows",
    "release shift",
    "release cmd now",
    "Release Shift when done",
    "release all",
    "release All",
    "hold mouse",
    "hold mouse right",
    "hold mouse sideways",
    "hold mouse left now",
    "release mouse",
    "release mouse right",
    "release mouse sideways",
    "release mouse left now",
    "task  add x",
    # --- wait
    "wait 500",
    "wait 500 ms",
    "sleep 250 ms",
    "wait 500 msec",
    "wait 500 milliseconds",
    "wait 500 seconds",
    "wait 0",
    "wait 2.5",
    "wait 10000",
    "wait 10001",
    "wait 99999",
    "wait -1",
    "wait 500 then press",
    "wait",
    "wait ms",
    "Wait for the page to load",
    # --- inspect, copy
    "inspect 1 2 30 40",
    "inspect -5 -5 10 10",
    "inspect 1 2 0 40",
    "inspect 1 2 3",
    "inspect 0 0 10 10 closely",
    "copy 0 0 40 40",
    "copy 0 0 7 40",
    "copy -1 0 40 40",
    "copy 0 0 40 40 as table",
    # --- task
    'task add "buy milk"',
    "task add buy milk",
    "task add 'don't'",
    'task add "a" b',
    'task add "cut',
    "task add",
    "task activate 3",
    "task done 2",
    'task done "2"',
    "Task done 2",
    "task done x",
    "task done -1",
    "task done +5",
    "task done 1234567890123456789",
    "task activate 3 now",
    "task remove 1",
    "task",
    # --- drawing: the four v1 ink lines every client draws, then the rest
    "circle 128 160 31",
    "arrow 1 1 384 320",
    "highlight 12 16 38 32",
    "clear",
    "ink circle 100, 200, 30",
    "Circle 10 20 5",
    "ink clear",
    "circle 1 2",
    "circle 1 2 0",
    "circle -1 2 3",
    "circle 1e3 2 3",
    "circle",
    "arrow 1 2 3",
    "arrow 5 5 5 5",
    "arrow 1 2 -3 4",
    "highlight 1 2 0 4",
    "highlight -1 2 3 4",
    "clear all",
    "ink",
    "ink foo",
    "Ink foo",
    'circle 1 2 3 "label"',
    "highlight 1 2 3 4 color=red",
    "ink box 1 2 3 4",
    "rect 1 2 3 4",
    'label 10 20 "Name"',
    "step 1 10 20",
    "box #3",
    # --- use (external tools, brain only)
    'use "server.tool" {"a": 1}',
    'use "server.tool"',
    'use "server.tool" [1]',
    "use tool",
    "Use the search box",
    # --- what the brain cleans before sending a line on
    "- click 10 20",
    "* move 1 2",
    "1. press return",
    "2) wait 100",
    "> press return",
    "• wait 100",
    "`press cmd+t`",
    "```click 1 2```",
    "click(10, 20)",
    "click(10, 20);",
    "move(1,2)",
    "type “hello”",
    "say ‘don’t stop’",
    # --- prose and comments
    "",
    "   ",
    "# heading",
    "// comment",
    "I will click the button.",
    "Let me open Safari",
    "Okay.",
    "123",
    "clicking the button",
    "typed it",
]

# Verbs the Rust clients act on or acknowledge (native/core/src/lines.rs).
RUST_VERBS = {
    "move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait",
    "el_press", "el_type", "el_focus", "el_point", "open", "inspect", "say", "done", "note",
    "task", "point", "point_at",
}  # fmt: skip


class AnyElement:
    """An element table with every id, so element lines parse as far as the grammar goes. Each is
    a text field: no rule about the element itself (`type #N` on a button) refuses a line."""

    table = None

    def get(self, n: int) -> dict:
        return {"role": "AXTextField"}


def expectation(line: str) -> tuple[Any, str | None]:
    """What the grammar makes of `line`, and its reason for a reject."""
    p = parse_line(line, elements=AnyElement())
    if p is None:
        return "prose", None
    if not isinstance(p, Command):
        return "reject", p.reason
    args = {k: v for k, v in p.args.items() if k not in {"element", "table"}}
    return {"verb": p.verb, "args": args}, None


def skips(line: str, expect: Any, reason: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    cmd = expect if isinstance(expect, dict) else None
    words = line.split()
    verb_word = words[0].lower() if words else ""
    if _clean(line) != line.strip():
        out["rust"] = "the brain cleans the line (bullets, backticks, brackets, smart quotes) before sending it"
    elif cmd and cmd["verb"] in draw.ALL_DRAW_VERBS:
        legacy = draw.is_legacy(Command(cmd["verb"], cmd["args"], line))
        if not legacy:
            out["rust"] = "no draw capability: the brain sends only the four v1 ink lines, bare"
    elif cmd and cmd["verb"] not in RUST_VERBS:
        out["rust"] = f"the Rust clients do not implement {cmd['verb']}"
    if verb_word == "use":
        out["swift"] = "external tools run in the brain; the client never gets a use line"
    elif cmd and cmd["verb"] == "point":
        out["swift"] = 'the pointer lane (point "...") stays in the brain'
    elif reason and reason.startswith("open_"):
        out["swift"] = "OpenTarget.linkURL refuses the link when it opens, not the line parser"
    return out


def build() -> dict:
    vectors = []
    seen = set()
    for line in LINES:
        if line in seen:
            raise ValueError(f"duplicate vector {line!r}")
        seen.add(line)
        expect, reason = expectation(line)
        v: dict[str, Any] = {"line": line, "expect": expect}
        if reason:
            v["reason"] = reason
        if s := skips(line, expect, reason):
            v["skip"] = s
        vectors.append(v)
    return {
        "about": (
            "Lines and what the Python grammar makes of them; the Rust and Swift parsers must agree. "
            "Generated by tools/protocol/line_vectors.py: edit the list there, never this file."
        ),
        "vectors": vectors,
    }


def render(doc: dict) -> str:
    """One vector per line, so a diff shows which lines changed."""
    rows = ",\n".join("    " + json.dumps(v, ensure_ascii=False) for v in doc["vectors"])
    return f'{{\n  "about": {json.dumps(doc["about"])},\n  "vectors": [\n{rows}\n  ]\n}}\n'


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="fail when the checked-in file differs")
    args = ap.parse_args(argv)
    text = render(build())
    current = OUT.read_text(encoding="utf-8").replace("\r\n", "\n") if OUT.exists() else ""
    if current == text:
        return 0
    rel = OUT.relative_to(ROOT).as_posix()
    if args.check:
        sys.stdout.writelines(difflib.unified_diff(current.splitlines(True), text.splitlines(True), rel, rel))
        print("line vectors are stale: run python3 tools/protocol/line_vectors.py", file=sys.stderr)
        return 1
    with OUT.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"wrote {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
