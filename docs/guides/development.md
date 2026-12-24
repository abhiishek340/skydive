# Development guide

## Tools

| Tool | Version | For |
|---|---|---|
| macOS | 14+ | The app (the engine also runs on Linux and Windows) |
| Command Line Tools | `xcode-select --install` | Swift build and tests (Xcode not needed) |
| Python | 3.11+ (3.12 recommended; 3.12–3.13 for on-device speech) | The engine |
| uv | recent | Virtual environments (pip also works) |
| Rust | 1.98.1 via rustup, with `clippy` and `rustfmt` | Windows and Linux clients |

## First build

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest -q          # engine, offline
macos/scripts/test.sh                  # Swift: SkyDiveCore, SkyDiveDesktop, SkyDiveApp
make test-clients                      # Rust: core, Windows, Linux
make app                               # macos/build/SkyDive.app with the engine from .venv
```

`make app-stable` signs with a local identity so macOS keeps permissions across rebuilds.

## Commands

| Goal | Command |
|---|---|
| One engine test area | `.venv/bin/python -m pytest -q engine/tests/policy` |
| One Swift suite | `macos/scripts/test.sh --filter SessionAuthTests` |
| Protocol checks, all three languages | `make test-protocol` |
| Type-check Windows/Linux backends from macOS | `make check-windows`, `make check-linux` |
| macOS end to end against FixtureApp (Background input of every kind, Guide, Dry run, never touch, password field, Stop, app quits) | `make e2e-macos`, or one scenario: `E2E_PORT=8797 macos/scripts/e2e_fixture.sh stop` |
| Format and safe lint fixes | `make fmt` |
| Everything CI runs | `make ci` |
| Safe demo, no key | `make demo` |
| Environment check | `make doctor` |
| Engine on `ws://127.0.0.1:8765` | `make brain` |
| App bundle | `macos/scripts/bundle.sh` (release), `SKYDIVE_CONFIG=debug macos/scripts/bundle.sh` (debug) |
| Disk image with the engine inside | `make dmg`, then `make dmg-check` |
| All targets | `make help` |

## Layout

```text
engine/skydive/
  agent/        planner runtime and prompts
  gateway/      WebSocket hub, sessions, dispatch, session auth, routine replay
  policy/       safety gate, kill switch, redaction, privacy rules
  control/      command grammar, quick commands, drawing, link rules, input backends
  perception/   capture, change gate, frame ring, element tables
  models/       planner providers, deciders, model catalog, agent accounts
  voice/        VAD, utterances, cloud and on-device speech-to-text
  live/         realtime agent and backends
  pointer/      optional pointer lane
  storage/      tasks, routines, per-app notes
  system/       configuration, platforms, clock, telemetry, updates
  interfaces/   CLI, MCP server, Live benchmark
engine/tests/   grouped like the package, plus support/ and fixtures/
macos/          Swift package: SkyDiveCore, SkyDiveDesktop, SkyDiveApp, skydive-agent, FixtureApp
native/         Rust workspace: core, windows, linux
spec/           protocol schema shared by all three languages
tools/          install, release, bench, CI and docs scripts
docs/           guides, architecture, project plans
```

## Where to put things

- **Engine code:** the package that owns the concern ([../architecture/overview.md](../architecture/overview.md)).
  Absolute imports (`from skydive.models.providers import get_provider`).
- **Engine tests:** the matching `engine/tests/<area>/`. Shared helpers in `engine/tests/support/`, recorded inputs
  in `engine/tests/fixtures/`.
- **Swift code:** the module and feature folder that owns it (`SkyDiveCore/Safety`, `SkyDiveDesktop/Input`,
  `SkyDiveApp/Settings`, ...). `SkyDiveCore` stays free of AppKit and other system frameworks so it is unit-testable.
- **Scripts:** `tools/` (install, release, bench, ci, docs). App scripts in `macos/scripts/`.

## Rules for changes

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md): offline tests, dry-run default, safety changes fail closed with tests,
no vendor SDKs, exact pins, protocol changes start in `spec/`, no secrets, no telemetry.

## Branches and commits

- Feature branches: `skydive/<milestone>-<topic>`. `skydive/develop` stays green.
- Commit messages say what changed and why, and name finding IDs (`S-04`) and plan tasks (`T2.1`).
- Record real test results in [../project/progress.md](../project/progress.md).

## Upstream contributions

This repository carries no upstream history or remote ([../project/decisions.md](../project/decisions.md), D-015).
Review upstream pull requests in a separate scratch clone and bring changes in per D-006:
- **Applies as is:** lands as the contributor's own commit.
- **Otherwise:** re-implemented with `Co-authored-by:` credit.

Either way, credit it in [`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md).

```bash
git clone https://github.com/walidboulanouar/freefall /tmp/freefall-upstream
git -C /tmp/freefall-upstream fetch origin '+refs/pull/*/head:refs/upstream-pr/*'
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| Permissions lost after a rebuild | Ad-hoc signatures change each build: see [When a rebuild drops Accessibility](#when-a-rebuild-drops-accessibility) |
| App cannot find its engine | Run `make app` from the repository root, then Retry. Log: `~/Library/Logs/SkyDive/brain.log` |
| `~/.skydive` refused as shared | `chmod 700 ~/.skydive` |
| "brain could not prove it is the one SkyDive started" | Another program holds port 8765: quit it, or restart it with `skydive serve` |

### When a rebuild drops Accessibility

macOS ties Accessibility (and Screen Recording) to the app's signature. A
self-signed or ad-hoc build gets a new one each time, so the rebuilt
SkyDive.app can lose the permission while System Settings still shows
SkyDive as on. Without it SkyDive can't read buttons, fields or what has
focus in other apps: the agent works from pixels and asks before every Return.

How you can tell:

- The popover shows "SkyDive can't read other apps. Turn on Accessibility for SkyDive".
- Each task starts with the note "Accessibility is off for SkyDive, so it can't see buttons or what has focus and will ask more; turn it on in System Settings."
- The run log's `client_hello` lists no `ax.elements`.

To fix it:

1. Click **Open Settings…** on the notice. It opens System Settings > Privacy & Security > Accessibility.
2. If SkyDive is in the list, select it and remove it with **−**: that entry belongs to the old build. Turning it off and on again isn't enough.
3. Add the new build with **+** (`macos/build/SkyDive.app`), or click **Open Settings…** again so macOS lists it, then turn it on.
4. Do the same for Screen Recording if the popover asks for it. Input Monitoring is only needed for Esc twice to stop Background tasks. macOS may ask you to quit and reopen SkyDive for Screen Recording.
5. Wait a few seconds. The notice goes, and SkyDive opens a new session (after the running task, if there is one), so the brain gets element tables again.

If the list still looks wrong, reset SkyDive's entry and grant it again:
`tccutil reset Accessibility ai.skydive.app`.

To stop this happening, build with `make app-stable`. It signs with a local identity, so later builds keep the permissions you granted.
