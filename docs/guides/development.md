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
| Permissions lost after a rebuild | Ad-hoc signatures change each build: rebuild with `make app-stable` and grant the permissions once more; later `make app-stable` builds keep them |
| App cannot find its engine | Run `make app` from the repository root, then Retry. Log: `~/Library/Logs/SkyDive/brain.log` |
| `~/.skydive` refused as shared | `chmod 700 ~/.skydive` |
| "brain could not prove it is the one SkyDive started" | Another program holds port 8765: quit it, or restart it with `skydive serve` |
