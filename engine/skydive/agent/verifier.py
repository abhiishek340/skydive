"""The brain's Verifier role (T4.2)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence

from skydive.agent.config import SCREEN_QUIET_S
from skydive.agent.state import BrainState
from skydive.models.deciders import base as dq
from skydive.policy.gate import TEXT_VERBS, decider_sees_screen
from skydive.policy.redaction import error_text
from skydive.system.types import Frame


class Verifier(BrainState):
    """Whether the screen shows the work: settling after an action, small
    changes, and the step_done checks."""

    async def _decide(
        self, questions: list[dq.Question], *, text: str, images: Sequence[Frame] = ()
    ) -> list[dq.Answer] | None:
        if self.decider is None:
            return None
        t0 = time.perf_counter()
        try:
            answers = await asyncio.wait_for(self.decider.decide(questions, text=text, images=list(images)), 8.0)
        except Exception as exc:
            self.print(f"decide {','.join(q.name for q in questions)} failed: {error_text(exc, 160)}")
            self._log("decision_error", questions=[q.name for q in questions], error=error_text(exc, 300))
            return None
        ms = (time.perf_counter() - t0) * 1000
        self._log(
            "decision",
            backend=getattr(self.decider, "name", ""),
            ms=round(ms, 1),
            answers=[{k: v for k, v in a.__dict__.items() if v is not None} for a in answers],
        )
        return answers

    def _small_change(self, f: Frame, base: Frame | None = None) -> bool:
        """True when the client says only a small region changed ([] = none).

        Never small when, compared with `base`, a window appeared or closed
        (the client's window count) or the captured area changed size: a
        dialog or sheet matters however few pixels it covers."""
        if base is not None and (
            f.meta.get("windows") != base.meta.get("windows") or (f.width, f.height) != (base.width, base.height)
        ):
            return False
        rect = f.meta.get("changed_rect")
        if not isinstance(rect, list):
            return False
        if not rect:
            return True
        if len(rect) != 4:
            return False
        return rect[2] * rect[3] < self.cfg.replan_min_area * f.width * f.height

    async def _settle(self) -> bool:
        """Wait (bounded) until the screen shows a reaction to our last action.
        True when a click or a Return since the last settle changed nothing on
        screen: the model is told, and a done written after it
        is not taken as done.

        A client's frame can reach the brain before the action's
        acknowledgement; when the client says when it posted the input and
        when each frame was captured, that frame counts (ring.shows_after).

        How long it waits (_settle_wait): nothing when no line since the last
        settle could change the screen (it already waited for the older
        ones); ax_response_timeout_s when the app confirmed every such line
        through accessibility, so only the pixels lag; app_response_timeout_s
        otherwise, where the screen is the only sign the input landed. A
        confirmed line is never reported as changing nothing."""
        no_change = False
        wait, self._settle_wait = self._settle_wait, None
        if not self.cfg.dry_run and self._last_dispatch_t is not None:
            if wait is not None:
                client_t = self._last_posted_client_t
                timeout = self.cfg.app_response_timeout_s
                if wait == "ax":
                    timeout = min(timeout, self.cfg.ax_response_timeout_s)
                t0 = time.perf_counter()
                changed = await self.ring.wait_change_after(self._last_dispatch_t, timeout, client_t=client_t)
                last = self._last_mutating_cmd
                if changed is not None and last is not None and last.verb in TEXT_VERBS:
                    # Typed text draws over several frames: the next turn
                    # sees it drawn, not its first characters (seen live: a
                    # half-drawn word read as failed typing, typed again).
                    left = timeout - (time.perf_counter() - t0)
                    await self.ring.wait_quiet(SCREEN_QUIET_S, max(0.0, left))
                self._log(
                    "settle",
                    wait=wait,
                    timeout_ms=round(timeout * 1000),
                    waited_ms=round((time.perf_counter() - t0) * 1000, 1),
                    changed=changed is not None,
                )
                moved = self._moved_since_mutation(client_t)
                cmd = self._last_mutating_cmd
                if changed is None and not moved and cmd is not None and not self._last_mutating_confirmed:
                    if cmd.verb == "press" and "return" in cmd.args.get("keys", []):
                        no_change = True
                        self.feedback.append(
                            f"No visible screen change after {cmd.as_written}. "
                            "In web browsers or background mode, Return may not submit the form: "
                            "try clicking the Search or Submit button or focusing the field first."
                        )
                    elif cmd.verb in ("click", "double", "el_press"):
                        no_change = True
                        self.feedback.append(
                            f"No visible screen change after {cmd.as_written}. "
                            "Verify the target position or try a different control."
                        )
            self._last_mutating_cmd = None
            self._last_mutating_confirmed = False
        return no_change

    def _moved_since_mutation(self, client_t: float | None) -> bool:
        """The ring counted a changed frame since the last click or Return.
        Counted, not timed: a coarse clock (Windows) can stamp the frame that
        shows the change with the input's own time, and a client's frame can
        arrive before the input's acknowledgement.

        With the client's post time (the same client clock as each frame's
        `captured`, as in ring.shows_after), a changed frame captured before
        the input does not count, even when it arrived after the input was
        sent; one captured at the input's own time does."""
        c0 = self._changes_at_mutation
        changes = self.ring.changes
        if c0 is None or changes <= c0:
            return False
        if client_t is None or self._seq_at_mutation is None:
            return True
        new = [f for f in self.ring.latest(1 << 16) if f.changed and f.seq > self._seq_at_mutation]
        if len(new) < changes - c0:
            return True  # some fell out of the ring: their capture time is unknown
        for f in new:
            cap = f.meta.get("captured")
            if not isinstance(cap, (int, float)) or isinstance(cap, bool) or cap >= client_t:
                return True
        return False

    async def _early_done(self) -> float | None:
        """step_done about the whole task on the settled frame."""
        frame = self.ring.newest()
        if frame is None:
            return None
        if self._app_check():
            return 0.0
        answers = await self._decide(
            [dq.step_done()],
            text=f"Task: {self.task}\nExpected effect: everything the task asks for is complete."
            + self._expected_evidence()
            + await self._app_state(frame),
            images=[frame],
        )
        if not answers or answers[0].probability is None:
            return None
        self.print(f"early step_done p={answers[0].probability:.2f} ({answers[0].latency_ms:.0f} ms)")
        return answers[0].probability

    def _no_screen_verdict(self) -> str:
        """Why the done check has no verdict, in plain words: nothing that
        can look at the screen is set up (the offline checker, a text-only
        model), or the model checker was asked and gave no answer."""
        if not decider_sees_screen(self.decider):
            return "no safety model that can see the screen is set up, so SkyDive could not check it"
        return "the safety model gave no answer about the screen"

    async def _verify_done(self, summary: str) -> float | None:
        # The caller settled: the done turn may have acted, judge the frame that shows it.
        if why := self._app_check():
            self.print(f"done refused: {why}")
            self._log("done_check", ok=False, reason=why)
            self.feedback.append(f"You wrote done, but {why}. Check the screen and continue, or say what went wrong.")
            return 0.0
        frame = self.ring.newest()
        if frame is None:
            return None
        answers = await self._decide(
            [dq.step_done()],
            text=f"Task: {self.task}\nExpected effect: {summary}"
            + self._expected_evidence()
            + await self._app_state(frame),
            images=[frame],
        )
        if not answers or answers[0].probability is None:
            return None
        p = answers[0].probability
        self.print(f"step_done p={p:.2f} ({answers[0].backend}, {answers[0].latency_ms:.0f} ms)")
        if self.sent_to:
            self._log("evidence_check", sent_to=self.sent_to, p=round(p, 3))
        return p

    def _expected_evidence(self) -> str:
        """After a checked send (T8.3), what the screen should show, rather
        than a generic question (upstream #131)."""
        if not self.sent_to:
            return ""
        return (
            f"\nExpected evidence: the message or item was sent to {self.sent_to!r}: it shows in the conversation "
            f"with {self.sent_to!r} (or in the sent items addressed to them), not in someone else's."
        )
