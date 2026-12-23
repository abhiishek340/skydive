# SkyDive for Windows

The Windows client: the shared Rust core (`../core`) plus real Windows
backends. One binary, `skydive-windows`, talks to the brain over the loopback
WebSocket like the macOS app does.

```
skydive-windows [--text "..."] [--mode dry-run|background|guide] [--private APP] [OPTIONS]
skydive-windows --fake ...      # fake backends, any OS: nothing captured or touched
skydive-windows --help          # every flag with its default, exit codes, examples
```

Dry-run is the default. Full screen is the default capture scope; `--private
APP` (the executable name, e.g. `notepad`) binds the session to the topmost
running instance of that app (pid plus process creation time). The client
prints what it shares before the first frame, and Windows draws its yellow
capture border around it while the run lasts. Esc twice or Ctrl-C stops
everything.

Status lines (connecting, connected, each task state, replies, the ending)
go to stdout; errors go to stderr with a `hint:` line saying what to do. The
flags, the output and the exit codes (0 done, 1 task did not finish, 2 bad
arguments, 3 no brain, 4 refused, 5 setup failed, 130 stopped) are
shared with the Linux client: see [Command line](../README.md#command-line).

If every build script fails on Windows with `LNK1104: cannot open file
...build_script_build-*.exe`, the checkout path is too long: files under
`native\target` add about 130 characters, and the linker cannot open paths
over 260. Clone to a shorter path, or point Cargo at a short folder for the
session:

```powershell
$env:CARGO_TARGET_DIR = "C:\ft"
```

## What each part does

| Part | Windows API | Decisions (tested on any OS) |
|---|---|---|
| Process identity, window list | `OpenProcess` + `GetProcessTimes` (exited processes refused), `EnumWindows`, `IsWindowVisible`, `IsIconic`, `DWMWA_CLOAKED`, `DWMWA_EXTENDED_FRAME_BOUNDS` | `winlist.rs` |
| Capture, full screen | Windows.Graphics.Capture monitor item, D3D11 staging readback, WIC JPEG; the monitor layout is read again for every frame, and a monitor that moved, resized or went away gets a new stream (upstream #748) | `frame.rs` (crop, downscale to 1920 wide, `changed_displays`) |
| Capture, all displays (`--all-displays`) | one monitor item per monitor, each read whole and handed to the session, which lays them out, composes, blacks out never-touch windows and samples the frame; WIC JPEG at the composed size | core `displays.rs`; `frame.rs` (`monitor_bounds`, `from_image`) |
| Capture, Private mode | one capture item per top-level window of the target, composited on black; no window or a failed window capture means no frame; `Frame.owner` is the target | `frame.rs` (composite), `winlist.rs` (paint order) |
| Accessibility | `IUIAutomation`, `ElementFromHandleBuildCache` on the target's windows, one cache request (control view, subtree) | `uia.rs` (`to_ax`, rect mapping, re-locating an element) |
| Secure fields | `IsPassword` cached; the value is never in the cache request and is read afterwards for plain fields only, never for a password field or under one; a password field is never acted on by element | `uia.rs` (`reads_value`, `plan_act`) |
| Password-field check (S-16) | right before a `type` line, or keys that type or paste, go out without `secure_ok`: `GetFocusedElement` (Drive: any app; Background: only when it is the target's) and, in Background, `ElementFromHandle` on the target's focus window, where the keys are posted; `CurrentIsPassword` true (or unreadable) refuses with `secure_field`. In Background, while the target is not in front, a password field inside a browser or other windowless UI is not seen (only a classic password control with its own window is) | `uia.rs` (`focused_field`), core `secure.rs` |
| Act, background | `InvokePattern`, `TogglePattern`, `SelectionItemPattern`, `ExpandCollapsePattern`, `ValuePattern.SetValue`, `SetFocus`; raw lines as messages posted to the target's own windows (`WindowFromPoint` checked against the target; keys go to the target thread's focus window, or, when Windows reports none because the app is in the background, its caret window, active window, then topmost window). The pointer never moves. Shortcuts with modifiers need drive mode. | `uia.rs` (`plan_act`), `background.rs`, `winlist.rs` (`first_window`) |
| Act, drive | `SendInput`, every record tagged `EVENT_TAG` in `dwExtraInfo`; refused while the user holds left or right Shift, Ctrl, Alt or Win (keys the agent holds itself are left out); in Private mode every point and press must be on the target's window and keys go out only while it is in front; punctuation through `VkKeyScanExW` on the foreground layout | `keys.rs` (`drive`, `modifier_guard`, `require_on_target`) |
| Held keys and buttons | what the agent holds (`hold control`, `hold mouse`) is tracked and let go of on Esc twice, takeover, `release all`, a `SendInput` that Windows cuts short (including a character left half typed) and exit; `computer.input.nack` lists what was released | core `plan::Held`, `Input::release_all`; `keys.rs` |
| Esc twice, takeover | `WH_KEYBOARD_LL` and `WH_MOUSE_LL` on their own thread, never swallowing input; the session polls them between brain messages and before every command; if the hook loop fails (`GetMessageW` returns -1) the session stops as if Esc was pressed twice | `hooks.rs`, core `safety.rs`, `session.rs` (`poll_user`) |

Esc twice stops the session in every mode. Takeover (user input interrupting
the agent) applies while commands run or the agent holds a key or button,
and not in background or guide mode, as in the macOS app: the rest of the
batch never runs and held keys are let go.

A UIA action can bring the target's window to the front even in background
mode (upstream #747). The session compares the foreground window before and
after each element action; once one took the foreground, takeover is on for
the rest of the run, because the user's keys may now land in the target. A
`SetFocus` that the foreground app blocked is read back and refused as
`ax_focus_failed`. Both are tested with fakes and type-checked; neither has
run on a real Windows desktop yet.

Esc twice may not reach SkyDive while a window running as administrator
has focus: Windows does not pass input meant for an elevated window to a
non-elevated process's hooks. Click a normal window first, or close the
terminal running `skydive-windows`. The client says so before the first frame.

Drive mode needs a consent UI the headless binary does not have, so
`skydive-windows` refuses `--mode drive` today (TODO in
`native/core/src/runner.rs`). The drive fixes above are tested with fakes on
any OS and, on the Windows runner, by `tests/e2e_windows.rs`; none has run on
a real desktop yet.

The session sends `platform: "windows"` in `session.create`, so the brain plans
ctrl shortcuts (`cmd` is the Windows key there), the safety gate confirms
Shift+Delete and checks other combos for risk, and typed text goes through
the Windows shell deny rules.

Coordinates: the client is per-monitor DPI aware (v2), so global points are
physical pixels and every display reports scale 1. Full-screen capture uses
the primary monitor (display 1), or every monitor in one frame with
`--all-displays` (mixed DPI needs nothing more: every monitor is in the same
physical-pixel space). At startup, `--private APP` picks the monitor
showing the largest part of the app's topmost visible window. It stays on
that monitor for the session. If you move the app to another monitor, start
a new session there.

## Tests

```
make test-windows      # every decision above, on any OS
make check-windows     # the real backends type-check for x86_64-pc-windows-msvc, warnings denied
make test-clients      # plus the real brain: tests/brain_platform.rs checks ctrl is planned for this client
```

`tests/e2e_windows.rs` runs on a real Windows desktop only (the
`windows-latest` CI job sets `SKYDIVE_WINDOWS_E2E=1`): it starts the brain
with a scripted fake model and the fixture app (`src/bin/fixture.rs`: a Name
field, a Password field holding a known secret, a button), binds to the
fixture in Private mode, types into the field and presses the button through
UI Automation, and checks that the fixture saw the press, the secret never
appeared in any tree, every read and frame was the fixture's, a full-screen
frame is a JPEG of the primary display, and the hooks turn the user's Esc
twice into a stop while ignoring the agent's own tagged Esc.

## What has never run on real Windows

Everything under `src/win/`, the fixture app and `tests/e2e_windows.rs` have
only been type-checked (`make check-windows`); there was no Windows machine
and the `windows-latest` CI job is waiting on GitHub Actions billing. The
first run there is the real test of: capture (monitor and per-window, the
first-frame wait, resize handling), the WIC JPEG settings, the UIA cache
request and pattern calls, posted background messages, SendInput, the hooks,
the fixture's element numbering, and the MSI. The OS-neutral modules listed
above are fully tested on macOS.

## Packaging

`packaging/build-msi.ps1` builds `SkyDive-<version>-x64.msi` (WiX 5, pinned):
the release client in `bin\` (added to PATH), a standalone CPython in
`brain\python\` checked against the SHA-256 you pass, the brain's dependencies
as wheels from PyPI checked against `tools/release/brain-lock.txt`
(`--require-hashes`, the Windows part of the DMG's lock) and
`tools/release/brain-lock-windows.txt` (pywin32, which `mcp` needs on
Windows and the DMG never installs), the brain itself
installed offline from a clean copy of this checkout, and
`skydive-brain.cmd` to start it on loopback. No path of the build machine
ships: the client is built with `--remap-path-prefix` for the checkout and
the cargo home, pip installs with `--no-compile`, `direct_url.json` and the
`Scripts\` launchers are removed, byte-code is compiled once with
`python -B -m compileall -f -s <stage> -p brain\python --invalidation-mode unchecked-hash`,
the brain runs with `-B`, and the build fails if any staged file still names
the checkout, the stage folder or the cargo home. It builds a file; it does
not sign, upload or publish. The `windows-msi` CI job runs it when the
`SKYDIVE_PY_URL` and `SKYDIVE_PY_SHA256` repository variables are set.
The archive must be one `tools/release/runtime-licenses.json` covers
(CPython 3.12.16, python-build-standalone 20261124, `install_only` or
`install_only_stripped`): the build fetches the same build's full archive
for the runtime's licence texts (`THIRD_PARTY_LICENSES-python-runtime.txt`),
which needs `zstd` on PATH, and stops on any other archive.

```
pwsh native/windows/packaging/build-msi.ps1 -PythonUrl <install_only archive URL> -PythonSha256 <hex>
```
