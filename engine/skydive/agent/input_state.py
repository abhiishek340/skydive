"""Where input will be once the planned lines have run, and what is held.

The planner assesses each streamed line before the earlier ones have run, so
the safety gate needs the pointer, keyboard focus and held keys as they will
be after the lines planned so far. The dispatcher then records where a held
mouse button actually went down, so a run that ends with it still down can
let go there. One object holds both, shared by the planning loop and the
dispatcher (T4.1).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from skydive.control.grammar import Command
from skydive.policy.action import unside
from skydive.policy.categories import secure_field
from skydive.policy.gate import MODIFIER_KEYS, leaves_field_at, typed_chars

# Roles that keep keyboard focus once clicked or pressed (Return there
# submits the field's form or does nothing; it presses no button).
# "field" and "combobox": the roles the Rust clients (Windows, Linux) report.
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "field", "combobox"}
# Text fields where Return starts a new line instead of submitting.
MULTILINE_ROLES = {"AXTextArea"}

Point = tuple[int, int]

# Planned focus after a click inside one of the client's password-field
# rectangles (media.frame.meta secure_rects): plain typed text then targets
# it and asks as CREDENTIALS (policy/categories.py secure_field).
SECURE_FOCUS = {"role": "AXSecureTextField", "source": "secure_rects"}
# Planned focus once the client refused typed text because the focused
# element is a password field (policy/gate.py SECURE_FIELD).
REFUSED_SECURE_FOCUS = {"role": "AXSecureTextField", "source": "client"}


def moves_focus(cmd: Command) -> bool:
    """A line after which keyboard focus may be somewhere else: the client's
    last focus report no longer counts until a newer one arrives."""
    v, a = cmd.verb, cmd.args
    if v in ("el_focus", "el_type", "el_press", "click", "double", "drag", "open", "type"):
        return True
    if v in ("hold", "release"):
        # Any key but a lone modifier (a right-hand one too: `rightshift` is
        # Shift): arrows, Escape, letters with a held Cmd (a shortcut may
        # open a window) all may move focus.
        return a.get("key") == "all" or unside(str(a.get("key"))) not in MODIFIER_KEYS
    # Every press but plain modifiers: arrows move through a list or a
    # dialog's buttons, Escape closes a sheet, Cmd+N opens a window.
    return v == "press" and not {unside(k) for k in a["keys"]} <= MODIFIER_KEYS


def unnames_focus(cmd: Command, listed: bool = False) -> bool:
    """A line after which focus may be on an unlisted password field: a
    pixel click on no listed text field while an element table lists the
    frame (`listed`), a Tab, or typed text that can leave its field.
    Password fields are never in the element table, so a click on one
    lands on nothing the table names. With no table, a click names nothing
    anyway: it does not count (spaced text after it still asks)."""
    v, a = cmd.verb, cmd.args
    if v in ("click", "double"):
        return listed
    if v in ("el_type", "type"):
        return leaves_field_at(a["text"]) >= 0
    if v == "press":
        return "tab" in a["keys"]
    return v == "hold" and a.get("key") == "tab"


# Modifiers that do nothing on their own. Not fn: a lone fn press can open
# the emoji picker or start dictation (a macOS setting).
QUIET_MODIFIERS = MODIFIER_KEYS - {"fn"}


def no_screen_effect(cmd: Command) -> bool:
    """An acting line that cannot change the screen: a press of modifiers
    alone, holding a modifier (only the next input carries it) or `copy`
    (the picture goes to the clipboard). The brain does not wait for the
    screen to react to it (Verifier._settle)."""
    v, a = cmd.verb, cmd.args
    if v == "copy":
        return True
    if v == "hold":
        return a.get("key") in QUIET_MODIFIERS
    return v == "press" and bool(a["keys"]) and set(a["keys"]) <= QUIET_MODIFIERS


@dataclass
class InputState:
    # Planned: as it will be once the lines assessed so far have run.
    pointer_at: Point | None = None
    focus: dict | None = None  # planned keyboard focus; None = unknown
    # A pixel click on no listed text field (with a table) or a Tab left
    # focus on an element the brain cannot name. It may be a password field,
    # which no element table lists, so plain typed text asks until focus is
    # named again or the client reports it.
    focus_unnamed: bool = False
    client_stale: bool = False  # a line planned this turn moves focus: the client's report is old
    planned_held: set[str] = field(default_factory=set)  # keys held once the planned lines have run
    hold_points: dict[int, Point | None] = field(default_factory=dict)  # id(hold mouse line) -> where it presses
    # Actual: as the dispatcher ran the lines.
    held_at: Point | None = None  # where the held mouse button went down
    focus_moved_t: float = 0.0  # monotonic time the last focus-moving line ran
    releasing: bool = False  # letting go of a held mouse button as a run ends: the stop checks let it through
    moving_back: bool = False  # the let-go move back is out and has not finished

    def new_turn(self, held: set[str] | frozenset[str]) -> None:
        """Lines that move focus have run: the client's reports count again,
        and the planned held keys start from what the gate knows is held."""
        self.client_stale = False
        self.planned_held = set(held)

    def holds_mouse(self, cmd: Command) -> bool:
        """`hold mouse`, `release mouse`, or `release all` with the mouse planned down."""
        key = cmd.args.get("key")
        return cmd.verb in ("hold", "release") and (key == "mouse" or (key == "all" and "mouse" in self.planned_held))

    def advance(
        self, cmd: Command, targets: list[dict], focus_key: bool, listed: bool = False, secure: bool = False
    ) -> None:
        """The planned state after `cmd`. `targets` are the elements it lands
        on (the first is the one a click focuses); `focus_key` is true for a
        press or hold of Space or Return; `listed`: an element table lists
        this frame's elements; `secure`: a click lands inside a password
        field the client reported for the frame (it then has focus)."""
        v, a = cmd.verb, cmd.args
        if v in ("move", "click", "double", "scroll") and "x" in a:
            self.pointer_at = (a["x"], a["y"])
        elif v == "drag":
            self.pointer_at = (a["x2"], a["y2"])
        if v == "hold" and a.get("key") == "mouse":
            self.hold_points[id(cmd)] = self.pointer_at
            self.planned_held.add("mouse")
        elif v == "hold":
            self.planned_held.add(a["key"])
        elif v == "release" and a.get("key") == "all":
            self.planned_held.clear()
        elif v == "release":
            self.planned_held.discard(a["key"])
        if moves_focus(cmd):
            self.client_stale = True
            if v in ("el_type", "type") and leaves_field_at(a["text"]) >= 0:
                # A typed Tab, backtab or Escape (any control character but a
                # line break) can move focus to a control the brain cannot
                # name: the next Space, Return or spaced text asks.
                self.focus = None
            elif v in ("el_focus", "el_type"):
                self.focus = a.get("element")
            elif v == "type" or (
                typed_chars(cmd, self.planned_held) and (not focus_key or secure_field(targets[0] if targets else None))
            ):
                # Typing stays in the focused element, a character typed
                # with `press a` or `hold a` too (and Space in a password
                # field): a password typed one key at a time keeps asking as
                # one (S-16).
                pass
            elif secure and v in ("click", "double"):
                self.focus = dict(SECURE_FOCUS)
            elif v in ("el_press", "click", "double") or focus_key:
                # A text field keeps focus once clicked; a button may open a
                # dialog whose default button takes it.
                el = a.get("element") if v == "el_press" else (targets[0] if targets else None)
                self.focus = el if el and el.get("role") in TEXT_ROLES else None
            else:
                self.focus = None
            if self.focus is not None:
                self.focus_unnamed = False
            elif unnames_focus(cmd, listed):
                self.focus_unnamed = True

    def press_point(self, cmd: Command) -> Point | None:
        """Where a planned `hold mouse` line presses (once: it is forgotten)."""
        return self.hold_points.pop(id(cmd), None)

    def take_held_at(self) -> Point | None:
        """Where the held button went down, forgetting it: it is being let go."""
        at, self.held_at = self.held_at, None
        return at
