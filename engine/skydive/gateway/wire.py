"""Per-run bridge from the streaming planner to an acknowledging client."""

from __future__ import annotations

import asyncio
import base64
import math
import re
import uuid
from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING, Any

from PIL import Image

from skydive.agent.config import RunResult
from skydive.agent.receipt import stop_reason as refusal_reason
from skydive.agent.runtime import Brain
from skydive.control.executor import ExecResult, Executor
from skydive.control.grammar import (
    COORD_VERBS,
    ELEMENT_REF_VERBS,
    GUIDE_VERBS,
    MUTATING,
    SHOW_VERBS,
    Command,
    action_kind,
    element_text,
    parse_line,
)
from skydive.control.links import instant_link
from skydive.control.quartz import DryRunBackend
from skydive.perception.elements import _clean_text
from skydive.policy.action import KINDS, unside
from skydive.policy.categories import Category, pastes
from skydive.policy.front_app import client_app_name
from skydive.policy.gate import (
    CHAR_KEYS,
    MODIFIER_KEYS,
    PASSWORD_FIELD,
    SECURE_VERBS,
    TEXT_VERBS,
    SafetyGate,
    Verdict,
    line_keys,
    typed_chars,
    types_into_field,
)
from skydive.policy.never_touch import CAPABILITY as NEVER_TOUCH
from skydive.storage.routines import Recording
from skydive.system.clock import ActionTiming
from skydive.system.telemetry import KEY_PLACEHOLDER, mask_inputs
from skydive.system.types import Frame

if TYPE_CHECKING:
    from collections.abc import Iterable

    from skydive.gateway.session import Session
    from skydive.models.deciders.base import Decider


def target(cmd: Command, frame: Frame) -> dict[str, Any] | None:
    if cmd.verb in ELEMENT_REF_VERBS:
        el = cmd.args["element"]
        return dict(x=el["x"] + el["w"] // 2, y=el["y"] + el["h"] // 2, display=frame.meta.get("display", 0))
    if cmd.verb not in COORD_VERBS:
        return None
    a = cmd.args
    return dict(
        x=a.get("x", a.get("x1")),
        y=a.get("y", a.get("y1")),
        display=frame.meta.get("display", 0),
    )


# How long the client has to acknowledge a command, and the user to answer a
# confirmation, before the line counts as not run (module values: tests shorten them).
ACK_TIMEOUT_S = 30.0
CONFIRM_TIMEOUT_S = 60
NO_ACK = "no acknowledgement"  # ExecResult error: the client never answered the command
NO_ANSWER = "no answer in time"  # added to a confirmation's reason when nobody answered it
# Lines a stop cuts short on the client (computer.commands.cancel): they post nothing.
CANCELLABLE = frozenset({"wait"})


# Clients send a frame at least about once a second while capture runs (the
# macOS app's heartbeat timer, the Rust clients' capture loop). No new frame
# for this long means capture stopped (Screen Recording revoked, the display
# asleep): the brain stops instead of acting on an old picture.
FEED_STALL_S = 10.0
FEED_GRACE_S = 2.0  # how long a stalled feed gets to send one more frame

# A still screen sends no new pictures, only heartbeats that repeat the last
# one with its own capture time (the macOS app: ScreenCaptureKit sends nothing
# for a window that does not change). A client with this capability takes a
# new picture on media.frame.request; a turn asks for one when the newest
# picture is older than PICTURE_FRESH_S, so the model never plans on a screen
# that may have changed since. A client without it (the Rust clients grab
# every frame afresh; older apps) is never asked.
FRAME_REQUEST = "frame.request"
PICTURE_FRESH_S = 2.0
FRAME_REQUEST_WAIT_S = 3.0  # how long the client gets to send the new picture


class ScreenFeedStopped(ValueError):
    """No new frame from the client for FEED_STALL_S: nothing may act on the old one."""

    def __init__(self, age_s: float):
        super().__init__(f"the screen stopped updating for {age_s:.0f} s: check Screen Recording for SkyDive")


def feed_age(s: Session) -> float | None:
    """Seconds since the client's newest frame reached the brain, or None
    without a remote client or a frame (the run's own checks cover those)."""
    newest = s.ring.newest()
    if s.local or newest is None:
        return None
    return s.clock.now() - newest.t


async def feed_stalled(s: Session) -> float | None:
    """The newest frame's age when the client's frames stopped coming (after
    a short grace for one more), else None."""
    age = feed_age(s)
    newest = s.ring.newest()
    if age is None or newest is None or age <= FEED_STALL_S:
        return None
    if await s.ring.wait_for(lambda f: f.t > newest.t, FEED_GRACE_S) is not None:
        return None
    return age + FEED_GRACE_S


def picture_lag(f: Frame) -> float | None:
    """How long the frame's pixels had been captured when the client sent
    it (client clock: its `ts` minus `captured`), or None when it did not
    say when they were captured."""
    cap, ts = f.meta.get("captured"), f.meta.get("client_ts")
    if not isinstance(cap, float) or not isinstance(ts, (int, float)):
        return None
    return max(0.0, ts - cap)


def picture_age(s: Session) -> float | None:
    """Seconds since the newest frame's pixels were captured (brain clock),
    or None without a remote client or a frame. A frame that does not say
    when it was captured counts as infinitely old."""
    age = feed_age(s)
    newest = s.ring.newest()
    if age is None or newest is None:
        return None
    lag = picture_lag(newest)
    return math.inf if lag is None else age + lag


async def stale_picture(s: Session) -> float | None:
    """Ask a client with FRAME_REQUEST for a new picture when the newest is
    older than PICTURE_FRESH_S. Returns the old picture's age when no new one
    came in time (capture stopped without saying so), else None."""
    if FRAME_REQUEST not in s.capabilities:
        return None
    age = picture_age(s)
    if age is None or age <= PICTURE_FRESH_S:
        return None
    asked = s.clock.now()
    newest = s.ring.newest()
    asked_seq = newest.seq if newest is not None else -1
    await s.emit("media.frame.request", request_id="fr_" + uuid.uuid4().hex[:12])

    def fresh(f: Frame) -> bool:
        # A heartbeat sent after the request still repeats the old picture:
        # only pixels captured just before they were sent count.
        lag = picture_lag(f)
        # A frame numbered after the newest one when the request went out:
        # its arrival time can equal `asked` on a coarse clock (Windows).
        return f.seq > asked_seq and lag is not None and lag <= PICTURE_FRESH_S

    if await s.ring.wait_for(fresh, FRAME_REQUEST_WAIT_S) is not None:
        return None
    late = picture_age(s)
    return late if late is not None and math.isfinite(late) else s.clock.now() - asked


async def check_picture(s: Session, *, ask: bool = True) -> None:
    """Raise ScreenFeedStopped ("The screen stopped updating ...") when the
    client's frames stopped, or (`ask`) when a picture older than
    PICTURE_FRESH_S got no new one in time (stale_picture). A recent picture,
    a local session and a client without FRAME_REQUEST return at once."""
    if (age := await feed_stalled(s)) is not None or (ask and (age := await stale_picture(s)) is not None):
        raise ScreenFeedStopped(age)


# Lines aimed at or acting on the screen, whose gate and coordinates or
# element table go through a frame: a direct batch with one needs a recent
# picture. Lines that only speak, note or wait do not.
ON_SCREEN = MUTATING | COORD_VERBS | ELEMENT_REF_VERBS


def decider_trouble(v: Verdict) -> str:
    """Why a confirmation was asked because the safety model failed, in the
    user's words, or "": a check that cannot be done asks (fail closed), and
    the prompt should not look like an ordinary one."""
    if "decider failed" in v.backend:
        return "the safety check is unavailable, so SkyDive asks"
    reason = v.reason.removeprefix(PASSWORD_FIELD).removeprefix("; ")
    if "malformed reply" in v.backend or reason.startswith("no usable risk score"):
        return "the safety check gave no usable answer, so SkyDive asks"
    return ""


UNSURE = re.compile(r"unsure which element you meant: about (\d+%) sure it is (.+) \(untrusted app text\)", re.S)


def prompt_words(reason: str) -> str:
    """A policy reason as the confirmation shows it: the audit's and the
    model's markers in plain words. The reason itself is unchanged."""
    if reason == "the focused element is unknown":
        return "SkyDive cannot tell what has focus"
    if m := UNSURE.fullmatch(reason):
        return f"only {m[1]} sure this is what you meant; the app labels it {m[2]}"
    return reason.replace(" (untrusted app text)", " (the app's words)")


def secret_text(cmd: Command, verdict: Verdict) -> bool:
    """Typed text the confirmation must not show: it goes into a password
    field (named, the stand-in after a click inside a client-reported one,
    or a focus report) or a credential field. So do the keys of a press or
    hold into one: a password typed one key at a time (S-16)."""
    if cmd.verb not in SECURE_VERBS:
        return False
    if verdict.reason.startswith(PASSWORD_FIELD):
        return True
    # Return or Tab on a field named Password is CREDENTIALS too, and shows.
    return Category.CREDENTIALS in verdict.categories and types_into_field(cmd)


def shown_line(cmd: Command, secret: bool, held: Iterable[str] = ()) -> str:
    """The line as the confirmation shows it: with secret typed text, only
    how many characters it types (`type 7 characters`, `type #3 7
    characters`; a press or hold of a character key `type 1 character`, a
    paste `paste the clipboard`, `press v` under a held Cmd too); otherwise
    the line itself. `held`: the keys already down."""
    if not secret:
        return cmd.raw
    if cmd.verb not in TEXT_VERBS:
        typed = typed_chars(cmd, held)
        if not typed and pastes(frozenset(line_keys(cmd) | {unside(k) for k in held})):
            return "paste the clipboard"
        n = max(1, typed)
        return f"type {n} character{'' if n == 1 else 's'}"
    n = len(cmd.args["text"])
    where = f" #{cmd.args['el']}" if cmd.verb == "el_type" else ""
    return f"type{where} {n} character{'' if n == 1 else 's'}"


def stop_reason(cmd: Command, timing: ActionTiming) -> str:
    """Why a refused or failed line ended the task, in the user's words:
    the task's ending reason. Typed text is masked."""
    line = mask_inputs(cmd.as_written)[:80]
    extra = timing.extra
    error = extra.get("error")
    if extra.get("approved") is False:
        if NO_ANSWER in str(extra.get("reason", "")):
            return f"no one answered the confirmation for {line}"
        return f"you declined {line}"
    if error == NO_ACK:
        return f"the app did not answer {line} within {ACK_TIMEOUT_S:.0f} s"
    # The rest, shared with skydive run (agent/receipt.py): the policy's
    # reason or the client's refusal in plain words.
    return refusal_reason(cmd, extra)


# A Windows or Linux client that can open apps, folders and links says so in
# session.create (the macOS app always can). Without it, `open` is refused
# here for those clients (SessionBrain._client_cannot).
OPEN_CAPABILITY = "open"
CLIPBOARD_NOTICE = "Copied a picture to your clipboard, replacing what was there."


def crop_png(frame: Frame, a: dict[str, Any]) -> dict[str, Any] | None:
    """`copy X Y W H`: that region of `frame` as a base64 PNG with its size,
    clipped to the frame, or None when nothing of it is inside."""
    try:
        img = Image.open(BytesIO(frame.jpeg))
        box = (max(0, a["x"]), max(0, a["y"]), min(img.width, a["x"] + a["w"]), min(img.height, a["y"] + a["h"]))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            return None
        crop = img.crop(box).convert("RGB")
        buf = BytesIO()
        crop.save(buf, "PNG")
    except Exception:
        return None
    return dict(png=base64.b64encode(buf.getvalue()).decode("ascii"), width=crop.width, height=crop.height)


def stale(cmd: Command, frame: Frame, latest: Frame | None, now: float) -> bool:
    if cmd.verb in ELEMENT_REF_VERBS:
        return False  # the client re-reads the element itself before acting
    if cmd.verb == "inspect":
        return False  # a zoom the brain cut from the planned frame: the client only outlines it
    point = target(cmd, frame)
    if not point or latest is None or latest is frame or now - frame.t <= 1.5:
        return False
    if (frame.width, frame.height, frame.meta.get("display")) != (
        latest.width,
        latest.height,
        latest.meta.get("display"),
    ):
        return True
    if frame.jpeg == latest.jpeg:
        return False
    x, y = point["x"], point["y"]
    u, v = cmd.args.get("x2", x), cmd.args.get("y2", y)
    box = (min(x, u) - 8, min(y, v) - 8, max(x, u) + 9, max(y, v) + 9)

    def pixels(f: Frame) -> bytes:
        with Image.open(BytesIO(f.jpeg)) as im:
            return im.crop(box).tobytes()

    return pixels(frame) != pixels(latest)


# Actions a spoken yes never approves (T9.5): only a click on the confirmation.
CLICK_ONLY = frozenset({"pay", "credentials"})


@dataclass(frozen=True)
class OpenConfirm:
    """The confirmation the session is waiting on: its id, and whether a
    spoken yes or no may answer it (T9.5)."""

    key: str
    voice: bool


def voice_answer_ok(enabled: bool, categories: Iterable[str]) -> bool:
    return enabled and not (CLICK_ONLY & {str(c) for c in categories})


def action_note(cmd: Command, v: Verdict) -> dict[str, Any]:
    """A line's `action` on computer.commands (T12.3): its verb and kind, and
    what the gate decided. The client still goes by the line itself."""
    note: dict[str, Any] = {
        "verb": cmd.verb,
        "kind": action_kind(cmd.verb),
        "categories": list(dict.fromkeys(str(c) for c in v.categories)),
        "asked": v.answered is True,
    }
    if v.fast:
        note["fast"] = True
    if v.risk is not None:
        note["risk"] = round(min(max(v.risk, 0.0), 1.0), 3)
    return note


class WireGate(SafetyGate):
    def __init__(self, session: Session, decider: Decider | None, *, instant: bool = False):
        self.s = session
        cfg = session.cfg
        live = session.mode != "dry-run"
        super().__init__(
            decider,
            live=live,
            confirm=self.ask,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            # risk_check = "off" only applies to dry runs. In background and
            # drive mode, sends, deletes, purchases, payments and credentials
            # are always risk-checked, whatever the config file says; they ask
            # first unless the user turned confirmations off in the app.
            mode=cfg.risk_check if not live else "mutating",
            confirmations=getattr(session, "confirmations", True),
            platform=getattr(session, "platform", None),
            fast_path=cfg.risk_fast_path,
            # D-012: in Background and Drive, a blind action no model saw asks.
            # Instant commands (quick_commands.py) are exempt.
            blind_check=live and session.mode != "guide" and not instant,
            app_policy=getattr(cfg, "app_policy", None),
            never_touch=getattr(cfg, "never_touch", ()),
            trusted_tools=tools.trusted if (tools := getattr(session, "tools", None)) is not None else (),
            audit=getattr(session, "audit", None),
            audit_context={"session": getattr(session, "id", None), "mode": session.mode},
        )

        self.held = session.held

    def app(self) -> str | None:
        """The session's target app, or the app the client last reported in
        front (client.state). From a Windows or Linux client, the never-touch
        or `app_policy` entry that names it as `--private` would, as written
        (policy/front_app.py `client_app_name`, P-32)."""
        front = self.s.state.get("frontmost_app")
        name = self.s.target_app or (front if isinstance(front, str) else None)
        # The config's own spelling of each app, not the gate's folded keys: the
        # name returned shows in stop reasons, and the gate's lookup folds it.
        written = getattr(getattr(self.s, "cfg", None), "app_policy", None) or self.app_policy
        return client_app_name(getattr(self.s, "platform", None), name, self.never_touch.entries, written)

    def never_touch_rule(self, cmd: Command) -> str:
        """Also, in a Private Drive session: input while the shared app is
        not reported in front, when a never-touch list is set and the client
        was not given it (it cannot list windows: Wayland). Drive input goes
        to the app in front, which `app()` does not name in Private mode
        (the target is); the client reports only the target's name, or null
        while another app is in front (spec/README.md), and that app may be
        one on the list. Letting go and plain moves still run."""
        if why := super().never_touch_rule(cmd):
            return why
        s = self.s
        target = s.target_app
        if (
            not self.never_touch
            or not target
            or s.mode != "drive"
            or NEVER_TOUCH in (getattr(s, "capabilities", None) or ())
            or KINDS.get(cmd.verb) in (None, "move", "release", "open", "tool")
            or s.state.get("frontmost_app") == target
        ):
            return ""
        return (
            f"{target!r} is not known to be in front, and this client cannot keep input "
            "from apps on your never-touch list"
        )

    def reported_held(self) -> set[str]:
        """Keys the client says are down (client.state `held`), named as the
        gate names them (mouse_left is the mouse). A report the gate cannot
        read counts as every modifier held."""
        names = self.s.state.get("held") or []
        if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
            return set(MODIFIER_KEYS)
        return {"mouse" if k.startswith("mouse") else k for k in names}

    # The gate's own held set holds only keys it approved; the client
    # reports what is really down. After a desync (a reconnect with cmd
    # still down, the set cleared on Paused or Listening) either can miss a
    # key, so a key either one holds counts: `press delete` under a reported
    # cmd asks like `press cmd+delete`.
    def held_keys(self, held: Iterable[str] = ()) -> set[str]:
        return super().held_keys(set(held) | self.reported_held())

    def mouse_held(self, held: Iterable[str] = ()) -> bool:
        return super().mouse_held(set(held) | self.reported_held())

    async def ask(self, cmd: Command, verdict: Verdict) -> bool:
        s = self.s
        key = uuid.uuid4().hex
        await s.label("Waiting for you")
        # A floor on the target names what the line lands on: `press space
        # (button "Delete selected")`, `press #2 (button "OK" in dialog ...)`.
        # The target's name and dialog are the app's own words (S-14): say so,
        # so a button that calls itself "Cancel" reads as the app's label.
        # Text typed into a password or credential field never reaches the
        # screen: the prompt says how many characters, not which.
        line = shown_line(cmd, secret_text(cmd, verdict), self.held)
        if verdict.reason.startswith("target is "):
            what = f"{line} (the app labels it {verdict.reason.removeprefix('target is ')})"
        elif verdict.reason.startswith(PASSWORD_FIELD):
            # First, with any other reason the same question carries after
            # it (ask when unsure, the app policy); a failed safety check is
            # said below.
            rest = verdict.reason.removeprefix(PASSWORD_FIELD).removeprefix("; ")
            also = f"; {prompt_words(rest)}" if rest and not decider_trouble(verdict) else ""
            what = f"{line} (into a password field{also})"
        elif verdict.reason.startswith("the focused element") or verdict.stage == "unsure":
            what = f"{line} ({prompt_words(verdict.reason)})"
        elif label := element_text(cmd):
            what = f"{line} (the app labels it {label})"
        else:
            what = line
        if verdict.target_check:
            # The pre-send target check (T8.3): who the app shows as the recipient.
            what += f" — recipient {verdict.target_check}"
        if why := decider_trouble(verdict):
            what += f" — {why}"
        # Voice yes/no (T9.5): a spoken answer is accepted unless the user
        # turned it off or the action is click only (payments, credentials).
        # Only a client that can close its prompt on confirm.closed takes a spoken answer.
        capable = "voice_confirm" in getattr(s, "capabilities", ())
        voice = capable and voice_answer_ok(getattr(s.cfg, "voice_confirm", True), verdict.categories)
        # A held character key is shown as a placeholder, like a typed one (S-16).
        held = sorted(KEY_PLACEHOLDER if unside(k) in CHAR_KEYS else k for k in self.held)
        summary = what + (" (held: " + ", ".join(held) + ")" if held else "")
        if voice:
            summary += " — say yes or no"
        extra = {"voice": voice} if capable else {}
        s.open_confirm = OpenConfirm(key, voice)
        try:
            approved = await s.request(
                key,
                "confirm.request",
                CONFIRM_TIMEOUT_S,
                confirm_id=key,
                cmd_id=s.cmd_id,
                summary=summary,
                countdown_s=CONFIRM_TIMEOUT_S,
                **extra,
            )
            if approved is None:
                verdict.reason = f"{verdict.reason}; {NO_ANSWER}" if verdict.reason else NO_ANSWER
        finally:
            if s.open_confirm is not None and s.open_confirm.key == key:
                s.open_confirm = None
        await s.label("Working")
        return approved is True

    async def finalize(self, cmd: Command, v: Verdict) -> Verdict:
        v = self.ordered_verdict(cmd, v)
        s = self.s
        await s.emit(
            "computer.safety.finished",
            cmd_id=s.cmd_id,
            outcome="block" if v.action == "deny" else v.action,
            risk=v.risk,
            reason=v.reason,
        )
        v = await super().finalize(cmd, v)
        s.cmd_verdict = (s.cmd_id, v)
        return v


class DryRunOnly(ValueError):
    """A scripted (fake:) planner asked to act outside dry-run."""

    MESSAGE = "The Demo model runs only in Dry-run. Switch to Dry-run, or pick a real model."

    def __init__(self, message: str = MESSAGE):
        super().__init__(message)


# How the apps name each keyed vendor (Settings > Agent).
VENDOR_NAMES = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Gemini",
    "deepseek": "DeepSeek",
    "vercel": "Vercel AI Gateway",
    "typesafe": "Typesafe",
}


class MissingKey(ValueError):
    """The chosen model needs an API key that is not set (code `missing_key`).

    The message leads with "No key for <provider>." so it survives the Mac
    overlay's 40 characters."""

    def __init__(self, vendor: str, env: str):
        self.vendor, self.env = vendor, env
        name = VENDOR_NAMES.get(vendor, vendor)
        super().__init__(f"No key for {name}. Add it in Settings > Agent, or set {env}.")


class ModelUnavailable(ValueError):
    """The chosen planner or safety model cannot be set up: a spec without a
    model, an unknown safety model, a provider's own setting that does not
    hold (code `task`). Says which model and why, instead of the generic
    bad_event a ValueError gets."""

    def __init__(self, spec: str, exc: BaseException):
        super().__init__(f"Cannot use {spec}: {exc}")


SCRIPTED_VENDORS = {"fake"}


def scripted(spec: str | None) -> bool:
    """True for providers that replay a fixed script instead of looking at the screen."""
    return (spec or "").partition(":")[0].strip().lower() in SCRIPTED_VENDORS


# B-R5: a client without a usable overlay (a Windows or Linux client whose
# frames would show it, or that has none: Wayland, X11 without a compositor)
# acknowledges point, ink and draw lines with observed via "noop": nothing
# appeared. The planner is told, so it never believes it showed the user
# something, and later show lines are refused without a round trip.
NOT_SHOWN = (
    "not_shown: this client has no overlay, so the user saw nothing. Describe the place in words with say "
    "instead (what the control is called and where it is on the screen)"
)
NO_OVERLAY_HINT = (
    "This client cannot show points or drawings: point, ink and drawing lines show the user nothing. Answer in "
    "words with say: name the control and say where it is on the screen."
)


def shown_nothing(reply: dict[str, Any]) -> bool:
    """A client's result says the line showed nothing (observed via "noop")."""
    observed = reply.get("observed")
    return isinstance(observed, dict) and observed.get("via") == "noop"


# How a client reports a line the app itself confirmed through accessibility
# (observed `via`, the spec's x-observed-via): AXPress or AXConfirm performed, the element
# focused, the typed text or a selection read back. The brain then gives the
# screen ax_response_timeout_s to show it instead of app_response_timeout_s.
AX_CONFIRMED = frozenset({"ax-press", "ax-confirm", "ax-focus", "ax-insert", "ax-value", "ax-select-all"})


def is_web_link(text: object) -> bool:
    """An `open` text that names an http or https page (a bare `example.com`
    included), not an app, a folder or a mail draft."""
    if not isinstance(text, str):
        return False
    link = instant_link(text.strip())
    return link is not None and link.partition(":")[0].lower() in ("http", "https")


def ax_confirmed(reply: dict[str, Any]) -> str | None:
    """The `via` of an acknowledgement whose effect the client confirmed
    through accessibility, or None (posted events, a dry run, no report). A
    focus the client read back as not focused confirms nothing."""
    observed = reply.get("observed")
    if not isinstance(observed, dict):
        return None
    via = observed.get("via")
    if not isinstance(via, str) or via not in AX_CONFIRMED:
        return None
    if via == "ax-focus" and observed.get("focused") == "false":
        return None
    return via


class WireSink(Executor):
    def __init__(self, session: Session, scripted: bool = False, front: bool = False):
        super().__init__(DryRunBackend(), session.clock)
        self.s = session
        # Set when a scripted planner drives this sink: its lines never leave dry-run.
        self.scripted = scripted
        # Set for an instant open the user asked for, and for every open in a
        # whole-screen Background session (session.brain): its `open` line
        # carries `front`, so the client brings the app forward. In Private
        # Background, opens a model plans mid-task never take focus.
        self.front = front
        self.clipboard_said = False
        # This task already opened a web link: the next one goes to that
        # link's tab (`same_tab`), so a task that visits three pages leaves one
        # tab, not three (asked for by the user after live tests).
        self.opened_link = False

    @property
    def runs_elements(self) -> bool:
        """The client resolves `#N` in the tables it sent (a local run cannot)."""
        return not self.s.local

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        s = self.s
        if self.scripted and not s.scripted_ok(s.mode):
            return ExecResult(cmd, error="dry_run_only")
        if s.mode == "guide" and cmd.verb not in GUIDE_VERBS:
            # The brain refuses these first; this holds even if a caller skips it.
            return ExecResult(cmd, error="guide_mode: Guide never acts")
        if cmd.verb == "say":
            await s.emit("say", text=cmd.args["text"])
        if cmd.verb == "task":
            await s.publish_tasks()
        if s.local:
            s.sent_cmd_id = s.cmd_id  # runs here, in the brain: not withdrawn
            res = await super().execute(cmd, frame)
            if cmd.verb == "scroll" and res.error is None:
                s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
            return res
        s.validate_mode(s.mode)
        if cmd.verb in SHOW_VERBS and s.no_overlay:
            return ExecResult(cmd, error=NOT_SHOWN)
        if frame is None:  # a client acts on the frame the model looked at
            return ExecResult(cmd, error="no frame")
        cmd_id = s.cmd_id  # SessionBrain._dispatch numbers each line before it gets here
        if cmd_id is None:
            return ExecResult(cmd, error="no command id")
        if stale(cmd, frame, s.ring.newest(), s.clock.now()):
            return ExecResult(cmd, error="stale_target")
        if cmd.verb == "inspect":
            await s.emit("ink.draw", shape="rect", params=cmd.args, color="#4285ff", ttl_ms=1200)
        item: dict[str, Any] = dict(
            cmd_id=s.cmd_id,
            line=cmd.raw,
            seq=frame.seq,
            frame_seq=frame.seq,
            mode=s.mode,
        )
        if point := target(cmd, frame):
            item["target"] = point
        if self.front and cmd.verb == "open":
            item["front"] = True
        web_link = cmd.verb == "open" and is_web_link(cmd.args.get("text"))
        if web_link and self.opened_link:
            item["same_tab"] = True
        if cmd.verb == "copy":
            # The picture is cut from the frame the model looked at, so it is
            # exactly what it asked for and nothing the client did not send.
            image = crop_png(frame, cmd.args)
            if image is None:
                return ExecResult(cmd, error="bad_command: nothing to copy in that region")
            item["image"] = image
        if cmd.verb in ELEMENT_REF_VERBS:
            if cmd.args.get("table") is None:
                return ExecResult(cmd, error="no element table")
            store = getattr(s, "elements", None)
            if store is not None and store.switched(cmd.args["table"]):
                # Written against an earlier app's table (another app is in
                # front now, on the whole screen): never sent, so it cannot
                # act on the new app or the old one behind it.
                return ExecResult(cmd, error="stale_target")
            # The client resolves #N in this table and re-reads the element:
            # the newest table when the same element is listed there (the
            # client keeps only its last few, and a busy page sends many).
            table_id, n = cmd.args["table"], cmd.args["el"]
            if store is not None and isinstance(cmd.args.get("element"), dict):
                table_id, n = store.current_ref(table_id, n, cmd.args["element"])
            item["element"] = dict(table=table_id, n=n)
            if cmd.args.get("ax_only"):
                # The line took the gate's fast path: no click or keys at the
                # element's centre if AX focus fails (ax_focus_failed).
                item["ax_only"] = True
        if cmd.args.get("secure_ok") and cmd.verb in SECURE_VERBS:
            # The gate let this line into a password field: a client that
            # checks the focused element types it, or presses its keys (S-16).
            item["secure_ok"] = True
        held = getattr(s, "cmd_verdict", None)
        if held is not None and held[0] == cmd_id:
            item["action"] = action_note(cmd, held[1])
        decided = s.clock.now()
        await s.label("Working")
        s.sent_cmd_id = s.cmd_id
        try:
            reply = await s.request(cmd_id, "computer.commands", ACK_TIMEOUT_S, cmds=[item])
        except asyncio.CancelledError:
            if cmd.verb in CANCELLABLE:
                # Stopped while the client waits: it ends the wait now, so
                # what the stop sends next (the move back and release of a
                # held button) runs at once instead of queueing behind it.
                with suppress(Exception):  # the client may be gone
                    await s.emit("computer.commands.cancel", cmd_ids=[cmd_id])
            raise
        if not reply or reply.get("ok") is not True:
            return ExecResult(cmd, error=(reply or {}).get("error") or NO_ACK)
        if cmd.verb in SHOW_VERBS and shown_nothing(reply):
            s.no_overlay = True
            if (b := s.planning) is not None and NO_OVERLAY_HINT not in b.hints:
                b.hints.append(NO_OVERLAY_HINT)
            return ExecResult(cmd, error=NOT_SHOWN)
        if cmd.verb in MUTATING:
            acked = s.clock.now()
            s.acted.append((acked, cmd.verb, cmd.raw))
            s.action_times.append(
                dict(
                    line=cmd.raw,
                    frame_t=frame.t,
                    decided_t=decided,
                    posted_t=client_to_session(reply.get("at"), s.ring.newest()),
                    acked_t=acked,
                )
            )
        if web_link and s.mode != "dry-run":
            self.opened_link = True
        if cmd.verb == "copy" and s.mode != "dry-run" and not self.clipboard_said:
            # The picture replaced whatever the user had copied: say so, once per task.
            self.clipboard_said = True
            await s.emit("say", text=CLIPBOARD_NOTICE)
        if cmd.verb == "scroll":  # "again" / "a little more" repeat it (instant.py)
            s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
        at = reply.get("at")
        client_t = (
            float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) and math.isfinite(at) else None
        )
        return ExecResult(cmd, posted_t=s.clock.now(), posted_client_t=client_t, confirmed_by=ax_confirmed(reply))


# Client refusals the planner can work around. Nothing was posted for any of
# them, so another turn is safe. A safety denial, a failed post or anything
# unknown still stops the task, and so does every refusal in Drive mode, where
# the real pointer and keyboard are in play.
RECOVERY_HINTS = {
    "no_target_app": 'no app is receiving input yet. Write open "App name" for the app you need, or click '
    "inside one of its windows first; system-wide shortcuts such as Spotlight do not work here.",
    "open_not_found": "no app or folder has that name on this computer. Use the exact app name, or do the job "
    "in an app that is already open.",
    "off_target_app": "this session is limited to one app, so another app or a folder cannot be opened. Do the "
    "task inside the shared app, or tell the user with say what you need them to share.",
    "element_disabled": "that element is disabled right now. Look at the screenshot for what must happen first.",
    "rich_text_unreachable": "that field is a formatted text editor that already holds text, and in the "
    "background SkyDive cannot type into it without replacing its formatting, so nothing was typed. Tell the "
    "user with say what to type there, or that Drive mode can type into it.",
    "selection_unverified": "the field's text could not be selected, so nothing was selected or replaced. Type "
    "into the field with type #N, or click at the end of its text and delete what must go before typing.",
    "off_target_element": "that element is not in the app you are working in. Use the elements listed this turn.",
}
MAX_RECOVERIES = 2  # refusals in a row before the task stops
FOCUS_REPORT_LAG_S = 1.2  # a client.state this long after a focus move reflects it
FOCUS_WAIT_S = 2.5  # how long a Return or text waits for that report before asking
FOCUS_WAIT_LAG_S = 0.25  # while waiting: a read tagged after the last focus move counts this soon


def _cmd_serial(cmd_id: object) -> int:
    """c_000000000012 -> 12; 0 for anything else (no command run yet)."""
    if isinstance(cmd_id, str) and cmd_id.startswith("c_") and cmd_id[2:].isdigit() and len(cmd_id) <= 24:
        return int(cmd_id[2:])
    return 0


def recoverable(error: object, mode: str) -> str | None:
    """The planner hint for a client refusal it may recover from, else None."""
    if not isinstance(error, str) or mode not in ("background", "dry-run"):
        return None
    return RECOVERY_HINTS.get(error.split(":")[0].strip())


APP_QUIT = "The app you shared quit"
SCREEN_LOCKED = "The screen is locked: SkyDive does not act on a locked Mac"


def app_quit(error: object, s: Session) -> bool:
    """A client with a shared app says `no_target_app` in Background only
    when that app is not running: it quit (the clients find the target by
    name, never by the point). Without a shared app the refusal stays
    recoverable: the planner can open or click into one."""
    return (
        isinstance(error, str)
        and error.split(":")[0].strip() == "no_target_app"
        and s.mode == "background"
        and bool(s.target_app)
        and not s.local
    )


def client_to_session(at: object, frame: Frame | None) -> float | None:
    """A client-clock time on the session clock, offset by the newest frame
    (its client timestamp vs when it reached the brain; on loopback the
    upload time, a few ms, is the error). None without both."""
    if frame is None:
        return None
    client_ts = frame.meta.get("client_ts")
    if not isinstance(at, (int, float)) or not isinstance(client_ts, (int, float)):
        return None
    return at + (frame.t - client_ts)


def screen_locked(state: dict) -> bool:
    """The client says the screen is locked, or the lock screen is the app in
    front (macOS reports loginwindow there)."""
    return state.get("screen_locked") is True or state.get("frontmost_app") == "loginwindow"


class SessionBrain(Brain):
    recording: Recording | None = None
    _recoveries = 0
    stops_on_refused_line = False  # _dispatch below stops or recovers on each line
    rebases_pixel_lines = True  # the client refuses a line on an old frame (agent/rebase.py)
    executor: WireSink  # every session brain sends its lines to the session's client

    def frontmost_app(self) -> str | None:
        """The client's last report (client.state); None in Private mode when
        another app is in front, or before the first report."""
        name = self.executor.s.state.get("frontmost_app")
        return name if isinstance(name, str) else None

    def window_title(self) -> str | None:
        """The focused window's title from the client's last report: the
        shared app's, or the app in front on the whole screen. The session
        keeps it cleaned and never for a never-touch app (`_on_client_state`)."""
        title = self.executor.s.state.get("window_title")
        return title if isinstance(title, str) else None

    def notes_app(self) -> str | None:
        """The target app when the session has one (input goes only there),
        else the app the client reports in front."""
        return self.executor.s.target_app or self.frontmost_app()

    def _note_focus_moved(self) -> None:
        # Kept on the session, not this brain: each task (and each Insert)
        # gets a new brain, and the client's report may predate any of them.
        super()._note_focus_moved()
        s = self.executor.s
        s.focus_moved_t = self.input.focus_moved_t
        s.focus_moved_serial = s.serial

    async def _await_focus_report(self, timeout: float = FOCUS_WAIT_S) -> dict | None:
        """Wait up to `timeout` for a focus report read after the last line
        that moved focus; the element it names, or None. The client tags each
        read with the last command it had run (`after_cmd`) and sends a report
        only when something changed, so the read that follows a line may come
        sooner than FOCUS_REPORT_LAG_S and be the only one: here it counts
        once FOCUS_WAIT_LAG_S has passed. Only a client that reports focus
        (client.state `ax_focus`) is waited for, and never past a stop."""
        s = self.executor.s
        if s.local or not getattr(s, "reports_focus", False):
            return None
        deadline = self.clock.now() + timeout
        while True:
            if (f := self.client_focus(lag=FOCUS_WAIT_LAG_S)) is not None:
                return f
            if self._stopping() or self.clock.now() >= deadline:
                return None
            await asyncio.sleep(0.05)

    def client_focus(self, lag: float | None = None) -> dict | None:
        """The focused element of the target app (the frontmost app without
        one) from the client's last client.state `ax_focus`: {role, title,
        context?}, where context is the title and text of the dialog around
        it. Untrusted app text, read only by the safety gate.

        None when the report may predate the last line that moved focus.
        `after_cmd` names the last command the client had run when it started
        reading focus; a focus-moving line with a later id makes the report
        stale however recently it arrived (a slow read reports old focus).
        A report without `after_cmd` counts only before any line moved focus.
        Also, a report counts only once it arrived FOCUS_REPORT_LAG_S after
        that line ran."""
        s = self.executor.s
        if getattr(s, "state_t", 0.0) < getattr(s, "focus_moved_t", 0.0) + (FOCUS_REPORT_LAG_S if lag is None else lag):
            return None
        f = s.state.get("ax_focus")
        if not isinstance(f, dict):
            return None
        after = _cmd_serial(f.get("after_cmd"))
        if after < getattr(s, "focus_moved_serial", 0) or after > s.serial:
            # Older than the last focus move, or naming a command this
            # session never sent (c_999999999999): not a report to trust.
            return None
        role, title, context = (_clean_text(f.get(k)) for k in ("role", "title", "context"))
        if not role:
            return None
        el = {"role": role[:64]}
        if title:
            el["title"] = title
        if context:
            el["dialog"] = context
        return el

    async def _dispatch(
        self, cmd: Command, timing: ActionTiming, frame: Frame, assessment: asyncio.Future | None = None
    ) -> None:
        if cmd.verb == "point" or self.refuses(cmd):
            # Not sent to the client: the pointer lane returns lines, and each
            # one comes back through this method (cmd id, gate, client ack).
            # Guide mode refuses acting lines before they get a command id.
            return await Brain._dispatch(self, cmd, timing, frame, assessment)
        s = self.executor.s
        if (self.interrupted.is_set() or self.killswitch.stopped) and not self.input.releasing:
            self._not_run(cmd)
            if assessment:
                assessment.cancel()
            return
        if cmd.verb in MUTATING and s.mode in ("background", "drive") and screen_locked(s.state):
            # Seen live: a task opened Chrome and typed while the Mac sat at
            # the lock screen (frontmost app loginwindow). Nothing acts on a
            # locked Mac; the task ends and says why.
            if assessment is not None:
                assessment.cancel()
            self._not_run(cmd)
            timing.dispatched_t = self.clock.now()
            timing.extra["verdict"] = "deny"
            self.killswitch.trigger(SCREEN_LOCKED)
            return
        if self.refuses_draw(cmd, timing, assessment):
            return  # over a limit or not drawable on this client: no command id, the run goes on
        if self._client_cannot(cmd, timing, assessment):
            return  # not sent: the planner hears why on its next turn
        if not s.local:
            self.executor.held.keys = list(s.state.get("held", []))
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        # Where the line will act, so the overlay can fly there while the gate
        # decides (feedback only: nothing is posted before the gate allows it,
        # and a denied or stopped line never reaches the client).
        preview = target(cmd, frame) if cmd.verb in MUTATING and cmd.verb != "copy" and s.mode != "guide" else None
        cmd_id = s.cmd_id
        if preview:
            await s.emit("computer.safety.started", cmd_id=cmd_id, target=preview, frame_seq=frame.seq)
        else:
            await s.emit("computer.safety.started", cmd_id=cmd_id)
        try:
            await super()._dispatch(cmd, timing, frame, assessment)
            if timing.extra.get("skipped") and timing.extra.get("unchecked"):
                # A takeover before the gate decided: close the client's pending check.
                await self.gate.finalize(cmd, Verdict("deny", "interrupted"))
        finally:
            if preview and s.sent_cmd_id != cmd_id:
                # It showed where it would act but never went out (blocked,
                # declined, stale target, repeat guard, stopped): the client
                # takes the overlay back instead of leaving it on that target.
                with suppress(Exception):
                    await s.emit("computer.safety.finished", cmd_id=cmd_id, withdrawn=True)
        if timing.extra.get("skipped"):
            return  # a takeover or stop caught it before it was sent: no clock, no rejection
        timing.extra["cmd_id"] = s.cmd_id
        await self.report(timing)
        if timing.extra.get("repeat_skipped"):
            return  # The repeat guard skips this line. A different action may follow.
        error = timing.extra.get("error")
        if error and (cmd.verb in SHOW_VERBS or cmd.verb == "inspect"):
            # (inspect: the zoom was already cut from the frame in the brain;
            # a client that could not outline it, as stale_target on a page
            # that keeps changing, seen live, costs the turn nothing.)
            # A point or drawing the client could not show (over a password
            # field, too many on screen, drawing paused, no overlay at all):
            # the model gets the feedback line, nothing was acted on, the run
            # goes on.
            return
        if error or timing.extra.get("verdict") == "deny":
            self._done_summary = None
            # A previous click may have succeeded. Its screen cannot verify the refused step.
            self._refused_turn = True
            self.interrupt("command rejected")
            if error == "stale_target":
                # The next turn plans on a newer picture than the one the line
                # last went out with (the planned frame, or the newest one it
                # was rebased onto); _turn asks for a fresh one if it is old.
                base = timing.extra.get("rebased_to", frame.seq)
                if not await s.ring.wait_for(lambda f: f.seq > base, 5):
                    self.killswitch.trigger("the screen did not update")
            elif app_quit(error, s):
                # The shared app is gone: no other line can reach it, so the
                # task ends now instead of retrying until it runs out of turns.
                self.killswitch.trigger(APP_QUIT)
            elif (timing.extra.get("target_mismatch") or timing.extra.get("not_meant")) and (
                self._recoveries < MAX_RECOVERIES
            ):
                # A send to the wrong recipient was blocked (T8.3), or the user
                # said an uncertain target was not the one (T8.4): the planner
                # already heard why; it gets another turn.
                self._recoveries += 1
            elif (hint := recoverable(error, s.mode)) and self._recoveries < MAX_RECOVERIES:
                # The client refused the line and posted nothing: tell the
                # planner why and let it try another way on the next turn.
                self._recoveries += 1
                self.feedback.append(f"{cmd.raw} did not run ({str(error).split(':')[0]}): {hint}")
            else:
                self.killswitch.trigger(stop_reason(cmd, timing))
        elif cmd.verb == "note":
            await s.publish_tasks()
        elif cmd.verb in MUTATING:
            self._recoveries = 0
            if self.recording is not None and timing.extra.get("verdict") in ("allow", "confirm"):
                hit = None
                if cmd.verb in COORD_VERBS:
                    x, y = ("x1", "y1") if cmd.verb == "drag" else ("x", "y")
                    hit = self._hit(cmd.args[x], cmd.args[y])
                self.recording.acknowledge(cmd, hit)

    async def _rechecking(self, cmd: Command, frame: Frame) -> None:
        """A rebased line is judged again on a newer frame: the client shows
        the check again, where the line would act on that frame."""
        s = self.executor.s
        if (point := target(cmd, frame)) is not None:
            await s.emit("computer.safety.started", cmd_id=s.cmd_id, target=point, frame_seq=frame.seq)
        else:
            await s.emit("computer.safety.started", cmd_id=s.cmd_id)

    def _client_cannot(self, cmd: Command, timing: ActionTiming, assessment: asyncio.Future | None) -> bool:
        """`copy` needs the macOS app, and so does `open` unless the client
        declared the `open` capability (a Windows or Linux client with a
        launcher; the planner prompt offers it then). A client without it
        refuses them, and a refused action in Drive mode used to end the
        task. Refused here instead, before it gets a command id: the rest of
        the turn is skipped (its typing was meant for the app that did not
        open) and the planner tries another way next turn."""
        s = self.executor.s
        # Only a client that says it runs Windows or Linux (the Rust clients
        # always do). The macOS app names no platform, and the brain's own OS
        # says nothing about the client's.
        if cmd.verb not in ("open", "copy") or s.local or self.cfg.platform not in ("windows", "linux"):
            return False
        if cmd.verb == "open" and self.cfg.client_opens:
            return False
        if assessment is not None:
            assessment.cancel()
        self._not_run(cmd)
        timing.dispatched_t = self.clock.now()
        timing.extra["verdict"] = "deny"
        what = "open apps, folders or links" if cmd.verb == "open" else "copy pictures to the clipboard"
        # Why, for an instant command's ending (session._instant_failure): not
        # a safety check, the client cannot do it.
        timing.extra["cannot"] = f"this client cannot {what}"
        self.confirmed.append(f"{cmd.as_written} (not run: this client cannot {what})")
        self.feedback.append(
            f"{cmd.as_written} did not run: this client cannot {what}, so the rest of that turn was skipped. "
            "Do it with the keyboard and pointer instead, as a person would."
        )
        self.print(f"  NOT RUN {cmd.raw}: the client cannot {what}")
        self._log("client_cannot", line=cmd.raw)
        self._finish_timing(timing)
        self._done_summary = None
        self._refused_turn = True
        self.interrupt("command rejected")
        # Counted with the client's own refusals: a planner that keeps asking stops.
        self._recoveries += 1
        if self._recoveries > MAX_RECOVERIES:
            self.killswitch.trigger(f"SkyDive cannot {what} on this computer")
        return True

    async def report(self, timing: ActionTiming) -> None:
        c = timing.clocks()
        await self.executor.s.emit(
            "clock.report",
            cmd_id=timing.extra["cmd_id"],
            obs=c["observation"],
            net=c["transport"],
            inf=c["inference"],
            line=c["line"],
            disp=c["dispatch"],
            app=c["app_response"],
            fb=c["feedback"],
        )

    async def report_updates(self) -> None:
        """Re-send clocks that gained app response or feedback since."""
        for t in self.timings:
            if (
                "cmd_id" in t.extra  # never sent (refused, denied): no clock to report
                and t.app_response_t is not None
                and t.extra.get("reported") != (t.app_response_t, t.feedback_t)
            ):
                await self.report(t)
                t.extra["reported"] = (t.app_response_t, t.feedback_t)

    async def _turn(self, turn: int) -> tuple[int, bool]:
        try:
            await check_picture(self.executor.s)
        except ScreenFeedStopped as exc:
            self.killswitch.trigger(str(exc))  # "The screen stopped updating ..."
            return 0, True
        result = await super()._turn(turn)
        await self.report_updates()
        return result

    async def run(self, task: str) -> RunResult:
        result = await super().run(task)
        await self.report_updates()
        return result

    def _parse_batch(self, lines: list[str], frame: Frame) -> list[Command]:
        table = self.elements.for_frame(frame.width, frame.height) if self.elements else None
        # The batch's table is this turn's: the gate names what a click lands
        # on from it, and a click on one listed control becomes `press #N`.
        self.table = table
        commands: list[Command] = []
        for line in lines:
            c = parse_line(line, width=frame.width, height=frame.height, elements=table)
            if not isinstance(c, Command) or "\n" in line or "\r" in line:
                raise ValueError("invalid command batch")
            commands.append(c)
        return commands

    async def raw(self, lines: list[str]) -> list[str]:
        """MCP act, Live act, Insert and instant commands: lines planned
        elsewhere, gated and aimed through the newest frame. A batch with a
        line on the screen first gets a recent picture, as a model turn does
        (B-M11): the newest frame may be a heartbeat repeating one taken long
        before, and the window may have moved since."""
        frame = self.ring.newest()
        if not frame or not lines:
            raise ValueError("need a frame and at least one command")
        commands = self._parse_batch(lines, frame)
        await check_picture(self.executor.s, ask=any(c.verb in ON_SCREEN for c in commands))
        if (newest := self.ring.newest()) is not None and newest is not frame:
            frame = newest  # aim through the new picture, not the one the batch was read against
            commands = self._parse_batch(lines, frame)
        self.task = "Direct commands"
        try:
            for i, cmd in enumerate(commands, 1):
                t = self.clock.now()
                await self._dispatch(cmd, ActionTiming(1, i, cmd.raw, frame.t, t, t, t, t), frame)
                last = self.timings[-1].extra
                if self.interrupted.is_set() or last["verdict"] == "deny" and not last.get("soft"):
                    break
        finally:
            # MCP act, Live act and Insert end here, and the caller then goes
            # back to Listening: never leave the mouse button down.
            await self._let_go_bounded("direct commands ended")
        return self.confirmed

    async def _release_after_stalled_move(self) -> None:
        """The move back stalled: send `release mouse` without waiting for
        its acknowledgement. The client runs lines in order, so the button
        goes up after the move, where it went down."""
        s = self.executor.s
        frame = self.ring.newest()
        if s.local or frame is None:
            return
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        item = dict(cmd_id=s.cmd_id, line="release mouse", seq=frame.seq, frame_seq=frame.seq, mode=s.mode)
        await s.emit("computer.commands", cmds=[item])
