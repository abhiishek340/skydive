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
import threading
import time
import uuid
from codecs import BOM_UTF8
from collections.abc import Iterable, Iterator, Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from skydive.control.grammar import VERB_ALIASES, Command, Rejected, parse_line
from skydive.policy.redaction import redact, secrets_in_use
from skydive.system.clock import SessionClock
from skydive.system.retention import prune_files

if TYPE_CHECKING:
    from skydive.system.config import Config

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
    rf"""((?:\b{_TYPE_WORD}\b(?:[ \t]*[:(][ \t]*:?[ \t]*|[ \t]+)|(?<!["'])\b{_TYPE_WORD}(?=["'#\u201c\u2018]))"""
    r"""(?:#\d+\b[ \t]*:?[ \t]*)?)(?:"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.|'(?=\w))*'?|(?:[^\n"']|'(?=\w))+)""",
    re.I,
)


# The verb at the start of a line the grammar reads (its list prefixes, see
# grammar._PREFIX) and an element number after it: what a typing line keeps.
_LINE_VERB = re.compile(
    rf"""^(\s*(?:[-*\u2022>]+\s*|\d+[.)]\s+|`+)?{_TYPE_WORD}\b(?:[ \t]*[:(])?[ \t]*:?[ \t]*(?:#\d+\b[ \t]*:?)?)""", re.I
)
_HAS_TYPE_WORD = re.compile(_TYPE_WORD, re.I)
_CURLY = str.maketrans({"\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2018": "'", "\u2019": "'"})  # as grammar._SMART


def _typing_parse(line: str) -> Command | Rejected | None:
    """What the grammar makes of `line` when it reads it as a `type` command
    or refuses one (too long, words after the quote, no element table);
    None for any other line."""
    if not _HAS_TYPE_WORD.search(line):
        return None
    parsed = parse_line(line)
    if isinstance(parsed, Command):
        return parsed if parsed.verb in ("type", "el_type") else None
    if isinstance(parsed, Rejected):
        word = re.match(r"[A-Za-z_]+", parsed.raw)
        verb = word.group(0).lower() if word else ""
        return parsed if VERB_ALIASES.get(verb, verb) == "type" else None
    return None


def typing_line(line: str) -> bool:
    """Whether the line after the verb is text meant to be typed: the grammar
    reads `line` as a `type` command, or refuses one."""
    return _typing_parse(line) is not None


def _mask_line(line: str) -> str:
    masked = _TYPED.sub(lambda m: m.group(1) + TYPED_PLACEHOLDER, line)
    parsed = _typing_parse(line)
    if parsed is None:
        return masked
    # As macos TypedText.maskedLine: the pattern stops at the first closing
    # quote, but the grammar's argument is all of the line after the verb.
    # When that is one quoted span (`type "a" then "b"` types or refuses
    # `a" then "b`, `type 'O''Brien x'`), or the typed text is still there
    # (`type“pw”`), nothing after the verb is kept.
    verb = _LINE_VERB.match(line)
    if verb is None:
        return "type " + TYPED_PLACEHOLDER
    arg = line[verb.end() :].translate(_CURLY).strip().rstrip(")`;")
    one_span = len(arg) >= 2 and arg[0] in "\"'" and arg[-1] == arg[0]
    text = parsed.args.get("text", "") if isinstance(parsed, Command) else ""
    left = bool(text) and text in masked and TYPED_PLACEHOLDER not in text
    if not (one_span or left):
        return masked
    return verb.group(1).rstrip(" \t:(") + " " + TYPED_PLACEHOLDER


def mask_typed(text: str) -> str:
    """`text` with the argument of every `type` command replaced by a
    placeholder, also where the grammar's argument runs past a closing quote."""
    if not _HAS_TYPE_WORD.search(text):
        return text
    return "\n".join(_mask_line(line) for line in text.split("\n"))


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


KEY_PLACEHOLDER = "[key]"
# Every spelling the grammar turns into a `press`, `hold` or `release` line.
_KEY_WORDS = sorted(
    {"press", "hold", "release", *(k for k, v in VERB_ALIASES.items() if v in ("press", "hold", "release"))},
    key=len,
    reverse=True,
)
# The verb and its key or combo, in a command line or in prose: `press a`,
# `press shift+b`, `press shift + b`, `key: a`, `hold +`, `press cmd++`.
_KEYED = re.compile(
    rf"""(\b(?:{"|".join(re.escape(w) for w in _KEY_WORDS)})\b[ \t]*[:(]?[ \t]*)"""
    r"""((?:[^\s+]+|\+)(?:[ \t]*\+[ \t]*[^\s+]*)*)""",
    re.I,
)
_HAS_KEY_WORD = re.compile("|".join(_KEY_WORDS), re.I)
_KEY_WRAPPERS = "\"'`()"
_KEY_TRAILERS = ".,;:!?)\"'`"


def _enters_text(verb: str, token: str) -> bool:
    """Whether the key or combo `token` after `verb` types a character: a
    character key or Space without Cmd or Control (any character key for a
    release, which names a key a hold typed). Wrapping quotes and trailing
    punctuation in prose are tried off too."""
    from skydive.control.keys import parse_combo
    from skydive.policy.action import unside
    from skydive.policy.gate import CHAR_KEYS, SHORTCUT_MODIFIERS

    release = VERB_ALIASES.get(verb.lower(), verb.lower()) == "release"
    for t in dict.fromkeys((token, token.strip(_KEY_WRAPPERS), token.rstrip(_KEY_TRAILERS).strip(_KEY_WRAPPERS))):
        keys = {unside(k) for k in parse_combo(t) or ()} if t else set()
        if keys & CHAR_KEYS and (release or not keys & SHORTCUT_MODIFIERS):
            return True
    return False


def mask_keys(text: str) -> str:
    """`text` with the key of every press, hold or release that types a
    character replaced by a placeholder (`press [key]`): a password typed
    one key at a time is typed text too (S-16). Return, Tab, Escape,
    arrows, modifiers and shortcuts (Cmd+V) stay readable. Prose that names
    a key loses it too, which errs on the safe side."""
    if not _HAS_KEY_WORD.search(text):
        return text

    def sub(m: re.Match[str]) -> str:
        verb = m.group(1).strip(" \t:(")
        return m.group(1) + KEY_PLACEHOLDER if _enters_text(verb, m.group(2)) else m.group(0)

    return _KEYED.sub(sub, text)


def mask_inputs(text: str) -> str:
    """`text` with typed text, typed keys and tool arguments masked."""
    return mask_tool_args(mask_keys(mask_typed(text)))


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


# A run log's name, as Telemetry writes it: a serve session's id (`s_` and 32
# hex digits) or a CLI run's (date, time and 6 hex digits). Retention removes
# only files named so: nothing else in the runs folder is SkyDive's to delete.
RUN_LOG_NAME = re.compile(r"(?:s_[0-9a-f]{32}|\d{8}-\d{6}-[0-9a-f]{6})\.jsonl")
# The run logs this process has open (names): a task still running keeps its
# log, however long ago it was last written. Read from a prune thread too.
_OPEN_LOGS: dict[str, int] = {}
_OPEN_LOCK = threading.Lock()


def open_run_logs() -> frozenset[str]:
    """Names of the run logs this process is writing."""
    with _OPEN_LOCK:
        return frozenset(_OPEN_LOGS)


class Telemetry:
    def __init__(self, runs_dir: str | Path, clock: SessionClock, session_id: str | None = None, enabled: bool = True):
        self.clock = clock
        self.session_id = session_id or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.enabled = enabled
        self.path: Path | None = None
        self._fh = None
        self.failed: str | None = None  # why writing stopped (event), if it did
        self._registered = False  # in _OPEN_LOGS until close(), even after a write failed
        if enabled:
            d = Path(runs_dir)
            # The runs dir and every log are owner-only: even scrubbed, a run log
            # shows what the agent did. An existing dir keeps the mode its owner gave it.
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.path = d / f"{self.session_id}.jsonl"
            fd = os.open(self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            self._fh = os.fdopen(fd, "a", encoding="utf-8")
            with _OPEN_LOCK:
                _OPEN_LOGS[self.path.name] = _OPEN_LOGS.get(self.path.name, 0) + 1
            self._registered = True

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
        if self._registered and self.path is not None:
            self._registered = False
            with _OPEN_LOCK:
                left = _OPEN_LOGS.pop(self.path.name, 1) - 1
                if left > 0:
                    _OPEN_LOGS[self.path.name] = left


def prune_runs(
    directory: str | Path,
    *,
    keep_days: int,
    keep_mb: int,
    keep: Iterable[Path] = (),
    now: float | None = None,
) -> list[Path]:
    """Remove whole run logs from the runs folder `directory`: those last
    written more than `keep_days` ago, then the oldest until the run logs
    total at most `keep_mb` MiB (0 turns a limit off). Only plain files named
    like a run log (RUN_LOG_NAME); never a log this process still writes,
    one in `keep`, or one written in the last day (another brain's).
    Returns what was removed, oldest first. Never raises."""
    names = open_run_logs() | {Path(p).name for p in keep}
    return prune_files(
        directory,
        matches=lambda name: RUN_LOG_NAME.fullmatch(name) is not None,
        keep_days=keep_days,
        keep_mb=keep_mb,
        keep_names=names,
        now=now,
        what="run log",
    )


def prune_run_logs(cfg: Config, *, now: float | None = None) -> list[Path]:
    """Apply `run_log_keep_days` and `run_log_keep_mb` to the runs folder
    (`cfg.runs_path`): at every brain start and after each run is written.
    A missing folder is left missing."""
    return prune_runs(cfg.runs_path, keep_days=cfg.run_log_keep_days, keep_mb=cfg.run_log_keep_mb, now=now)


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
