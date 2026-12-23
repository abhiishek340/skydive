# SkyDive clients for Windows and Linux

Rust workspace with three crates:

| Crate | Path | Role |
|---|---|---|
| `skydive-client-core` | `core/` | OS-neutral client: protocol types, command lines, coordinate mapping, safety (mode gate, Esc-Esc, takeover), Private-mode guard, element tables, the frame change gate (only changed frames and a 1 s heartbeat are encoded and sent, with `changed_rect`), the session state machine and fake backends for tests |
| `skydive-windows` | `windows/` | Windows backends: Windows.Graphics.Capture, UI Automation, `SendInput` and per-window messages, low-level hooks; MSI packaging |
| `skydive-linux` | `linux/` | Linux backends: X11 (capture, XTest, XInput2), AT-SPI, the ScreenCast/RemoteDesktop/GlobalShortcuts portals and optional PipeWire; AppImage packaging |

The macOS client is the Swift package in `../macos/`. All clients speak `../spec/skydive-protocol.v1.json`.

```
make test-clients       # every Rust test, plus end-to-end runs against the real brain with the fake model
make test-windows       # Windows crate only
make check-windows      # type-check the real Windows backends from any OS (needs the msvc target in rustup)
make test-linux         # Linux crate only
make check-linux        # type-check the Linux backends for x86_64 Linux from any OS (rustup target)
make e2e-linux          # Linux only: real backends against Xvfb, at-spi2-core and GTK windows
make appimage-linux     # Linux x86_64 only: AppImage with the bundled brain (never published)
make build-clients      # release binaries
```

The Windows client's real backends, its fixture app, end-to-end test and MSI
packaging: `windows/README.md`.

Every test runs on any OS: the OS seams (`core/src/backend.rs`: capture,
accessibility, input, process identity) have fakes (`core/src/fakes.rs`) that
never capture the real screen or touch the real pointer or keyboard. The
end-to-end tests start the brain with the scripted fake model
(`scripts/fake_brain.py`, loopback only, no key) when `SKYDIVE_PYTHON` points
at a Python with the brain installed; `make test-clients` sets it.

Try a client against a local brain, with the fakes:

```
cargo run --manifest-path native/Cargo.toml -p skydive-linux -- --fake --text "show me a dry run"
```

## Command line

Both binaries share one command line (`core/src/runner.rs`; the help text,
status lines, hints and exit codes are in `core/src/cli.rs`). `--help` prints
all of it.

```
skydive-linux | skydive-windows [--text TEXT] [--mode MODE] [--private APP | --all-displays] [OPTIONS]
```

| Flag | Default | What it does |
|---|---|---|
| `--text TEXT` | none: only check the connection | the request |
| `--mode MODE` | `dry-run` | `dry-run` plans and acts on nothing; `background` acts on the `--private` app only (it needs one); `guide` explains and points, never acts; `drive` is refused (it needs the app's consent flow) |
| `--private APP` | the full screen | share only APP's windows. Windows: the executable name (`notepad`). Linux: a process, WM_CLASS or AT-SPI name, or `pid:N` |
| `--all-displays` | display 1 only | share every display in one picture, as they are arranged (full screen only; not with `--private`) |
| `--seconds N` | 30 | give up when the task has not ended after N seconds |
| `--brain URL` | `ws://127.0.0.1:8765/v1/session` | the brain's address; loopback only |
| `--token-file PATH` | the token the brain publishes in `~/.skydive/session-PORT.token` | the brain's session token |
| `-v`, `--verbose` | off | also print each step, the brain's labels and local notes |
| `--fake` | off | fake screen, accessibility and input: nothing is captured or touched |
| `-h`, `--help`; `-V`, `--version` | | print and exit 0 |

`--flag=value` works too. A typical run prints short status lines on stdout:

```
connecting to the brain at ws://127.0.0.1:8765/v1/session
connected to skydive/0.1 (session s_d332…): dry-run mode, sharing the full screen
task 1 active: show me a dry run
say: This is a dry run. I plan every click and key, and post nothing.
done: Dry Run, nothing was done (planned: dry run finished, nothing was sent to your apps). Choose Background or Drive to act.
```

A dry run that planned actions ends `done: Dry Run, nothing was done
(planned: …)`; a guide run, `done: Guide mode, nothing was done (planned: …)`.
When the model needs an answer from you, the last
line is `asked: <question> (answer with a new --text request)`, exit 0.
A confirmation the brain asks for is declined (the command line cannot ask
you) and says so. Errors go to stderr as two lines, what happened and what
to do:

```
error: brain closed the session: authentication failed: wrong session proof
hint: the token does not belong to this brain run: drop --token-file to use the one it published, or restart the brain
```

Output is plain text without colour codes, so `NO_COLOR`, pipes and log files
need nothing special; a closed stdout (`| head`) does not fail the run.

Exit codes (`cli::Exit`):

| Code | Meaning |
|---|---|
| 0 | the task is done, or the connection check passed |
| 1 | the task did not finish: the brain stopped it, or --seconds ran out |
| 2 | bad arguments or configuration, including an unsupported mode |
| 3 | no brain: not running, no session token, no answer, or gone mid-run |
| 4 | the brain refused the session (wrong token, never-touch app, old version) |
| 5 | this machine cannot do it: capture, accessibility or input setup failed |
| 130 | stopped: Esc twice (Wayland: stop shortcut), Ctrl-C, SIGTERM or SIGHUP |

Stopping: Esc twice (Wayland: the bound stop shortcut), Ctrl-C, SIGTERM or
closing the terminal stop everything: queued commands never run, held keys
and buttons are released, and the brain is told (`computer.input.nack`,
scope `escape`). The last line says which: `stopped: you pressed Esc twice`,
`stopped: you pressed Ctrl-C`, `stopped: the terminal closed` (SIGHUP, the
Windows console closing) or `stopped: asked to stop` (SIGTERM, Windows logoff
or shutdown). Ctrl-C before or while connecting ends the same way (exit
130, and the request is never sent). A second Ctrl-C exits at once. When
`--seconds` runs out the brain is told the same way.

The brain restarting mid-run ends the run with exit 3 after held input is
released; the client does not reconnect, because the task lived in the old
brain run and a new run has a new session token. Run the request again once
the brain is back. A brain that stops reading for 10 s (a write blocks) ends
the run the same way instead of hanging it. A long run keeps no per-frame or
per-command state: the runner prints and drops results, replies and notes as
they arrive, and the session keeps a fixed number of recent frames and
element tables.

The brain's per-app policy (`[app_policy.<App>]`) and never-touch list see
the app by its name: the session reports the `--private` app by the name
the client gives it, not as typed (the executable's file stem on Windows, so
`--private Notepad.exe` or a full path is `notepad`; on Linux its process
name, or the executable's file name when the kernel cut the process name at
15 bytes, also for a WM_CLASS, an AT-SPI name or `pid:N`). The brain applies
an entry to it when the entry names the app as `--private` would
(`Notepad.exe` and `notepad` both name notepad.exe). In full screen the
client reports the app in front the same way in `client.state`, when it
changes, read at most twice a second: on Windows the foreground window's
process (a Store app's frame counts as the app), on Linux X11 the active
window's (`_NET_ACTIVE_WINDOW`). On Wayland nothing says which app is in
front, so no app is reported and no per-app policy applies in full screen.
In Private mode only the shared app's name is ever sent (null while another
app is in front). Neither has run on a real Windows or Linux desktop.

Never-touch apps (P-08, `core/src/never_touch.rs`): the Windows client and
the Linux client on X11 list every top-level window, so they declare the
`never_touch` capability, get the user's list in `session.created` and the
brain accepts their whole-screen sessions while the list is set. As on macOS:

- Nothing is captured or sent before `session.created`.
- Every frame goes out with the listed apps' windows painted black, before
  the change gate samples it and before it is encoded, in full screen and in
  Private mode. The black-out follows the stacking order: where an opaque
  window of another app lies above a listed one, that window shows (less a
  border of 8 points, for rounded corners and edges). A window that may be
  translucent hides nothing: on Windows a layered window, on X11 a 32-bit
  visual or a `_NET_WM_WINDOW_OPACITY` below full. The window list is read
  before and after each grab; a listed window that moved meanwhile drops the
  frame. A list the client cannot read sends no frame.
- A press, release, scroll or drop at a point over a listed window (its
  blacked-out part, or where it is the topmost window taking clicks: a
  click-through overlay above it does not count), keys while a listed window
  has the keyboard focus (Drive), and any input or element action on a listed
  bound app are refused with `never_touch`. A press without a point acts
  where the pointer is; when that is unknown it is refused. Dry run refuses
  what the real run would.
- A window belongs to an app by its process (Windows: the exe stem and
  image path; X11: `_NET_WM_PID`'s comm and executable file name, then
  WM_CLASS), and to a listed app also when it is that app's dialog (Windows
  `GW_OWNER`, X11 `WM_TRANSIENT_FOR`) or, on Windows, a Store app frame
  showing it. An entry lists an app when it names it as the brain matches
  (whole words, an id only itself) or as `--private` would
  (spec/app-name-vectors.json: `KeePass.exe` lists KeePass).
- Windows: EnumWindows (z-order), DWM extended frame bounds, GetWindow
  (GW_OWNER), the foreground window for keys. X11: the root's children
  (QueryTree) for the stacking, `_NET_CLIENT_LIST_STACKING` (else
  `_NET_CLIENT_LIST`) for the managed windows plus override-redirect ones,
  each frame's geometry, the X input focus for keys.
- Wayland: no protocol or portal lets a client list other apps' windows or
  their stacking, so the Wayland session does not declare `never_touch`;
  the brain refuses its whole-screen sessions while the list is set
  (Private mode still works, unless the shared app is listed).

Limits: the window list and the pixels are read at different moments (the
Windows capture hands over its latest frame), so a listed window moving
during a grab can show where neither listing had it; DWM blur-behind and
acrylic count as opaque (what they show beneath is a heavy blur); X11 shaped
windows count as their bounding box; a Windows process whose image cannot be
read has no name and is never listed. None of this has run on a real
Windows or Linux desktop: the rules are tested with fakes and stand-in
window lists, the backends are type-checked for both targets.

All displays in one frame (P-08, `core/src/displays.rs`, the port of the
macOS composer, T7.5): with `--all-displays` and two or more displays, each
frame shows every display as they are arranged, black where no display is.

- The frame is the displays' bounding box (negative origins included),
  scaled by one factor: the least dense display's scale, and smaller when
  the long edge would pass 2560 pixels. Each display's own picture is
  box-averaged into its rectangle; rectangles are rounded at their edges,
  so displays that touch meet with no seam.
- `media.frame.meta` says so as the spec defines: `displays` (each display's
  rectangle, the pointer's marked when the OS says where it is), `region`
  (the bounding box in global points) and `display` (the pointer's display).
- A frame pixel maps back through the display whose rectangle holds it, so a
  point by a seam stays on its display; a pixel in the black between
  displays is refused (`bad_command: point on no display`).
- Never-touch windows are blacked out over the composed frame, display by
  display at each display's scale, so a window across a seam is hidden on
  both sides.
- The displays are read before every frame: one unplugged, added or moved
  is laid out as it is now (the next frame is all change), a line read from
  a frame whose arrangement changed since is `stale_target`, and a display
  that cannot be read, or is no longer where the layout has it, drops that
  frame. Down to one display, frames are ordinary one-display frames again.
- Windows: one Windows.Graphics.Capture item per monitor (Windows draws its
  border around each). X11: each RandR monitor read from the root window.
  Wayland: the portal shares one display, so the client sends that one, as
  without the flag. Private mode never shows every display.

None of this has run on a real multi-monitor Windows or X11 desktop: it is
tested with fake displays and against the real brain with the fake model,
and the backends are type-checked for both targets.

Modes: dry-run (the default), background, guide (explain, point and draw;
the client refuses every acting command itself) and drive (needs the app's
consent flow, so the headless binaries refuse it).

`point X Y`, `point #N` and the four drawing lines the brain sends them
(`circle`, `arrow`, `highlight`, `clear`) are drawn on an overlay
(core/src/overlay.rs) and acknowledged via `overlay`, but only where the
session's frames never show it: on Windows, layered click-through windows
that never activate, excluded from capture with `WDA_EXCLUDEFROMCAPTURE`
(read back; without it, Private mode only); on Linux, override-redirect ARGB
windows with an empty input shape, on X11 with a compositing manager and in
Private mode only (the full-screen root capture would show them). Elsewhere
nothing is shown and they are acknowledged via `noop`, which the brain reads
as "no overlay". A point's label is not drawn. Neither client declares
`draw` or `draw.visible`. Never run on a real Windows or X11 desktop yet
(backlog B-R5). They cannot `copy` pictures to the clipboard: the brain
never sends that line to them.

`open` (an app, a folder or a link) works on both. The client declares the
`open` capability, so the brain sends `open` lines and the planner prompt
offers them. Names resolve as on macOS (core/src/open.rs): a path is only a
folder; "X folder" is a folder and "X app" an app; an exact app name wins,
then a well-known folder (Downloads, Documents, Music), then the one app
whose name words start with what was said (at least 3 letters). An
ambiguous or unknown name is `open_not_found`, and the brain hands the
request to the model. Links are http, https and mailto only. Before anything
launches, the client refuses SkyDive itself (`own_window`) and, in Private
mode, anything but the shared app (`off_target_app`). The brain refuses an
`open` of a never-touch app by name; a client that declares `never_touch`
(below) also refuses one by what the name resolved to. Dry-run resolves and
reports the kind only.

| | Windows | Linux |
|---|---|---|
| Apps | Start Menu shortcuts (ProgramData, then AppData), Notepad, Calculator, Paint, File Explorer and Task Manager from System32, App Paths (HKCU, then HKLM) | `.desktop` files in the XDG data dirs (Name, GenericName, Exec, desktop id); NoDisplay and Hidden skipped |
| Folders | known folders (SHGetKnownFolderPath) | XDG user dirs (`~/.config/user-dirs.dirs`) |
| Launch | ShellExecuteExW, `open` verb, no parameters | `gtk-launch <id>`, else Exec's argv with field codes removed; `xdg-open` for folders and links; never a shell |
| Bring forward | Drive or a user's own open: AllowSetForegroundWindow, SW_SHOWNORMAL | the desktop decides |
| Background, not forward | SW_SHOWNOACTIVATE (an app may ignore it, a running one may still come forward) | no activation token passed; many desktops focus the new window anyway |

Not resolved yet: Microsoft Store apps with no Start Menu shortcut or App
Paths entry on Windows, and Flatpak or Snap apps whose `.desktop` files sit
outside the XDG data dirs on Linux. `open` was tested with fakes here, not on
a real Windows or Linux desktop.

## Linux client

```
skydive-linux [--text TEXT] [--mode dry-run|background|guide] [--private NAME|pid:N] [OPTIONS]
```

The flags, output and exit codes are under [Command line](#command-line).

| Part | X11 | Wayland |
|---|---|---|
| Full screen (default) | root window, RandR monitors | ScreenCast portal, monitor source, PipeWire (`pipewire` feature) |
| Private mode (fail closed) | the target's own window pixmaps (Composite) on a black frame; windows by `_NET_WM_PID` plus /proc start time; a window shows only after Damage reports the app redrew all of it since its pixmap was made (first redirect, map, resize) | ScreenCast portal, window source (the compositor streams that one window) |
| Accessibility (Private mode only) | AT-SPI over zbus, only connections whose pid (and start time) is the target, checked again for every bus name met while walking; password text never read; full-screen runs never touch AT-SPI | same |
| Password-field check (S-16) | right before Drive keys that type or paste go out: a focused `ROLE_PASSWORD_TEXT` node in the target's tree refuses the line with `secure_field` unless it carries `secure_ok`; in a full-screen run (no AT-SPI) the check cannot run, the line goes through and the log says so once. Background posts no keys, so a key or text line there fails with the Background refusal before the check (no password question whose yes could not type) | same |
| Background mode | AT-SPI Action (a press-like action only, never "action 0"), EditableText, Component.GrabFocus; pointer and keyboard untouched; coordinate input refused | same |
| Drive mode | XTest (refused while the user holds a modifier) | RemoteDesktop portal |
| Esc twice | XInput2 raw events; XTest input is tagged as the agent's | GlobalShortcuts portal stop shortcut (default Super+Esc), stops everything at once; counts only when the compositor reports the keys it bound |

Background mode needs a working stop monitor: without one (no XInput2, or a
stop shortcut the compositor did not bind) only dry-run and guide run.
Portal calls time out (10 s for a call, 120 s for a dialog answer).

`--private NAME` matches /proc comm, the executable name, X11 WM_CLASS or the
AT-SPI application name; two running instances are refused (use `pid:N`).
The client sends `platform: "linux"` in session.create (the core derives it
from the client name).

What has run where:

- macOS: every pure part (pixels and JPEG, window ownership, paint tracking,
  the AT-SPI walk over a scripted bus, key maps, XInput2 mapping, portal
  parsing, target resolution, the stop-monitor rule) is unit-tested;
  `make check-linux` type-checks and clippy-checks all Linux code except the
  `pipewire` module.
- Real Linux (Ubuntu 24.04, Xvfb, throwaway machine): `scripts/e2e.sh`
  passes, and `pw.rs` type-checks against libpipewire. The Wayland portals
  at runtime have not run; the AppImage script has run there (see the PR).
- Wayland Private mode: the portal does not say which process owns the
  window the user picked, so the binding is the user's pick in the dialog.

The AppImage script remaps build paths in the binary (`--remap-path-prefix`),
drops pip's `direct_url.json`, and fails if the home or repo path appears in
the client, the brain or its metadata.

Dependencies are pinned exactly in `Cargo.toml` and fixed with checksums in
`Cargo.lock`; build with `--locked`. Add one only pinned, with a reason.
Linux: `x11rb` 0.14.0, `zbus` 5.13.2 (pure Rust), `jpeg-encoder` 0.6.1 (pure
Rust, all OSes), `pipewire` 0.10.1 (optional, needs libpipewire-0.3 and clang).
