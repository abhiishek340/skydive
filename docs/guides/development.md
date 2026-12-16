# Development guide

## Tools

| Tool | Version | Needed for |
|---|---|---|
| macOS | 14+ | The app; the engine also runs on Linux and Windows |
| Command Line Tools | `xcode-select --install` | Swift build and tests (Xcode is not needed) |
| Python | 3.11+ (3.12 recommended; 3.12–3.13 for on-device speech) | The engine |
| uv | recent | Fast virtual environments (pip also works) |
| Rust | 1.98.1 via rustup, with `clippy` and `rustfmt` | The Windows and Linux clients |

## First build

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest -q          # engine: offline, about 2,700 cases
macos/scripts/test.sh                  # Swift: SkyDiveCore, SkyDiveDesktop, SkyDiveApp tests
make test-clients                      # Rust: core, Windows and Linux crates
make app                               # macos/build/SkyDive.app with the engine from .venv
```

`make app-stable` signs with a self-signed local identity so macOS keeps granted permissions across rebuilds.

## Everyday commands

| Goal | Command |
|---|---|
| One engine test area | `.venv/bin/python -m pytest -q engine/tests/policy` |
| One Swift suite | `macos/scripts/test.sh --filter SessionAuthTests` |
| Protocol checks in all three languages | `make test-protocol` |
| Type-check the Windows and Linux backends from macOS | `make check-windows`, `make check-linux` |
| Lint and format | `uvx ruff@0.17.6 check .`, `uvx ruff@0.17.6 format .`, `cargo fmt --manifest-path native/Cargo.toml --all` |
| Everything CI runs | `make ci` |
| Safe demo without a key | `make demo` |
| Environment check | `make doctor` |
| Release bundle | `macos/scripts/bundle.sh` (release), `SKYDIVE_CONFIG=debug macos/scripts/bundle.sh` (debug) |

## Where to put things

- **Engine code** goes in the package that owns the concern (see
  [../architecture/overview.md](../architecture/overview.md)). Use absolute imports (`from skydive.models.providers
  import get_provider`).
- **Engine tests** go in the matching `engine/tests/<area>/` folder. Shared helpers go in `engine/tests/support/`
  and recorded inputs in `engine/tests/fixtures/`.
- **Swift code** goes in the module and feature folder that owns it (`SkyDiveCore/Safety`,
  `SkyDiveDesktop/Input`, `SkyDiveApp/Settings`, ...). `SkyDiveCore` stays free of AppKit and other system
  frameworks so it can be unit-tested.
- **Scripts** go in `tools/` (install, release, bench, ci). App-specific scripts live in `macos/scripts/`.

## Rules for changes

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). In short:
- tests stay offline;
- dry-run is the default;
- safety changes fail closed and come with tests;
- no vendor SDKs;
- exact dependency pins;
- protocol changes start in `spec/`;
- no secrets, no telemetry.

## Branches and commits

- Work on feature branches named `skydive/<milestone>-<topic>`; `skydive/develop` stays green.
- Commit messages say what changed and why, and name finding IDs (`S-04`) and plan tasks (`T2.1`).
- Record real test results in [../project/progress.md](../project/progress.md).

## Reviewing changes from the original project

This repository carries no upstream history or remote
([../project/decisions.md](../project/decisions.md), D-015). Review upstream pull requests in a separate scratch
clone, and bring changes in as described in D-006:
- **Their own commit:** where the change applies as is, it lands as the contributor's own commit;
- **Re-implemented:** otherwise it is re-implemented with `Co-authored-by:` credit.

Either way, the integration is listed in [../project/upstream-integrations.md](../project/upstream-integrations.md).

```bash
git clone https://github.com/walidboulanouar/freefall /tmp/freefall-upstream
git -C /tmp/freefall-upstream fetch origin '+refs/pull/*/head:refs/upstream-pr/*'
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| Permissions stop working after a rebuild | Ad-hoc signatures change every build: use `make app-stable` |
| The app cannot find its engine | Run `make app` from the repository root, then Retry; the log is `~/Library/Logs/SkyDive/brain.log` |
| `~/.skydive` refused as shared | `chmod 700 ~/.skydive` |
| "brain could not prove it is the one SkyDive started" | Another program holds port 8765; quit it, or restart it with `skydive serve` |
