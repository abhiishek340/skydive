#!/bin/sh
# Guide mode, end to end and dry: FixtureApp asks "where do I search", the
# scripted fake planner answers with a spoken line, a point at the search
# field's pixels and an acting click. Pass when the brain snapped the point to
# the field's element (`point #N`), the client re-read it (AX id search-field),
# the overlay landed on it with the label, the click was refused before it
# reached the client, and FixtureApp is untouched. No model, no microphone, no
# input: the brain and the client run in Guide mode, which never acts.
#
#   PYTHON=/path/to/venv/python E2E_PORT=8799 macos/scripts/e2e_guide.sh
#
# Setup and requirements: macos/scripts/e2e_lib.sh.
set -eu
. "$(dirname "$0")/e2e_lib.sh"
e2e_log guide

echo "== FixtureApp (opened in the background, never activated)"
start_fixture
FRONT_BEFORE="$(frontmost)"
EVENTS_BEFORE="$(fixture_events)"

# The planner's reply: pixels a little off the field's centre, plus a click
# and typing that Guide must refuse. The client crops frames to the app the
# same way `locate --in-app-frame` does.
FIELD="$(at search-field)"
echo "   search-field at frame px $FIELD"
set -- $FIELD
FX=$(( $1 + 6 ))
FY=$(( $2 + 1 ))
SCRIPT="$LOG/script.txt"
printf '%s\n' 'say "Type what you want to find in the search box at the top."' \
  "point $FX $FY \"Search here\"" "click $FX $FY" 'type "Jev"' >"$SCRIPT"

echo "== brain: serve --provider fake:scripted (port $PORT)"
start_brain

echo "== skydive-agent connect --mode guide --overlay --text \"where do I search\""
start_client --mode guide --overlay --text "where do I search" --once 14
wait "$CLIENTPID" || true
CLIENTPID=""

echo "== client log"
grep -E "session.created|say |cmd |guide |overlay landed|error" "$LOG/client.log" || true

POINT_CMD="$(grep -E 'cmd c_[0-9]+ ok point #[0-9]+ "Search here" +via=overlay' "$LOG/client.log" | grep -c 'id=search-field' || true)"
AT="$(sed -n 's/.*guide point at \([0-9.]*,[0-9.]*\) rect .* label "Search here".*/\1/p' "$LOG/client.log" | head -1)"
LANDED="$(sed -n 's/.*overlay landed at \([0-9.]*,[0-9.]*\) labels \["Search here"\].*/\1/p' "$LOG/client.log" | head -1)"
ACTED="$(grep -cE 'cmd c_[0-9]+ .*(click|type) ' "$LOG/client.log" || true)"
# The field's centre now, in global points, to check the overlay against.
RECT="$("$CLIENT" ax --app FixtureApp | sed -n 's/.*#search-field @\([0-9]*\),\([0-9]*\) \([0-9]*\)x\([0-9]*\).*/\1 \2 \3 \4/p')"
set -- $RECT
CENTRE="$(( $1 + $3 / 2 )),$(( $2 + $4 / 2 ))"

near() {  # two "x,y" points within TOL points
  "$PY" -c 'import sys; a=[float(v) for v in sys.argv[1].split(",")]; b=[float(v) for v in sys.argv[2].split(",")]; sys.exit(0 if max(abs(a[0]-b[0]), abs(a[1]-b[1])) <= float(sys.argv[3]) else 1)' "$1" "$2" "$3"
}
echo "== checks"
expect "point command on search-field" "$([ "$POINT_CMD" -ge 1 ] && echo yes || echo no)" "yes"
expect_match "guide point" "$AT" '^[0-9.]+,[0-9.]+$'
expect_match "overlay landed" "$LANDED" '^[0-9.]+,[0-9.]+$'
if [ -n "$AT" ] && [ -n "$LANDED" ]; then
  expect "overlay landed where the guide pointed (1 pt)" "$(near "$AT" "$LANDED" 1 && echo yes || echo no)" "yes"
  expect "guide point on the field's centre ($CENTRE, 2 pt)" "$(near "$AT" "$CENTRE" 2 && echo yes || echo no)" "yes"
fi
expect "acting lines that reached the client" "$ACTED" "0"
expect "input events FixtureApp received" "$(fixture_events)" "$EVENTS_BEFORE"
expect "search field" "$(value search-field)" ""
expect "result label" "$(value result-label)" "No search yet"
expect "frontmost unchanged" "$(frontmost)" "$FRONT_BEFORE"
e2e_result
