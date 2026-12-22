"""Keeping long tasks inside the model's context window (M8, T8.6; upstream #136).

SkyDive's planner prompt does not grow as a transcript: each turn sends the
system prompt and one context message. What grows is what the context
carries: the confirmed lines, notes and feedback, of which it showed only
the newest few, so older steps were simply forgotten.

- Older confirmed lines fold into one progress line ("Earlier steps
  (1-30): 24 ran, 3 denied, ...") and older notes into one line, instead of
  being dropped. Feedback past the shown window waits for the next turn
  (the newest FEEDBACK_CARRY entries of it). The task list is untouched.
- Each turn's prompt size is estimated (text characters / 4, plus a rough
  per-image figure) and logged with the tokens the provider reports. Once a
  provider has reported a size, later estimates for it are scaled by the
  reported/estimated ratio of its last turn (P-18), clamped to 0.25-4.
- Past `compact_at` of the model's window (the config, the adapter, or the
  cached public catalog), the prompt sheds in order: older frames, half the
  element rows, then shorter windows of confirmed lines and feedback. Each
  step is logged.

Deterministic, no extra model call (D-022): nothing new leaves the machine,
and a summary cannot invent a step. Typed text is masked in the progress
line.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from skydive.system.types import Frame

CONFIRMED_SHOWN = 12
FEEDBACK_SHOWN = 6
# Feedback entries past the shown window that wait for the next turn (the newest of them).
FEEDBACK_CARRY = 12
NOTES_SHOWN = 5
MAX_EARLIER_NOTES = 600  # characters of older notes kept in one line
MIN_ELEMENT_BUDGET = 20
CHARS_PER_TOKEN = 4  # a rough average for English text and command lines
PIXELS_PER_TOKEN = 750  # a rough figure for a screenshot; vendors count differently

# The outcome the dispatcher appended: "(ok)", "(denied: ... (not confirmed))", ...
_OUTCOME = re.compile(r"\((ok|denied|refused|skipped|error)\b")
_OPENED = re.compile(r'^open\s+"([^"]{1,60})"')


# How far one reported size may move the estimate (P-18): a provider that
# reports nonsense (0, or a cached-prompt discount) cannot make it absurd.
MIN_RATIO, MAX_RATIO = 0.25, 4.0


def calibration(reported: int | None, estimated: int) -> float | None:
    """The provider's reported input tokens over our estimate for the same
    prompt, clamped; None when either is missing."""
    if not isinstance(reported, int) or isinstance(reported, bool) or reported <= 0 or estimated <= 0:
        return None
    return min(MAX_RATIO, max(MIN_RATIO, reported / estimated))


def estimate_tokens(text_chars: int, images: Sequence[Frame] = ()) -> int:
    """A rough prompt size: text characters / 4, plus width x height / 750 per image."""
    return math.ceil(text_chars / CHARS_PER_TOKEN) + sum(
        math.ceil(max(0, f.width) * max(0, f.height) / PIXELS_PER_TOKEN) for f in images
    )


def progress_line(older: Sequence[str]) -> str:
    """Confirmed lines that no longer fit the prompt, as one line: how many
    ran and how many did not, the apps opened, and the last problem."""
    if not older:
        return ""
    counts: dict[str, int] = {}
    opened: list[str] = []
    problem = ""
    for entry in older:
        found = _OUTCOME.findall(entry)
        outcome = found[-1] if found else "ok"
        word = {"ok": "ran", "error": "failed"}.get(outcome, outcome)
        counts[word] = counts.get(word, 0) + 1
        if outcome != "ok":
            problem = entry
        if (o := _OPENED.match(entry)) and outcome == "ok" and o.group(1) not in opened:
            opened.append(o.group(1))
    order = ["ran", "denied", "refused", "skipped", "failed"]
    parts = [f"{counts[w]} {w}" for w in order if counts.get(w)]
    line = f"Earlier steps (1-{len(older)}, summarized): " + ", ".join(parts)
    if opened:
        line += "; opened " + ", ".join(f'"{a}"' for a in opened[-5:])
    if problem:
        # Imported here: telemetry imports the policy package, which the prompts must not need.
        from skydive.system.telemetry import mask_inputs

        line += f"; last problem: {mask_inputs(problem)[:160]}"
    return line


def earlier_notes(notes: Sequence[str], shown: int = NOTES_SHOWN) -> str:
    """Notes older than the newest `shown`, newest first, in one capped line."""
    older = list(notes[:-shown]) if len(notes) > shown else []
    if not older:
        return ""
    kept: list[str] = []
    size = 0
    for note in reversed(older):
        if size + len(note) > MAX_EARLIER_NOTES:
            break
        kept.append(note)
        size += len(note) + 3
    left = len(older) - len(kept)
    return "Earlier notes (newest first): " + " | ".join(kept) + (f" | ({left} older not shown)" if left else "")


@dataclass(frozen=True)
class Budget:
    """What one turn's prompt carries."""

    frames: int
    element_budget: int  # 0: every row
    confirmed: int = CONFIRMED_SHOWN
    feedback: int = FEEDBACK_SHOWN
    steps: tuple[str, ...] = field(default=())

    def shrunk(self) -> Budget | None:
        """The next smaller budget, or None when nothing more can go."""
        if self.frames > 1:
            return replace(self, frames=1, steps=self.steps + ("history frames dropped",))
        if self.element_budget == 0 or self.element_budget > MIN_ELEMENT_BUDGET:
            rows = (
                2 * MIN_ELEMENT_BUDGET
                if self.element_budget == 0
                else max(MIN_ELEMENT_BUDGET, self.element_budget // 2)
            )
            return replace(self, element_budget=rows, steps=self.steps + (f"element rows cut to {rows}",))
        if self.confirmed > CONFIRMED_SHOWN // 2:
            return replace(
                self,
                confirmed=CONFIRMED_SHOWN // 2,
                feedback=FEEDBACK_SHOWN // 2,
                steps=self.steps + ("fewer confirmed lines and feedback",),
            )
        return None
