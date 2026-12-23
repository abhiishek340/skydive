#!/bin/sh
# End-to-end scenarios against FixtureApp's playground: a real brain with the
# scripted model, skydive-agent and FixtureApp, through the brain's command
# path (safety gate, computer.commands). Each scenario starts its own brain,
# client and FixtureApp, and reads the result back over AX and from
# FixtureApp's event log.
#
#   PYTHON=/path/to/venv/python E2E_PORT=8797 macos/scripts/e2e_fixture.sh [SCENARIO...]
#
# Scenarios (default: all):
#   verbs        Background: click, double, type, press, scroll, drag,
#                hold/release (keys and the mouse button) reach FixtureApp
#   dry-run      Dry run: the same lines post nothing at all
#   never-touch  FixtureApp on the brain's never-touch list: refused
#   secure       typing into the password field asks first; a denied ask
#                types nothing, an approved one types
#   secure-batch `click` into the password field and `type` in one batch:
#                the typing asks, showing the count only, never the text
#   speed        a click the app confirms through AX starts the next turn
#                at once; an unconfirmed click with no visible change waits
#   open         a user's instant "open FixtureApp" carries `front` (Dry run:
#                nothing opens). E2E_FRONT=1 also runs it in Background and
#                checks FixtureApp comes forward (it activates FixtureApp)
#   stop         a stop mid-task ends it promptly and lets go of held input
#   quit         FixtureApp quits during a wait: the task ends at once, nothing
#                lands elsewhere
#
# Input goes only to the FixtureApp this script opened, by pid (Background
# mode): the real pointer never moves and FixtureApp is never activated
# (except `open` with E2E_FRONT=1, which activates FixtureApp only).
# Setup and requirements: macos/scripts/e2e_lib.sh.
set -eu
E2E_PORT="${E2E_PORT:-8797}"
. "$(dirname "$0")/e2e_lib.sh"

# Positions in the frames the client sends (app crop), for act lines.
# xy "X Y" [DX [DY]]: the point moved by DX, DY.
xy() {
  dx=${2:-0}
  dy=${3:-0}
  set -- $1
  echo "$(( $1 + dx )) $(( $2 + dy ))"
}

scenario_verbs() {
  e2e_log verbs
  echo "== verbs: Background input of every kind"
  start_brain
  start_fixture
  front="$(frontmost)"
  start_client --mode background --confirm yes --once 120
  ctl act "click $(at search-field)" 'type "Jev"' "press return" >"$LOG/act1.json"
  expect "click + type + press return: result" "$(value result-label)" "Results for Jev"
  ctl act "press cmd+a" 'type "Ada"' >"$LOG/act2.json"
  expect "press cmd+a + type: field replaced" "$(value search-field)" "Ada"
  # The search added result rows: locate the rest only now.
  pad="$(at drag-pad)"
  set -- $pad
  px=$1
  py=$2
  ctl act "double $(at double-target)" >"$LOG/act3.json"
  expect "double" "$(value double-state)" "Double clicks: 1"
  ctl act "hold shift" "click $(at keys-button)" "release shift" >"$LOG/act4.json"
  expect "hold shift + click + release shift" "$(value keys-state)" "Clicked with shift"
  ctl act "click $(at keys-button)" >"$LOG/act5.json"
  expect "click after the release" "$(value keys-state)" "Clicked by accessibility"
  ctl act "drag $px $py $((px - 60)) $((py + 10))" >"$LOG/act6.json"
  expect_match "drag" "$(value drag-state)" '^Released after -[0-9]+,[0-9]+$'
  ctl act "move $(xy "$pad" -40)" "hold mouse" "move $(xy "$pad" 40 4)" "release mouse" >"$LOG/act7.json"
  expect_match "move + hold mouse + move + release mouse" "$(value drag-state)" '^Released after [1-9][0-9]*,[0-9]+$'
  # A batch that ends with the button down: the brain moves back to where it
  # went down and lets go there, so the drag goes nowhere.
  ctl act "move $(xy "$pad" -40)" "hold mouse" "move $(xy "$pad" 40 4)" >"$LOG/act8.json"
  expect "batch ends holding the mouse: let go where pressed" "$(value drag-state)" "Released after 0,0"
  ctl act "scroll $(at scroll-list) 0 400" >"$LOG/act9.json"
  expect_match "scroll down" "$(value scroll-state)" '^Top row: [1-9][0-9]*$'
  down="$(value scroll-state)"
  ctl act "scroll $(at scroll-list) 0 -400" >"$LOG/act10.json"
  expect "scroll back up" "$(value scroll-state)" "Top row: 0"
  expect "no failed command" "$(grep -c 'cmd c_[0-9]* FAIL' "$LOG/client.log" || true)" "0"
  expect "no held key or button left" "$(grep -cE 'nack|released' "$LOG/client.log" || true)" "0"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  echo "   ($down after scrolling down)"
  e2e_cleanup
}

scenario_dry_run() {
  e2e_log dry-run
  echo "== dry-run: the same lines post nothing"
  start_brain
  start_fixture
  front="$(frontmost)"
  start_client --mode dry-run --once 60
  before="$(fixture_events)"
  pad="$(at drag-pad)"
  ctl act "click $(at search-field)" 'type "Jev"' "press return" "double $(at double-target)" \
    "hold shift" "click $(at keys-button)" "release shift" "drag $pad $(xy "$pad" 40 0)" \
    "scroll $(at scroll-list) 0 400" >"$LOG/act.json"
  sleep 0.5
  expect "every line planned in dry run" "$(grep -c 'cmd c_[0-9]* ok .* via=\(dry-run\|noop\)' "$LOG/client.log" || true)" "9"
  expect "no line posted input" "$(grep -cE 'via=(pid-events|hid-events|ax-)' "$LOG/client.log" || true)" "0"
  expect "input events FixtureApp received" "$(fixture_events)" "$before"
  expect "search field" "$(value search-field)" ""
  expect "result label" "$(value result-label)" "No search yet"
  expect "double" "$(value double-state)" "Double clicks: 0"
  expect "keys" "$(value keys-state)" "Not clicked"
  expect "drag" "$(value drag-state)" "Not held"
  expect "scroll" "$(value scroll-state)" "Top row: 0"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

scenario_never_touch() {
  e2e_log never-touch
  echo "== never-touch: FixtureApp on the brain's list"
  start_brain --never-touch FixtureApp
  start_fixture
  front="$(frontmost)"
  before="$(fixture_events)"
  field="$(at search-field)"
  # The client must not even send frames of a never-touch app: start it
  # without waiting for a frame.
  "$CLIENT" connect --brain "ws://127.0.0.1:$PORT" --target-app FixtureApp --capture app \
    --mode background --confirm yes --once 30 >"$LOG/client.log" 2>&1 &
  CLIENTPID=$!
  wait_for "$LOG/client.log" "session.created" 10 || true
  sleep 2
  ctl act "click $field" 'type "Jev"' >"$LOG/act.json" 2>&1 || true
  cat "$LOG/act.json"
  sleep 0.5
  grep -E "session.created|capture|frame seq|cmd |error|never" "$LOG/client.log" || true
  expect_match "the client says why it was refused" "$(grep 'disconnected' "$LOG/client.log" | head -1)" 'never touch'
  expect "frames of FixtureApp sent" "$(grep -c 'frame seq=' "$LOG/client.log" || true)" "0"
  expect "commands that ran" "$(grep -c 'cmd c_[0-9]* ok' "$LOG/client.log" || true)" "0"
  expect "input events FixtureApp received" "$(fixture_events)" "$before"
  expect "search field" "$(value search-field)" ""
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

scenario_secure() {
  for answer in no yes; do
    e2e_log "secure-$answer"
    echo "== secure: type into the password field, the ask answered $answer"
    start_brain
    start_fixture
    start_client --mode background --confirm "$answer" --once 60
    # Focus the password field directly (harness, no brain), so only the
    # typing goes through the gate.
    "$CLIENT" act --mode background --app FixtureApp "click $("$CLIENT" locate --app FixtureApp --id password-field)" \
      >"$LOG/focus.txt"
    sleep 1.5  # the client reports the new focus (AXSecureTextField) to the brain
    ctl act 'type "hunter2"' >"$LOG/act.json" 2>&1 || true
    cat "$LOG/act.json"
    sleep 0.3
    grep -E "safety|cmd |confirmation" "$LOG/client.log" || true
    expect_match "the gate asked first" "$(grep 'safety c_' "$LOG/client.log" | head -1)" 'safety c_[0-9]+ confirm: '
    if [ "$answer" = no ]; then
      expect "password typed" "$(value password-state)" "Password: 0 characters"
    else
      expect "password typed" "$(value password-state)" "Password: 7 characters"
    fi
    expect "the password never in the client log" "$(grep -c hunter2 "$LOG/client.log" || true)" "0"
    expect "the password never in the brain log" "$(grep -c hunter2 "$LOG/brain.log" || true)" "0"
    e2e_cleanup
  done
}

scenario_secure_batch() {
  for answer in no yes; do
    e2e_log "secure-batch-$answer"
    echo "== secure-batch: click the password field and type, one batch, the ask answered $answer"
    # A decider that scores every line 0 and counts as seeing the screen, so
    # the click goes through without its own ask: only the password floor asks.
    start_brain --decider fake --runs-dir "$LOG/data/runs"
    start_fixture
    start_client --mode background --confirm "$answer" --once 60
    # The client reports the password field's frame (secure_rects) with the
    # meta of a frame that changed, at most every 0.5 s.
    sleep 1.5
    field="$(at password-field)"
    ctl act "click $field" 'type "hunter2"' >"$LOG/act.json" 2>&1 || true
    cat "$LOG/act.json"
    sleep 0.3
    grep -E "safety|cmd |confirmation" "$LOG/client.log" || true
    expect "asks (only the typing)" "$(grep -c 'safety c_[0-9]* confirm: ' "$LOG/client.log" || true)" "1"
    expect_match "the click ran first" "$(grep 'cmd c_' "$LOG/client.log" | head -1)" "cmd c_[0-9]+ ok click $field "
    expect "the summary shows the count, not the text" \
      "$(grep -o 'by --confirm policy: .*' "$LOG/client.log" | head -1)" "by --confirm policy: type 7 characters (into a password field)"
    if [ "$answer" = no ]; then
      expect "password typed" "$(value password-state)" "Password: 0 characters"
      expect "typing lines that ran" "$(grep -c 'cmd c_[0-9]* ok type' "$LOG/client.log" || true)" "0"
    else
      expect "password typed" "$(value password-state)" "Password: 7 characters"
    fi
    expect "the password in no log or data file" \
      "$(grep -rl hunter2 "$LOG/client.log" "$LOG/brain.log" "$LOG/fixture.log" "$LOG/data" 2>/dev/null | wc -l | tr -d ' ')" "0"
    e2e_cleanup
  done
}

# settle_events: the brain's screen waits (run log), one per line:
# WAIT TIMEOUT_MS WAITED_MS CHANGED
settle_events() {
  "$PY" -c '
import json, sys
for path in sys.argv[1:]:
    for row in open(path):
        e = json.loads(row)
        if e.get("type") == "settle":
            print(e["wait"], e["timeout_ms"], round(e["waited_ms"]), e["changed"])
' "$LOG"/data/runs/*.jsonl
}

# When the first client log line matching ERE came, in ms since the client started.
log_ms() { grep -E -- "$1" "$LOG/client.log" | head -1 | awk -F'[][]' '{ printf "%d\n", $2 * 1000 + 0.5 }'; }

scenario_speed() {
  for kind in ax pixel; do
    e2e_log "speed-$kind"
    [ "$kind" = ax ] && what="an AX-confirmed" || what="an unconfirmed pixel"
    echo "== speed: $what click twice, then done (the second click changes nothing on screen)"
    start_fixture
    if [ "$kind" = ax ]; then
      tgt="$(at search-button)"  # an AX press: the app confirms it
    else
      tgt="20 1250"  # the window's empty corner: pid events, nothing confirms it
    fi
    SCRIPT="$LOG/script.txt"
    printf '%s\n---\n%s\n---\n%s\n' "click $tgt" "click $tgt" 'done "clicked"' >"$SCRIPT"
    # The fake decider: the clicks do not ask, so only the brain's waits count.
    start_brain --decider fake --runs-dir "$LOG/data/runs"
    start_client --mode background --confirm yes --once 60
    ctl run_task "click it twice" >"$LOG/run.json" 2>&1 || true
    wait_for "$LOG/client.log" "task [0-9]+ (stopped|failed|done)" 20 || true
    sleep 0.3
    grep -E "cmd |task " "$LOG/client.log" || true
    settle_events | sed 's/^/   settle /'
    second="$(settle_events | sed -n 2p)"
    gap=$(( $(log_ms 'ok done "clicked"') - $(log_ms 'cmd c_000000000002 ok click') ))
    echo "   (second click to the done line: $gap ms)"
    expect "the task ended" "$(grep -c 'task [0-9]* done' "$LOG/client.log" || true)" "1"
    if [ "$kind" = ax ]; then
      expect_match "clicks confirmed by AX" "$(grep -c 'ok click .*via=ax-press' "$LOG/client.log")" '^2$'
      expect_match "the second wait: AX-confirmed, cut to 0.3 s" "$second" '^ax 300 [0-9]+ False$'
      expect "the next turn within 0.8 s" "$([ "$gap" -lt 800 ] && echo yes || echo no)" "yes"
    else
      expect_match "clicks posted as pid events" "$(grep -c 'ok click .*via=pid-events' "$LOG/client.log")" '^2$'
      expect_match "the second wait: unconfirmed, the full 1.5 s" "$second" '^full 1500 1[45][0-9][0-9] False$'
      expect "the next turn after about 1.5 s" "$([ "$gap" -ge 1400 ] && [ "$gap" -lt 2500 ] && echo yes || echo no)" "yes"
    fi
    expect "settles (the done turn waits for nothing again)" "$(settle_events | wc -l | tr -d ' ')" "2"
    e2e_cleanup
  done
}

scenario_open() {
  modes="dry-run"
  [ "${E2E_FRONT:-0}" = 1 ] && modes="dry-run background"
  for mode in $modes; do
    e2e_log "open-$mode"
    echo "== open: the user's instant \"open FixtureApp\" in $mode"
    start_fixture
    front="$(frontmost)"
    start_brain --decider fake
    start_client --mode "$mode" --once 30 --text "open FixtureApp"
    wait_for "$LOG/client.log" "task [0-9]+ (stopped|failed|done)" 10 || true
    sleep 0.5
    grep -E "cmd |task |input.text" "$LOG/client.log" || true
    expect_match "the open carries front" "$(grep 'cmd c_' "$LOG/client.log" | head -1)" 'ok open "FixtureApp" .*open=app front$'
    expect "the task ended" "$(grep -c 'task [0-9]* done "open FixtureApp"' "$LOG/client.log" || true)" "1"
    if [ "$mode" = dry-run ]; then
      expect "frontmost unchanged" "$(frontmost)" "$front"
    else
      expect "FixtureApp came forward" "$(frontmost)" "FixtureApp"
      expect "still one FixtureApp" "$(pgrep -x FixtureApp | wc -l | tr -d ' ')" "1"
    fi
    e2e_cleanup
    if [ "$mode" = background ]; then
      sleep 0.5
      echo "   (frontmost after FixtureApp quit: $(frontmost); was $front)"
    fi
  done
}

scenario_stop() {
  e2e_log stop
  echo "== stop: a stop mid-task ends it and lets go of held input"
  start_fixture
  front="$(frontmost)"
  pad="$(at drag-pad)"
  SCRIPT="$LOG/script.txt"
  # Long waits: the stop comes during one. The brain cancels it
  # (computer.commands.cancel), so its move back and release run at once
  # instead of after the wait (which the brain gave up on after 3 s).
  printf '%s\n' "move $(xy "$pad" -40)" "hold mouse" "move $(xy "$pad" 20 4)" "hold shift" \
    "wait 5000" "wait 5000" "wait 5000" "release shift" "release mouse" 'done "should not get here"' >"$SCRIPT"
  start_brain
  start_client --mode background --confirm yes --once 60
  ctl run_task "hold the drag pad" >"$LOG/run.json" 2>&1 || true
  wait_for "$LOG/client.log" "cmd c_[0-9]+ ok hold shift" 10 || true
  expect_match "held before the stop" "$(value drag-state)" '^Held, moved'
  sleep 0.3  # the first wait is running
  t0=$(now_ms)
  ctl stop >"$LOG/stop.json" 2>&1 || true
  wait_for "$LOG/client.log" "task [0-9]+ (stopped|failed|done)" 5 || true
  t1=$(now_ms)
  sleep 0.5
  grep -E "cmd |nack|released|task |label|stop" "$LOG/client.log" || true
  echo "   (stop took $((t1 - t0)) ms, the control channel's start included)"
  expect "stop took at most 1 s, mid-wait" "$([ $((t1 - t0)) -le 1000 ] && echo yes || echo no)" "yes"
  expect "the running wait was cancelled" "$(grep -cE 'cmd c_[0-9]+ FAIL wait 5000 .*wait cancelled by the brain' "$LOG/client.log" || true)" "1"
  expect_match "mouse let go" "$(value drag-state)" '^Released after'
  expect_match "shift let go (last flags event)" "$(grep 'event 12 ' "$LOG/fixture.log" | tail -1)" 'mods=0x0'
  expect "the task's own lines after the stop" "$(grep -cE 'cmd c_[0-9]+ ok (release shift|done)' "$LOG/client.log" || true)" "0"
  expect "the brain let go where pressed" "$(grep -c 'allow: release where pressed' "$LOG/client.log" || true)" "2"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

scenario_quit() {
  e2e_log quit
  echo "== quit: FixtureApp quits mid-task"
  start_fixture
  front="$(frontmost)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n' "click $(at search-field)" 'type "Jev"' "wait 4000" "click $(at keys-button)" 'type "after the quit"' \
    "press return" 'done "should not get here"' >"$SCRIPT"
  start_brain
  start_client --mode background --confirm yes --once 60
  ctl run_task "search then wait" >"$LOG/run.json" 2>&1 || true
  wait_for "$LOG/client.log" 'cmd c_[0-9]+ ok type ' 10 || true
  expect "typed before the quit" "$(value search-field)" "Jev"
  # The quit comes during `wait 4000`: the client ends that wait as
  # no_target_app, so the task ends now, not when the wait runs out.
  t0=$(now_ms)
  stop_fixture
  wait_for "$LOG/client.log" "error stopped: The app you shared quit" 6 || true
  t1=$(now_ms)
  echo "   (the task ended $((t1 - t0)) ms after the quit, the kill included)"
  expect "the task ended within 1.5 s of the quit, mid-wait" "$([ $((t1 - t0)) -le 1500 ] && echo yes || echo no)" "yes"
  sleep 1
  grep -E "cmd |error|task |label|capture|disconnected" "$LOG/client.log" || true
  expect "client still running" "$(kill -0 "$CLIENTPID" 2>/dev/null && echo yes || echo no)" "yes"
  expect "brain still running" "$(kill -0 "$BRAINPID" 2>/dev/null && echo yes || echo no)" "yes"
  expect "lines that acted after the quit" "$(grep -cE 'cmd c_[0-9]+ ok (click|type|press)' "$LOG/client.log" | awk '{print ($1 > 2) ? $1 - 2 : 0}')" "0"
  expect "refused lines after the quit (no retries)" "$(grep -c 'FAIL .*error=no_target_app' "$LOG/client.log" || true)" "1"
  expect "the running wait was the refused line" "$(grep -c 'FAIL wait 4000 .*error=no_target_app' "$LOG/client.log" || true)" "1"
  expect "the task ended, saying why" "$(grep -c 'error stopped: The app you shared quit' "$LOG/client.log" || true)" "1"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

[ $# -gt 0 ] || set -- verbs dry-run never-touch secure secure-batch speed open stop quit
for s in "$@"; do
  case "$s" in
    verbs) scenario_verbs ;;
    dry-run) scenario_dry_run ;;
    never-touch) scenario_never_touch ;;
    secure) scenario_secure ;;
    secure-batch) scenario_secure_batch ;;
    speed) scenario_speed ;;
    open) scenario_open ;;
    stop) scenario_stop ;;
    quit) scenario_quit ;;
    *) echo "unknown scenario '$s'" >&2; exit 2 ;;
  esac
done
e2e_result
