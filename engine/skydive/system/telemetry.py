"""Local-only JSONL log of timings and events. Nothing ever leaves the machine.

One file per session in the runs folder (`~/.skydive/runs` by default). Each
line is a JSON object with `t` (session seconds), `type` and fields. Frames are
not stored, only their sizes and timestamps.

Every event is scrubbed before it is written, whatever the caller passes:
secrets (configured key values, token shapes, credentials in URLs) are
redacted, and the text of `type` commands is replaced with a placeholder,
because it may be a password the user asked the agent to enter. There is no
switch that turns this off.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from codecs import BOM_UTF8
from collections.abc import Iterator, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from skydive.control.grammar import VERB_ALIASES
from skydive.policy.redaction import redact, secrets_in_use
from skydive.system.clock import SessionClock

TYPED_PLACEHOLDER = '"[typed text]"'
# Every spelling the grammar turns into a `type` command: `type` and its
# aliases (`write`), any case. Taken from the grammar so a new alias is masked
# the day it is added.
_TYPE_WORDS = sorted({"type", *(k for k, v in VERB_ALIASES.items() if v == "type")}, key=len, reverse=True)
_TYPE_WORD = "(?:" + "|".join(re.escape(w) for w in _TYPE_WORDS) + ")"
# The text argument of a `type` command, quoted or not, also with an element
# number (`type #3 "..."`), wherever it appears: a command line, the model's
# reply, a timing row. The grammar takes the text after a space, a colon
# (`type:"pw"`), a bracket (`type("pw")`) or straight after the verb
# (`type"pw"`, `type#3 "pw"`); the last form is skipped only when the word is
# itself quoted (`"type": ...` in JSON). Prose that says "type" or "write"
# loses its tail too, which errs on the safe side. A single quote before a
# word character is an apostrophe, as in the grammar's _quoted_end: the text
# of `type 'don't tell'` and `type don't tell` runs past it.
_TYPED = re.compile(
    rf"""((?:\b{_TYPE_WORD}\b(?:[ \t]*[:(][ \t]*:?[ \t]*|[ \t]+)|(?<!["'])\b{_TYPE_WORD}(?=["'#]))"""
    r"""(?:#\d+\b[ \t]*:?[ \t]*)?)(?:"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.|'(?=\w))*'?|(?:[^\n"']|'(?=\w))+)""",
    re.I,
)


def mask_typed(text: str) -> str:
    """`text` with the argument of every `type` command replaced by a placeholder."""
    return _TYPED.sub(lambda m: m.group(1) + TYPED_PLACEHOLDER, text)


TOOL_ARGS_PLACEHOLDER = "[tool arguments]"
# The JSON arguments of a `use "server.tool" {...}` line (T11.6, P-29): what the
# planner hands the user's MCP tool can be as private as typed text.
# Also the spellings the grammar cleans up: `use("server.tool" {...})` and no
# space before the name (`use"server.tool"{...}`).
_USED = re.compile(r"""(?<!["'])\buse\b[ \t]*\(?[ \t]*:?[ \t]*"[A-Za-z0-9_.-]{1,130}"[ \t]*(?=\{)""", re.I)


def _json_end(text: str, start: int) -> int:
    """The index after the object that opens at `text[start]` ("{"), or the
    end of `text` when it never closes (a cut-off reply: mask all of it)."""
    depth, quoted, escaped = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if quoted:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(text)


def mask_tool_args(text: str) -> str:
    """`text` with the JSON arguments of every `use` line replaced by a placeholder."""
    out, pos = [], 0
    for m in _USED.finditer(text):
        if m.start() < pos:
            continue  # inside arguments already masked
        out.append(text[pos : m.end()] + TOOL_ARGS_PLACEHOLDER)
        pos = _json_end(text, m.end())
    out.append(text[pos:])
    return "".join(out)


def mask_inputs(text: str) -> str:
    """`text` with typed text and tool arguments masked."""
    return mask_tool_args(mask_typed(text))


def scrub(value: Any, secrets: Sequence[str] | None = None) -> Any:
    """`value` with secrets redacted, and typed text and tool arguments masked,
    in every string inside it. The secret values are read once per call
    (`secrets`: already read), not once per string."""
    if isinstance(value, str):
        return mask_inputs(redact(value, secrets=secrets))
    if isinstance(value, (dict, list, tuple)) and secrets is None:
        secrets = secrets_in_use()
    if isinstance(value, dict):
        return {k: scrub(v, secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v, secrets) for v in value]
    return value


class Telemetry:
    def __init__(self, runs_dir: str | Path, clock: SessionClock, session_id: str | None = None, enabled: bool = True):
        self.clock = clock
        self.session_id = session_id or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.enabled = enabled
        self.path: Path | None = None
        self._fh = None
        self.failed: str | None = None  # why writing stopped (event), if it did
        if enabled:
            d = Path(runs_dir)
            # The runs dir and every log are owner-only: even scrubbed, a run log
            # shows what the agent did. An existing dir keeps the mode its owner gave it.
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.path = d / f"{self.session_id}.jsonl"
            fd = os.open(self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            self._fh = os.fdopen(fd, "a", encoding="utf-8")

    def event(self, type_: str, **fields: Any) -> None:
        """Append one event. A write that fails (the disk is full, the folder
        went away) turns the log off with one line on stderr: a run log is
        never a reason for a task to fail."""
        if not self._fh:
            return
        rec = {"t": round(self.clock.now(), 4), "type": type_, **scrub(fields)}
        try:
            self._fh.write(json.dumps(rec, default=str) + "\n")
            self._fh.flush()
        except OSError as exc:
            self.failed = exc.strerror or type(exc).__name__
            print(f"run log write failed, logging stopped: {self.failed} ({self.path})", file=sys.stderr, flush=True)
            fh, self._fh = self._fh, None
            with suppress(OSError):
                fh.close()

    def close(self) -> None:
        if self._fh:
            fh, self._fh = self._fh, None
            with suppress(OSError):  # flushing the last lines can fail on a full disk too
                fh.close()


class RunRecordError(ValueError):
    def __init__(self, line: int, message: str, *, unterminated: bool = False) -> None:
        super().__init__(f"line {line}: {message}")
        self.unterminated = unterminated


def iter_run(path: str | Path) -> Iterator[dict[str, Any]]:
    """Read events in order, identifying a possibly interrupted final write."""
    with Path(path).open("rb") as fh:
        for lineno, row in enumerate(fh, 1):
            # Windows PowerShell may prepend a BOM to the file, never to each record.
            if lineno == 1:
                row = row.removeprefix(BOM_UTF8)
            if not row.strip():
                continue
            unterminated = not row.endswith(b"\n")
            # Decode each record separately so a partial UTF-8 sequence at EOF
            # does not prevent earlier records from being read.
            try:
                line = row.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise RunRecordError(
                    lineno,
                    "invalid UTF-8",
                    unterminated=unterminated and exc.reason == "unexpected end of data",
                ) from None
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                raise RunRecordError(lineno, "invalid JSON record", unterminated=unterminated) from None
            if not isinstance(record, dict) or not isinstance(record.get("type"), str):
                raise RunRecordError(lineno, "expected an event object with a string type")
            yield record


def read_run(path: str | Path) -> list[dict[str, Any]]:
    return list(iter_run(path))
