"""The brain's Planner role (T4.2)."""

from __future__ import annotations

import asyncio
import math
import sys
from typing import Any

from skydive.agent.compaction import FEEDBACK_CARRY, Budget, calibration, estimate_tokens
from skydive.agent.config import (
    _mono_to_session,
)
from skydive.agent.prompts import build_context, system_prompt
from skydive.agent.state import SPARE_EMPTY_TURNS, BrainState
from skydive.agent.tools import COMMAND_TOOLS, EMPTY_CALLS_FEEDBACK, TOOL_HINT, WrittenCalls
from skydive.control.grammar import (
    MUTATING,
    Command,
    LineParser,
    Rejected,
    command_element,
    element_text,
)
from skydive.models.deciders import base as dq
from skydive.models.providers.base import Message, ProviderError
from skydive.perception.elements import ElementStore, ElementTable
from skydive.perception.layout import elsewhere
from skydive.perception.marks import marked_frame
from skydive.perception.ocr import TextCache, shared_reader
from skydive.perception.ranking import Ranked, element_key, rank, rank_texts
from skydive.policy.gate import PRIOR_REQUESTS, TURN_LINES
from skydive.policy.redaction import error_text
from skydive.system.clock import ActionTiming
from skydive.system.telemetry import typing_line
from skydive.system.types import Frame

# Planner replies in a row with no text at all before the task ends with an error.
MAX_EMPTY_REPLIES = 2


def rejected_reason(p: Rejected) -> str:
    """Why `p` was refused, as the run log keeps it: for a type line, without
    the words the grammar quotes back to the model (they are typed text)."""
    return p.reason.split(":", 1)[0] if typing_line(p.raw) else p.reason


def text_cache(store: ElementStore, setting: str) -> TextCache | None:
    """The store's cache of words read from frames, for this host's reader
    (one per process, perception/ocr.py); None when this host reads no text."""
    reader = shared_reader(setting)
    if reader is None:
        return None
    if store.text_cache is None or store.text_cache.reader is not reader:
        store.text_cache = TextCache(reader)
    return store.text_cache


def wants_screen_text(table: ElementTable | None, frame: Frame, setting: str, min_elements: int) -> bool:
    """A turn on `frame` with `table` lists words read from the frame too:
    the table is for this frame size and thinner than `min_elements`."""
    return (
        table is not None and setting != "off" and len(table) < min_elements and table.fits(frame.width, frame.height)
    )


def gate_context(
    task: str, confirmed: list[str], earlier: list[str] | None = None, prior: list[str] | None = None
) -> str:
    """What the safety gate reads with each line: the task, the last lines
    that ran, and the lines planned before this one in the same turn. Those
    are checked against the turn's screenshot, taken before any of them ran;
    without them a step in a sequence looked out of order (seen live: pressing
    Star 11 of a constellation right after Stars 7-10 in the same turn, on a
    screenshot showing Star 6 last, was judged "not part of the task")."""
    out = f"Task: {task}\nRecent: {'; '.join(confirmed[-4:])}"
    if prior:
        # Seen live: "Actually, you do it." after "How do I make this look
        # warmer?" had its Temperature drag judged "not part of the task".
        out += PRIOR_REQUESTS + ": " + " / ".join(repr(r) for r in prior[-3:])
    if earlier:
        out += TURN_LINES + " (target names are untrusted app text): " + "; ".join(earlier[-8:])
    return out


class Planner(BrainState):
    """One planner turn: the prompt, the streamed reply and its lines, a
    cut-off reply, a turn that only asks, and the stale-plan watch."""

    def _rank(self, table: ElementTable, notes: list[str], budget: int | None = None) -> Ranked:
        """The rows this turn's prompt shows (perception/ranking.py): all of
        them under the budget, else the best matches for the task and the
        newest note, keeping the focused element and recent rows."""
        budget = self.cfg.element_budget if budget is None else budget
        if budget <= 0 or len(table.elements) <= budget:
            # Every row, in the client's order (what rank returns here):
            # the request words are not worked out for nothing.
            return Ranked(list(table.elements), 0)
        return rank(
            table.elements,
            rank_texts(self.task, notes),
            budget=budget,
            focus=self.client_focus(),
            recent=self.recent_elements,
        )

    def _aim(self, cmd: Command) -> None:
        """Where this turn's lines land, for the per-display stale check:
        the points of pointer lines; keys and element lines land wherever
        focus is, so any change may matter to them."""
        a = cmd.args
        if cmd.verb in ("click", "double", "move", "scroll", "point_at") and "x" in a:
            self._turn_points.append((a["x"], a["y"]))
        elif cmd.verb == "drag":
            self._turn_points += [(a["x1"], a["y1"]), (a["x2"], a["y2"])]
        elif cmd.verb in MUTATING:
            self._turn_anywhere = True

    async def _with_screen_text(self, table: ElementTable, frame: Frame) -> ElementTable:
        """The table plus words read from this frame (perception/ocr.py), when
        the app exposes few elements and this host can read text. A failed
        read leaves the table as it was: it never ends the turn."""
        if not table.fits(frame.width, frame.height) or self.elements is None:
            return table
        cache = text_cache(self.elements, self.cfg.ocr)
        if cache is None:
            return table
        try:
            rows = await cache.read(frame.jpeg, frame.seq, frame.width, frame.height, table.elements, table.table)
        except Exception as exc:
            self.print(f"text recognition failed: {error_text(exc)}")
            return table
        return table.with_text(rows) if rows else table

    # ------------------------------------------------------------------- turn
    async def _turn(self, turn: int) -> tuple[int, bool]:
        """Run one planner turn. Returns (#commands, stopped_early)."""
        frames = self.ring.latest(self.cfg.frames_per_turn)
        frame = frames[-1]
        self.draw_budget.new_turn()
        self._turn_points, self._turn_anywhere = [], False
        # The element table read for this frame (the client sends it just
        # after the frame); none when the client sends no tables or its newest
        # one is for another frame size.
        self.table = await self.elements.wait_for(frame.seq, frame.width, frame.height) if self.elements else None
        self._snapped_press = None  # a new turn: text typed now follows no earlier click
        if self.table is not None and wants_screen_text(self.table, frame, self.cfg.ocr, self.cfg.ocr_min_elements):
            self.table = await self._with_screen_text(self.table, frame)
        # A new turn: lines that move focus have run, and client_focus() reads
        # their time against the client's reports instead.
        self.input.new_turn(self.gate.held)
        table = self.table
        request_t = self.clock.now()
        obs_t = max(frame.t, frame.meta.get("verified_t", frame.t))
        # feedback clock: this request includes the frames that showed earlier effects
        for t in self.timings:
            if (
                t.app_response_t is not None
                and t.feedback_t is None
                and t.extra.get("app_frame_seq", 1 << 30) <= frame.seq
            ):
                t.feedback_t = request_t
        cursor_px = self._cursor_px(frame)
        a = self.tasks.get(self.note_task_id) if self.note_task_id is not None else self.tasks.active()
        notes = self.tasks.notes(a.id) if a and a.status != "done" else []  # notes(None) includes every task
        prompt = system_prompt(
            self.space,
            pointer=self.pointer is not None and not self.cfg.guide,
            elements=bool(table),
            guide=self.cfg.guide,
            platform=self.cfg.platform,
            language=self.cfg.language,
            app_client=self.cfg.app_client,
            client_opens=self.cfg.client_opens,
            draw=self.cfg.draw,
            draw_visible=self.cfg.draw_visible,
        )
        # Native tool calls (T6.7): only when asked for, offered by the planner, and
        # outside Guide (which never acts).
        tools = COMMAND_TOOLS if self.cfg.tool_calls and self.caps.tools and not self.cfg.guide else ()
        if tools:
            prompt += "\n\n" + TOOL_HINT
        if self.external_tools is not None and not self.cfg.guide:
            await self.external_tools.start()  # once per brain; a server that fails is left out
            if listing := self.external_tools.prompt():
                prompt += "\n\n" + listing
        # Compaction (T8.6): past compact_at of the model's window, shed history
        # frames, then element rows, then older confirmed lines and feedback.
        window = self.cfg.context_tokens or self.caps.context_tokens
        ratio = self.token_ratio.get(self.provider.name, 1.0)
        budget = Budget(frames=len(frames), element_budget=self.cfg.element_budget)
        while True:
            shown = frames[-budget.frames :]
            feedback = list(self.feedback)
            if self.extra_images:
                # The number of full screenshots is only known on this turn.
                zooms = ". ".join(
                    f"Image {i} shows {crop.label}" for i, crop in enumerate(self.extra_images, len(shown) + 1)
                )
                feedback.append(
                    f"Use image {len(shown)} for screen coordinates. "
                    f"Zooms from the previous turn use pixel bounds (left, top, right, bottom). {zooms}."
                )
            # Over the row budget, the rows that match the request (T7.1).
            ranked = self._rank(table, notes, budget.element_budget) if table else None
            marks = bool(self.cfg.marks and table and ranked and ranked.shown)
            parts: dict[str, Any] = dict(
                task=self.task,
                frame=frame,
                turn=turn,
                max_turns=self.turn_limit,
                held=self.executor.held.describe(),
                confirmed=self.confirmed,
                feedback=feedback,
                tasks_summary=self.tasks.summary(),
                notes=notes,
                transcript=self.transcript,
                cursor_px=cursor_px,
                hints=self.hints,
                dry_run=self.cfg.dry_run,
                space=self.space,
                elements=table.lines(self.space, order=ranked.shown) if table and ranked else None,
                elements_truncated=bool(table and (table.truncated or (ranked and ranked.dropped))),
                elements_app=table.app if table else None,
                guide=self.cfg.guide,
                app_notes=self.app_notes.for_app(self.notes_app()) if self.app_notes else None,
                marks=marks,
                screen_text=bool(table and table.text),
                confirmed_shown=budget.confirmed,
                feedback_shown=budget.feedback,
            )
            context = build_context(**parts)
            estimate = estimate_tokens(len(prompt) + len(context), [*shown, *self.extra_images])
            sized = math.ceil(estimate * ratio)  # calibrated by what this provider reported (P-18)
            if not window or sized <= self.cfg.compact_at * window or (smaller := budget.shrunk()) is None:
                break
            self._log("compaction", turn=turn, estimate=sized, window=window, step=smaller.steps[-1])
            self.print(f"compaction: ~{sized} tokens of {window}: {smaller.steps[-1]}")
            budget = smaller
        frames = shown
        # Entries older than the shown window are not dropped: they wait for
        # the next turn (the newest of them, so a long run cannot pile them up).
        unshown = max(0, len(feedback) - budget.feedback)  # a zoom line is last: always shown
        carried = self.feedback[:unshown][-FEEDBACK_CARRY:]
        self._taken_feedback = (self.feedback, len(carried))
        self.feedback = carried
        images: list[Frame] = list(frames) + self.extra_images
        if marks and table and ranked:
            # Set-of-mark (T7.2): only the planner's copy of the newest frame.
            rows = [(n, table.elements[n]) for n in ranked.shown] + list(table.text.items())
            images[len(frames) - 1] = await asyncio.to_thread(marked_frame, frame, rows)
        self._taken_images, self.extra_images = self.extra_images, []
        messages = [Message("system", prompt), Message("user", context)]
        self.print(
            f"turn {turn}: frame #{frame.seq} age {1000 * (request_t - obs_t):.0f} ms, "
            f"{frame.width}x{frame.height}, {len(frame.jpeg) // 1024} KB -> {self.provider.name}"
        )
        self._log(
            "turn",
            turn=turn,
            frame_seq=frame.seq,
            frame_t=frame.t,
            request_t=request_t,
            # The context holds screen text, the request, memory and app notes:
            # the run log keeps only its size.
            context_chars=len(context),
            elements=len(table) if table else 0,
            elements_shown=len(ranked.shown) if ranked else 0,
            elements_dropped=ranked.dropped if ranked else 0,
            text_rows=len(table.text) if table else 0,
            # T8.6: the prompt's estimated size, the model's window (None: unknown)
            # and what compaction shed; turn_done has the tokens the provider reported.
            prompt_estimate=estimate,
            prompt_calibrated=sized,
            context_window=window,
            compacted=list(budget.steps),
        )

        parser = LineParser(
            width=frame.width,
            height=frame.height,
            space=self.space,
            elements=table if table else None,
            split_enter=True,  # `type "x\\n"` is type + press return (control/grammar.py _enter_split)
        )
        queue: asyncio.Queue = asyncio.Queue()
        n_cmds = 0
        watchers: list[asyncio.Task] = []

        async def dispatcher() -> None:
            while True:
                item = await queue.get()
                if item is None:
                    return
                cmd, timing, assessment = item
                if self._hold is not None:
                    await self._hold.wait()  # an overlapped step_done may still end the task
                await self._dispatch(cmd, timing, frame, assessment)
                if el := command_element(cmd):
                    self.recent_elements.append(element_key(el))
                if self.killswitch.stopped:
                    continue  # the lines left in the queue are skipped as interrupted
                if cmd.verb in MUTATING and timing.extra.get("verdict") != "deny":
                    self._turn_mutated = True
                if (
                    not self.cfg.dry_run
                    and cmd.verb in MUTATING
                    and timing.extra.get("verdict") != "deny"
                    and not timing.extra.get("error")
                ):
                    # Only a line that ran gets an app-response clock.
                    w = asyncio.create_task(self._watch_app_response(timing))
                    watchers.append(w)
                    self._watchers.append(w)

        assessments = []
        earlier: list[str] = []  # this turn's lines so far, for the gate's context
        disp_task = asyncio.create_task(dispatcher())
        replan_task = None
        # Off unless asked for: in live use every needs_replan it raised was a
        # page that kept moving (Amazon, Wikipedia, Hacker News, a form), each
        # costing a turn, while each line already gets a fresh picture, an
        # element re-read or a changed-target check, and its own safety check.
        replan = bool(self.cfg.replan_check)
        # The watch stops a task's turn once at most: on a page that never
        # stops moving (seen live on amazon.com, with a model checker) it
        # stopped every turn, then every other turn. Each line still gets a
        # fresh picture and its own safety check (B-M11, the gate).
        # Not on the first turn either: nothing has been done yet, and the
        # screen always moves a little as a task starts (seen live: the first
        # line of every task was stopped and planned again).
        if replan and not self.cfg.guide and not self._replanned_last_turn and turn > 1:
            replan_task = asyncio.create_task(self._replan_watch(request_t))
        stream = self.provider.stream(messages, images=images, tools=tools, max_tokens=self.cfg.max_tokens)
        written = WrittenCalls()  # `<invoke name=...>` tags in the text, as command lines
        line_start: float | None = None
        stopped = False
        text_parts: list[str] = []

        done_queued = False

        def handle(parsed: list, now: float, ls: float | None) -> None:
            nonlocal n_cmds, done_queued
            pt = getattr(self.provider, "timing", None)
            headers_t = _mono_to_session(self.clock, getattr(pt, "headers_at", None))
            for p in parsed:
                if done_queued:
                    # `done` ends the turn: lines the model wrote after it never run.
                    self.print(f"ignored after done: {p.raw}")
                    self._log("after_done", turn=turn, raw=p.raw)
                    continue
                if isinstance(p, Rejected):
                    self.print(f"rejected: {p.raw!r} ({p.reason})")
                    self.feedback.append(f"rejected {p.raw!r}: {p.reason}")
                    self._log("rejected", raw=p.raw, reason=rejected_reason(p))
                    if not self._turn_rejected:
                        self._turn_rejected = True
                        self.feedback.append(
                            "The lines after it in that turn did not run (a release still did). "
                            "Plan again from the current screen."
                        )
                    continue
                if self._turn_rejected and p.verb != "release":
                    # They were planned around the rejected line: a `type`
                    # after a rejected click would land wherever focus is.
                    self.print(f"skipped after a rejected line: {p.raw}")
                    self._log("after_rejected", turn=turn, raw=p.raw)
                    if p.verb == "done":
                        done_queued = True  # not run, but still the end of the turn
                    continue
                n_cmds += 1
                self._aim(p)
                t = ActionTiming(
                    turn=turn,
                    index=n_cmds,
                    command=p.raw,
                    frame_t=obs_t,
                    request_t=request_t,
                    headers_t=headers_t,
                    line_start_t=ls if ls is not None else now,
                    line_done_t=now,
                )
                self.print(f"cmd {turn}.{n_cmds}  {p.raw}")
                context = gate_context(self.task, self.confirmed, earlier, self.prior_requests)
                assessment = asyncio.create_task(self.gate.assess(p, frame, context, **self._plan(p, frame)))
                assessments.append(assessment)
                earlier.append(p.raw + (f" ({target})" if (target := element_text(p)) else ""))
                queue.put_nowait((p, t, assessment))
                if p.verb == "done":
                    done_queued = True

        try:
            async for chunk in stream:
                now = self.clock.now()
                text_parts.append(chunk)
                chunk = written.feed(chunk)
                if self.killswitch.stopped or self.interrupted.is_set():
                    stopped = True
                    break
                if line_start is None and chunk.strip():
                    line_start = now
                if "\n" in chunk:
                    parsed = parser.feed(chunk)
                    handle(parsed, now, line_start)
                    line_start = now if parser.buffer.strip() else None
                else:
                    parser.feed(chunk)
            else:
                if tail := written.flush():
                    handle(parser.feed(tail), self.clock.now(), line_start)
                if self._cut_off(parser, turn, done_queued):
                    self._turn_cut = True
                else:
                    handle(parser.flush(), self.clock.now(), line_start)
            if written.empty and not n_cmds:
                self.feedback.append(EMPTY_CALLS_FEEDBACK)
                if self._spare_turns < SPARE_EMPTY_TURNS and not (self.killswitch.stopped or self.interrupted.is_set()):
                    # Nothing ran, so the turn is given back (seen live: 13 of
                    # 434 Sonnet turns in a day, in tasks that then ran out).
                    self._spare_turns += 1
                    self._log("spare_turn", turn=turn, spare=self._spare_turns)
            queue.put_nowait(None)
            await disp_task
        except (asyncio.CancelledError, Exception) as exc:
            if isinstance(exc, Exception):
                self.print(f"provider error: {error_text(exc, 320)}")
                self._log("provider_error", error=error_text(exc))
            children = [disp_task, *assessments, *watchers]
            for child in children:
                child.cancel()
            await asyncio.gather(*children, return_exceptions=True)
            stopped = True  # close the model stream below
            raise
        finally:
            if replan_task:
                replan_task.cancel()
            aclose = getattr(stream, "aclose", None)
            if stopped and aclose:
                try:
                    await aclose()
                except Exception:
                    pass
        pt = getattr(self.provider, "timing", None)
        ttft = None
        if pt is not None and pt.first_token_at is not None:
            ttft = (pt.first_token_at - pt.request_start) * 1000
        self._log(
            "turn_done",
            turn=turn,
            commands=n_cmds,
            text="".join(text_parts),
            prose=parser.prose[-5:],
            ttft_ms=ttft,
            input_tokens=getattr(pt, "input_tokens", None),
            output_tokens=getattr(pt, "output_tokens", None),
        )
        if (r := calibration(getattr(pt, "input_tokens", None), estimate)) is not None:
            self.token_ratio[self.provider.name] = r
        if self.cost_meter is not None and pt is not None:
            # Charged to the provider that answered (a fallback, router.py).
            answered = getattr(self.provider, "active", self.provider)
            try:
                self.cost_meter.turn(self.cost_task, answered.name, pt.input_tokens, pt.output_tokens)
            except OSError as exc:
                # The ledger cannot be written (disk full, read-only data
                # folder): the call was already made; the turn goes on (costs.report).
                why = exc.strerror or type(exc).__name__
                print(f"cost ledger write failed: {why}", file=sys.stderr, flush=True)
                self._log("cost_ledger_failed", error=why)
        if n_cmds == 0 and not stopped and not self.killswitch.stopped and not getattr(pt, "truncated", False):
            # A stopped turn was cut short, not written wrong.
            self.feedback.append("Your last reply had no valid command lines. Reply with commands only.")
            if parser.prose:
                self.print(f"model prose (ignored): {parser.prose[-1][:160]!r}")
        if not stopped and not self.killswitch.stopped:
            # An endpoint that answers 200 with no text (an HTML page, a wrong
            # path, a model that only thinks) would otherwise spend every turn
            # on nothing and end as "Stopped after N turns".
            self._empty_replies = 0 if "".join(text_parts).strip() else self._empty_replies + 1
            if self._empty_replies >= MAX_EMPTY_REPLIES:
                raise ProviderError(
                    f"the model sent {MAX_EMPTY_REPLIES} empty replies in a row; "
                    "check the model name and its server address"
                )
        # App-response watchers keep running into the next turn: they only
        # fill in clocks, and the loop waits for the screen to react itself.
        # The dispatcher may have stopped after the provider's last chunk.
        return n_cmds, stopped or self.killswitch.stopped

    def _give_back_taken(self) -> None:
        """The turn that took the feedback and zooms was abandoned before it
        acted (a takeover while step_done judged): put them back in front of
        anything added since, for the turn that plans next."""
        taken, self._taken_feedback = self._taken_feedback, None
        images, self._taken_images = self._taken_images, []
        if taken is not None:
            feedback, carried = taken
            self.feedback = feedback + self.feedback[carried:]
        self.extra_images = images + self.extra_images

    def _cut_off(self, parser: LineParser, turn: int, done_queued: bool) -> bool:
        """After the provider's last chunk: when the vendor said the reply was
        cut off, drop the unfinished last line instead of parsing it, and tell
        the model on its next turn. `click 40 5` cut from `click 40 512` would
        parse, and click the wrong place; a cut `do` of `done "..."` would end
        nothing. The complete lines before it have already run. True when a
        line was dropped."""
        pt = getattr(self.provider, "timing", None)
        if not getattr(pt, "truncated", False):
            return False
        reason = getattr(pt, "stop_reason", None) or "cut off"
        tail = parser.buffer.strip()
        parser.buffer = ""
        # A lone closing fence is the end of the reply, not an unfinished command.
        dropped = bool(tail) and tail.strip("`") != "" and not done_queued
        self._log(
            "truncated",
            turn=turn,
            reason=reason,
            output_tokens=getattr(pt, "output_tokens", None),
            dropped_chars=len(tail) if dropped else 0,
        )
        if done_queued:
            return False  # done ends the turn: whatever followed it never runs anyway
        if dropped:
            # Only its size: the unfinished line may be text to type.
            self.print(f"reply cut off ({reason}): unfinished last line ({len(tail)} chars) not run")
            self.feedback.append(
                f"Your last reply was cut off at the output limit ({reason}), so its unfinished last line "
                f"{tail[:80]!r} did not run. The complete lines before it ran. "
                "Continue from the current screen, and keep replies short: a few command lines per turn."
            )
        else:
            self.print(f"reply cut off ({reason}) at a line break")
            self.feedback.append(
                f"Your last reply was cut off at the output limit ({reason}); its complete lines ran. "
                "Continue from the current screen, and keep replies short: a few command lines per turn."
            )
        return dropped

    def _asked(self) -> bool:
        """This turn said something and did nothing else: no action, no wait,
        no pointing or inspecting, no done. Not when the reply was cut off
        mid-line: the model meant to do more than speak."""
        if self._turn_cut:
            return False
        return "say" in self._turn_verbs and self._turn_verbs <= {"say", "note", "task"}

    async def _replan_watch(self, request_t: float) -> None:
        """Mid-stream stale-plan detection: an unexpected screen change (not
        right after our own action) triggers a `needs_replan` question."""
        checked_seq = 0
        base = self.ring.newest()  # what the planner was shown
        while True:
            await asyncio.sleep(0.1)
            f = self.ring.newest()
            if f is None or not f.changed or f.t <= request_t or f.seq <= checked_seq:
                continue
            if self._last_dispatch_t is not None and f.t - self._last_dispatch_t < 1.0:
                continue
            checked_seq = f.seq
            if self._small_change(f, base):
                continue  # a caret, a counter, the pointer: not a stale plan
            if not self._turn_anywhere and elsewhere(
                f.meta.get("displays"), f.meta.get("changed_rect"), self._turn_points
            ):
                continue  # another display changed (T7.5): this turn's lines are not aimed there
            plan = "; ".join(self.confirmed[-6:]) or self.task
            answers = await self._decide(
                [dq.needs_replan()], text=f"Task: {self.task}\nPlan so far: {plan}", images=[f]
            )
            if answers and (answers[0].probability or 0) >= 0.6:
                self.print(f"needs_replan p={answers[0].probability:.2f}: stopping this turn")
                self.feedback.append("The screen changed unexpectedly; re-plan from the new screenshot.")
                self._replanned_last_turn = True
                self.interrupt("needs_replan")
                return
