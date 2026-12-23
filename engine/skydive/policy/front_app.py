"""The app in front on a Windows or Linux brain host, for `skydive run` (P-04).

`skydive run` has no client to report the app in front, so the safety gate
reads it here, on every decision. Apps are named the way the Windows and
Linux clients name them for `--private NAME`, which is the name a client
session reports as its app, so one `[app_policy.<App>]` entry works in both:

- Windows: the file stem of the foreground window's process image
  (`notepad` for C:\\Windows\\System32\\notepad.exe; `Notepad.exe` or a full
  path name it too). A Store app's frame counts as the app's own process,
  never ApplicationFrameHost.exe (native/windows/src/winlist.rs).
- Linux on X11: the active window (`_NET_ACTIVE_WINDOW`) by its process name
  (/proc/PID/comm), its executable's file name and its WM_CLASS, compared
  after trimming, ignoring case (native/linux/src/target.rs). The AT-SPI
  application name, which the client also accepts, is not read here.
- Wayland: unknown. No Wayland protocol or desktop portal tells a client
  which app is in front, and XWayland's active window covers X clients only.

spec/app-name-vectors.json holds the cases both languages are tested on.
The OS is asked through small objects (`WinApi`, `X11Api`) so the naming
rules are tested on every host with fakes.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from skydive.policy.never_touch import NeverTouch
from skydive.system.platforms import resolve_platform

# native/windows/src/winlist.rs
FRAME_HOST_CLASS = "ApplicationFrameWindow"
CORE_WINDOW_CLASS = "Windows.UI.Core.CoreWindow"
FRAME_HOST_IMAGE = "ApplicationFrameHost.exe"

WAYLAND_UNKNOWN = (
    "on Wayland no protocol or portal says which app is in front, so it is unknown "
    "(the Linux client's Private sessions still apply it, by the name given to --private)"
)
NO_SESSION = "no graphical session (DISPLAY is not set), so the app in front is unknown"


# ----------------------------------------------------------------- naming
def exe_stem(path: str) -> str:
    """The file stem of an executable path: after the last `\\` or `/`,
    without `.exe` in any case (winlist.rs `exe_stem`)."""
    file = path.replace("\\", "/").rsplit("/", 1)[-1]
    return file[:-4] if file[-4:].lower() == ".exe" else file


def exe_matches(image_path: str, query: str) -> bool:
    """`--private QUERY` on Windows: its file stem is the image's, ignoring
    ASCII case (winlist.rs `exe_matches`)."""
    want = exe_stem(query)
    return bool(want) and _ascii_fold(exe_stem(image_path)) == _ascii_fold(want)


def _ascii_fold(s: str) -> str:
    # Rust's eq_ignore_ascii_case: only A-Z fold.
    return s.translate(_ASCII_LOWER)


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def exe_name(link: str) -> str | None:
    """The file name of a /proc/PID/exe link, without the " (deleted)" /proc
    adds (proc.rs `exe_name`)."""
    link = link.removesuffix(" (deleted)")
    name = link.rsplit("/", 1)[-1]
    return name or None


COMM_MAX = 15  # bytes of a process name the kernel keeps in comm (TASK_COMM_LEN)


def ordered_names(comm: str | None, exe_link: str | None) -> list[str]:
    """A process's names from /proc/PID/comm and the /proc/PID/exe link
    (None: unreadable): comm, then the exe file name; when comm is the
    kernel's 15-byte cut of the exe file name, the full name first (proc.rs
    `ordered_names`). The first is the name the Linux client reports for the
    app, and the one shown here."""
    c = (comm or "").strip() or None
    e = exe_name(exe_link) if exe_link is not None else None
    if c and e and len(c.encode()) == COMM_MAX and len(e.encode()) > COMM_MAX and e.startswith(c):
        return [e, c]
    out = [c] if c else []
    if e and e not in out:
        out.append(e)
    return out


def wm_class_names(value: bytes) -> list[str]:
    """WM_CLASS (instance and class, NUL-separated) as the client reads it."""
    return [part.decode("utf-8", "replace") for part in value.split(b"\0") if part]


def linux_names_it(names: Sequence[str], query: str) -> bool:
    """`--private QUERY` on Linux: one of the names equals it after trimming,
    ignoring case (target.rs `resolve`). `pid:N` names a process, not an app."""
    q = query.strip()
    if not q or q.startswith("pid:"):
        return False
    q = q.lower()
    return any(n.strip().lower() == q for n in names)


@dataclass(frozen=True)
class FrontApp:
    """The app in front: its names (the first is how it is shown) and, on
    Windows, its process image, which the matching uses."""

    host: str  # "windows" or "linux"
    names: tuple[str, ...]
    image: str = ""

    @property
    def name(self) -> str | None:
        return self.names[0] if self.names else None

    def named_by(self, query: str) -> bool:
        """Whether `query` names this app as `--private` would on its host."""
        if self.host == "windows":
            return exe_matches(self.image, query)
        return linux_names_it(self.names, query)


def gate_name(front: FrontApp | None, never_touch: Iterable[str] = (), policy_apps: Iterable[str] = ()) -> str | None:
    """The name the gate gets for the app in front: the first never-touch
    entry that names it, else the first `app_policy` app that does (written
    as the config writes it, so the gate's lookup finds it), else its own
    name. An app answers to several names on these hosts, and the gate
    compares one."""
    if front is None or not front.names:
        return None
    for entry in never_touch:
        if not isinstance(entry, str):
            continue
        listed = NeverTouch([entry])
        if front.named_by(entry) or any(listed.matches(n) for n in front.names):
            return entry
    for app in policy_apps:
        if isinstance(app, str) and front.named_by(app):
            return app
    return front.name


def client_app_name(
    platform: str | None,
    name: object,
    never_touch: Iterable[str] = (),
    policy_apps: Iterable[str] = (),
) -> str | None:
    """The name the gate compares for a client session's app: its
    `target_app`, or the app in front from `client.state` (P-32). Windows and
    Linux clients name apps as they do for `--private` (`notepad`; comm or
    the exe file name), so there the never-touch or `app_policy` entry that
    names the app as `--private` would (`Notepad.exe`, a full path) is
    returned as written, as for `skydive run`'s reader ([`gate_name`]). Other
    clients' names are compared as they are."""
    if not isinstance(name, str) or not name.strip():
        return None
    host = resolve_platform(platform)
    if host == "windows":
        front = FrontApp("windows", (name,), name)
    elif host == "linux":
        front = FrontApp("linux", (name,))
    else:
        return name
    return gate_name(front, never_touch, policy_apps)


# ----------------------------------------------------------------- Windows
class WinApi(Protocol):
    def foreground(self) -> int: ...  # HWND, 0: none
    def pid(self, hwnd: int) -> int: ...  # 0: unknown
    def class_name(self, hwnd: int) -> str: ...
    def children(self, hwnd: int) -> list[tuple[str, int]]: ...  # (class, pid) of descendants
    def image(self, pid: int) -> str | None: ...


def windows_front_app(api: WinApi | None = None) -> FrontApp | None:
    """The app of the foreground window, named as the Windows client names
    it. A Store app frame is attributed to its CoreWindow child's process,
    and only when the frame's own process is ApplicationFrameHost.exe (any
    program can register that class name): winlist.rs `owner`."""
    api = api or _win32()
    hwnd = api.foreground()
    if not hwnd:
        return None
    pid = api.pid(hwnd)
    if not pid:
        return None
    image = api.image(pid)
    if api.class_name(hwnd) == FRAME_HOST_CLASS and image and exe_matches(image, FRAME_HOST_IMAGE):
        hosted = next((p for c, p in api.children(hwnd) if c == CORE_WINDOW_CLASS and p and p != pid), None)
        if hosted is not None:
            image = api.image(hosted)
    if not image or not exe_stem(image):
        return None
    file = image.replace("\\", "/").rsplit("/", 1)[-1]
    return FrontApp("windows", tuple(dict.fromkeys([exe_stem(image), file])), image)


_WIN32: list[WinApi] = []


def _win32() -> WinApi:
    if not _WIN32:
        _WIN32.append(Win32Api())
    return _WIN32[0]


class Win32Api:
    """WinApi through ctypes (user32, kernel32). Windows only."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ct = ctypes
        u = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        self._enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined]
        u.EnumChildWindows.argtypes = [wintypes.HWND, self._enum_proc, wintypes.LPARAM]
        u.EnumChildWindows.restype = wintypes.BOOL
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        self._u, self._k, self._w = u, k, wintypes

    def foreground(self) -> int:
        return int(self._u.GetForegroundWindow() or 0)

    def pid(self, hwnd: int) -> int:
        pid = self._w.DWORD(0)
        self._u.GetWindowThreadProcessId(hwnd, self._ct.byref(pid))
        return int(pid.value)

    def class_name(self, hwnd: int) -> str:
        buf = self._ct.create_unicode_buffer(256)
        n = self._u.GetClassNameW(hwnd, buf, len(buf))
        return buf.value[:n] if n > 0 else ""

    def children(self, hwnd: int) -> list[tuple[str, int]]:
        found: list[tuple[str, int]] = []

        def visit(child: int, _lparam: int) -> bool:
            found.append((self.class_name(child), self.pid(child)))
            return len(found) < 512

        self._u.EnumChildWindows(hwnd, self._enum_proc(visit), 0)
        return found

    def image(self, pid: int) -> str | None:
        h = self._k.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return None
        try:
            buf = self._ct.create_unicode_buffer(32768)
            size = self._w.DWORD(len(buf))
            if not self._k.QueryFullProcessImageNameW(h, 0, buf, self._ct.byref(size)):
                return None
            return buf.value[: size.value] or None
        finally:
            self._k.CloseHandle(h)


# ----------------------------------------------------------------- Linux
def linux_session(env: Mapping[str, str]) -> str:
    """The session kind (wayland, x11 or none), as the Linux client decides
    it (display.rs `detect`): Wayland wins when both are set, since XWayland
    sessions export DISPLAY too."""
    kind = (env.get("XDG_SESSION_TYPE") or "").lower()
    if kind == "wayland" or env.get("WAYLAND_DISPLAY"):
        return "wayland"
    if kind == "x11" or env.get("DISPLAY"):
        return "x11"
    return "none"


class X11Api(Protocol):
    def active_window(self) -> int | None: ...
    def wm_pid(self, window: int) -> int | None: ...
    def wm_class(self, window: int) -> bytes: ...
    def close(self) -> None: ...


def proc_names(pid: int, proc_root: str = "/proc") -> list[str]:
    """/proc/PID/comm and the file name of /proc/PID/exe, in the Linux
    client's order (proc.rs `names`, `ordered_names`)."""
    comm = exe = None
    try:
        with open(os.path.join(proc_root, str(pid), "comm"), encoding="utf-8", errors="replace") as f:
            comm = f.read()
    except OSError:
        pass
    try:
        exe = os.readlink(os.path.join(proc_root, str(pid), "exe"))
    except OSError:
        pass
    return ordered_names(comm, exe)


def x11_front_app(api: X11Api | None = None, proc_root: str = "/proc") -> FrontApp | None:
    """The app of the active X11 window, named as the Linux client names a
    candidate (x11.rs `candidates`): process names, then WM_CLASS parts."""
    api = api or XcbApi()
    try:
        win = api.active_window()
        if not win:
            return None
        pid = api.wm_pid(win)
        names = proc_names(pid, proc_root) if pid else []
        names += wm_class_names(api.wm_class(win))
    finally:
        api.close()
    return FrontApp("linux", tuple(names)) if names else None


class XcbApi:
    """X11Api through libxcb with ctypes: one connection per reader call.
    libxcb returns each request's error with its reply, so a window that
    went away is an empty answer, never Xlib's process-wide error handler
    (which `mss` also sets)."""

    LIBS = ("libxcb.so.1", "libxcb.so", "libxcb.1.dylib")
    WM_CLASS, STRING, CARDINAL, WINDOW = 67, 31, 6, 33

    def __init__(self, display: str | None = None, library: str | None = None) -> None:
        import ctypes
        import ctypes.util

        ct = self._ct = ctypes
        lib = None
        for name in (library,) if library else (ctypes.util.find_library("xcb"), *self.LIBS):
            if not name:
                continue
            try:
                lib = ctypes.CDLL(name)
                break
            except OSError:
                continue
        if lib is None:
            raise OSError("libxcb not found")
        libc_name = ctypes.util.find_library("c")
        self._free = ctypes.CDLL(libc_name).free if libc_name else ctypes.CDLL(None).free
        self._free.argtypes = [ctypes.c_void_p]
        self._free.restype = None

        class Cookie(ct.Structure):
            _fields_ = [("sequence", ct.c_uint)]

        class AtomReply(ct.Structure):
            _fields_ = [
                ("response_type", ct.c_uint8),
                ("pad0", ct.c_uint8),
                ("sequence", ct.c_uint16),
                ("length", ct.c_uint32),
                ("atom", ct.c_uint32),
            ]

        class PropReply(ct.Structure):
            _fields_ = [
                ("response_type", ct.c_uint8),
                ("format", ct.c_uint8),
                ("sequence", ct.c_uint16),
                ("length", ct.c_uint32),
                ("type", ct.c_uint32),
                ("bytes_after", ct.c_uint32),
                ("value_len", ct.c_uint32),
                ("pad0", ct.c_uint8 * 12),
            ]

        class Screen(ct.Structure):
            _fields_ = [("root", ct.c_uint32)]  # the rest is not read

        class ScreenIter(ct.Structure):
            _fields_ = [("data", ct.POINTER(Screen)), ("rem", ct.c_int), ("index", ct.c_int)]

        err_pp = ct.POINTER(ct.c_void_p)
        lib.xcb_connect.argtypes = [ct.c_char_p, ct.POINTER(ct.c_int)]
        lib.xcb_connect.restype = ct.c_void_p
        lib.xcb_connection_has_error.argtypes = [ct.c_void_p]
        lib.xcb_connection_has_error.restype = ct.c_int
        lib.xcb_disconnect.argtypes = [ct.c_void_p]
        lib.xcb_disconnect.restype = None
        lib.xcb_get_setup.argtypes = [ct.c_void_p]
        lib.xcb_get_setup.restype = ct.c_void_p
        lib.xcb_setup_roots_iterator.argtypes = [ct.c_void_p]
        lib.xcb_setup_roots_iterator.restype = ScreenIter
        lib.xcb_screen_next.argtypes = [ct.POINTER(ScreenIter)]
        lib.xcb_screen_next.restype = None
        lib.xcb_intern_atom.argtypes = [ct.c_void_p, ct.c_uint8, ct.c_uint16, ct.c_char_p]
        lib.xcb_intern_atom.restype = Cookie
        lib.xcb_intern_atom_reply.argtypes = [ct.c_void_p, Cookie, err_pp]
        lib.xcb_intern_atom_reply.restype = ct.POINTER(AtomReply)
        lib.xcb_get_property.argtypes = [
            ct.c_void_p,
            ct.c_uint8,
            ct.c_uint32,
            ct.c_uint32,
            ct.c_uint32,
            ct.c_uint32,
            ct.c_uint32,
        ]
        lib.xcb_get_property.restype = Cookie
        lib.xcb_get_property_reply.argtypes = [ct.c_void_p, Cookie, err_pp]
        lib.xcb_get_property_reply.restype = ct.POINTER(PropReply)
        lib.xcb_get_property_value.argtypes = [ct.POINTER(PropReply)]
        lib.xcb_get_property_value.restype = ct.c_void_p
        lib.xcb_get_property_value_length.argtypes = [ct.POINTER(PropReply)]
        lib.xcb_get_property_value_length.restype = ct.c_int
        self._lib = lib

        screen = ct.c_int(0)
        conn = lib.xcb_connect(display.encode() if display else None, ct.byref(screen))
        if not conn or lib.xcb_connection_has_error(conn):
            if conn:
                lib.xcb_disconnect(conn)
            raise OSError("cannot connect to the X server")
        self._conn = conn
        it = lib.xcb_setup_roots_iterator(lib.xcb_get_setup(conn))
        for _ in range(screen.value):
            if it.rem <= 1:
                break
            lib.xcb_screen_next(ct.byref(it))
        if not it.data:
            self.close()
            raise OSError("the X server has no screen")
        self._root = int(it.data[0].root)

    def _reply(self, fn: Any, cookie: Any) -> Any:
        err = self._ct.c_void_p()
        reply = fn(self._conn, cookie, self._ct.byref(err))
        if err.value:
            self._free(err)
        return reply if reply else None

    def _atom(self, name: bytes) -> int:
        reply = self._reply(self._lib.xcb_intern_atom_reply, self._lib.xcb_intern_atom(self._conn, 1, len(name), name))
        if reply is None:
            return 0
        try:
            return int(reply.contents.atom)
        finally:
            self._free(reply)

    def _property(self, window: int, prop: int, kind: int, words: int) -> tuple[int, bytes]:
        if not prop:
            return 0, b""
        cookie = self._lib.xcb_get_property(self._conn, 0, window, prop, kind, 0, words)
        reply = self._reply(self._lib.xcb_get_property_reply, cookie)
        if reply is None:
            return 0, b""
        try:
            n = self._lib.xcb_get_property_value_length(reply)
            data = self._lib.xcb_get_property_value(reply)
            return int(reply.contents.format), self._ct.string_at(data, n) if n > 0 and data else b""
        finally:
            self._free(reply)

    def _card32(self, window: int, prop: int, kind: int) -> int | None:
        # libxcb hands format-32 values over in this machine's byte order.
        fmt, data = self._property(window, prop, kind, 1)
        return self._ct.c_uint32.from_buffer_copy(data[:4]).value if fmt == 32 and len(data) >= 4 else None

    def active_window(self) -> int | None:
        return self._card32(self._root, self._atom(b"_NET_ACTIVE_WINDOW"), self.WINDOW) or None

    def wm_pid(self, window: int) -> int | None:
        return self._card32(window, self._atom(b"_NET_WM_PID"), self.CARDINAL) or None

    def wm_class(self, window: int) -> bytes:
        fmt, data = self._property(window, self.WM_CLASS, self.STRING, 256)
        return data if fmt == 8 else b""

    def close(self) -> None:
        conn, self._conn = getattr(self, "_conn", None), None
        if conn:
            self._lib.xcb_disconnect(conn)


# ----------------------------------------------------------------- the host
def host_reader(
    platform: str,
    env: Mapping[str, str],
    never_touch: Sequence[str] = (),
    app_policy: Mapping[str, object] | None = None,
) -> tuple[Callable[[], str | None] | None, str | None]:
    """For `skydive run` on Windows or Linux: a reader of the app in front
    for the safety gate (None when this host cannot have one), and why not.
    The reader asks the OS on every call; one that fails gives no app (the
    gate's `app()` turns its error into None)."""
    read: Callable[[], FrontApp | None]
    if platform == "win32":
        read = windows_front_app
    elif platform.startswith("linux") and linux_session(env) == "x11":
        read = x11_front_app
    elif platform.startswith("linux"):
        session = linux_session(env)
        return None, WAYLAND_UNKNOWN if session == "wayland" else NO_SESSION
    else:
        return None, f"the app in front cannot be read on {platform}"
    keys = list(app_policy or {})
    return (lambda: gate_name(read(), never_touch, keys)), None
