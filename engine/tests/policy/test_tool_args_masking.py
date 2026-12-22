"""P-29: the JSON arguments of a `use` line (an external MCP tool, T11.6) are
masked in run logs, the audit log and task notes, like typed text."""

import pytest

from skydive.policy.audit import AuditLog
from skydive.system.clock import SessionClock
from skydive.system.telemetry import TOOL_ARGS_PLACEHOLDER, Telemetry, mask_inputs, mask_tool_args, read_run

PRIVATE = "blood test results due friday"


@pytest.mark.parametrize(
    "text",
    [
        f'use "notes.add" {{"text": "{PRIVATE}"}}',
        f'use "notes.add"{{"text": "{PRIVATE}"}}',
        f'Use: "notes.add" {{"text": "{PRIVATE}"}}',
        f'click 1 2\nuse "notes.add" {{"a": {{"b": ["{PRIVATE}"]}}}}\npress return',
        f'use "notes.add" {{\n  "text": "{PRIVATE}"\n}}',  # a reply that spreads the object over lines
        f'use "notes.add" {{"text": "a }} brace {PRIVATE}"}}',  # a brace inside a string
        f'use "notes.add" {{"text": "a \\" quote {PRIVATE}"}}',  # an escaped quote
        f'use "notes.add" {{"text": "{PRIVATE}',  # cut off mid-reply
    ],
)
def test_tool_arguments_are_masked(text):
    out = mask_tool_args(text)
    assert PRIVATE not in out and TOOL_ARGS_PLACEHOLDER in out


def test_what_follows_the_arguments_is_kept():
    out = mask_tool_args('use "a.b" {"x": {"y": 1}} then\npress return')
    assert out == f'use "a.b" {TOOL_ARGS_PLACEHOLDER} then\npress return'


@pytest.mark.parametrize("text", ['I will use "notes.add" next', "use the search box", "reuse {x}", '"a.b" {"x": 1}'])
def test_text_that_is_not_a_use_line_is_left_alone(text):
    assert mask_tool_args(text) == text


def test_typed_text_and_tool_arguments_are_both_masked():
    out = mask_inputs(f'type "{PRIVATE}"\nuse "a.b" {{"q": "{PRIVATE}"}}')
    assert PRIVATE not in out and "[typed text]" in out and TOOL_ARGS_PLACEHOLDER in out


def test_run_logs_and_the_audit_log_keep_no_tool_arguments(tmp_path):
    tele = Telemetry(tmp_path / "runs", SessionClock())
    tele.event("turn_done", text=f'use "notes.add" {{"text": "{PRIVATE}"}}')
    tele.event("timing", command=f'use "notes.add" {{"text": "{PRIVATE}"}}')
    tele.close()
    assert PRIVATE not in tele.path.read_text(encoding="utf-8")
    assert [e["type"] for e in read_run(tele.path)] == ["turn_done", "timing"]

    log = AuditLog(tmp_path / "audit", name="run")
    log.record("decision", line=f'use "notes.add" {{"text": "{PRIVATE}"}}', outcome="allow")
    log.close()
    text = log.path.read_text(encoding="utf-8")
    assert PRIVATE not in text and 'use \\"notes.add\\" [tool arguments]' in text


@pytest.mark.parametrize(
    "text",
    [
        f'use("notes.add" {{"text": "{PRIVATE}"}})',  # the bracket form the grammar cleans up
        f'use"notes.add"{{"text": "{PRIVATE}"}}',  # no space after the verb
        f'USE ( "notes.add" {{"text": "{PRIVATE}"}} )',
    ],
)
def test_tool_arguments_are_masked_in_every_spelling_the_grammar_takes(text):
    from skydive.control.grammar import parse_line

    assert getattr(parse_line(text), "verb", None) == "use" or text.startswith("USE")
    out = mask_tool_args(text)
    assert PRIVATE not in out and TOOL_ARGS_PLACEHOLDER in out
