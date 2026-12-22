# Contributing to SkyDive

SkyDive moves a real mouse and keyboard and sends screens to AI providers. Every change is judged first on whether
it keeps that safe.

## Set up

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest -q            # engine (offline)
macos/scripts/test.sh                    # Swift (Command Line Tools are enough)
make test-clients                        # Rust (rustup toolchain 1.98.1)
```

Layout and commands: [`docs/guides/development.md`](docs/guides/development.md). Design:
[`docs/architecture/overview.md`](docs/architecture/overview.md).

## Ground rules

1. **Offline tests.** No network, real capture or real input. Use fake providers and deciders,
   `httpx.MockTransport`, synthetic frames and `FixtureApp`.
2. **Dry-run is the default.** Input goes only through the executor, the safety gate and the kill switch.
3. **Safety changes fail closed.** Changes to the safety gate, Private mode, session auth or the protocol come with
   tests for the attack they close. Relaxing a check needs a decision in
   [`docs/project/decisions.md`](docs/project/decisions.md).
4. **No vendor SDKs.** Model adapters are thin `httpx` clients following `engine/skydive/models/providers/base.py`.
   Keys never appear in errors or logs.
5. **Exact pins.** New dependencies are pinned exactly and justified in the pull request.
6. **Protocol first.** Change `spec/skydive-protocol.v1.json`, then engine, Swift and Rust, then run
   `make test-protocol`.
7. **No secrets** in code, tests, fixtures or history. No telemetry.

## Adding things

- **Model provider:** a module in `engine/skydive/models/providers/` with `create(model, config)`, its alias in
  `VENDORS`, a key variable in `engine/skydive/system/config.py`, and a mocked streaming test in
  `engine/tests/models/`. OpenAI-compatible gateways reuse `openai_compatible.py` or a preset instead.
- **Decision backend:** implement `Decider` from `engine/skydive/models/deciders/base.py`, register it in that
  package's `__init__.py`, test with a mocked transport.
- **Client feature:** implement in `macos/` and, where it applies, `native/core`; advertise it as a capability in
  `session.create`.

## Pull requests

Run `make ci` (lint, format, protocol schema, all three test suites, security scans). Say what changed, why, and how
you tested it, including what you could not test.
