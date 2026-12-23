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
#   secure-unknown the focus moves to the password field just before the brain
#                types: the client's AX check refuses (secure_field), the
#                brain asks and types only after a yes
#   secure-keys  a click into the password field, then `press q`, `press z`,
#                `press x`, `press return`: each character key asks, Return
#                does not; a no types nothing; keys masked everywhere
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
#   phrases      Dry run: the user's "open", "switch to", "can you open ...?"
#                and "open the ... app, please" are instant opens with `front`;
#                "launch" goes to the model; a misspelled name is refused with
#                open_not_found; every ending says nothing was done
#   queue        a second request while a task runs waits, then runs after
#                it; a stop ends the running task and every waiting one
#   routine      a finished task offers a routine; saved, `run NAME` replays it
#                without the model (typed, and as the Run button sends it)
#   replay       a History replay runs as a dry run in a Background session,
#                and the session acts again afterwards
#   receipts     a planned task's receipt comes after its ending, typed text
#                masked, and the text is in no log or data file
#   receipt-pictures with --receipt-pictures=on: a Private task keeps a before
#                and an after picture (owner-only, at most 640 px wide) that
#                its receipt names; FixtureApp's playground shows a password
#                field, so a task there keeps none and says why
#   queue-takeover a second queue_restore client connected while the first
#                owns the saved queue gets nothing, then takes it, paused,
#                once the first lets go, and saves its queue from then on
#   window-title client.state carries FixtureApp's focused window title
#                (P-14), on change, spaces collapsed, capped at 200; the
#                recipient check matches a send on it. Needs a FixtureApp.app
#                with FIXTURE_TITLE_FROM_SEARCH, else says so and checks less
#   queue-restore requests waiting behind a task survive a brain restart
#                (P-30): they come back paused to a client that declares
#                queue_restore, nothing runs on its own, task.activate starts
#                only the one, a stop clears the file, and a request holding
#                typed text never reaches the file
#   idle         FixtureApp unchanged for over 10 s, then requests: they run.
#                ScreenCaptureKit sends no frame for a still window, so the
#                client's heartbeat repeats the last picture from a timer, and
#                the brain asks for a new picture (media.frame.request) before
#                a model turn on an old one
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
  expect "window titles sent" "$(grep -c 'client.state window_title "' "$LOG/client.log" || true)" "0"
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

scenario_secure_unknown() {
  for answer in no yes; do
    e2e_log "secure-unknown-$answer"
    echo "== secure-unknown: the focus moves to the password field behind the brain's back, the ask answered $answer"
    # The brain clicks the search field, so it knows that focus. The harness
    # then clicks the password field itself and the brain types at once,
    # before the client's focus report: the brain sends the typing without
    # secure_ok, the client's own AX check finds the password field focused
    # and refuses (secure_field, nothing typed), and the brain asks, then
    # resends with secure_ok after a yes (S-16 (a)).
    start_brain --decider fake --runs-dir "$LOG/data/runs"
    start_fixture
    start_client --mode background --confirm "$answer" --once 60
    sleep 1
    ctl act "click $(at search-field)" >"$LOG/act1.json" 2>&1 || true
    sleep 1.5
    pw="$("$CLIENT" locate --app FixtureApp --id password-field)"
    "$CLIENT" act --mode background --app FixtureApp "click $pw" >"$LOG/focus.txt"
    ctl act 'type "hunter2"' >"$LOG/act2.json" 2>&1 || true
    sleep 0.5
    grep -E "safety|cmd |confirmation" "$LOG/client.log" || true
    expect_match "the client refused the typing: a password field has focus" \
      "$(grep 'cmd c_' "$LOG/client.log" | sed -n 2p)" 'FAIL type "\[typed text\]" +via=none error=secure_field'
    expect "then the gate asked, the count only" \
      "$(grep -o 'by --confirm policy: .*' "$LOG/client.log" | head -1)" "by --confirm policy: type 7 characters (into a password field)"
    expect "asks" "$(grep -c 'safety c_[0-9]* confirm: ' "$LOG/client.log" || true)" "1"
    expect "the run log notes the refusal" "$(cat "$LOG"/data/runs/*.jsonl | grep -c '"secure_field_refused"' || true)" "1"
    if [ "$answer" = no ]; then
      expect "password typed" "$(value password-state)" "Password: 0 characters"
      expect "typing lines that ran" "$(grep -c 'cmd c_[0-9]* ok type' "$LOG/client.log" || true)" "0"
    else
      expect "password typed" "$(value password-state)" "Password: 7 characters"
      expect_match "resent with secure_ok, typed" "$(grep 'cmd c_' "$LOG/client.log" | sed -n 3p)" 'ok type "\[typed text\]" '
    fi
    expect "the search field untouched" "$(value search-field)" ""
    expect "the password in no log or data file" \
      "$(grep -rl hunter2 "$LOG/client.log" "$LOG/brain.log" "$LOG/fixture.log" "$LOG/data" 2>/dev/null | wc -l | tr -d ' ')" "0"
    e2e_cleanup
  done
}

scenario_secure_keys() {
  for answer in no yes; do
    e2e_log "secure-keys-$answer"
    echo "== secure-keys: click the password field, then press q, z, x and return, the asks answered $answer"
    # S-16 key presses: a key that types a character into a password field
    # asks ("type 1 character (into a password field)"), once per key, and goes
    # with secure_ok after a yes; Return does not ask. The first no stops the
    # rest. A typing key is masked as `press [key]` everywhere.
    start_brain --decider fake --runs-dir "$LOG/data/runs"
    start_fixture
    start_client --mode background --confirm "$answer" --once 60
    sleep 1.5  # the client reports the password field's frame (secure_rects)
    field="$(at password-field)"
    ctl act "click $field" "press q" "press z" "press x" "press return" >"$LOG/act.json" 2>&1 || true
    sleep 0.5
    grep -E "safety|cmd |confirmation" "$LOG/client.log" || true
    expect_match "the click ran first, unasked" "$(grep 'cmd c_' "$LOG/client.log" | head -1)" "cmd c_[0-9]+ ok click $field "
    if [ "$answer" = no ]; then
      expect "one ask, then the rest stopped" "$(grep -c 'safety c_[0-9]* confirm: ' "$LOG/client.log" || true)" "1"
      expect "password typed" "$(value password-state)" "Password: 0 characters"
      expect "key lines that ran" "$(grep -c 'cmd c_[0-9]* ok press' "$LOG/client.log" || true)" "0"
    else
      expect "one ask per character key, none for return" "$(grep -c 'safety c_[0-9]* confirm: ' "$LOG/client.log" || true)" "3"
      expect "password typed" "$(value password-state)" "Password: 3 characters"
      expect "the keys ran, masked" "$(grep -o 'ok press [^ ]*' "$LOG/client.log" | tr '\n' ';')" \
        "ok press [key];ok press [key];ok press [key];ok press return;"
    fi
    expect "every ask, the count only" \
      "$(grep -o 'by --confirm policy: .*' "$LOG/client.log" | sort -u | tr '\n' ';')" \
      "by --confirm policy: type 1 character (into a password field);"
    expect "the search field untouched" "$(value search-field)" ""
    expect "a key in no log or data file" \
      "$(grep -rlE 'press (q|z|x)([^a-z]|$)|held: (q|z|x)|key (q|z|x)' "$LOG/client.log" "$LOG/brain.log" "$LOG/data" 2>/dev/null | wc -l | tr -d ' ')" "0"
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

# Requests typed as in the app, through skydive-agent connect --requests.
request() { printf '%s\n' "$1" >>"$REQ"; }
start_requests_client() {
  REQ="$LOG/requests.txt"
  : >"$REQ"
  start_client --requests "$REQ" "$@"
}
# Task endings in the client log so far, and waiting for the Nth.
endings() { grep -cE 'task [0-9]+ (done|stopped) ' "$LOG/client.log" || true; }
wait_endings() {
  tries=$(( ${2:-10} * 10 ))
  for _ in $(seq "$tries"); do
    [ "$(endings)" -ge "$1" ] && return 0
    sleep 0.1
  done
  echo "   (timed out waiting for task ending $1)"
  return 1
}
# How the task titled TITLE ended: "STATUS: REASON" (the last one by that title).
ending_of() { grep -F "\"$1\" ending=" "$LOG/client.log" | tail -1 | sed 's/.* ending=//; s/ routine offered.*//'; }
# The command lines the task titled TITLE ran (its lines sit between its
# `active` and its ending in the client log); the last such task.
lines_of() {
  awk -v t="\"$1\"" 'index($0, " active " t) { on = 1; buf = ""; next }
    on && index($0, t " ending=") { on = 0; last = buf; next }
    on && / cmd c_[0-9]+ (ok|FAIL) / { sub(/^.* cmd c_[0-9]+ /, ""); buf = buf $0 "\n" }
    END { printf "%s", (on ? buf : last) }' "$LOG/client.log"
}
DRY_OPEN='done: Dry Run, nothing was done (planned: open "FixtureApp"). Choose Background or Drive to act.'

scenario_phrases() {
  e2e_log phrases
  echo "== phrases: the ways to ask for an app, in Dry run"
  start_fixture
  front="$(frontmost)"
  before="$(fixture_events)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n---\n%s\n' 'open "FixtureApp"' 'done "Opened FixtureApp"' >"$SCRIPT"
  start_brain --decider fake
  start_requests_client --mode dry-run --once 60
  n=0
  for phrase in "open FixtureApp" "switch to FixtureApp" "can you open FixtureApp?" \
    "Could you open the FixtureApp app, please" "open up fixtureapp now"; do
    n=$((n + 1))
    request "$phrase"
    wait_endings "$n" || true
    expect_match "\"$phrase\": instant open with front" "$(lines_of "$phrase")" \
      '^ok open "[Ff]ixture[Aa]pp" +via=dry-run open=app front$'
    expect "\"$phrase\": ending" "$(ending_of "$phrase")" "$(printf '%s' "$DRY_OPEN" | sed "s/FixtureApp/$(lines_of "$phrase" | sed 's/^ok open "\([^"]*\)".*/\1/')/")"
  done
  # Not an instant command: the model plans it, and its open stays behind.
  request "launch FixtureApp"
  wait_endings $((n += 1)) || true
  expect "\"launch FixtureApp\": the model's lines" "$(lines_of "launch FixtureApp" | tr '\n' '|')" \
    'ok open "FixtureApp"  via=dry-run open=app|ok done "Opened FixtureApp"  via=noop |'
  expect "\"launch FixtureApp\": ending" "$(ending_of "launch FixtureApp")" \
    "done: Dry Run, nothing was done (planned: Opened FixtureApp). Choose Background or Drive to act."
  expect "\"launch FixtureApp\": no instant line" "$(grep -c 'task_start.*instant' "$LOG/brain.log" || true)" "0"
  # A misspelled name: the client finds no app, and says so with the code the
  # brain hands to a real model (session._hand_to_model). The scripted model
  # never takes it, so the request ends saying why.
  request "can you open Fixtrueapp"
  wait_endings $((n += 1)) || true
  expect "misspelled: the client's answer" "$(lines_of "can you open Fixtrueapp")" \
    'FAIL open "Fixtrueapp"  via=none error=open_not_found  front'
  expect "misspelled: ending" "$(ending_of "can you open Fixtrueapp")" \
    "error: “can you open Fixtrueapp” did not run: no app or folder by that name"
  expect "receipts (only the planned task has one)" "$(grep -c '^\[ *[0-9.]*\] receipt ' "$LOG/client.log" || true)" "1"
  expect "nothing posted" "$(grep -cE 'via=(pid-events|hid-events|ax-|workspace)' "$LOG/client.log" || true)" "0"
  expect "input events FixtureApp received" "$(fixture_events)" "$before"
  expect "FixtureApp opened nothing" "$(value opened-label)" "Nothing opened"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

scenario_queue() {
  e2e_log queue
  echo "== queue: a request while a task runs waits for it; a stop ends both"
  start_fixture
  front="$(frontmost)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n---\n%s\n' 'wait 2500' 'done "waited"' >"$SCRIPT"
  start_brain --decider fake
  start_requests_client --mode background --confirm yes --once 90
  request "wait a moment"
  wait_for "$LOG/client.log" 'task 1 active "wait a moment"' 5 || true
  # The waiting request's model reads the script when it starts, after the first.
  printf '%s\n---\n%s\n' "click $(at search-button)" 'done "searched"' >"$SCRIPT"
  sleep 0.5
  request "press search"
  wait_for "$LOG/client.log" 'task 2 queued "press search"' 5 || true
  expect "the second request waits" "$(grep -c 'task 2 queued "press search"' "$LOG/client.log" || true)" "1"
  expect "nothing of it ran yet" "$(value result-label)" "No search yet"
  wait_endings 2 15 || true
  first_end="$(log_ms 'task 1 done "wait a moment"')"
  second_start="$(log_ms 'task 2 active "press search"')"
  expect "the first ended" "$(ending_of "wait a moment")" "done: Waited"
  expect "the second started after the first ended" "$([ -n "$second_start" ] && [ "$second_start" -ge "$first_end" ] && echo yes || echo no)" "yes"
  expect "the second ended" "$(ending_of "press search")" "done: Searched"
  expect "and acted (an empty search)" "$(value result-label)" "Type something first"
  # Two more while a task runs, then a stop: the running task and both
  # waiting ones end, and none of them acts later.
  printf '%s\n---\n%s\n' 'wait 5000' 'done "should not get here"' >"$SCRIPT"
  request "wait again"
  wait_for "$LOG/client.log" 'task 3 active "wait again"' 5 || true
  printf '%s\n' "click $(at keys-button)" 'done "clicked"' >"$SCRIPT"
  request "press check keys"
  request "scroll down"
  wait_for "$LOG/client.log" 'task 5 queued "scroll down"' 5 || true
  sleep 0.3
  ctl stop >"$LOG/stop.json" 2>&1 || true
  wait_endings 5 5 || true
  sleep 3
  expect "the running task stopped" "$(ending_of "wait again")" "stopped: Stopped by you"
  expect "a waiting one: not started" "$(ending_of "press check keys")" "stopped: Not started: you stopped"
  expect "the other waiting one: not started" "$(ending_of "scroll down")" "stopped: Not started: you stopped"
  expect "lines after the stop" "$(awk '/task 3 stopped/ { on = 1 } on && / cmd c_[0-9]+ ok /' "$LOG/client.log" | wc -l | tr -d ' ')" "0"
  expect "keys untouched" "$(value keys-state)" "Not clicked"
  expect "scroll untouched" "$(value scroll-state)" "Top row: 0"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

scenario_routine() {
  e2e_log routine
  echo "== routine: save the routine a task offers, then run it without the model"
  start_fixture
  front="$(frontmost)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n' "click $(at search-button)" 'done "searched"' >"$SCRIPT"
  start_brain --decider fake --runs-dir "$LOG/data/runs"
  start_requests_client --mode background --confirm yes --once 90
  # The client sends its first element table just after its first frame. A
  # click planned before it (the first turn does not wait for a first table)
  # records a "plan" step instead of a press on the button.
  sleep 1
  request "press the search button"
  wait_endings 1 || true
  expect_match "the task offered a routine" "$(grep -F '"press the search button" ending=' "$LOG/client.log")" \
    'ending=done: Searched routine offered \(1 steps\) \[\{[^]]*\}\]$'
  expect "its step: a press on the Search button" \
    "$(grep -F '"press the search button" ending=' "$LOG/client.log" | sed 's/.* steps) //' | "$PY" -c 'import json, sys; print(json.dumps(json.load(sys.stdin), sort_keys=True))')" \
    '[{"action": "press", "label": "Search", "role": "AXButton"}]'
  request "@save-routine search now"
  wait_for "$LOG/client.log" 'routines.set \["search now"\]' 5 || true
  sleep 0.3
  # A different search term, typed by the harness: the replay must press the
  # button again, on this screen.
  "$CLIENT" act --mode background --app FixtureApp "click $("$CLIENT" locate --app FixtureApp --id search-field)" \
    'type "Ada"' >"$LOG/type.txt"
  expect "harness typed" "$(value search-field)" "Ada"
  printf '%s\n' 'done "the planner ran"' >"$SCRIPT"
  request "Run search now"
  wait_endings 2 || true
  expect_match "typed \"run NAME\": a press on the saved element" "$(lines_of "Run search now")" \
    '^ok press #[0-9]+ +via=ax-press id=search-button label=Search role=AXButton$'
  expect "and acted" "$(value result-label)" "Results for Ada"
  expect "ending" "$(ending_of "Run search now")" "done: Routine finished"
  "$CLIENT" act --mode background --app FixtureApp "click $("$CLIENT" locate --app FixtureApp --id search-field)" \
    "press cmd+a" 'type "Lin"' >"$LOG/type2.txt"
  request "@routine search now"
  wait_endings 3 || true
  expect_match "the Run button: a press on the saved element" "$(lines_of "run search now")" \
    '^ok press #[0-9]+ +via=ax-press id=search-button'
  expect "and acted" "$(value result-label)" "Results for Lin"
  expect "the model never ran for a replay" "$(grep -c 'the planner ran' "$LOG/client.log" || true)" "0"
  expect "planner turns in the run log (the first task only)" \
    "$(cat "$LOG"/data/runs/*.jsonl | grep -c '"type": "turn"' || true)" "1"
  # The Run button with a name that is not saved: refused, nothing runs.
  request "@routine no such routine"
  sleep 1
  expect "an unknown routine is refused" "$(grep 'error ' "$LOG/client.log" | tail -1 | sed 's/^\[[ 0-9.]*\] //')" \
    "error bad_event: No routine named “no such routine”."
  expect "no task for it" "$(grep -c 'task [0-9]* active "run no such routine"' "$LOG/client.log" || true)" "0"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

scenario_replay() {
  e2e_log replay
  echo "== replay: a History replay is a dry run, in a Background session"
  start_fixture
  front="$(frontmost)"
  SCRIPT="$LOG/script.txt"
  button="$(at search-button)"
  printf '%s\n---\n%s\n' "click $button" 'done "searched"' >"$SCRIPT"
  start_brain --decider fake
  start_requests_client --mode background --confirm yes --once 60
  before="$(fixture_events)"
  request "@replay press the search button"
  wait_endings 1 || true
  request "@replay type hello there"
  wait_endings 2 || true
  request "@replay run search now"
  wait_endings 3 || true
  expect "a planned replay: dry run" "$(lines_of "press the search button" | tr '\n' '|')" \
    "ok click $button  via=dry-run |ok done \"searched\"  via=noop |"
  expect "its ending" "$(ending_of "press the search button")" \
    "done: Dry Run, nothing was done (planned: searched). Choose Background or Drive to act."
  expect_match "its receipt says dry-run" "$(grep 'receipt 1 ' "$LOG/client.log")" '"mode":"dry-run"'
  expect "an instant replay: dry run" "$(lines_of "type hello there")" 'ok type "[typed text]"  via=dry-run '
  expect "its ending (typed text masked)" "$(ending_of "type hello there")" \
    'done: Dry Run, nothing was done (planned: type "[typed text]"). Choose Background or Drive to act.'
  expect_match "a replayed \"run NAME\" is planned, dry" "$(lines_of "run search now" | head -1)" ' via=dry-run $'
  expect "input events FixtureApp received" "$(fixture_events)" "$before"
  expect "search field" "$(value search-field)" ""
  expect "result label" "$(value result-label)" "No search yet"
  # The session's own mode is back: the same request typed now acts.
  request "press the search button"
  wait_endings 4 || true
  expect_match "typed after the replays: acts in Background" "$(lines_of "press the search button" | head -1)" \
    'via=ax-press id=search-button'
  expect "and the app changed (an empty search)" "$(value result-label)" "Type something first"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

scenario_receipts() {
  e2e_log receipts
  echo "== receipts: sent after the ending, typed text masked, nowhere at rest"
  start_fixture
  SCRIPT="$LOG/script.txt"
  secret="zq-secret-77"
  field="$(at search-field)"
  printf '%s\n' "click $field" "type \"$secret\"" 'press return' 'done "typed it"' >"$SCRIPT"
  start_brain --decider fake --runs-dir "$LOG/data/runs"
  start_requests_client --mode background --confirm yes --once 60
  request "fill in the search"
  wait_endings 1 || true
  sleep 0.5
  expect "typed" "$(value search-field)" "$secret"
  expect "searched" "$(value result-label)" "Results for $secret"
  receipt="$(grep 'receipt 1 ' "$LOG/client.log" | sed 's/^.* receipt 1 //')"
  expect "the receipt came after the ending" \
    "$([ "$(log_ms 'receipt 1 ')" -ge "$(log_ms 'task 1 done ')" ] && echo yes || echo no)" "yes"
  check_receipt() {
    "$PY" -c '
import json, sys
r = json.loads(sys.argv[1])
lines = [l["line"] for l in r["lines"]]
print(r["request"], "|", r["mode"], "|", r["status"], "|", r["reason"], "|", " / ".join(lines))
' "$1"
  }
  expect "the receipt" "$(check_receipt "$receipt")" \
    "fill in the search | background | done | Typed it | click $field / type \"[typed text]\" / press return / done \"typed it\""
  kept="$("$PY" -c '
import json, sys, glob
for p in glob.glob(sys.argv[1] + "/*.jsonl"):
    for row in open(p):
        e = json.loads(row)
        if e.get("type") == "receipt":
            print(json.dumps({k: e[k] for k in ("request", "mode", "status", "reason", "turns", "commands", "lines")}, sort_keys=True))
' "$LOG/data/runs")"
  sent="$("$PY" -c '
import json, sys
r = json.loads(sys.argv[1])
print(json.dumps({k: r[k] for k in ("request", "mode", "status", "reason", "turns", "commands", "lines")}, sort_keys=True))
' "$receipt")"
  expect "the run log keeps the same receipt" "$kept" "$sent"
  expect "the typed text in no log or data file" \
    "$(grep -rl "$secret" "$LOG/client.log" "$LOG/brain.log" "$LOG/fixture.log" "$LOG/data" 2>/dev/null | wc -l | tr -d ' ')" "0"
  e2e_cleanup
}

# The receipt of the newest planned task in the run log, as one JSON line.
last_receipt() {
  "$PY" -c '
import glob, json, sys
rows = [json.loads(r) for p in sorted(glob.glob(sys.argv[1] + "/*.jsonl")) for r in open(p)]
print(json.dumps([r for r in rows if r.get("type") == "receipt"][-1].get("pictures"), sort_keys=True))
' "$LOG/data/runs"
}
# The kept pictures: "NAME MODE WIDTHxHEIGHT", one per line.
kept_pictures() {
  "$PY" -c '
import os, stat, sys
from PIL import Image
d = sys.argv[1]
for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
    p = os.path.join(d, n)
    with Image.open(p) as im:
        print(n, oct(stat.S_IMODE(os.stat(p).st_mode)), "%dx%d" % im.size)
' "$LOG/data/receipt-pictures"
}

scenario_receipt_pictures() {
  e2e_log receipt-pictures
  echo "== receipt-pictures: before and after pictures of a Private task, kept on this machine (P-25)"
  # FixtureApp without its playground: no password field on screen.
  E2E_PLAYGROUND=0 start_fixture
  button="$(at search-button)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n' "click $button" 'done "searched"' >"$SCRIPT"
  start_brain --decider fake --runs-dir "$LOG/data/runs" --receipt-pictures=on
  start_requests_client --mode background --confirm yes --once 60
  sleep 1.5
  request "press the search button"
  wait_endings 1 15 || true
  sleep 0.5
  expect "the task ran" "$(ending_of "press the search button")" "done: Searched"
  pics="$(last_receipt)"
  echo "   (receipt pictures: $pics)"
  files="$(kept_pictures)"
  echo "$files" | sed 's/^/   (kept: /; s/$/)/'
  # The brain keeps pictures only for a client that declares secure_rects
  # (it reports password fields): without it the receipt has no pictures.
  expect "the receipt has pictures (skydive-agent declares secure_rects)" \
    "$([ "$pics" != null ] && [ -n "$pics" ] && echo yes || echo no)" "yes"
  expect "two pictures kept" "$(printf '%s\n' "$files" | grep -c '\.jpg ' || true)" "2"
  expect "each owner-only" "$(printf '%s\n' "$files" | awk '{print $2}' | sort -u)" "0o600"
  expect "the folder owner-only" "$(stat -f %Lp "$LOG/data/receipt-pictures")" "700"
  expect "at most 640 px wide" "$(printf '%s\n' "$files" | awk '{split($3, s, "x"); if (s[1] > 640) print "wide"}' | wc -l | tr -d ' ')" "0"
  expect "the run log's receipt names both" \
    "$("$PY" -c 'import json, sys; p = json.loads(sys.argv[1]); print(p["before"], p["after"], "not_kept" in p)' "$pics")" \
    "$(printf '%s\n' "$files" | awk '/-before\.jpg/ {b = $1} /-after\.jpg/ {a = $1} END {print b, a, "False"}')"
  expect_match "the client's receipt names them too" "$(grep 'receipt 1 ' "$LOG/client.log")" '"pictures":\{[^}]*-before\.jpg'
  e2e_cleanup

  e2e_log receipt-pictures-password
  echo "== receipt-pictures: a task that types into the password field keeps no picture"
  start_fixture  # the playground: its password field is on screen
  field="$(at password-field)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n' "click $field" 'type "hunter2"' 'done "typed it"' >"$SCRIPT"
  start_brain --decider fake --runs-dir "$LOG/data/runs" --receipt-pictures=on
  start_requests_client --mode background --confirm yes --once 60
  sleep 1.5
  request "fill in the password"
  wait_endings 1 15 || true
  sleep 0.5
  expect "typed after the yes" "$(value password-state)" "Password: 7 characters"
  pics="$(last_receipt)"
  echo "   (receipt pictures: $pics)"
  expect "no picture kept, and why" "$pics" \
    '{"after": null, "before": null, "not_kept": {"after": "a password field may be on screen", "before": "a password field may be on screen"}}'
  expect "no file" "$(kept_pictures | wc -l | tr -d ' ')" "0"
  expect "the password in no log or data file" \
    "$(grep -rl hunter2 "$LOG/client.log" "$LOG/brain.log" "$LOG/data" 2>/dev/null | wc -l | tr -d ' ')" "0"
  e2e_cleanup
}

# The window titles client.state carried, in order, one per line.
sent_titles() { sed -n 's/^.* client\.state window_title "\(.*\)" ([0-9]* characters)$/\1/p' "$LOG/client.log"; }
# Search FixtureApp for QUERY through the brain, then wait for its title in client.state.
search_for() {
  ctl act "click $(at search-field)" "press cmd+a" "type $1" "press return" >>"$LOG/act.json" 2>&1 || true
}

scenario_window_title() {
  e2e_log window-title
  echo "== window-title: client.state names FixtureApp's focused window (P-14), cleaned and capped"
  E2E_TITLE_FROM_SEARCH=1 start_fixture
  front="$(frontmost)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n' 'done "nothing to do"' >"$SCRIPT"  # act builds the brain's model too: the file must exist
  start_brain --decider fake --runs-dir "$LOG/data/runs"
  start_requests_client --mode background --confirm yes --once 90
  wait_for "$LOG/client.log" 'client\.state window_title "' 5 || true
  expect "the title sent" "$(sent_titles | tail -1)" "FixtureApp"
  sleep 1.2  # a title that changes is sent at most once a second
  search_for '"Ada Lovelace"'
  wait_for "$LOG/client.log" 'window_title "FixtureApp: Ada' 5 || true
  if [ "$(value result-label)" = "Results for Ada Lovelace" ] && ! sent_titles | grep -q 'FixtureApp: Ada'; then
    title_now="$("$CLIENT" ax --app FixtureApp --depth 1 2>/dev/null | head -2 | tr '\n' ' ')"
    echo "   (FixtureApp kept its title after the search: this FixtureApp.app predates FIXTURE_TITLE_FROM_SEARCH; rebuild it. AX: $title_now)"
    expect "the title sent" "$(sent_titles | tail -1)" "FixtureApp"
    e2e_cleanup
    return
  fi
  expect "a new title, sent on change" "$(sent_titles | tail -1)" "FixtureApp: Ada Lovelace"
  # The recipient check reads it: a send to Ada Lovelace, with no To field
  # on screen, matches on the window title (receipt evidence). The search
  # added result rows, so the Send button moved: locate it now.
  printf '%s\n' "click $(at send-button)" 'done "sent"' >"$SCRIPT"
  request "send a message to Ada Lovelace"
  wait_endings 1 15 || true
  expect_match "the recipient check matched on the title" \
    "$(grep 'receipt 1 ' "$LOG/client.log")" "window title 'FixtureApp: Ada Lovelace' matches 'Ada Lovelace'"
  sleep 1.2
  search_for '"Ada      Lovelace   again"'
  wait_for "$LOG/client.log" 'window_title "FixtureApp: Ada Lovelace again"' 5 || true
  expect "spaces collapsed" "$(sent_titles | tail -1)" "FixtureApp: Ada Lovelace again"
  sleep 1.2
  long="$("$PY" -c 'print("x" * 250)')"
  search_for "\"$long\""
  wait_for "$LOG/client.log" 'window_title "FixtureApp: xxx' 5 || true
  expect "capped at 200 characters" "$(grep 'window_title "FixtureApp: xxx' "$LOG/client.log" | tail -1 | sed 's/.*(\([0-9]*\) characters)$/\1/')" "200"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

# The brain's saved queue (P-30): its requests' words, one per line.
saved_queue() {
  [ -f "$LOG/data/queue-$PORT.json" ] || { echo "(no file)"; return; }
  "$PY" -c '
import json, sys
for r in json.load(open(sys.argv[1]))["requests"]:
    print(r["text"], "|", r["mode"])
' "$LOG/data/queue-$PORT.json"
}
# The id of the newest listed task titled TITLE.
task_id_of() { grep -F " \"$1\"" "$LOG/client.log" | grep -E 'task [0-9]+ ' | tail -1 | sed 's/.* task \([0-9]*\) .*/\1/'; }

scenario_queue_takeover() {
  e2e_log queue-takeover
  echo "== queue-takeover: a second client takes the saved queue once the first lets go (P-30)"
  start_fixture
  front="$(frontmost)"
  button="$(at search-button)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n' 'wait 5000' 'wait 5000' 'wait 5000' 'wait 5000' 'done "should not get here"' >"$SCRIPT"
  start_brain --decider fake
  start_requests_client --mode background --confirm yes --once 90 --queue-restore
  request "wait a long time"
  wait_for "$LOG/client.log" 'task 1 active "wait a long time"' 5 || true
  request "press the search button"
  request "scroll down"
  wait_for "$LOG/client.log" 'task 3 queued ' 5 || true
  sleep 0.5
  expect "saved" "$(saved_queue | tr '\n' ';')" "press the search button | None;scroll down | None;"
  # Restart this run's brain (by its pid); the first client goes with it.
  kill "$BRAINPID"
  for _ in $(seq 50); do
    kill -0 "$BRAINPID" 2>/dev/null || break
    sleep 0.1
  done
  BRAINPID=""
  stop_client
  mv "$LOG/client.log" "$LOG/client-before.log"
  mv "$LOG/brain.log" "$LOG/brain-before.log"
  printf '%s\n---\n%s\n' "click $button" 'done "searched"' >"$SCRIPT"
  start_brain --decider fake
  # Client A takes the saved queue.
  start_requests_client --mode background --confirm yes --once 90 --queue-restore
  wait_for "$LOG/client.log" 'queued "scroll down" paused' 5 || true
  expect "A got both back, paused" "$(grep -cE 'task [0-9]+ queued "(press the search button|scroll down)" paused' "$LOG/client.log" || true)" "2"
  a_pid=$CLIENTPID
  # Client B connects while A is still attached: it must not get them yet.
  REQB="$LOG/requests-b.txt"
  : >"$REQB"
  "$CLIENT" connect --brain "ws://127.0.0.1:$PORT" --target-app FixtureApp --capture app --requests "$REQB" \
    --mode background --confirm yes --once 60 --queue-restore >"$LOG/client-b.log" 2>&1 &
  b_pid=$!
  wait_for "$LOG/client-b.log" "frame seq=1 " 10 || true
  sleep 2
  expect "B gets nothing while A owns the queue" "$(grep -c ' queued ' "$LOG/client-b.log" || true)" "0"
  # A lets go (its own pid): B takes the saved queue, paused.
  kill "$a_pid"
  CLIENTPID=$b_pid  # e2e_cleanup stops B
  wait_for "$LOG/client-b.log" 'queued "scroll down" paused' 5 || true
  expect "B got both, paused" \
    "$(grep -E 'task [0-9]+ queued ' "$LOG/client-b.log" | sed 's/^.* task [0-9]* //' | sort -u | tr '\n' ';')" \
    'queued "press the search button" paused;queued "scroll down" paused;'
  sleep 3
  expect "nothing ran on its own" "$(grep -cE ' active |cmd c_' "$LOG/client-b.log" || true)" "0"
  id="$(grep -F ' "press the search button"' "$LOG/client-b.log" | grep -E 'task [0-9]+ ' | tail -1 | sed 's/.* task \([0-9]*\) .*/\1/')"
  printf '@activate %s\n' "$id" >>"$REQB"
  wait_for "$LOG/client-b.log" '"press the search button" ending=' 10 || true
  sleep 0.5
  expect "B started it" "$(grep -F '"press the search button" ending=' "$LOG/client-b.log" | tail -1 | sed 's/.* ending=//; s/ routine offered.*//')" "done: Searched"
  expect "and acted" "$(value result-label)" "Type something first"
  expect "B saves its queue now" "$(saved_queue | tr '\n' ';')" "scroll down | None;"
  ctl stop >"$LOG/stop.json" 2>&1 || true
  wait_for "$LOG/client-b.log" '"scroll down" ending=' 5 || true
  expect "a stop ends it" "$(grep -F '"scroll down" ending=' "$LOG/client-b.log" | tail -1 | sed 's/.* ending=//')" \
    "stopped: Not started: you stopped"
  expect "and clears the file" "$(saved_queue)" "(no file)"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

scenario_queue_restore() {
  e2e_log queue-restore
  echo "== queue-restore: waiting requests over a brain restart come back paused"
  start_fixture
  front="$(frontmost)"
  button="$(at search-button)"
  SCRIPT="$LOG/script.txt"
  printf '%s\n' 'wait 5000' 'wait 5000' 'wait 5000' 'wait 5000' 'done "should not get here"' >"$SCRIPT"
  start_brain --decider fake
  start_requests_client --mode background --confirm yes --once 60 --queue-restore
  request "wait a long time"
  wait_for "$LOG/client.log" 'task 1 active "wait a long time"' 5 || true
  request "press the search button"
  request "scroll down"
  request 'type "zq-typed-55"'
  wait_for "$LOG/client.log" 'task 4 queued ' 5 || true
  sleep 0.5
  expect "three wait" "$(grep -cE 'task [234] queued ' "$LOG/client.log" || true)" "3"
  expect "the file: the two without typed text" "$(saved_queue | tr '\n' ';')" \
    "press the search button | None;scroll down | None;"
  # Restart the brain: this run's own brain, by its pid.
  kill "$BRAINPID"
  for _ in $(seq 50); do
    kill -0 "$BRAINPID" 2>/dev/null || break
    sleep 0.1
  done
  BRAINPID=""
  wait_for "$LOG/client.log" 'disconnected' 5 || true
  stop_client
  mv "$LOG/client.log" "$LOG/client-before.log"
  mv "$LOG/brain.log" "$LOG/brain-before.log"
  expect "the file kept them over the restart" "$(saved_queue | tr '\n' ';')" \
    "press the search button | None;scroll down | None;"
  expect "owner-only" "$(stat -f %Lp "$LOG/data/queue-$PORT.json" 2>/dev/null)" "600"
  printf '%s\n---\n%s\n' "click $button" 'done "searched"' >"$SCRIPT"
  start_brain --decider fake
  start_requests_client --mode background --confirm yes --once 60 --queue-restore
  wait_for "$LOG/client.log" 'queued "scroll down" paused' 5 || true
  expect "both back, paused" "$(grep -E 'task [0-9]+ queued ' "$LOG/client.log" | sed 's/^.* task [0-9]* //' | sort -u | tr '\n' ';')" \
    'queued "press the search button" paused;queued "scroll down" paused;'
  expect "the typed request is not back" "$(grep -c 'zq-typed-55' "$LOG/client.log" || true)" "0"
  sleep 5
  expect "nothing ran on its own for 5 s" "$(grep -cE ' active |cmd c_' "$LOG/client.log" || true)" "0"
  request "@activate $(task_id_of "press the search button")"
  wait_endings 1 10 || true
  sleep 0.5
  expect "the started one ran" "$(ending_of "press the search button")" "done: Searched"
  expect "and acted" "$(value result-label)" "Type something first"
  expect "the other still waits, paused" "$(grep -F '"scroll down"' "$LOG/client.log" | tail -1 | sed 's/^.* task [0-9]* //')" \
    'queued "scroll down" paused'
  expect "nothing scrolled" "$(value scroll-state)" "Top row: 0"
  expect "the file: the one left" "$(saved_queue | tr '\n' ';')" "scroll down | None;"
  ctl stop >"$LOG/stop.json" 2>&1 || true
  wait_endings 2 5 || true
  expect "a stop ends it" "$(ending_of "scroll down")" "stopped: Not started: you stopped"
  expect "and clears the file" "$(saved_queue)" "(no file)"
  expect "the typed text in no log or data file" \
    "$(grep -rl zq-typed-55 "$LOG/brain-before.log" "$LOG/brain.log" "$LOG/fixture.log" "$LOG/data" 2>/dev/null | wc -l | tr -d ' ')" "0"
  expect "frontmost unchanged" "$(frontmost)" "$front"
  e2e_cleanup
}

# The newest frame the brain holds (control channel `observe`): its seq and
# a hash of its JPEG.
newest_frame() {
  SKYDIVE_PORT="$PORT" "$PY" -c '
import hashlib, sys
sys.path.insert(0, sys.argv[1])
import brain_ctl
v = brain_ctl.call("observe")["value"]
print(v["seq"], hashlib.sha256(v["jpeg"].encode()).hexdigest()[:16])
' "$MAC/scripts"
}

# Wait (up to 60 s) until the picture has not changed for SECONDS. Sets
# STILL (yes/no) and BEATS: how many frames came during that still stretch.
wait_still() {
  set -- "$1" $(newest_frame)
  want=$(( $1 * 1000 )) first=$2 pic=$3 since=$(now_ms) STILL=no BEATS=0
  for _ in $(seq 120); do
    sleep 0.5
    set -- "$want" $(newest_frame)
    if [ "$3" != "$pic" ]; then
      first=$2 pic=$3 since=$(now_ms)
    elif [ $(( $(now_ms) - since )) -ge "$want" ]; then
      STILL=yes BEATS=$(( $2 - first ))
      break
    fi
  done
  echo "   (the picture stood still for $(( want / 1000 )) s: $STILL, $BEATS frames meanwhile)"
}

scenario_idle() {
  e2e_log idle
  echo "== idle: requests after FixtureApp sat unchanged for over 10 s"
  start_fixture
  SCRIPT="$LOG/script.txt"
  printf '%s\n' 'done "looked"' >"$SCRIPT"
  start_brain --decider fake
  start_requests_client --mode dry-run --once 150
  wait_still 11
  expect "the picture stood still" "$STILL" "yes"
  # About one heartbeat a second keeps the feed alive (the brain gives up after 10 s).
  expect "heartbeats came meanwhile" "$([ "$BEATS" -ge 8 ] && echo yes || echo "no ($BEATS)")" "yes"
  request "open FixtureApp"
  wait_endings 1 15 || true
  expect "an instant request ran" "$(ending_of "open FixtureApp")" "$DRY_OPEN"
  wait_still 11
  asked="$(grep -c 'taking a new picture' "$LOG/client.log" || true)"
  request "look at the app"
  wait_endings 2 20 || true
  expect_match "a planned request ran" "$(ending_of "look at the app")" '^done: '
  # Pixels that did not change can still be a new capture (ScreenCaptureKit
  # sends one now and then): the brain asks for a new picture only when the
  # newest was captured over 2 s before (wire.PICTURE_FRESH_S).
  age="$(grep 'picture age' "$LOG/client.log" | tail -1 | sed 's/.*picture age \([0-9.]*\) s.*/\1/')"
  new="$([ "$(grep -c 'taking a new picture' "$LOG/client.log" || true)" -gt "$asked" ] && echo yes || echo no)"
  echo "   (the newest picture was captured $age s before the request)"
  case "$("$PY" -c 'import sys; a = float(sys.argv[1] or "nan"); print("old" if a > 2.3 else "fresh" if a < 1.7 else "edge")' "$age")" in
    old) expect "an old picture: the brain asked for a new one first" "$new" "yes" ;;
    fresh) expect "a fresh picture: no new one needed" "$new" "no" ;;
    *) echo "   (about 2 s old: either way is right)" ;;
  esac
  expect "nobody read a stopped screen" "$(grep -c 'stopped updating' "$LOG/client.log" "$LOG/brain.log" | awk -F: '{n += $2} END {print n}')" "0"
  e2e_cleanup
}

[ $# -gt 0 ] || set -- verbs dry-run never-touch secure secure-unknown secure-keys secure-batch speed open stop quit phrases queue routine replay receipts receipt-pictures queue-restore queue-takeover window-title idle
for s in "$@"; do
  case "$s" in
    verbs) scenario_verbs ;;
    dry-run) scenario_dry_run ;;
    never-touch) scenario_never_touch ;;
    secure) scenario_secure ;;
    secure-unknown) scenario_secure_unknown ;;
    secure-keys) scenario_secure_keys ;;
    secure-batch) scenario_secure_batch ;;
    speed) scenario_speed ;;
    open) scenario_open ;;
    stop) scenario_stop ;;
    quit) scenario_quit ;;
    phrases) scenario_phrases ;;
    queue) scenario_queue ;;
    routine) scenario_routine ;;
    replay) scenario_replay ;;
    receipts) scenario_receipts ;;
    receipt-pictures) scenario_receipt_pictures ;;
    window-title) scenario_window_title ;;
    queue-restore) scenario_queue_restore ;;
    queue-takeover) scenario_queue_takeover ;;
    idle) scenario_idle ;;
    *) echo "unknown scenario '$s'" >&2; exit 2 ;;
  esac
done
e2e_result
