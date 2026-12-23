"""The brain's hash lock (tools/release/brain-lock.txt) for every package: the DMG installs all of
it; the AppImage and MSI install the part that applies to their OS (dmg_brain.py requirements),
the MSI adds tools/release/brain-lock-windows.txt (pins that install on Windows only), always with
--require-hashes from PyPI and the brain itself offline."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("dmg_brain", ROOT / "tools" / "release" / "dmg_brain.py")
brain = importlib.util.module_from_spec(spec)
sys.modules["dmg_brain"] = brain
spec.loader.exec_module(brain)

PYPROJECT = ROOT / "pyproject.toml"
LOCK = brain.parse_lock(brain.LOCK.read_text())
WINDOWS_LOCK = brain.parse_lock(brain.WINDOWS_LOCK.read_text())


def test_each_lock_matches_its_share_of_pyproject():
    main, windows = brain.lock_pins(PYPROJECT)
    brain.check_lock(LOCK, main)
    brain.check_lock(WINDOWS_LOCK, windows, brain.WINDOWS_LOCK)
    assert set(main) | set(windows) == set(brain.pinned(PYPROJECT) | brain.pinned(PYPROJECT, build=True))


def test_pywin32_is_in_the_windows_lock_and_not_in_the_dmg_lock():
    # mcp requires pywin32 on win32; the DMG installs brain-lock.txt whole, so it must not hold it.
    assert WINDOWS_LOCK["pywin32"][0] == brain.pinned(PYPROJECT)["pywin32"]
    assert "pywin32" not in LOCK
    assert "pywin32" in brain.platform_pins(PYPROJECT, "windows")
    assert "pywin32" not in brain.platform_pins(PYPROJECT, "linux")
    assert "pywin32" not in brain.platform_pins(PYPROJECT, "macos")


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_linux_and_windows_leave_out_macos_packages_and_the_extras(platform):
    pins = brain.platform_pins(PYPROJECT, platform)
    assert not [n for n in pins if n.startswith("pyobjc")]
    assert "onnxruntime" not in pins and "numpy" not in pins  # BRAIN_EXTRAS stay DMG-only
    assert pins["setuptools"] == brain.pinned(PYPROJECT, build=True)["setuptools"]  # the offline build
    assert pins["mcp"] and pins["pillow"]


def test_macos_keeps_its_packages():
    assert "pyobjc-core" in brain.platform_pins(PYPROJECT, "macos")


@pytest.mark.parametrize("platform", ["linux", "windows", "macos"])
def test_requirements_are_the_lock_entries_with_every_hash(platform):
    text = brain.platform_requirements(ROOT, platform)
    got = brain.parse_lock(text)
    assert set(got) == set(brain.platform_pins(PYPROJECT, platform))
    for name, (version, hashes) in got.items():
        assert (version, hashes) == (LOCK | WINDOWS_LOCK)[name], name


# The environment each packaged brain runs in, for evaluating Requires-Dist markers.
TARGETS = {
    "windows": {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt", "platform_machine": "AMD64"},
    "linux": {"sys_platform": "linux", "platform_system": "Linux", "os_name": "posix", "platform_machine": "x86_64"},
}
HERE = {"win32": "windows", "linux": "linux", "darwin": "macos"}.get(sys.platform)


def target_environment(platform: str) -> dict[str, str]:
    env = default_environment()
    env.update(TARGETS[platform], python_version=brain.PY_MINOR, python_full_version=brain.RUNTIME["python"])
    env.update(implementation_name="cpython", platform_python_implementation="CPython")
    return env


def unpinned_marker_dependencies(pins: dict[str, str], platform: str) -> tuple[list[str], list[str]]:
    """The Requires-Dist entries of the installed pinned packages that apply on `platform`
    (markers evaluated for it, with the extras other pins request) and name a package `pins`
    does not hold; and the pins whose metadata is not installed here at the pinned version."""
    dists, unseen = {}, []
    for name, version in pins.items():
        try:
            dist = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            unseen.append(name)
            continue
        if dist.version != version:
            unseen.append(f"{name} ({dist.version} installed, {version} pinned)")
            continue
        dists[name] = [Requirement(r) for r in dist.requires or []]
    extras: dict[str, set[str]] = {}
    for reqs in dists.values():
        for r in reqs:
            extras.setdefault(canonicalize_name(r.name), set()).update(r.extras)
    env, missing = target_environment(platform), []
    for name, reqs in sorted(dists.items()):
        for r in reqs:
            wanted = {""} | extras.get(name, set())
            if r.marker and not any(r.marker.evaluate(dict(env, extra=e)) for e in wanted):
                continue
            if canonicalize_name(r.name) not in pins:
                missing.append(f"{name} needs {r}")
    return missing, unseen


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_every_platform_dependency_of_a_pinned_package_is_installed_there(platform):
    # The AppImage and MSI install with --no-deps: a dependency behind a marker
    # (mcp's pywin32 on win32) that no lock holds would be silently left out.
    pins = brain.platform_pins(PYPROJECT, platform)
    missing, unseen = unpinned_marker_dependencies(pins, platform)
    assert not missing, f"pin these in pyproject.toml, then run: python3 tools/release/dmg_brain.py lock: {missing}"
    # Every runtime pin's metadata was read, except packages that do not install on this
    # machine (pywin32 off Windows). The build backend is not in a test venv.
    here = set(brain.platform_pins(PYPROJECT, HERE)) - set(brain.pinned(PYPROJECT, build=True)) if HERE else set()
    assert [u for u in unseen if u.split(" ")[0] in here] == [], "the test venv is stale (run: make venv)"


def test_a_windows_lock_without_pywin32_fails_the_check():
    pins = {n: v for n, v in brain.platform_pins(PYPROJECT, "windows").items() if n != "pywin32"}
    missing, _ = unpinned_marker_dependencies(pins, "windows")
    assert [m for m in missing if m.startswith("mcp needs pywin32")], missing
    linux_missing, _ = unpinned_marker_dependencies(brain.platform_pins(PYPROJECT, "linux"), "linux")
    assert not linux_missing


def test_the_lock_tool_checks_each_resolution():
    pins = {"mcp": "2.3.0", "a": "1"}
    assert brain.unpinned_dependencies(pins, {"mcp": ("2.3.0", []), "a": ("1", [])}) == []
    resolved = {"mcp": ("2.3.0", []), "a": ("2", []), "pywin32": ("312", [])}
    assert brain.unpinned_dependencies(pins, resolved) == ["a==2", "pywin32==312"]
    assert set(brain.UV_PLATFORM) == set(brain.SYS_PLATFORM)
    assert "check_closure(root, work)" in Path(brain.__file__).read_text()


def write_project(tmp_path: Path, marker: str) -> Path:
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["setuptools==1.0"]\n'
        f'[project]\nname = "x"\ndependencies = ["a==1", {json.dumps(f"b==2; {marker}")}]\n'
        "[project.optional-dependencies]\nlocal-stt = []\n"
    )
    return tmp_path / "pyproject.toml"


@pytest.mark.parametrize(
    "marker, linux, windows",
    [
        ("sys_platform == 'darwin'", False, False),
        ("sys_platform != 'darwin'", True, True),
        ('sys_platform == "win32"', False, True),
        ("sys_platform != 'win32'", True, False),
    ],
)
def test_plain_platform_markers(tmp_path, marker, linux, windows):
    p = write_project(tmp_path, marker)
    assert ("b" in brain.platform_pins(p, "linux")) is linux
    assert ("b" in brain.platform_pins(p, "windows")) is windows


def test_windows_only_pins_get_their_own_lock_and_linux_only_pins_stop(tmp_path):
    p = write_project(tmp_path, "sys_platform == 'win32'")
    assert brain.windows_only_pins(p) == {"b": "2"}
    main, windows = brain.lock_pins(p)
    assert windows == {"b": "2"} and main == {"a": "1", "setuptools": "1.0"}
    assert brain.windows_only_pins(write_project(tmp_path, "sys_platform != 'win32'")) == {}
    with pytest.raises(SystemExit, match="b install on Linux but not macOS"):
        brain.windows_only_pins(write_project(tmp_path, "sys_platform == 'linux'"))


@pytest.mark.parametrize("marker", ["python_version < '3.12'", "sys_platform == 'linux' and python_version >= '3'"])
def test_any_other_marker_stops_the_build(tmp_path, marker):
    with pytest.raises(SystemExit, match="not a plain sys_platform test"):
        brain.platform_pins(write_project(tmp_path, marker), "linux")


def test_the_appimage_and_msi_install_from_the_lock():
    sh = (ROOT / "native/linux/packaging/build-appimage.sh").read_text(encoding="utf-8")
    ps = (ROOT / "native/windows/packaging/build-msi.ps1").read_text(encoding="utf-8")
    assert 'dmg_brain.py" requirements --platform linux' in sh
    assert 'dmg_brain.py") requirements --platform windows' in ps
    for text in (sh, ps):
        assert "--require-hashes" in text and "--index-url https://pypi.org/simple" in text
        assert "--no-build-isolation --no-index" in text
        assert "pip check" in text
