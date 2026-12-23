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

Modes: dry-run (the default), background, guide (explain, point and draw;
the client refuses every acting command itself) and drive (needs the app's
consent flow, so the headless binaries refuse it).

These clients have no on-screen overlay yet: `point` and the four drawing
lines the brain sends them (`circle`, `arrow`, `highlight`, `clear`) are
checked and acknowledged, but nothing is shown. They cannot `open` apps or
`copy` pictures to the clipboard either; the brain never sends those lines to
them and tells the model to use the keyboard and pointer instead.

## Linux client

```
skydive-linux [--brain URL] [--text TEXT] [--mode dry-run|background|guide] [--private NAME|pid:N]
```

| Part | X11 | Wayland |
|---|---|---|
| Full screen (default) | root window, RandR monitors | ScreenCast portal, monitor source, PipeWire (`pipewire` feature) |
| Private mode (fail closed) | the target's own window pixmaps (Composite) on a black frame; windows by `_NET_WM_PID` plus /proc start time; a window shows only after Damage reports the app redrew all of it since its pixmap was made (first redirect, map, resize) | ScreenCast portal, window source (the compositor streams that one window) |
| Accessibility (Private mode only) | AT-SPI over zbus, only connections whose pid (and start time) is the target, checked again for every bus name met while walking; password text never read; full-screen runs never touch AT-SPI | same |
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
