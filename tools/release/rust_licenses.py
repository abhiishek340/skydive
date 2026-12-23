#!/usr/bin/env python3
"""Rust crate licences: the table in THIRD_PARTY_NOTICES.md and the licence texts the AppImage and MSI ship.

    python3 tools/release/rust_licenses.py check [--strict]
        The notices' Rust table lists every crates.io package in native/Cargo.lock, once, with the
        licence its own Cargo.toml declares, and nothing else. Cargo.lock holds every feature (the
        Linux `pipewire` tree included) and every target, so no feature or OS can drift out of the
        table. Licences are compared where the crate's source is in the cargo registry; --strict
        fails when one is not there (run it after a cargo build or fetch).
    python3 tools/release/rust_licenses.py list   --package P --target T [--features F]
    python3 tools/release/rust_licenses.py bundle --package P --target T [--features F] --out FILE
        The crates compiled into P for T (`cargo metadata --locked`): normal dependencies, proc
        macros included; build-script and dev dependencies left out, as they never reach the
        binary. `bundle` writes each crate's own licence, copyright and notice files to FILE; a
        crate that ships none fails the build, except an MIT crate, which gets the MIT text with
        the authors its Cargo.toml names.

Stdlib only (tomllib: Python 3.11 or later). Exit code 0 when the check passes, 1 with one line per
problem otherwise. Nothing it writes names this machine: no paths, only crate names and file names.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTICES = ROOT / "THIRD_PARTY_NOTICES.md"
LOCK = ROOT / "native" / "Cargo.lock"
MANIFEST = ROOT / "native" / "Cargo.toml"

HEADING = re.compile(r"^\*\*Rust \(native/Cargo\.lock\), (\d+) crates\*\*$")
ROW = re.compile(r"^\| ([A-Za-z0-9_-]+) \| ([0-9][^ |]*) \| (.+?) \|$")
# Top-level files a crate ships its licence, copyright or notice in.
LICENCE_FILE = re.compile(r"^(licen[cs]e|copying|copyright|notice|unlicense|authors)([-._].*)?$", re.IGNORECASE)
IJG_STATEMENT = "This software is based in part on the work of the Independent JPEG Group."

# The MIT License as published by the Open Source Initiative (SPDX: MIT), for an MIT crate
# whose package carries no licence file.
MIT_TEXT = """\
Permission is hereby granted, free of charge, to any person obtaining a copy of this software and
associated documentation files (the "Software"), to deal in the Software without restriction,
including without limitation the rights to use, copy, modify, merge, publish, distribute,
sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or
substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT
NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""


# ---------------------------------------------------------------- check
def lock_crates(lock_text: str) -> tuple[set[tuple[str, str]], list[str]]:
    """Every (name, version) from crates.io in a Cargo.lock; any other non-path source is a problem."""
    crates, problems = set(), []
    for pkg in tomllib.loads(lock_text).get("package", []):
        source = pkg.get("source")
        if source is None:
            continue  # a workspace member: SkyDive's own code, under LICENSE
        if not source.startswith("registry+https://github.com/rust-lang/crates.io-index"):
            problems.append(f"Cargo.lock: {pkg['name']} {pkg['version']} is not from crates.io ({source})")
        crates.add((pkg["name"], pkg["version"]))
    return crates, problems


def notices_table(text: str) -> tuple[int | None, list[tuple[str, str, str]]]:
    """The count in the Rust table's heading and its rows (name, version, licence)."""
    count, rows, inside = None, [], False
    for line in text.splitlines():
        m = HEADING.match(line.strip())
        if m:
            count, inside = int(m.group(1)), True
            continue
        if not inside:
            continue
        if line.startswith("## ") or (rows and not line.strip()):
            break
        r = ROW.match(line.strip())
        if r and r.group(1) != "Crate":
            rows.append((r.group(1), r.group(2), r.group(3)))
    return count, rows


def cargo_home() -> Path:
    return Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo")


def registry_licence(name: str, version: str, home: Path) -> str | None:
    """The `license` its Cargo.toml in the local registry declares; None when the source is not there."""
    for manifest in sorted((home / "registry" / "src").glob(f"*/{name}-{version}/Cargo.toml")):
        package = tomllib.loads(manifest.read_text(encoding="utf-8")).get("package", {})
        licence = package.get("license")
        if licence is None:
            return f"(no licence expression; licence file {package.get('license-file', 'missing')})"
        return licence
    return None


def check(notices: str, lock: str, home: Path | None, strict: bool = False) -> list[str]:
    crates, problems = lock_crates(lock)
    count, rows = notices_table(notices)
    if count is None:
        return [*problems, "THIRD_PARTY_NOTICES.md: no '**Rust (native/Cargo.lock), N crates**' table"]
    listed: dict[tuple[str, str], str] = {}
    for name, version, licence in rows:
        if (name, version) in listed:
            problems.append(f"THIRD_PARTY_NOTICES.md: {name} {version} is listed twice")
        listed[(name, version)] = licence
    for name, version in sorted(crates - listed.keys()):
        problems.append(f"THIRD_PARTY_NOTICES.md: {name} {version} is in native/Cargo.lock but not in the table")
    for name, version in sorted(listed.keys() - crates):
        problems.append(f"THIRD_PARTY_NOTICES.md: {name} {version} is in the table but not in native/Cargo.lock")
    if count != len(rows):
        problems.append(f"THIRD_PARTY_NOTICES.md: the heading says {count} crates, the table has {len(rows)}")
    if home is not None:
        for (name, version), licence in sorted(listed.items()):
            if (name, version) not in crates:
                continue
            declared = registry_licence(name, version, home)
            if declared is None:
                if strict:
                    problems.append(f"{name} {version}: source not in the cargo registry (run cargo fetch --locked)")
            elif declared != licence:
                problems.append(
                    f"THIRD_PARTY_NOTICES.md: {name} {version} says {licence!r}, its Cargo.toml {declared!r}"
                )
    return problems


# ---------------------------------------------------------------- the crates in a binary
def metadata(target: str, features: list[str]) -> dict:
    cmd = ["cargo", "metadata", "--locked", "--format-version", "1", "--manifest-path", str(MANIFEST)]
    cmd += ["--filter-platform", target]
    if features:
        cmd += ["--features", ",".join(features)]
    return json.loads(subprocess.run(cmd, check=True, capture_output=True, text=True).stdout)


def shipped(meta: dict, package: str) -> list[dict]:
    """The third-party packages compiled into `package`: its normal dependencies, transitively."""
    by_id = {p["id"]: p for p in meta["packages"]}
    nodes = {n["id"]: n for n in meta["resolve"]["nodes"]}
    members = set(meta["workspace_members"])
    roots = [i for i in members if by_id[i]["name"] == package]
    if len(roots) != 1:
        raise SystemExit(f"no workspace package named {package}")
    seen, todo = set(), list(roots)
    while todo:
        node = nodes[todo.pop()]
        for dep in node["deps"]:
            if any(k["kind"] is None for k in dep["dep_kinds"]) and dep["pkg"] not in seen:
                seen.add(dep["pkg"])
                todo.append(dep["pkg"])
    crates = [by_id[i] for i in seen if i not in members]
    return sorted(crates, key=lambda p: (p["name"], p["version"]))


def licence_files(pkg: dict) -> list[Path]:
    root = Path(pkg["manifest_path"]).parent
    files = sorted(f for f in root.iterdir() if f.is_file() and LICENCE_FILE.match(f.name))
    if pkg.get("license_file"):
        extra = (root / pkg["license_file"]).resolve()
        if extra.is_file() and extra not in [f.resolve() for f in files]:
            files.append(extra)
    return files


def render(crates: list[dict], package: str, target: str, features: list[str]) -> str:
    what = f"{package} for {target}" + (f", features {', '.join(features)}" if features else "")
    out = [
        f"Licences of the Rust crates compiled into {what}",
        "",
        "Generated by tools/release/rust_licenses.py from native/Cargo.lock: every crate's own licence,",
        "copyright and notice files, as published on crates.io. SkyDive itself is under the MIT License",
        "(LICENSE); THIRD_PARTY_NOTICES.md lists every dependency of every SkyDive build.",
        "",
    ]
    if any("IJG" in (p.get("license") or "") for p in crates):
        out += [IJG_STATEMENT, ""]
    out += [f"{len(crates)} crates:", ""]
    out += [f"  {p['name']} {p['version']}: {p.get('license') or 'see its licence file'}" for p in crates]
    problems = []
    for p in crates:
        out += ["", "=" * 100, f"{p['name']} {p['version']}  ({p.get('license') or 'see its licence file'})", "=" * 100]
        files = licence_files(p)
        if not files:
            if p.get("license") != "MIT":
                problems.append(f"{p['name']} {p['version']}: no licence file in the package")
                continue
            authors = ", ".join(a.split(" <", 1)[0] for a in p.get("authors", [])) or "its authors"
            out += [
                "",
                "The package ships no licence file. Its Cargo.toml declares the MIT License and names as",
                f"authors: {authors}.",
                "",
                "MIT License",
                "",
                f"Copyright (c) the {p['name']} authors ({authors})",
                "",
                MIT_TEXT.rstrip(),
            ]
        for f in files:
            out += ["", f"--- {f.name} ---", "", f.read_text(encoding="utf-8", errors="replace").rstrip()]
    if problems:
        raise SystemExit("\n".join(problems))
    return "\n".join(out) + "\n"


def features_for(package: str, features: list[str]) -> list[str]:
    return [f if "/" in f else f"{package}/{f}" for f in features]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--strict", action="store_true", help="fail when a crate's source is not in the registry")
    for name in ("list", "bundle"):
        s = sub.add_parser(name)
        s.add_argument("--package", required=True)
        s.add_argument("--target", required=True)
        s.add_argument("--features", action="append", default=[], help="a feature of PACKAGE (repeatable)")
        if name == "bundle":
            s.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)

    if args.cmd == "check":
        problems = check(
            NOTICES.read_text(encoding="utf-8"), LOCK.read_text(encoding="utf-8"), cargo_home(), args.strict
        )
        for p in problems:
            print(p)
        if not problems:
            print("THIRD_PARTY_NOTICES.md lists every crate in native/Cargo.lock with its declared licence")
        return 1 if problems else 0

    features = features_for(args.package, [f for fs in args.features for f in fs.split(",") if f])
    crates = shipped(metadata(args.target, features), args.package)
    if args.cmd == "list":
        for p in crates:
            print(f"{p['name']} {p['version']}  {p.get('license')}")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(crates, args.package, args.target, features), encoding="utf-8")
    print(f"{len(crates)} crate licences written to {args.out.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
