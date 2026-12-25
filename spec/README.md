# SkyDive protocol

`skydive-protocol.v1.json` is the client-brain wire contract as JSON Schema
(draft 2020-12). One WebSocket per session at `ws://127.0.0.1:8765/v1/session`.
Each text frame is one JSON envelope `{type, id, session, ts, data}` and
validates against the schema; binary frames carry media with a 13-byte header
(`x-media`).

## What the file holds

- `$defs/Envelope`: the envelope, the list of event types, and which `data`
  schema each type uses. Brain frames always carry `id`, `session` and `ts`.
- One `$defs` entry per payload, with `x-events` (the event names that use it),
  `x-direction` (`client-to-brain` or `brain-to-client`), `x-swift` (the
  Swift type) and `examples`.
- `x-media`, `x-modes` (`dry-run` is the default), `x-capabilities` and
  `x-observed-via`: the enumerations clients share.
- `x-client-errors`: every code a client puts before the `:` of a command
  result's `error`, with what it means. An error with no listed code (an OS
  failure such as "could not create the event", or a platform prefix such as
  `input:`, `x11:` or `at-spi:`) is a failure the brain does not recover from.
  `engine/tests/gateway/test_client_error_codes.py` checks the macOS, Windows
  and Linux sources and the brain's tables against this list.
- `x-draw`: drawing on screen (shapes, ink, the answer card): the lines, options,
  limits and user controls. The macOS client implements it; Windows and Linux
  are marked TODO there and do not send the `draw` capability yet.

Unknown fields are rejected (`additionalProperties: false`), so a field added
on one side and not here fails the tests.

## Who checks it

| Implementation | Test |
|---|---|
| Python brain | `engine/tests/gateway/test_protocol_spec.py`: the events the brain receives and emits match the spec, emitted keyword fields are known, every frame of a fake dry-run session validates, the media header and modes match |
| Swift client | `engine/tests/gateway/test_protocol_spec.py` reads `Protocol.swift` (events, fields, JSON types, what may be null); `ProtocolSpecTests.swift` decodes every example into the Swift types |
| Rust clients | `native/core/tests/spec.rs`: events, media header, modes, client payload keys, brain examples parse |
| Generated types | `engine/tests/gateway/test_wire_types.py`: `Wire.swift` and `wire.rs` are what the spec generates; `WireTypesTests.swift` and `native/core/tests/wire.rs`: every brain example round-trips through them, and every field a hand-written type keeps has the same value there |

`make test-protocol` runs them all.

## Command lines

`line-vectors.json` holds lines and what the Python grammar
(engine/skydive/control/grammar.py) makes of them: a command with its verb and
arguments, `reject` (a command written wrong) or `prose` (not a command). The
Swift parser (`Commands.swift`) and the Rust one (`native/core/src/lines.rs`)
must accept and refuse the same lines. A vector's `skip` names a client it does
not apply to, and why: the Rust clients get lines only after the brain cleaned
them and refuse prose like a wrong line; neither client implements every verb.

`tools/protocol/line_vectors.py` writes the file (`make line-vectors`): add a
line there, never in the JSON. `engine/tests/control/test_line_vectors.py` fails
when the file is stale, `LineVectorTests.swift` and `native/core/tests/line_vectors.rs`
run every vector through the client parsers.

## Lines that type

`secure-key-vectors.json` holds lines, keys already held, and whether the line
puts text into the focused field: the lines a client checks for a password
field right before it types (S-16). The brain's gate (`types_into_field`),
the macOS client (`Executor.entersText`) and the Windows and Linux clients
(`secure::enters_text`) must agree. It is written by hand:
`engine/tests/policy/test_secure_key_vectors.py`,
`SecureKeyVectorTests.swift` and `native/core/tests/secure_key_vectors.rs`
read it. Element lines are left out (each client checks the element it types
into on its own).

## Changing the protocol

1. Edit the schema first, with an example for any new payload.
2. Regenerate the brain-to-client types: `make wire-types` (tools/protocol/wire_types.py writes
   `macos/Sources/SkyDiveCore/Protocol/Wire.swift` and `native/core/src/wire.rs`; never edit them by hand).
3. Update the brain, the Swift client and `native/core/src/protocol.rs`.
4. `make test-protocol`. A new optional field keeps v1; removing or renaming a
   field, or changing what a field means, needs v2 at a new path.

## Rules every client keeps

- Dry-run is the default mode: plan every event, post nothing.
- A `computer.commands` line may carry `action` (T12.3): its verb, kind, the gate's
  categories and whether the user approved it. It describes the line; it never
  replaces it. A client parses and checks the line itself (floors, Guide refusals,
  never-touch apps) and goes by the line where the two disagree.
- Guide mode never acts: the client itself refuses every input-posting line
  (click, press, type, element lines) in a guide session, whatever the brain sends.
- `session.create.platform` (`macos`, `windows`, `linux`; absent: the brain
  assumes its own OS) tells the brain which keyboard to plan for: ctrl
  shortcuts on Windows and Linux, where `cmd` is the Windows or Super key.
- Full-screen capture is the default; Private mode binds to one app instance
  (pid plus start time) and fails closed (no window, no frame; a foreign frame
  or a reused pid stops capture for good).
- Accessibility reads only the bound target. Secure text fields and everything
  under them are never read or listed. Another app's name never goes to the
  brain (`client.state.frontmost_app` is the target's name or null).
- Each `client.state` is the client's whole state and replaces the one
  before: an optional field left out means none or unknown, never the earlier
  report's value. Clients send `frontmost_app` on every report, as null when
  there is no app to name; a report without it means the same as null.
  `drive_consent` is a setting: a report without it leaves consent as it was.
- `client.state.window_title` (optional, P-14) is the focused window's title of
  the target app (the frontmost app without one), cleaned and at most 200
  characters. A client never sends a never-touch app's title, nor in Private
  mode another app's; a report without it means there is none. The brain
  treats it as untrusted screen text: one more source for the pre-send
  recipient check, never one that outweighs an element row.
- Esc twice stops everything (`computer.input.nack` with scope `escape`). A client
  that draws clears its drawings on one Esc and says so (`draw.event` cleared).
- Drawings never post input and are never drawn over a password field.
- A client may list the password fields in a frame in `media.frame.meta`
  `secure_rects` (frame pixels, at most 32, never their values). The brain
  treats the list as untrusted; a click inside one makes typed text after it
  ask (CREDENTIALS). The Rust clients send none yet.
- Right before a `type` line types, and before a `press` or key `hold` that
  types a character (a character key or Space without Cmd or Control, held keys
  counted) or pastes (Cmd+V, Control+V), the macOS client checks the focused
  element (AXSecureTextField role or subrole; in Drive also secure keyboard
  input). If it is a password field and the line has no `secure_ok`, it refuses
  with `secure_field` and types nothing; the brain asks, as for a password field
  it knew of (`type 1 character (into a password field)`, `paste the clipboard
  (into a password field)`), and sends the line again with `secure_ok` after a
  yes (or at once with confirmations off). Return, Tab, Escape, arrows, a lone
  modifier and other shortcuts are not checked. The Windows and Linux clients
  check the same lines (`native/core/src/secure.rs`): Windows asks UI
  Automation for `IsPassword` on the focused element (Drive: the system's
  focus; Background: the target's focus window, and the system's focus when
  it is in the target); Linux looks for a focused `ROLE_PASSWORD_TEXT` node in
  the bound target's AT-SPI tree. Where the check cannot run (a Linux
  full-screen session, which reads no AT-SPI tree; no focused element found)
  the line goes through and the client's local log says why: a refusal there
  would claim a password field nobody saw. `type #N` is not checked by them:
  they put its text into that element, never into the focused one. Which
  lines count is pinned by `secure-key-vectors.json` (below).
- An `open` line with `front: true` (an open the user asked for directly,
  including one the model finishes after the name matched no app) brings what
  it opened forward, in Background as in Drive. Without it a Background open
  never takes focus. Refusals run first, and dry-run opens nothing.
- An `open` line for an http or https link with `same_tab: true` (the task
  already opened a link) shows the page in the tab that earlier link opened,
  so one task leaves one tab. The macOS client does so only when the link
  opens in the same browser process as the task's earlier link and no key is
  held: it sends Cmd+L to that process, sets the focused address bar's value
  through accessibility, sends Forward Delete (dropping an autocomplete
  suggestion) and Return once the value reads back as the link. When any step
  fails, and in clients that do not know the flag, the link opens as usual. Refusals run first, and dry-run opens nothing.
- `input.text.append` with `replay: true` (History's Replay as Dry Run) runs
  as a dry run for that task only; the session keeps its mode.
- Never-touch apps (`session.created.never_touch`, capability `never_touch`): a
  client that declares the capability streams nothing until `session.created`,
  blacks out those apps' windows in every frame and refuses any input that would
  land on one (`never_touch`). The brain refuses a whole-screen session from a
  client without the capability while the user's list is set, and a Private
  session on a listed app. The macOS client, the Windows client and the Linux
  client on X11 declare it; the Linux client on Wayland cannot list windows
  and does not.
- `open` (capability `open`): the macOS app always opens apps, folders and
  links; a Windows or Linux client gets `open` lines only when it declares
  the capability (it has a launcher). It refuses a never-touch app
  (`never_touch`), SkyDive itself (`own_window`) and, in Private mode,
  anything but the target (`off_target_app`) before launching; a name with
  no single match is `open_not_found`, a link outside http, https and mailto
  `open_scheme_refused` or `open_invalid_url`. A Windows drive path
  (`C:\Users`) is a folder name, not a one-letter scheme.
- `secure_rects` (capability `secure_rects`): the client reads the password
  fields for every frame it sends and lists them in `media.frame.meta`
  `secure_rects` (frames only, never values). With the user's
  `receipt_pictures` setting on, the brain then keeps the screen before a
  task's first action and after its last as small pictures on its own
  machine, in a Private (`capture: "app"`) session only, and skips any frame
  a report names a field in (on that frame or one after it). A whole-screen
  session keeps none, and its receipt says why. A client without the
  capability gets no pictures kept. The
  pictures' bytes never go to a client: `task.receipt` names them by id
  (`ReceiptPictures`: a file name in the brain's
  `data_dir/receipt-pictures`, and why one was not kept), only to a client
  with this capability. The macOS app reads the files itself on the same
  Mac, only by an id of that pattern and never through a link. The macOS
  client declares it when it captures and Accessibility is on; it reads the
  shared app, else the frontmost app, so a password field in another visible
  window is not reported. The Windows and Linux clients do not declare it.
- `ax.elements.screen` (capability): in a whole-screen session (`capture:
  "screen"`) without a target app, the client sends `ax.elements` tables of
  the frontmost app and names it (`app`, `bundle_id`, `pid`). It never reads
  a never-touch app or itself (then the table has no `app` and no elements),
  lists only elements on the frame and not hidden by another app's window,
  and drops every earlier table when another app comes to the front, so a
  `#N` written against the old app fails as `stale_target`. The brain takes
  such tables only from a client that declares the capability, refuses one
  that names a never-touch app, refuses an element line written against an
  earlier app's table, and shows the app's name with the table. The macOS
  client declares it when it captures and Accessibility is on; the Windows
  and Linux clients do not.
- Accessibility (macOS): without it the macOS client can read no element,
  focus or password field, so it declares none of `ax.query`, `ax.elements`,
  `ax.elements.screen` and `secure_rects`, sends no `ax.elements` table (not
  even an empty one) and no `client.state` `ax_focus`. When Accessibility
  comes or goes after `session.create`, the app opens a new session (after
  the running task), since capabilities are read only from `session.create`.
  For a macOS session without `ax.elements` (whole screen or target app) the
  brain starts each planned task with one note saying Accessibility is off;
  Windows and Linux sessions never get it.
- A client without UI denies every `confirm.request`.
- While a task runs, a client sends a frame at least every second or two (an
  unchanged screen too). With no new frame for 10 s the brain stops the task
  ("the screen stopped updating") instead of acting on an old picture. A command
  not acknowledged within 30 s, or a confirmation not answered within its
  `countdown_s`, counts as not run and stops the task with that reason.
- The brain listens on loopback only unless the user opts into a remote brain
  (`--allow-remote`, which makes authentication mandatory).
- Session authentication (`session.create.auth`, `session.created.auth`): a client
  that knows the run's token (from the brain's stdin when the client started it, else
  `~/.skydive/session-<port>.token`) sends a proof and streams nothing, and acts on
  nothing, until the brain's proof checks out (engine/skydive/gateway/auth.py,
  macos/Sources/SkyDiveCore/Protocol/SessionAuth.swift, native/core/src/auth.rs).
  Every brain requires it; `--allow-unauthenticated` (loopback only) is for clients
  that cannot authenticate yet.

## Saved routines

A client that owns local routines advertises `routines` in `session.create`.
Wait for `session.created.routines == true` before sending `routines.set`.
That message replaces the named plans in this session only. An empty list
clears them. Registration never starts a task or reads another client's files.

In Private mode, the last `task.updated` for a successful, user-started
planner task can include a `routine` candidate. Offer it for review before
saving. A done status alone is insufficient. Each step names a role and
label, or explicitly returns control to the planner. A search step references
a one-based word in the original request. No element numbers, coordinates,
field values or raw typing commands belong in a routine. A single left click
can become a press on the named element under it. For other gestures the
element, when known, is only a hint for the planner.

The user can type or say `run <name>` in the same target app. An explicit Run
button sets `input.text.append.routine_only` to reject a missing routine
instead of treating the stale name as a new request. A unique,
enabled target in the current table goes through normal safety checks,
confirmation and client acknowledgment. An unresolved step passes the
original request and progress to the configured planner. A denial, a stop
or an uncertain acknowledgment ends the run. Guide never acts. Clients
without this capability keep the ordinary task flow.
