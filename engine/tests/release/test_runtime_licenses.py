"""Licences of the standalone CPython runtime (tools/release/runtime_licenses.py): the DMG, the AppImage and the
MSI ship the runtime's LICENSE.txt and the licence texts of the libraries it links, which only the same build's
full archive carries; runtime-licenses.json covers the pinned runtimes and the notices hold its tables."""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / "release" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


rl = _load("runtime_licenses")
brain = _load("dmg_brain")

LINUX = "x86_64-unknown-linux-gnu"
FULL = f"cpython-3.12.16+20990101-{LINUX}-pgo+lto-full.tar.zst"
INSTALL = f"cpython-3.12.16+20990101-{LINUX}-install_only.tar.gz"
META = {
    "target_triple": LINUX,
    "python_version": "3.12.16",
    "licenses": ["Python-2.0", "CNRI-Python"],
    "license_path": "licenses/LICENSE.cpython.txt",
    "build_info": {
        "extensions": {
            "_ssl": [
                {
                    "licenses": ["Apache-2.0"],
                    "license_paths": ["licenses/LICENSE.openssl-3.txt"],
                    "license_public_domain": False,
                    "links": [
                        {"name": "crypto", "path_static": "build/lib/libcrypto.a"},
                        {"name": "dl", "system": True},
                    ],
                    "variant": "default",
                }
            ],
            "_sqlite3": [
                {
                    "licenses": [],
                    "license_paths": ["licenses/LICENSE.sqlite.txt"],
                    "license_public_domain": True,
                    "links": [{"name": "sqlite3", "path_dynamic": "install/DLLs/sqlite3.dll"}],
                    "variant": "default",
                }
            ],
            "math": [{"links": [], "variant": "default"}],
        }
    },
}
LICENCES = {
    "LICENSE.cpython.txt": "PSF text\r\n",
    "LICENSE.openssl-3.txt": "Apache text\r\nsecond line\r\n",
    "LICENSE.sqlite.txt": "public domain text\n",
    "LICENSE.zstd.txt": "unused here\n",
}


def full_tar(meta: dict = META, licences: dict[str, str] = LICENCES) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        entries = {"python/PYTHON.json": json.dumps(meta), "python/install/bin/python3": "elf"}
        entries |= {f"python/licenses/{n}": t for n, t in licences.items()}
        for name, text in entries.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def entry_for(archive: bytes) -> dict:
    sha = hashlib.sha256(archive).hexdigest()
    meta, files = rl.read_tar(io.BytesIO(archive))
    return rl.record_entry(sha, {FULL: sha, INSTALL: "a" * 64, "other.tar.gz": "b" * 64}, meta, files)


# ---------------------------------------------------------------- the real files
def test_the_record_covers_the_pinned_runtimes_and_the_notices_hold_its_tables():
    pins = [
        ("dmg_brain.py", rl._dmg_runtime()),
        ("build-appimage.sh", rl._appimage_runtime(rl.APPIMAGE.read_text(encoding="utf-8"))),
    ]
    assert pins[0][1]["asset"] == brain.RUNTIME["asset"] and pins[1][1] is not None
    assert rl.check(rl.load(), rl.NOTICES.read_text(encoding="utf-8"), pins) == []


def test_every_target_names_its_licence_files_and_cpython():
    data = rl.load()
    assert list(data) == list(rl.ARTIFACTS)
    for target, e in data.items():
        assert e["full"]["asset"].startswith(f"cpython-{e['python']}+{e['release']}-{target}-")
        assert e["cpython"]["licenses"] and e["cpython"]["license_files"] == ["LICENSE.cpython.txt"]
        named = {f for m in [e["cpython"], *e["modules"]] for f in m["license_files"]}
        assert named <= set(e["license_files"]), target
        modules = {m["module"] for m in e["modules"]}
        assert {"_ssl", "_hashlib", "_sqlite3", "_ctypes", "_lzma", "_bz2"} <= modules, target


def test_a_bumped_pin_without_a_new_record_fails():
    data = rl.load()
    notices = rl.NOTICES.read_text(encoding="utf-8")
    pin = {"asset": "cpython-3.13.99+20991231-aarch64-apple-darwin-install_only_stripped.tar.gz", "sha256": "c" * 64}
    problems = rl.check(data, notices, [("dmg_brain.py", pin | {"target": "aarch64-apple-darwin"})])
    assert len(problems) == 1 and "record the full archive of the pinned runtime" in problems[0]
    assert rl.check(data, notices, [("build-appimage.sh", None)]) == ["build-appimage.sh: no runtime pin found"]


def test_notices_that_drift_from_the_record_fail():
    data = rl.load()
    notices = rl.NOTICES.read_text(encoding="utf-8")
    assert rl.check(data, notices.replace("| _ssl | Apache-2.0 |", "| _ssl | MIT |", 1), []) == [
        "THIRD_PARTY_NOTICES.md: the runtime-licenses section differs from runtime_licenses.py table"
    ]
    assert rl.check(data, "# Notices\n", []) == ["THIRD_PARTY_NOTICES.md: no generated runtime-licenses section"]


# ---------------------------------------------------------------- the builds
def test_each_build_ships_the_runtime_licences_before_its_build_path_check():
    sh = (ROOT / "native/linux/packaging/build-appimage.sh").read_text(encoding="utf-8")
    ps = (ROOT / "native/windows/packaging/build-msi.ps1").read_text(encoding="utf-8")
    assert 'runtime_licenses.py" bundle --target x86_64-unknown-linux-gnu' in sh
    assert '--runtime-sha256 "${PYTHON##*|}"' in sh and '"$DOC/THIRD_PARTY_LICENSES-python-runtime.txt"' in sh
    assert sh.index("runtime_licenses.py") < sh.index("5/6 no build machine paths")
    assert 'runtime_licenses.py") bundle --target x86_64-pc-windows-msvc' in ps
    assert "--runtime-sha256 $PythonSha256" in ps
    assert '(Join-Path $Stage "THIRD_PARTY_LICENSES-python-runtime.txt")' in ps  # the MSI takes all of $Stage
    assert ps.index("runtime_licenses.py") < ps.index("build-machine paths left in the package")


def test_the_dmg_writes_the_runtime_licences_outside_the_pruned_runtime():
    src = inspect.getsource(brain.stage)
    assert '"runtime_licenses.py"' in src and "RUNTIME_TARGET" in src and 'RUNTIME["sha256"]' in src
    assert "str(brain / RUNTIME_LICENSES)" in src  # in BRAIN_DIR, not in python/
    assert src.index("runtime_licenses.py") < src.index("prune(brain")
    assert brain.RUNTIME["asset"].split("-install_only")[0].endswith(brain.RUNTIME_TARGET)


def test_the_dmg_prune_keeps_the_runtime_licences(tmp_path):
    b = tmp_path / "brain"
    py = b / "python"
    stdlib = py / "lib" / f"python{brain.PY_MINOR}"
    keep = [
        stdlib / "LICENSE.txt",
        b / brain.RUNTIME_LICENSES,
        py / "bin" / "python3",
        py / "licenses" / "LICENSE.openssl-3.txt",  # should an archive ever carry them: kept
    ]
    gone = [
        py / "share" / "man" / "man1" / "python3.1",
        py / "include" / f"python{brain.PY_MINOR}" / "Python.h",
        py / "lib" / "libtcl9.0.dylib",
        stdlib / "lib-dynload" / f"_tkinter.cpython-{brain.PY_MINOR.replace('.', '')}-darwin.so",
    ]
    for f in keep + gone:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    (stdlib / "site-packages").mkdir()
    brain.prune(py)
    assert [f for f in keep if not f.exists()] == []
    assert [f for f in gone if f.exists()] == []


# ---------------------------------------------------------------- record and render
def test_record_reads_the_licence_data_of_pythonjson():
    e = entry_for(full_tar())
    assert e["release"] == "20990101" and e["python"] == "3.12.16"
    assert e["install_only"] == {INSTALL: "a" * 64}
    assert e["license_files"] == sorted(LICENCES)
    assert e["cpython"] == {"licenses": ["Python-2.0", "CNRI-Python"], "license_files": ["LICENSE.cpython.txt"]}
    assert e["modules"] == [
        {
            "module": "_sqlite3",
            "licenses": [],
            "public_domain": True,
            "license_files": ["LICENSE.sqlite.txt"],
            "links": ["sqlite3.dll"],
        },
        {
            "module": "_ssl",
            "licenses": ["Apache-2.0"],
            "public_domain": False,
            "license_files": ["LICENSE.openssl-3.txt"],
            "links": ["crypto", "dl (system)"],
        },
    ]  # math names no licence: left out


def test_record_refuses_what_it_cannot_tie_to_the_release():
    archive = full_tar()
    meta, files = rl.read_tar(io.BytesIO(archive))
    with pytest.raises(SystemExit, match="not in SHA256SUMS"):
        rl.record_entry("d" * 64, {FULL: "e" * 64}, meta, files)
    sha = hashlib.sha256(archive).hexdigest()
    with pytest.raises(SystemExit, match="no install_only archive"):
        rl.record_entry(sha, {FULL: sha}, meta, files)
    with pytest.raises(SystemExit, match="LICENSE.sqlite.txt"):
        rl.record_entry(
            sha, {FULL: sha, INSTALL: "a" * 64}, meta, {k: v for k, v in files.items() if "sqlite" not in k}
        )


def test_an_archive_without_licences_is_not_a_full_archive():
    with pytest.raises(SystemExit, match="no python/licenses/"):
        rl.read_tar(io.BytesIO(full_tar(licences={})))


def test_render_carries_the_index_cpythons_licence_and_every_text(tmp_path):
    archive = full_tar()
    e = entry_for(archive)
    _, files = rl.read_tar(io.BytesIO(archive))
    text = rl.render(LINUX, e, INSTALL, "Runtime LICENSE.txt\n", files)
    assert INSTALL in text and FULL in text
    assert "  _ssl: Apache-2.0 (LICENSE.openssl-3.txt); links crypto, dl (system)" in text
    assert "  _sqlite3: public domain (LICENSE.sqlite.txt); links sqlite3.dll" in text
    assert "CPython 3.12.16: LICENSE.txt of this runtime" in text and "Runtime LICENSE.txt" in text
    assert "Apache text\nsecond line" in text and "\r" not in text
    assert "unused here" in text  # every file of licenses/, not only the ones PYTHON.json names
    assert str(tmp_path) not in text and str(ROOT) not in text


def test_cpythons_own_licence_is_found_on_every_layout(tmp_path):
    posix = tmp_path / "posix"
    (posix / "lib" / "python3.13").mkdir(parents=True)
    (posix / "lib" / "python3.13" / "LICENSE.txt").write_text("posix\n")
    windows = tmp_path / "windows"
    windows.mkdir()
    (windows / "LICENSE.txt").write_bytes(b"windows\r\n")
    assert rl.runtime_licence(posix) == "posix\n"
    assert rl.runtime_licence(windows) == "windows\n"
    with pytest.raises(SystemExit, match="no LICENSE.txt"):
        rl.runtime_licence(tmp_path / "empty")


# ---------------------------------------------------------------- bundle
@pytest.fixture
def offline(tmp_path, monkeypatch):
    """A cached full archive (plain tar: read_full is pointed at read_tar), its record and a runtime."""
    archive = full_tar()
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / FULL).write_bytes(archive)
    runtime = tmp_path / "python"
    (runtime / "lib" / "python3.12").mkdir(parents=True)
    (runtime / "lib" / "python3.12" / "LICENSE.txt").write_text("PSF LICENSE of the runtime\n")

    def read_plain(path: Path):
        with open(path, "rb") as f:
            return rl.read_tar(f)

    monkeypatch.setattr(rl, "read_full", read_plain)
    return {LINUX: entry_for(archive)}, cache, runtime


def test_bundle_writes_the_runtime_licences(offline, tmp_path):
    data, cache, runtime = offline
    out = tmp_path / "doc" / rl.OUT_NAME
    assert rl.bundle(LINUX, runtime, "A" * 64, cache, out, data) == 0
    text = out.read_text(encoding="utf-8")
    assert "PSF LICENSE of the runtime" in text and "public domain text" in text and INSTALL in text


def test_bundle_refuses_a_runtime_it_has_no_record_of(offline, tmp_path):
    data, cache, runtime = offline
    with pytest.raises(SystemExit, match="is not one runtime-licenses.json covers"):
        rl.bundle(LINUX, runtime, "f" * 64, cache, tmp_path / "out.txt", data)
    with pytest.raises(SystemExit, match="is not in runtime-licenses.json"):
        rl.bundle("x86_64-pc-windows-msvc", runtime, "a" * 64, cache, tmp_path / "out.txt", data)
    assert not (tmp_path / "out.txt").exists()


def test_bundle_refuses_an_archive_that_differs_from_its_record(offline, tmp_path):
    data, cache, runtime = offline
    data[LINUX]["modules"][1]["licenses"] = ["MIT"]
    with pytest.raises(SystemExit, match="does not match its record"):
        rl.bundle(LINUX, runtime, "a" * 64, cache, tmp_path / "out.txt", data)


def test_a_cached_archive_with_the_wrong_checksum_is_deleted(offline):
    data, cache, _ = offline
    (cache / FULL).write_bytes(b"tampered")
    with pytest.raises(SystemExit, match="expected"):
        rl.fetch(data[LINUX], cache)
    assert not (cache / FULL).exists()


# ---------------------------------------------------------------- modules a build removes
def test_the_appimage_deletes_dbm_before_writing_the_runtime_licences():
    # _dbm is the only module of the Linux runtime that links Berkeley DB (Sleepycat, clause 3: an offer of the DB's
    # complete source with every redistribution). The build deletes it; the record and the notices follow.
    sh = (ROOT / "native/linux/packaging/build-appimage.sh").read_text(encoding="utf-8")
    prune = 'rm -f "$APPDIR"/python/lib/python3*/lib-dynload/_dbm*.so'
    assert prune in sh
    assert sh.index('-C "$APPDIR"   # extracts python/') < sh.index(prune) < sh.index('runtime_licenses.py" bundle')
    linux = rl.load()[LINUX]
    assert linux["removed"] == {"_dbm": "lib/python3*/lib-dynload/_dbm*.so"}
    assert "_dbm" in {m["module"] for m in linux["modules"]}  # the record stays what PYTHON.json says
    assert "_dbm" not in {m["module"] for m in rl.shipped(linux)}


def test_the_notices_no_longer_say_the_appimage_ships_berkeley_db():
    notices = rl.NOTICES.read_text(encoding="utf-8")
    appimage = notices.split("**Python runtime in the Linux AppImage")[1].split("**Python runtime in the Windows")[0]
    assert "| _dbm |" not in appimage and "Not shipped: the Linux AppImage build deletes `_dbm`" in appimage
    assert "| _dbm |" not in notices
    assert "accompanied by information on how to obtain complete source code" not in notices
    assert "**Berkeley DB (Sleepycat) is not shipped.**" in notices


def test_bundle_refuses_a_runtime_that_still_holds_a_removed_module(offline, tmp_path):
    data, cache, runtime = offline
    data[LINUX]["removed"] = {"_ssl": "lib/python3*/lib-dynload/_ssl*.so"}
    so = runtime / "lib" / "python3.12" / "lib-dynload" / "_ssl.cpython-312-x86_64-linux-gnu.so"
    so.parent.mkdir(parents=True)
    so.write_text("elf")
    out = tmp_path / "out.txt"
    with pytest.raises(SystemExit, match="still holds lib/python3.12/lib-dynload/_ssl"):
        rl.bundle(LINUX, runtime, "a" * 64, cache, out, data)
    assert not out.exists()
    so.unlink()
    assert rl.bundle(LINUX, runtime, "a" * 64, cache, out, data) == 0
    text = out.read_text(encoding="utf-8")
    index = text.split("=" * 100)[0]
    assert "  _ssl: Apache-2.0" not in index.split("Removed from this runtime")[0]
    assert "  _ssl: Apache-2.0 (LICENSE.openssl-3.txt): lib/python3*/lib-dynload/_ssl*.so" in index


def test_a_removal_the_record_cannot_tie_to_a_module_fails_the_check():
    data = rl.load()
    data[LINUX] = data[LINUX] | {"removed": {"_nope": "lib/x.so", "_dbm": "../etc/passwd"}}
    problems = rl.check(data, rl.NOTICES.read_text(encoding="utf-8"), [])
    assert any("removes _nope, which its PYTHON.json does not list" in p for p in problems)
    assert any("removes _dbm by '../etc/passwd', not a runtime glob" in p for p in problems)


def test_record_keeps_the_removed_modules(tmp_path, monkeypatch):
    archive = full_tar()
    path = tmp_path / FULL
    path.write_bytes(archive)
    sha = hashlib.sha256(archive).hexdigest()
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{sha}  {FULL}\n{'a' * 64}  {INSTALL}\n")
    data = tmp_path / "runtime-licenses.json"
    data.write_text(json.dumps({LINUX: {"removed": {"_ssl": "lib/x.so"}}}))

    def read_plain(p: Path):
        with open(p, "rb") as f:
            return rl.read_tar(f)

    monkeypatch.setattr(rl, "read_full", read_plain)
    rl.record(path, sums, data)
    assert rl.load(data)[LINUX]["removed"] == {"_ssl": "lib/x.so"}
