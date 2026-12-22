"""P-04: `skydive run` gives the safety gate the app in front, read on its own
macOS host, so the per-app policy applies there too. The reader asks the
window server on every call: NSWorkspace's frontmost app goes stale in a
process without a run loop, which also let never-touch key checks miss."""

import asyncio
import sys
from types import SimpleNamespace

import pytest
from brain_host import as_brain_host

from skydive.control.grammar import parse_line
from skydive.models.deciders.fake import FakeDecider
from skydive.policy import never_touch as nt
from skydive.policy.gate import SafetyGate


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def verdict(gate, line):
    cmd = parse_line(line, width=1000, height=800)
    return gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd, None, "Task: x")))


POLICY = {"Notes": {"ask": ["all"], "deny": []}}


def gate(reader):
    return SafetyGate(FakeDecider({"risk": 0}), platform="macos", app_policy=POLICY, app_name=reader)


def test_the_gate_applies_the_policy_of_the_app_the_reader_names_on_each_decision():
    front = ["Notes"]
    g = gate(lambda: front[0])
    v = verdict(g, 'type "hello"')
    assert (v.action, v.stage) == ("confirm", "app_policy")
    front[0] = "Safari"  # the user switched apps: the next decision sees it
    assert verdict(g, 'type "hello"').action == "allow"


@pytest.mark.parametrize("reader", [lambda: "", lambda: "  ", lambda: None, lambda: 3])
def test_an_empty_or_odd_name_is_no_app(reader):
    assert gate(reader).app() is None


def test_a_reader_that_fails_gives_no_app_and_does_not_fail_the_decision():
    def broken():
        raise RuntimeError("window server unavailable")

    g = gate(broken)
    assert g.app() is None
    assert verdict(g, 'type "hello"').action == "allow"


def test_without_a_reader_the_gate_knows_no_app():
    assert SafetyGate(None).app() is None


# ----------------------------------------------------- the macOS readers
def fake_mac(monkeypatch, windows, running, workspace_front):
    """Stand-ins for Quartz and AppKit: `windows` front to back, `running`
    pid -> (name, bundle id), `workspace_front` what a stale NSWorkspace says."""

    class App:
        def __init__(self, name, bundle):
            self._n, self._b = name, bundle

        def localizedName(self):
            return self._n

        def bundleIdentifier(self):
            return self._b

    class Running:
        @staticmethod
        def runningApplicationWithProcessIdentifier_(pid):
            return App(*running[pid]) if pid in running else None

    workspace = SimpleNamespace(frontmostApplication=lambda: App(*workspace_front) if workspace_front else None)
    appkit = SimpleNamespace(
        NSRunningApplication=Running,
        NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace),
    )
    quartz = SimpleNamespace(
        CGWindowListCopyWindowInfo=lambda options, relative: windows,
        kCGWindowListOptionOnScreenOnly=1,
        kCGWindowListExcludeDesktopElements=16,
    )
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setitem(sys.modules, "Quartz", quartz)


def window(pid, owner, layer=0, alpha=1.0):
    return {"kCGWindowOwnerPID": pid, "kCGWindowOwnerName": owner, "kCGWindowLayer": layer, "kCGWindowAlpha": alpha}


RUNNING = {
    1: ("1Password", "com.1password.1password"),
    2: ("Code", "com.microsoft.VSCode"),
    3: ("Dock", "com.apple.dock"),
}


def test_the_front_window_reader_skips_menus_overlays_and_invisible_windows(monkeypatch):
    windows = [window(3, "Dock", layer=20), window(2, "Code", alpha=0.0), window(1, "1Password"), window(2, "Code")]
    fake_mac(monkeypatch, windows, RUNNING, ("Code", "com.microsoft.VSCode"))
    assert nt.mac_front_window_app() == ["1Password", "com.1password.1password"]
    assert nt.mac_frontmost_app() == "1Password"


def test_no_ordinary_window_means_no_app(monkeypatch):
    fake_mac(monkeypatch, [window(3, "Dock", layer=20)], RUNNING, None)
    assert nt.mac_front_window_app() == [] and nt.mac_frontmost_app() is None
    assert nt.mac_frontmost() == []


def test_a_window_whose_process_is_gone_still_names_its_owner(monkeypatch):
    fake_mac(monkeypatch, [window(9, "Gone App")], RUNNING, None)
    assert nt.mac_front_window_app() == ["Gone App"]


def test_a_never_touch_key_check_matches_the_window_in_front_even_when_nsworkspace_is_stale(monkeypatch):
    from skydive.control.events import OSEvent

    # NSWorkspace still says Code (stale); the window in front is 1Password's.
    fake_mac(monkeypatch, [window(1, "1Password"), window(2, "Code")], RUNNING, ("Code", "com.microsoft.VSCode"))
    names = nt.mac_frontmost()
    assert "1Password" in names and "Code" in names
    barred = nt.NeverTouch(["1Password"])
    key = OSEvent("key_down", key="a")
    assert nt.local_refusal([key], barred, lambda x, y: [], nt.mac_frontmost) == nt.REFUSAL
