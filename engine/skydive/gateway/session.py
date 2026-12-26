"""One client connection: its transport, the handshake, event dispatch, and
the session's one acting turn (a planned task, an instant command, Insert,
Live `act` or an MCP `act`).

The task list, push to talk and Live mode are services of their own
(tasks.py, voice.py, live_service.py). `receive` only parses an event and
hands it to the handler that `HANDLERS` names.
"""

from __future__ import annotations

import asyncio
import json
import math
import struct
import sys
import time
import unicodedata
import uuid
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import AsyncExitStack, suppress
from dataclasses import asdict
from io import BytesIO
from typing import TYPE_CHECKING, Any, NamedTuple, TypeGuard, TypeVar

from PIL import Image

from skydive.agent import BrainConfig
from skydive.agent.config import RunResult, same_app
from skydive.agent.external_tools import ExternalTools
from skydive.agent.planner import text_cache, wants_screen_text
from skydive.agent.prompts import BACKGROUND_HINT
from skydive.agent.receipt import dry_run_ending, ending_reason, planned_action, sentence
from skydive.agent.undo import UndoJournal, UndoPlan
from skydive.control import drawing as draw
from skydive.control import quick_commands as instant
from skydive.control.grammar import MAX_TYPE_CHARS, PIXELS, quote
from skydive.gateway import routine_runner as routines
from skydive.gateway.handsfree import HandsFree
from skydive.gateway.live_service import LiveService, LiveStartError
from skydive.gateway.schedules import ScheduledRuns, run_key
from skydive.gateway.schedules import refusal as schedule_refusal
from skydive.gateway.tasks import (  # noqa: F401 (re-exported: tests and older imports)
    GUIDE_HISTORY,
    HISTORY_END,
    HISTORY_START,
    HISTORY_TTL_S,
    MAX_MEMORY_CHARS,
    MEMORY_END,
    MEMORY_START,
    TASK_HISTORY,
    TaskService,
    history_hint,
    memory_hint,
)
from skydive.gateway.voice import MAX_TALK_S, VoiceService  # noqa: F401 (MAX_TALK_S re-exported)
from skydive.gateway.watchers import Watchers, watch_condition
from skydive.gateway.wire import (
    NO_ACK,
    NO_OVERLAY_HINT,
    OPEN_CAPABILITY,
    DryRunOnly,
    MissingKey,
    ModelUnavailable,
    OpenConfirm,
    ScreenFeedStopped,
    SessionBrain,
    WireGate,
    WireSink,
    scripted,
)
from skydive.models.costs import BudgetExceeded, CostMeter, metering
from skydive.models.costs import describe as describe_cost
from skydive.models.deciders import Question, get_decider
from skydive.models.deciders.base import Decider
from skydive.models.providers import get_provider, unknown_vendor
from skydive.models.providers.router import get_planner
from skydive.perception.elements import SCREEN_TABLES, ElementStore
from skydive.perception.frame_ring import FrameRing
from skydive.perception.layout import LayoutError, checked_displays, checked_secure_rects
from skydive.policy.action import KINDS, NON_INPUT
from skydive.policy.audit import AuditLog
from skydive.policy.front_app import client_app_name
from skydive.policy.gate import DeciderRequired, Verdict, decider_sees_screen
from skydive.policy.never_touch import CAPABILITY as NEVER_TOUCH
from skydive.policy.never_touch import NeverTouch, check_session
from skydive.policy.recipient import clean_title
from skydive.policy.redaction import redact
from skydive.storage import pictures
from skydive.storage.app_notes import AppNotes
from skydive.storage.queue import QueueStore, SavedRequest
from skydive.storage.routines import Recording, Routine
from skydive.storage.tasks import Task, TaskStore
from skydive.system.clock import SessionClock
from skydive.system.config import Config, split_spec
from skydive.system.keys import key_vendor
from skydive.system.platforms import PLATFORMS, resolve_platform  # `platform` in session.create (platforms.py)
from skydive.system.telemetry import mask_inputs, prune_run_logs, scrub
from skydive.system.types import Frame
from skydive.voice.dictation import tidy
from skydive.voice.stt import voice_stays_local
from skydive.voice.utterance import yes_or_no

if TYPE_CHECKING:
    from websockets.asyncio.server import ServerConnection

    from skydive.models.providers.base import Provider
    from skydive.perception.capturer import Capturer
    from skydive.pointer import Pointer
    from skydive.policy.privacy import FrameGuard
    from skydive.system.telemetry import Telemetry

# A client event's `data` object, as the client sent it (untrusted).
Event = dict[str, Any]

HEADER = struct.Struct(">BdI")
ACTION_TIMES_KEPT = 200
MODES = {"dry-run", "background", "drive", "guide"}
# Planners with a local process to start before the first request (Codex's
# app-server). HTTP providers already reuse one pooled connection.
WARM_VENDORS = {"chatgpt", "codex"}


def insert_text(text: str) -> str:
    """What Insert types: one line, Unicode control and format characters
    (bidi overrides, zero-width marks, escapes) removed, whitespace collapsed."""
    words = text.split()
    clean = ("".join(ch for ch in w if unicodedata.category(ch) not in ("Cc", "Cf")) for w in words)
    return " ".join(w for w in clean if w)


class NoModel:
    """The planner stand-in for instant commands: they never call a model."""

    name = "instant"
    coordinate_space = PIXELS
    timing = None
    supports_images = False
    supports_audio_in = False

    def stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[str]:
        raise RuntimeError("instant commands never call a model")


def _point(value: object) -> dict[str, float] | None:
    """A client-sent {x, y} in global points, or None."""
    if not isinstance(value, dict):
        return None
    x, y = value.get("x"), value.get("y")
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None  # JSON numbers only: true and false are not coordinates
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return {"x": float(x), "y": float(y)}


MAX_QUEUED = 5  # requests waiting behind the running task (T11.1)
# session.create capability: the client shows paused waiting requests and can
# start them, so the brain gives it the queue saved before a restart (P-30).
QUEUE_RESTORE = "queue_restore"
# The client reports the password fields of each frame (media.frame.meta
# secure_rects): only then can a frame be cleared for a receipt picture (P-25).
SECURE_RECTS = "secure_rects"
# A Mac client declares `ax.elements` only while it has Accessibility: without
# it no button, field or focus can be read, so every planned task says why.
ACCESSIBILITY_OFF_NOTE = (
    "Accessibility is off for SkyDive, so it can't see buttons or what has focus and will ask more;"
    " turn it on in System Settings."
)
# Longest request text (typed, spoken, replayed): longer is never a request,
# and it would reach the model, the task list and History whole.
MAX_REQUEST_CHARS = 10000
MAX_HELD_KEYS = 64  # client.state `held`: more keys than any keyboard holds down
FRESH_FRAME_WAIT_S = 5.0  # after a stop, how long the next action waits for a new frame


class Refused(ValueError):
    """A client event the session will not act on, with a reason in plain
    words: the error event says it instead of the generic bad_event text."""


class NoFreshFrame(ValueError):
    """After a stop the next action waits for a new frame; none came."""

    def __init__(self) -> None:
        super().__init__("the screen did not update after the stop: check Screen Recording for SkyDive")


class Queued(NamedTuple):
    """A request waiting behind the running task (T11.1)."""

    task_id: int
    text: str
    mode: str | None  # its own mode, for that task only
    pointer: dict[str, float] | None = None  # push to talk: where its spoken "click" lands
    scheduled: bool = False  # a scheduled routine run: counted once it starts (T11.3)
    run_key: str | None = None  # a scheduled run's routine (schedules.run_key) when it was queued


# What the client hears when the work of one of its events fails: the receive
# loop (hub.py) and work started in the background from it say the same.
BAD_EVENT = (
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    RecursionError,
    OverflowError,
    SyntaxError,
    struct.error,
    OSError,
)


async def report_failure(emit: Callable[..., Awaitable[None]], exc: BaseException) -> bool:
    """Send the error event for a client event whose work failed. False, and
    nothing sent, when the receive loop does not answer it with one (a
    closed socket, a bug)."""
    if isinstance(exc, DryRunOnly):
        await emit("error", code="dry_run_only", message=redact(str(exc)))
    elif isinstance(exc, MissingKey):
        await emit("error", code="missing_key", message=redact(str(exc)))
    elif isinstance(exc, ModelUnavailable):
        await emit("error", code="task", message=redact(str(exc))[:300])
    elif isinstance(exc, DeciderRequired):
        await emit("error", code="decider_required", message=str(exc))
    elif isinstance(exc, BudgetExceeded):
        await emit("error", code="budget", message=str(exc))
    elif isinstance(exc, (Refused, NoFreshFrame, ScreenFeedStopped)):
        await emit("error", code="bad_event", message=str(exc)[:300])
    elif isinstance(exc, BAD_EVENT):
        await emit("error", code="bad_event", message="SkyDive could not handle that request")
    else:
        return False
    return True


def log(line: str) -> None:
    """One line on stderr: the app keeps the brain's stderr as brain.log."""
    print(line, file=sys.stderr, flush=True)


_M = TypeVar("_M")


def _model(build: Callable[[str, Config], _M], spec: str, cfg: Config) -> _M:
    """A planner or decider from its spec; a setting that does not hold
    (ValueError) becomes ModelUnavailable, so the user hears which model and
    why. A missing key keeps its own code."""
    try:
        return build(spec, cfg)
    except (MissingKey, DryRunOnly, ModelUnavailable):
        raise
    except ValueError as exc:
        raise ModelUnavailable(spec, exc) from exc


def failure_message(result: RunResult) -> str:
    """What the user sees when a planned task ends without `done`: the
    status in plain words, plus the error when there is one (keys scrubbed).
    The same words as the run's receipt (agent/receipt.py)."""
    return ending_reason(result)


def _jpeg_size(payload: bytes) -> tuple[int, int]:
    """Width and height of a frame's JPEG, decoded to the end so a broken or
    truncated one is refused; ValueError for one too large. Only the size is
    kept, so the pixels are decoded at 1/8 scale (draft mode): every byte of
    the image data is still read, at less than half the time of a Retina
    frame decoded at full size."""
    try:
        image = Image.open(BytesIO(payload), formats=["JPEG"])
    except Image.DecompressionBombError as exc:
        raise ValueError("frame too large") from exc
    with image as im:
        size = im.size
        if size[0] * size[1] > 16000000:
            raise ValueError("frame too large")
        im.draft(im.mode, (max(1, size[0] // 8), max(1, size[1] // 8)))
        im.load()
        return size


def _valid_capture(cap: object, ts: object) -> TypeGuard[float]:
    """A client capture time counts only when it is a real time at or before
    the frame's own `ts`: _settle trusts it to place the frame after an input."""
    return (
        isinstance(cap, (int, float))
        and not isinstance(cap, bool)
        and math.isfinite(cap)
        and isinstance(ts, (int, float))
        and cap <= ts
    )


class Session:
    # Client event type -> the method that handles it.
    HANDLERS = {
        "media.frame.meta": "_on_frame_meta",
        "input.audio.end": "_on_audio_end",
        "input.text.append": "_on_text",
        "client.state": "_on_client_state",
        "computer.command.results": "_on_command_results",
        "confirm.reply": "_on_confirm_reply",
        "computer.input.nack": "_on_input_nack",
        "routines.set": "_on_routines",
        "memory.set": "_on_memory",
        "answer.insert": "_on_answer_insert",
        "draw.event": "_on_draw_event",
        "live.start": "_on_live_start",
        "handsfree.start": "_on_handsfree",
        "watch.cancel": "_on_watch_cancel",
        "handsfree.stop": "_on_handsfree",
        "live.stop": "_on_live_stop",
        "ax.result": "_on_ax_result",
        "ax.elements": "_on_ax_elements",
        "task.activate": "_on_task",
        "task.dismiss": "_on_task",
        "task.finish": "_on_task",
    }
    # Control-channel operation (MCP and friends) -> the method that runs it.
    OPS = {
        "observe": "_op_observe",
        "tasks": "_op_tasks",
        "task_status": "_op_task_status",
        "set_mode": "_op_set_mode",
        "stop": "_op_stop",
        "run_task": "_op_run_task",
        "act": "_op_act",
        "decide": "_op_decide",
    }

    def __init__(
        self,
        cfg: Config,
        ws: ServerConnection | None = None,
        audit: AuditLog | None = None,
        meter: CostMeter | None = None,
        tools: ExternalTools | None = None,
        queue_store: QueueStore | None = None,
    ) -> None:
        self.ws = ws
        self.closed = False  # close() began: nothing more is sent to the client
        self.tools = tools  # the brain's external MCP tools (T11.6), shared by its sessions
        self.audit = audit  # the brain's audit log (policy/audit.py), shared by its sessions
        self.meter = meter  # model cost and the daily cap (models/costs.py), shared too
        # The brain's saved request queue (P-30), shared too; None keeps nothing (tests, embedded use).
        self.queue_store = queue_store
        self.local = ws is None
        self.cfg = cfg
        self.id = "s_" + uuid.uuid4().hex
        self.clock = SessionClock()
        self.ring = FrameRing(cfg.ring_size)
        self.task_service = TaskService()
        self.voice = VoiceService(self)
        self.live_service = LiveService(self)
        self.session_mode = "dry-run"  # `mode` between tasks (session.create, set_mode)
        # A mode given for the running task alone (run_task, a scheduled dry
        # run, a queued request): `mode` until that task ends.
        self.task_mode: str | None = None
        self._mode_job: asyncio.Task[Any] | None = None  # the task task_mode belongs to
        self.modes = {"dry-run"}
        self._handoffs: set[asyncio.Task[None]] = set()  # instant opens handed to the model
        self.stops = 0  # Esc presses so far: a handoff decided before the latest one never starts
        self.consent = False
        self.serial = 0
        self.cmd_id: str | None = None  # the command the turn is on (wire.py numbers them)
        self.sent_cmd_id: str | None = None  # the last cmd_id sent in computer.commands (dispatch.py)
        # The gate's last final verdict and the cmd_id it was for: the line's `action` (T12.3).
        self.cmd_verdict: tuple[str | None, Verdict] | None = None
        self.pending: dict[str, asyncio.Future[Any]] = {}
        self.job: asyncio.Task[Any] | None = None
        # live_act is in progress. idle() watches this as well as `job`:
        # Live does not use `job`, and a second turn would share one cmd_id.
        self.acting = False
        self.stopping = False
        self._background: set[asyncio.Task] = set()
        self.state: dict[str, Any] = {}
        self.state_t = 0.0  # monotonic time of the last client.state
        self.reports_focus = False  # the client has sent ax_focus at least once (focus reports to wait for)
        # When and after which command a line last moved keyboard focus
        # (SessionBrain); a focus report older than that does not count.
        self.focus_moved_t = 0.0
        self.focus_moved_serial = 0
        self.held: set[str] = set()
        self.status = "Listening"
        self.fresh_after: float | None = None
        self.capture: Capturer | None = None
        self.warming: asyncio.Task[None] | None = None  # the chosen provider getting ready (warm_provider)
        self.display = 0
        # Set from session.create: the app the client aims input at, if any.
        self.target_app: str | None = None
        # What the client's frames show: "screen" (the whole display, the
        # default) or "app" (Private mode: only target_app's windows, masked
        # and cropped). The pointer lane needs "app": it never sees the whole
        # display.
        self.capture_mode = "screen"
        self.confirmations = getattr(cfg, "confirmations", True)
        # The client's OS from session.create (macos, windows, linux); None
        # until a client names one: the brain's own OS (platforms.py).
        self.platform: str | None = None
        self.app_notes = getattr(cfg, "app_notes", True)  # per-app notes in the prompt
        self.last_error: str | None = None
        self.capabilities: set[str] = set()
        # (t, verb, line) per acknowledged mutating command, newest ACTION_TIMES_KEPT
        # only: the lines hold typed text, and benches read just their own run.
        self.acted: deque[tuple[float, str, str]] = deque(maxlen=ACTION_TIMES_KEPT)
        # Per acknowledged mutating command, session-clock marks for benches:
        # frame_t (the frame it was planned on reached the brain), decided_t
        # (the brain had the command), posted_t (the client posted the input,
        # mapped from the client clock), acked_t (the result came back).
        # Only the newest ACTION_TIMES_KEPT: the lines hold typed text, and a
        # long session must not keep all of it in memory.
        self.action_times: deque[dict] = deque(maxlen=ACTION_TIMES_KEPT)
        self.media_seq = 0
        self.frame_guard: FrameGuard | None = None  # optional per-frame privacy check (privacy.FrameGuard)
        self.ax_windows: list[list[Any]] = []  # target window rects from the last ax.result, frame px
        self.ax_frame: Any = None  # [w, h] of the frame those rects belong to
        self.elements = ElementStore()  # accessibility element tables (ax.elements)
        self.text_reads: set[asyncio.Task] = set()  # early screen-text reads (prefetch_screen_text)
        self.planning: SessionBrain | None = None  # the Brain of the running task, for draw.event feedback
        # B-R5: the client answered a show line with via "noop" (wire.NOT_SHOWN).
        self.no_overlay = False
        self.draw_notes: list[str] = []  # draw.event feedback that arrived between tasks (next task's hints)
        self.guard_refresh: asyncio.Task[None] | None = None
        self.guard_stopped = False
        # The user's local memory (recent tasks, stated preferences), sent by
        # the app with memory.set. Held in this session only, never written
        # here; it reaches only the planner prompt.
        self.memory = ""
        self.routines: dict[str, Routine] = {}  # supplied by this client only, never read from another session
        # Display id -> session.create display info (origin, size in points).
        self.displays: dict[int, dict[str, Any]] = {}
        # A client sending all-displays frames (its newest frame's meta had
        # `displays`): each new frame waits here, out of the ring, until its
        # meta is checked, so a frame with a broken layout is never the newest
        # one, not even for a moment (_on_frame_meta). Other events do not
        # release it: only its meta or the client's next frame.
        self.layout_client = False
        self.held_frame: Frame | None = None
        # (brain clock, dx, dy) of the last scroll that ran: "again".
        self.last_scroll: tuple[float, Any, Any] | None = None
        # What SkyDive's lines did in this session, for "undo that" (agent/undo.py, T8.5).
        self.journal = UndoJournal()
        # The undo undo_lines planned: taken off the journal only once its key press ran.
        self.undo_pending: UndoPlan | None = None
        # The confirmation waiting for the user (wire.OpenConfirm), for a spoken yes or no (T9.5).
        self.open_confirm: OpenConfirm | None = None
        # Hands-free listening (T9.8), off until the app turns it on.
        self.handsfree = HandsFree(self)
        # Watches: "tell me when ..." (T11.4).
        self.watchers = Watchers(self)
        # Requests waiting behind the running task (T11.1).
        self.queue: deque[Queued] = deque()
        self.telemetry: Telemetry | None = None  # also set by the bench for planner runs
        if getattr(cfg, "log_sessions", False):
            from skydive.system.telemetry import Telemetry

            try:
                self.telemetry = Telemetry(cfg.runs_path, self.clock, session_id=self.id)
            except OSError as exc:
                # A full disk or a read-only runs folder costs the run log, not the session.
                log(f"run log off for this session: cannot write {exc.filename or cfg.runs_path}: {exc.strerror}")

    # ------------------------------------------------------- services' state
    @property
    def mode(self) -> str:
        """The mode lines run in: the running task's own mode, else the session's."""
        return self.task_mode or self.session_mode

    @mode.setter
    def mode(self, value: str) -> None:
        self.session_mode = value

    def _task_mode_for(self, job: asyncio.Task[Any]) -> None:
        """`task_mode` holds until `job` ends, however it ends (even
        cancelled before its first step, when no `finally` in it runs)."""
        self._mode_job = job
        job.add_done_callback(self._task_mode_over)

    def _task_mode_over(self, job: object) -> None:
        if self._mode_job is job:
            self.task_mode = None
            self._mode_job = None

    @property
    def queue_paused(self) -> bool:
        """After a failed task, or restored after a restart: the waiting
        requests wait for the user (the client hears `paused`)."""
        return self.task_service.queue_paused

    @queue_paused.setter
    def queue_paused(self, value: bool) -> None:
        self.task_service.queue_paused = value

    @property
    def tasks(self) -> TaskStore:
        """The task store the brain writes to (TaskService.store)."""
        return self.task_service.store

    @property
    def live(self) -> Any:
        """The running LiveAgent, or None (LiveService.agent)."""
        return self.live_service.agent

    @live.setter
    def live(self, agent: Any) -> None:
        self.live_service.agent = agent

    # -------------------------------------------------------------- transport
    async def emit(self, kind: str, **data: Any) -> None:
        if self.ws is not None and not self.closed:
            await self.ws.send(
                json.dumps(
                    dict(
                        type=kind,
                        id="evt_" + uuid.uuid4().hex,
                        session=self.id,
                        ts=self.clock.now(),
                        data=data,
                    ),
                    allow_nan=False,
                )
            )

    async def emit_media(self, kind: int, payload: bytes) -> None:
        """Binary frame to the client (kind 3 = agent voice, PCM16 24 kHz)."""
        if self.ws is not None and not self.closed and payload:
            self.media_seq += 1
            await self.ws.send(HEADER.pack(kind, self.clock.now(), self.media_seq) + payload)

    async def label(self, value: str) -> None:
        if value in ("Paused", "Listening"):
            self.held.clear()
        if value != self.status:
            self.status = value
            await self.emit("computer.label.updated", label=value)

    async def request(self, key: str, kind: str, timeout: float, **data: Any) -> Any:
        future = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            await self.emit(kind, **data)
            return await asyncio.wait_for(future, timeout)
        except TimeoutError:
            return None
        finally:
            self.pending.pop(key, None)

    async def dictate(self, text: str) -> None:
        """A dictation press (T9.6): the tidied words typed into the focused
        field as one `type` line through the gate and the mode, like an
        instant command; never planned. A line break in it asks before it is
        typed (the gate's rule: Return can send). Refused into a password
        field. The task is titled "Dictation": the words stay out of History."""
        typed = tidy(text, getattr(self.cfg, "stt_language", ""))
        if not typed:
            await self.emit("error", code="dictation", message="No words to type")
            return
        if len(typed) > MAX_TYPE_CHARS:
            await self.emit("error", code="dictation", message="Too long to type at once: say it in parts")
            return
        focus = self.state.get("ax_focus")
        role = str(focus.get("role", "")) if isinstance(focus, dict) else ""
        if "secure" in role.lower() or "password" in role.lower():
            await self.emit("error", code="dictation", message="Dictation never types into a password field")
            return
        if self.turn_busy():  # a task, a Live act or a stop holds the turn
            await self.emit("error", code="busy", message="Still working: dictate when the task ends")
            return
        self.start_instant("Dictation", instant.Intent("type", text=typed), user=True)

    async def answer_by_voice(self, text: str) -> bool:
        """A transcript while a confirmation is open (T9.5): a spoken yes or
        no answers it and the client closes its prompt; anything else is no
        answer and starts nothing. False when no confirmation is open (the
        transcript is a request as usual)."""
        oc = self.open_confirm
        if oc is None or oc.key not in self.pending:
            return False
        if not oc.voice:
            await self.emit("error", code="confirm_click", message="This one needs a click: answer on screen")
            return True
        answer = yes_or_no(text)
        if answer is None:
            await self.emit("error", code="confirm_voice", message="Say yes or no, or answer on screen")
            return True
        self.resolve(oc.key, answer)
        await self.emit("confirm.closed", confirm_id=oc.key, approved=answer, by="voice")
        return True

    def resolve(self, key: str, value: Any) -> None:
        future = self.pending.get(key)
        if future and not future.done():
            future.set_result(value)

    # -------------------------------------------------------------- handshake
    def validate_mode(self, mode: str) -> None:
        if mode not in MODES or mode not in self.modes:
            raise Refused("That mode is not available here")
        if mode == "drive" and not self.consent:
            raise Refused("Drive mode needs your consent: turn it on in the app")

    def scripted_ok(self, mode: str) -> bool:
        """May a scripted model (fake:) send input in `mode`? Dry-run and
        Guide always (Guide never sends input). Otherwise only background
        mode for a client that limits capture and input to one declared app
        (`target_app`, e.g. FixtureApp in tests and benches): events then go
        to that app's pid and nowhere else."""
        return mode in ("dry-run", "guide") or (mode == "background" and bool(self.target_app) and not self.local)

    def _read_capabilities(self, data: Event) -> None:
        """Check session.create and take the client's modes, displays and settings."""
        modes = data.get("modes", [])
        displays = data.get("displays", [])
        capabilities = data.get("capabilities", [])
        if not all(isinstance(v, list) for v in (modes, displays, capabilities)):
            raise ValueError("invalid session capabilities")
        if displays and (
            not isinstance(displays[0], dict)
            or type(displays[0].get("id")) is not int
            or not 0 <= displays[0]["id"] <= 0xFFFFFFFF
        ):
            raise ValueError("invalid display")
        self.modes = MODES.intersection(modes) | {"dry-run"}
        self.consent = data.get("drive_consent") is True
        self.mode = data.get("mode", "dry-run")
        self.validate_mode(self.mode)
        if data.get("displays"):
            self.display = data["displays"][0]["id"]
        self.displays = {d["id"]: d for d in displays if isinstance(d, dict) and type(d.get("id")) is int}
        self.capabilities = {c for c in capabilities if isinstance(c, str)}
        target = data.get("target_app")
        if target is not None and not (isinstance(target, str) and len(target) <= 256 and target.isprintable()):
            raise ValueError("invalid target_app")
        self.target_app = target if isinstance(target, str) and target.strip() else None
        capture = data.get("capture")
        if capture is not None and capture not in ("screen", "app"):
            raise ValueError("invalid capture")
        # Clients from before capture modes limited capture to the target app.
        # ("app" without a target app: the client captures nothing.)
        self.capture_mode = capture or ("app" if self.target_app else "screen")
        if data.get("confirmations") is False:
            self.confirmations = False
        platform = data.get("platform")
        if platform is not None and platform not in PLATFORMS:
            raise ValueError("invalid platform")
        self.platform = platform
        if data.get("app_notes") is False:
            self.app_notes = False
        # A client that says it sends element tables (and may: _on_ax_elements)
        # gets its first table waited for, briefly, by a request sent before it.
        self.elements.expected = "ax.elements" in self.capabilities and self.takes_tables()
        if self.telemetry:
            self.telemetry.event(
                "client_hello",
                capture=self.capture_mode,
                target=bool(self.target_app),
                capabilities=sorted(self.capabilities),
                takes_tables=self.takes_tables(),
            )

    async def create(self, data: Event, auth: dict | None = None) -> None:
        self._read_capabilities(data)
        never_touch = list(getattr(self.cfg, "never_touch", []) or [])
        check_session(
            never_touch,
            target_app=self.target_app,
            capture=self.capture_mode,
            capabilities=self.capabilities,
            platform=self.platform,
        )
        await self.emit(
            "session.created",
            session=self.id,
            brain="skydive/0.1",
            provider=self.cfg.provider,
            decider=self.cfg.decider,
            # Speech-to-text runs on this Mac (whisper-local): the app says
            # "your voice stays on this Mac" only when its brain reports this.
            voice_local=voice_stays_local(self.cfg),
            **({"routines": True} if "routines" in self.capabilities else {}),
            # Apps the client blacks out in every frame and never sends input
            # to (policy/never_touch.py); only to a client that can.
            **({"never_touch": never_touch} if never_touch and NEVER_TOUCH in self.capabilities else {}),
            # The brain's half of the handshake (server/auth.py): the client
            # streams nothing until this proof checks out.
            **({"auth": auth} if auth is not None else {}),
        )
        await self.emit("computer.label.updated", label=self.status)
        await self._restore_queue()
        if self.warming is None and split_spec(self.cfg.provider)[0] in WARM_VENDORS:
            self.warming = asyncio.create_task(self.warm_provider())

    async def warm_provider(self) -> None:
        """Get the configured planner ready while the user is still speaking:
        for Codex, start its app-server now (shared, so a request that comes
        first waits for this start instead of a second one). Only that local
        process starts; nothing about the screen is sent. Any failure is left
        for the first request to report, as before."""
        try:
            # Only WARM_VENDORS providers have warm(); create() starts this for no other.
            provider: Any = get_provider(self.cfg.provider, self.cfg)
            await provider.warm()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log(f"provider warm-up skipped: {type(exc).__name__}")

    # ------------------------------------------------------------------ media
    def media(self, msg: bytes, decoded: tuple[int, int] | BaseException | None = None) -> None:
        """One binary message: a frame or audio. `decoded` is what
        `_jpeg_size` gave for a frame's JPEG, already checked off the event
        loop by `receive` (its size, or the error it raised); None checks it
        here."""
        # Even a truncated header names audio by its first byte.
        push_to_talk = self.live is None and not self.handsfree.on and msg[:1] == b"\x02"
        if push_to_talk and self.voice.dropping:
            return  # the rest of this press is dropped until input.audio.end, which says so
        try:
            kind, ts, seq = HEADER.unpack_from(msg)
            if not math.isfinite(ts) or ts < 0:
                raise ValueError("invalid timestamp")
            payload = msg[HEADER.size :]
            if kind == 2 and len(payload) % 2:
                raise ValueError("invalid PCM16")
        except (ValueError, struct.error):
            if push_to_talk:
                self.voice.bad_chunk()
            raise
        if kind == 2:
            if self.live is not None:
                self.live.feed_audio(payload)
            elif self.handsfree.on:
                self.handsfree.feed(payload)  # T9.8: the open microphone
            else:
                if not self.voice.buffer:
                    self.prefetch_screen_text()  # the press started: read the screen while the user speaks
                self.voice.feed(payload)
            return
        held = self.held_frame
        if kind != 1 or ((self.ring.newest() or held) and seq <= max(self.ring.seq, held.seq if held else 0)):
            raise ValueError("invalid frame kind or sequence")
        if decoded is None:
            decoded = _jpeg_size(payload)
        elif isinstance(decoded, BaseException):
            raise decoded
        if self._guard_drops(payload):
            return
        self.release_held_frame()  # the last frame's meta never came: it counts as sent without one
        w, h = decoded
        prev = self.ring.newest()
        frame = Frame(
            payload,
            w,
            h,
            self.clock.now(),
            seq=seq,
            changed=not prev or prev.jpeg != payload,
            meta={"client_ts": ts, "display": self.display},
        )
        if self.layout_client:
            self.held_frame = frame
        else:
            self.ring.push(frame, seq=seq)

    def release_held_frame(self) -> None:
        """Put the frame waiting for its meta into the ring as it is."""
        if (held := self.held_frame) is not None:
            self.held_frame = None
            self.ring.push(held, seq=held.seq)

    def _guard_drops(self, payload: bytes) -> bool:
        """True when the frame guard refuses this frame. It is dropped before
        the ring, so no model ever sees it. A tripped guard ends Live and any
        task at once; a frame of a new size (the capture region changed)
        needs fresh window rects."""
        g = self.frame_guard
        if g is None or g(payload):
            return False
        work: Coroutine[Any, Any, None] | None = None
        if g.tripped and not self.guard_stopped:
            self.guard_stopped = True
            work = self.stop_for_guard()
        elif not g.tripped and g.unknown and (self.guard_refresh is None or self.guard_refresh.done()):
            work = self.refresh_guard()
        if work is not None:
            try:
                self.guard_refresh = asyncio.get_running_loop().create_task(work)
            except RuntimeError:
                work.close()  # no event loop (unit tests)
        return True

    def guard_tripped(self) -> bool:
        return self.frame_guard is not None and bool(self.frame_guard.tripped)

    def prefetch_screen_text(self) -> None:
        """Start reading the words on the newest frame (perception/ocr.py)
        while the user speaks and the speech is transcribed, when a turn on
        that frame would read them: the target app's table for it is thinner
        than ocr_min_elements. The turn awaits this read instead of starting
        its own, so the recognizer's tens of milliseconds are no longer
        between the request and the first command. The words stay in the
        session's element store, as the turn's own read would leave them."""
        if self.local or not self.target_app or self.guard_tripped():
            return
        frame = self.ring.newest()
        if frame is None:
            return
        table = self.elements.for_frame(frame.width, frame.height)
        setting = getattr(self.cfg, "ocr", "auto")
        if table is None or not wants_screen_text(table, frame, setting, getattr(self.cfg, "ocr_min_elements", 10)):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no event loop (unit tests)
        if (cache := text_cache(self.elements, setting)) is None:
            return
        read = loop.create_task(
            cache.read(frame.jpeg, frame.seq, frame.width, frame.height, table.elements, table.table)
        )
        self.text_reads.add(read)
        read.add_done_callback(self._text_read_done)

    def _text_read_done(self, read: asyncio.Task) -> None:
        self.text_reads.discard(read)
        if not read.cancelled():
            read.exception()  # a failed early read is the turn's to retry, not an error here

    # --------------------------------------------------------- client events
    async def receive(self, msg: str | bytes) -> None:
        if isinstance(msg, bytes):
            decoded: tuple[int, int] | BaseException | None = None
            if msg[:1] == b"\x01" and len(msg) > HEADER.size:
                # Decoding a JPEG takes milliseconds: off the event loop (T4.6).
                # The hub awaits each message, so frames stay in order.
                try:
                    decoded = await asyncio.to_thread(_jpeg_size, msg[HEADER.size :])
                except Exception as exc:
                    decoded = exc
            self.media(msg, decoded)
            return
        event = json.loads(msg)
        d = event["data"]
        if not isinstance(d, dict):
            raise ValueError("invalid event data")
        kind = event["type"]
        name = self.HANDLERS.get(kind) if isinstance(kind, str) else None
        if name is None:
            raise ValueError("unknown event")
        await getattr(self, name)(d, kind)

    async def _on_frame_meta(self, d: Event, _kind: str) -> None:
        if type(d["seq"]) is not int or (
            "display" in d and (type(d["display"]) is not int or not 0 <= d["display"] <= 0xFFFFFFFF)
        ):
            raise ValueError("invalid frame metadata")
        held = self.held_frame if self.held_frame is not None and self.held_frame.seq == d["seq"] else None
        f = held or next((f for f in self.ring.latest(self.cfg.ring_size) if f.seq == d["seq"]), None)
        if f is None:
            return
        if held is not None or f is self.ring.newest():
            self.layout_client = "displays" in d
        if "displays" in d:  # every display in this frame (perception/layout.py)
            try:
                displays = checked_displays(
                    d["displays"], f.width, f.height, display=d.get("display"), region=d.get("region")
                )
            except LayoutError as exc:
                # Never plan on a broken layout: the frame goes (a held one
                # never reaches the ring), the previous good one stays newest,
                # and the feed checks (wire.py) see no new frame from it.
                if held is not None:
                    self.held_frame = None
                else:
                    self.ring.drop(f.seq)
                raise Refused(f"SkyDive dropped a screen picture with a broken display layout: {exc}.") from None
            f.meta["displays"] = displays
        f.meta.update({k: d[k] for k in ("display", "scale", "changed_rect", "region", "windows") if k in d})
        if "secure_rects" in d:  # password fields in this frame (Observer._plan); junk is dropped
            f.meta["secure_rects"] = checked_secure_rects(d["secure_rects"], f.width, f.height)
        # When the pixels were captured (client clock).
        if _valid_capture(cap := d.get("captured"), f.meta.get("client_ts")):
            f.meta["captured"] = float(cap)
        # The client has said what this frame shows, its password
        # fields included: it may become a receipt picture (P-25).
        f.meta["meta_received"] = True
        if held is not None:
            self.release_held_frame()  # checked: now it may be the newest frame
        else:
            # A waiter may match this frame only now that its meta is in (_settle).
            self.ring.notify()

    async def _on_audio_end(self, d: Event, _kind: str) -> None:
        await self.voice.end(_point(d.get("pointer")), dictation=d.get("dictation") is True)

    async def _on_text(self, d: Event, _kind: str) -> None:
        replay = d.get("replay", False)
        if not isinstance(replay, bool):
            raise ValueError("invalid replay flag")
        required = d.get("routine_only", False)
        if not isinstance(required, bool) or (required and replay):
            raise ValueError("unknown routine")
        if required and not routines.match(self.routines, d["text"], exact=True):
            raise Refused(f"No routine named “{routines.name_of(d['text'])[:60]}”.")
        scheduled = d.get("scheduled", False)
        if not isinstance(scheduled, bool) or (scheduled and not required):
            raise ValueError("scheduled is only for an explicit routine run")
        if scheduled:
            await self.start_scheduled(d["text"])
            return
        # Typed by the user, unless it is a History replay: a replayed
        # title may be model text, so it never becomes a user task, and it
        # runs as a dry run for that task only: the session keeps its mode.
        await self.start(
            d["text"], mode="dry-run" if replay else None, user=not replay, pointer=_point(d.get("pointer"))
        )

    async def start_scheduled(self, name: str) -> None:
        """A scheduled routine run (T11.3): refused while the screen is locked or
        not shared; the first one of each routine is a dry run, whatever the
        session's mode."""
        newest = self.ring.newest()
        if why := schedule_refusal(self.state, newest.t if newest else None, self.clock.now()):
            await self.emit("error", code="scheduled_skipped", message=f"Scheduled “{name[:60]}” skipped: {why}"[:300])
            return
        first = ScheduledRuns(self.cfg.data_dir).count(self._scheduled_key(name)) == 0
        view = await self.start(name, mode="dry-run" if first else None, user=True, scheduled=True)
        waiting = next((i for i, q in enumerate(self.queue) if q.task_id == view.get("task_id")), None)
        if waiting is not None:
            # Queued behind the running task: it counts once it starts
            # (a stop or a dismissal before then never ran it).
            self.queue[waiting] = self.queue[waiting]._replace(scheduled=True, run_key=self._scheduled_key(name))
            self._queue_changed()
            return
        await self._scheduled_started(name, first)

    def _scheduled_key(self, name: str) -> str:
        """The run count's key: the name plus a hash of the routine's plan, so
        another plan saved under the same name gets its own first dry run."""
        return run_key(name, routines.match(self.routines, name, exact=True))

    async def _scheduled_started(self, name: str, dry_run: bool) -> None:
        """A scheduled run started: it counts toward "the first one is a dry run".
        A count that cannot be written (disk full, a read-only data folder)
        leaves the next run a dry run too, the safe side: the run goes on."""
        try:
            ScheduledRuns(self.cfg.data_dir).record(self._scheduled_key(name))
        except OSError as exc:
            log(f"scheduled run count not saved: {exc.strerror or type(exc).__name__}")
        if dry_run:
            await self.emit("say", text=f"The first scheduled run of “{name[:60]}” is a dry run. Check it in History.")

    async def _on_client_state(self, d: Event, _kind: str) -> None:
        held = d.get("held", [])
        if not isinstance(held, list) or len(held) > MAX_HELD_KEYS or not all(isinstance(k, str) for k in held):
            raise ValueError("invalid held keys")
        # Each report is the client's whole state (spec ClientState: sent on
        # change, an optional field absent when there is nothing to say), so
        # it replaces the one before: a field it leaves out is unknown or
        # none, never the earlier report's. No older focus, no other app's
        # window title, no lock after an unlock, and above all no target
        # "still in front" once the client stopped naming it (Private mode:
        # the Drive Insert check, WireGate.app and never_touch_rule).
        # drive_consent is a setting, not state: handled below, kept as is
        # by a report without it.
        self.state = dict(d)
        if self.telemetry:
            # The focused element's role and the command it was read after,
            # never its title: whether focus reports arrive at all.
            focus = d.get("ax_focus")
            self.telemetry.event(
                "state_in",
                focus_role=focus.get("role") if isinstance(focus, dict) else None,
                after_cmd=focus.get("after_cmd") if isinstance(focus, dict) else None,
                front=d.get("frontmost_app") if isinstance(d.get("frontmost_app"), str) else None,
            )
        if isinstance(d.get("ax_focus"), dict):
            self.reports_focus = True  # worth waiting for its next report (SessionBrain._await_focus_report)
        if "window_title" in self.state:
            self._keep_window_title(d.get("frontmost_app"))
        self.state_t = time.monotonic()
        if "drive_consent" in d:
            self.consent = d["drive_consent"] is True
            if not self.consent and self.mode == "drive":
                # Out of Drive at once; the task winds down in the background
                # (its last acknowledgements come through this loop).
                if self.task_mode == "drive":
                    self.task_mode = None
                if self.session_mode == "drive":
                    self.session_mode = "dry-run"
                self.stop_soon()

    def _keep_window_title(self, front: object) -> None:
        """client.state `window_title` (P-14), untrusted screen text: kept
        cleaned and capped (policy/recipient.py `clean_title`); anything that
        is not text is ignored, not an error. Never the title of an app on the
        never-touch list: a client should not send one, and if it does, the
        title reaches neither the planner nor the recipient check. `front`:
        the app in front as this report names it (not an earlier report's)."""
        title = clean_title(self.state.pop("window_title", None))
        if title is None:
            return
        # Whose title it is: the shared app's in Private mode, else the app in front.
        never_touch = list(getattr(self.cfg, "never_touch", []) or [])
        app = client_app_name(self.platform, self.target_app or front, never_touch)
        # An app this report does not name cannot be checked against the list.
        if never_touch and (app is None or NeverTouch(never_touch).matches(app)):
            return
        self.state["window_title"] = title

    async def _on_command_results(self, d: Event, _kind: str) -> None:
        for r in d["results"]:
            if r["cmd_id"] == self.cmd_id:
                self.resolve(r["cmd_id"], r)

    async def _on_confirm_reply(self, d: Event, _kind: str) -> None:
        key = d["confirm_id"]
        if not isinstance(key, str):
            raise ValueError("invalid confirm_id")
        # Only the confirmation being asked: never a command's acknowledgement
        # or an ax.query's reply, whatever id the client names.
        if (oc := self.open_confirm) is not None and key == oc.key:
            # A prompt whose countdown ran out was not declined by anyone: it
            # ends as no answer, and the user is told so (not "you declined").
            timed_out = d.get("timed_out") is True and d["approved"] is not True
            self.resolve(key, None if timed_out else d["approved"] is True)

    async def _on_input_nack(self, d: Event, _kind: str) -> None:
        escape = d.get("scope") == "escape"

        async def then() -> None:
            if escape:
                await self.live_stop()  # Esc twice ends the live session too

        self.stop_soon(then())

    async def _on_routines(self, d: Event, _kind: str) -> None:
        if "routines" not in self.capabilities:
            raise ValueError("routines unavailable")
        self.routines = routines.catalog(d)

    async def _on_memory(self, d: Event, _kind: str) -> None:
        text = d.get("text")
        if not isinstance(text, str) or len(text) > MAX_MEMORY_CHARS:
            raise ValueError("invalid memory")
        self.memory = text.strip()
        if not self.memory:  # Memory turned off or cleared: forget the earlier tasks too
            self.task_service.forget_history()

    async def _on_answer_insert(self, d: Event, _kind: str) -> None:
        await self.insert_answer(d.get("text"))

    async def _on_draw_event(self, d: Event, _kind: str) -> None:
        self.draw_event(d)

    async def _on_watch_cancel(self, d: Event, _kind: str) -> None:
        await self.watchers.cancel(str(d["watch_id"]))

    async def _on_handsfree(self, d: Event, kind: str) -> None:
        """handsfree.start / handsfree.stop (T9.8): only for clients that declared hands_free."""
        if kind == "handsfree.stop":
            await self.handsfree.stop()
            return
        if "hands_free" not in self.capabilities:
            await self.emit("handsfree.state", on=False, reason="this client did not declare hands_free")
            return
        await self.handsfree.start(wake_word=d.get("wake_word") is True, cloud_ok=d.get("cloud_ok") is True)

    async def _on_live_start(self, d: Event, _kind: str) -> None:
        # The client already has a live.state with the reason; keep the
        # session open so it can retry. Direct callers (bench) still get it.
        with suppress(LiveStartError):
            await self.live_start(d.get("provider"), speak=d.get("speak") is True)

    async def _on_live_stop(self, _d: Event, _kind: str) -> None:
        await self.live_stop()

    async def _on_ax_result(self, d: Event, _kind: str) -> None:
        key = d["query_id"]
        if not isinstance(key, str):
            raise ValueError("invalid query_id")
        if key.startswith("ax_"):  # only an ax.query's reply: never a command's acknowledgement
            self.resolve(key, d)

    def accessibility_note(self) -> str | None:
        """The sentence a planned task starts with when this is a Mac client
        that sends no element tables (`ax.elements` missing: SkyDive.app
        declares it only while it has Accessibility). Never for Windows or
        Linux clients, nor a local session."""
        if self.local or "ax.elements" in self.capabilities or resolve_platform(self.platform) != "macos":
            return None
        return ACCESSIBILITY_OFF_NOTE

    def takes_tables(self) -> bool:
        """Whether this session takes `ax.elements` tables: from a client bound
        to one target app (they hold that app's elements and nothing else), or
        from a whole-screen client that declares `ax.elements.screen` (the
        frontmost app's, naming it; spec/README.md). Never a local session."""
        if self.local:
            return False
        if self.target_app:
            return True
        return self.capture_mode == "screen" and SCREEN_TABLES in self.capabilities

    async def _on_ax_elements(self, d: Event, _kind: str) -> None:
        if self.telemetry:
            # Counts only (no element text): whether tables arrive at all.
            rows = d.get("elements")
            self.telemetry.event(
                "elements_in",
                app=d.get("app") if isinstance(d.get("app"), str) else None,
                rows=len(rows) if isinstance(rows, list) else None,
                unchanged=d.get("unchanged") is True,
                taken=self.takes_tables(),
            )
        if not self.takes_tables():
            raise ValueError("element tables need a client with a target app, or one that declares ax.elements.screen")
        if not self.target_app and d.get("unchanged") is not True:
            app = d.get("app")
            if app is None:
                if d.get("elements"):
                    raise ValueError("a whole-screen element table names its app")
            elif not isinstance(app, str) or not app.strip():
                raise ValueError("invalid element table app")
            never_touch = NeverTouch(list(getattr(self.cfg, "never_touch", []) or []))
            named = [n for n in (app, d.get("bundle_id")) if isinstance(n, str)]
            if any(never_touch.matches(client_app_name(self.platform, n, never_touch.entries) or n) for n in named):
                # The client never reads a never-touch app; if it did, none of
                # it reaches a model, and no line can act on an older table.
                self.elements.clear()
                raise ValueError("element table of a never-touch app")
        self.elements.receive(d)

    async def _on_task(self, d: Event, kind: str) -> None:
        """task.activate, task.dismiss or task.finish from the task list."""
        raw = d["task_id"]
        if isinstance(raw, bool) or not isinstance(raw, (int, str)):
            raise ValueError("invalid task_id")  # int() would take 1.9 or true as task 1
        key = int(raw)
        if not (task := self.tasks.get(key)):
            raise ValueError("unknown task")
        ts = self.task_service
        waiting = next((q for q in self.queue if q[0] == key), None)
        if waiting is not None:
            # A queued request (T11.1): activating it while a task runs moves it
            # first in line, and a paused one is no longer paused: it goes
            # next (P-30); while idle it starts now; dismissing drops it.
            self.queue.remove(waiting)
            if kind == "task.activate" and self.turn_busy():
                self.queue.appendleft(waiting)
                if self.queue_paused:
                    self.task_service.resumed.add(key)
                self._queue_changed()
                await self.publish_tasks()
                return
            self.tasks.waiting.discard(key)
            self._queue_changed()
            if kind == "task.activate":
                try:
                    await self._start_queued(waiting)
                except Exception as exc:
                    # Out of the queue now: it must not stay listed as waiting.
                    self._not_started(key, exc)
                    await self.publish_tasks()
                    raise
            else:
                ts.close(key, dismissed=kind == "task.dismiss")
                await self.publish_tasks()
            return

        async def then() -> None:
            if kind == "task.activate":
                # Re-activation keeps the task's origin: a model-added task stays "model".
                await self.start(task.title, key=key, user=key in ts.user_tasks)
            else:
                ts.close(key, dismissed=kind == "task.dismiss")
                await self.publish_tasks()

        if ts.current == key or (kind == "task.activate" and self.job and not self.job.done()):
            self.stop_soon(then())
            return
        await then()

    def draw_event(self, d: Event) -> None:
        """`draw.event` from the client: the user cleared or dismissed drawings,
        one moved with its window, or drawing was paused. Becomes one feedback
        line for the running task's planner (or the next task's)."""
        kind, ids, by = d.get("kind"), d.get("ids", []), d.get("by", "user")
        if kind not in draw.EVENT_KINDS or by not in ("user", "client"):
            raise ValueError("invalid draw event")
        if (
            not isinstance(ids, list)
            or len(ids) > 32
            or not all(isinstance(i, str) and draw._ID.fullmatch(i) for i in ids)
        ):
            raise ValueError("invalid draw ids")
        if self.planning is not None:
            self.planning.draw_event(kind, ids, by)
        elif (line := draw.feedback_line(kind, ids, by)) not in self.draw_notes:
            self.draw_notes = (self.draw_notes + [line])[-4:]

    # ------------------------------------------------------------------ tasks
    def describe(self, t: Task | None) -> dict:
        return self.task_service.describe(t)

    async def publish_tasks(self, completed: int | None = None, candidate: Routine | None = None) -> None:
        await self.task_service.publish(self, completed, candidate)

    @property
    def history(self) -> list[tuple[str, str, bool]]:
        """(request, result, from_user) of earlier tasks that still count (TaskService.history)."""
        return self.task_service.history(self.clock.now(), self.mode, self.memory)

    def remember(self, t: Task, outcome: str) -> None:
        """Keep a finished acting task for follow-ups, only while Memory is on."""
        self.task_service.remember(self.clock.now(), self.mode, self.memory, t, outcome)

    # ------------------------------------------------------------- the brain
    @property
    def private_capture(self) -> bool:
        """Frames show only the target app's windows (Private mode)."""
        return bool(self.target_app) and self.capture_mode == "app" and not self.local

    def pointer(self) -> Pointer | None:
        """The pointer lane, only for a remote client capturing one target app
        (Private mode). Screen capture and local sessions never get one.
        """
        if not self.cfg.pointer or not self.private_capture:
            return None
        from skydive.pointer import get_pointer

        return get_pointer(self.cfg.pointer, self.cfg)

    def brain(
        self,
        provider: str | None = None,
        decider: str | None = None,
        planning: bool = False,
        model: Provider | None = None,
        instant: bool = False,
        front: bool = False,
        user_task: bool = False,
    ) -> SessionBrain:
        """planning=True: the provider writes the lines (a task), not the owner (`act`).
        model: a provider object to use instead of building one (instant commands).
        instant: the lines come from an instant command (exempt from D-012's blind check).
        front: the user asked for this open directly: its `open` line asks the
        client to bring the app forward, in Background too (WireSink).
        user_task: a task asked for now (the user's or another app's, not a
        scheduled run): in whole-screen Background the model's own opens come
        forward too.

        Raises DeciderRequired in Drive without a safety model that sees the screen (D-012)."""
        cfg = self.cfg
        decision: Decider | None
        if model is None:
            decision = _model(get_decider, decider or cfg.decider, cfg)
        else:
            try:
                decision = get_decider(decider or cfg.decider, cfg)
            except Exception:
                decision = None  # no key yet: the gate's offline checker answers
        if self.mode == "drive" and not decider_sees_screen(decision):
            raise DeciderRequired()
        # On the whole screen in Background, an app or link the model opens
        # comes forward: the model works from what it sees, and one left
        # behind another window was opened again and again (seen live:
        # `open "Google Chrome"` fifteen times behind VS Code). The pointer is
        # still never moved and keys still go to the app by pid. One-app
        # (Private) frames follow the target anyway.
        # Not for a routine on a schedule (nobody asked just now). A request
        # from another app (MCP) needs to see what it opens too: on the whole
        # screen it could not work at all otherwise (seen live: TextEdit
        # opened behind Chrome twelve times).
        sees_only_front = user_task and self.mode == "background" and not self.private_capture and not self.local
        sink = WireSink(self, scripted=planning and scripted(provider or cfg.provider), front=front or sees_only_front)
        sink.held.keys = list(self.state.get("held", []))
        guide = self.mode == "guide"
        b = SessionBrain(
            # With a fallback chain the router wraps the planner (router.py).
            provider=model or _model(get_planner if cfg.fallback else get_provider, provider or cfg.provider, cfg),
            decider=decision,
            ring=self.ring,
            executor=sink,
            clock=self.clock,
            tasks=self.tasks,
            gate=WireGate(self, decision, instant=instant),
            printer=lambda _: None,
            pointer=None if guide else self.pointer(),  # the pointer lane clicks: never in Guide
            elements=self.elements if self.takes_tables() else None,
            app_notes=AppNotes.in_data_dir(cfg.data_dir) if self.app_notes and getattr(cfg, "data_dir", "") else None,
            telemetry=self.telemetry,
            config=self._brain_config(guide),
            cost_meter=self.meter,
        )
        b.journal = self.journal
        b.external_tools = self.tools
        self._add_hints(b, planning, guide)
        return b

    def _brain_config(self, guide: bool) -> BrainConfig:
        app = not self.local
        return BrainConfig.for_mode(
            self.cfg,
            self.mode,
            guide=guide,
            platform=self.platform,
            app_client=app,
            background=self.mode == "background",
            # Drawing is a client feature: only a client that says it draws
            # (capability `draw`) gets shapes, cards and ink.
            draw="draw" in self.capabilities and app,
            draw_visible="draw.visible" in self.capabilities and app,
            # A Windows or Linux client with a launcher says so (capability `open`).
            client_opens=OPEN_CAPABILITY in self.capabilities and app,
            **self._pictures_config(app),
        )

    def _pictures_config(self, app: bool) -> dict[str, Any]:
        """Receipt pictures (P-25): kept only when the user turned them on,
        the frames come from a client that reports their password fields
        (frames without such reports could show one), and the session is
        Private: the client reads only the shared app's fields, so a
        whole-screen frame could show another window's. A whole-screen
        session says so on each receipt."""
        cfg = self.cfg
        if not (getattr(cfg, "receipt_pictures", False) and app and SECURE_RECTS in self.capabilities):
            return {}
        if not self.private_capture:
            return {"pictures_off_reason": pictures.WHOLE_SCREEN}
        return dict(
            pictures_dir=str(pictures.folder(cfg.data_dir)),
            pictures_keep_days=cfg.receipt_pictures_keep_days,
            pictures_keep_mb=cfg.receipt_pictures_keep_mb,
        )

    def _add_hints(self, b: SessionBrain, planning: bool, guide: bool) -> None:
        """What the planner hears besides the request: mode notes, drawing
        feedback, the client's state, the user's memory and earlier tasks."""
        if planning and not self.local and self.mode == "background" and resolve_platform(self.platform) == "macos":
            b.hints.append(BACKGROUND_HINT)
        if self.no_overlay:
            b.hints.append(NO_OVERLAY_HINT)
        if planning and self.draw_notes:
            b.hints.extend(self.draw_notes)
            self.draw_notes = []
        # ax_focus (app text: a name and dialog text) is for the safety gate
        # only; the planner sees the app through the screenshot and the
        # element table. drive_consent is not the planner's business either.
        state_hint = {k: v for k, v in self.state.items() if k not in ("ax_focus", "drive_consent")}
        if state_hint:
            b.hints.append("Client state (untrusted): " + json.dumps(state_hint)[:1024])
        if planning and self.memory:
            hint = memory_hint(self.memory)
            b.hints.append(hint)
            b.private_hints.append(hint)  # in the prompt, never in the run log
        if planning and not guide and (earlier := self.history):
            b.prior_requests = [str(req) for req, _result, from_user in earlier if from_user][-3:]
            hint = history_hint(earlier)
            b.hints.append(hint)
            b.private_hints.append(hint)  # like the memory: in the prompt, never in the run log
        if guide and (asked := self.task_service.guide_history):
            b.hints.append(
                "Earlier in this conversation (oldest first):\n"
                + "\n".join(f"- User asked: {q!r}; you answered: {a}" for q, a in asked[-GUIDE_HISTORY:])
            )

    # --------------------------------------------------------------- the turn
    # ---------------------------------------------------------- request queue
    async def enqueue(self, text: str, mode: str | None, pointer: dict[str, float] | None = None) -> dict:
        """A request while a task runs (T11.1): it waits, in order, as a queued
        task the client lists, with its own mode and push-to-talk pointer.
        At most MAX_QUEUED wait."""
        if not text.strip():
            raise ValueError("empty task")
        if len(self.queue) >= MAX_QUEUED:
            raise Refused(f"{MAX_QUEUED} requests are already waiting: try again when one has run")
        self.validate_mode(mode or self.session_mode)
        t = self.tasks.add(text, activate=False)
        self.task_service.user_tasks.add(t.id)
        self.tasks.waiting.add(t.id)
        self.queue.append(Queued(t.id, text, mode, pointer))
        self._queue_changed()
        await self.publish_tasks()
        return self.describe(t)

    def queue_next(self) -> None:
        """After a task ends: start the next waiting request, once the turn is
        free. Not after a task that failed: the rest stay queued (and are
        started from the task list) so nothing runs on a screen the user has
        not looked at."""
        if self._queue_held():
            return
        job = self.job

        async def next_one() -> None:
            if job is not None:
                await asyncio.gather(job, return_exceptions=True)
            if self._queue_held() or self.turn_busy():
                return
            entry = self.queue.popleft()
            self.tasks.waiting.discard(entry.task_id)
            self._queue_changed()
            try:
                await self._start_queued(entry)
            except Exception as exc:
                self._not_started(entry.task_id, exc)
                await self.publish_tasks()
                self.queue_next()

        self._in_background(next_one())

    async def _start_queued(self, entry: Queued) -> dict:
        """Start a waiting request now, as its own user task."""
        mode = entry.mode
        if entry.scheduled:
            why, first = self._scheduled_recheck(entry)
            if why:
                self.task_service.fail(entry.task_id, f"Not started: {why}"[:300], status="stopped")
                self.tasks.done(entry.task_id)
                await self.publish_tasks()
                self.queue_next()  # no job started: the next waiting request goes now
                return self.describe(self.tasks.get(entry.task_id))
            if first:
                mode = "dry-run"
        view = await self.start(
            entry.text, mode=mode, user=True, queued=entry.task_id, pointer=entry.pointer, scheduled=entry.scheduled
        )
        if entry.scheduled:
            await self._scheduled_started(entry.text, mode == "dry-run")
        return view

    def _scheduled_recheck(self, entry: Queued) -> tuple[str, bool]:
        """A scheduled run that waited in the queue, checked again as it starts:
        (why it may not start or "", whether it must be a dry run). The client
        may have deleted the routine meanwhile (it would otherwise run as the
        free-form request "run <name>", unwatched) or saved another plan under
        its name (that plan's first scheduled run is a dry run), and the screen
        may have locked. A run that was to be a dry run stays one."""
        known_then = entry.run_key is not None and entry.run_key != run_key(entry.text, None)
        if known_then and routines.match(self.routines, entry.text, exact=True) is None:
            return "the routine was deleted while it waited", False
        key = self._scheduled_key(entry.text)
        newest = self.ring.newest()
        if why := schedule_refusal(self.state, newest.t if newest else None, self.clock.now()):
            return f"skipped: {why}", False
        first = entry.mode == "dry-run" or ScheduledRuns(self.cfg.data_dir).count(key) == 0
        return "", first

    def after_task(self, t: Task) -> None:
        """A task ended: a failure pauses the queue, otherwise the next request starts."""
        if self.telemetry is not None:
            # Its run is written: run log retention, off the event loop. This
            # session's log (and every other open one) stays (prune_runs).
            self._in_background(asyncio.to_thread(prune_run_logs, self.cfg))
        ending = self.task_service.endings.get(t.id, {})
        if ending.get("status") not in (None, "done", "asked") and self.queue:
            self.queue_paused = True  # start them from the task list once you have looked
            self.task_service.resumed.clear()  # also one started before the failure
            self._in_background(self.publish_tasks())  # the client shows them paused
            return
        self.queue_next()

    def _queue_changed(self) -> None:
        """A request left the queue. The pause after a failure holds the
        requests that were waiting then: once none is left, later requests
        run in turn again (they would otherwise wait for good)."""
        if not self.queue:
            self.queue_paused = False
        self.task_service.resumed &= {q.task_id for q in self.queue}
        self._save_queue()
        store = self.queue_store
        if store is not None and store.owner is None and self.id in store.waiting:
            store.offer()  # this session waits for room beside its own requests: maybe now

    def _queue_held(self) -> bool:
        """Nothing waits, or the next request waits for the user: the queue
        is paused and the user has not started that one."""
        return not self.queue or (self.queue_paused and self.queue[0].task_id not in self.task_service.resumed)

    def _not_started(self, task_id: int, exc: Exception) -> None:
        """A request taken off the queue could not start: it ends stopped, with why."""
        self.task_service.fail(task_id, f"Not started: {redact(str(exc))}"[:300], status="error")
        self.tasks.done(task_id)

    def _save_queue(self) -> None:
        """Keep the waiting requests on disk (P-30), when this session owns
        the brain's saved queue. Only what a request needs to run again; a
        request holding typed text or a secret waits in this session only:
        neither ever goes to disk. A write that fails (a full disk, a
        read-only data folder) costs the saved queue, not the session."""
        store = self.queue_store
        if store is None or not store.owns(self.id):
            return
        scrubbed = scrub([q.text for q in self.queue])  # the secrets are read once for all of them
        kept = [
            SavedRequest(q.text, q.mode, q.scheduled, q.run_key) for q, s in zip(self.queue, scrubbed) if s == q.text
        ]
        try:
            store.save(kept)
        except OSError as exc:
            log(f"request queue not saved: {exc.strerror or type(exc).__name__}")

    async def _restore_queue(self) -> None:
        """The requests that were waiting when the brain or the app last
        stopped (P-30), queued again, paused: nothing runs on its own after a
        restart; the user starts or removes them. Only for a client that
        shows them (QUEUE_RESTORE), and only one live session at a time:
        while another has them (a reconnect before the old session's close
        is handled), this one waits in line and takes them once it lets go,
        behind its own (_take_saved_queue)."""
        if self._take_saved_queue():
            await self.publish_tasks()

    def _take_saved_queue(self) -> int | None:
        """Take the brain's saved queue: how many requests came back, or None
        when this session did not take it and waits in line.

        Never lose a saved request: the session takes the saved queue only
        when every saved request fits beside its own waiting ones (at most
        MAX_QUEUED). Until then it stays in line and the file is left as it
        was (only the owner writes it); it asks again whenever its own queue
        shrinks (_queue_changed), and when the owner lets go."""
        store = self.queue_store
        if store is None or QUEUE_RESTORE not in self.capabilities or self.closed:
            return None
        if store.owner not in (None, self.id):
            store.wait(self.id, self._offered_saved_queue)
            return None
        saved = store.load()
        if len(self.queue) + len(saved) > MAX_QUEUED:
            store.wait(self.id, self._offered_saved_queue)
            return None
        store.claim(self.id)
        own = [q.task_id for q in self.queue]  # asked in this session, before the saved queue came back
        for r in saved:
            t = self.tasks.add(r.text, queued=True)
            self.task_service.user_tasks.add(t.id)
            self.tasks.waiting.add(t.id)
            self.queue.append(Queued(t.id, r.text, r.mode, None, r.scheduled, r.run_key))
        self._save_queue()  # this session's own waiting requests too, from now on
        if saved:
            if not self.queue_paused:
                # Only what came back waits for the user: the session's own
                # requests were not paused, and still run in turn.
                self.task_service.resumed.update(own)
            self.queue_paused = True
        return len(saved)

    def _offered_saved_queue(self) -> bool:
        """The saved queue is free (QueueStore.offer): take it if it fits."""
        restored = self._take_saved_queue()
        if restored:
            self._in_background(self.publish_tasks())  # the client shows them, paused
        return restored is not None

    def _drop_queue(self, reason: str) -> None:
        while self.queue:
            task_id = self.queue.popleft().task_id
            self.tasks.waiting.discard(task_id)
            self.task_service.fail(task_id, reason, status="stopped")
            self.tasks.done(task_id)
        self._queue_changed()

    def turn_busy(self) -> bool:
        """True while a planner task or a Live `act` owns the single turn."""
        return self.stopping or self.acting or (self.job is not None and not self.job.done())

    def idle(self) -> None:
        if self.turn_busy():
            raise Refused("Busy with a task: stop it first")

    def require_key(self, spec: str) -> None:
        """Raise MissingKey when `spec` needs an API key that is not set, and
        ModelUnavailable first when it names no provider (a typo such as
        opnai:gpt is not a missing key for "opnai")."""
        if why := unknown_vendor(spec, self.cfg):
            raise ModelUnavailable(spec, ValueError(why))
        vendor = key_vendor(spec)
        if vendor is not None and self.cfg.api_key(vendor) is None:
            envs = self.cfg.key_envs.get(vendor) or [vendor.upper() + "_API_KEY"]
            raise MissingKey(vendor, envs[0])

    async def start(
        self,
        text: str,
        mode: str | None = None,
        provider: str | None = None,
        decider: str | None = None,
        key: int | None = None,
        user: bool = False,
        queued: int | None = None,
        pointer: dict[str, float] | None = None,
        instant_ok: bool = True,
        scheduled: bool = False,
        front: bool = False,
    ) -> dict:
        """user=True only for tasks the user started in the app (typed, spoken,
        re-activated user task): their origin is "user" and the app may
        remember them. Live delegation, MCP clients and model-added tasks are not.

        scheduled: a scheduled routine run. Nobody asked just now, so an
        instant open in it never brings the app forward in Background.

        front: a user's instant open no app matched, handed to the model
        ("can you open chorme"): the model's `open` lines in this task only
        bring the app forward, in Background too. Every other planned open
        stays behind the user's window.

        A user's new request while a task runs waits in the queue (T11.1);
        `queued` is its task id when the queue starts it, or when a failed
        instant open hands its task to the model (_hand_over).

        `mode` is this task's own: the session's mode is back when it ends.
        `pointer` is where the request was made (push to talk, {x, y} global
        points): where an instant "click" lands, for this request only."""
        if not isinstance(text, str):
            raise ValueError("invalid request")
        if len(text) > MAX_REQUEST_CHARS:
            raise Refused(f"Too long: keep a request under {MAX_REQUEST_CHARS} characters")
        if user and key is None and provider is None and queued is None and (cond := watch_condition(text)):
            return await self.watchers.start(cond)  # a watch tells, never acts, and needs no turn (T11.4)
        if user and key is None and provider is None and queued is None and self.turn_busy() and not self.stopping:
            return await self.enqueue(text, mode, pointer)
        self.idle()
        if not text.strip():
            raise Refused("The request is empty")
        self.validate_mode(mode or self.session_mode)
        routine = None
        if user and key is None and provider is None:
            routine = routines.match(self.routines, text)
            if routine and (
                not self.private_capture or routine.target != self.target_app or (mode or self.session_mode) == "guide"
            ):
                raise ValueError("share the routine's target app in an acting mode or dry-run")
        # Instant commands ("scroll down", "next tab", ...) run without a model.
        # A task re-activated from the list or sent to a named provider is
        # always planned by the model.
        if instant_ok and routine is None and key is None and provider is None:
            intent = instant.match(text, last_scroll=self.last_scroll, now=self.clock.now(), platform=self.platform)
            if intent is not None:
                return self.start_instant(
                    text, intent, mode, decider, user=user, queued=queued, pointer=pointer, front_ok=not scheduled
                )
        self.require_key(provider or self.cfg.provider)
        if self.meter is not None and routine is None:
            self.meter.check_budget(provider or self.cfg.provider)  # BudgetExceeded: the hub says why
        # A scripted planner (fake:demo and friends) replays fixed clicks and
        # keys without looking at the screen: never let them reach a real app.
        if scripted(provider or self.cfg.provider) and not self.scripted_ok(mode or self.session_mode):
            raise DryRunOnly()
        self.task_mode, self._mode_job = mode, None  # the brain is built in the task's mode
        try:
            b = self.brain(
                provider,
                decider,
                planning=True,
                model=NoModel() if routine else None,
                front=front,
                user_task=not scheduled,
            )
        except Exception:
            self.task_mode = None
            raise
        t = self.task_service.begin(text, key=key or queued, user=user)
        if note := self.accessibility_note():
            self.tasks.note(note, t.id)
        b.cost_task = f"{self.id}:{t.id}"
        if self.telemetry:
            self.telemetry.event("task_start", task_id=t.id, mode=self.mode)
        target = self.target_app if self.private_capture else None  # Private mode always has one
        if not routine and user and target and "routines" in self.capabilities and not b.cfg.guide:
            b.recording = Recording(t.title, target)
        self.job = asyncio.create_task(self.plan(b, t, routine))
        self._task_mode_for(self.job)
        return self.describe(t)

    async def fresh(self) -> None:
        if (after := self.fresh_after) is not None:
            if not await self.ring.wait_for(lambda f: f.t > after, FRESH_FRAME_WAIT_S):
                raise NoFreshFrame()
            self.fresh_after = None

    async def plan(self, b: SessionBrain, t: Task, routine: Routine | None = None) -> None:
        candidate = receipt = None
        try:
            await self.publish_tasks()
            await self.label("Thinking")
            async with asyncio.timeout(self.cfg.max_seconds):
                await self.fresh()
                b, result = await self._run_plan(b, t, routine)
            receipt = result.receipt
            candidate = await self._planned(b, t, result)
        except TimeoutError:
            await self._timed_out(t)
        except Exception as exc:
            await self.task_crashed(t, exc)
        self._note_cost(t)
        self.task_service.end(t.id)
        await self.publish_tasks(t.id, candidate)
        if receipt is not None and "receipts" in self.capabilities:
            # The run's receipt (T8.2) for the app's History (T10.2), already
            # scrubbed (typed text masked). Sent after the task.updated that
            # ends the task, as the spec says: History attaches it to a
            # record that already shows how the task ended. Receipt pictures
            # (P-25) are named by id only, never sent: the Mac app reads them
            # from this machine's data_dir/receipt-pictures. Only a client
            # that reports password fields (`secure_rects`) can have any.
            sent = (
                receipt if SECURE_RECTS in self.capabilities else {k: v for k, v in receipt.items() if k != "pictures"}
            )
            await self.emit("task.receipt", task_id=t.id, receipt=sent)
        await self.label("Listening")
        self._task_mode_over(asyncio.current_task())  # the session's mode for what follows
        self.after_task(t)

    async def _run_plan(self, b: SessionBrain, t: Task, routine: Routine | None) -> tuple[SessionBrain, RunResult]:
        """Run the task: its routine first when it has one, the planner for
        the rest. Returns the brain that finished and its result."""
        self.planning = b
        try:
            if routine is None:
                return b, await b.run(t.title)
            with metering(self.meter, b.cost_task):  # the replay's decider checks (P-06)
                replayed = await routines.replay(b, routine)
            if replayed is None:
                if self.guard_tripped() or self.stopping:
                    raise ValueError("capture stopped")
                hint = routines.handoff(b, routine)
                cost_task = b.cost_task
                b = self.planning = self.brain(planning=True)
                b.cost_task = cost_task
                b.hints.append(hint)
                b.private_hints.append(hint)
                return b, await b.run(routine.request)
            return b, replayed
        finally:
            self.planning = None

    async def _planned(self, b: SessionBrain, t: Task, result: RunResult) -> Routine | None:
        """Note how a planned task ended; returns the routine it may become."""
        if b.cfg.guide:
            self.task_service.answered(t.title, "; ".join(b.confirmed))
        else:
            said = " ".join(b.said[-2:])
            outcome = result.summary or said or result.status
            if result.status != "done":
                outcome = (
                    f"not finished ({result.status}); {outcome}"
                    if outcome != result.status
                    else f"not finished ({result.status})"
                )
            self.remember(t, outcome)
        # "asked": the model put a question to the user (spoken as a say
        # line); the user answers with a new request. Not a failure.
        # Dry Run and Guide send nothing: a summary is what the run would have done.
        unacted = (getattr(b.cfg, "dry_run", False) is True or b.cfg.guide is True) and planned_action(result.timings)
        if result.status in ("done", "asked"):
            dry_run = getattr(b.cfg, "dry_run", False) is True
            reason = ending_reason(result, dry_run=dry_run, guide=b.cfg.guide is True)
            self.task_service.ended(t.id, result.status, reason)
            # A dry or Guide run's summary says what it would have done: the note says nothing was.
            dry = unacted and result.status == "done"
            self.tasks.note(reason if dry else result.summary or result.status, t.id)
            recording = getattr(b, "recording", None)
            return recording.candidate(result.status) if recording is not None else None
        message = failure_message(result)
        note = result.summary if result.status == "unverified" and result.summary and not unacted else message
        self.task_service.fail(t.id, note, status=result.status, reason=message)
        log(f"task {t.id} {result.status}: {message}")
        await self.emit("error", code=result.status, message=message)
        return None

    def _note_cost(self, t: Task) -> None:
        """The task's planner cost, as a note on the task and in the run log."""
        if self.meter is None:
            return
        total, tin, tout = self.meter.task_total(f"{self.id}:{t.id}")
        if tin or tout:
            self.tasks.note(describe_cost(total, tin, tout), t.id)
            if self.telemetry:
                self.telemetry.event("cost", task_id=t.id, usd=total, input_tokens=tin, output_tokens=tout)

    async def _timed_out(self, t: Task) -> None:
        message = "Hit the time limit"
        self.task_service.fail(t.id, message, status="timeout")
        await self.emit("error", code="timeout", message=message)

    async def task_crashed(self, t: Task, exc: Exception) -> None:
        """An unexpected exception ended the task: name it instead of a bare "Failed"."""
        # SkyDive's own plain-word failures read as they are; anything else
        # is named (`Type: message`) instead of a bare "Failed". Drive with
        # no screen checker (D-012) keeps its own code, as at task start.
        plain = isinstance(exc, (Refused, NoFreshFrame, ScreenFeedStopped, DeciderRequired))
        message = sentence(
            redact(str(exc)) if plain else f"Unexpected error ({redact(f'{type(exc).__name__}: {exc}')})"
        )
        message = message[:300]
        self.task_service.fail(t.id, message)
        log(f"task {t.id} failed: {message}")
        if isinstance(exc, DeciderRequired):
            await self.emit("error", code="decider_required", message=message)
        else:
            await self.emit("error", code="task", message=message)

    # ------------------------------------------------------- instant commands
    INSTANT_ERRORS = {
        "open_scheme_refused": "only web and mailto links open",
        "open_invalid_url": "check the link or mail address",
        "open_not_found": "no app or folder by that name",
        "off_target_app": "it is outside the shared app",
        "stale_target": "the screen changed before it could act, so nothing was done; ask again once it settles",
        "mode_unavailable": "that mode is not available",
        "guide_mode": "Guide mode never acts: switch to Background or Drive",
        NO_ACK: "the app did not answer in time",
    }

    def start_instant(
        self,
        text: str,
        intent: instant.Intent,
        mode: str | None = None,
        decider: str | None = None,
        user: bool = False,
        queued: int | None = None,
        pointer: dict[str, float] | None = None,
        front_ok: bool = True,
    ) -> dict:
        """Run an instant command as a task of its own (engine/skydive/control/quick_commands.py),
        in `mode` for this task only. front_ok=False: an open never comes forward."""
        self.task_mode, self._mode_job = mode, None
        t = self.task_service.begin(text, key=queued, user=user)
        if self.telemetry:
            self.telemetry.event("task_start", task_id=t.id, mode=self.mode, instant=intent.kind)
        retry = (text, mode, user) if intent.kind == "open" else None
        # "open Chrome" from the user brings Chrome forward, in Background too:
        # opened behind their window it looked like nothing happened. A replay,
        # an MCP client (user=False) or a scheduled run opens without taking focus.
        front = front_ok and user and intent.kind == "open"
        self.job = asyncio.create_task(self.run_instant(t, intent, decider, pointer, retry, front=front))
        self._task_mode_for(self.job)
        return self.describe(t)

    def pointer_px(self, frame: Frame, pointer: dict[str, float] | None) -> tuple[int, int] | None:
        """The pointer sent with this request (push to talk), in `frame`
        pixels, or None: typed text carries none, so its scrolls land at the
        frame centre and a typed "click" asks the user to point and say it."""
        return instant.pointer_in_frame(pointer["x"], pointer["y"], frame, self.displays) if pointer else None

    async def run_instant(
        self,
        t: Task,
        intent: instant.Intent,
        decider: str | None = None,
        pointer: dict[str, float] | None = None,
        retry: tuple[str, str | None, bool] | None = None,
        front: bool = False,
    ) -> None:
        """The matched lines go through the same safety gate, mode checks and
        client acknowledgements as a model's lines; no model is called.

        `front`: the user asked for this open, so the client brings the app
        forward (`front` on its computer.commands item), in Background too.

        `retry` (an "open" request's text, mode and origin): when no app or
        folder has that name ("can you open chorme"), the request goes to the
        model instead, which reads typos and loose wording, if one is ready."""
        handoff = False
        try:
            async with asyncio.timeout(self.cfg.max_seconds):
                await self.fresh()
                frame = self.ring.newest() or await self.ring.wait_first()
                if frame is None:
                    raise instant.InstantError("No screen yet: SkyDive needs Screen Recording.")
                lines = instant.plan(intent, frame.width, frame.height, self.pointer_px(frame, pointer))
                if intent.kind == "undo":
                    lines = self.undo_lines(lines)
                b = self.brain(decider=decider, model=NoModel(), instant=True, front=front)
                if intent.kind == "undo":
                    b.journal = None  # the undo itself is not a step to undo
                await self.publish_tasks()
                # A model safety checker's calls are charged to this task (P-06).
                with metering(self.meter, f"{self.id}:{t.id}"):
                    await b.raw(lines)
                if intent.kind == "undo":
                    self.undo_ran(b)
            # Typed text is masked: History never keeps what was typed (dictation included).
            self.tasks.note("instant: " + mask_inputs("; ".join(b.confirmed)), t.id)
            if (why := self._instant_failure(b, lines)) and retry and self._hand_to_model(why):
                # The model's turn runs this same task (_hand_over): it stays
                # active and ends with the model's result. This is only a note.
                handoff = True
                self.tasks.note("No app or folder by that name: asking the model", t.id)
            elif why:
                self.task_service.stopped.add(t.id)
                message = f"“{mask_inputs(t.title)[:80]}” did not run: {why}"[:300]  # typed text masked
                self.task_service.ended(t.id, "error", message)
                await self.emit("error", code="instant", message=message)
            else:
                acted = [ln for ln in lines if KINDS.get(ln.split(" ", 1)[0], NON_INPUT) != NON_INPUT]
                if getattr(b.cfg, "dry_run", False) is True and acted:
                    # Typed text stays masked: the reason reaches History.
                    self.task_service.ended(t.id, "done", dry_run_ending(mask_inputs("; ".join(acted))))
                else:
                    self.task_service.ended(t.id, "done", "Done")
        except instant.InstantError as exc:
            self.task_service.fail(t.id, redact(str(exc)), status=exc.status)
            await self.emit("error", code="instant", message=redact(str(exc)))
        except TimeoutError:
            await self._timed_out(t)
        except Exception as exc:
            handoff = False
            await self.task_crashed(t, exc)
        if not handoff:  # else the model's turn notes the task's whole cost
            self._note_cost(t)
            self.task_service.end(t.id)
        await self.publish_tasks()
        await self.label("Listening")
        self._task_mode_over(asyncio.current_task())  # the session's mode for what follows
        if handoff and retry and (job := asyncio.current_task()) is not None:
            # Once this task has ended, so the model's task owns the turn.
            stops = self.stops
            job.add_done_callback(lambda _job: self._start_hand_over(retry, decider, pointer, t.id, stops, front))
        else:
            self.after_task(t)

    def _hand_to_model(self, why: str) -> bool:
        """May a failed instant open go to the model? Only for a name nothing
        matched, and only when a real model with its key is set up."""
        if why != self.INSTANT_ERRORS["open_not_found"] or scripted(self.cfg.provider):
            return False
        try:
            self.require_key(self.cfg.provider)
        except Exception:
            return False
        return True

    def _start_hand_over(
        self,
        retry: tuple[str, str | None, bool],
        decider: str | None,
        pointer: dict[str, float] | None,
        task_id: int,
        stops: int,
        front: bool = False,
    ) -> None:
        handoff = asyncio.get_running_loop().create_task(
            self._hand_over(retry, decider, pointer, task_id, stops, front)
        )
        self._handoffs.add(handoff)  # held until it ends: the loop keeps only a weak reference
        handoff.add_done_callback(self._handoffs.discard)

    async def _hand_over(
        self,
        retry: tuple[str, str | None, bool],
        decider: str | None,
        pointer: dict[str, float] | None,
        task_id: int,
        stops: int,
        front: bool = False,
    ) -> None:
        """`front`: the instant open was the user's own "open X" (not a replay,
        an MCP request or a scheduled run), so the model's `open` lines for it
        bring the app forward, as the instant open would have."""
        text, mode, user = retry
        if self.stops != stops:
            # Esc between the failed open and the model's turn: the user
            # stopped this request, so the model never starts it.
            self.task_service.stopped.add(task_id)
            self.task_service.ended(task_id, "stopped", "Stopped by you")
            self._end_handed_over(task_id)
            await self.publish_tasks()
            return
        try:
            # The same task (`queued`: started again by id), so its ending is
            # the model's result, not the hand-off.
            await self.start(
                text, mode, decider=decider, user=user, pointer=pointer, instant_ok=False, front=front, queued=task_id
            )
        except Exception as exc:
            plain = isinstance(exc, DeciderRequired)
            message = redact(str(exc)) if plain else f"“{text[:80]}” did not run: {redact(str(exc))}"
            message = message[:300]
            log(f"instant handoff: {message}")
            self.task_service.fail(task_id, message)
            self._end_handed_over(task_id)
            await self.publish_tasks()
            if plain:
                await self.emit("error", code="decider_required", message=message)
            else:
                await self.emit("error", code="instant", message=message)
            self.queue_next()

    def _end_handed_over(self, task_id: int) -> None:
        """A handed-over request that the model's turn never took: it ends
        here. Another task may own the turn by now; it keeps it."""
        self.tasks.done(task_id)
        if self.task_service.current == task_id:
            self.task_service.current = None

    def undo_lines(self, plain: list[str]) -> list[str]:
        """The lines "undo" runs (T8.5): the journal's decision, or `plain`
        (the bare shortcut) when SkyDive has not acted in this session.
        Raises UndoRefused, which runs nothing, after a step it cannot undo
        or when the edit's app cannot be reached. The journal keeps the edit
        until undo_ran() sees the key press run."""
        self.undo_pending = None
        decision = self.journal.plan(self.platform)
        if decision is None:
            return plain
        if decision.refused:
            raise instant.UndoRefused(decision.message)
        press = "press " + "+".join(decision.keys)
        lines = self._undo_route(decision, press)  # raises UndoRefused before anything is pending
        self.undo_pending = decision
        return lines

    def undo_ran(self, b: SessionBrain) -> None:
        """After an undo's lines: take the edit off the journal only when its
        key press was allowed and ran. A denial, a failure or a stop before
        it keeps the edit, so the next "undo" tries it again."""
        decision, self.undo_pending = self.undo_pending, None
        if decision is None:
            return
        press = "press " + "+".join(decision.keys)
        if any(
            t.command == press and t.extra.get("verdict") in ("allow", "confirm") and not t.extra.get("error")
            for t in b.timings
        ):
            self.journal.commit(decision)

    def _undo_route(self, decision: UndoPlan, press: str) -> list[str]:
        """The lines that send the undo `press` to the app that got the edit."""
        app = decision.app
        if not app:
            return [press]
        if self.target_app:
            if not same_app(app, self.target_app):
                raise instant.UndoRefused(
                    f"Can't undo here: the typing went to {app}, not {self.target_app}. Nothing changed."
                )
            return [press]
        front = self.state.get("frontmost_app")
        if isinstance(front, str) and front and not same_app(app, front):
            if resolve_platform(self.platform) != "macos":
                raise instant.UndoRefused(
                    f"Can't undo from here: the typing went to {app}. Switch to it, then say undo. Nothing changed."
                )
            return [f"open {quote(app)}", press]  # the undo goes to the app that got the typing
        return [press]

    def _instant_failure(self, b: SessionBrain, lines: list[str]) -> str | None:
        """Why an instant command did not fully run, in the user's words, or None."""
        failed = [m for m in b.timings if m.extra.get("error") or m.extra.get("verdict") == "deny"]
        if not failed and len(b.timings) >= len(lines):
            return None
        if failed and failed[0].extra.get("error"):
            why = str(failed[0].extra["error"])
        elif failed:
            # A Windows or Linux client cannot open or copy (wire._client_cannot): say that.
            why = "guide_mode" if b.cfg.guide else (failed[0].extra.get("cannot") or "the safety check blocked it")
        else:
            why = "stopped"
        return self.INSTANT_ERRORS.get(why.split(":")[0], why)

    # -------------------------------------------------------------- live mode
    async def live_start(self, provider: object = None, speak: bool = False) -> None:
        # Live streams the microphone itself: hands-free hands it over (T9.8).
        await self.handsfree.stop("Live mode started")
        await self.live_service.start(provider, speak)

    async def live_stop(self, notify: bool = True, *, disconnected: bool = False) -> None:
        await self.live_service.stop(notify, disconnected=disconnected)

    async def live_act(self, lines: list[str]) -> list[str]:
        return await self.live_service.act(lines)

    def live_tool_results(self) -> list[str]:
        """What the user's MCP tools returned in the last Live act (P-29), once."""
        return self.live_service.take_tool_results()

    async def ax_query(self) -> list[dict] | None:
        """Actionable elements of the session's target app (only that app when
        one is set; the frontmost app only without a target), in frame px."""
        key = "ax_" + uuid.uuid4().hex
        reply = await self.request(key, "ax.query", 2.0, query_id=key)
        if not reply:
            return None
        wins = reply.get("windows")
        self.ax_windows = [r for r in wins if isinstance(r, list)] if isinstance(wins, list) else []
        self.ax_frame = reply.get("frame")
        if self.frame_guard is not None:
            self.frame_guard.learn(self.ax_frame, self.ax_windows)
        return [e for e in reply.get("elements", []) if isinstance(e, dict)]

    async def refresh_guard(self) -> None:
        """Fetch window rects for the client's newest frame size; the guard
        keeps dropping frames until they arrive."""
        try:
            await self.ax_query()
        except Exception as exc:
            self.last_error = f"guard refresh: {type(exc).__name__}: {exc}"[:300]

    async def stop_for_guard(self) -> None:
        """The frame guard tripped: end Live and any running task now, so no
        further model call happens in this session."""
        tripped = self.frame_guard.tripped if self.frame_guard is not None else None
        self.last_error = f"frame guard tripped: {tripped}"
        if self.queue_store is not None:
            # As at close: the stop below drops the waiting requests, but
            # only a user's stop clears the saved queue (P-30), and the
            # session's later work is not saved over it.
            self.queue_store.release(self.id)
        await self.live_stop()
        await self.stop(False)

    async def insert_answer(self, text: object) -> asyncio.Task[list[str]] | None:
        """Type an answer SkyDive gave into the focused field: one `type`
        line through the same path as MCP act (safety gate, current mode,
        client acknowledgement). Runs as the session job so Stop cancels it."""
        if not isinstance(text, str):
            raise ValueError("invalid answer")
        text = insert_text(text)
        if not text or len(text) > MAX_TYPE_CHARS:
            raise ValueError("invalid answer")
        self.idle()
        self.validate_mode(self.mode)
        # Private mode: Insert types only into the shared app. Background
        # types into its process alone; Drive types into the frontmost app,
        # so the client's last state must say the shared app is frontmost
        # (the client checks again right before typing).
        if self.target_app and self.mode == "drive" and self.state.get("frontmost_app") != self.target_app:
            await self.emit(
                "error", code="insert", message="Private mode inserts only into the shared app; switch to it first"
            )
            return None

        async def run() -> list[str]:
            result: list[str] = []
            try:
                await self.fresh()
                result = await self.brain().raw(["type " + quote(text)])
                return result
            finally:
                if not (result and result[-1].endswith(" (ok)")):
                    # Denied, blocked, refused (Guide mode), stopped or failed:
                    # the app replaces its "Inserting" note.
                    await self.emit("error", code="insert", message="Insert did not run")
                await self.label("Listening")
                self.queue_next()  # a request made meanwhile waited for this turn

        job = self.job = asyncio.create_task(run())
        return job

    async def stop(self, notify: bool = True) -> None:
        """Stop the running task and speech recognition, if any.

        Always leaves the session idle: even when the caller is itself cancelled
        while it waits for the jobs to wind down (a Live tool call can be), the
        task is marked stopped, `stopping` is cleared and the client still hears
        "Paused", from a task of its own because a cancelled caller cannot await.
        """
        await self._wind_down(self._begin_stop(), notify)

    def _begin_stop(self) -> list[asyncio.Task[Any]]:
        """The part of a stop that takes effect at once: the turn is busy,
        the waiting requests never start (T11.1) and the running jobs are
        cancelled, all before anything is sent (a closed socket must not keep
        them running). Returns the jobs to wait for."""
        self.stopping = True
        self.stops += 1
        self._drop_queue("Not started: you stopped")
        self.voice.reset()
        if self.live is not None:
            self.live.cancel_tools()
        self.fresh_after = self.clock.now()
        cancelled: list[asyncio.Task[Any]] = []
        # Cancel both before waiting so the planner cannot send another
        # command while the speech recognizer closes.
        for job in (self.voice.transcription, self.job):
            if job and not job.done() and job != asyncio.current_task():
                job.cancel()
                cancelled.append(job)
        return cancelled

    async def _wind_down(self, cancelled: list[asyncio.Task[Any]], notify: bool) -> None:
        try:
            await asyncio.gather(*cancelled, return_exceptions=True)
        except asyncio.CancelledError:
            self._end_stop()
            if notify:
                self._in_background(self._announce_stopped())
            raise
        self._end_stop()
        if notify:
            await self._announce_stopped()
        else:
            await self.publish_tasks()

    def stop_soon(self, then: Coroutine[Any, Any, Any] | None = None) -> None:
        """Stop from the receive loop without waiting there: the cancelled
        task may wait for acknowledgements only that loop reads (`release
        mouse`). The jobs are cancelled now and the turn stays busy until
        they have ended; `then` runs after that."""
        cancelled = self._begin_stop()

        async def run() -> None:
            try:
                await self._wind_down(cancelled, True)
                if then is not None:
                    await then
            except Exception as exc:
                await self._report(exc)
            finally:
                if then is not None:
                    then.close()  # never started when the stop failed; a no-op otherwise

        self._in_background(run())

    async def _report(self, exc: Exception) -> None:
        """Background work for a client event failed: tell the client as the
        receive loop would (hub.py), or log it."""
        with suppress(Exception):  # the client may be gone
            if await report_failure(self.emit, exc):
                return
        log(f"background work failed: {redact(f'{type(exc).__name__}: {exc}')}"[:300])

    def _end_stop(self) -> None:
        self.task_service.stop_current()
        self.stopping = False

    async def _announce_stopped(self) -> None:
        await self.label("Paused")
        await self.publish_tasks()

    def _in_background(self, coro: Coroutine[Any, Any, Any]) -> None:
        """Run `coro` on its own, keeping a reference until it finishes."""
        task = asyncio.get_running_loop().create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def close(self) -> None:
        """Release everything the session holds. The client is gone or going:
        nothing more is sent to it (a send on a closed socket would raise
        before the jobs are cancelled), and nothing raises out of here."""
        self.closed = True
        if self.queue_store is not None:
            # Before the stop below drops the waiting requests: the saved
            # queue outlives this session (P-30). Only a user's stop clears it.
            self.queue_store.release(self.id)
        try:
            async with AsyncExitStack() as cleanup:
                if self.telemetry:
                    cleanup.callback(self.telemetry.close)
                cleanup.callback(self.tasks.close)
                if self.capture:
                    cleanup.callback(self.capture.stop)
                cleanup.push_async_callback(self.live_stop, notify=False)
                cleanup.push_async_callback(self.handsfree.stop, "session closed", False)
                cleanup.push_async_callback(self.watchers.close)
                for read in list(self.text_reads):
                    read.cancel()
                if self.warming and not self.warming.done():
                    self.warming.cancel()  # a half-started app-server is closed by shared_client
                    with suppress(asyncio.CancelledError):
                        await self.warming
                await self.stop(False)
        except Exception as exc:
            log(f"session close: {redact(f'{type(exc).__name__}: {exc}')}"[:300])

    # ---------------------------------------------- control channel (MCP ops)
    async def call(self, op: object, **args: Any) -> Any:
        if self.local:
            await self._local_prepare(op, args)
        name = self.OPS.get(op) if isinstance(op, str) else None
        if name is None:
            raise ValueError("unknown operation")
        return await getattr(self, name)(**args)

    async def _local_prepare(self, op: object, args: dict[str, Any]) -> None:
        """A local session (no app) captures the screen itself, from the first
        operation that needs a frame."""
        if op == "run_task":
            self.validate_mode(args.get("mode") or self.session_mode)
        if op in ("observe", "run_task", "act", "decide") and not self.capture:
            from skydive.perception.backends import make_backend
            from skydive.perception.capturer import Capturer
            from skydive.perception.change_gate import ChangeGate
            from skydive.perception.displays import pick_display

            self.capture = Capturer(
                make_backend("auto", self.cfg.exclude_bundle_ids),
                pick_display(self.cfg.display),
                self.clock,
                self.ring,
                fps=self.cfg.fps,
                max_edge=self.cfg.max_edge,
                jpeg_quality=self.cfg.jpeg_quality,
                gate=ChangeGate(self.cfg.change_threshold, self.cfg.heartbeat_s),
            ).start()
        if op in ("act", "decide") and not await self.ring.wait_first():
            raise ValueError("no screen frame")

    async def _op_observe(self, **_args: Any) -> dict:
        if not (first := await self.ring.wait_first()):
            raise ValueError("no screen frame")
        f = self.ring.newest() or first
        return dict(jpeg=f.b64(), seq=f.seq, label=self.status, mode=self.mode, tasks=await self.call("tasks"))

    async def _op_tasks(self, **_args: Any) -> list[dict]:
        return self.task_service.views()

    async def _op_task_status(self, **args: Any) -> dict:
        return self.describe(self.tasks.get(args["id"]))

    async def _op_set_mode(self, **args: Any) -> dict:
        self.idle()
        self.validate_mode(args["mode"])
        self.mode = args["mode"]
        return dict(mode=self.mode)

    async def _op_stop(self, **_args: Any) -> dict:
        await self.stop()
        return dict(stopped=True)

    async def _op_run_task(self, **args: Any) -> dict:
        args.pop("user", None)
        # A control client (MCP and friends) may itself be a prompt-injected
        # agent: it cannot pick the safety decider (`fake` scores every action
        # 0, `local` is keyword-only) nor send the screen to a model the user
        # did not choose. A scripted provider is kept so the dry-run guard in
        # start() refuses it outside dry-run, as before.
        decider = args.pop("decider", None)
        if decider and decider != self.cfg.decider:
            log(f"run_task: ignored decider override {str(decider)[:80]!r} from a control client")
        provider = args.get("provider")
        if provider and not scripted(provider):
            args.pop("provider")
            log(f"run_task: ignored provider override {str(provider)[:80]!r} from a control client")
        return await self.start(**args, user=False)  # an MCP client, not the user

    async def _op_act(self, **args: Any) -> list[str]:
        self.idle()
        self.validate_mode(self.mode)

        async def act() -> list[str]:
            await self.fresh()
            return await self.brain().raw(args["lines"])

        job = self.job = asyncio.create_task(act())
        try:
            return await job
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            raise ValueError("interrupted") from None
        finally:
            await self.label("Listening")
            self.queue_next()  # a request made meanwhile waited for this turn

    async def _op_decide(self, **args: Any) -> list[dict]:
        # The newest frames go to the decider's model: the menu bar shows
        # Thinking meanwhile, not idle. A running task keeps its own label.
        before = self.status
        thinking = before == "Listening"
        if thinking:
            await self.label("Thinking")
        try:
            answers = await get_decider(self.cfg.decider, self.cfg).decide(
                [Question(**q) for q in args["questions"]],
                images=self.ring.latest(),
            )
        finally:
            if thinking and self.status == "Thinking":
                await self.label(before)
        return [asdict(a) for a in answers]
