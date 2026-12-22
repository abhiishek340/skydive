"""The brain's hash lock (tools/release/brain-lock.txt) for every package: the DMG installs all of
it; the AppImage and MSI install the part that applies to their OS (dmg_brain.py requirements),
always with --require-hashes from PyPI and the brain itself offline."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("dmg_brain", ROOT / "tools" / "release" / "dmg_brain.py")
brain = importlib.util.module_from_spec(spec)
sys.modules["dmg_brain"] = brain
spec.loader.exec_module(brain)

PYPROJECT = ROOT / "pyproject.toml"
LOCK = brain.parse_lock(brain.LOCK.read_text())


def test_the_lock_matches_pyproject():
    brain.check_lock(LOCK, brain.pinned(PYPROJECT) | brain.pinned(PYPROJECT, build=True))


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
        assert (version, hashes) == LOCK[name], name


def write_project(tmp_path: Path, marker: str) -> Path:
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["setuptools==1.0"]\n'
        f'[project]\nname = "x"\ndependencies = ["a==1", {json.dumps(f"b==2; {marker}")}]\n'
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
