# Contributing to SkyDive

SkyDive moves a real mouse and keyboard on people's computers and sends their screen to AI providers. Every change
is judged first on whether it keeps that safe.

## Set up

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest -q            # engine tests (offline)
macos/scripts/test.sh                    # Swift tests (Command Line Tools are enough)
make test-clients                        # Rust tests (rustup toolchain 1.98.1)
```

Where things live and how they fit together: [`docs/guides/development.md`](docs/guides/development.md) and
[`docs/architecture/overview.md`](docs/architecture/overview.md).

## Ground rules

1. **Offline tests.** No network, no real screen capture, no real input. Use the fake providers and deciders,
   `httpx.MockTransport`, synthetic frames and `FixtureApp`.
2. **Dry-run is the default.** Anything that injects input goes through the executor, the safety gate and the
   kill switch. Nothing else posts events.
3. **Safety changes fail closed.** A change to the safety gate, Private mode, session authentication or the
   protocol comes with tests for the attack it closes. Relaxing a check needs a written decision in
   [`docs/project/decisions.md`](docs/project/decisions.md).
4. **No vendor SDKs.** Model adapters are thin `httpx` clients following `engine/skydive/models/providers/base.py`.
   Keys never appear in errors or logs.
5. **Exact pins.** New dependencies are pinned to exact versions and justified in the pull request.
6. **Protocol first.** Change `spec/skydive-protocol.v1.json`, then the engine, Swift and Rust, then run
   `make test-protocol`.
7. **No secrets** in code, tests, fixtures or history. No telemetry of any kind.

## Adding things

- **A model provider:** a module in `engine/skydive/models/providers/` exposing `create(model, config)`, its alias
  in that package's `VENDORS`, a key variable in `engine/skydive/system/config.py`, and a mocked streaming test in
  `engine/tests/models/`. OpenAI-compatible gateways should reuse `openai_compatible.py` instead of a new module.
- **A decision backend:** implement the `Decider` protocol from `engine/skydive/models/deciders/base.py`, register
  it in that package's `__init__.py`, and test it with a mocked transport.
- **A client feature:** implement it in `macos/` and, where it applies, in `native/core`, and advertise it as a
  capability in `session.create`.

## Before you open a pull request

`make ci` runs everything CI runs: lint and format checks, the protocol schema, all three test suites, and the
security scans. Describe what you changed, why, and how you tested it, including anything you could not test.
