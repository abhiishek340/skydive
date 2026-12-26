"""The state every role of the brain shares (T4.2)."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from skydive.agent.config import (
    BrainConfig,
    CommandSink,
    FrameSource,
    Printer,
    RunResult,
)
from skydive.agent.input_state import InputState
from skydive.control import drawing as draw
from skydive.control.events import OSEvent
from skydive.control.grammar import (
    Command,
    LineParser,
    coordinate_space,
)
from skydive.models.deciders.base import Answer, Decider, Question
from skydive.models.providers.base import Provider
from skydive.models.providers.capabilities import capabilities_of
from skydive.policy.gate import SafetyGate, Verdict
from skydive.policy.killswitch import KillSwitch
from skydive.storage.tasks import TaskStore
from skydive.system.clock import ActionTiming, SessionClock
from skydive.system.telemetry import Telemetry
from skydive.system.types import Frame

if TYPE_CHECKING:
    from skydive.agent.external_tools import ExternalTools
    from skydive.agent.rebase import Rebased
    from skydive.agent.undo import UndoJournal
    from skydive.models.costs import CostMeter
    from skydive.perception.elements import ElementStore, ElementTable
    from skydive.pointer import Pointer
    from skydive.policy.recipient import TargetCheck
    from skydive.storage.app_notes import AppNotes


# At most this many turns a task are given back for a reply of only empty
# tool-call tags, so a model that keeps writing them still ends.
SPARE_EMPTY_TURNS = 2


class BrainState:
    """What every role of the brain shares: its collaborators, the run's
    state and the per-turn flags (set in __init__). The role classes
    (Observer, Planner, Dispatcher, Verifier, Recovery) inherit it; each
    role's methods are declared here for the type checker only."""

    # A mutating line, or a line a `point` returns, that is denied, declined
    # or fails stops the run: the lines after it were planned
    # on it having run, and a failed `open` would leave queued typing aimed
    # at the previous app. The server's brain stops or recovers on each line
    # in its own _dispatch.
    stops_on_refused_line = True
    # A pixel line on an old frame goes out with the newest one when its
    # target looks the same there (agent/rebase.py): only for a client that
    # refuses lines on old frames (the server's brain).
    rebases_pixel_lines = False
    # The task of the current run, set by Brain.run (declared for the type checker only).
    task: str

    def __init__(
        self,
        *,
        provider: Provider,
        decider: Decider | None,
        ring: FrameSource,
        executor: CommandSink,
        gate: SafetyGate,
        clock: SessionClock,
        telemetry: Telemetry | None = None,
        tasks: TaskStore | None = None,
        killswitch: KillSwitch | None = None,
        config: BrainConfig | None = None,
        printer: Printer | Callable[[str], None] | None = None,
        cursor: Callable[[], tuple[float, float]] | None = None,
        ax_chain: Callable[[float, float], list] | None = None,
        user_idle: Callable[[], float] | None = None,
        pointer: Pointer | None = None,
        elements: ElementStore | None = None,
        app_notes: AppNotes | None = None,
        cost_meter: CostMeter | None = None,
    ) -> None:
        self.provider = provider
        # The user's per-app notes (app_notes.AppNotes); None = none sent.
        self.app_notes = app_notes
        # Planner tokens per turn go to the cost meter (models/costs.py) under
        # `cost_task`, a key unique across runs ("<session>:<task id>").
        self.cost_meter = cost_meter
        self.cost_task: str | None = None
        # Pointer lane for `point "..."` lines; None = not available here.
        self.pointer = pointer
        # Accessibility element tables from the client (elements.ElementStore);
        # None = no tables here, coordinates only.
        self.elements = elements
        self.table: ElementTable | None = None  # the table shown to the model this turn
        # The line before, when it was a click sent as `press #N`: text typed
        # right after it goes to that element (Dispatcher._run_as).
        self._snapped_press: Command | None = None
        # (role, name) of the rows recent element lines named: ranking keeps
        # them in the prompt (perception/ranking.py).
        self.recent_elements: deque[tuple[str, str]] = deque(maxlen=8)
        # This turn's line points, and whether a line lands wherever focus is
        # (the per-display stale check, perception/layout.py).
        self._turn_points: list[tuple[float, float]] = []
        self._turn_anywhere = False
        # Where the pointer and keyboard focus will be once the lines assessed
        # so far have run (safety gate targets, `_plan`), and where the
        # held mouse button went down.
        self.input = InputState()
        self.decider = decider
        self.ring = ring
        # What the planner can do (M6, T6.1); the config may still pick the coordinate space.
        self.caps = capabilities_of(provider)
        self.space = coordinate_space(provider, (config or BrainConfig()).coordinate_space)
        self.executor = executor
        self.gate = gate
        self.clock = clock
        self.telemetry = telemetry
        self.tasks = tasks or TaskStore()
        self.note_task_id: int | None = None  # the CLI shares its database with other processes
        self.killswitch = killswitch or executor.killswitch
        self.cfg = config or BrainConfig()
        self.print = printer or Printer(clock)
        self.cursor = cursor
        self.ax_chain = ax_chain
        self.user_idle = user_idle
        self.confirmed: list[str] = []
        self.feedback: list[str] = []
        self.transcript: list[str] = []
        self.hints: list[str] = []
        # The person's earlier requests in this conversation (Memory on): the
        # safety gate's alignment question reads them, so a follow-up such as
        # "actually, you do it" is judged with what it follows.
        self.prior_requests: list[str] = []
        # Hints that go to the model but stay out of run logs (the user's memory).
        self.private_hints: list[str] = []
        self.timings: list[ActionTiming] = []
        # Lines a stop or takeover caught before they ran: not timed, but on the receipt (T8.2).
        self.not_run: list[ActionTiming] = []
        self.receipt_evidence: list[str] = []  # what the target checks saw (T8.3)
        # The screen before the run's first acting line, being judged for
        # password fields (receipt pictures, P-25): (frame, why not kept).
        self._before_picture: asyncio.Future[tuple[Frame, str | None]] | None = None
        self.sent_to: str | None = None  # the recipient a checked send went to: the done check looks for it
        self.unsure_target: Any = None  # observer.UnsureTarget: a deictic target the decider was unsure of (T8.4)
        self.journal: UndoJournal | None = None  # the session's undo journal (agent/undo.py, T8.5)
        self.external_tools: ExternalTools | None = None  # the user's MCP tools (agent/external_tools.py, T11.6)
        # What those tools returned in this brain, for a caller that is not the planner (Live act, P-29).
        self.tool_results: list[str] = []
        self.extra_images: list[Frame] = []
        # What the running planner turn took from feedback (all of it, and how
        # many older entries it carried back) and from extra_images: a turn
        # abandoned before it acted gives them back (_give_back_taken).
        self._taken_feedback: tuple[list[str], int] | None = None
        self._taken_images: list[Frame] = []
        # Compaction (P-18): reported/estimated prompt size of each provider's last turn.
        self.token_ratio: dict[str, float] = {}
        self.interrupted = asyncio.Event()
        self._user_interrupted = False  # the pending interrupt is the user's (B-P7)
        self._replanned_last_turn = False  # a turn of this task stopped for needs_replan: no more watching
        self.task_from_partial = False
        self._done_summary: str | None = None
        self._last_dispatch_t: float | None = None
        self._last_posted_client_t: float | None = None  # the client's own clock (ack `at`)
        self._last_mutating_cmd: Command | None = None
        self._changes_at_mutation: int | None = None  # the ring's change count before that command
        self._seq_at_mutation: int | None = None  # the ring's newest frame seq before that command
        # What the next _settle waits for: "full" (app_response_timeout_s: a
        # line whose effect only the screen can show), "ax" (every such line
        # since the last settle was confirmed through accessibility:
        # ax_response_timeout_s) or None (nothing acted since: no wait).
        self._settle_wait: str | None = None
        self._last_mutating_confirmed = False  # _last_mutating_cmd was confirmed through accessibility
        self._watchers: list[asyncio.Task] = []  # app-response clocks, outlive their turn
        self._hold: asyncio.Event | None = None  # set = the next turn's commands may run
        self._turn_mutated = False
        self._inspected = False  # guide: this turn asked to inspect, so another turn follows
        self._showed = False  # guide: this turn had a line that was not refused
        self._refused_turn = False  # background: a global shortcut was refused, skip the rest of the turn
        self._opened: str | None = None  # name of the last `open "..."` that ran
        self.said: list[str] = []  # say lines, in order (guide answers, follow-up context)
        # Verbs this turn ran (refused and denied lines included): a turn of
        # only say (and note/task) lines is a question to the user.
        self._turn_verbs: set[str] = set()
        # The turn's reply was cut off mid-line (T3.2): it did not end how the model meant it to.
        self._turn_cut = False
        self._empty_replies = 0  # planner replies in a row with no text at all (planner.MAX_EMPTY_REPLIES)
        # A line of this turn was rejected when it was parsed: the rest of the
        # turn did not run (a release still does), and the turn can neither
        # finish nor ask; the planner gets the rejection and plans again.
        self._turn_rejected = False
        self.draw_budget = draw.DrawBudget()
        # Repeated-step guard: the action lines of this turn and of the last
        # turn that acted, and how many turns in a row repeated them.
        self._turn_actions: list[str] = []
        self._prev_actions: list[str] = []
        self._repeat_streak = 0
        self._repeat_blocked: list[str] = []  # display lines for the stuck result
        # Each acting turn's net scroll direction (1, -1, or 0 for none), and
        # whether the back-and-forth hint was given (Recovery._scrolled_back_and_forth).
        self._scroll_turns: list[int] = []
        self._scroll_hinted = False
        # Turns given back for replies that were only empty tool-call tags
        # (Planner._turn), on top of max_turns: see turn_limit.
        self._spare_turns = 0
        # Wait-only turns in a row on an unchanged screen, and whether the
        # model was told nothing is loading (Recovery._waited_on_a_still_screen).
        self._still_waits = 0
        self._still_wait_hinted = False
        # The first action line that failed this turn and the client's code
        # for why (stale_target, no_target_app...), and the last turn's: the
        # same line failing the same way turn after turn is stuck, however
        # much the screen moves meanwhile (a page that never stops moving).
        self._turn_failure: tuple[str, str] | None = None
        self._prev_failure: tuple[str, str] | None = None
        self._fail_streak = 0
        self._failed_again: tuple[str, str] | None = None  # a line skipped for that, for the stuck result

    # ------------------------------------------------------------------ utils
    @property
    def turn_limit(self) -> int:
        """The task's turns: max_turns plus any given back for empty replies."""
        return self.cfg.max_turns + self._spare_turns

    def _log(self, type_: str, **fields: Any) -> None:
        if self.telemetry:
            self.telemetry.event(type_, **fields)

    if TYPE_CHECKING:
        # The role methods, so one role can call another's.

        def interrupt(self, reason: str = "user input") -> None: ...

        def _taken_over(self) -> bool: ...

        def _forget_planned_focus(self) -> None: ...

        def _give_back_taken(self) -> None: ...

        def _repeats(self, cmd: Command) -> bool: ...

        def _after_repeat(self, changes0: int | None, result: RunResult) -> bool: ...

        def _fails_again(self, cmd: Command) -> str: ...

        def _rebase_due(self, cmd: Command, frame: Frame) -> bool: ...

        async def _rebase(
            self, cmd: Command, frame: Frame, verdict: Verdict, planned: tuple[str, tuple[str, ...]] | None
        ) -> Rebased: ...

        async def _rechecking(self, cmd: Command, frame: Frame) -> None: ...

        @staticmethod
        def _changed_feedback(cmd: Command) -> str: ...

        @staticmethod
        def _in_secure_field(frame: Frame | None, x: int, y: int) -> bool: ...

        def _recipient_check(self, cmd: Command) -> TargetCheck | None: ...

        def _unsure_about(self, cmd: Command) -> str: ...

        def _cursor_px(self, frame: Frame) -> tuple[int, int] | None: ...

        async def ground_target(self, utterance: str, frame: Frame) -> None: ...

        def _hit(self, x: int, y: int) -> dict | None: ...

        def _under(self, cmd: Command) -> str: ...

        def client_focus(self) -> dict | None: ...

        def _note_focus_moved(self) -> None: ...

        def _focused(self) -> list[dict]: ...

        async def _judge_picture(
            self, frame: Frame, secure_focus: bool, wait: bool = True
        ) -> tuple[Frame, str | None]: ...

        def _focus_may_be_secure(self) -> bool: ...

        def _plan(self, cmd: Command, frame: Frame | None = None) -> dict: ...

        def _snap(self, cmd: Command) -> Command: ...

        def _snap_click(self, cmd: Command, frame: Frame | None = None) -> Command: ...

        def _type_into(self, cmd: Command, pressed: Command | None) -> Command: ...

        def _inspect(self, cmd: Command, frame: Frame) -> None: ...

        async def _app_state(self, frame: Frame) -> str: ...

        def frontmost_app(self) -> str | None: ...

        def notes_app(self) -> str | None: ...

        def _app_check(self) -> str | None: ...

        def refuses(self, cmd: Command) -> bool: ...

        def _not_run(self, cmd: Command) -> None: ...

        def _refuse(self, cmd: Command, timing: ActionTiming, assessment: asyncio.Future | None) -> None: ...

        def refuses_draw(self, cmd: Command, timing: ActionTiming, assessment: asyncio.Future | None) -> bool: ...

        def _draw_refusal(self, cmd: Command) -> str | None: ...

        def draw_event(self, kind: str, ids: list[str] | None = None, by: str = "user") -> None: ...

        async def _let_go_before_exit(self, why: str) -> None: ...

        async def _let_go_bounded(self, why: str) -> None: ...

        async def _release_after_stalled_move(self) -> None: ...

        async def _release_where_pressed(self, release: Command, timing: ActionTiming, frame: Frame) -> None: ...

        def _stopping(self) -> bool: ...

        def _skip_interrupted(self, cmd: Command, timing: ActionTiming, mouse: bool) -> None: ...

        async def _dispatch(
            self, cmd: Command, timing: ActionTiming, frame: Frame, assessment: asyncio.Future | None = None
        ) -> None: ...

        def _stop_on_refused(self, cmd: Command, why: str) -> None: ...

        async def _point(self, cmd: Command, timing: ActionTiming, frame: Frame) -> None: ...

        def _report(self, cmd: Command, events: list[OSEvent], verdict: Verdict, timing: ActionTiming) -> None: ...

        def _finish_timing(self, timing: ActionTiming) -> None: ...

        def _task_cmd(self, cmd: Command) -> None: ...

        async def _watch_app_response(self, timing: ActionTiming) -> None: ...

        async def _turn(self, turn: int) -> tuple[int, bool]: ...

        def _cut_off(self, parser: LineParser, turn: int, done_queued: bool) -> bool: ...

        def _asked(self) -> bool: ...

        async def _replan_watch(self, request_t: float) -> None: ...

        async def _decide(
            self, questions: list[Question], *, text: str, images: Sequence[Frame] = ()
        ) -> list[Answer] | None: ...

        def _small_change(self, f: Frame, base: Frame | None = None) -> bool: ...

        async def _settle(self) -> bool: ...

        def _moved_since_mutation(self, client_t: float | None) -> bool: ...

        async def _early_done(self) -> float | None: ...

        async def _verify_done(self, summary: str) -> float | None: ...
