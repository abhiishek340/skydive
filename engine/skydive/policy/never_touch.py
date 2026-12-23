"""Never-touch apps (T7.4, #150).

The user lists apps (`never_touch = ["1Password", "com.example.bank"]`, names
or bundle ids) that must never reach a model and never take input, without
switching to single-app Private mode. Three places enforce it:

- The brain's safety gate denies, in its first stage, any input while one of
  them is the app the gate knows (the target app, else the frontmost app),
  and any `open` of one. No confirmation can approve it.
- A client that declares the `never_touch` capability gets the list in
  `session.created`: it blacks out those apps' windows in every frame and
  refuses input that would land on one (client error `never_touch`).
- A whole-screen session from a client without that capability is refused
  while the list is set: nothing could keep those apps out of its frames.
  A Private session (one app, everything else black) is fine, unless that
  app is on the list.

Each config layer adds to the list; none can remove an entry.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence

CAPABILITY = "never_touch"


def _norm(s: str) -> str:
    return " ".join(s.casefold().strip().removesuffix(".app").split())


def is_bundle_id(entry: str) -> bool:
    return "." in entry and " " not in entry.strip() and not entry.strip().lower().endswith(".app")


class NeverTouch:
    """A list of app names and bundle ids. A name matches an app name that
    holds it as whole words ("Outlook" matches "Microsoft Outlook", "Mail"
    does not match "Mailplane"); a bundle id matches only itself."""

    def __init__(self, entries: Iterable[str] = ()) -> None:
        self.entries = [e.strip() for e in entries if isinstance(e, str) and e.strip()]
        self._ids = {e.casefold() for e in self.entries if is_bundle_id(e)}
        names = [_norm(e) for e in self.entries if not is_bundle_id(e)]
        self._names = [re.compile(r"(?<!\w)" + re.escape(n) + r"(?!\w)") for n in names if n]

    def __bool__(self) -> bool:
        return bool(self.entries)

    def matches(self, app: str | None) -> bool:
        if not app or not self:
            return False
        if app.strip().casefold() in self._ids:
            return True
        name = _norm(app)
        return any(p.search(name) for p in self._names)

    def why(self, app: str) -> str:
        return f"{app!r} is on your never-touch list"


class NeverTouchRefused(ValueError):
    """A session that could not keep never-touch apps out (the hub closes it
    with this message)."""


def check_session(
    entries: Iterable[str],
    *,
    target_app: str | None,
    capture: str,
    capabilities: Iterable[str],
    platform: str | None = None,
) -> None:
    """Refuse a session that cannot honour the list: Private mode on a
    never-touch app, or whole-screen capture from a client that cannot black
    those apps out. A Windows or Linux client names the shared app as it
    does for `--private` (`KeePass`), which an entry written `KeePass.exe`
    names too (policy/front_app.py `client_app_name`)."""
    from skydive.policy.front_app import client_app_name

    nt = NeverTouch(entries)
    if not nt:
        return
    if target_app and nt.matches(client_app_name(platform, target_app, nt.entries)):
        raise NeverTouchRefused("the shared app is on the never-touch list")
    if capture == "screen" and CAPABILITY not in set(capabilities):
        raise NeverTouchRefused("this client cannot black out never-touch apps: update it or share one app")


REFUSAL = "never_touch: that would reach an app the user marked never touch"
# Pointer events that act where they land: a press, a release, a scroll and a
# drag with a held button (a drag's release fires where it ends).
POINTER_KINDS = {"mouse_down", "mouse_up", "scroll", "mouse_drag"}
KEY_KINDS = {"key_down", "unicode"}
Point = tuple[float, float]


def local_refusal(
    events: Sequence,
    nt: NeverTouch,
    app_at: Callable[[float, float], Sequence[str]],
    frontmost: Callable[[], Sequence[str]],
    pointer: Callable[[], Point | None] | None = None,
) -> str:
    """For `skydive run`, which posts input itself: REFUSAL when `events`
    would press, release, drag or scroll at a point over a never-touch app's
    window (`app_at` gives the names and bundle id of the app on top there),
    or send keys while one is in front; "" otherwise. A plain move only
    hovers. A pointer event without a point (`hold mouse`, `release mouse`)
    acts where the pointer is: the last point the events moved to, else
    `pointer()` (where the pointer is now). When neither is known it is
    refused: it could land anywhere."""
    if not nt:
        return ""
    at: Point | None = None
    known = False
    for ev in events:
        if ev.x is not None and ev.y is not None:
            at, known = (ev.x, ev.y), True
        if ev.kind not in POINTER_KINDS:
            continue
        if not known:
            try:
                at = pointer() if pointer is not None else None
            except Exception:
                at = None
            known = True
        if at is None:
            return REFUSAL
        try:
            names = app_at(at[0], at[1])
        except Exception:
            return REFUSAL
        if any(nt.matches(n) for n in names):
            return REFUSAL
    if any(ev.kind in KEY_KINDS for ev in events) and any(nt.matches(n) for n in frontmost()):
        return REFUSAL
    return ""


def mac_pointer() -> Point | None:
    """Where the pointer is now, in global top-left points (the window
    list's space), or None when it cannot be read. macOS only."""
    try:
        import Quartz as Q

        event = Q.CGEventCreate(None)
        if event is None:
            return None
        loc = Q.CGEventGetLocation(event)
        return (float(loc.x), float(loc.y))
    except Exception:
        return None


def mac_app_at(x: float, y: float) -> list[str]:
    """Owner name and bundle id of the topmost visible window at a global
    point (any layer: a floating panel counts). macOS only."""
    import Quartz as Q
    from AppKit import NSRunningApplication

    info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, 0)
    for w in info or []:
        if float(w.get("kCGWindowAlpha", 1.0)) <= 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        bx, by = float(b.get("X", 0)), float(b.get("Y", 0))
        if bx <= x < bx + float(b.get("Width", 0)) and by <= y < by + float(b.get("Height", 0)):
            pid = w.get("kCGWindowOwnerPID")
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if pid else None
            names = [str(w.get("kCGWindowOwnerName") or "")]
            if app is not None:
                names += [str(app.localizedName() or ""), str(app.bundleIdentifier() or "")]
            return [n for n in names if n]
    return []


def mac_front_window_app() -> list[str]:
    """Owner name, app name and bundle id of the frontmost ordinary window
    (layer 0), asked of the window server on every call. macOS only."""
    import Quartz as Q
    from AppKit import NSRunningApplication

    info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, 0)
    for w in info or []:
        if int(w.get("kCGWindowLayer", 1)) != 0 or float(w.get("kCGWindowAlpha", 1.0)) <= 0:
            continue
        pid = w.get("kCGWindowOwnerPID")
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if pid else None
        names = [str(app.localizedName() or ""), str(app.bundleIdentifier() or "")] if app is not None else []
        names.append(str(w.get("kCGWindowOwnerName") or ""))
        return _unique(names)
    return []


def mac_frontmost() -> list[str]:
    """Names of the app in front: the frontmost window's owner, and
    NSWorkspace's frontmost app. A process without a run loop (`skydive run`)
    sees the latter go stale: it keeps the app that was in front when it
    first asked. Both count, so a never-touch key check matches either."""
    from AppKit import NSWorkspace

    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    stale = [str(app.localizedName() or ""), str(app.bundleIdentifier() or "")] if app else []
    return _unique([*mac_front_window_app(), *stale])


def mac_frontmost_app() -> str | None:
    """The app in front by name, for the per-app policy of `skydive run` (P-04):
    the frontmost window's app, read fresh on every call."""
    names = mac_front_window_app()
    return names[0] if names else None


def _unique(names: Iterable[str]) -> list[str]:
    seen: list[str] = []
    for n in names:
        if n and n not in seen:
            seen.append(n)
    return seen
