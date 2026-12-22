"""The brain's Recovery role (T4.2)."""

from __future__ import annotations

from skydive.agent.config import (
    RunResult,
)
from skydive.agent.state import BrainState
from skydive.control.grammar import (
    Command,
)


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

    def _after_repeat(self, changes0: int | None, result: RunResult) -> bool:
        """After a turn: update the repeat streak, warn on the first repeat.
        True when the turn only tried to repeat itself again (every action
        was skipped): the run is stuck. A repeat counts only when the screen
        did not change during the turn: the same click on a wizard's Next, or
        the same scroll down a page, that keeps changing the screen is making
        progress, not stuck."""
        acts = self._turn_actions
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
        if len(self._repeat_blocked) == len(acts):
            result.status = "stuck"
            result.error = ("skipped a third attempt at the same actions: " + "; ".join(self._repeat_blocked))[:300]
            return True
        if self._repeat_streak == 1:
            self.feedback.append(
                "You wrote exactly the same actions as last turn: " + "; ".join(acts) + ". They did not finish "
                "the task. Do something different, or say what is blocking you. The same actions again will be "
                "skipped."
            )
        return False
