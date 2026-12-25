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

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from skydive.agent.config import RunResult
from skydive.control.grammar import Command
from skydive.policy.action import KINDS, NON_INPUT
from skydive.policy.redaction import redact
from skydive.system.clock import ActionTiming
from skydive.system.telemetry import mask_inputs, scrub

# done: verified (or not checked, as configured); asked: the model put a
# question to the user; the rest did not finish.
ENDINGS = ("done", "asked", "unverified", "max_turns", "timeout", "stopped", "stuck", "error")
MAX_REASON = 300
MAX_LINES = 200  # receipt lines kept; a longer run says how many were left out
MAX_LINE = 200


def planned_action(timings: Sequence[ActionTiming]) -> bool:
    """Did the run plan a line that acts on an app (input, open, copy, a tool),
    not only answers, speech, drawings and waits?"""
    return any(KINDS.get(t.command.split(" ", 1)[0], NON_INPUT) != NON_INPUT for t in timings)


def sentence(text: str) -> str:
    """`text` with its first letter capitalized: an ending reason reads on
    its own in the overlay and after the app's status word in History. A
    first word that is not plain letters (an id like "openai-compatible")
    stays as it is."""
    first = text.split(" ", 1)[0]
    return text[:1].upper() + text[1:] if first.isalpha() and first.islower() else text


def dry_run_ending(planned: str = "", guide: bool = False) -> str:
    """A dry run (or a Guide run) that planned actions: nothing was done,
    and what it would have done."""
    what = f" (planned: {planned.strip().rstrip('.')})" if planned.strip() else ""
    mode = "Guide mode" if guide else "Dry Run"
    return f"{mode}, nothing was done{what}. Choose Background or Drive to act."[:MAX_REASON]


def ending_reason(result: RunResult, dry_run: bool = False, guide: bool = False) -> str:
    """The run's ending in plain words, with the error when there is one
    (secrets redacted), at most 300 characters. The apps show it after their
    own status word ("Stopped: ..."), so it never repeats one.

    A dry run that planned actions says so: the model's summary ("Opened
    Google Chrome") is what it would have done, and nothing was. So does a
    Guide run: Guide refuses every line that acts."""
    reason = redact(result.error or "").strip()
    summary = redact(result.summary or "").strip()
    status = result.status
    if status == "done" and (dry_run or guide) and planned_action(result.timings):
        text = dry_run_ending(summary if summary != "done" else "", guide=guide and not dry_run)
    elif status == "done":
        text = summary if summary and summary != "done" else "Done"
    elif status == "asked":
        text = summary or "Waiting for your answer"
    elif status == "error":
        text = reason or "Failed"
    elif status == "max_turns":
        text = f"Used all {result.turns} turns without finishing"
    elif status == "timeout":
        text = "Hit the time limit"
    elif status == "stuck":
        text = reason or "Kept repeating the same actions"
    elif status == "stopped":
        text = summary if summary and summary != "stopped" else "Stopped"
    else:
        text = reason or "Could not confirm it finished"
    return sentence(text)[:MAX_REASON]


# Client refusals (spec x-client-errors) in plain words, for a task that
# stops on one. `bad_command` has words only for when the client gave no
# reason: its own reason, made safe, says more (refusal_detail).
CLIENT_REFUSALS = {
    "never_touch": "it would reach a never-touch app",
    "off_target_app": "it is outside the shared app",
    "off_target_window": "it is outside the shared window",
    "off_target_element": "that control is outside the shared app",
    "no_target_app": "no app had focus",
    "no_frame_mapping": "the click could not be placed on the screen",
    "element_disabled": "that control is disabled",
    "stale_target": "the screen changed first",
    "bad_command": "the app could not read it",
    "open_not_found": "no app or folder by that name",
    "open_scheme_refused": "only web and mailto links open",
    "open_invalid_url": "the link or mail address is not valid",
    "guide_mode": "Guide mode never acts",
    "secure_field": "the focused field is a password field",
    "rich_text_unreachable": "that formatted text editor cannot be typed into in the background",
}
# The reasons the Windows and Linux clients (and the brain) give after
# `bad_command:` for what macOS has a code of its own for, or says better
# in other words. Keys are lower case, without a final period.
GUIDE_NEVER_ACTS = CLIENT_REFUSALS["guide_mode"]
NO_DRIVE = "Drive mode is not turned on for this session"
MODIFIER_HELD = "a modifier key was held down"
BAD_COMMAND_REASONS = {
    "guide mode never acts": GUIDE_NEVER_ACTS,
    "this mode posts nothing": "this mode never acts on apps",
    "nothing is posted in this mode": "this mode never acts on apps",
    "drive needs consent": NO_DRIVE,
    "drive mode was not set up for this session": NO_DRIVE,
    "stopped by the user": "you stopped it",
    "interrupted by the user": "you stopped it",
    "wait cancelled by the brain": "the wait was cancelled",
    "this client cannot open apps or folders yet": "SkyDive cannot open apps or folders on this computer yet",
    "shortcuts with modifiers need drive mode on windows": "shortcuts need Drive mode on Windows",
    "release shift, ctrl, alt and win before skydive types": MODIFIER_HELD,
    "the user holds a modifier key": MODIFIER_HELD,
    "unparsed": CLIENT_REFUSALS["bad_command"],
}
MAX_REFUSAL_LINE = 80
MAX_REFUSAL_WHY = 160
# A quoted piece of a client's reason: for a line that types, it can be the
# typed text, or a character of it ("key 'é' is not on the layout").
_QUOTED = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")


def refusal_detail(cmd: Command, detail: str) -> str:
    """A client's reason, safe to show the user: secrets redacted, typed text
    masked (and, for a line that types, every quoted piece of the reason),
    on one line and capped."""
    text = redact(detail)
    if cmd.verb == "type" and isinstance(typed := getattr(cmd, "args", {}).get("text"), str) and typed:
        text = text.replace(typed, "[typed text]")
        text = _QUOTED.sub("[typed text]", text)
    text = " ".join(mask_inputs(text).split())
    if len(text) > MAX_REFUSAL_WHY:
        text = text[: MAX_REFUSAL_WHY - 1].rstrip() + "…"
    return text


def stop_reason(cmd: Command, extra: dict[str, Any]) -> str:
    """Why a refused or failed line ended the task, in the user's words: the
    task's ending reason (capitalized by ending_reason). It names the safety policy's
    reason (a never-touch app, the app policy, a wrong recipient) or the
    client's refusal in plain words, never a generic "command failed or
    denied". Typed text is masked."""
    line = mask_inputs(cmd.as_written)[:MAX_REFUSAL_LINE]
    if extra.get("approved") is False:
        return f"you declined {line}"
    if extra.get("not_meant"):
        return f"you said {line} was not what you meant"
    if err := extra.get("error"):
        code, _, detail = str(err).partition(":")
        code, detail = code.strip(), detail.strip()
        if code == "bad_command" and detail:
            said = BAD_COMMAND_REASONS.get(detail.lower().rstrip(".")) or refusal_detail(cmd, detail)
            return f"{line} did not run: {said}"
        if words := CLIENT_REFUSALS.get(code):
            return f"{line} did not run: {words}"
        if code == "denied" and detail:
            return f"the safety check blocked {line} ({detail[:MAX_REFUSAL_WHY]})"
        return f"{line} did not run ({refusal_detail(cmd, str(err))})"
    why = str(extra.get("reason") or "").strip()
    # The never-touch check names the verb itself for `open` ("open: '1Password' is ...").
    why = why.removeprefix(f"{cmd.verb}: ").strip()
    return f"the safety check blocked {line}" + (f" ({why[:MAX_REFUSAL_WHY]})" if why else "")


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
        if isinstance(written := t.extra.get("written"), str):
            # What ran is `line` (a click snapped to `press #N`); the model wrote this.
            entry["written"] = written[:MAX_LINE]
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
    pictures: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The run's receipt as plain JSON values, scrubbed. `pictures`: the
    ids of the before and after pictures (P-25, storage/pictures.py) and
    why any was not kept, when they are on. They stay on this machine:
    the client's copy (task.receipt) leaves them out."""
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
    if pictures is not None:
        receipt["pictures"] = pictures
    scrubbed: dict[str, Any] = scrub(receipt)
    return scrubbed


def receipt_text(receipt: dict[str, Any], pictures_dir: str | Path | None = None) -> str:
    """A few lines for a terminal: the ending, then each line and its result.
    With `pictures_dir`, each picture says whether its file is there: a
    missing or damaged one is named, never an error."""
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
    if isinstance(shots := receipt.get("pictures"), dict):
        out.append(
            "  pictures: " + ", ".join(_picture_line(shots, which, pictures_dir) for which in ("before", "after"))
        )
    return "\n".join(out)


def _picture_line(shots: dict[str, Any], which: str, directory: str | Path | None) -> str:
    from skydive.storage import pictures

    picture_id = shots.get(which)
    if not isinstance(picture_id, str) or not picture_id:
        why = shots.get("not_kept", {}).get(which) if isinstance(shots.get("not_kept"), dict) else None
        return f"{which}: not kept" + (f" ({why})" if isinstance(why, str) and why else "")
    if directory is None:
        return f"{which}: {picture_id}"
    state = pictures.status(directory, picture_id)
    return f"{which}: {Path(directory) / picture_id}" if state == "ok" else f"{which}: {state}"
