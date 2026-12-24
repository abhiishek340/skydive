"""The brain's Recovery role (T4.2)."""

from __future__ import annotations

import re

from skydive.agent.config import (
    RunResult,
)
from skydive.agent.receipt import CLIENT_REFUSALS
from skydive.agent.state import BrainState
from skydive.control.grammar import (
    Command,
)

_SCROLL = re.compile(r"^scroll\s+-?\d+\s+-?\d+\s+(-?\d+)\s+(-?\d+)\s*$")
# Turns of scrolls in alternating directions before the model is told.
BACK_AND_FORTH_TURNS = 4
# Wait-only turns in a row, with the screen unchanged, before the model is
# told nothing is loading (Recovery._waited_on_a_still_screen).
STILL_WAIT_TURNS = 2
STILL_WAIT_HINT = (
    "You have waited for several turns and the screen did not change: nothing is loading. Act on what is "
    "shown now, or answer from it."
)
BACK_AND_FORTH_HINT = (
    "You have scrolled back and forth for several turns. Write what you have already found as note lines, "
    "then answer or finish; scroll only toward something you have not seen yet."
)


def scroll_direction(actions: list[str]) -> int:
    """The turn's net scroll direction: 1 (down or right), -1, or 0 when it
    did not scroll."""
    total = 0
    for line in actions:
        if m := _SCROLL.match(line.strip()):
            dx, dy = int(m.group(1)), int(m.group(2))
            total += dy if dy else dx
    return (total > 0) - (total < 0)


def refusal_words(code: str) -> str:
    """A client's refusal code in plain words (agent/receipt.py), or the code."""
    return CLIENT_REFUSALS.get(code, code.replace("_", " "))


class Recovery(BrainState):
    """Interrupts and the repeated-step guard."""

    def interrupt(self, reason: str = "user input") -> None:
        """Stop the current turn. The input monitor calls it (from any
        thread) with a reason starting "user" when the user takes over; the
        engine calls it with its own reason ("needs_replan", "command
        rejected"), whose feedback says why (B-P7). A user takeover wins."""
        if not self._user_interrupted:
            self._user_interrupted = reason.startswith("user")
        self.interrupted.set()
        self._log("interrupt", reason=reason)

    def _taken_over(self) -> bool:
        """The user took over since the turn's last check (and it is not handled yet)."""
        return self.interrupted.is_set() and self._user_interrupted

    def _forget_planned_focus(self) -> None:
        """After a takeover the user may have clicked anywhere: the field a
        dropped turn planned to type in is forgotten, and so are focus
        reports from before the takeover. The next Space, Return or spaced
        text is judged by what the client reports after it, or asks
        (based on upstream PR #495 by @Theskr142). The pointer the dropped
        turn planned is forgotten too: the user may have moved it, and a
        later `hold mouse` would record a press point it is not at."""
        self.input.focus = None
        self.input.pointer_at = None
        self._note_focus_moved()

    def _repeats(self, cmd: Command) -> bool:
        """Record an action line; True when it should not run: the last two
        turns ran these same actions and this turn is starting a third copy."""
        i = len(self._turn_actions)
        self._turn_actions.append(cmd.as_written)
        return self._repeat_streak >= 1 and self._turn_actions == self._prev_actions[: i + 1]

    def _fails_again(self, cmd: Command) -> str:
        """Why an action line should not run because it already failed the
        same way in each of the last two turns that acted (the repeat streak
        of failures), else "". Unlike `_repeats` this holds however much the
        screen moved: a refused line posts nothing, so trying it a third time
        only uses a turn."""
        prev = self._prev_failure
        if self._fail_streak < 1 or prev is None or cmd.as_written != prev[0]:
            return ""
        self._failed_again = prev
        return f"it failed the same way in the last two turns ({refusal_words(prev[1])})"

    def _after_repeat(self, changes0: int | None, result: RunResult) -> bool:
        """After a turn: update the repeat streak, warn on the first repeat.
        True when the turn only tried to repeat itself again (every action
        was skipped): the run is stuck. A repeat counts only when the screen
        did not change during the turn: the same click on a wizard's Next, or
        the same scroll down a page, that keeps changing the screen is making
        progress, not stuck."""
        acts = self._turn_actions
        self._waited_on_a_still_screen(changes0)
        if not acts:
            return False  # a turn without actions (say, wait) neither repeats nor resets
        # Counted, not timed: a changed frame pushed during the turn can carry
        # the same clock reading as the turn's start where the clock is coarse.
        moved = changes0 is not None and self.ring.changes > changes0
        if acts == self._prev_actions and not moved:
            self._repeat_streak += 1
        else:
            self._repeat_streak = 0
        self._prev_actions = list(acts)
        # The same line failing the same way as last turn counts even when
        # the screen moved: the client refused it each time (stale_target on
        # a page that never stops moving), and nothing ran.
        failure = self._turn_failure
        self._fail_streak = self._fail_streak + 1 if failure is not None and failure == self._prev_failure else 0
        self._prev_failure = failure
        if len(self._repeat_blocked) == len(acts):
            result.status = "stuck"
            if (failed := self._failed_again) is not None:
                line = "type [redacted]" if failed[0].startswith("type ") else failed[0]
                result.error = f"the same step kept failing: {line} ({refusal_words(failed[1])})"[:300]
            else:
                result.error = ("the same actions kept repeating: " + "; ".join(self._repeat_blocked))[:300]
            return True
        self._failed_again = None
        if self._fail_streak == 1 and failure is not None:
            self.feedback.append(
                f"{failure[0]} failed the same way twice ({refusal_words(failure[1])}). Do not write it again: it "
                "will be skipped. Reach that control another way: its #N from the element list, or the "
                "keyboard (Tab to it, or a shortcut that focuses it). Or say what is blocking you."
            )
        self._scrolled_back_and_forth(acts)
        if self._repeat_streak == 1:
            self.feedback.append(
                "You wrote exactly the same actions as last turn: " + "; ".join(acts) + ". They did not finish "
                "the task. Do something different, or say what is blocking you. The same actions again will be "
                "skipped."
            )
        return False

    def _waited_on_a_still_screen(self, changes0: int | None) -> None:
        """Seen live on Google Flights: `wait 5000` for five turns while the
        element list stayed the same; the results were already on screen.
        After STILL_WAIT_TURNS wait-only turns with no change the model is
        told once that nothing is loading."""
        moved = changes0 is not None and self.ring.changes > changes0
        if self._turn_verbs == {"wait"} and not moved:
            self._still_waits += 1
        else:
            self._still_waits = 0
        if self._still_waits >= STILL_WAIT_TURNS and not self._still_wait_hinted:
            self._still_wait_hinted = True
            self.feedback.append(STILL_WAIT_HINT)
            self._log("hint", kind="still_wait", turns=self._still_waits)

    def _scrolled_back_and_forth(self, acts: list[str]) -> None:
        """Tell the model, once, when its last turns scrolled in alternating
        directions (seen live in Finder: top, bottom, top again for seven
        turns, noting nothing). A turn without a scroll breaks the streak."""
        self._scroll_turns.append(scroll_direction(acts))
        last = self._scroll_turns[-BACK_AND_FORTH_TURNS:]
        if self._scroll_hinted or len(last) < BACK_AND_FORTH_TURNS or 0 in last:
            return
        if all(a == -b for a, b in zip(last, last[1:], strict=False)):
            self._scroll_hinted = True
            self.feedback.append(BACK_AND_FORTH_HINT)
