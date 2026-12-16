# Development guide

How to build, test and change SkyDive. Commands still use the inherited `freefall` names until milestone M1
renames them; this guide is updated in the same change.

## Prerequisites

| Tool | Version | Needed for |
|---|---|---|
| macOS | 14+ (tested on 27.0.1) | The native app; the brain also runs on Linux and Windows |
| Command Line Tools | `xcode-select --install` | Swift build and tests (Xcode not required) |
| Python | 3.11+ (3.12 recommended; 3.12–3.13 for on-device speech) | The brain |
| uv | any recent | Fast virtual environments (optional; pip works) |
| Rust | 1.98.1 via rustup, with `clippy`, `rustfmt` | Windows and Linux clients (`clients/`) |

## First setup

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest -p no:cacheprovider -q     # ~2.5K cases, offline
app/scripts/test.sh                                    # Swift: Core, Client, App test targets
```

`make app` builds the brain venv and `app/build/Freefall.app`. `make app-stable` signs with a local self-signed
identity so macOS keeps permissions across rebuilds.

## Repository map

| Path | What it is |
|---|---|
| `src/freefall/` | Python brain: planner loop, providers, decisions, safety gate, server, MCP, CLI |
| `app/` | macOS Swift package: `FreefallCore` (pure logic), `FreefallClient` (frameworks), `FreefallApp` (UI), `freefall-client` (headless), `FixtureApp` (test target app) |
| `clients/` | Rust workspace: `core`, `windows`, `linux` |
| `protocol/` | Wire contract (JSON Schema), checked by Python, Swift and Rust tests |
| `tests/` | Python tests (offline: fake providers, fake deciders, synthetic frames, loopback sockets) |
| `scripts/` | Install, DMG build/check, benchmarks, CI tooling (`scripts/ci/`) |
| `docs/audit`, `docs/architecture`, `docs/roadmap` | Engineering docs (start at `docs/audit/MASTER_AUDIT.md`) |
| `docs/` (other files) | Inherited product website (moves to `site/` in M1) |

Per-file descriptions: [audit/FILE_INVENTORY.md](audit/FILE_INVENTORY.md).

## Everyday commands

| Goal | Command |
|---|---|
| All Python tests | `.venv/bin/python -m pytest -p no:cacheprovider -q` |
| One test file | `.venv/bin/python -m pytest -p no:cacheprovider tests/test_gate_bypasses.py` |
| Swift tests | `app/scripts/test.sh` (use instead of bare `swift test` with only the CLT) |
| One Swift suite | `app/scripts/test.sh --filter ProtocolSpecTests` |
| Rust tests | `make test-clients` |
| Protocol in all three languages | `make test-protocol` |
| Lint and format (pinned) | `uvx ruff@0.17.6 check .` and `uvx ruff@0.17.6 format --check .` |
| Full merge gate | `make ci` (lint, schema, tests with coverage, Rust, Swift, security) |
| Safe demo, no key | `make demo` |
| Environment check | `make doctor` |

## Rules for changes

1. **Tests stay offline.** No network, no real input injection, no real capture. Use `providers/fake.py`,
   `decide/fake.py`, `httpx.MockTransport`, synthetic frames.
2. **Dry-run stays the default.** Anything that injects input goes through the executor, the safety gate and the
   kill switch.
3. **Safety changes fail closed.** A change to the gate, policy, Private mode or the protocol includes tests for
   the attack it closes and proves existing safety tests still pass. A change that relaxes a check needs a recorded
   decision in [roadmap/DECISIONS.md](roadmap/DECISIONS.md).
4. **No vendor SDKs.** Provider adapters use httpx and follow `providers/base.py`. Keys are never put into errors or
   logs.
5. **Exact pins** for any dependency, with the reason recorded in DECISIONS.md. No new runtime dependency in P0.
6. **Protocol first.** Change `protocol/freefall-protocol.v1.json` first, then the brain, Swift and Rust, then run
   `make test-protocol`.
7. **No secrets** in code, tests, fixtures or history.
8. **Upstream contributions** follow DECISIONS D-006 (cherry-pick, or re-implement with credit) and are listed in
   `docs/UPSTREAM_INTEGRATIONS.md`.

## Branches and commits

- Feature branches: `skydive/<milestone>-<topic>`. `main` stays green.
- Commit messages describe the change and its reason. Reference finding IDs (`S-04`, `B-P2`) and plan tasks
  (`T2.1`).
- Update [roadmap/PROGRESS.md](roadmap/PROGRESS.md) with real test results at the end of each milestone step.

## Working with upstream

This repository has no upstream remote or history (DECISIONS D-015). To review upstream PRs, use a separate
scratch clone outside this repository:

```bash
git clone https://github.com/walidboulanouar/freefall /tmp/freefall-upstream
git -C /tmp/freefall-upstream fetch origin '+refs/pull/*/head:refs/upstream-pr/*'
git -C /tmp/freefall-upstream log --oneline origin/main..refs/upstream-pr/417
```

## Troubleshooting

- **Permissions stop working after a rebuild:** ad-hoc signatures change on every build. Use `make app-stable`.
- **The app cannot find its brain:** run `make app` from the repository root, then Retry. The brain log is
  `~/Library/Logs/Freefall/brain.log`.
- **`~/.freefall` refused as shared:** `chmod 700 ~/.freefall`.
