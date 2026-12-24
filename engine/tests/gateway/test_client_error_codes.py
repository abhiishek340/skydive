"""The codes a client puts before the ':' of a command result's error are a
closed list: the spec's x-client-errors. The macOS client (Swift), the Rust
core and the Windows and Linux crates are read for every code they send, and
the brain's tables for every code it reads. A code one side sends and the
spec leaves out fails here, and so does a listed code no client sends.

The native/core/tests/spec_schema.rs test checks the same list against what
the Rust core really answers when it runs commands.
"""

import json
import re
from pathlib import Path

from skydive.agent.receipt import CLIENT_REFUSALS
from skydive.control import links
from skydive.gateway.session import Session
from skydive.gateway.wire import NO_ACK, RECOVERY_HINTS
from skydive.policy import never_touch
from skydive.policy.gate import AX_FOCUS_FAILED

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "spec/skydive-protocol.v1.json").is_file())
SPEC = json.loads((ROOT / "spec/skydive-protocol.v1.json").read_text(encoding="utf-8"))
CODES = SPEC["x-client-errors"]

SWIFT_DIRS = ("macos/Sources/SkyDiveDesktop", "macos/Sources/SkyDiveCore")
RUST_DIRS = ("native/core/src", "native/windows/src", "native/linux/src")
# Generated from the spec: their snake_case literals are field names and the
# brain's own error-event codes, never a command result's.
GENERATED = {"Wire.swift", "wire.rs"}

# A string literal that starts with a snake_case code, alone or before ':'.
LITERAL = re.compile(r'"([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?::[^"\\]*(?:\\.[^"\\]*)*)?"')
# What comes right before a literal that is an error: a result's error, a
# refusal constant, a failure returned, thrown or put in an Err or ok_or.
ERROR_CONTEXT = re.compile(
    r"(error:\s*|fail\(\s*|Err\(\s*|ok_or\(\s*|ok_or_else\(\|\|\s*|map_err\(\|_\|\s*|Some\(\s*|return\s+"
    r"|throw\s+\w+(?:\.\w+)*\(\s*|[Rr]efusal\s*=\s*|format!\(\s*)$"
)
# Swift errors whose raw value is the code (OpenTarget.LinkError).
SWIFT_ERROR_ENUM = re.compile(r"enum\s+\w+\s*:\s*String\s*,\s*Error\s*\{(.*?)\n\s*\}", re.S)
RAW_VALUE = re.compile(r'case\s+\w+\s*=\s*"([a-z][a-z0-9_]*)"')
# EventPoster's PostError: its description is the result's error ("\(error)").
POST_ERROR = re.compile(r'case\s+\.\w+(?:\(\w+\))?\s*:\s*return\s+"([a-z_]+):')


def sources(dirs, suffix):
    for d in dirs:
        for p in sorted((ROOT / d).rglob(f"*{suffix}")):
            if p.name not in GENERATED:
                yield p


def without_tests(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".rs" and (i := text.find("#[cfg(test)]")) >= 0:
        text = text[:i]  # the unit tests sit at the end of each file
    return text


def sent_codes() -> dict[str, list[str]]:
    """Every code the clients send, with where."""
    found: dict[str, list[str]] = {}

    def add(code: str, path: Path, line: int) -> None:
        found.setdefault(code, []).append(f"{path.relative_to(ROOT).as_posix()}:{line}")

    for path in [*sources(SWIFT_DIRS, ".swift"), *sources(RUST_DIRS, ".rs")]:
        text = without_tests(path)
        for n, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith(("//", "///")):
                continue
            for m in LITERAL.finditer(line):
                if ERROR_CONTEXT.search(line[: m.start()]):
                    add(m.group(1), path, n)
        if path.suffix == ".swift":
            for block in SWIFT_ERROR_ENUM.finditer(text):
                for m in RAW_VALUE.finditer(block.group(1)):
                    add(m.group(1), path, text[: block.start()].count("\n") + 1)
            if path.name == "EventPoster.swift":
                for m in POST_ERROR.finditer(text):
                    add(m.group(1), path, text[: m.start()].count("\n") + 1)
    return found


def test_the_spec_gives_every_code_a_description():
    assert isinstance(CODES, dict) and len(CODES) >= 20
    for code, words in CODES.items():
        assert re.fullmatch(r"[a-z]+(_[a-z]+)*", code), code
        assert isinstance(words, str) and 10 <= len(words) <= 160 and "\n" not in words, code


def test_every_code_a_client_sends_is_in_the_spec():
    found = sent_codes()
    assert {"bad_command", "stale_target", "ax_focus_failed", "off_target_app", "stopped"} <= found.keys(), (
        "the scan is broken"
    )
    missing = {code: where[:3] for code, where in found.items() if code not in CODES}
    assert not missing, f"add to the spec's x-client-errors: {missing}"


def test_the_spec_lists_nothing_no_client_sends():
    assert set(CODES) - sent_codes().keys() == set()


def test_the_rust_clients_and_the_mac_send_the_shared_codes():
    found = sent_codes()

    def by(code: str, where: str) -> bool:
        return any(w.startswith(where) for w in found.get(code, []))

    for code in ("bad_command", "stale_target", "no_target_app", "element_disabled", "off_target_app"):
        assert by(code, "native/") and by(code, "macos/"), code
    assert by("ax_focus_failed", "native/windows/") and by("ax_focus_failed", "macos/")


def test_every_code_the_brain_reads_is_in_the_spec():
    read = set(CLIENT_REFUSALS) | set(RECOVERY_HINTS) | (set(Session.INSTANT_ERRORS) - {NO_ACK})
    read |= {AX_FOCUS_FAILED, never_touch.REFUSAL.split(":")[0], links.REFUSED.split(":")[0]}
    read.add(links.INVALID.split(":")[0])
    assert read - set(CODES) == set()


def test_the_brain_has_plain_words_for_every_refusal_that_can_stop_a_task():
    """receipt.stop_reason: a refusal with no plain words falls back to the
    client's own text; the ones the user sees most often have words."""
    for code in ("never_touch", "off_target_app", "off_target_window", "no_target_app", "stale_target", "bad_command"):
        assert code in CLIENT_REFUSALS


def test_the_quick_command_stale_message_says_why_and_what_to_do():
    msg = Session.INSTANT_ERRORS["stale_target"]
    assert "the screen changed before it could act" in msg and "nothing was done" in msg
    assert "try again" not in msg
