"""The brain's Observer role (T4.2)."""

from __future__ import annotations

import time
from dataclasses import dataclass

from skydive.agent.config import (
    DEICTIC,
    same_app,
)
from skydive.agent.state import BrainState
from skydive.control.grammar import (
    MAX_LABEL_CHARS,
    MUTATING,
    NORM1000,
    Command,
    command_element,
    element_describe,
    element_name,
    quote,
)
from skydive.control.mapping import Mapping
from skydive.models.deciders import base as dq
from skydive.perception.elements import SNAP_FIELD_ROLES, click_target
from skydive.policy.categories import secure_field
from skydive.policy.gate import FOCUS_KEYS, keys_into_field
from skydive.policy.recipient import TargetCheck, check_target, task_recipient
from skydive.system.types import Frame


@dataclass(frozen=True)
class UnsureTarget:
    """A "this" or "that" the decider resolved below act_min_confidence (T8.4)."""

    label: str  # the candidate it chose (untrusted app text)
    p: float
    rects: list[tuple[float, float, float, float]]  # every candidate, frame pixels (x0, y0, x1, y1)


def choice_confidence(a: dq.Answer) -> float | None:
    """How sure the decider is of its choice: the chosen option's probability,
    else the backend's own confidence, else None (not reported)."""
    p: float | None = a.confidence
    if a.probabilities and a.choice in a.probabilities:
        p = a.probabilities[a.choice]
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1:
        return None
    return float(p)


def shot_rect(m: Mapping, el: object) -> tuple[float, float, float, float]:
    """An AX element's rectangle (global points) in frame pixels, by the
    frame's own scale (a corner may lie off the frame: no bounds check)."""
    x, y, w, h = (float(getattr(el, k)) for k in ("x", "y", "w", "h"))
    sx, sy = m.shot_w / m.width_pt, m.shot_h / m.height_pt
    x0, y0 = (x - m.origin_x) * sx, (y - m.origin_y) * sy
    return (x0, y0, x0 + w * sx, y0 + h * sy)


class Observer(BrainState):
    """What the brain sees: element tables under a point, keyboard focus, the
    planned state the safety gate checks, the frontmost app, inspect lines
    and grounding."""

    def _cursor_px(self, frame: Frame) -> tuple[int, int] | None:
        if not self.cursor or frame.display is None:
            return None
        try:
            gx, gy = self.cursor()
        except Exception:
            return None
        return Mapping.for_frame(frame).to_shot(gx, gy)

    # --------------------------------------------------------------- grounding
    async def ground_target(self, utterance: str, frame: Frame) -> None:
        """Resolve 'this/that' to an AX element near the cursor via `target`."""
        if not DEICTIC.search(utterance) or not self.ax_chain or not self.cursor or frame.display is None:
            return
        try:
            gx, gy = self.cursor()
            chain = self.ax_chain(gx, gy)
        except Exception:
            return
        labels, seen = [], set()
        for el in chain:
            lbl = el.label()
            if lbl not in seen:
                seen.add(lbl)
                labels.append((lbl, el))
        if len(labels) < 2:
            if labels:
                self.hints.append(f"Element under the cursor: {labels[0][0]}")
            return
        answers = await self._decide(
            [dq.target([l for l, _ in labels])], text=f"User said: {utterance}", images=[frame]
        )
        if not answers or answers[0].choice is None:
            return
        choice = answers[0].choice
        el = dict(labels)[choice]
        m = Mapping.for_frame(frame)
        center = m.to_shot(el.x + el.w / 2, el.y + el.h / 2) if el.w else None
        if center and self.space == NORM1000:
            center = (round(center[0] * 1000 / frame.width), round(center[1] * 1000 / frame.height))
        where = f" at {center[0]} {center[1]}" if center else ""
        p = choice_confidence(answers[0])
        floor = self.cfg.act_min_confidence
        self._log("target_choice", choice=choice, p=None if p is None else round(p, 3), candidates=len(labels))
        if p is not None:
            self.receipt_evidence.append(f"target: {choice} (confidence {p:.2f})")
        if p is not None and floor > 0 and p < floor:
            # Ask when unsure (T8.4): the first action on any candidate asks.
            rects = [shot_rect(m, c) for _, c in labels if c.w and c.h]
            self.unsure_target = UnsureTarget(choice, p, rects)
            self.hints.append(
                f"User may mean: {choice}{where}, but that is uncertain (about {p:.0%}). Point at it and ask, "
                "or act: acting on it asks the user first."
            )
            self.print(f"target -> {choice}{where} (unsure, p={p:.2f})")
            return
        self.hints.append(f"User most likely means: {choice}{where}")
        self.print(f"target -> {choice}{where}")

    def _hit(self, x: int, y: int) -> dict | None:
        """The smallest element of this turn's table under a point, or None."""
        table = self.table
        if table is None:
            return None
        hits = [
            (el["w"] * el["h"], n, el)
            for n, el in table.elements.items()
            if el["x"] <= x < el["x"] + el["w"] and el["y"] <= y < el["y"] + el["h"]
        ]
        return min(hits, key=lambda h: (h[0], h[1]))[2] if hits else None

    def _under(self, cmd: Command) -> str:
        """For a pixel click, the smallest element of this turn's table under
        the point (`button "Delete selected"`); "" when there is no table, no
        element there, or the command is not a click."""
        if cmd.verb not in ("click", "double") or "x" not in cmd.args:
            return ""
        el = self._hit(cmd.args["x"], cmd.args["y"])
        return element_describe(el) if el else ""

    def client_focus(self) -> dict | None:
        """The element with keyboard focus as the client last reported it
        (client.state `ax_focus`), as an element dict; None here."""
        return None

    def _note_focus_moved(self) -> None:
        """A line that may have moved keyboard focus just ran: older focus
        reports from the client no longer count."""
        self.input.focus_moved_t = time.monotonic()

    def _focused(self) -> list[dict]:
        """What Space or Return would press: the brain's planned focus and,
        unless a line planned since may have moved focus, the client's report
        when it is newer than the last line that did. Both are checked: a
        fresh report of button "Delete selected" asks even when an earlier
        turn planned focus on a text field. [] when neither can be named
        (the gate then asks)."""
        out = [self.input.focus] if self.input.focus is not None else []
        if not self.input.client_stale and (f := self.client_focus()):
            out.append(f)
        return out

    @staticmethod
    def _in_secure_field(frame: Frame | None, x: int, y: int) -> bool:
        """A point of `frame` lies in a password field the client reported
        for it (media.frame.meta `secure_rects`, validated on arrival). Read
        when the line is planned: a report that arrives after the frame still
        counts."""
        rects = (frame.meta.get("secure_rects") or []) if frame is not None else []
        return any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in rects)

    def _plan(self, cmd: Command, frame: Frame | None = None) -> dict:
        """What the safety gate needs about where a line lands, as
        `gate.assess` keywords. Call once per command in command order: it
        also advances the planned pointer, keyboard focus and held keys,
        which streamed lines are assessed against before the earlier lines
        have run. `frame`: the frame the line was planned on (its
        coordinates are in its pixels).

        targets:
        - click / double: the element under the point; drag: under the drop.
        - hold mouse / release mouse: the element under the pointer (the last
          point a line moved it to), since a button fires where it is
          released.
        - press or hold of Space or Return, and typing a space or line break:
          the focused element (`_focused`).
        held: keys a `hold` line before this one keeps down, so `hold cmd`
        then `press return` is checked as Cmd+Return.

        A click or double-click inside a password field the client reported
        for the frame (in any mode, the whole screen included) leaves focus
        there: typed text after it asks as CREDENTIALS."""
        v, a = cmd.verb, cmd.args
        held = frozenset(self.input.planned_held)
        out: list[dict | None] = []
        focus_unknown = False
        secure = v in ("click", "double") and "x" in a and self._in_secure_field(frame, a["x"], a["y"])
        if self.input.focus_unnamed and not self.input.client_stale and self.client_focus() is not None:
            self.input.focus_unnamed = False  # the client reported focus since
        focus_key = (v == "press" and bool(set(a["keys"]) & FOCUS_KEYS)) or (v == "hold" and a.get("key") in FOCUS_KEYS)
        if v in ("click", "double") and "x" in a:
            out.append(self._hit(a["x"], a["y"]))
            if a.get("screen_text"):
                # A click on words read from the screen (perception/ocr.py):
                # the gate reads them as untrusted app text, like a name.
                out.append({"role": "text", "title": a["screen_text"], "source": "text"})
        elif v == "drag":
            out.append(self._hit(a["x2"], a["y2"]))
        elif self.input.holds_mouse(cmd) and self.input.pointer_at is not None:
            out.append(self._hit(*self.input.pointer_at))
        elif focus_key or (v == "type" and any(c in a["text"] for c in " \n\r")):
            out += self._focused()
        elif v == "type":
            # Any text typed into a password field asks (CREDENTIALS), however
            # it looks: the focused element counts when it is one.
            focused = self._focused()
            out += [f for f in focused if secure_field(f)]
            # After a click on no listed text field (with a table) or a Tab
            # that left focus unnamed, the field may be a password field (no
            # table lists one) and no client report has said otherwise: ask,
            # as spaced text already does.
            focus_unknown = not focused and self.input.focus_unnamed
        elif v in ("press", "hold") and keys_into_field(cmd, self.gate.held_keys(held)):
            # A password typed one key at a time (`press a`, `hold a`) or
            # pasted (Cmd+V) asks like typed text when the focused element
            # is a password field (S-16). Space already reads the focus.
            out += [f for f in self._focused() if secure_field(f)]
        targets = [e for e in out if e]
        self.input.advance(cmd, targets, focus_key, listed=self.table is not None, secure=secure)
        plan: dict = {"targets": targets, "held": held}
        if focus_unknown:
            plan["focus_unknown"] = True  # only when it asks
        if (check := self._recipient_check(cmd)) is not None:
            plan["recipient"] = check  # only when the task names a recipient
        if unsure := self._unsure_about(cmd):
            plan["unsure"] = unsure  # only when it lands on an uncertain target
        return plan

    def _unsure_about(self, cmd: Command) -> str:
        """Why `cmd` should ask because it acts on a target the decider was
        unsure about (T8.4), or "". Pointer and element lines on any of the
        candidates count: the model may have picked another one."""
        u = self.unsure_target
        if u is None or cmd.verb not in MUTATING:
            return ""
        a = cmd.args
        point: tuple[float, float] | None = None
        if cmd.verb in ("click", "double", "scroll", "move") and "x" in a:
            point = (a["x"], a["y"])
        elif cmd.verb == "drag":
            point = (a["x1"], a["y1"])
        elif (el := command_element(cmd)) is not None and all(isinstance(el.get(k), int) for k in "xywh"):
            point = (el["x"] + el["w"] / 2, el["y"] + el["h"] / 2)
        if point is None or not any(x0 <= point[0] <= x1 and y0 <= point[1] <= y1 for x0, y0, x1, y1 in u.rects):
            return ""
        return f"unsure which element you meant: about {u.p:.0%} sure it is {u.label[:80]!r} (untrusted app text)"

    def _recipient_check(self, cmd: Command) -> TargetCheck | None:
        """The pre-send target check (T8.3) against this turn's table, or None
        when the line does not act or the task names no recipient. The gate
        applies it only when it judges the line a send."""
        task = getattr(self, "task", "")
        if cmd.verb not in MUTATING or task_recipient(task) is None:
            return None
        rows = list(self.table.elements.values()) if self.table is not None else []
        return check_target(task, rows, self.window_title())

    def _snap(self, cmd: Command) -> Command:
        """`point X Y` on an element of this turn's table becomes `point #N`:
        the client then flies to the element's exact frame (re-read when it
        runs) instead of the model's pixel guess. The smallest element under
        the point wins; with none, the pixel point stays."""
        table = self.table
        if table is None or cmd.verb != "point_at":
            return cmd
        x, y = cmd.args["x"], cmd.args["y"]
        hits = [
            (el["w"] * el["h"], n, el)
            for n, el in table.elements.items()
            if el["x"] <= x < el["x"] + el["w"] and el["y"] <= y < el["y"] + el["h"]
        ]
        if not hits:
            return cmd
        _, n, el = min(hits, key=lambda h: (h[0], h[1]))
        label = cmd.args.get("label") or element_name(el)[:MAX_LABEL_CHARS]
        line = f"point #{n}" + (f" {quote(cmd.args['label'])}" if cmd.args.get("label") else "")
        return Command(
            "el_point",
            {"el": n, "element": el, "table": table.table, "label": label},
            line,
            cmd.index,
            source=cmd.as_written,
        )

    def _snap_click(self, cmd: Command, frame: Frame | None = None) -> Command:
        """A left click at X Y on exactly one control of this turn's table
        (`click_target`: the smallest under the point, nothing overlapping
        it in part) becomes `press #N`: the client re-reads the element when
        it runs, so the click lands even while the page moves, where the
        pixels would fail as `stale_target`. Not a double or right click (no
        element line does those), a click on words read from the screen, or
        one inside a password field the client reported. The line keeps what
        the model wrote as its source."""
        table = self.table
        a = cmd.args
        if (
            table is None
            or cmd.verb != "click"
            or a.get("button") != "left"
            or a.get("count") != 1
            or a.get("screen_text")
            or self._in_secure_field(frame, a["x"], a["y"])
        ):
            return cmd
        n = click_target(table.elements, a["x"], a["y"])
        if n is None:
            return cmd
        el = table.elements[n]
        return Command(
            "el_press", {"el": n, "element": el, "table": table.table}, f"press #{n}", cmd.index, source=cmd.as_written
        )

    def _type_into(self, cmd: Command, pressed: Command | None) -> Command:
        """`type "text"` right after a click that became `press #N` on a text
        field (`pressed`) becomes `type #N "text"`: it goes into that field
        even if focus moved meanwhile."""
        if pressed is None or cmd.verb != "type" or pressed.verb != "el_press" or self.table is None:
            return cmd
        el = pressed.args["element"]
        if el.get("role") not in SNAP_FIELD_ROLES or pressed.args.get("table") != self.table.table:
            return cmd
        n = pressed.args["el"]
        text = cmd.args["text"]
        return Command(
            "el_type",
            {"el": n, "element": el, "table": self.table.table, "text": text},
            f"type #{n} {quote(text)}",
            cmd.index,
            source=cmd.as_written,
        )

    def _inspect(self, cmd: Command, frame: Frame) -> None:
        """Crop the region from the newest frame for the next turn, plus AX info."""
        from io import BytesIO

        from PIL import Image

        a = cmd.args
        left, top = max(0, a["x"]), max(0, a["y"])
        right, bottom = min(frame.width, a["x"] + a["w"]), min(frame.height, a["y"] + a["h"])
        if right <= left or bottom <= top:
            self.feedback.append("inspect failed: region outside the screenshot")
            return
        box = (left, top, right, bottom)
        try:
            img = Image.open(BytesIO(frame.jpeg))
            crop = img.crop(box)
            scale = min(4.0, 640 / max(crop.width, crop.height, 1))
            if scale > 1:
                crop = crop.resize((int(crop.width * scale), int(crop.height * scale)))
            buf = BytesIO()
            crop.convert("RGB").save(buf, "JPEG", quality=80)
            self.extra_images.append(
                Frame(jpeg=buf.getvalue(), width=crop.width, height=crop.height, t=frame.t, label=f"inspect {box}")
            )
        except Exception as exc:
            self.feedback.append(f"inspect failed: {exc}")
            return
        if self.ax_chain and frame.display is not None:
            # The right and bottom edges are exclusive. Mapping uses pixel centers.
            gx, gy = Mapping.for_frame(frame).to_global((left + right - 1) / 2, (top + bottom - 1) / 2)
            try:
                chain = self.ax_chain(gx, gy)
            except Exception:
                chain = []
            if chain:
                self.feedback.append(f"AX at inspect {box} center: " + " < ".join(e.label() for e in chain[:3]))

    async def _app_state(self, frame: Frame) -> str:
        """Element names and values for a step_done question, so a decider
        can read the result label instead of only squinting at pixels."""
        if self.elements is None:
            return ""
        # Never wait here (a decision is on the critical path) and never use a
        # table read before this frame: its values could contradict the image.
        table = self.elements.for_frame(frame.width, frame.height)
        state = table.state_text() if table and table.frame_seq >= frame.seq else ""
        return f"\nApp state from accessibility (untrusted app text): {state}" if state else ""

    def frontmost_app(self) -> str | None:
        """The frontmost app's name, when the client reports it (None: unknown)."""
        return None

    def window_title(self) -> str | None:
        """The focused window's title, when the client reports it (client.state
        `window_title`, P-14): untrusted screen text, for the recipient check."""
        return None

    def notes_app(self) -> str | None:
        """The app whose notes this turn may see (None: no notes)."""
        return self.frontmost_app()

    def _app_check(self) -> str | None:
        """After `open "X"`: why the screen does not show X in front, or None.
        Unknown (no report, dry run) is None: step_done still judges the frame.
        Only where `open` activates the app (Drive). Background opens it
        without bringing it forward, so another app in front is normal there."""
        if self._opened is None or self.cfg.dry_run or self.cfg.background:
            return None
        front = self.frontmost_app()
        if not front or same_app(self._opened, front):
            return None
        return f'"{self._opened}" is not in front (the frontmost app is "{front}")'
