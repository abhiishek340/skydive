#!/bin/sh
# End-to-end: real brain (scripted model) + skydive-agent in background mode + FixtureApp.
# Types "Jev" into FixtureApp's search field and presses Search through the
# brain's command path (safety gate, computer.commands), then reads the result
# back over AX. Injects input only into FixtureApp; never moves the real
# pointer and never brings FixtureApp forward.
#
#   PYTHON=/path/to/venv/python E2E_PORT=8798 macos/scripts/e2e_background.sh
#
# Setup and requirements: macos/scripts/e2e_lib.sh.
set -eu
E2E_PORT="${E2E_PORT:-8798}"
. "$(dirname "$0")/e2e_lib.sh"
e2e_log background

echo "== brain: serve --provider fake:scripted --decider local (port $PORT)"
start_brain
echo "== FixtureApp (opened in the background, never activated)"
start_fixture
FRONT_BEFORE="$(frontmost)"

echo "== skydive-agent connect --mode background --capture app (Private mode)"
start_client --mode background --confirm yes --once 60
FIELD="$(at search-field)"
BUTTON="$(at search-button)"
echo "   search-field at frame px $FIELD, search-button at $BUTTON"

echo "== frame guard: frames must show only FixtureApp"
WINDOW="$("$CLIENT" locate --app FixtureApp --id FixtureApp --rect --in-app-frame)"  # the window, by title
SKYDIVE_PORT="$PORT" PYTHONPATH="$ROOT/engine" "$PY" "$MAC/scripts/frame_guard.py" "$WINDOW" "$FIELD" "$BUTTON"

echo "== brain act (through the safety gate and computer.commands)"
ctl act "click $FIELD" 'type "Jev"' "click $BUTTON" >"$LOG/act.json"
cat "$LOG/act.json"
sleep 0.5

echo "== client log"
grep -E "session.created|cmd |nack|error|safety" "$LOG/client.log" || true
echo "== AX read-back"
expect "search field" "$(value search-field)" "Jev"
expect "result label" "$(value result-label)" "Results for Jev"
expect "frontmost unchanged" "$(frontmost)" "$FRONT_BEFORE"
e2e_result
