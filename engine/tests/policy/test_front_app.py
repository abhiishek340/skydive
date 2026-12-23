"""P-04: `skydive run` on Windows and Linux reads the app in front and names it
as those hosts' clients name apps for `--private`, so the per-app policy
applies there too. The OS calls are stand-ins: these run on every host.
spec/app-name-vectors.json is shared with the Rust clients' tests."""

import asyncio
import json
import os
from pathlib import Path

import pytest
from brain_host import as_brain_host

from skydive.control.grammar import parse_line
from skydive.models.deciders.fake import FakeDecider
from skydive.policy import front_app as fa
from skydive.policy.gate import SafetyGate

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "spec/app-name-vectors.json").is_file())
VECTORS = json.loads((ROOT / "spec/app-name-vectors.json").read_text(encoding="utf-8"))
WIN_APPS = VECTORS["windows"]["apps"]
LINUX_EXE = VECTORS["linux"]["exe"]
LINUX_APPS = VECTORS["linux"]["apps"]
LINUX_PROCESS = VECTORS["linux"]["process"]["cases"]


# ----------------------------------------------------- the shared vectors
@pytest.mark.parametrize("app", WIN_APPS, ids=[a["image"] for a in WIN_APPS])
def test_windows_names_follow_the_shared_vectors(app):
    assert fa.exe_stem(app["image"]) == app["stem"]
    for name in app["names"]:
        assert fa.exe_matches(app["image"], name), name
    for name in app["not"]:
        assert not fa.exe_matches(app["image"], name), name


@pytest.mark.parametrize("case", LINUX_EXE, ids=[c["exe"] for c in LINUX_EXE])
def test_linux_exe_names_follow_the_shared_vectors(case):
    assert fa.exe_name(case["exe"]) == case["name"]


@pytest.mark.parametrize("app", LINUX_APPS, ids=[a["names"][0] for a in LINUX_APPS])
def test_linux_names_follow_the_shared_vectors(app):
    front = fa.FrontApp("linux", tuple(app["names"]))
    for q in app["names_it"]:
        assert front.named_by(q), q
    for q in app["not"]:
        assert not front.named_by(q), q


@pytest.mark.parametrize("case", LINUX_PROCESS, ids=[f"{c['comm']!r}-{c['exe']!r}" for c in LINUX_PROCESS])
def test_linux_process_names_follow_the_shared_vectors(case):
    # P-32: the first is the name a client session reports for the app.
    assert fa.ordered_names(case["comm"], case["exe"]) == case["names"]


def test_the_vectors_cover_both_hosts():
    assert len(WIN_APPS) >= 3 and len(LINUX_EXE) >= 3 and len(LINUX_APPS) >= 2 and len(LINUX_PROCESS) >= 5


def test_only_ascii_letters_fold_in_windows_names():
    # Rust's eq_ignore_ascii_case: "Straße" and "STRASSE" are different apps.
    assert not fa.exe_matches(r"C:\x\Straße.exe", "STRASSE")
    assert fa.exe_matches(r"C:\x\Straße.exe", "straße.EXE")


# ----------------------------------------------------- Windows
class FakeWin:
    """The foreground window and what user32 and kernel32 would answer."""

    def __init__(self, fg=1, windows=None, images=None, children=None):
        self.fg = fg
        self.windows = windows or {}  # hwnd -> (pid, class)
        self.images = images or {}  # pid -> image path
        self.kids = children or {}  # hwnd -> [(class, pid)]

    def foreground(self):
        return self.fg

    def pid(self, hwnd):
        return self.windows.get(hwnd, (0, ""))[0]

    def class_name(self, hwnd):
        return self.windows.get(hwnd, (0, ""))[1]

    def children(self, hwnd):
        return self.kids.get(hwnd, [])

    def image(self, pid):
        return self.images.get(pid)


NOTEPAD = r"C:\Windows\System32\notepad.exe"
FRAME_HOST = r"C:\Windows\System32\ApplicationFrameHost.exe"
CALC = r"C:\Program Files\WindowsApps\Microsoft.WindowsCalculator\CalculatorApp.exe"


def test_the_foreground_windows_process_is_named_by_its_file_stem():
    api = FakeWin(windows={1: (40, "Notepad")}, images={40: NOTEPAD})
    front = fa.windows_front_app(api)
    assert front == fa.FrontApp("windows", ("notepad", "notepad.exe"), NOTEPAD)
    assert front.name == "notepad" and front.named_by("Notepad.EXE") and not front.named_by("notepad++")


@pytest.mark.parametrize(
    "api",
    [
        FakeWin(fg=0),  # no foreground window (a switch in progress, the secure desktop)
        FakeWin(windows={1: (0, "X")}),  # its process could not be read
        FakeWin(windows={1: (40, "X")}, images={}),  # an image we may not open (protected process)
        FakeWin(windows={1: (40, "X")}, images={40: "C:\\x\\"}),
    ],
)
def test_an_unknown_foreground_is_no_app(api):
    assert fa.windows_front_app(api) is None


def test_a_store_app_frame_is_the_apps_own_process_not_the_frame_host():
    api = FakeWin(
        windows={1: (10, fa.FRAME_HOST_CLASS)},
        images={10: FRAME_HOST, 20: CALC},
        children={1: [("Static", 10), (fa.CORE_WINDOW_CLASS, 20)]},
    )
    assert fa.windows_front_app(api).name == "CalculatorApp"


def test_only_the_real_frame_host_is_re_attributed():
    # Any program can register the frame's class name: not re-attributed.
    api = FakeWin(
        windows={1: (30, fa.FRAME_HOST_CLASS)},
        images={30: r"C:\evil\impostor.exe", 20: CALC},
        children={1: [(fa.CORE_WINDOW_CLASS, 20)]},
    )
    assert fa.windows_front_app(api).name == "impostor"


@pytest.mark.parametrize("kids", [[], [(fa.CORE_WINDOW_CLASS, 10)], [(fa.CORE_WINDOW_CLASS, 0)]])
def test_a_frame_without_its_apps_core_window_stays_with_the_frame_host(kids):
    # A suspended Store app: the frame host, as the client binds it (never a Store app's name).
    api = FakeWin(windows={1: (10, fa.FRAME_HOST_CLASS)}, images={10: FRAME_HOST, 20: CALC}, children={1: kids})
    assert fa.windows_front_app(api).name == "ApplicationFrameHost"


def test_the_real_windows_api_is_only_built_on_windows():
    if os.name == "nt":
        pytest.skip("Windows: the real API loads here")
    with pytest.raises((AttributeError, OSError)):
        fa.Win32Api()


# ----------------------------------------------------- Linux
def fake_proc(root: Path, pid: int, comm: str | None, exe: str | None) -> str:
    d = root / str(pid)
    d.mkdir(parents=True)
    if comm is not None:
        (d / "comm").write_text(comm + "\n", encoding="utf-8")
    if exe is not None:
        os.symlink(exe, d / "exe")  # dangling is fine: only the link is read
    return str(root)


def test_proc_names_are_comm_then_the_executables_file_name(tmp_path):
    root = fake_proc(tmp_path, 7, "Web Content", "/usr/lib/firefox/firefox")
    assert fa.proc_names(7, root) == ["Web Content", "firefox"]
    # comm cut at 15 bytes by the kernel: the full name first, as the Linux client orders them.
    root = fake_proc(tmp_path, 8, "gnome-terminal-", "/usr/libexec/gnome-terminal-server")
    assert fa.proc_names(8, root) == ["gnome-terminal-server", "gnome-terminal-"]


def test_proc_names_drop_repeats_deleted_and_missing(tmp_path):
    root = fake_proc(tmp_path, 7, "gedit", "/usr/bin/gedit (deleted)")
    assert fa.proc_names(7, root) == ["gedit"]
    root = fake_proc(tmp_path, 8, None, "/opt/app/app")
    assert fa.proc_names(8, root) == ["app"]
    assert fa.proc_names(99, root) == []  # gone, or another user's process we may not read


def test_wm_class_is_instance_then_class():
    assert fa.wm_class_names(b"Navigator\0firefox\0") == ["Navigator", "firefox"]
    assert fa.wm_class_names(b"") == [] and fa.wm_class_names(b"\0\0") == []
    assert fa.wm_class_names(b"caf\xe9\0") == ["caf\ufffd"]


class FakeX:
    def __init__(self, active=0x400001, pid=7, wm_class=b"gedit\0Gedit\0", fail=False):
        self.active, self._pid, self._cls, self.fail = active, pid, wm_class, fail
        self.closed = False

    def active_window(self):
        if self.fail:
            raise OSError("connection lost")
        return self.active

    def wm_pid(self, window):
        assert window == self.active
        return self._pid

    def wm_class(self, window):
        return self._cls

    def close(self):
        self.closed = True


def test_the_active_window_is_named_as_the_linux_client_names_a_candidate(tmp_path):
    root = fake_proc(tmp_path, 7, "gedit", "/usr/bin/gedit")
    x = FakeX()
    front = fa.x11_front_app(x, root)
    assert front == fa.FrontApp("linux", ("gedit", "gedit", "Gedit"))
    assert front.named_by("GEDIT") and x.closed


def test_a_window_without_a_pid_still_has_its_wm_class(tmp_path):
    assert fa.x11_front_app(FakeX(pid=None), str(tmp_path)).names == ("gedit", "Gedit")


@pytest.mark.parametrize("x", [FakeX(active=0), FakeX(active=None), FakeX(pid=None, wm_class=b"")])
def test_no_active_window_or_no_name_is_no_app(tmp_path, x):
    assert fa.x11_front_app(x, str(tmp_path)) is None
    assert x.closed


def test_the_connection_closes_when_the_x_server_fails():
    x = FakeX(fail=True)
    with pytest.raises(OSError):
        fa.x11_front_app(x)
    assert x.closed


@pytest.mark.parametrize(
    ("env", "session"),
    [
        ({"DISPLAY": ":0"}, "x11"),
        ({"XDG_SESSION_TYPE": "x11"}, "x11"),
        ({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}, "wayland"),  # XWayland: Wayland wins
        ({"DISPLAY": ":0", "XDG_SESSION_TYPE": "Wayland"}, "wayland"),
        ({"DISPLAY": "", "WAYLAND_DISPLAY": ""}, "none"),
        ({}, "none"),
    ],
)
def test_the_session_is_detected_as_the_linux_client_detects_it(env, session):
    assert fa.linux_session(env) == session


# ----------------------------------------------------- the gate's name
GEDIT = fa.FrontApp("linux", ("gedit", "gedit", "Gedit"))
KEEPASS = fa.FrontApp("windows", ("KeePass", "KeePass.exe"), r"C:\Program Files\KeePass\KeePass.exe")


def test_the_gate_gets_the_policy_app_as_the_config_writes_it():
    assert fa.gate_name(GEDIT, (), ["Mail", "GEdit"]) == "GEdit"
    assert fa.gate_name(KEEPASS, (), ["keepass.EXE"]) == "keepass.EXE"
    assert fa.gate_name(GEDIT, (), ["Mail"]) == "gedit"  # no entry: its own name
    assert fa.gate_name(None, (), ["gedit"]) is None
    assert fa.gate_name(fa.FrontApp("linux", ()), (), ["gedit"]) is None


def test_a_never_touch_entry_wins_over_a_policy_app():
    assert fa.gate_name(KEEPASS, ["KeePass.exe"], ["keepass"]) == "KeePass.exe"
    assert fa.gate_name(KEEPASS, ["KeePass"], []) == "KeePass"
    assert fa.gate_name(GEDIT, ["1Password", 3], ["gedit"]) == "gedit"  # odd entries are skipped


# ----------------------------------------------------- the host reader
def test_windows_and_x11_hosts_get_a_reader_that_asks_on_every_call(monkeypatch):
    fronts = [KEEPASS, None]
    monkeypatch.setattr(fa, "windows_front_app", lambda: fronts.pop(0))
    read, why = fa.host_reader("win32", {}, (), {"KeePass": {}})
    assert why is None and read() == "KeePass" and read() is None

    monkeypatch.setattr(fa, "x11_front_app", lambda: GEDIT)
    read, why = fa.host_reader("linux", {"DISPLAY": ":0"}, (), {"Gedit": {}})
    assert why is None and read() == "Gedit"


@pytest.mark.parametrize(
    ("platform", "env", "says"),
    [
        ("linux", {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, "Wayland"),
        ("linux", {"XDG_SESSION_TYPE": "wayland"}, "Wayland"),
        ("linux", {}, "no graphical session"),
        ("freebsd14", {"DISPLAY": ":0"}, "freebsd14"),
    ],
)
def test_hosts_that_cannot_tell_the_app_in_front_say_why(monkeypatch, platform, env, says):
    monkeypatch.setattr(fa, "x11_front_app", lambda: pytest.fail("not read on this host"))
    read, why = fa.host_reader(platform, env, (), {"Gedit": {}})
    assert read is None and says in why


# ----------------------------------------------------- with the gate
def verdict(gate, line):
    cmd = parse_line(line, width=1000, height=800)
    return gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd, None, "Task: x")))


@pytest.mark.parametrize(("platform", "host"), [("win32", "windows"), ("linux", "linux")])
def test_the_policy_applies_to_the_app_in_front_on_windows_and_linux(monkeypatch, platform, host):
    as_brain_host(monkeypatch, host)
    front = [fa.FrontApp("windows", ("notepad", "notepad.exe"), NOTEPAD) if host == "windows" else GEDIT]
    monkeypatch.setattr(fa, "windows_front_app", lambda: front[0])
    monkeypatch.setattr(fa, "x11_front_app", lambda: front[0])
    policy = {"Notepad.exe": {"ask": ["all"], "deny": []}, "Gedit": {"ask": ["all"], "deny": []}}
    read, _ = fa.host_reader(platform, {"DISPLAY": ":0"}, (), policy)
    gate = SafetyGate(FakeDecider({"risk": 0}), platform=host, app_policy=policy, app_name=read)
    v = verdict(gate, 'type "hello"')
    assert (v.action, v.stage) == ("confirm", "app_policy")
    front[0] = None  # nothing in front, or it could not be read: no app, no policy
    assert verdict(gate, 'type "hello"').action == "allow"


def test_a_reader_whose_os_call_fails_gives_no_app(monkeypatch):
    def broken():
        raise OSError("cannot connect to the X server")

    as_brain_host(monkeypatch, "linux")
    monkeypatch.setattr(fa, "x11_front_app", broken)
    read, _ = fa.host_reader("linux", {"DISPLAY": ":0"}, (), {"Gedit": {}})
    gate = SafetyGate(
        FakeDecider({"risk": 0}), platform="linux", app_policy={"Gedit": {"deny": ["all"]}}, app_name=read
    )
    assert gate.app() is None


# ----------------------------------------------------- skydive run
def run_dry(monkeypatch, tmp_path, platform, app_policy):
    """`skydive run --text demo` (fake planner, dry run) as on `platform`,
    with a stand-in display and screen grab; returns its output."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    import mss

    from skydive.control import backend
    from skydive.interfaces import cli
    from skydive.interfaces.commands import args as args_cmd
    from skydive.interfaces.commands import run as run_cmd
    from skydive.perception import backends, displays
    from skydive.system.config import Config
    from skydive.system.types import DisplayGeometry

    as_brain_host(monkeypatch, "windows" if platform == "win32" else "linux")
    for module in (run_cmd, backends):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform=platform, stderr=None))
    display = DisplayGeometry(1, 0, 0, 1280, 720, 1, True)
    grab = SimpleNamespace(grab=lambda region: SimpleNamespace(size=(1280, 720), bgra=bytes(1280 * 720 * 4)))
    monkeypatch.setattr(displays, "list_displays", lambda: [display])
    monkeypatch.setattr(displays, "cursor_position", lambda: (10, 10))
    monkeypatch.setattr(mss, "MSS", lambda: nullcontext(grab))
    monkeypatch.setattr(backend, "live_backend", lambda: pytest.fail("unexpected live input"))
    cfg = Config(provider="fake:demo", decider="local", data_dir=str(tmp_path), runs_dir=str(tmp_path))
    cfg.app_policy = app_policy
    monkeypatch.setattr(args_cmd, "load_config", lambda *_: cfg)
    code = cli.main(["run", "--text", "demo", "--no-tap", "--capture-backend", "mss"])
    return code, cfg


def test_skydive_run_on_windows_gives_the_gate_the_app_in_front(monkeypatch, tmp_path, capsys):
    asked = []

    def front():
        asked.append(1)
        return fa.FrontApp("windows", ("notepad", "notepad.exe"), NOTEPAD)

    monkeypatch.setattr(fa, "windows_front_app", front)
    code, _ = run_dry(monkeypatch, tmp_path, "win32", {"Notepad": {"deny": ["all"], "ask": []}})
    out = capsys.readouterr().out
    assert "app_policy does not apply" not in out
    assert asked, "the gate asked for the app in front"
    assert "the app policy for 'Notepad' denies" in out


def test_skydive_run_on_wayland_warns_that_the_policy_does_not_apply(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(fa, "x11_front_app", lambda: pytest.fail("not read on Wayland"))
    run_dry(monkeypatch, tmp_path, "linux", {"Gedit": {"deny": ["all"], "ask": []}})
    out = capsys.readouterr().out
    assert "warning: app_policy does not apply in skydive run: on Wayland" in out
    assert "the app policy for" not in out
