"""Brain configuration, results, printing and the protocols it runs on,
shared by the brain's role classes (T4.2)."""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, TextIO

from skydive.control.events import HeldState, OSEvent
from skydive.control.executor import ExecResult
from skydive.control.grammar import (
    Command,
)
from skydive.policy.killswitch import KillSwitch
from skydive.system.clock import ActionTiming, SessionClock
from skydive.system.platforms import resolve_platform
from skydive.system.types import Frame

if TYPE_CHECKING:
    from skydive.system.config import Config

DEICTIC = re.compile(r"\b(this|that|these|those|here|there|it)\b", re.I)
# How long a run or batch that ends on an error, a cancel or a closed
# connection waits for the move back and release that let go of the mouse.
LET_GO_TIMEOUT_S = 3.0
# Typed text appears a few characters per frame: after typing, and before an
# inspect that follows an action, the screen counts as drawn once no changed
# frame has arrived for this long (FrameRing.wait_quiet), within the
# app_response_timeout_s wait.
SCREEN_QUIET_S = 0.3


@dataclass
class BrainConfig:
    max_turns: int = 6
    max_seconds: float = 120.0
    max_tokens: int = 600
    frames_per_turn: int = 1
    app_response_timeout_s: float = 1.5
    # After a line the client confirmed through accessibility (an AX press,
    # a focused or a read-back value): the app took it, so the screen gets
    # only this long to show it before the next turn (Verifier._settle).
    ax_response_timeout_s: float = 0.3
    dry_run: bool = True
    verify_done: bool = True
    done_threshold: float = 0.5  # step_done below this: keep going, or report unverified
    # After a turn that acted but did not say done, ask step_done about the
    # whole task while the next planner turn starts; at or above this the task
    # ends verified and that turn's commands never run. None disables it.
    early_done_threshold: float | None = 0.8
    replan_check: bool | None = None  # the needs_replan watch: off unless True (planner.py)
    replan_min_area: float = 0.02  # changes smaller than this share of the frame never trigger needs_replan
    show_events: bool = True
    # How the planner writes X Y: "auto" (the provider's convention), "pixels"
    # or "norm1000" (a 0-1000 grid, converted to the frame's pixels).
    coordinate_space: str = "auto"
    # The user's spoken language (ISO 639-1, "" = not set): a hint in the
    # planner prompt. Command words stay English whatever it is.
    language: str = ""
    # Guide mode: the teaching prompt, and every line outside GUIDE_VERBS is
    # refused here before the safety gate or the client sees it. A turn that
    # does not ask to inspect ends the run: the user acts next.
    guide: bool = False
    # The client's OS from session.create: macos, windows or linux. The
    # planner prompt names ctrl shortcuts instead of cmd off macOS.
    platform: str | None = None  # None: the brain's own OS (platforms.py)
    # The client draws every shape, the answer card and ink (capability
    # `draw`). Off: only point and the four v1 ink lines go out; other draw
    # lines are refused here with feedback.
    draw: bool = True
    # The model sees its own drawings in the screenshots (the client lets
    # the drawing layer into capture). The prompt says which marks are its own.
    draw_visible: bool = False
    # The SkyDive app client runs the lines: it can `open "Name"` (prompt.py).
    app_client: bool = False
    # A Windows or Linux client that declared the `open` capability (it has
    # a launcher): it gets `open` lines and the planner prompt offers them.
    # Without it those clients cannot open (wire._client_cannot).
    client_opens: bool = False
    # Background mode: input goes to one app's pid, so global shortcuts
    # (Spotlight, Start, the app switcher) never reach the system. They are
    # refused here with feedback, and the rest of that turn is skipped: its
    # typing would land in the target app instead.
    background: bool = False
    # Offer the command grammar as native tools to a planner that takes them
    # (agent/tools.py, M6 T6.7). Lines still work; calls become lines.
    tool_calls: bool = False
    # The most element rows a prompt carries (perception/ranking.py); 0 = all.
    element_budget: int = 80
    # Draw the listed rows' numbers on the planner's copy of the newest frame.
    marks: bool = False
    # Read the frame's words when a target app's table has fewer rows than
    # ocr_min_elements (perception/ocr.py): "auto" (where the OS offers it) or "off".
    ocr: str = "auto"
    ocr_min_elements: int = 10
    # Ask when unsure (T8.4): a deictic target resolved below this confidence
    # asks before the first action on it; 0 = off.
    act_min_confidence: float = 0.6
    # Compaction (agent/compaction.py, T8.6): the planner's window in tokens
    # (None: the adapter's, else unknown) and the share that triggers it.
    context_tokens: int | None = None
    compact_at: float = 0.7
    # Receipt pictures (P-25, storage/pictures.py): the folder they go to,
    # "" = none kept. The front end sets it only when the user turned them
    # on and the frames come with password-field reports.
    pictures_dir: str = ""
    # Pictures are on but this session keeps none: why, in plain words, for
    # the receipt's `not_kept` (pictures.WHOLE_SCREEN).
    pictures_off_reason: str = ""
    pictures_keep_days: int = 0
    pictures_keep_mb: int = 0
    # How long after a frame the brain waits for its password-field report
    # before judging it (pictures.SETTLE_S; tests shorten it).
    pictures_settle_s: float = 1.0

    @classmethod
    def for_mode(cls, cfg: Config, mode: str, **extra: Any) -> BrainConfig:
        """The run settings every front end takes from the user's Config
        (`skydive run` and the gateway's app sessions). `mode` is dry-run,
        drive, background or guide; `extra` sets the front end's own fields."""
        from skydive.models.catalog import context_for  # the cached catalog only; nothing is fetched

        return cls(
            dry_run=mode == "dry-run",
            max_turns=cfg.turns_for(mode),
            max_seconds=cfg.max_seconds,
            max_tokens=cfg.max_tokens,
            frames_per_turn=cfg.frames_per_turn,
            app_response_timeout_s=cfg.app_response_timeout_s,
            ax_response_timeout_s=getattr(cfg, "ax_response_timeout_s", 0.3),
            coordinate_space=cfg.coordinate_space,
            language=cfg.stt_language,
            tool_calls=getattr(cfg, "tool_calls", False),
            element_budget=getattr(cfg, "element_budget", 80),
            marks=getattr(cfg, "marks", False),
            ocr=getattr(cfg, "ocr", "auto"),
            ocr_min_elements=getattr(cfg, "ocr_min_elements", 10),
            act_min_confidence=getattr(cfg, "act_min_confidence", 0.6),
            context_tokens=getattr(cfg, "context_tokens", 0) or context_for(cfg.provider, cfg),
            compact_at=getattr(cfg, "compact_at", 0.7),
            **extra,
        )


# Shortcuts the system handles, not the app in front, per platform. Key names
# are the parsed ones: win and super are `cmd`, alt is `option`, ctrl is
# `control`. control+space is left out on purpose: in an editor it is the
# app's own completion shortcut.
GLOBAL_COMBOS = {
    "macos": [{"cmd", "space"}, {"cmd", "option", "space"}, {"cmd", "tab"}, {"cmd", "shift", "tab"}],
    "windows": [
        {"cmd"},
        {"cmd", "s"},
        {"cmd", "r"},
        {"cmd", "tab"},
        {"control", "escape"},
        {"option", "tab"},
        {"option", "shift", "tab"},
    ],
    "linux": [
        {"cmd"},
        {"cmd", "space"},
        {"cmd", "tab"},
        {"option", "tab"},
        {"option", "shift", "tab"},
        {"option", "f2"},
    ],
}


def global_shortcut(cmd: Command, platform: str | None = None) -> bool:
    """True for a `press` of a system-wide shortcut on this platform, such as
    cmd+space on macOS or win or alt+tab on Windows."""
    if cmd.verb != "press":
        return False
    keys = {k.removeprefix("right") if k.startswith("right") and k != "right" else k for k in cmd.args["keys"]}
    return keys in GLOBAL_COMBOS[resolve_platform(platform)]


def same_app(opened: str, front: str) -> bool:
    """Is `front` (the frontmost app's name) what `open "opened"` asked for?
    Loose: "Chrome" matches "Google Chrome"; a folder opens in Finder."""
    a = opened.strip().lower().removesuffix(".app").strip()
    b = front.strip().lower().removesuffix(".app").strip()
    return bool(a and b) and (a in b or b in a or b == "finder")


@dataclass
class RunResult:
    status: str  # done | asked | unverified | max_turns | timeout | stopped | stuck | error
    summary: str = ""
    turns: int = 0
    commands: int = 0
    timings: list[ActionTiming] = field(default_factory=list)
    error: str | None = None
    verified_p: float | None = None  # step_done probability when the model said done
    reason: str = ""  # the ending in plain words (agent/receipt.py), set when the run ends
    receipt: dict | None = None  # what happened, scrubbed (agent/receipt.py), set when the run ends


class Printer:
    def __init__(self, clock: SessionClock, out: TextIO | None = None):
        self.clock = clock
        self.out = out or sys.stdout

    def __call__(self, msg: str) -> None:
        self.out.write(f"[{self.clock.now():7.3f}] {msg}\n")
        self.out.flush()

    def raw(self, msg: str) -> None:
        self.out.write(msg + "\n")
        self.out.flush()


def _mono_to_session(clock: SessionClock, mono: float | None) -> float | None:
    return None if mono is None else clock.from_mono(mono)


class FrameSource(Protocol):
    """The frames a brain looks at: perception.frame_ring.FrameRing, filled by
    the CLI's capturer or by a client's frames (gateway)."""

    # Frames marked changed so far. A brain counts, not times, whether its
    # input changed the screen: coarse clocks can tie (Windows).
    changes: int

    @property
    def seq(self) -> int:
        """The newest frame's sequence number (0 before the first frame)."""
        ...

    def latest(self, n: int = 1) -> list[Frame]: ...
    def newest(self) -> Frame | None: ...
    async def wait_for(self, predicate: Callable[[Frame], bool], timeout: float) -> Frame | None: ...
    async def wait_first(self, timeout: float = 5) -> Frame | None: ...
    async def wait_change_after(self, t: float, timeout: float, client_t: float | None = None) -> Frame | None: ...
    async def wait_quiet(self, quiet: float, timeout: float) -> None: ...


class CommandSink(Protocol):
    """Where a brain's commands go: control.executor.Executor posts them on
    this computer; gateway.wire.WireSink sends them to a client."""

    held: HeldState
    killswitch: KillSwitch

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult: ...
    def release_all(self) -> list[OSEvent]: ...


def timing_table(timings: list[ActionTiming]) -> str:
    cols = ["observation", "transport", "inference", "line", "dispatch", "app_response", "feedback", "total"]
    short = ["obs", "net", "inf", "line", "disp", "app", "fb", "total"]
    head = f"{'#':>5}  {'command':<34}" + "".join(f"{s:>7}" for s in short)
    rows = [head, "-" * len(head)]
    for t in timings:
        c = t.clocks()
        cells = "".join(f"{'-' if c[k] is None else f'{c[k]:.0f}':>7}" for k in cols)
        cmd = t.command if len(t.command) <= 34 else t.command[:31] + "..."
        rows.append(f"{t.turn}.{t.index:<3}  {cmd:<34}{cells}")
    return "\n".join(rows)
