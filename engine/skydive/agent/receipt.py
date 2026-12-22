"""How a run ended, in plain words, and its receipt (T8.2).

Every run ends in one of ENDINGS, each with its own reason (#96: a failed
model call, the turn limit and the time limit no longer all read "Task
ended without verification").

The receipt says what happened, for a user who was not watching and for a
bug report: the request, the mode, how it ended and why, each line with
the policy's verdict and what came of it, the confirmations, and the done
check. It is built from what the run already recorded. Every string passes
through `scrub`, so typed text is masked and secrets are redacted, the
same rule as the run log that keeps it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from skydive.agent.config import RunResult
from skydive.policy.redaction import redact
from skydive.system.clock import ActionTiming
from skydive.system.telemetry import scrub

# done: verified (or not checked, as configured); asked: the model put a
# question to the user; the rest did not finish.
ENDINGS = ("done", "asked", "unverified", "max_turns", "timeout", "stopped", "stuck", "error")
MAX_REASON = 300
MAX_LINES = 200  # receipt lines kept; a longer run says how many were left out
MAX_LINE = 200


def ending_reason(result: RunResult) -> str:
    """The run's ending in plain words, with the error when there is one
    (secrets redacted), at most 300 characters."""
    reason = redact(result.error or "").strip()
    summary = redact(result.summary or "").strip()
    status = result.status
    if status == "done":
        text = "Done" + (f": {summary}" if summary and summary != "done" else "")
    elif status == "asked":
        text = "Waiting for your answer" + (f": {summary}" if summary else "")
    elif status == "error":
        text = "Task failed" + (f": {reason}" if reason else "")
    elif status == "max_turns":
        text = f"Stopped after {result.turns} turns without finishing"
    elif status == "timeout":
        text = "Task exceeded its time limit"
    elif status == "stuck":
        text = "Stopped: " + (reason or "the same actions kept repeating")
    elif status == "stopped":
        text = "Task stopped" + (f": {summary}" if summary and summary != "stopped" else "")
    else:
        text = "Task ended without verification" + (f": {reason}" if reason else "")
    return text[:MAX_REASON]


def line_result(t: ActionTiming) -> str:
    """What came of one line: ok, denied (with the policy's reason), skipped
    or an error."""
    extra = t.extra
    if err := extra.get("error"):
        return f"error: {err}"
    if extra.get("repeat_skipped"):
        return "skipped: repeated"
    if skipped := extra.get("skipped"):
        return f"skipped: {skipped}"
    if extra.get("verdict") == "deny":
        why = extra.get("reason")
        return f"denied: {why}" if why else "denied"
    return "ok"


def receipt_lines(timings: Sequence[ActionTiming]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in timings[:MAX_LINES]:
        entry: dict[str, Any] = {
            "turn": t.turn,
            "line": t.command[:MAX_LINE],
            "verdict": t.extra.get("verdict", "none"),
            "result": line_result(t)[:MAX_LINE],
        }
        if (approved := t.extra.get("approved")) is not None:
            entry["asked"], entry["approved"] = True, bool(approved)
        out.append(entry)
    return out


def build_receipt(
    result: RunResult,
    *,
    request: str,
    mode: str,
    planner: str,
    done_threshold: float | None,
    evidence: Sequence[str] = (),
) -> dict[str, Any]:
    """The run's receipt as plain JSON values, scrubbed."""
    lines = receipt_lines(result.timings)
    asked = [entry for entry in lines if entry.get("asked")]
    done_check = None
    if result.verified_p is not None:
        done_check = {
            "p": round(result.verified_p, 3),
            "threshold": done_threshold,
            "expected": result.summary[:MAX_REASON],
        }
    receipt = {
        "request": request[:MAX_REASON],
        "mode": mode,
        "planner": planner,
        "status": result.status,
        "reason": result.reason or ending_reason(result),
        "turns": result.turns,
        "commands": result.commands,
        "lines": lines,
        "lines_left_out": max(0, len(result.timings) - MAX_LINES),
        "confirmations": {"asked": len(asked), "approved": sum(1 for e in asked if e["approved"])},
        "done_check": done_check,
        "evidence": [e[:MAX_REASON] for e in evidence],
    }
    scrubbed: dict[str, Any] = scrub(receipt)
    return scrubbed


def receipt_text(receipt: dict[str, Any]) -> str:
    """A few lines for a terminal: the ending, then each line and its result."""
    out = [f"receipt: {receipt['status']}: {receipt['reason']}"]
    for entry in receipt["lines"]:
        asked = ""
        if entry.get("asked"):
            asked = " (you approved)" if entry["approved"] else " (you declined)"
        out.append(f"  turn {entry['turn']}: {entry['line']} -> {entry['result']}{asked}")
    if receipt["lines_left_out"]:
        out.append(f"  ... {receipt['lines_left_out']} more lines in the run log")
    if dc := receipt["done_check"]:
        out.append(f"  done check: p={dc['p']} (threshold {dc['threshold']})")
    for e in receipt["evidence"]:
        out.append(f"  evidence: {e}")
    return "\n".join(out)
