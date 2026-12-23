"""Instant commands: a small English grammar matched before any model call.

    open <app or folder>       -> open "<name>"  ("open up Safari", "open Safari now/again";
                                  "the Music folder" -> open "Music folder": a bare "Music" is the app)
    switch [back] to <app>     -> open "<app>"   (open brings a running app forward; never a
                                  folder, a tab, a window or a mode: those go to the model)
    scroll up|down [N]         -> scroll X Y 0 DY   (N notches of 3 lines, default 3)
    scroll down a [full] page | page down | scroll up 2 pages | half a page
                               -> scroll X Y 0 DY   (a page is 85% of the frame height)
    next tab | previous tab    -> press control+tab | press control+shift+tab
    zoom in | zoom out         -> press cmd+= | press cmd+-   (ctrl on Windows and Linux)
    find | open the find bar | go back | go forward | reload | new tab | select all
    (and Spanish: buscar en esta página, atrás, adelante, recargar, nueva pestaña,
    seleccionar todo)
                               -> press cmd+f | cmd+[ | cmd+] | cmd+r | cmd+t | cmd+a
                                  (ctrl+f, alt+left, alt+right, ctrl+r, ctrl+t, ctrl+a off macOS)
    undo | undo that | take that back (deshacer)
                               -> the session's undo journal (agent/undo.py): cmd+z (ctrl+z off
                                  macOS) in the app SkyDive last typed in, or a refusal after a
                                  send, delete or a step it cannot undo
    press <key chord>          -> press <chord>
    click | double click | right click   -> at the pointer
    type <text>                -> type "<text>"
    again | a little more      -> within 15 s of a scroll: the same scroll
                                  (a little more: half of it)
    another page | one more page -> the same scroll again within 15 s, else one page down

A match becomes ordinary command lines. The session runs them through the
safety gate and its mode (dry-run, background, drive) exactly like lines a
model wrote. A polite question is the same request ("Can you open Chrome?",
"could you scroll down?"): after "can/could/would/will you" its one final
"?" is dropped, except for `type`, whose text may end in one. Anything
else, including a phrase that only looks like one of
these ("open the settings and turn on dark mode", "type a reply to Anna"),
returns None and goes to the model as before. No model, network or key is
needed for a match.

Left to the model on purpose: "close this window" (Cmd+W / Ctrl+W closes a
tab in every browser, and no one chord closes a window in every app) and
"take a screenshot" (Cmd+Shift+3 writes a file to the Desktop).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from skydive.control.grammar import MAX_OPEN_CHARS as MAX_LINK_CHARS
from skydive.control.grammar import MAX_TYPE_CHARS, quote
from skydive.control.keys import parse_combo
from skydive.control.links import instant_link, link_error
from skydive.system.platforms import resolve_platform
from skydive.system.types import Frame

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120  # one scroll notch: 3 lines of 40 px in screenshot space
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
MAX_OPEN_CHARS = 60
PAGE_FRACTION = 0.85  # a page: this much of the frame height, so a little context stays
MAX_PAGES = 10

# Words that make a phrase a task for the model rather than an instant command.
_TASKY = re.compile(
    r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]", re.I
)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
_OPEN_NAME = re.compile(r"^[\w .'&+~/-]+$")
_POLITE = re.compile(r"^(?:please\s+|hey\s+skydive[,\s]+|skydive[,\s]+|(?:can|could|would|will)\s+you\s+)+", re.I)
# A request put as a question ("Can you open Chrome?"): its one final "?" is
# sentence punctuation, not part of what to act on. Not for `type`, whose
# text may end in a question mark: that still goes to the model.
_ASKED = re.compile(r"^(?:please\s+|hey\s+skydive[,\s]+|skydive[,\s]+)*(?:can|could|would|will)\s+you\s", re.I)
_TYPE_VERB = re.compile(r"^type\b", re.I)
_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
    re.I,
)
_NUM = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?"
    r"(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)"
    r"(?:page|screen)s?$",
    re.I,
)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(?:(double|right)[\s-]?)?click(?:\s+(?:here|there|it|that))?$", re.I)
# Common app shortcuts, English and Spanish, by exact phrasing only: anything
# longer ("find Jev on this page", "go back to the inbox") goes to the model.
# Each is one key chord, so nothing is typed and no text field is involved.
_SHORTCUT_PHRASES = {
    "find": (
        r"find|find\s+(?:on|in)\s+(?:this\s+|the\s+)?page|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?"
        r"|search\s+(?:on\s+)?(?:this|the)\s+page"
        r"|abr[ea]\s+(?:la\s+)?barra\s+de\s+b[uú]squeda|buscar\s+en\s+(?:la|esta)\s+p[aá]gina"
    ),
    "back": r"(?:go\s+)?back|go\s+back\s+a\s+page|(?:ir\s+)?atr[aá]s|vuelve\s+atr[aá]s|volver(?:\s+atr[aá]s)?|regresar",
    "forward": r"go\s+forward|(?:ir\s+)?adelante|avanzar",  # a bare "forward" could mean an email
    "reload": (
        r"(?:reload|refresh)(?:\s+(?:the|this)\s+page)?"
        r"|(?:recarga|recargar|actualiza|actualizar)(?:\s+(?:la|esta)\s+p[aá]gina)?"
    ),
    "new_tab": r"(?:open\s+)?(?:a\s+)?new\s+tab|(?:abr[ea]\s+)?(?:una\s+)?nueva\s+pesta[nñ]a",
    # Selects only: nothing is typed, sent or deleted (Cmd+A, Ctrl+A off macOS).
    "select_all": r"select\s+(?:all|everything)|selecciona(?:r)?\s+todo",
    "undo": (
        r"undo(?:\s+(?:that|it|this|the\s+last\s+(?:step|thing)))?|take\s+(?:that|it)\s+back"
        r"|deshac(?:er|e)(?:\s+eso)?"
    ),
}
_SHORTCUT = re.compile("^(?:" + "|".join(f"(?P<{name}>{rx})" for name, rx in _SHORTCUT_PHRASES.items()) + ")$", re.I)


def _shortcut_keys(name: str, platform: str | None) -> tuple[str, ...]:
    mac = resolve_platform(platform) == "macos"
    if name == "back":
        return ("cmd", "[") if mac else ("alt", "left")
    if name == "forward":
        return ("cmd", "]") if mac else ("alt", "right")
    key = {"find": "f", "reload": "r", "new_tab": "t", "select_all": "a", "undo": "z"}[name]
    return ("cmd" if mac else "control", key)


# "open Safari now", "open safari again": the last word is when, not the name.
# Not in capitals: "open GeForce NOW" names the app.
_OPEN_WHEN = re.compile(r"(?:,?\s+(?:[Rr]ight\s+)?(?:[Nn]ow|[Aa]gain|[Pp]lease))+$")
_NOT_A_NAME = {"tab", "window", "it", "this", "that", "up", "now", "again", "a new tab", "new tab", "app"}
_NOT_A_NAME |= {"application", "folder"}
# "switch to X" opens X only when X is an app. The client resolves these
# spoken folder names before app names (OpenTarget.folders: "music" is the
# Music folder), and these words name a tab, window, mode or the like.
_SWITCH_FOLDERS = {"home", "desktop", "documents", "downloads", "pictures", "music", "movies", "videos", "public"}
_SWITCH_FOLDERS |= {"applications"}
_SWITCH_NOT_APP = re.compile(
    r"\b(?:folder|tabs?|windows?|modes?|views?|screens?|spaces?|desktops?|users?|accounts?|profiles?"
    r"|languages?|keyboards?|layouts?|themes?|pages?)\b|[/~]",
    re.I,
)
_SWITCH = re.compile(r"switch\s+(?:back\s+)?to\s+(.+)", re.I)


def _app_name(rest: str) -> str | None:
    """The app or folder name in "open <rest>", or None when it reads like a task."""
    q = _quoted(rest)
    if q is None:
        name = _OPEN_WHEN.sub("", rest).strip()
        name = re.sub(r"^up\s+", "", name, flags=re.I)  # "open up Safari"
    else:
        name = q.strip()  # open "Visual Studio Code"
    name = re.sub(r"^(the|my)\s+", "", name, flags=re.I).strip()
    name = re.sub(r"\s+(app|application)$", "", name, flags=re.I).strip()
    # "the Music folder" must reach the client as a folder: a bare "Music" is the Music app.
    # A path is a folder already.
    folder = re.search(r"\s+folder$", name, flags=re.I) is not None and not re.match(r"~|.*/", name)
    name = re.sub(r"\s+folder$", "", name, flags=re.I).strip()
    if (
        not name
        or len(name) > MAX_OPEN_CHARS
        or len(name.split()) > 4
        or not _OPEN_NAME.match(name)
        or _ARTICLE.match(name)
        or _TASKY.search(name)
        or name.lower() in _NOT_A_NAME
    ):
        return None
    return f"{name} folder" if folder else name


def _open_intent(name: str) -> Intent:
    if not any(c.isspace() for c in name) and (link := instant_link(name)):
        return Intent("open", text=link)  # "open google.com now"
    return Intent("open", text=name)


_REPEAT = re.compile(
    r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)"
    r"|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?\s+more))$",
    re.I,
)


class InstantError(ValueError):
    """A matched command that cannot run here; the message is for the user."""

    status = "error"  # the task's ending (agent/receipt.ENDINGS)


class UndoRefused(InstantError):
    """ "Undo" after a step SkyDive cannot take back: nothing runs (T8.5)."""

    status = "stopped"


@dataclass(frozen=True)
class Intent:
    kind: str  # open | scroll | press | click | type | repeat | undo
    text: str = ""  # open: the name; type: the text
    keys: tuple[str, ...] = ()
    dx: int = 0
    dy: int = 0
    button: str = "left"
    count: int = 1
    scale: float = 1.0  # repeat: 1 = again, 0.5 = a little more
    pages: float = 0.0  # scroll: signed pages (down > 0); plan() turns it into pixels of the frame


def _quoted(s: str) -> str | None:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'“":
        return s[1:-1]
    if len(s) >= 2 and (s[0], s[-1]) in (("“", "”"), ("‘", "'"), ("‘", "’")):  # match() reads ’ as '
        return s[1:-1]
    return None


def match(
    text: str,
    *,
    last_scroll: tuple[float, int, int] | None = None,
    now: float | None = None,
    platform: str | None = None,
) -> Intent | None:
    """The instant command `text` asks for, or None (send it to the model).

    `last_scroll` is (time, dx, dy) of the last scroll that ran in this
    session; "again" and "a little more" match only within 15 s of it.
    `platform` (session.create; None: the brain's own OS): zoom uses ctrl off macOS.
    """
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > MAX_TYPE_CHARS + 16:
        return None
    # Do this before stripping sentence punctuation: a final dot or ! may
    # belong to the address. Keep multi-part requests on the planner path.
    request = _POLITE.sub("", text.strip())
    typing = bool(_TYPE_VERB.match(request))
    if not typing and _ASKED.match(text.strip()):
        request = re.sub(r"(?<![?\s])\s*\?$", "", request)  # one "?" only: "open it??" stays a question
    request = re.sub(r",?\s+please[.!]*$", "", request, flags=re.I)
    if not typing:
        request = re.sub(r",?\s+for\s+me(?:,?\s+please)?[.!]*$", "", request, flags=re.I)  # "open Chrome for me"
    if match_open := re.fullmatch(r"open\s+(.+)", request, re.I):
        rest = match_open[1]
        quoted = _quoted(rest)
        if quoted is not None or not any(c.isspace() for c in rest):
            if link := instant_link(quoted or rest):
                return Intent("open", text=link)
    s = request.replace("’", "'").rstrip(" .!").strip()
    if not s:
        return None
    low = s.lower()
    verb, _, rest = s.partition(" ")
    verb = verb.lower()
    rest = rest.strip()

    # Quoted words are text to act on, never a shortcut ("search 'undo'").
    if not any(q in s for q in "\"'“”‘«»"):
        m = _SHORTCUT.match(low.lstrip("¡¿").strip())
        if m and m.lastgroup:
            # Undo is planned by the session from its journal (agent/undo.py);
            # `keys` is the plain shortcut when SkyDive has not acted yet.
            kind = "undo" if m.lastgroup == "undo" else "press"
            return Intent(kind, keys=_shortcut_keys(m.lastgroup, platform))

    if verb == "type" and rest:
        q = _quoted(rest)
        if q is not None:
            body = q
        else:
            # Unquoted: literal text only when it does not read like a task
            # ("type a reply to Anna" goes to the model; quote it to type it).
            body = rest
            if _ARTICLE.match(body) or _TASKY.search(body):
                return None
        if not body or len(body) > MAX_TYPE_CHARS or "\n" in body or not body.isprintable():
            return None
        return Intent("type", text=body)

    if verb == "open" and rest:
        name = _app_name(rest)
        return None if name is None else _open_intent(name)

    if (m := _SWITCH.fullmatch(s)) and not _TAB.match(low):
        name = _app_name(m[1])
        if (
            name is None
            or name.lower().endswith(" folder")
            or _SWITCH_NOT_APP.search(m[1])
            or name.lower() in _SWITCH_FOLDERS
            or instant_link(name)
        ):
            return None  # a folder, a tab, a mode or a web address: not switching apps
        return Intent("open", text=name)

    m = _SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        notches = DEFAULT_NOTCHES
        if m.group(2):
            notches = int(m.group(2))
            if not 1 <= notches <= MAX_NOTCHES:
                return None
        elif m.group(3):
            word = m.group(3)
            notches = 8 if "lot" in word else DEFAULT_NOTCHES if word == "more" else 1
        return Intent("scroll", dy=sign * notches * NOTCH_PX)

    m = _PAGE_SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        if m.group(2):
            return Intent("scroll", pages=sign * 0.5)
        n = _NUM.get(m.group(3)) or int(m.group(3))
        if not 1 <= n <= MAX_PAGES:
            return None
        return Intent("scroll", pages=float(sign * n))

    m = _PAGE_KEY.match(low)
    if m:
        return Intent("scroll", pages=1.0 if m.group(1) == "down" else -1.0)

    if _ANOTHER_PAGE.match(low):
        if last_scroll is not None and now is not None:
            t, dx, dy = last_scroll
            if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
                return Intent("repeat", dx=dx, dy=dy)
        if low.startswith("another") and "page" not in low and "screen" not in low:
            return None  # a bare "another" means nothing without a scroll just before
        return Intent("scroll", pages=1.0)

    m = _TAB.match(low)
    if m:
        keys = ("control", "tab") if m.group(1) == "next" else ("control", "shift", "tab")
        return Intent("press", keys=keys)

    m = _ZOOM.match(low)
    if m:
        shortcut = "cmd" if resolve_platform(platform) == "macos" else "control"  # ctrl on Windows and Linux
        return Intent("press", keys=(shortcut, "=") if m.group(1) == "in" else (shortcut, "-"))

    if verb == "press" and rest:
        chord = re.sub(r"^(the\s+)", "", rest, flags=re.I)
        chord = re.sub(r"\s+(key|keys)$", "", chord, flags=re.I).strip()
        words = chord.replace("+", " ").split()
        if chord.split()[-1:] == ["+"] and len(chord.split()) > 1:
            words = chord.rstrip()[:-1].replace("+", " ").split() + ["+"]  # "command +": the plus key
        if not words or len(words) > 5:
            return None
        # "cmd++" and "cmd + +" are cmd and the plus key; parse_combo reads them
        # compact. Other chords ("ctrl shift t") are words joined by +.
        compact = parse_combo("".join(chord.split())) if "+" in chord else None
        combo = compact or parse_combo("+".join(words))
        if combo is None:
            return None
        return Intent("press", keys=tuple(combo))

    m = _CLICK.match(low)
    if m:
        modifier = m.group(1)
        if modifier == "double":
            return Intent("click", count=2)
        if modifier == "right":
            return Intent("click", button="right")
        return Intent("click")

    m = _REPEAT.match(low)
    if m and last_scroll is not None and now is not None:
        t, dx, dy = last_scroll
        if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
            return Intent("repeat", dx=dx, dy=dy, scale=0.5 if m.group(2) else 1.0)
    return None


def _scaled(v: int, k: float) -> int:
    """`v` times `k`, at least one 40 px line, same direction."""
    if not v:
        return 0
    return int(math.copysign(max(40, round(abs(v) * k)), v))


def plan(intent: Intent, width: int, height: int, pointer: tuple[int, int] | None = None) -> list[str]:
    """Command lines for `intent` on a frame of `width` x `height` pixels.

    `pointer` is the user's pointer in that frame's pixels, or None when it
    is unknown or outside the frame. Scrolls land at the pointer when known
    (the pointer then does not jump), else at the frame centre. A click
    needs the pointer.
    """
    if width <= 0 or height <= 0:
        raise InstantError("No screen yet")
    if pointer is not None and not (0 <= pointer[0] < width and 0 <= pointer[1] < height):
        pointer = None
    x, y = pointer if pointer is not None else (width // 2, height // 2)
    k = intent.kind
    if k == "scroll":
        dy = intent.dy
        if intent.pages:
            dy = int(math.copysign(max(NOTCH_PX, round(abs(intent.pages) * height * PAGE_FRACTION)), intent.pages))
        return [f"scroll {x} {y} {intent.dx} {dy}"]
    if k == "repeat":
        return [f"scroll {x} {y} {_scaled(intent.dx, intent.scale)} {_scaled(intent.dy, intent.scale)}"]
    if k in ("press", "undo"):
        return ["press " + "+".join(intent.keys)]
    if k == "type":
        return ["type " + quote(intent.text)]
    if k == "open":
        if error := link_error(intent.text):
            raise InstantError(error)
        if len(intent.text) > MAX_LINK_CHARS:
            raise InstantError(f"That address is over {MAX_LINK_CHARS} characters")
        return ["open " + quote(intent.text)]
    if k == "click":
        if pointer is None:
            raise InstantError("Point at what to click, then hold the talk keys and say “click”.")
        if intent.count == 2:
            return [f"double {x} {y}"]
        return [f"click {x} {y}" + (" right" if intent.button == "right" else "")]
    raise InstantError(f"unknown instant command {k!r}")


def pointer_in_frame(gx: float, gy: float, frame: Frame, displays: dict) -> tuple[int, int] | None:
    """Global Quartz point -> pixels of `frame`, or None when outside it.

    A cropped frame (target-app capture) carries `region` [x, y, w, h] in
    global points; a whole-display frame maps through its display's origin
    and size from `session.create`.
    """
    if not (isinstance(gx, (int, float)) and isinstance(gy, (int, float)) and math.isfinite(gx) and math.isfinite(gy)):
        return None
    region = frame.meta.get("region")
    if isinstance(region, list) and len(region) == 4 and all(isinstance(v, (int, float)) for v in region):
        ox, oy, w_pt, h_pt = region
    else:
        d = displays.get(frame.meta.get("display"))
        if not d:
            return None
        try:
            ox, oy = float(d["origin"][0]), float(d["origin"][1])
            w_pt, h_pt = float(d["width_pt"]), float(d["height_pt"])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    if not (w_pt > 0 and h_pt > 0):
        return None
    lx, ly = gx - ox, gy - oy
    if not (0 <= lx < w_pt and 0 <= ly < h_pt):
        return None
    return int(lx * frame.width / w_pt), int(ly * frame.height / h_pt)
