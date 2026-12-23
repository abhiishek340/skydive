# SkyDive: one-word entry points. Everything stays inside this folder (.venv, macos/build).
PY := .venv/bin/python
CLI := $(PY) -m skydive.interfaces.cli

.PHONY: app app-debug app-stable brain-only open brain doctor demo dmg dmg-check test test-python test-swift test-swift-tsan clean help

help:
	@echo "make app         Python brain + SkyDive.app in one go (tools/install/source-install.sh)"
	@echo "make app-debug   same, with a faster debug build of the app"
	@echo "make app-stable  same, signed with a local identity so rebuilds keep macOS permissions"
	@echo "make open        open macos/build/SkyDive.app"
	@echo "make doctor      check permissions, keys and models, with fixes in plain words"
	@echo "make demo        safe dry run in the terminal with the scripted demo model (no key)"
	@echo "make brain       run the brain on ws://127.0.0.1:8765 (the app starts one by itself)"
	@echo "make dmg         dist/SkyDive.dmg with the brain inside (tools/release/build-dmg.sh)"
	@echo "make dmg-check   mount it and prove the app runs its bundled brain (tools/release/check-dmg.sh)"
	@echo "make bench-speed end of speech to feedback, first action and written answer, offline (tools/bench/bench_speed.py)"
	@echo "make test        Python tests and Swift tests"
	@echo "make test-all    brain, macOS, Windows and Linux clients, protocol (native/README.md)"
	@echo "make check-windows  type-check the real Windows backends from any OS (rustup target add x86_64-pc-windows-msvc)"
	@echo "make check-linux type-check the Linux client for x86_64 Linux from any OS (rustup target)"
	@echo "make ci          the merge gate: lint, schema, tests with coverage, Rust, Swift, security (what CI runs)"
	@echo "make fmt         format Python (ruff) and Rust (cargo fmt), and apply safe lint fixes"
	@echo "make clean       remove .venv and build output"

app:
	tools/install/source-install.sh

app-debug:
	tools/install/source-install.sh --debug

app-stable:
	SKYDIVE_LOCAL_SIGN=1 tools/install/source-install.sh

brain-only:
	tools/install/source-install.sh --brain

open:
	open macos/build/SkyDive.app

$(PY):
	tools/install/source-install.sh --brain

brain: $(PY)
	$(CLI) serve

doctor: $(PY)
	$(CLI) doctor

demo: $(PY)
	$(CLI) run --provider fake:demo --decider local --text "show me a dry run"

dmg:
	tools/release/build-dmg.sh

dmg-check:
	tools/release/check-dmg.sh

test: test-python test-swift

test-python: $(PY)
	$(PY) -m pip install --quiet --disable-pip-version-check -e '.[dev]' 2>/dev/null || uv pip install --quiet --python $(PY) -e '.[dev]'
	$(PY) -m pytest -p no:cacheprovider

test-swift:
	macos/scripts/test.sh

# Thread Sanitizer (B-M4): any data race fails the run. One test at a time:
# run in parallel, the sanitizer's own lock deadlocked with SwiftUI's first
# ImageRenderer in DrawClientTests. Builds in its own folder.
test-swift-tsan:
	TSAN_OPTIONS=halt_on_error=1 macos/scripts/test.sh --sanitize=thread --scratch-path .build-tsan --no-parallel

clean:
	rm -rf .venv macos/build macos/.build macos/.build-tsan build/dmg dist

# ---------------------------------------------------------------- monorepo parts (native/README.md)
# These targets never write the installed app's brain path: `make venv` builds
# .venv for tests only.
CLIENTS := native/Cargo.toml

.PHONY: venv wire-types line-vectors test-all test-brain test-protocol test-clients test-windows check-windows test-linux test-macos build-clients check-linux e2e-linux e2e-macos appimage-linux

# The Windows backends type-check from any OS: `rustup target add
# x86_64-pc-windows-msvc` for the pinned toolchain first (no linker needed).
RUST_TOOLCHAIN := 1.98.1
WINDOWS_TARGET := x86_64-pc-windows-msvc

# The Linux client's real backends compile only for Linux. check-linux
# type-checks them for x86_64 Linux from macOS or Windows with the pinned
# toolchain from rustup (no linker, no C libraries). The pipewire feature
# needs libpipewire, so it is built on Linux only (e2e-linux, appimage-linux).
RUSTUP ?= $(shell command -v rustup 2>/dev/null || echo /opt/homebrew/opt/rustup/bin/rustup)
LINUX_TARGET := x86_64-unknown-linux-gnu

venv:
	@if [ ! -x $(PY) ]; then if command -v uv >/dev/null 2>&1; then uv venv --quiet --python ">=3.11" .venv; else python3 -m venv .venv; fi; fi
	@if command -v uv >/dev/null 2>&1; then uv pip install --quiet --python $(PY) -e '.[dev]'; else $(PY) -m pip install --quiet --disable-pip-version-check -e '.[dev]'; fi

test-all: test-brain test-macos test-clients

test-brain: venv
	$(PY) -m pytest -p no:cacheprovider

# Regenerate the Swift and Rust brain-to-client types from the spec (T12.2).
wire-types:
	python3 tools/protocol/wire_types.py

# Regenerate spec/line-vectors.json from the Python grammar.
line-vectors: venv
	$(PY) tools/protocol/line_vectors.py

test-protocol: venv
	$(PY) tools/protocol/wire_types.py --check
	$(PY) tools/protocol/line_vectors.py --check
	$(PY) -m pytest -p no:cacheprovider engine/tests/gateway/test_protocol_spec.py engine/tests/gateway/test_wire_types.py \
		engine/tests/control/test_line_vectors.py
	macos/scripts/test.sh --filter 'ProtocolSpecTests|WireTypesTests|LineVectorTests'
	cargo test --locked --manifest-path $(CLIENTS) -p skydive-client-core --test spec --test wire --test line_vectors

test-clients: venv
	SKYDIVE_PYTHON=$(abspath $(PY)) cargo test --locked --manifest-path $(CLIENTS)

test-windows:
	cargo test --locked --manifest-path $(CLIENTS) -p skydive-windows

# The toolchain's own cargo and rustc, so a Homebrew Rust earlier on PATH is not used.
check-windows:
	RUSTFLAGS="-D warnings" RUSTC="$$(rustup which --toolchain $(RUST_TOOLCHAIN) rustc)" \
		"$$(rustup which --toolchain $(RUST_TOOLCHAIN) cargo)" check --locked --manifest-path $(CLIENTS) \
		--workspace --all-targets --target $(WINDOWS_TARGET)

test-linux:
	cargo test --locked --manifest-path $(CLIENTS) -p skydive-linux

check-linux:
	$(RUSTUP) toolchain install $(RUST_TOOLCHAIN) --profile minimal --target $(LINUX_TARGET) --no-self-update
	RUSTC="$$($(RUSTUP) which rustc --toolchain $(RUST_TOOLCHAIN))" CARGO_TARGET_DIR=native/target/linux-check \
		"$$($(RUSTUP) which cargo --toolchain $(RUST_TOOLCHAIN))" check --locked --manifest-path $(CLIENTS) \
		-p skydive-linux -p skydive-client-core --target $(LINUX_TARGET) --tests

# Linux only: Xvfb, at-spi2-core and the GTK fixture (native/linux/scripts/e2e.sh).
e2e-linux: venv
	SKYDIVE_PYTHON=$(abspath $(PY)) native/linux/scripts/e2e.sh

# macOS only: a real brain (scripted model, its own port) with skydive-agent
# and FixtureApp in Background, Guide and Dry run (macos/scripts/e2e_*.sh).
# Needs macos/build/FixtureApp.app (SKYDIVE_CONFIG=debug macos/scripts/bundle.sh).
# Input goes to that FixtureApp only, by pid: the pointer never moves.
e2e-macos: venv
	swift build --package-path macos --product skydive-agent
	PYTHON=$(abspath $(PY)) macos/scripts/e2e_background.sh
	PYTHON=$(abspath $(PY)) macos/scripts/e2e_guide.sh
	PYTHON=$(abspath $(PY)) macos/scripts/e2e_fixture.sh

# Linux x86_64 only: builds .scratch/appimage/SkyDive-x86_64.AppImage. Never publishes.
appimage-linux:
	native/linux/packaging/build-appimage.sh

test-macos:
	macos/scripts/test.sh

build-clients:
	cargo build --locked --release --manifest-path $(CLIENTS)

# ---------------------------------------------------------------- CI gate (CONTRIBUTING.md: The merge gate)
# `make ci` runs what CI runs, in this order, and stops at the first problem.
# Each CI job runs one of the ci-* targets below (Windows jobs run the same
# pytest and cargo commands directly, since this Makefile uses .venv/bin).
# Tools are pinned and checksum-verified into .tools/ by tools/ci/tools.sh;
# Rust comes from rustup's pinned toolchain, never a Homebrew cargo on PATH.
TOOLS_BIN := .tools/bin
TPY := .tools/venv/bin
# The pinned toolchain's own folder first on PATH, so cargo, rustc, clippy and
# rustfmt all come from it (a Homebrew Rust on PATH has no Windows std).
TOOLCHAIN_BIN = $(dir $(shell rustup which --toolchain $(RUST_TOOLCHAIN) cargo))
CARGO = PATH="$(TOOLCHAIN_BIN):$$PATH" cargo
# Line coverage of the brain on macOS was 81.11% on 15 Dec 2026; the floor
# sits one point under it. Raise it when coverage goes up, never lower it.
# Linux and Windows skip the macOS-only modules, so they report coverage
# without a floor.
COV_FLOOR := 80.11
ifeq ($(shell uname -s),Darwin)
COV_FAIL_UNDER := $(COV_FLOOR)
else
COV_FAIL_UNDER := 0
endif
# Own temp folder: the shared system one is cleaned up by other pytest runs on
# the same machine, which fails tests at setup.
PYTEST_ARGS := -p no:cacheprovider --basetemp .scratch/pytest-tmp
# Scan the tree for secrets and machine-specific paths before release.
LEAK_SCAN = $(TPY)/python tools/ci/gate.py leaks

.PHONY: ci tools fmt ci-lint ci-types ci-schema ci-python ci-rust ci-swift ci-swift-lint ci-security ci-secrets ci-deps ci-workflows ci-leaks ci-conflicts

ci: ci-lint ci-schema ci-python ci-rust ci-swift ci-security
	@echo "make ci: PASS"

tools:
	@tools/ci/tools.sh

fmt: tools
	$(TPY)/ruff check --fix .
	$(TPY)/ruff format .
	$(CARGO) fmt --manifest-path $(CLIENTS) --all

# Lint: ruff (rules in pyproject.toml), ruff format, cargo fmt; mypy gate (ci-types).
ci-lint: tools venv
	$(TPY)/ruff check .
	$(TPY)/ruff format --check .
	$(CARGO) fmt --manifest-path $(CLIENTS) --all --check
	@$(MAKE) --no-print-directory ci-types

# mypy: 0 errors in agent, policy, models/providers and gateway, every function
# annotated (the strict override in pyproject.toml); elsewhere a count, report only.
ci-types: tools venv
	$(TPY)/python tools/ci/gate.py types $(TPY)/mypy $(PY)

# The protocol schema is valid JSON Schema and every example in it validates,
# and the brain's frames match it (engine/tests/gateway/test_protocol_spec.py).
ci-schema: venv
	$(PY) -m pytest $(PYTEST_ARGS) engine/tests/gateway/test_protocol_spec.py

ci-python: venv
	@mkdir -p .scratch/coverage
	$(PY) -m coverage run -m pytest $(PYTEST_ARGS)
	@echo "line coverage (%), floor $(COV_FAIL_UNDER):"
	$(PY) -m coverage report --format=total --fail-under=$(COV_FAIL_UNDER)

# Clippy with warnings as errors (also for the Windows backends from macOS and
# Linux), then every client test, end to end against the real brain.
ci-rust: venv
	$(CARGO) clippy --locked --manifest-path $(CLIENTS) --workspace --all-targets -- -D warnings
	@if ! rustup target list --toolchain $(RUST_TOOLCHAIN) --installed | grep -qx $(WINDOWS_TARGET); then \
		echo "missing: rustup target add $(WINDOWS_TARGET) --toolchain $(RUST_TOOLCHAIN)"; exit 1; fi
	$(CARGO) clippy --locked --manifest-path $(CLIENTS) --workspace --all-targets --target $(WINDOWS_TARGET) -- -D warnings
	SKYDIVE_PYTHON=$(abspath $(PY)) $(CARGO) test --locked --manifest-path $(CLIENTS)

# A bare @State attribute fails to build with the macOS 27 SDK under Command
# Line Tools (it is a macro there whose plugin ships only with Xcode, #386).
# Views use @ViewState (macos/Sources/*/ViewState.swift) instead. Catches
# @State, @SwiftUI.State and @State<...>; comment lines are skipped.
ci-swift-lint:
	@if grep -rnE '@(SwiftUI\.)?State([^A-Za-z0-9_]|$$)' macos/Sources macos/Tests | grep -vE '^[^:]+:[0-9]+:[[:space:]]*//'; then \
		echo "bare @State found: use @ViewState instead"; exit 1; fi

ci-swift: ci-swift-lint
	@if [ "$$(uname -s)" = Darwin ]; then \
		swift build --package-path macos && macos/scripts/test.sh; \
	else echo "swift: macOS only, skipped on $$(uname -s)"; fi

ci-security: ci-secrets ci-deps ci-workflows ci-leaks ci-conflicts

# Secrets anywhere in the git history (.gitleaksignore lists the one reviewed false positive).
ci-secrets: tools
	$(TOOLS_BIN)/gitleaks detect --source . --no-banner --redact --exit-code 1

# Known vulnerabilities: every exact Python pin (pyproject.toml, all platforms
# and extras), the hashed brain locks (DMG; Windows-only pins), the CI tools' lock; then RustSec
# advisories, licenses and sources (crates.io only) with cargo-deny (every feature);
# THIRD_PARTY_NOTICES.md's Rust table against Cargo.lock and each crate's declared licence;
# its Python runtime tables against tools/release/runtime-licenses.json and the runtime pins.
# AUDIT_IGNORE: advisories accepted on purpose, each by its own id, each with
# a decision (docs/project/decisions.md) and a backlog item to remove it.
# CVE-2026-137940 (pillow ImageMath divide crash, no fixed release yet): D-019.
AUDIT_IGNORE := --ignore-vuln CVE-2026-137940
ci-deps: tools
	$(TPY)/python tools/ci/gate.py pins --out .scratch/ci/pins.txt
	$(TPY)/pip-audit --strict --progress-spinner off $(AUDIT_IGNORE) --no-deps --disable-pip -r .scratch/ci/pins.txt
	@if [ -f tools/release/brain-lock.txt ]; then \
		$(TPY)/pip-audit --strict --progress-spinner off $(AUDIT_IGNORE) --require-hashes --disable-pip -r tools/release/brain-lock.txt; fi
	@if [ -f tools/release/brain-lock-windows.txt ]; then \
		$(TPY)/pip-audit --strict --progress-spinner off $(AUDIT_IGNORE) --require-hashes --disable-pip -r tools/release/brain-lock-windows.txt; fi
	$(TPY)/pip-audit --strict --progress-spinner off --require-hashes --disable-pip -r tools/ci/requirements-tools.txt
	PATH="$(TOOLCHAIN_BIN):$$PATH" $(TOOLS_BIN)/cargo-deny --manifest-path $(CLIENTS) --locked check
	$(TPY)/python tools/release/rust_licenses.py check --strict
	$(TPY)/python tools/release/runtime_licenses.py check

# Workflows: actionlint, zizmor, and our policy (no pull_request_target,
# actions pinned by commit, read-only token by default, a timeout on every
# job, no continue-on-error).
ci-workflows: tools
	$(TOOLS_BIN)/actionlint
	$(TPY)/zizmor --no-progress --min-severity low .github
	$(TPY)/python tools/ci/gate.py workflows

ci-leaks: tools venv
	$(LEAK_SCAN)

# Merge conflict markers in any tracked text file, docs/ included (stdlib only).
ci-conflicts: venv
	$(PY) tools/ci/gate.py conflicts

# End of speech to feedback, first action and first written answer, offline:
# fake model, fixture audio, a simulated FixtureApp, fixed seed.
# ARGS="--runs 5 --scenario search" for a quick look, ARGS="--replay" for the endpoint only.
.PHONY: bench-speed
bench-speed: venv
	$(PY) tools/bench/bench_speed.py $(ARGS)

