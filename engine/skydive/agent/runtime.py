"""The planner loop.

Per turn: take the newest frame, build context, stream the model, parse each
complete line and push it onto a dispatch queue while the model keeps
writing. A single dispatcher task runs safety -> executor in order. After the
stream ends, wait for the screen to react, then start the next turn with the
newest frame, held modifiers and confirmed commands.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from skydive.agent.config import (  # noqa: F401  (re-exported)
    DEICTIC,
    GLOBAL_COMBOS,
    LET_GO_TIMEOUT_S,
    BrainConfig,
    CommandSink,
    FrameSource,
    Printer,
    RunResult,
    _mono_to_session,
    global_shortcut,
    same_app,
    timing_table,
)
from skydive.agent.dispatcher import Dispatcher
from skydive.agent.observer import Observer
from skydive.agent.planner import Planner
from skydive.agent.rebase import Rebase
from skydive.agent.receipt import build_receipt, ending_reason
from skydive.agent.recovery import Recovery
from skydive.agent.verifier import Verifier
from skydive.models.costs import metering
from skydive.models.providers.base import failure_text
from skydive.storage import pictures
from skydive.system.clock import ActionTiming  # noqa: F401  (re-exported)
from skydive.system.types import Frame

# Words that ask SkyDive to report something back (English and Spanish, the
# request languages; agent/runtime.py's early step_done shortcut skips these).
_ASKS = re.compile(
    r"\?|\b(tell me|tell us|what|which|who|whose|when|where|why|how (many|much|tall|long|big|old|far|high)|"
    r"find out|look up|summari[sz]e|check (if|whether)|is there|are there|"
    r"let me know|dime|qu[eé]|cu[aá]l|cu[aá]nto|qui[eé]n|d[oó]nde|cu[aá]ndo|por qu[eé])\b",
    re.IGNORECASE,
)


def _answers(summary: str | None) -> bool:
    """A done line that says something, not just done."""
    text = (summary or "").strip().strip(".").lower()
    return len(text) > 3 and text not in ("done", "finished", "complete", "completed", "ok")


def asks_for_answer(task: str) -> bool:
    """The request asks for information back (a question, "tell me ..."), so
    it is done only when the planner says what it found."""
    return bool(_ASKS.search(task or ""))


EARLY_DONE = "Done (checked on the screen): "


def early_done_summary(task: str, limit: int = 160) -> str:
    """What a task the screen check ended before the model's next turn says:
    the request it did, in one line (the model wrote no summary of its own)."""
    text = " ".join(task.split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "\u2026"
    return EARLY_DONE + text


class Brain(Recovery, Observer, Rebase, Dispatcher, Planner, Verifier):
    """The planning loop. Its roles live in their own modules: Observer
    (what it sees), Planner (one turn), Dispatcher (running lines),
    Rebase (a delayed pixel line sent with the newest frame), Verifier
    (whether the screen shows the work) and Recovery (interrupts, repeats);
    the state they share is BrainState."""

    def add_utterance(self, text: str) -> None:
        """Final transcript. If the task started from a partial, upgrade it."""
        self.transcript.append(text)
        if self.task_from_partial and getattr(self, "task", None):
            self.task_from_partial = False
            if text.strip() != self.task.strip():
                self.feedback.append(f"The user finished speaking; full request: {text!r}")
                self.task = text

    # -------------------------------------------------------------------- run
    async def run(self, task: str) -> RunResult:
        """Run a task. Held keys and buttons are released however it ends,
        including a cancel (user stop, session closed) or an unexpected error."""
        try:
            # Decider calls made during the run are charged to this task (P-06).
            with metering(self.cost_meter, self.cost_task):
                result = await self._run(task)
                return self._seal(result, await self._keep_pictures(result))
        except BaseException:
            self._drop_before_picture()
            for w in self._watchers:
                w.cancel()
            self._watchers = []
            await self._let_go_bounded("run ended with an error or a cancel")
            self._release_all()
            raise

    def _release_all(self) -> None:
        """Let go of every held key and button. The gate forgets them too:
        the next turn would judge a plain key under them as a chord."""
        released = self.executor.release_all()
        self.gate.held.clear()  # in place: a session's gate shares its set
        if released:
            self.print(f"released held input: {' '.join(e.describe() for e in released)}")

    @property
    def mode(self) -> str:
        if self.cfg.guide:
            return "guide"
        if self.cfg.dry_run:
            return "dry-run"
        return "background" if self.cfg.background else "drive"

    def _drop_before_picture(self) -> None:
        if (judging := self._before_picture) is not None:
            judging.cancel()
        self._before_picture = None

    async def _keep_pictures(self, result: RunResult) -> dict[str, Any] | None:
        """The receipt's before and after pictures (P-25), or None when they
        are off. The after picture is the newest frame once the run ended,
        judged when its password-field report has had time to come; the
        before picture was taken by the first acting line (Dispatcher).
        Never raises for a picture: one that cannot be kept is named in
        `not_kept` with the reason. A run that hit its time limit or was
        stopped waits for nothing: a frame not yet cleared is not kept."""
        directory = self.cfg.pictures_dir
        if not directory:
            self._drop_before_picture()
            if off := self.cfg.pictures_off_reason:
                return {"before": None, "after": None, "not_kept": dict.fromkeys(pictures.WHICH, off)}
            return None
        judging, self._before_picture = self._before_picture, None
        out: dict[str, Any] = {"before": None, "after": None}
        if judging is None:
            return out  # nothing acted: nothing to show before or after
        hurry = result.status in ("timeout", "stopped") or self.killswitch.stopped
        newest = self.ring.newest()
        verdicts: dict[str, tuple[Frame | None, str | None]] = {}
        if hurry and not judging.done():
            judging.cancel()
            verdicts["before"] = (None, pictures.UNCHECKED)
        else:
            verdicts["before"] = await judging
        if newest is not None:
            verdicts["after"] = await self._judge_picture(newest, self._focus_may_be_secure(), wait=not hurry)
        frames: dict[str, bytes] = {}
        not_kept: dict[str, str] = {}
        for which, (frame, why) in verdicts.items():
            if why or frame is None:
                not_kept[which] = why or pictures.UNCHECKED
            else:
                frames[which] = frame.jpeg
        if frames:
            kept, failed = await asyncio.to_thread(
                pictures.keep,
                directory,
                frames,
                keep_days=self.cfg.pictures_keep_days,
                keep_mb=self.cfg.pictures_keep_mb,
            )
            out.update(kept)
            not_kept.update(failed)
        if not_kept:
            out["not_kept"] = {k: not_kept[k] for k in pictures.WHICH if k in not_kept}
        return out

    def _seal(self, result: RunResult, pictures_: dict[str, Any] | None = None) -> RunResult:
        """The run's ending in words and its receipt (T8.2), kept in the run log."""
        result.reason = ending_reason(result, dry_run=self.cfg.dry_run, guide=self.cfg.guide)
        lines = sorted([*result.timings, *self.not_run], key=lambda t: (t.turn, t.index))
        sealed = RunResult(**{**result.__dict__, "timings": lines})
        result.receipt = build_receipt(
            sealed,
            request=getattr(self, "task", ""),
            mode=self.mode,
            planner=getattr(self.provider, "name", ""),
            done_threshold=self.cfg.done_threshold if self.cfg.verify_done else None,
            evidence=self.receipt_evidence,
            pictures=pictures_,
        )
        self._log("receipt", **result.receipt)
        return result

    async def _run(self, task: str) -> RunResult:
        self.task = task
        self._drop_before_picture()  # each run takes its own (P-25)
        # Ask when unsure (T8.4) is about this request's "this" or "that": an
        # earlier task's uncertain target never carries over.
        self.unsure_target = None
        start = self.clock.now()
        if self.tasks.active() is None:
            if self.note_task_id is None:
                self.tasks.add(task, activate=True)
            else:
                # Another CLI job may have taken and released the active slot.
                self.tasks.activate(self.note_task_id)
        first = await self.ring.wait_first(timeout=5.0)
        if first is None:
            return RunResult("error", error="SkyDive cannot see the screen: check Screen Recording")
        if self.transcript:
            await self.ground_target(self.transcript[-1], first)
        else:
            await self.ground_target(task, first)
        result = RunResult("max_turns")
        turn = 0
        while turn < self.turn_limit:
            if self.killswitch.stopped:
                result.status = "stopped"
                result.summary = self.killswitch.reason or "stopped"
                break
            if self.clock.now() - start > self.cfg.max_seconds:
                result.status = "timeout"
                break
            if self.interrupted.is_set():
                await self._let_go_before_exit("interrupted")
                self._release_all()
                if self._user_interrupted:
                    self._forget_planned_focus()
                    self.print("interrupted: waiting for the user to be idle for 1.5 s")
                    while self.user_idle and self.user_idle() < 1.5 and not self.killswitch.stopped:
                        await asyncio.sleep(0.1)
                    self.feedback.append("The user interrupted; re-check the screen before acting.")
                # The engine's own interrupts already told the model why.
                self._user_interrupted = False
                self.interrupted.clear()
            turn += 1
            early = None
            threshold, hold = self.cfg.early_done_threshold, None
            if (
                self._turn_mutated
                and not self._refused_turn  # let the planner act on the refusal before judging completion
                and not self._turn_rejected  # nor on a rejected line
                and threshold is not None
                and self.decider is not None
                and not self.cfg.dry_run
                # A request for an answer ends with the planner's own words,
                # never by the screen check alone (seen live: "tell me how
                # tall it is" ended on the open article with no height).
                and not asks_for_answer(self.task)
            ):
                # Overlap: the planner starts on the same frame while step_done
                # judges it; the planner's commands wait for the answer.
                hold = self._hold = asyncio.Event()
                early = asyncio.create_task(self._early_done())
            self._turn_mutated = False
            self._inspected = self._showed = self._refused_turn = False
            self._turn_verbs = set()
            self._turn_cut = False
            self._turn_rejected = False
            self._turn_actions, self._repeat_blocked = [], []
            self._turn_failure = None
            changes0 = self.ring.changes
            self._taken_feedback, self._taken_images = None, []
            turn_task = asyncio.create_task(self._turn(turn))
            if early is not None and hold is not None and threshold is not None:
                try:
                    p = await early
                except BaseException:
                    turn_task.cancel()
                    await asyncio.gather(turn_task, return_exceptions=True)
                    raise
                # A stop or a takeover while step_done was judging wins over its
                # answer, high, low or missing: the held turn never acts (T8.1,
                # based on upstream PR #495 by @Theskr142).
                accept = p is not None and p >= threshold
                if accept or self.killswitch.stopped or self._taken_over():
                    turn_task.cancel()
                    await asyncio.gather(turn_task, return_exceptions=True)
                    self._hold = None
                    turn -= 1  # that planner turn was abandoned before it acted
                    # Checked again after the stream closed: a stop during the cleanup counts too.
                    if self.killswitch.stopped:
                        result.status, result.summary = "stopped", self.killswitch.reason or "stopped"
                        break
                    if self._taken_over():
                        self._log("done_claim_dropped", turn=turn + 1, p=p, reason="user takeover during step_done")
                        self._give_back_taken()  # the abandoned turn's feedback and zooms go to the next one
                        continue  # the loop's top waits for the user, then plans again
                    self._log("early_done", turn=turn + 1, p=p)
                    result.status, result.verified_p = "done", p
                    # Plain words for the user; the score is in the log (early_done).
                    # Seen live: the internal note itself shown as the answer.
                    result.summary = early_done_summary(self.task)
                    break
                hold.set()
                self._hold = None
            try:
                n, stopped = await turn_task
            except Exception as exc:
                # A failed model call in plain words (no key, rate limit,
                # unreachable, timed out), with its detail after it.
                result.status, result.error = "error", failure_text(exc)[:400]
                break
            result.commands += n
            if self.killswitch.stopped:  # also when a line stopped it after the stream ended
                result.status, result.summary = "stopped", self.killswitch.reason or "stopped"
                break
            # Narration before a rejected line can describe something that never ran.
            if (
                self.cfg.guide
                and self._showed
                and not self._turn_rejected
                and (self._done_summary is not None or not self._inspected)
            ):
                # Answered (or nothing more to look at): the user acts next.
                # Nothing changed on screen, so there is nothing to verify.
                # A turn whose lines were all refused gets another turn, with
                # the refusals as feedback.
                result.status = "done"
                result.summary = self._done_summary or " ".join(self.said[-2:]) or "answered"
                break
            if (
                self._done_summary is None
                and not self._turn_rejected
                and not stopped  # an interrupted turn meant to do more than speak
                and not self.interrupted.is_set()
                and self._asked()
            ):
                # The model needs the user (the prompt says: use say). Another
                # turn would only ask again on the same screen; the user
                # answers with a new request.
                result.status, result.summary = "asked", self.said[-1]
                self._log("asked", turn=turn, said=self.said[-1])
                break
            if self._done_summary is not None:
                summary = self._done_summary
                acted = self._last_mutating_cmd is not None
                if (self.cfg.verify_done or acted) and await self._settle():
                    # The done turn's own action changed nothing on screen
                    # That is not done, whatever the summary says.
                    self.print("done refused: the last action changed nothing on screen")
                    self._log("done_check", ok=False, reason="no visible change after the last action")
                    self.feedback.append(
                        "You wrote done, but your last action changed nothing on screen, so it did not take "
                        "effect. If the task was already complete before it, reply with done alone; "
                        "otherwise try another way."
                    )
                    if self._after_repeat(changes0, result):
                        break
                    if turn < self.turn_limit:
                        self._done_summary = None
                        continue
                    result.status, result.summary = "unverified", summary
                    result.error = "the model said done, but its last action changed nothing on screen"
                    break
                if asks_for_answer(self.task) and not self._turn_mutated and _answers(summary):
                    # A request for information, answered in a turn that only
                    # read the screen: "has the expected effect happened" does
                    # not fit it (seen live: the Maps answer was refused and
                    # the run read the same page three more times).
                    self._log("done_answered", turn=turn)
                    result.status, result.summary = "done", summary
                    break
                p = await self._verify_done(summary) if self.cfg.verify_done else None
                # The check can take a while. A stop meanwhile keeps its reason;
                # a takeover makes the verdict about a screen the user has since
                # changed: the claim is dropped and the turn given back (T8.1).
                if self.killswitch.stopped:
                    result.status, result.summary = "stopped", self.killswitch.reason or "stopped"
                    break
                if self._taken_over():
                    self._log("done_claim_dropped", turn=turn, p=p, reason="user takeover during the done check")
                    self._done_summary = None
                    turn -= 1
                    continue
                result.verified_p = p
                if self.cfg.verify_done and not self.cfg.dry_run and p is None:
                    # The action may have succeeded. A missing verdict is no reason to repeat it.
                    result.status, result.summary = "unverified", summary
                    result.error = "the model said done, but " + self._no_screen_verdict()
                    break
                if p is not None and p < self.cfg.done_threshold:
                    # Verification already waited for the screen. Count this
                    # attempt before a retry, including a skipped last turn.
                    if not self.cfg.dry_run and self._after_repeat(changes0, result):
                        break
                    if not self.cfg.dry_run and turn < self.turn_limit:
                        self.print(f"not done yet: step_done p={p:.2f} < {self.cfg.done_threshold}, continuing")
                        self.feedback.append(
                            f"Verifier thinks the task is not done yet (p={p:.2f}). Check the screen and continue."
                        )
                        self._done_summary = None
                        continue
                    why = "dry-run: the screen never changes" if self.cfg.dry_run else "no turns left"
                    result.status = "unverified"
                    result.summary = summary
                    result.error = f"the model said done, but the screen does not show it ({why})"
                    break
                result.status, result.summary = "done", summary
                break
            # Let the screen react before the next observation.
            await self._settle()
            if self._after_repeat(changes0, result):
                break
        result.turns = turn
        # Clocks still waiting for a screen change are not worth waiting for.
        for w in self._watchers:
            w.cancel()
        await asyncio.gather(*self._watchers, return_exceptions=True)
        self._watchers = []
        await self._let_go_before_exit(f"run ended: {result.status}")
        self._release_all()
        result.timings = self.timings
        for t in self.timings:
            self._log("timing", **t.to_dict())
        self._log(
            "run_done",
            status=result.status,
            summary=result.summary,
            turns=turn,
            commands=result.commands,
            error=result.error,
        )
        return result
