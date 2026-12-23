# Shared helpers for the macOS end-to-end scripts (e2e_background.sh,
# e2e_guide.sh, e2e_fixture.sh). Source it; it sets:
#   ROOT MAC PY CLIENT FIXTURE PORT LOG   and the functions below.
#
# Every run uses its own brain on E2E_PORT (never the app's 8765), a scripted
# model (fake:scripted), an empty config and its own data folder, so the
# user's settings, notes and audit log are never read or written. Input goes
# only to the FixtureApp this script opened, by pid (Background mode); the
# real pointer never moves and no other app is activated.
#
# Needs: a debug client (swift build --product skydive-agent, in macos/),
# FixtureApp.app (macos/scripts/bundle.sh, or FIXTURE_APP=/path/FixtureApp.app)
# and a Python with the brain installed (PYTHON, default .venv/bin/python).

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
MAC="$ROOT/macos"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
CLIENT="${SKYDIVE_CLIENT:-$MAC/.build/debug/skydive-agent}"
FIXTURE="${FIXTURE_APP:-$MAC/build/FixtureApp.app}"
PORT="${E2E_PORT:-8799}"

if [ "$PORT" = 8765 ]; then
  echo "E2E_PORT=8765 is the app's brain; pick another port" >&2
  exit 2
fi
for need in "$CLIENT" "$FIXTURE" "$PY"; do
  if [ ! -e "$need" ]; then
    echo "missing $need (see the header of macos/scripts/e2e_lib.sh)" >&2
    exit 2
  fi
done

BRAINPID=""
CLIENTPID=""
FIXPID=""
FAILED=0

e2e_cleanup() {
  [ -n "$CLIENTPID" ] && kill "$CLIENTPID" 2>/dev/null || true
  [ -n "$BRAINPID" ] && kill "$BRAINPID" 2>/dev/null || true
  [ -n "$FIXPID" ] && kill "$FIXPID" 2>/dev/null || true
  # The next scenario's brain takes the same port: let this one exit first
  # (it removes its token file and control socket on the way out).
  if [ -n "$BRAINPID" ]; then
    for _ in $(seq 50); do
      kill -0 "$BRAINPID" 2>/dev/null || break
      sleep 0.1
    done
  fi
  CLIENTPID=""
  BRAINPID=""
  FIXPID=""
}
trap e2e_cleanup EXIT INT TERM

# A fresh log folder for one scenario: e2e_log NAME
e2e_log() {
  LOG="${E2E_LOG:-$ROOT/.scratch/e2e}/$1"
  rm -rf "$LOG"
  mkdir -p "$LOG/data"
  : >"$LOG/config.toml"
}

frontmost() { osascript -e 'tell application "System Events" to get name of first process whose frontmost is true'; }

# The brain on $PORT with the scripted model. Extra arguments go to `serve`.
# SCRIPT (a file, one reply per turn, `---` between replies) is the model's text.
start_brain() {
  SKYDIVE_DATA_DIR="$LOG/data" SKYDIVE_FAKE_SCRIPT_FILE="${SCRIPT:-}" PYTHONPATH="$ROOT/engine" "$PY" \
    -c 'import sys; from skydive.interfaces.cli import main; sys.exit(main())' \
    serve --config "$LOG/config.toml" --port "$PORT" --provider fake:scripted --decider local "$@" \
    >"$LOG/brain.log" 2>&1 &
  BRAINPID=$!
  # "brain listening" comes before the port is bound and the session token
  # written; the control socket comes after both.
  for _ in $(seq 100); do
    grep -q "brain listening" "$LOG/brain.log" 2>/dev/null && [ -S "$HOME/.skydive/control-$PORT.sock" ] && return 0
    kill -0 "$BRAINPID" 2>/dev/null || break
    sleep 0.1
  done
  echo "brain did not start:" >&2
  cat "$LOG/brain.log" >&2
  exit 1
}

# FixtureApp with the playground, opened in the background (never activated)
# as an accessory app, so its window also shows beside a full-screen app.
start_fixture() {
  # Name lookups (--target-app FixtureApp) must find this run's copy only.
  if pgrep -x FixtureApp >/dev/null; then
    echo "another FixtureApp is running (pid $(pgrep -x FixtureApp | tr '\n' ' ')); quit it first" >&2
    exit 2
  fi
  # E2E_PLAYGROUND=0: only the main controls (no password field on screen).
  # E2E_TITLE_FROM_SEARCH=1: each search sets the window title.
  open -g -n --env FIXTURE_ACCESSORY=1 --env FIXTURE_PLAYGROUND="${E2E_PLAYGROUND:-1}" --env FIXTURE_LOG=1 \
    --env FIXTURE_TITLE_FROM_SEARCH="${E2E_TITLE_FROM_SEARCH:-0}" \
    --stderr "$LOG/fixture.log" "$FIXTURE"
  FIXPID=""
  for _ in $(seq 50); do
    FIXPID="$(pgrep -x FixtureApp | head -1)"
    [ -n "$FIXPID" ] && break
    sleep 0.1
  done
  if [ -z "$FIXPID" ]; then
    echo "FixtureApp did not start" >&2
    exit 1
  fi
  # AX can take a moment after launch (longer the first time a build runs).
  for _ in $(seq 50); do
    "$CLIENT" locate --app FixtureApp --id search-field >/dev/null 2>&1 && return 0
    sleep 0.2
  done
  echo "FixtureApp shows no accessible window" >&2
  exit 1
}

# Quit the FixtureApp this script opened (only that one).
stop_fixture() {
  [ -n "$FIXPID" ] && kill "$FIXPID" 2>/dev/null || true
  for _ in $(seq 30); do
    kill -0 "$FIXPID" 2>/dev/null || break
    sleep 0.1
  done
  FIXPID=""
}

# skydive-agent connect to the brain, in the background. Extra arguments go
# to `connect` (e.g. --mode dry-run, --confirm no, --once 30).
start_client() {
  "$CLIENT" connect --brain "ws://127.0.0.1:$PORT" --target-app FixtureApp --capture app "$@" \
    >"$LOG/client.log" 2>&1 &
  CLIENTPID=$!
  for _ in $(seq 100); do
    grep -q "frame seq=1 " "$LOG/client.log" 2>/dev/null && return 0
    kill -0 "$CLIENTPID" 2>/dev/null || break
    sleep 0.1
  done
  echo "client sent no frame:" >&2
  cat "$LOG/client.log" >&2
  exit 1
}

stop_client() {
  [ -n "$CLIENTPID" ] && kill "$CLIENTPID" 2>/dev/null || true
  CLIENTPID=""
}

# The brain's control channel (~/.skydive/control-$PORT.sock).
ctl() { SKYDIVE_PORT="$PORT" "$PY" "$MAC/scripts/brain_ctl.py" "$@"; }

# Element centre in the app's frame pixels, and its value, over AX.
at() { "$CLIENT" locate --app FixtureApp --id "$1" --in-app-frame; }
value() { "$CLIENT" read --app FixtureApp --id "$1"; }

# expect WHAT ACTUAL WANT: one check line; a mismatch fails the run.
expect() {
  if [ "$2" = "$3" ]; then
    echo "   ok   $1: [$2]"
  else
    echo "   FAIL $1: [$2], want [$3]"
    FAILED=1
  fi
}

# expect_match WHAT ACTUAL ERE
expect_match() {
  if printf '%s\n' "$2" | grep -qE -- "$3"; then
    echo "   ok   $1: [$2]"
  else
    echo "   FAIL $1: [$2], want /$3/"
    FAILED=1
  fi
}

# Milliseconds since the epoch (date +%s counts whole seconds only).
now_ms() { "$PY" -c 'import time; print(int(time.time() * 1000))'; }

# Wait until FILE has a line matching ERE (up to SECONDS, default 10).
wait_for() {
  n=$(( ${3:-10} * 10 ))
  for _ in $(seq "$n"); do
    grep -qE -- "$2" "$1" 2>/dev/null && return 0
    sleep 0.1
  done
  return 1
}

# Input events SkyDive posted that FixtureApp received (FIXTURE_LOG=1 marks
# them "skydive"; the user's own pointer over the window does not count).
fixture_events() { grep "FixtureApp: event " "$LOG/fixture.log" 2>/dev/null | grep -c " skydive$" || true; }

e2e_result() {
  if [ "$FAILED" = 0 ]; then
    echo "PASS"
  else
    echo "FAIL (logs in $LOG)"
    exit 1
  fi
}
