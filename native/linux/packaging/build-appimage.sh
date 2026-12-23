#!/usr/bin/env bash
# Build SkyDive-x86_64.AppImage: the Linux client plus the brain on a
# standalone CPython, in one file. Builds only; never uploads or publishes.
#
#   native/linux/packaging/build-appimage.sh [--no-pipewire]
#
# Linux x86_64 only. Needs: cargo (pinned toolchain), libpipewire-0.3-dev and
# clang (unless --no-pipewire), curl, sha256sum, tar, file, zstd. Every download is
# pinned and checked against its SHA-256 before use; the brain's Python
# dependencies are wheels from PyPI checked against tools/release/brain-lock.txt.
#
# Output: .scratch/appimage/SkyDive-x86_64.AppImage
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
OUT="$ROOT/.scratch/appimage"
CACHE="$OUT/cache"
APPDIR="$OUT/SkyDive.AppDir"
FEATURES="--features pipewire"
[ "${1:-}" = "--no-pipewire" ] && FEATURES=""

if [ "$(uname -s)-$(uname -m)" != "Linux-x86_64" ]; then
  echo "build-appimage.sh runs on Linux x86_64 only" >&2
  exit 2
fi

# name|url|sha256
PYTHON="cpython-3.12.16+20261124-x86_64-unknown-linux-gnu-install_only.tar.gz|https://github.com/astral-sh/python-build-standalone/releases/download/20261124/cpython-3.12.16%2B20261124-x86_64-unknown-linux-gnu-install_only.tar.gz|6774c7f49ee21c1723f7ac91961a5bf9f3ee3ae6e4d82ff58bd358958b546461"
TOOL="appimagetool-1.9.1-x86_64.AppImage|https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage|ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
RUNTIME="runtime-20251108-x86_64|https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64|2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"

fetch() { # spec -> prints the verified local path
  local name url sum
  IFS='|' read -r name url sum <<<"$1"
  mkdir -p "$CACHE"
  if [ ! -f "$CACHE/$name" ]; then
    curl --fail --location --proto '=https' --silent --show-error -o "$CACHE/$name.part" "$url"
    mv "$CACHE/$name.part" "$CACHE/$name"
  fi
  if ! echo "$sum  $CACHE/$name" | sha256sum --check --status; then
    echo "checksum mismatch for $name; deleting it" >&2
    rm -f "$CACHE/$name"
    exit 1
  fi
  echo "$CACHE/$name"
}

echo "1/6 client (release$( [ -n "$FEATURES" ] && echo ', pipewire'))"
# No build machine paths in the binary (panic locations, debug strings):
# the repo, the cargo home and the home directory are remapped. Whichever
# mapping wins for a path under both, neither real prefix stays.
CARGO_HOME_DIR=${CARGO_HOME:-$HOME/.cargo}
export RUSTFLAGS="--remap-path-prefix=$HOME=/build-home --remap-path-prefix=$CARGO_HOME_DIR=/cargo --remap-path-prefix=$ROOT=/skydive"
# Its own target dir: other RUSTFLAGS would rebuild the normal one.
export CARGO_TARGET_DIR="$OUT/target"
# shellcheck disable=SC2086
cargo build --locked --release --manifest-path "$ROOT/native/Cargo.toml" -p skydive-linux $FEATURES

echo "2/6 AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
install -m 0755 "$CARGO_TARGET_DIR/release/skydive-linux" "$APPDIR/usr/bin/skydive-linux"
install -m 0755 "$ROOT/native/linux/packaging/AppRun" "$APPDIR/AppRun"
install -m 0644 "$ROOT/native/linux/packaging/skydive.desktop" "$APPDIR/skydive.desktop"
install -m 0644 "$ROOT/native/linux/packaging/skydive.svg" "$APPDIR/skydive.svg"

echo "3/6 standalone CPython"
tar -xzf "$(fetch "$PYTHON")" -C "$APPDIR"   # extracts python/
# Not shipped: _dbm, the only module that links Berkeley DB (Sleepycat licence, whose clause 3
# asks every redistribution to offer the DB's complete source). Neither the brain nor any locked
# dependency imports dbm or shelve; `import dbm` still works (dbm.dumb). runtime-licenses.json
# records the removal, and runtime_licenses.py bundle below stops if the file is still there.
rm -f "$APPDIR"/python/lib/python3*/lib-dynload/_dbm*.so
# Licences next to the client: SkyDive's, the notices, and the licence files of
# every crate compiled into it (THIRD_PARTY_NOTICES.md: obligations).
DOC="$APPDIR/usr/share/doc/skydive"
mkdir -p "$DOC"
install -m 0644 "$ROOT/LICENSE" "$ROOT/THIRD_PARTY_NOTICES.md" "$DOC/"
# shellcheck disable=SC2086
"$APPDIR/python/bin/python3" -I -B "$ROOT/tools/release/rust_licenses.py" bundle --package skydive-linux \
  --target x86_64-unknown-linux-gnu $FEATURES --out "$DOC/THIRD_PARTY_LICENSES-rust.txt"
# The runtime's licences: its own LICENSE.txt, and those of the libraries CPython links
# (OpenSSL, SQLite, ...), which only the same build's full archive carries (pinned in
# tools/release/runtime-licenses.json, fetched into the cache and checked).
"$APPDIR/python/bin/python3" -I -B "$ROOT/tools/release/runtime_licenses.py" bundle --target x86_64-unknown-linux-gnu \
  --runtime "$APPDIR/python" --runtime-sha256 "${PYTHON##*|}" --cache "$CACHE" \
  --out "$DOC/THIRD_PARTY_LICENSES-python-runtime.txt"

echo "4/6 brain: hash-locked dependency wheels from PyPI, then the brain itself offline"
# The same hash lock as the DMG (tools/release/brain-lock.txt), filtered to
# what installs on Linux; no pip config file or PIP_* variable from this machine.
LOCKED="$OUT/brain-requirements.txt"
"$APPDIR/python/bin/python3" -I "$ROOT/tools/release/dmg_brain.py" requirements --platform linux >"$LOCKED"
pip_install() {
  (
    for v in $(compgen -e | grep '^PIP_' || true); do unset "$v"; done
    PIP_CONFIG_FILE=/dev/null PIP_NO_INPUT=1 "$APPDIR/python/bin/python3" -I -m pip install \
      --disable-pip-version-check --no-cache-dir --no-compile --no-deps "$@"
  )
}
pip_install --require-hashes --only-binary ':all:' --index-url https://pypi.org/simple -r "$LOCKED"
# A clean copy, so no stale build/ in the checkout reaches the image; built
# with the setuptools the lock just installed.
PROJECT="$OUT/project"
rm -rf "$PROJECT" && mkdir -p "$PROJECT"
cp -R "$ROOT/engine" "$ROOT/pyproject.toml" "$ROOT/README.md" "$ROOT/LICENSE" "$PROJECT/"
find "$PROJECT" -name '__pycache__' -type d -prune -exec rm -rf {} +
pip_install --no-build-isolation --no-index "$PROJECT"
"$APPDIR/python/bin/python3" -I -m pip check
# No microphone package, no tests, no caches in the image.
find "$APPDIR/python" -name '__pycache__' -type d -prune -exec rm -rf {} +
# pip records where a local project came from (direct_url.json holds the
# checkout's file:// URL). Drop it, and its line in RECORD.
for f in "$APPDIR"/python/lib/python3*/site-packages/*.dist-info/direct_url.json; do
  [ -e "$f" ] || continue
  dist=$(dirname "$f")
  rm -f "$f"
  sed -i "\#^$(basename "$dist")/direct_url.json,#d" "$dist/RECORD"
done

echo "5/6 no build machine paths in what we ship"
SITE=$(echo "$APPDIR"/python/lib/python3*/site-packages)
OURS=("$APPDIR/usr" "$APPDIR/AppRun" "$APPDIR/skydive.desktop" "$SITE/skydive" "$SITE"/skydive-*.dist-info)
LEAKS=$(grep -rlF --binary-files=text -e "$HOME" -e "$ROOT" "${OURS[@]}" || true)
if [ -n "$LEAKS" ]; then
  echo "build machine paths found in:" >&2
  echo "$LEAKS" >&2
  exit 1
fi
echo "clean: no $HOME or $ROOT in the client, the brain or its metadata"

echo "6/6 AppImage"
TOOL_PATH=$(fetch "$TOOL")
RUNTIME_PATH=$(fetch "$RUNTIME")
chmod +x "$TOOL_PATH"
# --appimage-extract-and-run: no FUSE needed on build machines.
ARCH=x86_64 "$TOOL_PATH" --appimage-extract-and-run --runtime-file "$RUNTIME_PATH" --no-appstream \
  "$APPDIR" "$OUT/SkyDive-x86_64.AppImage"
sha256sum "$OUT/SkyDive-x86_64.AppImage"
echo "built $OUT/SkyDive-x86_64.AppImage (not published)"
