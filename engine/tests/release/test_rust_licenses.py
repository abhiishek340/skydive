"""Rust crate licences (tools/release/rust_licenses.py): THIRD_PARTY_NOTICES.md lists every crate in
native/Cargo.lock, every feature (the AppImage's `pipewire` tree) and target included, and the AppImage and
MSI ship the licence files of every crate compiled into their client."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("rust_licenses", ROOT / "tools" / "release" / "rust_licenses.py")
rl = importlib.util.module_from_spec(spec)
sys.modules["rust_licenses"] = rl
spec.loader.exec_module(rl)

CRATES_IO = "registry+https://github.com/rust-lang/crates.io-index"


def lock(*crates: tuple[str, str], source: str = CRATES_IO) -> str:
    out = 'version = 4\n\n[[package]]\nname = "ours"\nversion = "0.1.0"\n'
    for name, version in crates:
        out += f'\n[[package]]\nname = "{name}"\nversion = "{version}"\nsource = "{source}"\n'
    return out


def notices(*rows: tuple[str, str, str], count: int | None = None) -> str:
    body = "".join(f"| {n} | {v} | {lic} |\n" for n, v, lic in rows)
    n = len(rows) if count is None else count
    return f"# Notices\n\n**Rust (native/Cargo.lock), {n} crates**\n\n| Crate | Version | Licence |\n|---|---|---|\n{body}\n## Next\n"


def registry(home: Path, name: str, version: str, licence: str) -> None:
    d = home / "registry" / "src" / "index.crates.io-x" / f"{name}-{version}"
    d.mkdir(parents=True)
    (d / "Cargo.toml").write_text(f'[package]\nname = "{name}"\nversion = "{version}"\nlicense = "{licence}"\n')


# ---------------------------------------------------------------- the real files
def test_the_notices_list_every_crate_in_the_lockfile():
    """The drift check: no crate of any feature or target is missing, none is extra, every licence matches
    the crate's Cargo.toml wherever its source is in the local cargo registry."""
    home = rl.cargo_home()
    problems = rl.check(rl.NOTICES.read_text(encoding="utf-8"), rl.LOCK.read_text(encoding="utf-8"), home)
    assert problems == []


def test_the_pipewire_tree_is_in_the_notices():
    _, rows = rl.notices_table(rl.NOTICES.read_text(encoding="utf-8"))
    names = {n for n, _, _ in rows}
    for crate in ("pipewire", "pipewire-sys", "libspa", "libspa-sys", "cookie-factory", "nom", "bindgen", "clang-sys"):
        assert crate in names


def test_the_appimage_and_msi_ship_the_crate_licences():
    sh = (ROOT / "native/linux/packaging/build-appimage.sh").read_text(encoding="utf-8")
    ps = (ROOT / "native/windows/packaging/build-msi.ps1").read_text(encoding="utf-8")
    assert 'rust_licenses.py" bundle --package skydive-linux' in sh and "$FEATURES --out" in sh
    assert '"$ROOT/THIRD_PARTY_NOTICES.md"' in sh and "usr/share/doc/skydive" in sh
    assert 'rust_licenses.py") bundle --package skydive-windows' in ps
    assert '(Join-Path $Root "THIRD_PARTY_NOTICES.md")' in ps
    # Before the build-path checks, so the generated file is checked too.
    assert sh.index("rust_licenses.py") < sh.index("5/6 no build machine paths")
    assert ps.index("rust_licenses.py") < ps.index("build-machine paths left in the package")


def test_cargo_deny_checks_every_feature():
    deny = (ROOT / "native/deny.toml").read_text(encoding="utf-8")
    assert "all-features = true" in deny


# ---------------------------------------------------------------- check
def test_a_matching_table_passes(tmp_path):
    registry(tmp_path, "a", "1.0.0", "MIT")
    assert rl.check(notices(("a", "1.0.0", "MIT")), lock(("a", "1.0.0")), tmp_path, strict=True) == []


def test_a_crate_missing_from_the_table_fails():
    problems = rl.check(notices(("a", "1.0.0", "MIT")), lock(("a", "1.0.0"), ("pipewire", "0.10.1")), None)
    assert problems == ["THIRD_PARTY_NOTICES.md: pipewire 0.10.1 is in native/Cargo.lock but not in the table"]


def test_an_old_version_left_in_the_table_fails():
    problems = rl.check(notices(("a", "0.9.2", "MIT")), lock(("a", "1.0.0")), None)
    assert "THIRD_PARTY_NOTICES.md: a 0.9.2 is in the table but not in native/Cargo.lock" in problems
    assert "THIRD_PARTY_NOTICES.md: a 1.0.0 is in native/Cargo.lock but not in the table" in problems


def test_a_wrong_count_or_a_duplicate_fails():
    assert rl.check(notices(("a", "1.0.0", "MIT"), count=2), lock(("a", "1.0.0")), None) == [
        "THIRD_PARTY_NOTICES.md: the heading says 2 crates, the table has 1"
    ]
    dup = rl.check(notices(("a", "1.0.0", "MIT"), ("a", "1.0.0", "MIT"), count=2), lock(("a", "1.0.0")), None)
    assert "THIRD_PARTY_NOTICES.md: a 1.0.0 is listed twice" in dup


def test_a_licence_that_differs_from_cargo_toml_fails(tmp_path):
    registry(tmp_path, "a", "1.0.0", "BSD-3-Clause")
    assert rl.check(notices(("a", "1.0.0", "MIT")), lock(("a", "1.0.0")), tmp_path) == [
        "THIRD_PARTY_NOTICES.md: a 1.0.0 says 'MIT', its Cargo.toml 'BSD-3-Clause'"
    ]


def test_strict_needs_every_source(tmp_path):
    assert rl.check(notices(("a", "1.0.0", "MIT")), lock(("a", "1.0.0")), tmp_path) == []
    assert rl.check(notices(("a", "1.0.0", "MIT")), lock(("a", "1.0.0")), tmp_path, strict=True) == [
        "a 1.0.0: source not in the cargo registry (run cargo fetch --locked)"
    ]


def test_a_git_dependency_fails():
    problems = rl.check(notices(("a", "1.0.0", "MIT")), lock(("a", "1.0.0"), source="git+https://x/a"), None)
    assert problems == ["Cargo.lock: a 1.0.0 is not from crates.io (git+https://x/a)"]


def test_no_table_fails():
    assert rl.check("# Notices\n", lock(), None) == [
        "THIRD_PARTY_NOTICES.md: no '**Rust (native/Cargo.lock), N crates**' table"
    ]


# ---------------------------------------------------------------- bundle
def crate(tmp_path: Path, name: str, licence: str | None, files: dict[str, str]) -> dict:
    d = tmp_path / "src" / f"{name}-1.0.0"
    d.mkdir(parents=True)
    (d / "Cargo.toml").write_text("")
    (d / "README.md").write_text("not a licence")
    for fname, text in files.items():
        (d / fname).write_text(text)
    return {
        "id": f"{CRATES_IO}#{name}@1.0.0",
        "name": name,
        "version": "1.0.0",
        "license": licence,
        "license_file": None,
        "authors": [f"{name.title()} Author <a@example.com>"],
        "manifest_path": str(d / "Cargo.toml"),
    }


def meta(packages: list[dict], edges: dict[str, list[tuple[str, str | None]]]) -> dict:
    ours = {"id": "path+file:///x#app@0.1.0", "name": "app", "version": "0.1.0"}
    core = {"id": "path+file:///x#core@0.1.0", "name": "core", "version": "0.1.0"}
    by_name = {p["name"]: p["id"] for p in [ours, core, *packages]}
    nodes = []
    for p in [ours, core, *packages]:
        deps = [
            {"name": d, "pkg": by_name[d], "dep_kinds": [{"kind": kind, "target": None}]}
            for d, kind in edges.get(p["name"], [])
        ]
        nodes.append({"id": p["id"], "deps": deps})
    return {
        "packages": [ours, core, *packages],
        "workspace_members": [ours["id"], core["id"]],
        "resolve": {"nodes": nodes},
    }


def test_only_normal_dependencies_ship(tmp_path):
    pkgs = [
        crate(tmp_path, "runtime", "MIT", {"LICENSE": "MIT text"}),
        crate(tmp_path, "deep", "Apache-2.0", {"LICENSE-APACHE": "Apache text", "NOTICE": "notice text"}),
        crate(tmp_path, "builder", "BSD-3-Clause", {"LICENSE": "BSD text"}),
        crate(tmp_path, "tester", "MIT", {"LICENSE": "MIT text"}),
    ]
    m = meta(
        pkgs,
        {
            "app": [("core", None), ("builder", "build"), ("tester", "dev")],
            "core": [("runtime", None)],
            "runtime": [("deep", None)],
        },
    )
    shipped = rl.shipped(m, "app")
    assert [p["name"] for p in shipped] == ["deep", "runtime"]  # no workspace member, no build or dev dep
    text = rl.render(shipped, "app", "x86_64-unknown-linux-gnu", [])
    assert "--- NOTICE ---\n\nnotice text" in text and "--- LICENSE-APACHE ---\n\nApache text" in text
    assert "not a licence" not in text and "BSD text" not in text
    assert str(tmp_path) not in text  # no paths of this machine
    assert rl.IJG_STATEMENT not in text


def test_an_mit_crate_without_a_licence_file_gets_the_mit_text(tmp_path):
    text = rl.render([crate(tmp_path, "bare", "MIT", {})], "app", "t", [])
    assert "The package ships no licence file" in text and "Bare Author" in text
    assert "Permission is hereby granted, free of charge" in text
    assert "a@example.com" not in text


def test_any_other_crate_without_a_licence_file_stops_the_build(tmp_path):
    with pytest.raises(SystemExit, match="bare 1.0.0: no licence file in the package"):
        rl.render([crate(tmp_path, "bare", "Apache-2.0", {})], "app", "t", [])


def test_an_ijg_crate_brings_the_required_statement(tmp_path):
    text = rl.render([crate(tmp_path, "jpeg", "(MIT OR Apache-2.0) AND IJG", {"LICENSE-MIT": "x"})], "app", "t", [])
    assert rl.IJG_STATEMENT in text


def test_features_are_named_for_the_package():
    assert rl.features_for("skydive-linux", ["pipewire"]) == ["skydive-linux/pipewire"]
    assert rl.features_for("skydive-linux", ["other/x"]) == ["other/x"]
