# Progress

Real results only. Every test result below was run on the machine named, with the command shown. Anything not run
is labeled **not run**.

## Environment of record

| Item | Value |
|---|---|
| Machine | macOS 27.0.1 (build 26A434), Apple Silicon |
| Python | 3.12.16 (uv-managed `.venv`) |
| Swift | Apple Swift 6.4 (swiftlang-6.4.0.34.1), Command Line Tools |
| Rust | **not installed**: Rust suites not run |
| Upstream base | `walidboulanouar/freefall` `736c837` (0.2.0) |

## Milestone status

| Milestone | Status | Notes |
|---|---|---|
| M0 Baseline and workspace | In progress | T0.1–T0.3 and T0.5 done; T0.4 (Rust) needs a toolchain install; T0.6 needs the target repository |
| M1 Identity and provenance | Mostly done | Renamed to SkyDive everywhere with a clean break (D-016); NOTICE added; README and guides rewritten. Open: the public repository (PUBLIC_RELEASE_PLAN) |
| M2 Critical safety fixes | In progress | T2.1, T2.2, T2.5, T2.6, T2.10 and M2a done; T2.4 prototyped and blocked on D-012 |
| M3 Critical correctness fixes | In progress | T3.1–T3.10 done (T3.10: 12 of 14 upstream fixes; #250 and #322 in the backlog) |
| M4 Core decomposition and typing | Done | T4.1–T4.6 done; mypy gate on `agent`, `policy`, `models/providers`, `gateway` in CI |
| M5 Policy engine v2 and audit log | Done | T5.1–T5.9; S-01, S-02 and S-14 closed; D-012 accepted |
| M6 Model router | Done | T6.1–T6.7 |
| M7 Perception and grounding | Done | T7.1–T7.6; the Windows and Linux all-displays frame and never-touch have not run on real desktops, and Wayland has neither (P-08) |
| M8 Verification and recovery | Done | T8.1–T8.7; receipts view and settings in M10 (P-15, P-16) |
| M9 Voice experience | Done | T9.1–T9.9; macOS only (P-19); no realtime audio streaming (P-22) |
| M10 Native app quality and UX | Done, T10.7 in part | T10.1–T10.6; T10.7 core module only (P-24); translations need review (P-23) |
| M11 Automation layer | Done in part | T11.1–T11.4, T11.6; T11.5 deferred (P-26); T11.7 blocked (P-27) |
| M12 Protocol v2 | Done, v2 itself awaits D-027 | T12.1–T12.3 (additive, in v1); T12.4 design review written, decision D-027 proposed |
| M13 Windows and Linux parity | In part | T13.2, T13.3 (Windows, upstream #748 and #747); T13.1 waits on D-027; the rest needs real desktops, keys or decisions |
| M14 Trusted distribution | In part | T14.1 (release gated on CI), T14.2 (hashed AppImage and MSI installs); signing, keys, tap and domain need the owner |
| M15 Ecosystem | Planned | T15.1–T15.4 each need a design and an owner decision first |

## Log

### 2026-12-15 — Audit and planning (M0 start)

**Done:**
- **Workspace.** Cloned upstream. Renamed the remote to `upstream` with its push URL disabled, created branch
  `skydive/phase-1-audit`, and fetched all 661 available PR heads as `refs/upstream-pr/<N>`. These are local refs;
  no files changed.
- **Code review.** A full review across the brain, safety and security, the macOS app, the Rust clients, tests,
  CI and release. Key findings were re-verified by reading the code.
- **Upstream review.** All 662 PRs and 86 issues reviewed; verdicts in `docs/reports/baseline-audit/upstream-review.md` and
  `docs/reports/baseline-audit/data/upstream_pr_verdicts.jsonl`.
- **Documents written:**
  - `docs/reports/baseline-audit/`: MASTER_AUDIT, FEATURE_INVENTORY, TECHNICAL_DEBT, SECURITY_AUDIT, UPSTREAM_REVIEW, FILE_INVENTORY.
  - `docs/architecture/SYSTEM_ARCHITECTURE.md`.
  - `docs/project/`: MASTER_ROADMAP, IMPLEMENTATION_PLAN, PROGRESS, DECISIONS.
  - `docs/guides/development.md`.

**Baseline results (upstream code, unmodified):**

| Suite | Command | Result |
|---|---|---|
| Python | `.venv/bin/python -m pytest -p no:cacheprovider -q` | **2,462 passed, 36 skipped, 0 failed** |
| Swift: FreefallCoreTests | `macos/scripts/test.sh` | **258 passed**, 0 failed |
| Swift: FreefallClientTests | same run | **148 passed**, 0 failed |
| Swift: FreefallAppTests | same run | **32 passed**, 0 failed |
| Swift build warnings | same run | 12 warnings |
| ruff 0.17.6 check | `uvx ruff@0.17.6 check .` | All checks passed |
| ruff 0.17.6 format | `uvx ruff@0.17.6 format --check .` | 260 files already formatted |
| mypy 2.4.1 (report-only upstream) | `mypy` with project deps | 121 errors in 31 files (94 files checked) |
| Rust workspace | `cargo test --locked` | **not run** (no toolchain) |
| Protocol cross-check | `make test-protocol` | Python and Swift parts ran inside the suites above; Rust part **not run** |

**Not tested** (needs hardware, permissions or credentials): real screen capture, real input injection, microphone,
real model APIs, Windows and Linux clients on real machines, DMG/MSI/AppImage packaging.

**Owner decisions needed:** D-001 (product name); T0.6 (target GitHub repository); permission to install the Rust
toolchain for T0.4.

### 2026-12-15 — First development tasks (M2, M3)

Branches are stacked. `skydive/develop` points at the last green commit and contains all of the work below except
the parked prototype.

| Task | Commit(s) | Change | Tests |
|---|---|---|---|
| T2.1 (S-04) | `71f0583` | Control clients (MCP, brain_ctl) cannot override the decider or a non-scripted provider; overrides are noted in brain.log. Based on upstream #479 | `tests/test_mcp_overrides.py`: 8 cases, 5 fail without the change |
| T2.2 (S-02) | `fc599c6` (upstream #417, #665, #402, #607 integrated with co-author credit, plus SkyDive rules) | Forced recursive `rm` in any flag spelling; downloads run by interpreters; Linux deny list and confirm combos; Windows `^`/backtick normalisation. Added: decode-and-run, download-then-run on one line, AppleScript admin rights, `find` deleting home or root. Worst hostile input about 20 ms | `tests/test_deny_list_more.py`: 37 cases; upstream tests carried with the cherry-picks |
| T3.3 (B-P4) | `47e296d` | Words after a command's arguments are never dropped: capitalised sentences are prose, lowercase extras are rejected with a reason | `tests/test_parser_trailing_words.py`: 32 cases, 19 fail without the change |
| T2.4 (S-01) | prototype lost with the original .git (design in D-012) | Ask for blind actions when no model can see the screen | 46 existing tests fail, by design difference; **blocked on D-012** |

**Results on `skydive/develop` (`47e296d`), same machine:**

| Suite | Result |
|---|---|
| Python (`pytest -o addopts="" -q`) | **2,659 passed, 36 skipped, 0 failed** (baseline 2,462 + 197 new or carried) |
| ruff 0.17.6 check / format | All checks passed / 267 files formatted |
| Swift | not re-run (no Swift changes since the baseline) |
| Rust | **not run** (no toolchain) |

**Integrations recorded** in `docs/upstream-integrations.md`: #479 (based on), #417, #665, #402, #607 (cherry-picked).

**Next:**
- **T2.5** (authenticated brain session, Swift and Python): needs no decision, so it is next.
- **T2.4:** waits for D-012.
- **T2.6** (#614, Private Drive keystrokes) and **T3.1** (#287, Live stop): candidates for cherry-pick.

### 2026-12-15 — T2.5 authenticated brain session (S-03)

On `skydive/develop`.

**What changed:**
- **Brain** (`engine/skydive/server/auth.py`, `gateway/hub.py`, `gateway/session.py`, `interfaces/cli.py`):
  - One random token per run. The app writes it as the first line of the brain's stdin
    (`FREEFALL_SESSION_TOKEN_STDIN=1`), never in arguments or the environment. A hand-started brain makes its own.
  - The token is written to `~/.freefall/session-<port>.token` (0600, atomic) and removed on exit, SIGTERM
    included.
  - `session.create.auth = {nonce, proof}` is checked with HMAC-SHA256 in constant time; replayed nonces are
    refused. `session.created.auth = {proof}` returns the brain's proof.
  - Required for an app-started brain, with `--require-auth`, or with `--allow-remote`. A non-loopback `--host`
    is refused without `--allow-remote`.
- **macOS app** (`FreefallCore/SessionAuth.swift`, `Protocol.swift`, `BrainLaunch.swift`,
  `FreefallClient/ClientSession.swift`, `BrainConnection.swift`, `BrainProcess.swift`, `FreefallApp/AppState.swift`,
  `freefall-client/Connect.swift`):
  - The app makes the token for the brain it starts, or reads a local brain's published token.
  - Until the brain's proof verifies:
    - only `session.create` goes out (no frames, audio, text or client state);
    - incoming events and media are ignored.
  - A wrong or missing proof closes the session with a plain message.
  - A local brain with no token is refused; a remote brain the user configured connects as before.
- **Protocol:** `auth` added to `SessionCreate` and `SessionCreated` (2 lines in the schema). The Rust clients are
  unaffected: they send no auth, and a hand-started brain accepts them unless `--require-auth`.

**Tests:**

| Suite | Result |
|---|---|
| `tests/test_session_auth.py` | 33 passed: proofs, refusals, replay, optional mode, token file modes, stdin token, host guard, serve wiring |
| `tests/test_session_auth_e2e.py` | 2 passed: a real `freefall serve` started like the app starts it refuses an unauthenticated client and a replayed proof, returns the brain's proof, and removes its token file on exit |
| Swift `SessionAuthTests` | 5 passed: proofs match pinned Python vectors; the token file is refused when shared, a symlink or malformed |
| Swift `SessionHandshakeTests` | 5 tests, 8 cases, passed: nothing is sent or acted on before verification; wrong, reflected or missing proofs close |
| Python full suite | **2,694 passed, 36 skipped, 0 failed** |
| Swift full suite | **448 passed** (263 Core, 153 Client, 32 App), including the real-brain launch tests (`startsTheRepoBrainAndStopsIt`, `brainExitsWhenTheAppGoesAway`) |
| ruff 0.17.6 | check clean, format clean |
| Rust | **not run** (no toolchain); no Rust code changed |

**Not tested:** the shipped Freefall.app against a real brain with real permissions (needs a manual run of
`make app`). The headless e2e scripts (`app/scripts/e2e_*.sh`) were not run.

**Remaining for S-03:** the Rust clients sending proofs (M13), after which hand-started brains can require auth by
default.

### 2026-12-15 — Roadmap housekeeping

- T2.5 marked done (`0e851ef`) in IMPLEMENTATION_PLAN.
- Added M2a (universal session authentication: phases A, B and C, with the token lifecycle).
- Added D-013 (clean public history; plan in public-release-plan.md, not executed) and D-014 (authentication by
  default).
- Architecture trust-boundary table updated.

### 2026-12-15 — T2.6 keystroke confinement in Private Drive (S-06)

**Plan:**
- cherry-pick upstream #614 (per-key frontmost and process-identity check);
- close its acknowledged check-then-post race by sending Private Drive keys to the shared app's process;
- send releases to the same place;
- test focus loss at the start, mid-chord, between text chunks, right after the check, with SkyDive itself in
  front, and on relaunch with a reused pid.

**Acceptance criteria:**
- no Private Drive key event is ever sent to anything but the shared app's process;
- any focus or identity mismatch stops input with `off_target_app` and releases held keys;
- whole-screen Drive is unchanged.

**Investigated:**
- **App switch** before or while typing: refused, and the next chunk stops.
- **Focus moving mid-shortcut:** the modifier is released.
- **Switch between the check and the post:** delivered only to the shared app, then refused.
- **SkyDive's own popover in front:** refused.
- **Relaunch with a reused pid:** refused (start time differs).
- **Capture not bound or stopped:** refused.
- **Not distinguished:** two windows of the same app (documented).
- **Unaffected:** mouse events in Private Drive are checked separately against the window stack.

**Results:**

| Suite | Result |
|---|---|
| `DriveKeyboardTests` | 11 passed (6 from #614, 5 SkyDive) |
| Swift full suite | **459 passed** (263 Core, 164 Client, 32 App) |
| Python | not re-run (no Python change since T2.5: 2,694 passed) |
| Rust | **not run** (no Rust change) |

**Not tested:** real CGEvent delivery to a real app. It needs a manual Drive session in the built app, which also
confirms that the apps people use accept process-targeted keys while frontmost.

### 2026-12-15 — Repository loss and rebuild (D-015)

At about 20:49 the clone's `.git` folder was deleted by something outside the work session, after T2.6 was
finished and tested but before it was committed. The working tree was intact and was backed up first
(`freefall-worktree-backup-20261215-205144.tgz`, beside the clone).

**Rebuilt on the owner's instruction**, with only SkyDive's own commits:

| Commit | Content |
|---|---|
| `e9c4b7c` | Plain snapshot of upstream `736c8378bb37` (MIT), labelled; no upstream history |
| `71f0583` | T2.1 |
| `fc599c6` | T2.2 (upstream #417, #665, #402, #607 with `Co-authored-by:` credit) |
| `47e296d` | T3.3 |
| `0e851ef` | T2.5 |
| `5a16f71` | T2.6 (upstream #614 with `Co-authored-by:` credit) |
| docs commit | All documents |

**Checks:**
- The snapshot matched the pre-loss tree in every file the work had not touched: 550 files, and only the 36
  expected paths differed.
- Mixed files were split by hunk, and each task commit contains only that task's lines.

**Lost:** the T2.4 prototype branch, and per-commit authorship of the cherry-picks (now trailers).

**Verification of the rebuilt head:** see the next entry.

### 2026-12-15 — Verification of the rebuilt repository

Run on `5a16f71` plus these documents:

| Suite | Result |
|---|---|
| Python | **2,694 passed, 36 skipped, 0 failed** |
| Swift | **459 passed** (263 Core, 164 Client, 32 App) |
| ruff 0.17.6 | check clean, format clean |
| Rust | **not run** (no toolchain; no Rust changes) |

These results match the pre-loss results for the same code. The intermediate commits reproduce states that were
tested before the loss; they were not re-tested one by one.

### 2026-12-15 — Restructure and rename (D-016)

**Commits:** `c4e9ba3` (code layout and rename, validated) and the documentation commit that follows it.

**Before the move (baseline):**
- **Python:** 2,694 passed.
- **Swift:** 459 passed.
- **Rust:** 123 passed and clippy clean; toolchain 1.98.1 installed for this.

**Results on the restructured tree:**

| Check | Result |
|---|---|
| Python | **2,694 passed, 34 skipped, 0 failed** (two fewer skips: the removed test for a missing script always skipped) |
| Swift | **459 passed** (263 Core, 164 Desktop, 32 App), including the real-engine launch tests |
| Rust | **123 passed, 0 failed**; clippy `-D warnings` clean; rustfmt clean |
| Windows target type-check | clean (`cargo check --target x86_64-pc-windows-msvc`, `-D warnings`) |
| Linux target type-check | clean (`cargo check --target x86_64-unknown-linux-gnu`) |
| ruff 0.17.6 | check clean, format clean |
| mypy 2.4.1 (report only) | 131 errors in 32 files, identical file by file to the commit before the restructure (`f03db8f`), so the move added none. The original upstream baseline was 121; the extra 10 came with the earlier T2/T3 changes and are follow-up work |
| CI workflow policy (`tools/ci/gate.py workflows`) | ok |
| Release bundle | `macos/scripts/bundle.sh` builds and verifies `SkyDive.app` (`ai.skydive.app`), `FixtureApp.app` and `skydive-agent` |
| Smoke tests | `skydive --version`, `python -m skydive --version`, `skydive doctor`, `skydive-agent doctor`, and a scripted dry run (`skydive run --provider fake:demo --decider local`) end to end |

**Problems found and fixed during the move:**
- an import cycle (`control.grammar` → `policy` → `control.grammar`), fixed by placing the `open` link rules in
  `control/links.py`;
- `from <package> import <moved module>` imports;
- paths built from separate pieces (`ROOT / "scripts"`, `root.join("clients")`);
- a shell variable `$app` rewritten by the path rules in `bundle.sh`;
- the updater and the installer pointing at an upstream-owned repository name.

**Not run:** the Linux Xvfb end-to-end tests and the Windows desktop end-to-end tests (they need those operating
systems), the DMG build (it needs signing setup and a network download of the Python runtime), and a manual run
of the built app with real permissions.

### 2026-12-15 — Independent branding and cleanup pass (D-017)

**Visual identity:**
- A new mark: `SkyDiveMark`, a delta-wing pointer, defined once in SkyDiveCore and used by the companion
  (`MarkShape`) and the menu-bar icon.
- A new teal and indigo palette. Tokens renamed `accent`, `info`, `danger`, `success`, `night` and `horizon`.
- A new app icon generated by `macos/scripts/make_icon.swift`, and a matching Linux SVG.
- Checked visually: the icon inside the built `SkyDive.app`, and the companion in two overlay states.

**Identity and metadata:**
- Project folder renamed to `skydive`; `.venv` recreated with `tools/install/source-install.sh --brain`, which also
  re-records `brain.json`.
- Product version 0.1.0 (Python, app, client name, engine greeting, Rust crates and lockfile).
- New package description, keywords and classifiers, and a new desktop entry.
- The unused Apple Events entitlement and its usage string removed.

**Cleanup:**
- References to the original project's issue and PR numbers, its private dev repo and its export process removed
  from 47 files.
- A test that only ran in that dev repo removed.
- Dead code removed: `text_of`, `scale_delta`, `as_dict`, `drives_skydive`, `list_models`, `ax.press`, and the
  unused `in_fence` parser state.
- Three moved scripts computed the repository root one level too high; fixed.

**Code consistency:**
- ruff now also enforces import order, modern syntax (UP), redundant code (PIE) and stale `noqa` comments (RUF100).
- 245 safe automatic fixes and 2 manual ones.

**Docs:**
- `NOTICE` replaced by `THIRD_PARTY_NOTICES.md`: inherited origin, included contributions, and a generated
  licence table for all 54 Python pins and 121 Rust crates, with redistribution obligations including the IJG
  statement.
- The baseline audit reports and the upstream-integrations page removed; their open items are in `backlog.md`.
- `LICENSE` kept: the MIT License of the inherited code requires it.

**Results:**

| Check | Result |
|---|---|
| Python | **2,694 passed, 24 skipped, 0 failed** (10 fewer skips: the removed dev-repo test) |
| Swift | **459 passed** |
| Rust | **123 passed**; clippy `-D warnings` clean; rustfmt clean; Windows and Linux targets type-check |
| ruff (stricter rule set) | check clean, format clean |
| mypy (report only) | 132 errors, the same message set as the pre-restructure tree checked in today's environment, so none added |
| Release bundle | `SkyDive.app` built and signature verified, with the new icon |

### 2026-12-15 — T3.1 Live stop resets the session (B-P1)

**Plan:**
- take upstream #287's fix: the stop tool no longer cancels itself;
- make `Session.stop()` cancellation-safe for every caller;
- test stop during an in-flight command, repeated cycles, a cancelled stop, concurrent stops, an idle stop, and
  Live's own loops.

**Acceptance criteria:**
- after any stop: no active task, `stopping`, `acting` or pending acknowledgement remains;
- the client hears "Paused";
- the next request runs;
- every tool call the model made gets an answer unless the model withdrew it;
- Live's event, frame and audio loops keep running until Live is closed.

**Changes:**
- `live/agent.py`: `cancel_tools` skips the calling task (upstream #287 by @Theskr142).
- `live/agent.py`: a tool call cancelled before it ran now gets a "stopped by the user" reply. This was found by
  the concurrent-stop test: the second stop call was cancelled before it started and never answered, so the
  model waited on it.
- `gateway/session.py`: `stop()` runs its state reset in every path. A cancelled caller still clears the busy
  state, and "Paused" is sent from a background task.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/live/test_live_stop.py` | 7 passed. Without the agent change 6 fail; without the session change, the cancelled-caller and concurrent-stop tests fail |
| Python full suite | **2,701 passed, 24 skipped, 0 failed** |
| ruff | check and format clean |
| Swift, Rust | not re-run (no Swift or Rust change) |

### 2026-12-16 — T2.10 secrets and typed text stay out of logs and history (S-12, S-15)

**Audit.** Every path that writes outside memory was checked:
- the run log (`runs/*.jsonl`, CLI and `serve --runs-dir`);
- stdout and stderr (including the app's `brain.log`);
- error events sent to the app;
- task notes;
- the app's `history.json`;
- the app's engine-log tail shown in error messages.

**What it found:**
- **Run log:**
  - kept everything the agent typed: in command lines, the model's replies and timing rows;
  - kept the full per-turn context: screen text, the user's request;
  - lived in `./runs` of whatever folder the CLI ran in;
  - two error paths logged raw exception text.
- **Error messages and output:**
  - error messages to the app and many CLI messages were not redacted;
  - redaction missed colon tokens, single-quoted headers with other schemes, `refresh_token`, `client_secret`,
    `x-auth-token`, password fields, and prefixed tokens (GitHub, AWS, Slack, GitLab, npm, PyPI, Docker, Groq,
    Hugging Face).
- **App history:** `history.json` stored typed text twice per step.

**Changes:**
- **Redaction** (`policy/redaction.py`):
  - the missing forms above;
  - possessive matching, so an opening quote cannot leave the value plain;
  - a trailing colon never counts as part of a token, so "Basic usage: run" stays readable;
  - `error_text()`, which redacts before cutting.
- **Run log** (`system/telemetry.py`):
  - every event is scrubbed centrally: secrets redacted, the argument of every `type` command replaced with
    `"[typed text]"`, with no switch to turn this off;
  - the per-turn context is recorded only as `context_chars`;
  - the default location is `~/.skydive/runs` (`Config.runs_path`, following `data_dir`).
- **Errors:** error events to the app, task notes from failures, and CLI error output all go through `redact()`;
  provider and decider errors use `error_text()`.
- **macOS:**
  - `TypedText` masks typed text, using the same rule as the engine;
  - history is written with typed text masked, while the live popover still shows it;
  - the engine-log tail uses the engine's token shapes, case-sensitive for prefixed tokens.

**Upstream input:**
- #261 (prajwalsinha-ai): prefixed token patterns and their tests, reused.
- #571 (Duggineniakhil): the idea of redacting before truncating.
- #213 (751836594): the header and token edge cases, re-implemented as targeted pattern changes instead of its
  full rewrite.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/policy/test_secret_hygiene.py` | 36 passed: patterns, ordinary text left alone, error text, scrubbed run log, default location, and an end-to-end CLI run where the model types a password and the provider echoes the key (nothing leaks to the run log, stdout or stderr; nothing written to the current folder) |
| Targeted mutation checks | with the run-log scrubber off, the end-to-end test fails; without the new patterns, the pattern test fails |
| Swift | **463 passed** (new: TypedText, history on disk, log-tail redaction) |
| Python full suite | **2,737 passed, 24 skipped, 0 failed** |
| ruff | check and format clean |
| mypy | 132 (unchanged) |
| Rust | not re-run (no Rust change) |

**Remaining (in the backlog):**
- S-10: keys in the engine's environment.
- Task titles (the user's own request) are still kept in history and the task store, by design.

### 2026-12-20 — M2a universal session authentication

Landed in two commits, in an order that keeps every commit working: first the clients, then the default.

- **Phase B (Rust clients):**
  - `native/core/src/auth.rs` adds the HMAC handshake: pinned cross-language vectors, constant-time checks and an
    OS-random nonce.
  - The client reads the published token with owner and permission checks, and the runner also accepts
    `--token-file`.
  - The client acts on nothing before the brain's proof.
  - The test stand-in brain requires the handshake.
- **Phase A (engine):**
  - every brain requires authentication by default;
  - `--allow-unauthenticated` (logged on every such session) remains for third-party clients, on loopback only;
  - `--require-auth` is gone, since it is now the default.
- **Phase C:** no shipped launcher ever needed the opt-out, because the clients authenticated before the default
  changed.
- **Dependencies:** `hmac` =0.13.0 and `sha2` =0.11.3, plus `ctutils` and `cmov` (all MIT OR Apache-2.0).
  `getrandom` was already locked.

**Token lifecycle, checked:**
- **Creation:** per-run, 256-bit, from the OS random source.
- **Delivery:** over stdin from the app; otherwise the brain makes its own.
- **Storage:** a 0600 file in a 0700 folder, replaced atomically.
- **Removal:** on exit and on SIGTERM, only if the file is still that run's.
- **Replay:** refused for the life of the brain.
- **Reading:** every client refuses symlinks, foreign owners and files or folders others can read, on Unix.

**Results:**

| Check | Result |
|---|---|
| Rust | **132 passed** (9 new: auth unit tests and `tests/session_auth.rs`); every end-to-end test authenticates against the real engine |
| clippy `-D warnings`, rustfmt, Windows and Linux type-checks | clean |
| Python | see the phase A commit |

### 2026-12-20 — T3.2 a reply cut off by the output limit never runs its unfinished line (B-P2)

**The bug.** The planner runs each command line as soon as its newline arrives and parses the last line when the
stream ends. When the vendor cut a reply off at the output limit, that last line could be unfinished and still
parse: `click 40 5` cut from `click 40 512` clicks the wrong place. OpenAI Responses went the other way and failed
the whole task on `response.incomplete`.

**The fix:**
- `StreamTiming.truncated` and `stop_reason`, set through `mark_truncated()` by every adapter whose vendor reports a
  cut-off; the stream then ends normally:
  - Anthropic: `stop_reason` `max_tokens` or `model_context_window_exceeded` (the stream still ends with
    `message_stop`);
  - Chat Completions (Ollama, LM Studio, OpenRouter, DeepSeek): `finish_reason: "length"`, read only for choice 0,
    including in an event of its own;
  - Vercel AI Gateway: as above; no buffered tool call is sent after a cut-off (its leading newline would complete
    the unfinished text), and a call whose arguments are not a whole JSON object counts as cut off and blocks the
    whole batch;
  - Gemini and Gemini Computer Use: `finishReason: "MAX_TOKENS"`; Computer Use drops a cut-off sentence, which it
    would otherwise turn into a whole `say` line;
  - OpenAI Responses: `response.incomplete` is a cut-off, not an error; OpenAI Realtime: status `incomplete`.
- The planner drops the unfinished last line instead of parsing it. The complete lines before it have already run.
  The next turn tells the model its reply was cut off, which line did not run, and to keep replies short; the
  generic "no valid command lines" note is not added.
- A cut-off reply that only spoke before the cut is not treated as a question to the user.
- `done` still ends the turn when it was complete before the cut.
- The run log records a `truncated` event with the reason, token count and the dropped line's length only; the
  console prints the length only, since the line may be text to type.
- Not covered: Gemini Live and the ChatGPT (Codex) provider report no output-limit cut-off to adapt.

**Upstream input.** The idea and tests are adapted from upstream PRs #470 (@yutianjiang39: choice 0 and
`finish_reason: "length"` for Chat Completions, no Vercel calls after a cut-off), #722 (@Theskr142: Anthropic
`max_tokens` before `message_stop`) and #364 (@Theskr142: incomplete Vercel tool calls). Unlike those PRs, a
cut-off here does not end the task: the plan for T3.2 is to continue on the next turn.

**Results:**

| Check | Result |
|---|---|
| New tests | 29: `engine/tests/models/test_truncated_streams.py` (21, every adapter) and `engine/tests/agent/test_truncated_turn.py` (8); they fail on the previous code |
| Python | **2767 passed**, 24 skipped |
| ruff check and format | clean |
| mypy (report only) | 132, unchanged |

### 2026-12-20 — CI on GitHub passes again

The first pushes to GitHub (`f33879c`, `fc0f411`) failed CI on jobs the local runs could not exercise. None of
the failures came from T3.2.

| Failure | Cause | Fix |
|---|---|---|
| `audit`: RUSTSEC-2026-0385 | `ctutils` 0.4.2, pulled in by `hmac`/`sha2` for client authentication (M2a), could branch on secret values in its constant-time masks | `ctutils` 0.4.4 in `native/Cargo.lock` |
| 8 MSI tests on macOS and Windows | `build-msi.ps1` and its tests still used the old `clients\` folder; locally they skip because PowerShell is not installed | `native\` paths in the script, its tests and the Windows README |
| 2 secret-hygiene tests on Windows | They asserted POSIX file modes, which Windows does not have | Mode checks on POSIX only |
| 2 mail-send gate tests on Windows | The test used the host's key rules; Mail's Cmd+Shift+D is a macOS key | The test runs as a macOS brain |
| Dependabot cargo and pip updates | Still pointed at `/clients` and `/scripts/ci` | `/native` and `/tools/ci` |

**Local results:**

| Check | Result |
|---|---|
| Python | 2767 passed, 24 skipped |
| Rust | 132 passed; clippy `-D warnings` and rustfmt clean; Windows and Linux targets type-check |
| `make ci-deps` (pip-audit, cargo-deny) | no known vulnerabilities; advisories, bans, licenses and sources ok |
| ruff | clean |

### 2026-12-20 — T3.4 Windows and Linux clients: ink lines, `open` and `copy` (B-R1)

**The bug.** The brain sends clients without the `draw` capability `point` and the four v1 ink lines (`circle X Y R`,
`arrow X1 Y1 X2 Y2`, `highlight X Y W H`, `clear`). The Rust parser knew none of the four, so every Guide session on
Windows or Linux returned `bad_command: unknown verb circle`. A model could also write `open "App"` or
`copy X Y W H`: the prompt offers them only for the macOS app, but nothing stopped them. The Rust clients refused
them, and in Drive mode a refused action ended the task.

**The fix:**
- **Rust parser** (`native/core/src/lines.rs`): accepts the four v1 ink lines, with or without the `ink` prefix, and
  checks them as the brain's grammar does: exact argument count, numbers, positive sizes, no labels or options.
  They are acknowledged without input, like `point`.
- **Brain** (`gateway/wire.py`): on a client that declares Windows or Linux (the Rust clients always do), `open`
  and `copy` are refused before they get a command id. A client that declares no platform, like the macOS app, is
  not affected; a first version used the brain's own OS for those and failed 5 tests on the Windows CI runner. The rest of that turn is skipped, since its typing was meant for the app that did not open. The
  planner is told why and to use the keyboard and pointer. Repeated refusals count towards the existing limit of
  two in a row, after which the task stops. The macOS app is unchanged.

**Still open (B-R5).** These clients have no overlay, so the acknowledged drawings are not shown. Recorded in the
backlog for M13.

**Results:**

| Check | Result |
|---|---|
| New tests | Rust: `accepts_the_v1_ink_lines_without_input`, and `guide_ink_lines_from_the_real_brain_are_acknowledged`, a Guide session against the real brain that reproduced `bad_command: unknown verb circle` before the fix. Python: `engine/tests/gateway/test_client_cannot.py` (10; 8 fail on the code before T3.4, and the last fails on the first version of the rule) |
| Python | **2777 passed**, 24 skipped; the 5 Windows CI failures of the first version reproduced on a simulated Windows brain and pass with the fix |
| Rust | **134 passed**; clippy `-D warnings` and rustfmt clean; Windows and Linux targets type-check |
| ruff | clean |
| mypy (report only) | 132, unchanged |

### 2026-12-20 — T3.5 Windows and Linux clients survive a transient capture or accessibility error (B-R2)

**The bug.** In the Rust session, one failed screen grab, one missing display, or one failed accessibility read
(for the element table after a frame, or for the brain's `ax.query`) returned an error from `capture_once` or
`pump`. The runner then ended the whole run, even when the next attempt would have worked.

**The fix** (`native/core/src/session.rs`):
- **Retry budget.** `RETRY_BUDGET` (5) failures in a row are tolerated for each kind: capture, and accessibility.
  Each one is noted in the local log and tried again. A success starts the count again. A sixth failure in a row
  still ends the run, with the last error.
- **Capture.** A failed grab, or a display that is gone for a moment, sends no frame that round.
- **Element table.** The frame still goes out, without a table; the brain uses the screenshot alone.
- **`ax.query`.** A failed read gets no reply. The brain's query times out as unknown, rather than being told the
  app has no elements.
- Element commands are unchanged: they already turned a read error into that command's error.
- The fake backends can fail the next N grabs or tree reads, for tests.

**Results:**

| Check | Result |
|---|---|
| New tests | 5 in `native/core/tests/session_fake.rs`; all 5 fail on the previous session logic (with only the new constant added so they compile) |
| Rust | **139 passed**; clippy `-D warnings` (host, Windows and Linux targets) and rustfmt clean |

### 2026-12-20 — T3.6 Stop never freezes the macOS app while a command is stuck (B-M1)

**The bug.** `ClientSession.halt` let go of held keys and buttons with `work.sync`, on the main thread. `work` is
the serial queue the commands run on, so a stop waited for the running command to return. A command stuck in an
accessibility call to an app that does not answer (the system's default limit is 6 s per call) froze the app, and
with it Esc, the takeover and the overlay, until the call returned.

**The fix:**
- **Stop** (`SkyDiveDesktop/Session/ClientSession.swift`). The release is queued on `work`, behind the running
  command, so nothing that command posts lands after it. The stop waits for it for at most 20 ms.
  - Done in time (the usual case): the `computer.input.nack` lists what was let go, as before.
  - Not done in time: the NACK goes now, with the cancelled command IDs and an empty `released` list, so the brain
    stops at once. The release still happens when the command returns, and is logged as `released after stop`.
  - A small lock-protected handoff decides which of the two happened, so a late release is never lost or reported
    twice.
- **Accessibility timeout** (`SkyDiveDesktop/Input/AX.swift`). Every accessibility message now waits at most 1 s
  for an app, not 6 s. It is set once on the system-wide element, which makes it the default for the whole process.
  Callers that set a shorter limit on their own element (Live's focus read, 0.1 s) keep it.

**Not changed (B-M7, added to the backlog).** A command that has already started when the user stops still
finishes, and can post its input when it returns. This was so before this change too. Its result is not sent, and
held input is let go after it.

**Results:**

| Check | Result |
|---|---|
| New tests | 4 in `macos/Tests/SkyDiveDesktopTests/StopWhileBusyTests.swift`. A dry-run `open` line blocks on the input queue as the stand-in for a hung accessibility call. Esc twice and a takeover must answer within 100 ms; the NACK must name the cancelled command; shift must be let go and logged after the command returns; the cancelled command must send no result. |
| Against the old stop | The two hang tests fail (Esc twice took 417 ms). The idle-stop test passes on both, as it should: it checks the usual case is unchanged. |
| Swift | **467 passed** (`swift test`, 3 test runs); the 4 new tests passed 6 runs in a row |

**Not tested.** The 1 s timeout against a real app that hangs: the tests check only that it is set. Apple documents
that a timeout set on the system-wide element applies to every element of the process.

**CI follow-up.** The first CI run failed in another suite: `clickRunsWhileTheCompanionIsStillFlying` needs the main
thread before the flight lands (150 ms on the CI runner, 550 ms locally), and the click came at 208 ms. Swift Testing ran the new
stop tests at the same time, and each stop holds the main thread up to 20 ms by design. The two suites now sit under
one serialized parent, `MainThreadTimingTests`, so they take turns; the rest still runs in parallel. The test helper
also no longer waits on the main thread. Over 20 local runs, the flight test's click times were alike with and
without the stop tests (most under 5 ms; the slowest 58 ms and 42 ms). That slow tail comes from the rest of the
suite and was there before.

### 2026-12-20 — T3.7 A reconnect no longer keeps the old connection in memory (B-M3)

**The bug.** Each session to the brain has its own `BrainConnection`, which made a `URLSession` with itself as the
delegate. A `URLSession` keeps its delegate until it is invalidated, and nothing invalidated it. So every reconnect
(Retry, a brain restart, a Settings change that reopens the session) kept the old connection, its session and,
through the session, the old `ClientSession` in memory for the life of the app.

**The fix** (`SkyDiveDesktop/Session/BrainConnection.swift`). The session is made by `connect()` and, in `close()`,
after the socket is cancelled, invalidated with `finishTasksAndInvalidate()`, so the closing handshake can still
finish. A connection that never connected makes no session. `AppState` already closes the old session before it
opens a new one, so every reconnect goes through `close()`.

**Results:**

| Check | Result |
|---|---|
| New tests | 3 in `macos/Tests/SkyDiveDesktopTests/ConnectionLifetimeTests.swift`, with weak references: 100 connect-and-close cycles leave no connection or `URLSession` alive; a closed `ClientSession` lets go of its connection and session; a connection that never connected makes no session. |
| Against the old connection | The `ClientSession` test fails (its connection was still alive after 15 s), and the 100-cycle test fails. |
| Swift | **470 passed** (`make ci-swift`); the new suite passed 5 runs in a row |

**Note on the tests.** They connect to a local port where nothing listens. Straight after a hundred refused
sockets, the next session waited about 10 s for its closing handshake to time out before it was freed. It was freed,
so this is not a leak, but the suite runs serially with the `ClientSession` test first, and allows 15 s.

### 2026-12-21 — T3.8 Data races in the macOS app (B-M4)

**Baseline.** Under Thread Sanitizer, the Swift tests first hung: run in parallel, the sanitizer's own lock
deadlocked with SwiftUI's first `ImageRenderer` (a stack sample showed both threads waiting in
`__tsan::SlotLock`). Run one test at a time, they passed, with 10 race reports. One was in the app (`executor.held`);
the rest were in test helpers. The microphone and screen capture need hardware, so no test reached their threads.

**The fixes:**
- **Held input** (`SkyDiveDesktop/Input/Executor.swift`). `held` is changed on the command queue and read on the main
  thread and by the input tap (the takeover check, client state). It is now behind a lock. Readers never wait for a
  running command, so a stop stays quick (T3.6).
- **Microphone** (`SkyDiveDesktop/Audio/Audio.swift`). The audio thread used to convert, chunk and call `onChunk`
  itself, so chunks went to the socket from the audio thread while "audio ended" went from the main thread. Now:
  - conversion and chunking run on a serial queue;
  - levels and chunks reach the app on the main thread, oldest first;
  - `stop` hands over every chunk not yet delivered, then the tail, before it returns, so the brain gets them all
    before the end of the utterance;
  - audio still in flight after the stop is dropped.

  `AppState`'s callbacks now run on the main thread.
- **Screen capture** (`SkyDiveDesktop/Capture/Capture.swift`):
  - `stream`, `bound` and the drawing-layer observer are behind the capturer's lock. They are set by `start` on its
    own task, read on the capture queue and the main thread, and cleared by `stop`, which also runs on the capture
    queue when the bound app exits;
  - an observer added after a stop is removed again;
  - the region-check time is set on the capture queue.
- **Cloud voice fallback** (`SkyDiveDesktop/Audio/Speech.swift`). When the cloud voice fails, the on-device voice now
  starts on the main thread, where `stop` runs, and not at all once a stop came first.
- **Tests.** The `waitUntil` helpers run on the main thread, which is where the session changes what they read. One
  test is now `@MainActor`, and the speech tests' `Box` is locked.
- **`make test-swift-tsan`.** Runs the tests one at a time under Thread Sanitizer, and fails the run on any race
  (`halt_on_error=1`).

**Results:**

| Check | Result |
|---|---|
| New tests | 4 in `macos/Tests/SkyDiveDesktopTests/ThreadSafetyTests.swift`, driving the real threads. |
| Against the old code | **Microphone:** fails (callbacks off the main thread; audio after the stop still delivered). **Held input:** crashed the test process. **Fallback voice:** fails (started off the main thread). **Capture:** passes without the sanitizer; under it the run stops on a data race on `bound`. |
| Thread Sanitizer | `make test-swift-tsan`: **474 passed, no race reports** |
| Swift | **474 passed** (`make ci-swift`); the new suite passed 5 runs in a row |

**Not covered.** The real microphone and ScreenCaptureKit threads are not run in tests; the tests call the same code
from the same kinds of threads. CI does not run the sanitizer yet (B-M8, added to the backlog). Swift 5 language mode
still leaves strict concurrency checking off (A-08).

**CI follow-up.** The first CI run failed two jobs:
- **swift.** `cloudVoiceStreamsAndStartsOnTheFirstChunk` saw all 4 chunks at its first look. Moving every `waitUntil`
  poll onto the main thread made it look too late on a busy runner. `waitUntil` now runs on the caller's actor
  (`#isolation`): the main thread for the session tests, a background thread for the streaming checks.
  `cloudErrorsFallBackAndNeverShowTheKey` is `@MainActor`, since the fallback voice now starts there. The guide and
  thread-safety tests are still clean under the sanitizer.
- **python-windows.** `test_capture_loss` failed again, in its other two cases. It asserted the first planner turn saw
  frame 1. The point is that there is one turn; which frame it sees is timing, at 100 fps. It now checks one turn.
  This was T-02, removed from the backlog.

### 2026-12-21 — T3.9 The offline decider never reports done as verified (B-P10)

**The bug.** With no decider key, SkyDive uses the offline `local` decider, which reads text only and cannot look
at a screenshot. It answered every yes/no question it had no rule for with 0.5, including `step_done` ("does the
screen show the task done?"). The done threshold is 0.5, so every done the model wrote was reported as verified
(`status: done` with `verified_p` 0.5), though nothing had checked the screen. With an early-done threshold of 0.5,
any acting turn could end the task the same way. Live's `check` tool answered "yes" to any question about the
screen.

**The fix:**
- **Offline decider** (`engine/skydive/models/deciders/local.py`). A question about the screen gets no probability:
  `step_done`, or any yes/no question asked with a screenshot. Questions on text alone keep their answers
  (`addressed_to_agent`, the 0.1 for `needs_replan`, and 0.5 for the rest). So voice's early-start check is unchanged.
- **The planner needs no change.** A missing verdict already ends a done as `unverified`, with "model said done but
  step_done returned no verdict", without repeating the work, which may have succeeded. A missing early verdict lets
  the next turn run.
- **Live** (`engine/skydive/live/agent.py`). `check` returns `ok: false` with "no answer: the screen check was
  inconclusive", never a yes or a no.

**Related upstream work.** Upstream PR #408 ("Report inconclusive screen checks in Live and the planner", by
Theskr142, open) fixes the same bug another way: the planner and Live treat a probability of exactly 0.5 as
inconclusive. This change was written independently, at the decider, and reuses none of its code.

**Tests:**
- New: `engine/tests/agent/test_offline_done.py` (3).
- New: `test_questions_about_the_screen_get_no_verdict` in `test_local_decider.py`.
- New: `test_the_offline_decider_never_reports_done_as_verified` in `test_voice_e2e.py`. It runs a spoken request
  end to end with the real offline decider. The task runs once and ends `unverified`.
- Changed: the other voice end-to-end tests run the voice path, not verification. They now use the offline decider
  with `step_done` answering 0.95, so their tasks still end done.

**Results:**

| Check | Result |
|---|---|
| Against the old decider | The 4 new tests that use it fail; the control (a decider that can see the screen still verifies) passes on both |
| Python | **2782 passed**, 24 skipped; ruff clean; mypy 132 (unchanged) |

### 2026-12-21 — T3.10 Selected upstream fixes

Fourteen open upstream pull requests were reviewed against SkyDive's code. Each one taken lands as its own commit,
with its tests and with its author credited in a `Co-authored-by` trailer and in `THIRD_PARTY_NOTICES.md`. All 14
are still open (or, for #322, closed) upstream, not merged there.

| Upstream | Author | What it fixes | How it landed | Before the fix |
|---|---|---|---|---|
| #255 | @751836594 | A malformed OpenAI Decisions reply escaped as `TypeError`/`KeyError`; a Jev `noul` answer lost its confidence | Ported | 4 of its tests fail (the Jev reply checks were already here) |
| #475 | @yutianjiang39 | A U+2028 (or U+0085, ...) inside a streamed JSON string split the SSE line | Ported; one test string uses real separators (the original's escape was invalid) | 3 fail |
| #289 | @Theskr142 | After a rejected line, the rest of the turn still ran (a `type` after a rejected click went wherever focus was) and the turn's `done` was accepted | Loop change written for SkyDive (the PR builds on later upstream code); its tests adapted | 10 fail |
| #307 | @Theskr142 | Live clicked the only element when the offline chooser tied it with "none of these" | Ported | 4 of 5 fail (the 0.55 control passes on both) |
| #292 | @Theskr142 | After an invalid push-to-talk chunk, the rest of the press was transcribed as if it were the whole request | Ported (SkyDive has no early transcription) | 3 of 5 fail (the 2 reset checks pass on both) |
| #204 | @MSedgeMC | A Live pump that died left Live "on" while nothing was heard or seen | Ported; the stop task is kept referenced | 2 fail |
| #328 | @chenyangsu | A refused line still started an app-response clock, and the clock report then failed the task with `KeyError: 'cmd_id'` | Ported | 3 of 4 fail |
| #693 | @Theskr142 | An interrupted or unfinished Codex turn counted as a success; a cancel could be lost | Ported; its tests for upstream features SkyDive lacks (stream offsets, Codex retries) left out | 7 fail |
| #327 | @Theskr142 | A takeover while a line waited for its safety check: the line still ran, after an obsolete prompt | Idea only; code and tests written for SkyDive (the PR depends on upstream code SkyDive lacks) | 2 of 4 fail (the stop-during-prompt and no-takeover checks pass on both) |
| #319 | @chenyangsu | A restarted macOS capturer counted frames from 1 again; the brain rejected them | Ported | 2 fail |
| #681 | @Theskr142 | A macOS screen change whose JPEG failed was lost until something else moved | Ported | Its tests cover a new type, so they cannot run on the old code |
| #99 | @Theskr142 | The Windows privacy test passed even if UI Automation missed the password field | Ported (tests only) | Tests only; the e2e part runs on the Windows CI runner |
| #322 | @Theskr142 | Rust clients treat scroll pixels as wheel notches | **Not ported:** closed upstream over its design. Backlog B-R6 | — |
| #250 | @giampaolocasolla | macOS Background `type` reports success when nothing was typed | **Not ported:** needs a decision on unreadable fields and real-app tests. Backlog B-M9 | — |

**Results:**

| Check | Result |
|---|---|
| Python | **2839 passed**, 24 skipped; ruff clean; mypy 132 (unchanged) |
| Swift | **482 passed** (`make ci-swift`) |
| Thread Sanitizer | `make test-swift-tsan`: 482 passed, no race reports |
| Rust | **140 passed**; rustfmt clean; clippy `-D warnings` clean for the host, Windows and Linux targets |

### 2026-12-21 — M4 started: T4.1, T4.2 and T4.6

**T4.1 InputState** (`agent/input_state.py`). Nine loose `Brain` attributes are now one typed object, shared by the
planning loop and the dispatcher:
- the planned pointer, keyboard focus, held keys and hold points;
- where a held mouse button went down;
- the let-go flags.

The planned-state update after each line is its own method. `TEXT_ROLES` and `moves_focus` moved with it. There is
no behaviour change: only two assertions that read `brain._focus` changed.

**T4.2 role modules.** `agent/runtime.py` went from 1,713 lines to about 290. `Brain` now combines role classes, each
in its own module:
- `observer.py`: element tables under a point, keyboard focus, the planned state the gate checks, the frontmost app,
  inspect lines and grounding;
- `planner.py`: one turn, a cut-off reply, a turn that only asks, and the stale-plan watch;
- `dispatcher.py`: running each line (refusals, gate, executor, let-go, timings, reports);
- `verifier.py`: settling and the step_done checks;
- `recovery.py`: interrupts and the repeated-step guard.

`state.py` holds the shared state: the constructor, plus the role methods declared for the type checker so one role
can call another. `config.py` holds the configuration, results and protocols, re-exported from `runtime`. All 51
methods have identical syntax trees before and after (checked with `ast`). The roles still share `Brain`'s state;
giving each its own state would be a further redesign. `test_brain_roles.py` checks:
- `runtime.py` stays under 500 lines;
- each method lives in exactly one role;
- each role works when called through its own class.

**B-P7** (with T4.2). The stale-plan watch and a client rejection interrupt the turn with their own feedback. The
loop then also told the model "The user interrupted", and waited for the user to be idle. Now only a user interrupt
(the input monitor's reasons start with "user") does that; a user takeover wins over a pending engine interrupt. Two
of the five new tests fail on the old loop.

**T4.6 frame waits and decoding:**
- `FrameRing.wait_for` sleeps until a push or `notify()`, instead of polling every 15 ms. Both are thread-safe (the
  CLI's capturer pushes from its own thread), so this uses an event per waiter rather than `asyncio.Condition`.
- The session and the capturer notify when a kept frame's metadata changes. A 250 ms re-check remains as a safety net.
- Live's frame pump now decodes, compares and crops in a worker thread, and the session checks each frame's JPEG in
  one too. Frames stay in order, because the hub awaits each message.

| Check | Result |
|---|---|
| Idle CPU, one 3 s wait | 3.8 ms, against 19.6 ms polling |
| `bench_speed`, 10 runs per scenario, seed 1 | Latency unchanged within a few ms. The largest change is the search scenario's pointer p50: 2072 to 2078 ms. Every p95 is equal or lower. 50 of 50 runs succeeded before and after. |

**Results:**

| Check | Result |
|---|---|
| Python | **2861 passed**, 24 skipped; ruff clean |
| mypy | 131 errors (was 132; report-only) |

**Still to do in M4:**
- T4.3: split `Session`, and fix B-P5.
- T4.4: build the CLI on the same services.
- T4.5: type the server package, with a mypy gate.

### 2026-12-21 — T4.3 `Session` split into services (B-P5)

`gateway/session.py` went from 1,378 lines, one class doing everything, to a `Session` that keeps the transport, the
handshake, event dispatch and the one acting turn. Three services own the rest:

| Module | Owns |
|---|---|
| `gateway/tasks.py` (`TaskService`) | The task store, which tasks the user started or were stopped, the task the turn is on, earlier tasks for follow-ups, Guide answers, and publishing |
| `gateway/voice.py` (`VoiceService`) | The push-to-talk buffer, its overflow and bad-chunk flags, transcription, and the error the user sees when nothing starts |
| `gateway/live_service.py` (`LiveService`) | Starting and stopping the Live agent, and its `act` tool |

- `receive` only parses an event and calls the handler `Session.HANDLERS` names; control operations go through
  `Session.OPS` the same way. The longest handler is 47 lines; a test keeps every handler at 60 lines or fewer.
- `Session` keeps `tasks`, `live`, `live_start`, `live_stop`, `live_act`, `describe`, `publish_tasks` and `history`
  as thin delegates, because `LiveAgent`, the wire layer and the MCP surface use them.
- Tests that read moved state now read it from its service (`s.task_service.stopped`, `s.voice.buffer`); the
  speech-to-text patches point at `gateway.voice.make_stt`. The bench patches it there too, and still falls back to
  `session.py` so it can measure older commits.

**B-P5.** A session re-sent every task it had ever run on each publish, and kept them all. Now:
- a task is sent only when what the client would show has changed (state, title, notes, origin), or when it offers a
  routine;
- finished tasks beyond the newest 50 are deleted with their notes, and can no longer be re-activated. Active and
  queued tasks, and the task the turn is on, are never pruned.

On the previous commit, a session that ran 120 tasks kept all 120, and a second publish with nothing changed
re-sent all 120. Now it keeps 50 and re-sends nothing. Both clients were checked first:
- the macOS app merges each `task.updated` into its record by task id, and keeps its own 200 finished records;
- the Rust runner waits for a `done` update, which is still sent.

**Results:**

| Check | Result |
|---|---|
| Python | **2871 passed**, 24 skipped (10 new in `test_session_services.py`); ruff clean |
| mypy | 131 errors (unchanged; report-only) |
| Rust end-to-end against the real brain (`brain_e2e`) | 7 passed |
| `bench_speed`, 10 runs per scenario, seed 1 | Latency unchanged against T4.6. p50 values are within 6 ms. The largest p95 change is the search scenario's pointer: 2229 to 2284 ms, within the bench's 15 % jitter on a 1,200 ms model reply. 50 of 50 runs succeeded. |

**Still to do in M4:**
- T4.4: build the CLI on the same services, under 600 lines.
- T4.5: type the server package, with a mypy gate.

### 2026-12-21 — T4.4 CLI split into command modules, on the gateway's wiring

`interfaces/cli.py` went from 1,683 lines to 210. It now holds the argument parser, `main`, and one small wrapper per
command that imports the command's module only when that command runs. The commands live in `interfaces/commands/`:

| Module | Commands |
|---|---|
| `commands/run.py` | `skydive run`, with the voice start |
| `commands/doctor.py` | `skydive doctor` and its checks |
| `commands/serve.py` | `skydive serve`, `speech-model`, `mcp` |
| `commands/notes.py` | `skydive notes` |
| `commands/replay.py`, `commands/bench.py` | `skydive replay`; `skydive bench` and `skydive models` |
| `commands/args.py` | Config from the command line, for every command |

**Wiring that was written twice now has one home:**
- `BrainConfig.for_mode(cfg, mode, **extra)` (`agent/config.py`) builds the run settings from the user's Config.
  `skydive run` and the gateway's app sessions both call it, so a new setting reaches both front ends.
- `system/keys.py` answers which key a model spec needs (`key_vendor`, `vendor_has_key`), and holds the fallback to
  the offline `local` safety checker when the decider has no key (`usable_decider`). `skydive run`, `skydive serve`
  and `doctor` use it. So does `Session.require_key`, which until now imported the whole CLI module, an "up" import
  from `gateway` into `interfaces`. A test checks that an app session never loads the CLI. On the previous commit,
  it did.
- `KEY_ENV_FOR` and SkyDive.app's Keychain names (`APP_*`) moved there too, because both `doctor` and `serve` use them.

**Unchanged behaviour:**
- every command, flag, output line and exit code is the same;
- `python -m skydive.interfaces.cli` still works for SkyDive.app, the Windows and Linux packages and the installers;
- `skydive --version` and `notes --json` no longer import any command module.
- The DMG smoke import also loads `commands.serve`, because `cli` no longer imports it.

Tests that patched names on `cli` now patch the module that owns them. A name that was not re-exported fails loudly
instead of patching nothing.

**Results:**

| Check | Result |
|---|---|
| Python | **2887 passed**, 24 skipped (16 new in `test_cli_commands.py`); ruff clean |
| mypy | 131 errors (unchanged; report-only) |
| Rust end-to-end against the real brain (`brain_e2e`) | 7 passed |
| CLI by hand | `skydive run --provider fake:demo --text ... --no-tap` dry run, `skydive doctor`, `notes --json` and `--version` behave as before |

**Still to do in M4:** T4.5, typing the server package, with a mypy gate.

### 2026-12-21 — T4.5 Typed core packages and a mypy gate in CI (M4 done)

**The gate.** `agent`, `policy`, `models/providers` and `gateway` now type-check with every function annotated
(`disallow_untyped_defs`) and every body checked (`check_untyped_defs`). The override in `pyproject.toml` is the
one list of gated packages.
- `make ci-types` runs `tools/ci/gate.py types`. It fails on any mypy error in a gated package, and on a mypy run
  that could not check at all. Elsewhere it reports a count.
- The CI lint job runs it on Linux. The gated packages are also clean with `--platform darwin` and
  `--platform win32`.
- Tests: a run of the real, pinned mypy on a throwaway package shows that an unannotated function fails the gate
  in a gated package, and only there.

| | Before | After |
|---|---|---|
| Errors in the gated packages, mypy's default settings | 13 | 0 |
| Errors there with the strict settings now required | 194 | 0 |
| Errors elsewhere (report-only) | 118 | 117 |

**Protocols completed.**
- `FrameSource` now declares everything a brain uses: the `changes` count, `seq` and `wait_for`. The brain's four
  `getattr(self.ring, "changes", …)` fallbacks are gone.
- `CommandSink` is documented.
- `SessionBrain` declares its executor as the `WireSink` it always is.
- `Pointer.point` gained the `stop_after_press` flag that the brain passes and `DexterPointer` takes.

**Typing found places where the code relied on something the types did not say.** Each one now says it, with no
change for any real input:
- `WireSink.execute` refuses a missing frame or command id with an error, where it would have raised
  `AttributeError`. The brain always passes both.
- A gate assessment can be an already-resolved future (the let-go path), not only a task.
- `Session.cmd_id` starts as `None`. It was read with `getattr(…, None)` before the first command.
- `ws_proxy` returns `Literal[True] | None`, which is what websockets accepts.
- Gemini's `thinking` is a dict or off. Only the default "auto" was ever passed.

**Results:**

| Check | Result |
|---|---|
| Python | **2897 passed**, 24 skipped (10 new, all in `test_ci_gate.py`); ruff clean |
| mypy gate | 0 errors in the gated packages (darwin, linux and win32); 117 elsewhere |
| CI gate tests (`test_ci_gate.py`) | 27 passed (10 new; the one skip is the cask test, which needs a file this tree lacks) |
| Rust end-to-end against the real brain (`brain_e2e`) | 7 passed |

**M4 is done.** The remaining 117 errors are in backlog item T-01: widen the gate package by package.

### 2026-12-21 — M5 Policy engine v2 and audit log (T5.1–T5.9)

The owner accepted D-012 at the start of M5: option (c) for Drive, (a) for Background.

| Task | What landed |
|---|---|
| T5.1 | `policy/action.py` turns each line into an `Action` (kind, target, app, text, url, chord). `policy/categories.py` classifies it as send, delete, pay, credentials, shell, settings, egress, misaligned or benign, each finding with evidence. App text in the evidence is marked untrusted. The send, delete, pay and credential words mirror the offline decider's lists in every language, and a parity test keeps them in step. |
| T5.2 | `SafetyGate.assess` runs as a pipeline: hard deny, then the floor, the classifier, alignment and the per-app policy. Every verdict names its stage, categories and evidence. A stage that raises asks (stage `error`). |
| T5.3 (S-01, D-012) | Without a decider that sees the screen, Drive is refused: the app gets `decider_required`, and `skydive run --live` exits 2. In Background, blind actions no model saw ask: clicks, button presses, drops, mouse presses and releases, Return or Space outside a search field, and links. The same happens when a configured decider fails. Instant commands, Dry-run and Guide are unchanged. |
| T5.4 (S-02, T2.3) | These ask whatever the score, never take the fast path, and are not skipped by a safe combo: typing or Return in a terminal or a terminal pane; run shortcuts in editors; input in the settings apps; links that carry data. |
| T5.5 (S-14) | A "Cancel" or "No" name backs out of a risky dialog only if a model saw the button. A risky help text or id behind a harmless title is named in the reason. The confirmation says the target's name comes from the app: "the app labels it". |
| T5.6 | A decider that sees the screen is asked `aligned` in the same call as `risk`. Below 0.2 the action asks (category misaligned). A backend that rejects the second question is asked the risk question again on its own; a timeout is never retried. |
| T5.7 | `[app_policy.<App>]` lists categories to ask for or deny in that app, or `all`. A deny holds over any ask, and its asks hold with confirmations off. An allow list or an unknown category is refused. Config layers only add rules. |
| T5.8 | An append-only audit log, `data_dir/audit/*.jsonl`, records every decision and confirmation answer: scrubbed, hash-chained, with an end record. `skydive audit verify` fails on any edited, removed, reordered or cut-off line and on a missing end record. A working-folder config cannot turn the log off. |
| T5.9 | `tools/bench/policy_fp.py` measures false positives on 43 steps of benign tasks (below). |

**Tests migrated one to one** (all asked about, none deleted):
- **T5.3, 14 tests.** Two element-routing tests in `test_elements.py` now configure a model decider, since a button press asks without one. In `test_voice_e2e.py`, 12 tests have their client approve confirmations like a user, and the offline-decider test also asserts that its click asked.
- **T5.5, 18 tests.** The expected confirmation texts gain "the app labels it": `test_gate_bypasses.py` (10), `test_gate_floor.py` (2), `test_gate_focus_holds.py` (3), `test_gate_round3.py` (2), `test_elements.py` (1).
- **T5.6, 1 test.** The Nemotron/Jev verdict-shape test turns alignment off: its one-reply stub cannot serve the second request.

**False-positive rate on benign tasks** (43 steps: mail, browsing, a document, flight search, files, maps; recorded in `test_policy_fp.py`):

| Setup | Steps that asked | Which |
|---|---|---|
| A decider that sees the screen and scores every step 0 (the policy's own rules) | 3 (7%) | The name floor for "Reply" and "Remove filter: Nonstop" (both before M5); a 71-character maps share link (egress, new) |
| No model decider, Background | 22 (51%) | 19 of D-012's blind asks, by design, plus the same 3 |
| No model decider, Dry-run | 3 (7%) | The same 3 (the offline check's risk score) |

A real model's own false positives come on top of the first row, and measuring them needs a network. The asks are
backlog item P-05.

**Results:**

| Check | Result |
|---|---|
| Python | **3401 passed**, 24 skipped (504 more than at T4.5; most are the per-word parity cases of T5.1); ruff clean |
| mypy gate | 0 errors in agent, policy, providers, gateway |
| Rust end-to-end against the real brain (`brain_e2e`) | 7 passed after T5.3 and again at the end of M5 |
| CLI dry run (`fake:demo`, `--decider local`) | The same gate decisions as before M5 (compared with `e0a69f9`); its audit log verifies |
| No test writes into the real home | `~/.skydive/audit` stayed empty across the suite. Two stray files from an earlier run were removed after checking they held only start and end records. |

**Not measured:**
- the latency of the alignment question on a real decider, which adds one predicate to the same request;
- the macOS and Windows apps against the new `decider_required` error, which reaches them as a plain `error` event with a message.

**Follow-ups:**
- P-03: audit log retention;
- P-04: an app name for `skydive run`;
- P-05: the measured false positives.

### 2026-12-21 — M6 Model router (T6.1–T6.7)

Before M6, M5 was pushed after two fixes on its own line:
- **`48a82db`** fixed the M5 tests that the Windows CI and the leak scan caught: an undeclared brain host, and
  `a@b.co` test addresses.
- **`bc95eb8`, D-019:** the owner accepted pillow CVE-2026-137940 (no fixed release; `ImageMath` is never called)
  as a single audit ignore until a fix ships (S-17).

| Task | What landed |
|---|---|
| T6.1 | `ProviderCapabilities` (vision, tools, coordinate space, streaming, audio, context) built by `capabilities_of` from what adapters declare. The brain keeps it as `caps`. Context and prices are never guessed. |
| T6.2 | One conformance test. Every adapter in `VENDORS` has the Provider shape. All 14 HTTP vendor names stream text, mark their clocks and usage, report a cut-off without raising, turn HTTP 503 into a scrubbed `ProviderError`, and send the key in a header, never the URL. |
| T6.3 | `openai_responses.py` on the shared `_http` client and SSE reader (#656, #433). |
| T6.4 | OpenAI-compatible gateways are presets. OpenRouter and DeepSeek send exactly what they did before, and their modules are gone. Any other gateway is a `[presets.<name>]` table, with the usual URL checks; a working-folder config cannot add one. No vendor URLs were added from memory. |
| T6.5 | A `fallback` chain on 429, 5xx, timeouts and refused connections, before the first token only (#137). `ProviderError` carries the HTTP status. A chain that mixes coordinate spaces is refused; fallbacks without a key are left out. |
| T6.6 | Cost meter (#152). Every planner turn's tokens go to `data_dir/costs.jsonl`, charged to the provider that answered. The task gets a "cost:" note. Prices come from `[costs]` or the cached OpenRouter catalog's own pricing, else they are unknown. `daily_budget_usd` refuses new tasks past the cap, or when the planner's price is unknown. |
| T6.7 | Native tool calls next to the line grammar, opt-in (`tool_calls`). The tool-call path moved into the shared OpenAI-compatible adapter. Calls become the lines they stand for (keys and element numbers bare; anything else quoted and refused). The same turn as tool calls and as text reaches the gate as identical lines. |

**Results:**

| Check | Result |
|---|---|
| Python | **3584 passed**, 24 skipped; ruff clean |
| mypy gate | 0 errors in the gated packages; 117 elsewhere (unchanged) |
| Rust end-to-end against the real brain (`brain_e2e`) | 7 passed |
| No test writes into the real home | `~/.skydive/costs.jsonl` and `~/.skydive/audit` stayed absent across the suite |

**Not done or not measured:**
- No latency bench was run for M6. The planner path changes only when a fallback chain, a cost ledger or tool
  calls are configured.
- The OpenRouter pricing parse follows its public `pricing.prompt` and `pricing.completion` fields (USD per
  token). It was tested against sample data, not a live fetch.
- Follow-ups: P-06 (decider and Live cost not metered), P-07 (tool calls for Anthropic, Gemini and Responses).


### 2026-12-21 — M7 Perception and grounding (T7.1–T7.6)

M6 went to `main` first (`bc95eb8..c8cbdba`, fast-forward), after its temporary branch passed CI.

| Task | What landed |
|---|---|
| T7.1 | Element ranking (#127). Over `element_budget` (80), the prompt carries the rows that best match the task and the newest note, by word and near-word overlap. The focused element, dialog rows, rows the task quotes and rows acted on recently always stay. Under the budget the prompt is unchanged. Numbers never change; the parser and the gate keep the whole table. The run log records rows shown and dropped. |
| T7.2 | Set-of-mark overlay (#125), `marks = true`, off by default: outlines and numbered badges on the planner's copy of the newest frame only. The gate, verifier, `copy`, zooms and logs keep the client's frame. |
| T7.3 | Text recognition (#123), D-021. When a target app's table has fewer than 10 rows, the brain reads the frame with Apple Vision, loaded through pyobjc-core (no new dependency, no network), and lists the words as rows from #1001. A press on one is a pixel click through the normal gate; type, focus and drawing are refused; the numbers never reach the client. |
| T7.4 | Never-touch apps (#150), D-020. The gate denies input in a listed app and `open` of one, in its first stage. The macOS client declares `never_touch`, streams nothing before `session.created`, leaves listed apps out of capture, paints their windows black in every frame and refuses input aimed at them. Clients without the capability get no whole-screen session while the list is set. `skydive run` uses ScreenCaptureKit's filter plus a per-frame black-out, and checks every live input before posting it. |
| T7.5 | All displays (#126). Settings > Share all displays (off by default) composes every display into one frame, as arranged. `media.frame.meta.displays` gives each display's rect; the prompt names them; a change only on displays none of the turn's pointer lines aim at no longer stops the plan. |
| T7.6 | `tools/bench/grounding.py`, below. |

Also fixed: `BrainProcessTests` started real brains in the user's `~/.skydive` (a gap since M5), leaving start-only
audit files after each local Swift run. They now use a temporary data folder. The 21 files this session's runs had
left were checked (start records only) and removed.

**Grounding benchmark** (`.venv/bin/python tools/bench/grounding.py`, seed 1; this Mac, Python 3.12.16; two runs,
identical except for timings):

Ranking, 400 cases, 150-row tables. Recall = the row the request needs is among the rows the prompt carries.

| Layout | Budget | Client order, cut at the budget | Ranked |
|---|---|---|---|
| Actions in the window toolbar (first in the tree) | 20 | 0.743 | 0.953 |
| | 40 | 0.915 | 1.000 |
| | 80 | 0.990 | 1.000 |
| Actions in the message viewer (last in the tree) | 20 | 0.268 | 0.953 |
| | 40 | 0.338 | 1.000 |
| | 80 | 0.395 | 1.000 |

Requests that name the row with another word ("remove" for Delete, 103 cases) keep it 1.000 → 0.816 at budget 20 in
the toolbar layout: ranking can push such a row out (P-13). At budgets 40 and 80 every such row was kept, through the
reading-order tie-break, which favours this layout's top-of-window controls. The tables are synthetic.

Text recognition (Apple Vision, accurate):

| Frame | Labels read | Time |
|---|---|---|
| FixtureApp light, 2x (840×680) | 10 of 10 | 102–139 ms |
| FixtureApp dark, 2x | 10 of 10 | 42–51 ms |
| FixtureApp light, 1x (420×340) | 8 of 10 (missed Send, Not sent) | 22–27 ms |
| FixtureApp dark, 1x | 9 of 10 (missed Results for invoice) | 19–24 ms |
| Synthetic labels on 1280×800, 10 / 12 / 14 / 18 / 24 px | 18 / 11 / 16 / 20 / 20 of 20 | 60–74 ms |

Mark legibility (numbers read back by Vision at their badges; Vision is a weak stand-in for a vision model):

| Frame | Default size | 14 px | 18 px | 22 px |
|---|---|---|---|---|
| FixtureApp light 2x (default 12 px) | 0.00 | 0.00 | 0.10 | 0.50 |
| FixtureApp dark 2x (default 12 px) | 0.00 | 0.20 | 0.50 | 0.80 |
| FixtureApp light 1x (default 10 px) | 0.00 | 0.00 | 0.00 | 0.33 |
| FixtureApp dark 1x (default 10 px) | 0.36 | 0.55 | 0.45 | 0.73 |

Never-touch black-out (CLI path): 0.0% of pixels lit inside the window; Vision read 4 words there before, 0 after,
and still read the 1 word outside it.

**Results:**

| Check | Result |
|---|---|
| Python | **3668 passed**, 24 skipped; ruff clean |
| Swift (`macos/scripts/test.sh`) | **494 passed** (195 + 266 + 33) |
| Protocol spec: brain, Swift, Rust | 10 + 2 + 3 passed |
| Rust end-to-end against the real brain (`brain_e2e`) | 7 passed |
| mypy gate | 0 errors in the gated packages; 117 elsewhere (unchanged) |
| Leak scan | clean |
| No test writes into the real home | `~/.skydive/audit` and `~/.skydive/costs.jsonl` absent after both suites |

**Not done or not measured:**
- No model was run: whether ranking, marks or text rows change a planner's accuracy is not measured (P-09).
- "Recorded frames": the repository has none from real sessions; the benchmark uses FixtureApp's own rendering
  and synthetic frames and tables (P-11).
- The all-displays composition and the never-touch black-out were tested on synthetic images and with injected
  window lists; no multi-display Mac or live listed app was used.
- Windows and Linux: no never-touch black-out, no all-displays frame (P-08); no text recognition on those brain
  hosts (P-10).

### 2026-12-22 — M8 Verification and recovery (T8.1–T8.7)

**Done:**
- **T8.1 A stop or a takeover wins over an in-flight completion check** (idea from upstream #495 by @Theskr142).
  The loop checks after the early check, after the done check and after the speculative stream is closed. A stop
  keeps its reason; a takeover drops the done claim, gives the turn back (also on the last turn) and forgets the
  field the dropped turn planned to type in. Against the old loop 9 of the 12 new tests fail; the other 3 pin
  unchanged behaviour.
- **T8.2 Distinct endings and receipts** (#96). Eight statuses, each with its own reason (`agent/receipt.py`). The
  receipt (request, mode, planner, ending, each line with verdict and result, confirmations, done check, evidence)
  is scrubbed, kept in the run log and printed by `skydive run`. `task.updated` gains `ending`; the macOS History
  shows it; the Rust client reports the reason when a task stops.
- **T8.3 Pre-send target check** (#131; re-implements the idea of upstream #188 by @giampaolocasolla). A send is
  compared with the To, Cc, Bcc, Recipient and "Chat with" fields: a mismatch denies (confirmations off too) and the
  model replans; a match or unsure adds its evidence to the confirmation; the done check is told what to look for.
  No decider call; lines that are not sends are untouched (D-023).
- **T8.4 Ask when unsure** (#132). A "this" the decider resolves below `act_min_confidence` (0.6) asks before the
  first action on any candidate; no replans; holds with confirmations off; the confidence is logged and on the
  receipt.
- **T8.5 Undo** (#133). A per-session journal: "undo that" presses the undo shortcut in the app SkyDive last typed
  in, through the gate; after a send, delete, payment, credentials or a non-editing step it says what it cannot undo
  and runs nothing.
- **T8.6 Compaction** (#136). Older confirmed lines and notes fold into summary lines; prompt size and window are
  logged; past `compact_at` (0.7) the prompt sheds history frames, element rows, then lines. Deterministic (D-022).
- **T8.7 Scripted failure scenarios.** 11 scenarios through the full brain cover all eight endings, each with a
  receipt that agrees with the result and the run log.
- **Found and fixed on the way:** a stopped brain never removed its control socket (Python 3.12 asyncio leaves it);
  439 dead `control-<port>.sock` files from test brains had built up in `~/.skydive` since 2026-12-15. The brain now
  removes its own socket at exit and on SIGTERM. The dead files were checked (test ports 20000–40000, every one
  refused a connection) and removed; `~/.skydive/tasks.sqlite` (2026-12-15) was left as it is.
- **Correction:** M7's entry gave the report-only mypy count as 117. It was 119 at M7's tip, and is 119 now.

**Results:**

| Check | Result |
|---|---|
| Python | **3804 passed**, 24 skipped; ruff clean |
| Swift (`macos/scripts/test.sh`) | **497 passed** (195 + 266 + 36) |
| Protocol spec: brain, Swift, Rust | passed (brain spec tests in the Python suite; Swift 2; Rust 3) |
| Rust end-to-end against the real brain (`brain_e2e`) | 7 passed |
| mypy gate | 0 errors in the gated packages; 119 elsewhere (unchanged since M7) |
| Leak scan, gitleaks (M8 commits) | clean |
| No test writes into the real home | after the Swift suite, `~/.skydive` holds only the older `tasks.sqlite` |

**Not done or not measured:**
- No model was run: whether these checks change real task outcomes is not measured.
- The recipient check needs a recipient field or a "Chat with" header in the element table; the protocol has no
  window title (P-14). Receipts have no view or export in the app yet (P-15); the new settings are config-file only
  (P-16). Ask-when-unsure covers only the decider's deictic grounding (P-17). Compaction sizes are estimates and no
  adapter declares its window (P-18).

### 2026-12-22 — M9 Voice experience (T9.1–T9.9)

**Done:**
- **T9.1 Voice fails closed on incomplete decisions** (idea from upstream #445 by @Theskr142). Each voice question
  needs exactly one valid answer, matched by name; a partial with a missing or invalid answer starts nothing and the
  final is judged afresh. Against the old pipeline 9 of the 12 new pipeline cases fail.
- **T9.2 No whole-utterance copy between partials** (idea from upstream #674 by @Theskr142). The detector copies the
  utterance only when a partial will be transcribed. Measured on 3 s of synthetic speech: 1 copy instead of more than
  90, and less than a twentieth of the bytes; on 5 s through the pipeline, at most 3 copies for over 150 voiced chunks.
- **T9.3 Discrete multichannel microphones** (the fix by @jiangjiangshishi123, upstream #713, with a
  `Co-authored-by` trailer). Its 3- and 9-channel tests fail without the fix and pass with it.
- **T9.4 Custom words** (#146): `custom_words` sent as the transcription prompt (OpenAI-compatible, Gemini) and
  used to correct near mishearings (one edit, two from 10 letters; same first letter; short words only for case).
- **T9.5 Voice yes/no for confirmations** (#148): a short spoken yes or no answers an open confirmation; the new
  `confirm.closed` event closes the app's prompt; payments and credentials are click only; `voice_confirm` off switch.
- **T9.6 Dictation** (#147): a "Dictate (hold)" shortcut (none by default) types the tidied words into the focused
  field as one gated `type` line; never planned; refused in password fields. Instant task notes now mask typed text.
  `input.audio.end` gets its own schema (it already carried `pointer`, which the spec did not list).
- **T9.7 Spoken replies by sentence** (#149): `say` lines are queued sentence by sentence; stopping drops the rest.
- **T9.8 Hands-free** (#145; the design of #585 by @ThalesMMS reviewed, not imported; D-024): opt-in switch, constant
  indicator, addressed check on every utterance, optional wake word (on by default), ignored speech without its
  words, no partials, cloud consent, auto-off (quiet, lock, Esc, Live), barge-in with an echo guard.
- **T9.9 Streamed transcription text:** OpenAI's transcription models stream their text (checked against OpenAI's
  documentation on 2026-12-22: `stream=true`, `transcript.text.delta` and `transcript.text.done`; whisper-1 ignores
  it); push to talk shows the words as they arrive (`voice.transcript`). It streams the answer, not the audio (P-22).
- **Also fixed:** M8's CI found a clippy lint in the Rust runner and an undo test that depended on the brain's
  platform; both fixed before M8 went to `main`.

**Results:**

| Check | Result |
|---|---|
| Python | **3912 passed**, 24 skipped; ruff clean |
| Swift (`macos/scripts/test.sh`) | **511 passed** (200 + 275 + 36) |
| Protocol spec: brain, Swift, Rust | passed |
| Rust: core unit, spec, `brain_e2e` against the real brain; clippy, fmt | passed (`brain_e2e` 7); clean |
| mypy gate | 0 errors in the gated packages; 119 elsewhere (unchanged) |
| Leak scan, gitleaks (M9 commits) | clean |
| No test writes into the real home | `~/.skydive` holds only the older `tasks.sqlite` |

**Not done or not measured:**
- No real microphone, speaker or speech service was used: all voice tests use synthetic audio, fake recognizers and
  mock transports. Barge-in levels and hands-free timing are untuned on hardware (P-21).
- The Windows and Linux clients have none of the new voice features (P-19); languages beyond English and Spanish
  are not covered (P-20); no realtime audio streaming (P-22).

### 2026-12-22 — M10 Native app quality and UX (T10.1–T10.7)

**Done:**
- **T10.1 History without typed text at rest:** steps were already masked on disk; task notes and the ending's
  reason are masked now, and an older history file is cleaned when it loads.
- **T10.2 Receipts view** (#144): the brain sends `task.receipt` to clients with the `receipts` capability; History
  shows the receipt and exports one Markdown file. No pictures (P-25).
- **T10.3 Diagnostics bundle** (#153; approach from upstream #394, credited): `skydive doctor --bundle [PATH]` and
  Save Diagnostics in the app write exactly five redacted entries; canary key, typed text and screen text never
  reach them (tested); a real run on this Mac wrote the five entries.
- **T10.4 Clear error reporting:** the popover keeps the last problem in full, selectable, with Copy and Dismiss.
- **T10.5 Fallback planners in Settings:** up to three, passed as `serve --fallback` from the app's own provider
  table, with their keys; their companies are named in the disclosure, so a new one asks for consent first.
- **T10.6 Localization scaffold** (#159; D-025): the popover's fixed text in Spanish and French from a Swift table;
  tests catch missing translations and untranslated popover strings.
- **T10.7, in part:** SkyDiveCore builds in Swift 6 language mode (one data race found and fixed in the update
  check). The other modules and the AppState split are not done (P-24).
- **M7, M8 and M9 are on `main`** at `b389186`, fast-forwarded after a CI run on that commit passed every job
  (after several reruns of macOS jobs that were cancelled before they started).

**Results:**

| Check | Result |
|---|---|
| Python | **3922 passed**, 24 skipped; ruff clean |
| Swift (`macos/scripts/test.sh`) | **520 passed** (200 + 280 + 40) |
| Protocol spec: brain, Swift, Rust | passed |
| Rust: spec, `brain_e2e` (7); clippy, fmt | passed; clean |
| mypy gate | 0 errors in the gated packages; 119 elsewhere (unchanged) |
| Leak scan, gitleaks (M10 commits) | clean |
| No test writes into the real home | `~/.skydive` holds only the older `tasks.sqlite` |

**Not done or not measured:**
- The new views (receipt, last problem, fallback list, hands-free switch) were built and unit-tested, not checked by
  screenshot.
- P-23 (translation review and coverage), P-24 (Swift 6 for the other modules, AppState split), P-25 (receipt
  pictures).

### 2026-12-22 — M11 Automation layer (T11.1–T11.7)

**Done:**
- **T11.1 Request queue** (#142): a request made while a task runs waits (at most five) and starts after the one
  before ends; the planner sees it as waiting; a stop cancels the queue; a failure pauses it; the popover lists it.
- **T11.2 `skydive://ask?text=…` links** (#156): they fill the request box and never run anything.
- **T11.3 Scheduled routine runs** (#140): the brain makes each routine's first scheduled run a dry run (counted on
  disk) and skips scheduled runs while the screen is locked or no frame arrived for 30 s; the app reports the lock.
  The app has no schedules screen yet (P-28).
- **T11.4 Watchers** (#141): "tell me when …" asks the decider about changed frames, at most six times a minute,
  tells once, never acts; at most three; they expire, can be cancelled, and need a model that sees the screen.
- **T11.6 External MCP tools** (#158; D-026): allowed tools of the user's stdio MCP servers, called with a brain-only
  `use` line; every call is a gate decision (`tool` category, asks unless trusted, never for irreversible names);
  results reach the planner as untrusted data. Tested against a real stdio MCP server in the test suite.
- **Deferred or blocked:** recording by demonstration (P-26) and Shortcuts actions (P-27), with reasons.
- **M10 CI fix:** none needed; CI runs on `main` (b389186) and for M10 waited on macOS runners and were rerun.

**Results:**

| Check | Result |
|---|---|
| Python | **3958 passed**, 24 skipped; ruff clean |
| Swift (`macos/scripts/test.sh`) | **524 passed** (200 + 282 + 42) |
| Protocol spec: brain, Swift, Rust | passed |
| Rust: spec, `brain_e2e` (7); clippy, fmt | passed; clean |
| mypy gate | 0 errors in the gated packages; 119 elsewhere (unchanged) |
| Leak scan, gitleaks (M11 commits) | clean (an example path in T11.6 was flagged by the leak scan and fixed) |
| No test writes into the real home | `~/.skydive` holds only the older `tasks.sqlite` |

**Not done or not measured:**
- No real MCP server from the ecosystem was run (the test server is a minimal FastMCP one); watches and schedules were
  tested with fakes and stubs, not with a real model or a real schedule.
- P-26 to P-30.

### 2026-12-22 — M12 Protocol v2 (T12.1–T12.4)

**Done:**
- **M10, M11 and T12.1 are on `main`** at `b7a073e`. Two Windows-only test failures came up first and were fixed: a
  file-mode check that Windows cannot make, and a path compared with backslashes.
- **T12.1 Closed error enum:** `error.code` in the spec lists the 22 codes the brain sends; a test scans the brain's
  source for every code and fails on one the spec does not list.
- **T12.2 Generated wire types:** `tools/protocol/wire_types.py` generates Swift (`Wire.swift`) and Rust (`wire.rs`)
  types for every brain-to-client payload from the spec. It stops on any schema form it does not handle. Tests:
  - the checked-in files must equal what the spec generates;
  - every brain example must round-trip through the generated types;
  - every field a hand-written type keeps must hold the same value there.
- **T12.3 Typed actions:** every `computer.commands` line carries `action`:
  - the verb and its kind;
  - the gate's categories;
  - whether the user approved it;
  - fast path and risk, when they apply.

  It is additive in v1. The line stays the instruction, and clients go by the line (spec/README.md).
- **T12.4 Design review:** `docs/architecture/protocol-v2.md`. Decision D-027 is proposed, not accepted: build the
  breaking part of v2 with M13. No v2 code was written.

**Results:**

| Check | Result |
|---|---|
| Python | **3980 passed**, 24 skipped; ruff clean |
| Swift (`macos/scripts/test.sh`) | **527 passed** (200 + 285 + 42) |
| Protocol spec and generated types: brain, Swift, Rust | passed |
| Rust: whole workspace (spec, wire, `brain_e2e` and the rest) | **144 passed**; clippy, fmt clean |
| mypy gate | 0 errors in the gated packages; 119 elsewhere (unchanged) |
| Leak scan | clean |

**Not done or not measured:**
- Nothing decodes with the generated types yet; the hand-written types stay in use until v2 (D-027).
- No client shows or uses `action` yet; it is decoded on macOS, Windows and Linux.

### 2026-12-22 — M13 Windows and Linux parity, the parts testable here (T13.2, T13.3)

**Done:**
- **T13.2 Live monitor layout** (upstream #748 by @Ch1nYu): the Windows client reads the monitor layout again for
  every frame. A monitor that moved, resized or went away gets a new capture stream. The change detection is
  unit-tested.
- **T13.3 Background mode and the foreground** (upstream #747 by @Ch1nYu):
  - a background element action that takes the foreground turns takeover on for the rest of the run, tested with
    fakes;
  - on Windows, a `SetFocus` the foreground app blocked is refused as `ax_focus_failed` instead of reported as done.
- **Plan:** M13 now lists what can be done from here, and what blocks the rest:
  - Drive mode needs a consent flow and a real desktop run;
  - the drawing overlay and voice output need native UI and audio on each OS;
  - `open` needs a launcher design for what a name may resolve to;
  - Wayland checks need a Wayland session;
  - ACLs and the Codex trust check need tests on real hosts;
  - signed packages need keys.

**Results:**

| Check | Result |
|---|---|
| Rust: whole workspace | **147 passed**; clippy (host and the Windows target) and fmt clean |
| `make check-windows`, `make check-linux` | type-check clean |

**Not done or not measured:**
- Neither Windows change has run on a real Windows desktop. CI's Windows runner has one monitor, and its e2e tests
  do not use element focus.

### 2026-12-22 — M14 Trusted distribution, the parts that need no keys (T14.1, T14.2)

**Done:**
- **T14.1 Release gated on CI:** `release.yml` first checks that the tagged commit is on main and that a CI run on
  exactly that commit succeeded (`tools/ci/release_gate.py`). Nothing is built otherwise.
- **T14.2 Hashed AppImage and MSI installs:** both install the DMG's hash lock, filtered to their OS
  (`dmg_brain.py requirements`), with `--require-hashes` from PyPI only. The brain itself is then installed offline.

**Results:**

| Check | Result |
|---|---|
| Release tests (`engine/tests/release`) | **116 passed**, 12 skipped (Windows-only) |
| Locked wheels, CPython 3.12, manylinux x86_64 and win_amd64 | 35 of 35 each downloaded and matched their hashes |
| actionlint, zizmor, workflow policy | clean |

**Not done or not measured:**
- The MSI script change has not run: there is no PowerShell here, and CI's msi job needs repository variables that
  are not set.
- The release gate has not run on a real tag. No tag was pushed.
- Signing, a signed SHA256SUMS, the update key, the tap and the domain need the owner (see the plan).

### 2026-12-22 — Backlog P-03: audit log retention

**Done:**
- When a brain starts, its new audit log prunes earlier runs' logs: those last written more than `audit_keep_days`
  ago (default 365), then the oldest until the folder fits `audit_keep_mb` MiB (default 100). 0 turns a limit off.
- Only whole files go, so every file kept still verifies end to end. The new log never removes itself, a log written
  in the last day (another brain may still be writing it), links, folders or other files.
- The new log's `prune` record counts the files removed and names up to 50, so a removal is itself on record.
- A working-folder `skydive.toml` cannot set either key (same rule as `audit_log`); negative values are refused.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/policy/test_audit_retention.py` (new) and the audit and gateway tests | **390 passed**, 1 skipped |

**Not done:**
- No age or size check runs while a brain is up: a brain that runs for months prunes only when the next one starts.

### 2026-12-22 — Backlog P-06: decider and Live mode costs

**Done:**
- Ledger lines carry a `kind`: `planner`, `decider` or `live`. Older lines without one count as planner turns.
- A task's run (and a routine's replay) names its task for every model call made inside it, so a `structured:`
  decider's tokens are charged to that task. A fallback decider is charged to the provider that answered.
- Live mode writes each usage report to the ledger as the task `<session>:live`, priced from `[costs."<backend
  name>"]` only. Starting Live checks the daily cap like a new task: refused past the cap, or with the cap set and
  the Live model's price unknown.
- A ledger that cannot be written does not fail the model call; it is reported on stderr.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/models/test_cost_coverage.py` (new) and `test_costs.py` | **35 passed** |

**Not done (P-06 stays open, narrowed):**
- The Decisions API and System One deciders are not metered: no reply in the code or tests states their token
  fields, and the field names were not guessed.
- A Live session that crosses the cap while running is not stopped. Speech-to-text is not metered.
- Live prices are flat input and output rates from the config; the built-in per-modality table in `live/base.py`
  (inherited, unverified here) is not used for the cap.

### 2026-12-22 — Backlog P-04: the per-app policy in `skydive run` on macOS, and a stale frontmost app

**Done:**
- `skydive run` on macOS gives the safety gate the app in front, read on every decision, so `[app_policy]` rules
  apply there as they do in app sessions. On Windows and Linux it warns at start that they do not apply.
- **Bug fixed (found here):** in a process with no run loop, such as `skydive run`, NSWorkspace's frontmost app goes
  stale. Seen here: after switching to Finder and then System Settings, it still answered Code; a fresh process
  answered Finder. The never-touch key check of `skydive run --live` relied on it, so keys could reach a
  never-touch app the user switched to after the brain started. It now also asks the window server for the app
  that owns the frontmost window, on every call, and refuses if either name matches.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/policy/test_host_frontmost.py` (new), app policy and never-touch tests | **56 passed** |
| The new readers on this Mac, front app unchanged | both named the app in front (Finder) |

**Not done or not measured:**
- That the window-server reader follows a switch was not run end to end: switching apps on the desktop during the
  session was declined. It asks the window server on each call, like `mac_app_at`.
- The frontmost window can belong to a non-activating panel of another app; then the policy sees that app's name.

### 2026-12-22 — Backlog P-29 (second half): tool arguments masked

**Done:**
- The JSON arguments of a `use "server.tool" {...}` line are masked (`[tool arguments]`) wherever typed text is: run
  logs, the audit log, the undo journal, compaction notes and instant-command task notes. The object is found by
  matching braces outside strings; one that never closes is masked to the end of the text.
- The run log already kept only a tool result's length, not its text.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/policy/test_tool_args_masking.py` (new), secret hygiene, audit and agent tests | **423 passed** |

**Not done:** Live mode still has no external tools (P-29 stays open for that).

### 2026-12-22 — Backlog B-R6: scroll distances on Windows and Linux

**Done:**
- The Windows and Linux clients took the screenshot-pixel distance of `scroll X Y DX DY` as wheel notches, so an
  ordinary `scroll 640 400 0 360` was refused on Windows and scrolled 100 notches on Linux. Each encoder now turns
  pixels into notches with one shared rule in the client core (`plan::scroll_notches`), the macOS client's: 40
  pixels a notch, rounded half away from zero, at least one. As the backlog asked, the conversion is per platform,
  not in the shared planner (upstream #322 was closed over a double conversion there).
- **Direction fixed on Windows (found here):** the encoder sent DY as is. Windows counts a positive vertical wheel
  delta as up and a positive horizontal one as right, so `DY > 0`, which the prompt defines as down, scrolled up, and
  `DX > 0` scrolled left. Down is now negative and right positive, in drive and background mode alike. Linux
  buttons 4 to 7 were already the right way round.

**Results:**

| Check | Result |
|---|---|
| Rust: whole workspace (new notch, Windows direction and Linux button tests) | **149 passed**; clippy (host and the Windows target) and fmt clean |
| `make check-windows`, `make check-linux` | clean |

**Not measured:** no scroll has been run on a real Windows or Linux desktop. The Windows signs follow Microsoft's
documentation of `MOUSEINPUT.mouseData`; neither CI end-to-end test scrolls.

### 2026-12-22 — Backlog B-R5 (brain side): points and ink a client cannot show

**Done:**
- The Windows and Linux clients acknowledge `point` and ink lines with observed via `noop`, so the model believed it
  had shown the user something. When a show line comes back so, the brain now reports it to the planner as not shown
  (describe the place with `say` instead). It marks the session, gives every later planner a standing hint to answer
  in words, and refuses later show lines without sending them. No protocol change: `noop` is already in
  `x-observed-via`, and the macOS app answers `overlay`.
- A point that could not be shown no longer stops the task. Drawings already went on; points now do too, since
  neither acts on anything.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/gateway/test_no_overlay.py` (new) | **3 passed** |

**Not done:** the clients still draw nothing (B-R5 stays open for M13). The first show line of a session is still
sent, because only its result tells the brain.

### 2026-12-22 — Backlog B-R3: the Linux Private-mode display

**Done:**
- Linux Private mode always captured display 1. It now picks the display showing most of the bound app's top window,
  as Windows does (`runner::select_private_display`). Until the window shows (an X11 window counts as on screen only
  once it has painted after the redirect; the portal stream is one display) it starts on display 1 as before,
  where Windows refuses.
- `guide_ink_lines_from_the_real_brain_are_acknowledged` now expects B-R5's behaviour: the first ink line and the
  say line reach this overlay-less client, the rest stop at the brain. It failed at the B-R5 commit alone.

**Results:**

| Check | Result |
|---|---|
| Rust: whole workspace | **150 passed**; clippy (host and the Windows target) and fmt clean |

**Not measured:**
- No Linux desktop with two monitors was used: the choice is unit-tested with listed displays and windows.
- `private_background_demo_with_the_real_brain_stays_on_the_target` (real brain) timed out twice in 16 runs, both
  times the first run after Python files changed, and passed 14 times, also on main's Rust code with the new brain.
  It sets its capture scope itself, so B-R3 is not involved. The cause is not found (likely the brain's cold start).

### 2026-12-22 — macOS: a brain that exits at once no longer ends the app (found in CI)

**Found:** main's `swift` job on `5e686d1` died with signal 13 (SIGPIPE) while every test that had finished had
passed. The last test to start was `brainThatExitsIsExplained`, whose brain is `/usr/bin/false`. `BrainProcess`
writes the session token into the brain's stdin right after launch; when the brain has already exited, that write to
a pipe nobody reads raises SIGPIPE, and nothing ignores it. In the test that ends the test runner. In the app it
would end the app whenever the brain dies before reading its token (a broken interpreter, an import error), instead
of showing why.

**Done:** the write end is marked `F_SETNOSIGPIPE` and written with the throwing `write(contentsOf:)`. A brain that
is already gone now shows up as a failed start, which the existing wait explains from the log.

**Results:**

| Check | Result |
|---|---|
| Swift: whole suite | **528 passed** (201 + 285 + 42) |
| New test with the fix removed | the test process dies at that test; with the fix it passes |

**Not measured:** how often the race hit before. The same commit passed `swift` on its CI branch.

### 2026-12-22 — Backlog B-M7: no input after a stop from a command already running

**Done:**
- A stop cancelled the commands still queued, but one already running (held up, for example, in a slow
  accessibility call) could still post its input when it returned. The executor now checks the session's stop ticket
  for that command (`Executor.isCurrent`) right before each posted event other than a release, and before each
  accessibility action (press, focus, value, selection and range writes). After a stop it posts nothing more and
  reports `stopped`. Releases always go, so held keys and buttons still unwind.

**Results:**

| Check | Result |
|---|---|
| Swift: whole suite (new `StopMidCommandTests`) | **532 passed** (205 + 285 + 42) |
| New tests with the post check removed | 2 of 4 fail; with it, all pass |

**Not covered by a test:** the accessibility-action half: an AX write or press needs a real app's element. It is
the same check, at the executor's ten AX write and press calls.

### 2026-12-22 — Backlog T-01: four more packages under the type gate

**Done:**
- `skydive.storage`, `skydive.system`, `skydive.voice` and `skydive.pointer` are in the strict mypy override (every
  function annotated, every body checked); CI fails on any mypy error in them. Errors elsewhere: 119 → 105.
- Most of the 41 errors were missing annotations. Code changed beyond annotations, with the same behaviour:
  - `storage/app_notes.py`: the optional `fcntl` and `msvcrt` modules are imported through a helper typed
    `ModuleType | None`, and the Windows lock is handed the module it uses.
  - `storage/tasks.py`: a task's row id is checked after the INSERT (sqlite always sets it); `storage/routines.py`:
    `_public_line` is a `TypeGuard`.
  - `system/updates.py`: the update host is checked to be present before connecting (`check_url` already refused
    one without it).
  - `voice/stt.py`: the Gemini adapter binds its key before use (it already raised `MissingSTTKey` without one).
  - `pointer/wire.py`: an action row is unpacked into its five values; `pointer/dexter.py`: the lane's cursor falls
    back to the capture's centre, the value it is built with.
- Typing the gated code surfaced two annotations elsewhere: the planner's context keywords are `dict[str, Any]`, and
  the pointer takes the brain's `FrameSource`, not only a `FrameRing`.

**Results:**

| Check | Result |
|---|---|
| Type gate (`make ci-types`) | ok: 8 packages gated, 105 errors elsewhere |
| Python: whole suite | **4057 passed**, 24 skipped (one gate test updated to the new list) |


### 2026-12-22 — Backlog T-01: all of `skydive.models` under the type gate

**Done:**
- The strict mypy override covers `skydive.models.*`, replacing `skydive.models.providers.*`. The deciders and
  `accounts.py` are now gated as well. Errors elsewhere: 105 → 101.
- Most of the 27 errors were missing annotations on the decider adapters (`structured`, `openai_decisions`, `jev`,
  `nemotron`, `fake`, `local`). Each `decide` now has the `Decider` protocol's signature, and each `create` takes a
  `Config`. Code changed beyond annotations, with the same behaviour:
  - A choice question's options are read as `q.options or []` in the adapters. `validate` already refuses a choice
    question with fewer than two options before any of them runs.
  - `fake`: the default choice is the first option, or None when there are none, as before.
  - `local`: the most likely option is picked from a local dict; ties still go to the first option.
  - `accounts.find`: takes any `Mapping` for the environment and keeps `os.environ` in its own variable.

**Results:**

| Check | Result |
|---|---|
| Type gate (`make ci-types`) | ok: 8 packages gated, 101 errors elsewhere |
| Python: whole suite | **4058 passed**, 24 skipped (gate test updated; one gated-path case added) |
| ruff check, ruff format, leak scan | clean |

### 2026-12-22 — Backlog T-01: `perception` and `live` under the type gate

**Done:**
- `skydive.perception` and `skydive.live` are in the strict mypy override. Errors elsewhere: 101 → 72.
- Most of the 49 errors were missing annotations. The Live adapters' `create` and `make_backend` take a `Config`; the
  Live agent takes the gateway `Session` and a `Decider`; the capturer takes a new `CaptureBackend` protocol (`name`
  and `grab`), which `make_backend` returns. Code changed beyond annotations, with the same behaviour on every path
  that worked before:
  - `perception/displays_win.py` raises ImportError when imported on another platform (it raised AttributeError on
    `ctypes.WinDLL`). The check also tells mypy that the rest of the module is Windows-only, so the Linux type gate
    does not check it.
  - `perception/elements.py`: a table's `frame_seq` and each element's box are validated into their own variables
    before use; `marks.py` names the badge size `badge` instead of reusing the `size` parameter.
  - `live/resolve.py`: the ordinal match names its second list `rows` instead of reusing `group`; the choice tier
    returns None when it has no decider (its only caller already checked).
  - `live/agent.py`: the frame loop skips a turn if the ring is empty after the wait (it raised AttributeError
    there); `act` reports "could not resolve the line" if a line resolves to nothing without an error (every such
    path already returns one); the frame-wait predicate is a named function.
  - `live/openai.py` and `live/gemini.py`: reading events or sending before `connect` raises ProviderError ("not
    connected"), as `_send` already did, instead of AttributeError on None.

**Results:**

| Check | Result |
|---|---|
| Type gate (`make ci-types`) | ok: 10 packages gated, 72 errors elsewhere |
| Python: whole suite | **4060 passed**, 24 skipped (gate test updated; two gated-path cases added) |
| Rust: workspace tests against this brain | 150 passed |
| ruff check, ruff format | clean |

### 2026-12-22 — Backlog T-01: `control` under the type gate

**Done:**
- `skydive.control` (the command grammar, drawing lines, event planning and the input backends) is in the strict
  mypy override. Errors elsewhere: 72 → 31, all in `interfaces`.
- Most of the ~70 errors were missing annotations. A new `InputBackend` protocol (`post(OSEvent)`) types the
  executor's backend and `make_input_backend`. Code changed beyond annotations, with the same behaviour on every
  path that worked before:
  - `grammar.py`: the `extra` helper returns `Literal[False]` for "nothing extra"; the `ink` and `point X Y` branches
    check their match objects directly (each was already refused through a derived value); the `task` branch names
    its sub-command `op`; the norm1000 conversion asserts the frame size `LineParser` already requires.
  - `drawing.py`: the token separator's match is checked (the pattern matches the empty string, so it never fails).
  - `events.py`: pointer commands convert through one helper that checks the mapping (`plan_events` already refused
    a pointer command without one).
  - `quartz.py`: a key event without a key, or a key with no key code, raises ValueError; a unicode event without
    text raises ValueError. Each raised TypeError or AttributeError before; the planner never makes such events.
  - `executor.py`: only a named key is recorded as held.
  - `windows.py`: `WindowsBackend()` raises OSError on another platform (AttributeError on `ctypes.WinDLL` before);
    `interrupt_win.py` raises ImportError on another platform, as `displays_win.py` does.
- One gate test used `control/grammar.py` as its example of an ungated file; it now uses `interfaces/live_bench.py`.

**Results:**

| Check | Result |
|---|---|
| Type gate (`make ci-types`) | ok: 11 packages gated, 31 errors elsewhere |
| Python: whole suite | **4061 passed**, 24 skipped |
| Rust: workspace tests against this brain | 150 passed |
| ruff check, ruff format | clean |

### 2026-12-22 — Backlog T-01 done: `interfaces` under the type gate; mypy is clean

**Done:**
- `skydive.interfaces` (the CLI commands, the MCP server and the Live bench) is in the strict mypy override. Every
  package of the engine is now gated, and mypy reports no issues in any of its 143 source files (31 → 0 errors
  elsewhere).
- Most of the 90 errors were missing annotations, chiefly argparse handlers (`argparse.Namespace`). Code changed
  beyond annotations, with the same behaviour:
  - `mcp_server.py`: `skydive_observe` is annotated and registered with `structured_output=False`. FastMCP builds a
    tool's output schema from its return annotation; with the flag the published tool list is byte-for-byte the
    one before the change (compared with a script that lists every tool's input and output schema).
  - `control/interrupt.py`: the input monitor's callbacks may return a value, which is ignored (`run` passes
    `loop.call_soon_threadsafe`, which returns a handle).
  - `voice/sources.py`: `wav_chunks` and `mic_chunks` are typed as async generators, which they are; `run` closes
    one with `aclosing`.
  - `commands/serve.py`: `cmd_serve` returns 0 when the server stops normally (it returned None, the same exit
    status).
  - `commands/doctor.py`: the Windows admin check reads `ctypes.windll` only on Windows (it was inside a broad
    `except` before).
  - `live_bench.py`: the bench's hub, server and planner scripts are declared in `__init__`; using the hub before
    `start_brain` raises a clear RuntimeError.
- The gate tests use `skydive/__main__.py` as the example of an ungated file.

**Results:**

| Check | Result |
|---|---|
| Type gate (`make ci-types`) | ok: 12 packages gated, 0 errors elsewhere; `mypy engine/skydive`: no issues in 143 files |
| Python: whole suite | **4062 passed**, 24 skipped |
| MCP tool list (input and output schemas) | identical before and after |
| Rust: workspace tests against this brain | 150 passed |
| ruff check, ruff format | clean |

### 2026-12-22 — Backlog S-13: a working-folder config cannot raise the run limits

**Done:**
- A `./skydive.toml` in the working folder may lower `max_tokens`, `max_turns`, `fps`, `max_edge` and `jpeg_quality`,
  never raise them above the trusted value (the defaults, then the user config). A higher value is dropped with a
  warning that names it; the value is still validated, so a wrong type is still an error. `max_turns = 0` means
  the mode's own limit (6, or 10 in Drive): with a trusted 0 the ceiling is 6, and a working-folder 0 counts as a
  raise when the user set a limit below 10. The environment, command-line flags and an explicit `--config` keep
  full trust.
- README updated.

**Results:**

| Check | Result |
|---|---|
| New `test_config_ceilings.py` | 6 passed: raises refused and named, lowers applied, the user's value as ceiling, `max_turns` against the mode limits, environment and `--config` trusted, bad values still errors |
| Python: whole suite | **4068 passed**, 24 skipped (one test that used a working-folder `max_turns = 7` as a harmless setting now uses 5) |

**Also:** two intermittent test failures are now backlog items: B-M10 (a Swift flight timing test that failed once
on a loaded CI runner on main, `99d83d8`; it passed on rerun) and B-R8 (the real-brain Rust test that timed out twice
in 16 local runs).

### 2026-12-22 — Backlog B-M6: macOS refuses a pointer line for a frame it does not hold

**Found:** a command whose `frame_seq` named a frame the macOS client never sent, or one evicted from its 64-frame
memory, passed the stale-target check (`FrameHistory.isStale` returned false for an unknown frame), and the
session then aimed its coordinates with the newest frame's mapping: a click written for one picture could land
on another. The Windows and Linux clients already refuse such a line with `no_frame_mapping`.

**Done:**
- `ClientSession` refuses a pointer line whose `frame_seq` has no mapping with `no_frame_mapping` (an error the
  protocol already lists), as the other clients do. Lines without a point (keys, typing) and lines with no
  `frame_seq` behave as before.
- `FrameHistory.isStale` treats a frame it never recorded, or no longer remembers, as stale; no `seq` is still
  not checked.
- `FlightDispatchTests` now records its frame in the history, as `sendFrame` always does.

**Results:**

| Check | Result |
|---|---|
| New `UnknownFrameTests` (3) and `SafetyTests.aFrameOutOfTheHistoryIsStale` | passed; `staleTargets` now expects an unknown frame to be stale |
| Swift: whole suite | **536 passed** (208 + 286 + 42) |

### 2026-12-22 — Backlog S-09: `ax.query` no longer reads an app the brain names

**Found:** in a session without a target app, the macOS client honoured the `app` field of an `ax.query`, so a
brain could have it read the accessibility tree of any running app, including one not on screen. The protocol says
the answer holds only the bound target's elements, or the frontmost app's without a target; the brain never sends
`app`, and the Windows and Linux clients ignore it.

**Done:** the client reads the session's target app, or with none the frontmost app; the query's `app` is never
used (`ClientSession.axTarget`).

**Results:**

| Check | Result |
|---|---|
| New `AXQueryTargetTests` (2) | passed |
| Swift: whole suite | **538 passed** (210 + 286 + 42) |

### 2026-12-22 — Backlog S-08: the app checks who can replace the brain's interpreter

**Done:**
- `brain.json` (written by `make app` and the source installer) names the Python the app runs. The app now ignores
  the file when it, or its folder, is not owned by root or this user, or is writable by others
  (`BrainProcess.readInstall`).
- The interpreter search skips, as if missing, a recorded or venv interpreter and a `uv` that root, admins or this
  user are not the only ones able to replace (`ChatGPTPlan.trustedExecutable`, the rule the Codex lookup and the
  brain already use: the file, its folder, and the file and folder a symlink points to), and a repo root others can
  change (`safeItem`). The interpreter bundled in the signed app is unchanged.
- Both checks are parameters with these defaults, so tests can model installs with fake paths.

**Results:**

| Check | Result |
|---|---|
| New `BrainLaunchTests.skipsAnInterpreterAnotherUserCouldReplace` and `InstallRecordTests` (4, real files and permissions) | passed |
| Swift: whole suite | **543 passed** (214 + 287 + 42), including the live brain tests, which start the repo's `.venv` Python through the new checks |

### 2026-12-22 — Backlog S-07 (T2.7): live input keeps its safeguards

**Done:**
- `skydive run --live --no-tap` is refused on every OS (only Windows refused it before): Esc twice and "your input
  pauses the agent" come from the input monitor. `--no-tap` still works for dry runs.
- `skydive run --live` with `risk_check = "off"` runs with the risk check on (`mutating`) and says so; dry runs
  honour the setting (they inject nothing).
- macOS: when Background mode starts without the takeover tap (Input Monitoring not allowed), the popover shows a
  warning for the whole session, with Allow (asks for Input Monitoring and opens its settings pane). Drive already
  refused to start without it; Guide and Dry-run post no input. "Allow" is in the translated popover strings
  (Spanish "Permitir", French "Autoriser"; native review pending, P-23).

**Results:**

| Check | Result |
|---|---|
| New `test_live_safeguards.py` (5) with the Windows policy and first-run tests | 67 passed |
| New `TakeoverOffTests` (2) | passed |
| Python: whole suite | **4073 passed**, 24 skipped |
| Swift: whole suite | **545 passed** (216 + 287 + 42); the app target builds |
| Not tested | the popover warning on screen (no UI test drives a session without Input Monitoring) |

### 2026-12-22 — Backlog S-10: the app hands keys to the brain on stdin, not in its environment

**Done:**
- SkyDive.app no longer puts Keychain keys in the brain's environment, which other processes of the same user can
  read (`ps eww`). It writes them as one JSON line on the brain's stdin, right after the session token
  (`BrainLaunch.keysLine`); the environment carries only their names (`SKYDIVE_APP_KEYS`) and
  `SKYDIVE_KEYS_STDIN=1`.
- The brain reads the line before anything else (`gateway/auth.read_keys_line`) and keeps the keys in its own
  environment, set after it started: the OS does not show that copy to other processes. Only names the app lists,
  of the form `*_API_KEY`, with printable values without spaces, are accepted; anything else stops the brain with
  an error that never contains a value.
- Child processes the brain starts still inherit what it has, as before (the Codex check and MCP servers get a
  trimmed environment without keys).
- SECURITY.md and README updated.

**Results:**

| Check | Result |
|---|---|
| New `test_keys_stdin.py` (11) | passed: line parsing and refusals; a real `skydive serve` started like the app reports the key "from SkyDive.app (Keychain)" while `ps eww` on it shows `SKYDIVE_KEYS_STDIN=1` and not the key; a bad line stops it with exit 2 |
| Manual check of the method | `ps eww` from another process shows a variable in a process's starting environment and not one the process set later |
| Swift `BrainProcessTests.keychainKeyReachesTheChildOnly` (live repo brain) | passed, now also checking `ps eww` on the brain |
| Python: whole suite | **4084 passed**, 24 skipped |
| Rust: workspace tests against this brain | 150 passed |

### 2026-12-22 — Backlog B-P3: the CLI change gate sees small changes

**Found:** `skydive run` (and the brain's own capture) called a frame changed only when the mean difference of
96 x 60 gray thumbnails reached 1.5 levels. A ticked checkbox, a few typed characters or a label update moved the
mean by a few hundredths, so no changed frame came after the action: the verifier reported "no visible screen
change" and could refuse a correct `done`. The macOS client had the same problem and fixed it with a dense point
grid (`FrameGate`).

**Done:** `ChangeGate` also samples a 256 x 160 luma point grid (one point every ~5 px of a 1280 px frame, no
averaging) and calls a frame changed when any point moved by more than 6 levels since the last change, as the
macOS client does. The point baseline stays until a change is reported, so small updates add up. The mean test
and `change_threshold` are unchanged; the frame's `diff` is still the mean.

**Results:**

| Check | Result |
|---|---|
| New tests (3) | a 14 x 14 checkbox tick on a 1280 x 800 frame is a change (the mean alone stays under 1.5); a 4-level patch is not; two 4-level steps add up to one |
| Cost | 0.49 ms per 1280 x 800 frame against 0.44 ms before (50 frames, this Mac) |
| Python: whole suite | **4087 passed**, 24 skipped |

### 2026-12-22 — Backlog B-P8: Live `act` can hold the mouse across lines

**Found:** Live mode's `act` tool sends its lines to the brain one batch each (so each line sees the screen the
previous one left), and every batch lets go of a held mouse button when it ends (`SessionBrain.raw`, so a run never
leaves the button down). `hold mouse`, `move`, `release mouse` therefore could not drag: the button went up after
the first line. Held keys were not affected (the client reports them, and each batch starts from that state).

**Done:**
- `LiveAgent.tool_act` sends `hold mouse` and the lines up to its `release mouse` (or `release all`) as one batch,
  resolved before it runs; a hold the lines never release goes with the rest at the end and is let go when that
  batch ends, as before. Other lines still go one per batch.
- The Live prompt says how to drag: move to the start, hold, move to the end, release, all in one act.

**Results:**

| Check | Result |
|---|---|
| New Live tests (4) | a hold and its release form one batch; an unreleased hold goes at the end; a failure inside a hold stops the act; a held key is not batched |
| Python: whole suite | **4091 passed**, 24 skipped |
| Not tested | a drag in a real Live session (no Live model key on this machine) |

### 2026-12-22 — Backlog B-M10: the flight dispatch test no longer compares wall-clock times

**Done:** `FlightDispatchTests.clickRunsWhileTheCompanionIsStillFlying` checked that the click came before the
flight's landing time by wall clock, which failed once on a stalled CI runner. A click held for the landing can
only wait in the companion's landing queue, which only a frame step empties; the test runs no frame step before
the click, and now checks that nothing was queued for the landing when the click finished, instead of the times.

**Results:**

| Check | Result |
|---|---|
| `FlightDispatchTests` | passed 3 times in a row, and once with 20 busy loops on 10 cores |
| Swift: whole suite | **546 passed** (216 + 288 + 42) |

### 2026-12-22 — Backlog B-R8: tried to reproduce the real-brain timeout

**Done:** ran `private_background_demo_with_the_real_brain_stays_on_the_target` 40 times on `e91378a`: 30 in a row,
10 with twice as many busy loops as cores, and once right after deleting every `__pycache__` under the engine (the
earlier failures were the first run after Python changes). All passed in 2.0-2.6 s, against the 20 s limit. The
brain prints its port only when it listens, so its start is not inside the limit. Not fixed: the cause is unknown;
B-R8 now says what to keep if it fails again.

### 2026-12-22 — Backlog B-M8: CI runs the Swift tests under Thread Sanitizer

**Done:** the `swift` CI job runs `make test-swift-tsan` after the normal Swift tests, on the same runner, so no
extra macOS job waits for a runner (macOS jobs already wait the longest). Any data race fails the job
(`halt_on_error=1`). The lint step's name now says the mypy gate covers every engine package.

**Results:**

| Check | Result |
|---|---|
| `make test-swift-tsan` on this Mac | 546 passed (216 + 288 + 42), no race reported, 59 s with a warm build |
| `tools/ci/gate.py workflows`, release tests | ok; 121 passed, 12 skipped |
| Not yet run | the new CI step (first run with the next CI run of this branch) |

### 2026-12-22 — Backlog P-18 (part): compaction calibrates its estimate with the reported tokens

**Done:** after each planner turn, the ratio of the input tokens the provider reported to SkyDive's estimate of the
same prompt is kept for that provider (clamped to 0.25-4, ignored when the provider reports none). The next turn's
estimate is scaled by it before it is compared with `compact_at` of the window, so a vendor that counts screenshots
as fewer tokens than the 750-pixels-per-token guess no longer sheds frames it has room for (and one that counts more
sheds earlier). The `turn` log has both `prompt_estimate` and `prompt_calibrated`. Still open in P-18: declaring
each adapter's window, which needs each vendor's documented limits.

**Results:**

| Check | Result |
|---|---|
| New tests (2) | the ratio and its clamps; a two-turn run sheds frames on turn 1, the provider reports 900 tokens, and turn 2 keeps all three frames |
| Python: whole suite | **4093 passed**, 24 skipped |

### 2026-12-22 — Backlog P-29: the user's MCP tools in Live mode

**Done:**
- Live mode offers the same external MCP tools as the planner (the `mcp_servers` config, its `allow` and `trusted`
  lists). When a Live session starts outside Guide, the brain starts the servers (once per brain, as the planner
  does) and the Live prompt lists the allowed tools, with Live wording: call one with an `act` line
  `use "server.tool" {...}`.
- The line goes through the same path as every Live act line (`SessionBrain.raw`): the safety gate asks before an
  untrusted tool, Dry-run calls none.
- What a tool returns comes back to the Live model in the act result's `results`, marked as untrusted data, apart
  from the line statuses (a tool's text cannot make the act look failed or succeeded). The planner still gets it as
  feedback on its next turn.
- README updated.

**Results:**

| Check | Result |
|---|---|
| New tests (4) | the prompt lists the tools (not in Guide, not without tools); results come back beside the statuses, even text that says "denied"; the session hands them over once; the Live listing's wording |
| Python: whole suite | **4097 passed**, 24 skipped |
| Not tested | a real MCP server called from a real Live session (no Live model key here); the planner's tests start real stub servers |

### 2026-12-22 — macOS: a failed step no longer reads as done (found while trying the app)

**Found:** "can you open chorme" ran as an instant command (`open "chorme"`, no model), which failed: no app by that
name. History still labelled the step "Opened chorme": every step got past-tense words whether it ran or not.

**Done:** a step that did not run gets its own words (`Step.failedWords`: "Could not open chorme", "Could not
click", ...). A failed `type` says "Could not type" and never shows the text, in the app and in history.json.

**Results:**

| Check | Result |
|---|---|
| New `StepWordsTests` (2) | passed |
| Swift: whole suite | **548 passed** (216 + 288 + 44) |

### 2026-12-22 — Parallel agents: native tool calls, receipts, routines, ranking, ask once

Built by separate agents, each in its own worktree from `origin/main`, then cherry-picked onto this branch and
tested together here. Each agent read the vendor's official documentation for wire formats; none could make a live
API call (no keys here).

- **P-07 native tool calls** on the Anthropic (`anthropic.py`), Gemini generateContent (`gemini.py`) and OpenAI
  Responses (`openai_responses.py`) adapters, with `tool_calls = true`. Tools go out in each vendor's format
  (`x-` hints stripped through the shared `function_tools`); calls come back after the whole reply as the command
  lines they stand for (shared `complete_calls` / `tool_call_line`), through the same parser and safety gate as
  text. A cut-off reply, unfinished arguments or a stop reason other than a tool call sends none and marks the
  reply truncated. The Responses adapter no longer leaks the `x-` hints it sent before. Offline tests with faked
  streams (Anthropic 16, Gemini 7, Responses 7).
- **P-15 receipts** (macOS): History shows a receipt sheet for a finished task and exports it as text or JSON
  (save panel or pasteboard). Everything comes from the copy history.json keeps, so typed text is masked, key-shaped
  tokens are blanked, and there is no field for keys or screenshots. This replaces the earlier Markdown export,
  which did not mask typed text in its lines. 6 tests.
- **P-28 routines** (macOS): Settings > Routines. The brain has no event that lists routines or schedules and keeps
  routines per session, so the app keeps saved routines and schedules on the Mac (`routines.json`, owner-only),
  advertises the `routines` capability, sends them with `routines.set`, offers the brain's suggested routines to
  save, runs one with `input.text.append` `routine_only`, and fires schedules as `scheduled` runs (the brain makes
  each routine's first scheduled run a dry run). A missed time is skipped. 22 tests.
- **P-13 ranking**: a table of related control words (about 60 groups: "remove" for Delete, "bin" for Trash, ...)
  scores 1 against 3 for the same word; a request naming a kind of control ("field", "tab") matches the role.
  Grounding benchmark (seed 1, 400 cases): budget 20 went 0.953 → 1.000 in both layouts (other-word requests
  0.816 → 1.000); 40 and 80 stay 1.000. The table covers the benchmark's synonyms, so the gain shows what the table
  covers; words outside it still rely on reading order.
- **P-17 (part)**: lines of one streamed batch ask at most once for the same unsure "this"/"that" target
  (`Verdict.before_unsure`, logged `unsure_settled`); a "no" still stops the batch. The pointer lane still reports
  no confidence (its protocol has no score field).

**Results (this branch, after the cherry-picks):**

| Check | Result |
|---|---|
| Python: models, agent, policy, perception suites | 2662 passed (models, agent, policy) and the perception tests in the P-13 run |
| Swift: whole suite | 554 passed (216 + 288 + 50) before P-28; P-28's own full run passed in its worktree |
| ruff, type gate | clean, ok |
| Not verified | live API calls for the three adapters; the receipt sheet and Routines pane on screen; a routine run against a live brain |

### 2026-12-22 — Review round: ten reviewers, ten fix agents

Ten read-only reviewers covered the gateway, agent loop, safety policy, control and perception, model adapters,
storage/system/voice/CLI, the macOS client, the macOS app, the Rust core and the Windows and Linux clients; about
70 findings were confirmed (most reproduced with scratch scripts). Ten fix agents, one per area, fixed them, each
with regression tests that fail before the fix; their commits were cherry-picked here and tested together.

Privacy and safety:
- Typed text is masked for every spelling the grammar runs as `type` (the `write` alias, `type:"…"`, `type("…")`,
  `type#3`), in the brain's logs and in the Mac app (history, receipts); `use` tool arguments too. Task titles in
  history.json are masked, and requests carrying typed text are never written to memory.
- The structured, Decisions API and Jev deciders fail closed: an error status or unusable reply makes the gate ask
  instead of falling back to the offline check.
- Never-touch apps: not read through Accessibility on the Mac (AX query, element table, focus, Background
  `inspect`); `skydive run --live` checks pointerless presses, releases, scrolls and drags against the cursor.
- Policy: Control+J/M/O and paste in a terminal ask as shell input; a per-app ask rule and a failed policy stage
  survive confirmations-off; the pre-send check compares whole email addresses; egress reads URL paths and
  subdomains (policy bench unchanged at 3/22/3 of 43; 3 of 59 ordinary links with opaque IDs now ask); the audit log
  no longer raises on text it cannot encode.
- Config: non-finite floats are refused everywhere (a bad command-line value is a config error, exit 2); a
  working-folder config can only lower max_seconds, frames_per_turn, watch_minutes, watch_checks_per_minute,
  pointer_max_presses and handsfree_quiet_s, and may not set codex_effort, partial_every_s or element_budget.
- Rust clients: a loopback brain with no published token is refused instead of skipping the handshake; Private-mode
  pointer lines from a frame the window has moved since are `stale_target`; `ax.query` is empty after a stop. Linux:
  XTest input from VNC/Barrier users counts as theirs (Esc twice works); terminal text is never read (S-16).

Correctness: held mouse buttons and modifiers are tracked per button and key (no stuck right button, `press shift+a`
keeps a held shift); quoted text must be one complete token; `open zoom.us`/`main.py` open the app or file, not a
website; Windows `+` types plus; interrupted turns leave no stale pointer, held-key or unsure state and do not end as
"asked"; feedback past the shown window carries over; undo commits only after it ran; the session's close cancels
jobs first; the push-to-talk pointer goes only with its own request; a per-task mode lasts only for that task; queued
requests start after a Live act; streams with no or a non-normal finish reason count as cut off; Anthropic stream
errors trigger the fallback; Gemini thinking tokens and Realtime usage are metered; the Mac app clears phantom
active tasks, applies "let the model see SkyDive" live, clears watches on reconnect, survives a dead capture stream,
releases input from signal handlers on the input queue, and does not crash without a microphone.

Found while merging: a data race Thread Sanitizer caught in the new exited-brain token code (fixed: pid under the
token lock), and command-line config errors raising a traceback (fixed).

Not fixed: Windows background clicks on DPI-unaware windows (B-R9, needs a Windows machine), the never-touch names
in process arguments (P-31), and the Rust line parser's leniency after quoted text (parity work in progress).

### 2026-12-22 — Wave two: parity, Rust speed, change detection, journeys, cleanup, redesign (part)

Built by parallel agents in their own worktrees, cherry-picked here and tested together.

- **One grammar for three parsers.** `spec/line-vectors.json` (347 lines, generated from the Python grammar by
  `tools/protocol/line_vectors.py`) is read by Python, Rust (`native/core/tests/line_vectors.rs`) and Swift
  (`LineVectorTests.swift`) tests; `make test-protocol` runs all three. The Rust parser disagreed with Python on 103
  lines (it accepted capitalised prose as commands, never checked key names, ignored trailing words, applied none of
  the brain's `open` link rules) and Swift on 48; both now match. A Python bug that kept words after the closing
  quote for `type #N`, point labels and `task add` is fixed.
- **Rust per-frame speed.** Linux pixel conversion and downscale, and Windows downscale and crop, rewritten with the
  same output bytes (the old per-pixel code is kept as a test reference). Apple M4, 2560x1600: a Linux X11 frame
  18.99 → 7.45 ms, a Windows frame before WIC encode 6.88 → 2.86 ms. JPEG encoding is now the main Linux cost.
- **Rust change detection.** The Rust clients gate frames like the macOS client (`native/core/src/frame_gate.rs`:
  256x160 luma grid, threshold 6, 1 s heartbeat): changed frames go out with `changed_rect`, unchanged ones only on
  the heartbeat with `[]`, sampled at 4 fps (the macOS cap). Fake backend, 60 s: a changing screen gets 233
  frames/min instead of 57; a static one stays at about 1 per second.
- **End-to-end journeys.** `native/core/tests/journeys.rs` (Rust client core with fake backends against the real
  brain) and `engine/tests/e2e/test_journeys_wire.py` (the real hub, a client that checks every frame against the
  spec) cover the nine critical journeys: request to done with a receipt, the queue, Stop, confirm deny/allow,
  never-touch and Private mode, instant commands, session auth, brain restart and config errors, Live find/act/check.
  They found three bugs, fixed: a model that cannot be set up showed "Invalid event or busy session"; a Live check
  in the same turn as an act answered before the act ran; the Rust client dropped the brain's close reason.
- **Cleanup.** Provably dead engine code removed (including the unused `DEEPGRAM_API_KEY`), the four loopback checks
  share one function, all Swift warnings in SkyDiveCore and SkyDiveDesktop fixed, the Python suite warning-free.
- **Docs.** README, SECURITY, CONTRIBUTING and the guides rewritten to be concise and current: a complete settings
  table checked against `Config`, every command and the README sections the app links to.
- **Design system and redesign (WS1, WS2, WS5, WS6 of the spec).** One design system (system colours and fonts,
  native controls, a notice component that shows one notice at a time by priority; onboarding's second accent is
  gone). The popover keeps the ask field, one notice slot with the background-control warning pinned, the running
  task, the answer, the queue and recent tasks, and a bottom bar (mode, a short "Screen → OpenAI" caption, a ⋯ menu
  with Live, Hands-Free, History, Settings and Quit); idle it is about 97 pt tall instead of about 330 pt, and the
  menu-bar text shows only while something is active. History: the sidebar clipping bug fixed (fixed-width detail
  columns squeezed the sidebar), steps in plain words, timing collapsed, two actions; routines moved into History.
  Overlay: the confirmation pill says Allow and Cancel with equal weight, and core messages are shorter. A snapshot
  harness (`macos/scripts/snapshots.sh`) renders every screen to PNG in light and dark, which the redesign was
  checked against.
- **Found while merging:** CI failed off macOS on a test that started real screen capture and on two stop tests
  that waited too few loop turns, and on a Windows-only timing (the monotonic clock ticks every ~16 ms); the leak
  scan rejected test addresses and now accepts reserved example subdomains; a settings pane used bare `@State`
  (lint); History's Copy Log copied typed text unmasked (fixed: it copies the masked steps).

### 2026-12-22 — Redesign complete (WS3, WS4) and checkpoint

- **Settings (WS3):** four native toolbar tabs (General, Agent, Voice, Privacy). Removed, each with a default: the
  dead Speed slider, Input mode (the popover's mode menu is its home), drawing switches (on), pointer speed (normal),
  start brain automatically (on), voice-stays-on-this-Mac (off; downloaded speech models cover it), let the model see
  SkyDive (off), and the brain-tuning knobs (the brain's own defaults). Merged: Companion, Share and Voice pickers, one
  Speech to Text list, one Agent radio list with the key field inline, a Time to decide picker. Developer items sit
  under collapsed Advanced groups. A one-time migration clears the old tuning overrides and never touches the
  never-touch list. Every safety and privacy control stays reachable (Privacy tab: confirmations, time to decide,
  Drive consent and revoke, pointer tolerance, never-touch list, one-app sharing). The app-notes recipient line now
  names fallback planners too (they get the same prompt).
- **Onboarding (WS4):** four pages (agent, what gets shared, access, try it) with page dots, one primary action per
  page, one radio list of agents (signed-in accounts first, Demo last), the key field inline; the consent text is
  unchanged word for word and nothing is sent before "I Agree". The second visual system is gone.
- **Integration:** the two redesigns each defined `AgentRow` (renamed in Settings); the popover's notices open the
  right Settings tab; History's Copy Log masks typed text.
- **CI found:** a Windows-only client error (a brain that exits resets the socket: now reported as "brain closed the
  session") and a stop timing test that Thread Sanitizer slows past its limit (300 ms under TSan; the regression it
  guards took 400 ms).

**Checkpoint (22 Dec, evening):** branch `skydive/m4`; main at `2b2ab28`; CI running on `e21d22c` (ci-next) with
everything above. Agents paused by the account's usage limit, their work saved in their worktrees (to be resumed or
redone): brain profiling, failure-mode reliability pass, backend error clarity plus P-31 (never-touch names on
stdin), Dependabot bumps, accessibility and keyboard pass. Next: push main when CI is green; resume those agents;
engine-side copy pass for user-facing errors; a full visual review of all screens.

### 2026-12-23 — Real-model check, testing round and fixes

- **Real-model check with the user's own Anthropic key** (Claude Haiku 5.5, through the app's brain): the brain sees
  the screen and answers correctly; the audit log masks typed text. Found: rebuilds with an ad-hoc signature dropped
  macOS permissions (fixed by building with the stable local identity, `make app-stable`); and "open" requests
  "did nothing" because the app was in Dry Run, left there by History's "Replay as Dry Run".
- **Fixed from that check:** a replay is now a dry run for that task only; a dry run (planned or instant) says
  "Dry Run, nothing was done (planned: …)"; after one, the popover offers "Run in Background"; an open with no app
  by that name ("can you open chorme") goes to the model; "Can you open Chrome?" matches the instant open; in
  Background an open the user asked for directly comes to the front (new optional `front` on commands).
- **Testing round (8 testers, fake models only, never the user's brain or apps):** about 50 defects found and fixed,
  each with a test. Highlights: Background double-clicks, drags and scrolls never reached the app (events lacked the
  window number); typed text with a quote could leak into the run log; the audit verifier accepted altered lines;
  `open` could bypass never-touch through a link handler or a display name; one bad record could wipe
  routines.json or history.json; a queued scheduled run started on stale decisions; a second brain on the same port
  deleted the running brain's token; API keys reached MCP child servers; on-device Whisper heard only the first 30 s
  and a hum blocked voice for up to 48 s; Live dropped lines past 12; three protocol events accepted the wrong
  kind of answer. New coverage: ~140 pinned request phrasings, 408 protocol tests over a real socket, 37 control
  wiring tests, repeatable FixtureApp e2e runs (`make e2e-macos`).
- **Also:** brain copy pass (shorter plain endings; History no longer doubles "Stopped: Task stopped"); listed vendor
  prices for the default models (Claude Haiku 5.5 checked against Anthropic's pricing page); mcp 2.3.0 kept (2.4
  changes the published tool schemas); licence texts for Rust crates and the embedded CPython runtime now ship in
  the AppImage, MSI and DMG; the AppImage drops CPython's `_dbm` (Berkeley DB); pywin32 pinned for Windows.
- **Settings during a task:** a change that shares less or asks more applies at once ("Stopped to apply your
  change"); one that shares more or asks less waits for the task.

**Checkpoint (23 Dec, early morning):** main at `2da48f0`; CI running on `86194d2` (ci-next, all of the above;
locally Python 5646, Rust 228, Swift 784 passed). Next round running: Stop latency during a long wait, a task that
retries after its app quits, same-turn click-then-type into a password field, onboarding and accessibility, the
Rust clients, and speed and long-session memory.

### 2026-12-23 — Backlog P-31: never-touch apps reach the brain on stdin, not in its arguments

**Done** (code in `5d866ad`, 22 Dec; the backlog row moved here now):
- SkyDive.app no longer passes its never-touch apps as `--never-touch` arguments, which every process of the same
  user can read (`ps`). It writes them as a third stdin line after the session token and the keys,
  `{"never_touch": [...]}` (`BrainTuning.settingsLine`), announced by `SKYDIVE_SETTINGS_STDIN=1`; `BrainProcess`
  restarts its brain when the list changes.
- The brain reads the line before anything else (`gateway/auth.read_settings_line`): only the `never_touch` field,
  a list of at most 256 names of 1-256 characters with no control or format character, stripped and de-duplicated.
  Anything else, or a missing or cut-off line, stops the brain (exit 2) with an error that never contains a name.
- The names are added to the config's list through the same `add_never_touch` as the flag, so they apply exactly
  like it. `--never-touch` still works for `skydive serve` run by hand.

**Results:**

| Check | Result |
|---|---|
| `test_settings_stdin.py` (19, one new) | passed: line parsing and refusals; the add-only rule; the flag by hand; a brain started like the app whose `ps eww` and argv show no app name while its `session.created` carries the list; a bad or missing line stops it; new: a brain given the names by flag and one given them on stdin report the same list, in the same order |
| Mutation checks | the brain ignoring the line, or reordering it, fails the Python tests; the app putting the names back in `serveArguments` fails 5 Swift tests (BrainTuning, AppState, settings migration, control wiring) |
| Python: whole suite | **5853 passed**, 27 skipped |
| Swift: whole suite | **869 passed** (274 + 356 + 239), 3 skipped; the live repo-brain test `neverTouchAppsReachTheBrainButNotItsArguments` ran |
| Rust: workspace tests against this brain | **295 passed**, 4 ignored |

### 2026-12-23 — Backlog P-04 (Windows and Linux): the app in front for `skydive run`

**Done:**
- `skydive run` on Windows and on Linux with X11 now gives the safety gate the app in front, read on every
  decision, so `[app_policy]` rules apply there as on macOS (`policy/front_app.py`). Apps are named as those
  clients name them for `--private`, which is the name a client session reports as its app: on Windows the file
  stem of the foreground window's process image (a Store app's frame counts as the app's own process, as in
  `winlist.rs`); on X11 the active window's process name, executable file name and WM_CLASS. One app answers to
  several names there, so the gate gets the policy entry (or never-touch entry) that names it, as written.
- On Wayland the app in front is unknown (no Wayland protocol or portal reports it): `skydive run` warns at start
  that `app_policy` does not apply. Likewise with no graphical session.
- The Python and Rust naming rules are pinned by one file, `spec/app-name-vectors.json`, read by the Python tests
  and by `winlist.rs`, `proc.rs` and `target.rs` tests.
- The X11 reader uses libxcb through ctypes, not Xlib: Xlib reports a vanished window through a process-wide
  error handler (which `mss` also sets) and by default exits.
- **Bug fixed (found here):** the Windows client's `--private` matching stripped only `.exe` or `.EXE`, so
  `--private Notepad.Exe`, or an image named `KeePass.Exe`, did not match. It now ignores the extension's case.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/policy/test_front_app.py` (new): naming vectors, Windows and X11 readers with stand-in OS calls, gate, `skydive run` on Windows and Wayland | **51 passed** |
| `engine/tests/policy/test_front_app_xcb.py` (new): the libxcb reader against a fake X server on loopback (InternAtom, GetProperty, BadWindow) | **4 passed** (macOS, Homebrew libxcb) |
| Rust: vector tests in `winlist.rs`, `proc.rs`, `target.rs` | **3 passed**; the Windows one failed on the old matcher (`Notepad.Exe`) |
| `make check-windows`, `make check-linux`, clippy (host and `x86_64-pc-windows-msvc`), `cargo fmt --check` | clean |

**Not done or not measured:**
- Neither reader has run on a real Windows or Linux desktop: the Windows one is tested only with stand-in user32
  and kernel32 answers (its ctypes declarations never ran), and the X11 one only against a fake X server, not a
  real one with a window manager. P-04 stays open for that.
- The Linux client also accepts AT-SPI application names for `--private`; the reader does not read them.
- Found and filed as P-32: client sessions on Windows and Linux report the `--private` text as typed as their
  app (`pid:9`, a full path), and never send `client.state` outside tests.

### 2026-12-23 — Backlog P-05: fewer false positives on benign tasks, still fail-closed

**Done:**
- The name floor leaves "Reply" (also Reply All, Reply to All, Reply to Sender, "Reply…") and "Remove filter" (also
  "Remove filters", "Remove all filters", "Remove filter: <value>" when the value says nothing risky) to the model's
  score. Only as the whole name, only on a button, link or menu item outside any dialog, sheet or alert, and only
  when a model saw the screen (like a back-out name, S-14). Anything more ("Reply all and send", "Remove account",
  "Remove payment method", "Remove filter: Delete account"), a lookalike letter, a risky help text or id, a reply
  box (where Return sends) or a Reply button in a compose sheet still asks. The offline check still reads these
  names as risky, so without a model they still ask. The classifier agrees: those targets are no longer `send` or
  `delete`.
- Egress: a web link whose query reads as words (at most 8 named parameters, values of words and short numbers, at
  most 8 digits, no fragment) is data only when its path and query together reach 128 characters, the budget a
  readable path already had. A link therefore carries no more words than before; only the split between path and
  query changed. An email address, a token, a mixed-case run (base64), a link inside a value, a long number, a
  fragment or a mailto link keeps the 48-character limit.
- `tools/bench/policy_fp.py` also runs 24 risky steps (sends, deletes, payments, sign-ins, a password field, data in
  links, a terminal, and near-misses of the narrowed names) and reports any that did not ask as `missed`.
- Left open as S-18: a short query with a spaced card or phone number was never egress (unchanged), and words read
  off the screen can now leave in the query as they already could in the path.

**False-positive rate on benign tasks** (43 steps; recorded in `test_policy_fp.py`):

| Setup | Before | After | Risky steps missed (of 24), before and after |
|---|---|---|---|
| A decider that sees the screen and scores every step 0 | 3 (7%) | 0 (0%) | 0, 0 |
| No model decider, Background | 22 (51%) | 22 (51%): the maps link now asks only as one of D-012's blind links | 0, 0 |
| No model decider, Dry-run | 3 (7%) | 2 (5%): Reply and Remove filter, from the offline check's score | 0, 0 |

**Results:**

| Check | Result |
|---|---|
| New `test_p05_narrowed_rules.py`, and `test_policy_fp.py` with its new risky-steps test | 52 and 4 passed |
| Python: whole suite | **5905 passed**, 27 skipped; ruff check and format clean |
| Not measured | a real model's own scores on the narrowed names (needs a network) |

### 2026-12-23 — Backlog P-30: waiting requests survive a brain restart, paused

**Done:**
- **P-30, the request queue over a restart (persistence half):** requests waiting behind the running task now
  survive a brain restart (and an app reconnect), and come back **paused**: nothing runs on its own; the popover's
  Up Next marks them and offers Start and Remove. They are kept in `queue-<port>.json` in the brain's data folder
  (`storage/queue.py`), owner-only, replaced atomically on every change; a file that cannot be read is kept aside
  as `.bad`, like the app's routines.json and history.json, and one bad request is dropped on its own. Only the
  request's words, its own mode and a scheduled run's routine key are kept: never the push-to-talk pointer, never
  a task id, and never a request holding typed text or a secret (it waits in that session only). A user's stop
  clears the file; a closing session never does. Only a client that declares the new `queue_restore` capability
  (the app; not skydive-agent or `--self-test`) gets them, one live session at a time. Protocol: an optional
  `paused` on `task.updated` for a queued request that waits for the user, also after a failed task (additive in
  v1; wire types regenerated). Also fixed: once the requests paused by a failure were started or removed, a
  request queued later waited for good; a queued request that failed to start stayed listed as queued to the
  planner. Drag to reorder stays open (backlog P-30).

### 2026-12-23 — Backlog P-32: Windows and Linux client sessions name their app and report the one in front

**What changed:**
- The Windows and Linux clients sent `--private NAME` as typed as `target_app` (`Notepad.exe`, a full path,
  `pid:9`), compared whole by the brain, and never sent `client.state` outside tests, so in full screen no app
  was known. Now the session's `target_app` is the bound app's name as `spec/app-name-vectors.json` defines it:
  the exe stem on Windows (`winlist::find_target`); on Linux the first process name, comm, or the exe file name
  when comm is the kernel's 15-byte cut of it (`gnome-terminal-server`, not `gnome-terminal-`), whatever named
  the app (WM_CLASS, an AT-SPI name, `pid:N`).
- A new client seam, `Foreground`, says which app is in front: the foreground window's process on Windows (a
  Store app's frame counts as the app), the `_NET_ACTIVE_WINDOW`'s on X11, none on Wayland. `Client::report_state`
  sends `client.state` when `frontmost_app` or the held keys change, reading at most every 500 ms; the runner
  calls it before the request and in its loop, and the session reports again before command results, so the
  brain checks its next line against the app in front then. In full screen `frontmost_app` is the app in front,
  as the macOS client sends it (the spec restricts it only with a target); in Private mode still only the
  target's own name, null while another app is in front. No spec change.
- The brain: from a Windows or Linux client the gate gets the never-touch or `app_policy` entry that names the
  app as `--private` would (`front_app.client_app_name`, the rule `skydive run` uses on those hosts), so
  `[app_policy."Notepad.exe"]` or a full path applies to `notepad`. The never-touch check at session start uses it
  too.
- **Bug fixed (found here):** a never-touch entry written `KeePass.exe` is read as a bundle id (exact match), so a
  Windows Private session on `KeePass` was not refused once the client sent the app's stem; and with the old
  clients `--private keepass` already slipped past it. Both are refused now.
- `native/scripts/fake_brain.py --deny-app APP` sets a deny-all app policy for the client end-to-end tests.

**Results:**

| Check | Result |
|---|---|
| Rust, new: `session_fake.rs` (5: reported on change, throttled, Private mode names only the target, reported before results, nothing without a reader), `runner.rs` (2), `winlist.rs` (2), `proc.rs` (1), `target.rs` (2), `brain_e2e.rs` (1, real brain) | written before the code: against stubs all but the no-reader test failed; the runner tests did not compile before `private_scope`; the runner's reporting test and the real-brain test were re-checked by removing the fix (client loop calls; brain matching), and then failed |
| Full Rust suite (`SKYDIVE_PYTHON` set, `--test-threads=1`) | **311 passed**, 0 failed, 4 ignored |
| Python, new: `engine/tests/policy/test_client_front_app.py` (14, one over the session socket), 11 process-name vector cases in `test_front_app.py` | written first; 8 and 11 failed before the code |
| Full Python suite | **5932 passed**, 27 skipped |
| `make check-windows`, `make check-linux`, clippy `-D warnings` (host, `x86_64-pc-windows-msvc`, `x86_64-unknown-linux-gnu`), `cargo fmt --check`, ruff, `wire_types.py --check` | clean |

**Not done or not measured:**
- Nothing here ran on a real Windows or Linux desktop: `WinForeground` (GetForegroundWindow, GetCursorPos) and
  `X11Foreground` (`_NET_ACTIVE_WINDOW`, `_NET_WM_PID`, WM_CLASS) are type-checked only; the naming rules they
  call are tested with stand-in values. P-32 stays open for real-host runs.
- Wayland full-screen sessions report no app, so no per-app policy applies there.
- A Linux session reports one name, so a policy written under a WM_CLASS or AT-SPI name (`Navigator`) does not
  apply to it; the Windows client's `--private` still takes no `pid:N`.
- In Private mode the client's own `open` check now lists the app's name instead of the text typed (plus the
  process names it already read), so it can only refuse more.

### 2026-12-23 — A still screen no longer reads as a stopped capture

**Found by the FixtureApp e2e tester (HIGH):** in a Private session, a request after the shared app sat unchanged for
over about 10 s often ended "The screen stopped updating for 14 s: check Screen Recording for SkyDive". The macOS
client sent its 1 s heartbeat only when ScreenCaptureKit delivered a frame, and ScreenCaptureKit delivers none (often
not even idle frames) for a window that does not change; the brain's feed check (`FEED_STALL_S` 10 s plus a 2 s
grace) then took a healthy capture for a dead one. Frame gaps of up to 14 s were seen, and the opt-in `idle` scenario
failed 2 of 3 runs. The same applied to a still whole screen, and in the all-displays frame a still display dropped
out after 3 s.

**Done:**
- macOS client: while the stream runs, a timer (`ScreenCapturer.quietTick`) repeats the last frame once the
  heartbeat passes without one: the same JPEG, `changed_rect` [] and the old picture's own `captured`, never a later
  one. It stops with the stream (`stop`, `stream(_:didStopWithError:)`), and sends nothing while ScreenCaptureKit
  reports no picture (blank, suspended, stopped), after a change whose frame never went out, or in Private mode
  while the bound app is gone or shows no window. A capture that really stops (Screen Recording revoked, the
  display asleep) still goes quiet, so the brain's stall message still fires.
- ScreenCaptureKit's silence was not taken to mean "unchanged": the brain no longer plans on an old picture. New
  brain-to-client event `media.frame.request` {request_id} (additive in v1; spec, generated Swift and Rust types),
  sent only to clients with the new `frame.request` capability. Before each model turn, when the newest picture is
  older than `PICTURE_FRESH_S` (2 s, counted from its `captured`), the brain asks for a new one and waits up to
  `FRAME_REQUEST_WAIT_S` (3 s) for a frame captured just before it was sent; a heartbeat repeating the old picture
  does not count. None in time: the task stops with the usual "The screen stopped updating" words and acts on
  nothing. The macOS client declares the capability when it captures and answers with `SCScreenshotManager` (the
  stream's own filter and configuration, through the usual change gate and mask), `captured` set to when it was
  asked for; with all displays, each display takes its own picture and the composer sends it at once.
- The Rust clients do not declare the capability: they grab the screen afresh for every frame, heartbeats included
  (`protocol.rs` says so). Older clients are never sent the event and keep the old behaviour.
- The FixtureApp `idle` scenario lives on the m4 line (commit `5ab0d8b`), not in this branch's base, so its update
  is a separate patch, not run here: it waits for the picture to stand still for 11 s (counting the heartbeats that
  came meanwhile, at least 8), then runs an instant request and, after another 11 s, a planned one, which must ask
  for a new picture first; it joins the default set.
- Filed as B-M11: Live act, MCP act and Insert run on the newest picture without asking for a new one.

**Results:**

| Check | Result |
|---|---|
| New `test_quiet_feed.py` (heartbeats are not a stall; the turn asks for one new picture; a repeated old picture or no answer stops the task; a real stall is still reported, before any request; old clients are never asked; a recent picture needs no request) | 7 passed |
| New `QuietStreamTests.swift` (a quiet stream heartbeats with the old picture and its own capture time; a stream that stopped on its own, a stopped capture, a no-picture status and a missed change send none; a new picture on request goes out unchanged with its own time; all displays compose it at once; the capability) | 10 passed |
| Python: whole suite | **5932 passed**, 27 skipped; ruff check and format clean |
| Swift: whole suite | 284 + 356 + 241 tests passed; `make ci-swift-lint` clean |
| Rust: whole workspace, fmt, clippy `-D warnings` (host and Windows), `make check-windows`, `make check-linux` | 298 passed, 4 ignored; all clean |
| Not run | the FixtureApp `idle` scenario (left to the designated FixtureApp tester); `SCScreenshotManager` against a real stream (the tests drive the capturer without one) |

### 2026-12-23 — Backlog S-16 (a): the macOS client checks for a password field right before typing

**Done:**
- On the whole screen, a click then plain text before the client had reported the field (the focus report lags,
  `secure_rects` is read at most every 0.5 s after the screen changes) typed into a password field without asking.
  Now the macOS client checks the focused element right before a `type` line types, in Background (the target
  app's focused element and the field its last click focused, before any accessibility write or key) and Drive (the
  system-wide focused element, and secure keyboard input), and for `type #N` once the field has focus:
  AXSecureTextField as role or subrole refuses the line with the new client error `secure_field`, unless the line
  carries the new `WireCommand.secure_ok`. The refusal carries no text and plans nothing. Dry run and Guide are
  unchanged. Only an executor whose poster reaches the OS reads the real focus, so no test depends on the machine.
- The brain sends `secure_ok` on a type line the gate let into a password field (the user said yes, or
  confirmations are off). On a `secure_field` refusal it plans focus as a password field, checks the line again with
  that field as the target, asks `type N characters (into a password field)`, and after a yes sends the same line
  again with `secure_ok`; after a no the task ends as any declined line does ("You declined type "[typed text]"").
  The refusal, the question and the ending never carry the typed text.
- A password field the brain knew of now asks as a password field whatever the risk score (before, a high score
  asked with the score as its reason, so a yes would not have carried `secure_ok` and the user would have been asked
  twice).
- Spec: `secure_ok` and `secure_field` added (additive in v1); `Wire.swift` and `wire.rs` regenerated. The Windows
  and Linux clients ignore the field and do not check yet.
- S-16 now holds only (b): with confirmations off the password ask is an allow, and the client's refusal is resent
  with `secure_ok` unasked. Whether it should hold is the owner's decision; `test_known_gap_*` pins it.
- Not covered: spaced text after a click into an unseen password field asks twice (first "the focused element is
  unknown", then, after the client's refusal, "into a password field"); a password typed one key at a time with
  `press` is not text to the gate or the client check.

**Results:**

| Check | Result |
|---|---|
| `test_password_field_every_path.py` (40) | passed; the two `test_known_gap_*` cases for (a) became refusal → ask → no (6 paths), → yes → resend with `secure_ok` (8 paths), a no ends the task with no text in any event, a known field sends `secure_ok` once (also at a high risk score), ordinary lines never carry it; (b) still pinned, also through a client refusal. 18 failed before the brain change, 1 before the risk-score change |
| `SecureFieldTypingTests.swift` (13) | passed: Drive refuses on a secure focused role or subrole and on secure keyboard input, `secureOK` posts, an ordinary field and keys post, dry run and Guide unchanged, Background refuses before any AX write or key (AX typing off, recording poster), `type #N` refuses after focus and inserts once confirmed, the confirmed key fallback keeps the flag, a test poster reads no real focus, the wire field decodes |
| Python: whole suite | **5893 passed**, 27 skipped |
| Swift: whole suite | **884 passed** (287 + 356 + 241), 9 skipped (the repo-brain tests: no `.venv` in this worktree) |
| Rust: fmt, clippy (host and `x86_64-pc-windows-msvc`), workspace tests against this brain | **295 passed**, 4 ignored |
| `make ci-swift-lint`, ruff check and format | clean |

### 2026-12-23 — Three defects from the end-to-end tester

**Done:**
- **The first turn waits for the first element table.** A request sent in the first ~100-200 ms after a client
  connected ran before the client's first `ax.elements` table: `ElementStore.wait_for` returned at once while nothing
  had been received, so `#N` lines were refused ("no element table this turn"), a scripted model burned its turns
  in about 10 ms, and a click in that turn was recorded as a "plan" step, so the routine offered could not replay
  without the model. A client that declares `ax.elements` and is bound to a target app now has its first turn wait
  up to 1 s (`FIRST_TABLE_WAIT_S`) for the first table. At most once per session: after a table has arrived, or
  the wait has run out, turns behave as before. Clients without the capability never wait.
- **`type #N` is refused on a known non-text control.** When table numbering shifted, `type #2` landed on a Search
  button: the client focused it and posted the keys, and a space would press it. The grammar now refuses `type #N`
  on buttons, links, checkboxes, radio buttons, menu items, menu bar items, menu and pop-up buttons, tabs, sliders,
  incrementors, disclosure triangles and colour wells (macOS roles, and the roles the Windows and Linux clients
  report). The reason tells the planner what to do instead, and the next turn recovers. Fields, combo boxes and
  every other role (cells, groups, web areas, unknown or custom editors) still get the text, through the client's
  key-event fallback when needed. The macOS client is unchanged: it already refuses (`stale_target`) an element
  whose role differs from the table the brain checked, so every `type #N` it receives has passed this rule.
- **A routine run by a name that is not saved** now ends with `No routine named “X”.` (the name as written after
  "run", capped at 60 characters, as the scheduled-run refusal shows names), not "SkyDive could not handle that
  request". The code is still `bad_event`.

**Results:**

| Check | Result |
|---|---|
| New tests: the first-table wait (store and over the wire, with the routine offered), `type #N` on 20 non-text roles and 14 accepted roles, `type #2` on a button over the wire, the unknown-routine message | all passed; each failed before its fix |
| Python: whole suite (`8509287`) | **6020 passed**, 27 skipped; ruff check and format clean |
| Speed budgets (`engine/tests/e2e/test_speed_budget.py`) | passed (their clients do not declare `ax.elements`, so nothing waits) |
| Swift, Rust | **not run**: no Swift or Rust file changed (`spec/line-vectors.json` is unchanged; one spec description changed) |

### 2026-12-23 — S-16: a password typed one key at a time asks too

**Done:**
- `press a`, `press shift+b`, `press 1`, `press space`, `press option+p`, `press a+b` and `hold a` put characters
  into the focused field, but the gate and the macOS client checked only `type` lines: a password typed one key at
  a time reached a password field unasked. Now a `press` or key `hold` of a character key or Space without Cmd or
  Control (held keys counted) is typing (`gate.keys_into_field`, `Executor.entersText`). Into a password field
  the brain knows of it asks `type 1 character (into a password field)` and, after a yes, goes with `secure_ok`;
  the macOS client refuses such a key without `secure_ok` with `secure_field` (Background before any AX press or
  key, Drive also under secure keyboard input), and the brain's refusal, ask and resend loop covers presses and
  holds. Return, Tab, Escape, arrows, Delete, function keys, a lone modifier and other shortcuts (Cmd+A) are not
  checked and are unchanged.
- Cmd+V (and Control+V, Cmd+Shift+Option+V) into a password field asks `paste the clipboard (into a password
  field)`, and the client refuses it unmarked. Decision: the clipboard often holds a password (copied from a
  password manager), and pasting it into a field is the same credential entry as typing it; a page planted for the
  agent could ask it to paste the user's clipboard into its own password field. The ask costs one confirmation
  where a password manager flow is wanted.
- A typed key keeps the planned focus in its field, as typed text does, so after a click inside a reported password
  field, or after the client's first refusal, each later key asks before it is sent. After a key a client's focus
  report is old, as after typed text, so with only a report the next key reaches the client unmarked and is refused
  first.
- The client's refusal outranks the brain's view of the keys: a key line it refused asks even when the brain read
  it as a shortcut (it counted a Cmd the client reported held but did not hold). A refused `hold` no longer counts
  as held, so its question does not say `(held: ...)`.
- Keys are never logged: the engine's masking (`mask_inputs`: run log, receipts, stop reasons, task notes) and the
  Mac app's (`TypedText.masked`: history, receipt export, the headless client's log) show the key of a press, hold
  or release that types a character as `[key]` (`press [key]`), as typed text is always masked whatever the field.
  A held character key in a confirmation (`held: [key]`) and in the client's let-go log lines is masked too.
  Return, Tab, arrows, modifiers and shortcuts stay readable; prose that names a key loses it.
- Spec: `secure_ok` and `secure_field` cover presses and holds (descriptions only); `Wire.swift` and `wire.rs`
  regenerated. With confirmations off keys go through unasked like typed text (S-16 (b), pinned).
- Not covered: the Windows and Linux clients still do not check; a key after a click on an unnamed element with a
  table does not ask "SkyDive cannot tell what has focus" the way plain typed text does (the macOS client's check
  covers it there); in Drive with secure keyboard input on anywhere, every character key is refused until the user
  says yes, as typed text already was.

**Results:**

| Check | Result |
|---|---|
| `test_password_field_key_presses.py` (81) | passed: which keys are text (character keys, Space, Option, two keys, held Shift; not Return, Tab, Escape, arrows, lone modifiers, Cmd+A; Cmd+V and held Cmd then V paste), the floor; a focus report and a click inside a reported field ask on every path; a paste asks; after a yes one send with `secure_ok`; other keys never ask as typing nor carry the flag; adversarial: `press p`, `press a`, `press tab` (each character asks, Tab does not; with only a focus report the second key is refused first), the first no stops the rest, keys into a field known only by the refusal (no → never resent; yes → resent with `secure_ok`, Tab untouched), the next key after a refusal asks before it is sent, a refused hold asks without calling itself held, a Cmd only the brain thought held, presses split over three turns (with a refusal and with a focus report); confirmations off pinned; masking, and no key in the run log or any event but the command (known field and refusal). 68 failed before the brain change |
| `SecureFieldTypingTests.swift` (24), `TypedTextTests.swift` (13) | passed: character keys, Space, Option, two keys, a held character key and pastes refused in Drive (also under secure keyboard input) and Background (before any AX press or key), nothing posted and no key in the refusal; held Cmd then V refused, held Cmd then A and held Shift decide; Tab, Return, Escape, arrows, Delete, F5, Caps Lock, lone modifiers and Cmd+A pass; `secureOK` posts; an ordinary field takes keys; dry run and Guide unchanged; a mixed sequence; key masking and summaries. 8 key tests and the masking test failed before the client change |
| Python: whole suite | **6142 passed**, 27 skipped |
| Swift: whole suite | **914 passed** (309 + 361 + 244), 9 skipped (the repo-brain tests: no `.venv` in this worktree) |
| Rust: fmt, clippy `-D warnings` (host and `x86_64-pc-windows-msvc`), workspace tests against this brain | **311 passed**, 4 ignored |
| `make ci-swift-lint`, ruff check and format, `wire_types.py --check` | clean |

### 2026-12-23 — Backlog B-M11: direct commands ask for a new picture too

**Done:**
- Only a model turn asked a `frame.request` client for a new picture when its newest was older than
  `PICTURE_FRESH_S` (2 s). The other paths that gate or aim input through a frame read the newest one as it was,
  which on a still screen may be a heartbeat repeating a picture taken long before. Each path:
  - **MCP act, Live act, Insert and instant commands** (`SessionBrain.raw`): the lines were written elsewhere, but
    each is gated against the frame (the decider's picture, the password-field rectangles reported for it) and sent
    with its `frame_seq`, which the macOS client maps through that frame's geometry. A window that moved while
    ScreenCaptureKit sent nothing would take the click at its old place. Now a batch with a line that acts on or
    aims at the screen (`MUTATING`, coordinate and element-reference verbs: `wire.ON_SCREEN`) first goes through
    the same check (`wire.check_picture`, which wraps `feed_stalled` and `stale_picture`), then is read and aimed
    through the newest frame, the new picture. A batch that only speaks, notes or waits asks nothing.
  - **Saved routine replay** (`routine_runner.replay`): it runs before any model turn and gates and sends each step
    against the newest frame; each step now gets the same check (it also gained the dead-feed check it lacked).
  - **Live `@"target"` through the grounding model** (`Resolver.find`, opt-in `grounder`): the model located the
    target on the newest frame. It now gets a recent picture first (`Resolver(fresh=...)`, wired in
    `LiveService`). The accessibility tiers read the app live and are unchanged.
  - Not changed: the model turn's planner and dispatcher (after the turn's check), the post-action verifier and
    Live's `check` (they read the screen, they do not aim input), Live's frame stream to its model (the lines are
    planned there; the act's own check covers their aim), the let-go `release mouse` (no point).
- No new picture in time (`FRAME_REQUEST_WAIT_S`, 3 s): the batch raises `ScreenFeedStopped`, "The screen stopped
  updating for N s: check Screen Recording for SkyDive", and nothing is sent. MCP act returns that error, Insert
  reports "Insert did not run", an instant command or routine stops its task with those words, and the Live tool
  answers its model with them.
- A recent picture, a local session and a client without `frame.request` (the Rust clients, older apps) return
  at once, as before: no request and no wait.
- The model turn's check now calls `check_picture` too (same behaviour, one copy of the rule).

**Results:**

| Check | Result |
|---|---|
| `test_quiet_feed.py`, 25 new (32 in all): on each of MCP act, Live act, Insert and an instant command, an old picture gets one request and the commands go with the new picture's `frame_seq`; a repeated old picture or no answer stops it, nothing sent, within the bounded wait; a recent picture asks nothing and runs in well under the wait; a client without the capability runs as before; a speak-and-note batch asks nothing; Live grounds a target on the new picture, and on no answer neither grounds nor acts; a routine replays on the new picture, or stops before its first step | passed; **16 failed before the change** (the old-picture and no-answer cases on every path, Live and routines); the 9 guards passed before and after |
| `test_speed_budget.py`: new test, a `frame.request` client whose pictures are recent (the protocol client can now say when each frame was captured): turns and instant commands start in a few ms, with no request | 9 passed |
| Python: whole suite | **6207 passed**, 27 skipped (before the speed test was added; the e2e files and `test_model_unavailable.py` rerun after it: 23 passed); ruff check and format clean |
| Swift, Rust | **not run**: no Swift or Rust file changed (no spec change) |
| Not run | a real macOS client with a moved window and no frames (the tests use fake clients); `docs/architecture/file-inventory.md` line counts not refreshed |

### 2026-12-23 — S-18 (first half): a card or phone number in a short link asks

**Done:**
- `egress_evidence` now finds a card or phone number in any part of a link, however short: a query key or value, the
  fragment, a path segment, and the host labels left of the domain (`number_evidence`). Before, a query under 48
  characters (`?d=4111+1111+1111+1111`, `?p=206+555+0100`) and a path or host under its budget passed.
- Cards: 13-19 digits that pass the Luhn checksum and start like a payment card (3-6, Mastercard's and Mir's
  2-series), joined by any of space, `+`, `%20`, `-` and `.` in any grouping or mix, zero padding dropped. Phones: 10-15
  digits in a usual layout: with a country code (`+1 206 555 0100`, `+12065550100`, `0044 20 7946 0958`), North
  American (`206 555 0100`, `(206) 555-0100`, `1-206-555-0100`), or national with a trunk 0 (`020 7946 0958`,
  `01 23 45 67 89`); without a country code the separators must be one kind. Digits are read through
  percent-encoding (also encoded twice), fullwidth and other-script digits, invisible characters between them (zero-width
  space, joiner, word joiner, BOM, soft hyphen), Unicode dashes and no-break spaces. The evidence names the kind of
  number, never its digits.
- Dates (2026-12-23, 23.12.2026, 12/23/2026, 20261223) are not joined into numbers, and no longer count toward a query of
  words' 8-digit limit (P-05): a booking link with check-in and check-out dates no longer asks with a model.
- Left out, pinned by `xfail` tests and kept in S-18: a number split across two parameters (joining parameters would
  read numeric ID pairs, coordinates and date pairs as cards one time in ten, and a planner told to hide a number can
  pick another spelling anyway); ten bare digits with no layout or country code (indistinguishable from an order or
  account number); a card inside an unbroken run of more than 19 digits, or with prefix 1, 7, 8 or 9 (millisecond times,
  post IDs and ISBNs would pass the checksum one time in ten).
- `tools/bench/policy_fp.py`: 40 benign links with ordinary numbers (dates, times, years, zip codes, flight numbers,
  order and tracking numbers that fail the checksum, versions, prices, coordinates, pages and offsets, ISBN, post IDs,
  timestamps, a UUID) and 13 risky ones (cards and phones in short links, in the path, fragment and host, fullwidth,
  zero-width).
- Found, not fixed (in S-18): a Google Maps place link copied from the address bar asks, its `data=!4m6…0x…` blob
  read as an encoded value in the path (`_opaque`).

**Benchmark** (`python3 tools/bench/policy_fp.py`; 83 benign steps, 37 risky; the new steps added first, then measured
before and after the change):

| Setup | Benign steps asked, before | After | Risky steps missed, before | After |
|---|---|---|---|---|
| A decider that sees the screen and scores every step 0 | 1 (the booking link with dates) | 0 | 13 | 0 |
| No model decider, Background | 62 (every link asks as a blind action, D-012) | 62 | 1 (the zero-width typed link) | 0 |
| No model decider, Dry-run | 3 | 3 (Reply, Remove filter, and the booking link's `checkout` in the offline check) | 13 | 0 |

**Results:**

| Check | Result |
|---|---|
| New S-18 tests in `test_p05_narrowed_rules.py` (126 and 2 `xfail`) | passed; 66 failed before the change (every card and phone case, and the booking link); `test_policy_fp.py` failed on its recorded numbers |
| Policy tests (`engine/tests/policy/`: narrowed rules, categories, review fixes, benchmark) | 598 passed, 2 xfailed |
| Python: whole suite | **6308 passed**, 27 skipped, 2 xfailed |
| ruff check and format | clean |
| Swift, Rust | **not run**: no Swift or Rust file changed |

### 2026-12-23 — S-16: the Windows and Linux clients check for a password field right before typing

**Done:**
- The Windows and Linux clients typed a `type` line, or a press or key hold that types a character or pastes, into
  a focused password field the brain could not know of (they send no focus report or `secure_rects`), and ignored
  `secure_ok`. Now, as the macOS client does, they check right before the keys go out (`native/core/src/secure.rs`,
  `Client::check_secure`): a line that enters text (the macOS `entersText` rule, held keys counted) without
  `secure_ok` asks the accessibility backend (`Accessibility::focused_field`, a new trait method with no default)
  about the element the keys would reach. A password field refuses the line with `secure_field` and the same words
  as macOS; nothing is posted and the refusal carries no text. Dry run never reaches the check. The brain's refusal,
  ask and resend loop needed no change.
  - **Windows** (`uia::focused_field`, `win::ax`): Drive reads `GetFocusedElement` (any app: keys go to the system
    focus); Background reads `ElementFromHandle` on the target's focus window (where its keys are posted; a classic
    password Edit control is its own window) and the system focus when it belongs to the target (pid and start
    time). `CurrentIsPassword` true, or unreadable (as in the tree read), refuses. Only the process id and
    IsPassword are read, never a name or value. Gap: in Background, while the target is not in front, a password
    field in a browser page or other UI without its own window is not seen.
  - **Linux** (`atspi::focused_field`): a node with the FOCUSED state in the bound target's own AT-SPI connections,
    by numeric role (`ROLE_PASSWORD_TEXT`) or role name; never a Text call, nothing under a password field, hidden
    subtrees skipped, the walk's caps and pid plus start-time rules. Drive is the only Linux mode that posts keys.
  - **Where the check cannot run** (a Linux full-screen session, which by design never connects to AT-SPI; no
    focused element found; UIA reporting no focus) the line goes through, and the client says once per reason
    `note: password-field check could not run (...)`, printed even without `--verbose`. Decision: allow, because a
    refusal there claims a password field nobody saw; the brain would then ask "into a password field" before every
    typed line, a question nearly always wrong that teaches the user to say yes, and on Linux full screen it would
    ask about every line of every Drive task. The brain's gate still asks for a password field it knows of. Not
    done, left to the owner (backlog S-16): letting a Linux full-screen Drive session read the focused element over
    AT-SPI for this check alone, which would turn the accessibility bus on for every app.
  - `type #N` is not checked by these clients: they put its text into that element (UIA ValuePattern, AT-SPI
    EditableText), never into the focused one, and a password field is never in their element tables.
- The rule is pinned for all three implementations by the new hand-written `spec/secure-key-vectors.json` (63
  lines with held keys: typed text, character keys, Space, Shift and Option, pastes, right-hand modifiers, held Cmd
  or Control, and keys that type nothing). The brain's `types_into_field`, the macOS `Executor.entersText` and
  `secure::enters_text` agree on every one.
- `protocol.rs` `WireCommand` keeps `secure_ok`. Spec README, native READMEs and backlog S-16 updated.
- Nothing ran on real Windows or Linux: the UIA and AT-SPI readers are type-checked for both targets and their
  decisions tested with stand-ins only.

**Results:**

| Check | Result |
|---|---|
| New Rust tests: `secure.rs` (4), `session_fake.rs` (9: Drive and Background refuse text and keys into a password field with no text and nothing posted, `secure_ok` types without a check, an ordinary field passes, keys that type nothing are never checked, a held Control makes V a paste and A a shortcut, Private Drive names the target, an unknown focus passes with one log line, dry run and `type #N` unchecked), `runner.rs` (1), `uia.rs` (1), `atspi.rs` (3), Linux `ax.rs` (1), `secure_key_vectors.rs` (1) | passed; 7 of the 9 session tests failed with the check call removed (the other two are pass-through guards) |
| New `brain_e2e.rs` (2): a `skydive-windows/0.1` fake client, Background on FixtureApp, against the real brain (scripted model) | passed: refusal → the brain asks "into a password field" without the text → yes → the line comes back with `secure_ok` and is typed with one check only, task done; a no types nothing. Both failed with the check call removed |
| `test_secure_key_vectors.py` (64), `SecureKeyVectorTests.swift` (1) | passed |
| Rust: whole workspace against this brain (`--test-threads=1`), `cargo fmt --check`, clippy `-D warnings` (host, `x86_64-pc-windows-msvc`, `x86_64-unknown-linux-gnu`), `make check-windows`, `make check-linux` | **333 passed**, 4 ignored; all clean |
| Python: whole suite | **6398 passed**, 27 skipped, 2 xfailed; ruff check and format clean |
| Swift: whole suite | **916 passed** (310 + 362 + 244), 9 skipped (the repo-brain tests: no `.venv` in this worktree); `make ci-swift-lint` clean |
| Not run | anything on a real Windows or Linux desktop (UIA `GetFocusedElement`/`ElementFromHandle`/`CurrentIsPassword`, the AT-SPI FOCUSED walk over D-Bus): type-checked only |

### 2026-12-23 — P-08 (never-touch half): the Windows and Linux clients black out and refuse never-touch apps

**Done:**
- `native/core/src/never_touch.rs`, pure over a window list (topmost first, global points): which windows belong to a
  listed app, what of a frame to black out, and whether planned input would land on one. An entry lists an app as the
  brain matches it (whole words, an id only itself) or as `--private` names it (spec/app-name-vectors.json:
  `KeePass.exe` lists KeePass); a window is listed with its app, or as the dialog of a listed window (Windows
  `GW_OWNER`, X11 `WM_TRANSIENT_FOR`), or as a Windows Store frame showing a listed app. The exe stem and the
  `--private` rule now live there; `winlist.rs` re-exports them.
- Black-out: each visible listed window, clipped to the frame's region, minus the opaque windows of other apps above it
  (less a border of 8 points, for rounded corners and edges); a possibly translucent window (Windows layered, X11
  32-bit visual or opacity below full) hides nothing. Mapped to frame pixels rounded outward and grown a pixel, and
  painted before the change grid is sampled and before encoding (Windows after the crop and downscale, Linux on the
  canvas before `into_frame`, the portal path too).
- Session (`core/src/session.rs`): a client whose backends list windows (`Backends.windows`, new `WindowList` seam)
  declares `never_touch`. Nothing is captured before `session.created` and the brain's proof. With a list, every frame
  carries `CapturePlan.black`; the window list is read again after the grab and a listed window that moved drops the
  frame; a list that cannot be read sends no frame (counted against the retry budget). Input is refused with
  `never_touch` when a press, release, scroll or drop lands on a listed window (its blacked-out part, or where it is the
  topmost window taking clicks: a click-through overlay does not shield it), when keys go to a listed focused window
  (Drive), or when the bound app itself is listed (Background input and element actions). A press without a point acts
  where the OS pointer is, else where the agent's last events left it; unknown is refused. Dry run refuses the same.
  A list sent to a client that cannot list windows stops all frames and input.
- Windows (`winlist.rs` `app_windows`, `win/probe.rs` `WinWindows`): EnumWindows z-order, DWM extended frame bounds,
  GW_OWNER, WS_EX_LAYERED and WS_EX_TRANSPARENT, the image path per process; a failed EnumWindows is an error, not an
  empty list. Keys: the foreground window.
- Linux X11 (`windows.rs` `app_windows`, `x11.rs` `X11Windows`): managed clients from `_NET_CLIENT_LIST_STACKING` (else
  `_NET_CLIENT_LIST`) plus override-redirect windows, ordered by their frames' place among the root's children
  (QueryTree), each frame's geometry with its border, `_NET_WM_PID` (windows without it are kept, named by WM_CLASS),
  `WM_TRANSIENT_FOR`, depth, `_NET_WM_WINDOW_OPACITY`, InputOnly. Keys: the X input focus mapped to its client;
  PointerRoot or the root as focus refuses keys (they follow the pointer).
- Wayland: no window list, so the client does not declare `never_touch` (documented in `native/README.md` and
  `spec/README.md`); the brain keeps refusing its whole-screen sessions while the list is set.
- Left in P-08: all displays in one frame; a run on real Windows and X11 desktops; the limits listed there.

**Results** (this Mac, Rust 1.98.1; `SKYDIVE_PYTHON` set to a worktree venv with the brain):

| Check | Result |
|---|---|
| New tests: 24 in `never_touch.rs` (z-order, translucent and click-through windows, partly off-screen, two displays with a negative origin, HiDPI and 150 % mapping, minimized, dialogs and owner loops, Store frames, pixel painting in both layouts), 12 session tests in `session_fake.rs`, 2 Windows (`winlist`, `frame`), 4 Linux (`windows`, `pixels`), 1 end to end | passed |
| `brain_e2e.rs`: a fake client declaring `never_touch` against the real brain (scripted fake model) with `--never-touch 1Password` | its whole-screen session is accepted, frames carry the black-out, the model's click on 1Password's window is refused with `never_touch` and the brain stops the task |
| Rust: whole suite, `cargo test --locked --no-fail-fast -- --test-threads=1` | **354 passed**, 0 failed, 4 ignored (timing harnesses) |
| clippy `-D warnings`: host, `x86_64-pc-windows-msvc`, `x86_64-unknown-linux-gnu`; `cargo fmt --check`; `make check-windows`; `make check-linux` | clean |
| Python, Swift | **not run**: no Python or Swift file changed |
| Not run | the real window readers on Windows or an X11 desktop (only type-checked); `docs/architecture/file-inventory.md` refreshed in its own commit |

### 2026-12-23 — P-08 (all-displays half): the Windows and Linux clients share every display in one frame

**Done:**
- `native/core/src/displays.rs`, pure: the port of the macOS composer (`DisplayLayout.swift`, `ScreenCapturer.part`
  and `compose`). The frame is the displays' bounding box in global points (negative origins and gaps included), one
  scale for all: the least dense display's `scale`, smaller when the long edge would pass 2560 px (macOS
  `allDisplaysMaxEdge`). Rectangles are rounded at their edges, so touching displays meet with no black seam or
  overlap (the macOS layout rounds sizes and can leave a one-pixel seam). Each display's picture is box-averaged into
  its rectangle at whatever size the backend captured it; black elsewhere. At most 16 displays (the spec's limit);
  a repeated id or a display without a usable size gives no layout and the session sends one display.
- Frame to global: through the display whose rectangle holds the pixel, so a point by a seam stays on its display; a
  pixel in the black is refused (`bad_command: point on no display`) instead of being sent for the OS to clamp (the
  macOS client maps it linearly). New `plan::ToGlobal` seam, implemented by `Mapping` and `Layout`.
- Never-touch on the composed frame: the plan's black rects clipped to each display and mapped at that display's own
  scale (rounded outward, a pixel of margin), so a window across a seam is hidden on both sides; painted before the
  change grid is sampled and before encoding. The window list is read before and after the grab, as for one display.
- Session: `ClientConfig.all_displays` (new `--all-displays` flag, off by default, refused with `--private`). In
  full screen with two or more displays and a backend that can read each display (`Capture::all_displays`,
  `read_display`, `encoder`: new default-off seam), every frame shows them all. The displays are read before every
  frame: one unplugged, added or moved is laid out as it is now (a new geometry restarts the change gate, so that frame
  is all change); a line read from a frame whose arrangement changed since is `stale_target`; a display that cannot be
  read, or is no longer where the layout has it, drops that frame only (retry budget); down to one display the frames
  are ordinary one-display frames. Declared to the brain as the spec defines for an all-displays frame:
  `media.frame.meta.displays` (each display's rect, `pointer` when the OS says where the pointer is), `region` (the
  bounding box) and `display` (the pointer's, else the scope's). No capability: the brain reads `displays` from any
  client (`perception/layout.py`). Rust `FrameMeta` gains `displays` and a `FrameDisplay` type.
- Windows (`win/capture.rs`): one Windows.Graphics.Capture monitor item per monitor (kept open, so Windows draws its
  border around each), read whole, composed in BGRA and encoded by WIC at the composed size. Per-monitor DPI aware, so
  mixed DPI is already one physical-pixel space (scale 1 everywhere).
- Linux X11 (`x11.rs`): each RandR monitor read from the root window, composed in RGB, JPEG at the composed size
  (never refit to 1920 wide, which would break the rects the brain gets). Wayland: the portal shares one display, so
  the client sends that one (disclosure and `--help` say so).
- Help, status line ("sharing the full screen of every display"), both disclosures and `native/README.md`,
  `native/windows/README.md` updated. P-08 now lists only real-desktop runs and limits.

**Results** (this Mac, Rust 1.98.1; `SKYDIVE_PYTHON` set to this worktree's venv, whose `skydive` is the worktree's):

| Check | Result |
|---|---|
| New tests: 13 in `displays.rs` (two and three displays, negative origins, gaps, mixed DPI 2x/1x and 1.5x/1.25x, the 2560 budget, no-layout cases, frame↔global round trips over every 5th/7th pixel, seams, box averaging and layout conversion, composing through a fake backend, a failed display read, black-out across a seam at 1x/2x and at a scaled-down frame, an unplugged display), 5 session tests in `all_displays.rs` (two displays with a negative origin and the pointer's display, a gap click refused; three mixed-DPI displays over budget; unplug mid-session: stale line, new layout, a failing display read, back to one display; never-touch across a seam blacked out and refused on both sides; off by default, no backend support, Private mode), 1 spec test, 1 Windows (`frame.rs`), 2 Linux (`pixels.rs`: the JPEG is the layout's size), flag and disclosure assertions | passed |
| Mutations (each reverted): a gap pixel mapped to display 1; the black-out mapped over the whole region instead of per display; no arrangement check on old lines; macOS-style size rounding | each failed new tests: 2, 2, 1 and 5 |
| `brain_e2e.rs`: a `skydive-windows/0.1` fake client with two 640x800 displays (one at x -640), `--all-displays`, against the real brain (scripted model) | passed: the brain takes the metadata without an error, its click at frame (100, 400) is planned at global (-539.5, 400.5) on the left display, the task ends done. With rects that do not fit the picture the brain answers `bad_event` and the test fails |
| Rust: whole suite, `cargo test --locked --no-fail-fast -- --test-threads=1` | **399 passed**, 0 failed, 4 ignored (timing harnesses) |
| clippy `-D warnings`: host, `x86_64-pc-windows-msvc`, `x86_64-unknown-linux-gnu`; `cargo fmt --check`; `make check-windows`; `make check-linux` | clean |
| Python, Swift | **not run**: no Python or Swift file changed |
| Not run | the per-display readers on a real Windows or X11 desktop, with one monitor or several (only type-checked); the composer's speed with full-resolution 4K monitors (it box-averages every source pixel on the session thread) |

### 2026-12-23 — Backlog P-25: before and after pictures on a receipt (brain side)

**Done:**
- New setting `receipt_pictures`, **off by default**. The README promises that run logs and history keep no screen
  content, so storing screen pictures has to be the user's choice. A working-folder `skydive.toml` cannot turn it on
  or keep pictures longer (it is in `CWD_CONFIG_UNTRUSTED`).
- With the setting on, a task keeps two pictures in `data_dir/receipt-pictures` (`storage/pictures.py`): the newest
  frame when the first acting line goes out, and the newest frame when the run ends. Each one is the client's own frame
  (never-touch black-outs kept), at most 640 px wide, saved again as a JPEG with no metadata. Files are 0600 and the
  folder 0700 (an existing folder is tightened). Each file is written to a temporary file, flushed to disk and renamed,
  so a failed write leaves nothing behind.
- The receipt gains `pictures: {before, after, not_kept?}`, with ids (file names) and the reason any picture was not
  kept. The run log keeps the receipt. The client's `task.receipt` leaves `pictures` out, so the spec's `Receipt` is
  unchanged and the ids never leave the brain. No prompt is built from a receipt.
- Password fields: a frame that could show one is **skipped, not blacked out**. The client reports password fields
  late (it reads them at most every 0.5 s), may send the list again for the same frame, and reads only the shared or
  frontmost app. The reported boxes also leave out what sits beside a field, such as a "show password" toggle or an
  autofill list. The brain waits until a frame is 1 s old before judging it. It skips the frame if that frame, or any
  later one, lists a password field. It also skips the frame if keyboard focus is, or was last reported, in a
  password field, or if the frame's `media.frame.meta` never arrived. A stopped or timed-out run waits for nothing
  and keeps no frame that was not yet cleared.
- Only clients that report password fields get pictures: new session capability `secure_rects` (spec, additive). The
  macOS client declares it when it captures and Accessibility is on. Windows, Linux, `skydive run` and local sessions
  get no pictures.
- Only Private (one-app) sessions keep pictures (follow-up commit). The Mac client reads only the shared app's password
  fields, so a whole-screen frame could show another window's field unreported. A whole-screen session with the
  setting on keeps nothing, and the receipt's `not_kept` says so in plain words for both pictures. Still open for the
  owner: read every visible window's password fields, or stay Private-only.
- Retention: run logs are never pruned, so there was no run-log retention to reuse. Pictures get their own limits,
  `receipt_pictures_keep_days` (30) and `receipt_pictures_keep_mb` (100), applied with the audit log's rule
  (`policy/audit.prune`, which now takes a `suffix`). The limits apply each time pictures are saved and at every brain
  start, whether pictures are on or off.
- Reading: `pictures.load`, `path_of` and `status` accept only ids this module writes. They never follow links and
  report a missing or damaged file as such. `receipt_text` shows "missing" or "damaged" and does not fail.

**Results:**

| Check | Result |
|---|---|
| `engine/tests/agent/test_receipt_pictures.py` (new) | **36 passed** (33, then 3 more with the Private-only follow-up: a whole-screen session keeps nothing and says why, in the session settings and over the socket; Private keeps both): saved, sized, owner-only and atomic; password fields on the frame, on a later frame, sent again during the wait, focus, meta never received; stopped run; retention by age and size, on save and at brain start; setting off, untrusted, validated, capability-gated; nothing reaches the planner or decider, including on a second task; `task.receipt` has no pictures; missing, damaged and path-escaping ids; a folder that cannot be made; a real session over the socket with and without a reported password field |
| Targeted mutation checks | each of 10 removed guards (wire strip, later-frame report, focus check, chmod, meta check, prune on save, meta marker, hub expire, temporary-file cleanup, capability gate) fails a test |
| Python full suite | **6,431 passed, 27 skipped, 2 xfailed, 0 failed**; after the Private-only follow-up **6,434 passed**, 27 skipped, 2 xfailed, 0 failed |
| ruff check and format, mypy gate (`tools/ci/gate.py types`), `wire_types.py --check` | clean (the generated types are unchanged: `Receipt` did not change) |
| Swift: full `macos/scripts/test.sh` (new `SecureRectsTests` case: the client declares `secure_rects` only when it captures and can read password fields), `make ci-swift-lint` | **917 passed** (311 + 362 + 244), lint clean |
| Rust: `skydive-client-core` (reads the spec), `--test-threads=1` | **245 passed**, 2 ignored; no Rust file changed, so the other crates were not run |

**Not done (backlog P-25):** the macOS app does not show the pictures yet and has no switch for the setting.

### 2026-12-23 — A frame with a broken all-displays layout is dropped, never planned on

**Done:**
- A `media.frame.meta` whose `displays` failed the check answered with the generic `bad_event` text ("SkyDive could
  not handle that request") but left the frame in the ring as the newest one, with `display` and `region` already
  copied from the refused meta. Overlapping displays and a pointer display missing from the list passed the check.
- `perception/layout.py` `checked_displays` stays the one check (the Mac app's all-displays frames already went
  through it) and now also refuses: displays that overlap by more than a one-pixel sliver (the Mac app's
  `DisplayLayout.of` rounds each display alone, so three side by side can share a pixel column: 13% of 200,000 simulated
  three-wide layouts), more than one `pointer`, a frame `display` that is not in the list or not the one marked,
  and a `region` that is not four finite numbers with a positive size. Gaps between displays and negative region
  origins stay valid, as the spec allows. It raises `LayoutError` with the reason in plain words.
- `gateway/session.py`: the meta is checked before anything is copied. A refused frame is dropped
  (`FrameRing.drop`, which also takes back its change count), the previous good frame stays newest, and the client
  gets `bad_event` with "SkyDive dropped a screen picture with a broken display layout: <reason>."
- A slow meta was a hole: the frame sat in the ring until its meta came, so with the meta 5 ms behind the frame a
  turn planned on the broken frame and the feed check counted it as alive. A client sending all-displays frames
  (its newest frame's meta had `displays`) now has each new frame held out of the ring until its meta is checked;
  only that meta or the client's next frame lets it in (another event does not). Other clients are unchanged.
- No good frame: the usual checks apply (`wire.feed_stalled`, `stale_picture`), ending in "The screen stopped
  updating for N s: check Screen Recording for SkyDive".
- macOS: the capturer named the pointer's display as the frame's `display` even when that display had gone quiet
  and dropped out of the frame, which the brain now refuses. It names it only when the frame shows it, else the
  first display (`DisplayLayout.pointerDisplay`).
- Spec: the `displays` description states the rules (no schema change).

**Results** (this Mac; worktree venv `.venv-t`):

| Check | Result |
|---|---|
| New `test_frame_layout.py` (16): fake clients over the real gateway. Nine broken shapes (outside the frame, below it, overlapping, zero width, negative height, 17 displays, pointer display not listed, two pointers, empty region) each dropped with the plain error, the previous frame kept, the next good frame taken; the scripted model never sees a dropped frame (meta at once and 20 ms late); valid frames with a negative origin, gaps, the pointer in a gap and the rounding sliver are kept; only broken frames end in the stopped-screen words (with and without `frame.request`, meta at once and late); an all-displays frame waits for its meta | passed; **12 failed before the fix**, and the three late-meta cases failed with the hold taken out |
| `test_layout.py`: 13 new refusal cases and the spec-allowed layouts | passed |
| Python: whole suite | **6428 passed**, 27 skipped, 2 xfailed; ruff check and format clean |
| Swift: whole suite | **917 passed** (311 + 362 + 244), 9 skipped (repo-brain tests: no `.venv` in this worktree); `make ci-swift-lint` clean |
| Rust: whole suite against this brain (`SKYDIVE_PYTHON`, `--test-threads=1`) | **376 passed**, 0 failed, 4 ignored; `brain_e2e.rs` 12 passed. No Rust file changed (fmt and clippy not rerun) |
| Not run | a real Mac with several displays (fake clients only). Left open: the first all-displays frame of a session (or after one display) is not held, so a broken first frame with a late meta can be seen for those milliseconds before it is dropped |

### 2026-12-23 — Run logs are pruned: `run_log_keep_days` and `run_log_keep_mb`

**Done:**
- Run logs (`runs/*.jsonl` in the data folder, or `runs_dir`) were never removed and grew without end. New settings
  `run_log_keep_days` (default 30) and `run_log_keep_mb` (default 100): run logs last written more than that many
  days ago are removed, then the oldest until the runs folder's logs fit. 0 turns a limit off; a negative value is
  refused at load. Like the audit log's limits, a working-directory `skydive.toml` may not set them (a cloned repo
  must not delete the user's run logs, nor keep them forever).
- When: at every brain start (`serve`, also with `log_sessions` off; `skydive run` once its own log is open), after
  each served task ends in a session that writes a run log (off the event loop), and when `skydive run` finishes.
- What is never removed: a log this process still writes (every open `Telemetry` registers its file until
  `close()`, also after a write failed, so an idle session's weeks-old log stays), a log written in the last day
  (another brain's, the audit log's rule), and anything that is not a plain file named like a run log
  (`s_` + 32 hex digits, or `YYYYMMDD-HHMMSS-` + 6 hex digits): links (never followed), folders, hand-made names,
  `costs.jsonl`. Only the runs folder is scanned. A file that cannot be removed is reported on stderr, never raised.
- The rule lives in `system/retention.py` (`prune_files`), with the run-log name and open-log registry in
  `system/telemetry.py` (`prune_runs`, `prune_run_logs`). `policy/audit.py` `prune` is untouched (another change
  adds a `suffix` parameter there); it can move onto `prune_files` later.
- Readers of run logs: nothing depends on old logs. Receipts are built in memory and sent with `task.receipt`;
  History replay re-sends the request; the routine runner keeps routines in the session. The two readers that list
  the folder, `skydive replay` (latest run) and the diagnostics bundle's `last-run.txt`, crashed when a log was
  pruned between the listing and its `stat` (`FileNotFoundError`): both now skip it and take the next newest.
  Replaying a pruned path says `cannot replay ...: No such file or directory`; an emptied folder says `no runs in`.
- Tests guard the user's data: an autouse fixture (`engine/tests/conftest.py`) fails any test that would prune the
  real `~/.skydive`, and removes nothing. It caught two serve tests in `test_server.py` (now given a `tmp_path`
  data folder) and four CLI tests that stub `_run_async` (the end-of-run prune now lives inside it).

**Results:**

| Check | Result |
|---|---|
| New tests: `engine/tests/system/test_run_log_retention.py` (26): names, age, size (oldest first), zero limits, a log written in the last day, the running task's log (also after a failed write), links, folders and other names untouched, a missing folder (not created), an unlink failure, defaults, user config, negative values, working-directory config, brain start, a served task (an idle session's old open log stays), a CLI run, readers (diagnostics and replay with a log pruned mid-listing, a pruned path, an emptied folder) | all passed; the wiring and both reader races failed before the fix |
| Python: whole suite (base `36c5e39` plus this change) | **6424 passed**, 27 skipped, 2 xfailed |
| ruff check, ruff format --check | clean |
| Swift, Rust | **not run**: no Swift or Rust file changed |

### 2026-12-23 — Backlog P-25: receipt pictures in the macOS app (switch, receipt sheet, export)

**Done:**
- **Settings > Privacy > Receipts:** "Keep before and after pictures with receipts", off by default, with one line
  under it: "Pictures stay on this Mac, only for one-app sessions, never with a password field on screen, and are
  deleted after 30 days." (30 is `receipt_pictures_keep_days`' default.)
- **How it reaches the brain:** a `serve` flag, `--receipt-pictures=on|off`, always passed to the brain the app
  starts, so the switch decides whatever the config file or `SKYDIVE_RECEIPT_PICTURES` says. Not the stdin settings
  line: that line exists to keep never-touch app names out of `ps`, and an on/off flag is not secret; the app's other
  brain settings (ask when unsure, compaction, voice) are `serve` flags that replace the config value. A brain the app
  did not start keeps its own config. The brain log says "receipt pictures: on, …" when they are on.
- **When a change applies:** it is a session setting (`SessionSettings.receiptPictures`). Turning it on during a task
  waits for the task ("Applies after this task."); turning it off stops the task at once ("Stopped to apply your
  change."), like the other settings that share more or less. The reconnect restarts the app's brain because its
  flags changed (`BrainProcess.ensure`).
- **`task.receipt` names the pictures:** spec `Receipt.pictures` (new `ReceiptPictures`: `before`, `after`, each an
  id or null, and `not_kept` with the reason), additive; ids must match the brain's file-name pattern for their slot.
  Sent only to clients with `secure_rects` (only they can have pictures, and older Rust clients refuse unknown fields).
  Never bytes, never a path. Wire types regenerated.
- **How the app gets the bytes:** it reads the files itself from `~/.skydive/receipt-pictures`, the brain's default
  data folder (`SkyDiveDesktop/Security/ReceiptPictureFile.swift`), with the brain's rules: only an id of the brain's
  pattern in its own slot, the folder this user's and owner-only (checked with `lstat`), the file opened with
  `O_NOFOLLOW | O_NONBLOCK` and checked with `fstat` (this user's, a plain file, at most 4 MB), then decoded in full
  as a JPEG (also ending with its EOI marker). Chosen over a new session event: the app and the brain it starts share
  the folder, and the bytes stay off the socket. A brain with another `data_dir`, or on another machine, shows each
  picture as "Missing" (backlog P-25).
- **Receipt sheet:** a "Screen" section with Before and After when the receipt has pictures; a gray box saying
  "Missing", "Damaged" or "Not kept" otherwise, and the brain's reason in small text ("Not kept: a password field may
  be on screen."). No section when pictures were off. History keeps the ids in `history.json`.
- **VoiceOver:** each picture is one element, "Screen before the first action" / "Screen after the last action",
  with the value "missing", "damaged" or "not kept, <reason>"; a shown picture has the image trait.
- **Export:** unchanged by default (Copy, Save as Text, Save as JSON never carry the pictures, their ids or the
  folder). A separate "Save Receipt with Pictures…" item, shown only when the receipt names a kept picture, writes the
  JSON with the pictures that load as `data:image/jpeg;base64,…`, and says "The pictures are no longer on this Mac."
  when none does.

**Results** (this Mac; worktree venv `.venv-t`, linked as the worktree's `.venv` so the repo-brain Swift tests run):

| Check | Result |
|---|---|
| Python: new and changed tests | `test_receipt_pictures.py` **47 passed** (task.receipt carries the ids and each reason and fits the spec, three shapes; none without `secure_rects`; the spec refuses paths, swapped slots, a missing slot, unknown reasons and bytes; brain ids fit the spec pattern; over the socket the client gets exactly the files kept and never the folder, a path or the bytes, and the same as the run log). `test_serve_brain_settings.py` **25 passed** (on, off, wins over the config file and the environment, default off, only on or off, the log note) |
| Python: whole suite | **6510 passed**, 27 skipped, 2 xfailed, 0 failed |
| ruff check, ruff format --check, `wire_types.py --check` | clean |
| Swift: new tests | `ReceiptPictureFileTests` (9): reads back, missing, damaged (not JPEG, cut short, empty, PNG), only brain ids in their slot, links never followed (file or folder), a folder others can reach, a folder in place of a file, a pipe never blocks, oversized. `ReceiptPicturesModelTests` (10): ids kept in History, both shown, missing and damaged, not kept with and without a reason, no section without pictures, a path in History never read, export leaves them out by default, Save with Pictures embeds only what loads, the choice offered only with a kept picture. `theReceiptNamesItsPictures` (VoiceOver labels and values, none without pictures). Settings: persists across a relaunch, `--receipt-pictures=off/on` in the brain arguments, the sentence; turning on waits for the task, turning off stops it and says so, undoing a waiting change keeps the task. `receiptPicturesReachTheBrainAndRestartIt` (a real brain: the flag in its arguments, the log note, a change restarts it) |
| Targeted mutation checks | each fails a test: no tighter rule for turning off, no `O_NOFOLLOW`, no folder permission check, ids not tied to their slot, no `secure_rects` gate on the wire |
| Swift: whole suite | **939 passed** (322 + 362 + 255), 3 skipped (opt-in Keychain and real-provider tests); `make ci-swift-lint` clean |
| Rust: whole suite against this brain (`SKYDIVE_PYTHON`, `--test-threads=1`); `cargo fmt --check`; clippy `-D warnings` | **399 passed**, 0 failed, 4 ignored; clean |
| Screenshots | the receipt sheet with a kept and a not-kept picture, light and dark, and Settings > Privacy, rendered to a scratch folder with `SKYDIVE_SNAPSHOT_DIR` (`receipt-pictures` added to the snapshot set) and checked by eye |

**Not done or not measured:**
- No real Private task on this Mac's desktop (rules for this run: no Drive mode or input to real apps); the brain side
  was run over a real socket with a fake client, the app side with files written by the tests.
- Still open in P-25: whole-screen pictures (owner's decision), a non-default `data_dir` or a remote brain, Windows
  and Linux.

### 2026-12-23 — Review follow-ups: queue, Private Drive, cards, one password question

An independent review of the day's merges (`fdda36b..a31863a`) fixed four seams the same day (a before picture
kept when its line was refused at a password field; a held key named in a shortcut's reason; a right-hand
modifier dropping the password-field focus; a paste under a held Cmd asked about as one character). Its unproven
suspicions were then checked one by one:

- **P-30:** a guard trip no longer deletes the saved queue (only a user's Stop does); a second `queue_restore`
  session that opens while the first still owns the file waits its turn and takes the file, paused, once the first
  lets go; Start on a paused request while a task runs unpauses it and runs it next (it pauses again if the
  running task fails).
- **P-08/P-32:** in a Private session whose client cannot list windows (in practice Wayland) and with a
  never-touch list set, Drive input is refused while the client does not report the target app in front: it
  would go to whichever app is. Releases, moves, `open` and tools still run.
- **S-18:** a card whose grouping makes part of it read as a date (`4111 2012 12 12 1117`) is read whole as a
  card; dates beside other numbers still do not ask (benchmark unchanged: 0 of 83 benign asks with a model, 0 of
  37 risky missed).
- **S-16:** for a password field the brain already knows, an ask for another reason (unsure which element, no risk
  score) now names the password field first in the same question, so one yes sends the line with `secure_ok`. A
  field only the client finds still asks twice: the brain cannot know of it before the first question.

**Results:** full Python suite 6549 passed, 27 skipped, 2 xfailed; ruff clean. Not run on real Windows, X11 or
Wayland desktops.

### 2026-12-23 — Backlog B-R5: an overlay for the Windows and Linux clients

**Done:**
- **What is drawn:** `point X Y` (a ring and dot on the point), `point #N` (the element outlined 4 points out, and the
  pointer mark on its centre), `circle`, `arrow` and `highlight` (an outline over a light fill), and `clear`. The
  parser now returns these as `Line::Show(Mark)` with their frame pixels (`point "text"`, the pointer lane, still shows
  nothing). Timings are the macOS client's: fade in 0.15 s, stay 6 s, fade out 0.8 s, at most 24 on screen.
- **Where:** each mark goes through the frame it was read from (`frame_seq`), the mapping a click on that pixel uses:
  one display, the Private-mode crop, or every display in one frame (each pixel through the display under it). A
  frame that is gone, a moved target or a changed display arrangement is `no_frame_mapping` or `stale_target`, a point
  outside the frame `bad_command`, as for pointer lines. Strokes scale with each display's DPI.
- **Core (`native/core/src/overlay.rs`, pure):** placement, the board, per-display surfaces, a premultiplied BGRA
  canvas (the format of a Windows layered window and of a 32-bit X11 window), and the overlay thread (`Driver`, `run`,
  `ThreadOverlay`), which redraws as drawings fade, presents only what changed, and hides every window when the
  session ends. The OS side only creates windows and puts the canvas on them (`Screen`).
- **Never in a frame:** a new backend seam `Overlay` (`kept_out_of_capture(private)`, `show`, `clear`). The session
  draws only when the overlay is kept out of that session's capture, and answers via `noop` otherwise, so the brain's
  B-R5 path (tell the planner, answer in words) still applies there. Esc twice clears it. An overlay that fails turns
  into `noop` for the rest of the session.
- **Windows (`native/windows/src/overlay.rs`, `win/overlay.rs`):** a window per monitor with WS_EX_LAYERED,
  WS_EX_TRANSPARENT, WS_EX_TOPMOST, WS_EX_NOACTIVATE and WS_EX_TOOLWINDOW; its procedure answers HTTRANSPARENT and
  MA_NOACTIVATE; drawn with UpdateLayeredWindow; `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` read back with
  GetWindowDisplayAffinity. Only when every window reads back exactly that value does a full-screen session draw; a
  window that does not is set back to WDA_NONE (WDA_MONITOR, which older Windows may apply, would black out frames)
  and then only Private mode draws (its capture reads only the target's windows). The window lists already count a
  layered transparent window as click-through and see-through for never-touch apps.
- **Linux (`native/linux/src/overlay.rs`, `x11_overlay.rs`):** on X11 with a compositing manager
  (`_NET_WM_CM_S<n>` owned), a 32-bit TrueColor visual and XFixes: an override-redirect window per RandR monitor with
  an empty input shape, drawn with PutImage in the server's byte order and in requests under its size limit. The
  full-screen capture reads the root window, which shows every mapped window, and hiding the overlay for each grab
  cannot be synchronised with the compositor, so only Private mode (the target's own window pixmaps) draws. Wayland
  and X11 without a compositor have no overlay. If the compositor goes away, the windows are destroyed before the next
  drawing.
- **Never-touch fix found on the way:** the X11 window stack did not know input shapes, so a click-through overlay
  (ours, or any other app's) counted as a window taking clicks over its whole rectangle; now a window whose input
  shape is empty is `click_through` (`Stacked.input_empty`, read with the SHAPE extension).
- **Capabilities:** neither client declares `draw` (the brain would then send the full drawing set, which these
  clients do not implement, and every such line would fail) nor `draw.visible` (it promises the drawings are in the
  frames; here they are kept out). The brief asked to declare them where they work; read against the spec's
  `x-draw`, they work nowhere yet, so the overlay is signalled by `observed.via: overlay` alone.

**Results** (this Mac; worktree venv `.venv-t`, `SKYDIVE_PYTHON` set to it):

| Check | Result |
|---|---|
| New core tests (`overlay::tests`, 14; and what `lines::parse` returns for each show line) | placement (a point lands where a click on that pixel goes; sizes scale with the frame; rectangles cover whole pixels and clip to the frame; outside the frame refused; across two displays each mark goes through the display under it, radius by that display's scale; `point #N` outlines the element), fades and life, `clear` and the 24 limit, surfaces per display in their own pixels with strokes for their DPI (100% and 150%, a 2x backing store), the canvas (premultiplied, clears what it drew, every shape where it is), the driver (only the surface drawn on, whole at first then only the change, nothing re-presented while holding, hidden when done or cleared), the thread (hides everything when the session goes; a screen that cannot start is no overlay) |
| New session tests (`core/tests/overlay_session.rs`, 10) | `draw` and `draw.visible` never declared, with or without an overlay, full screen or Private; without an overlay every show line is `noop`; with one kept out of the capture they are drawn in global points in Guide, dry-run and Background and post nothing; frame checks as for pointer lines; an overlay the full-screen capture would show is used only in Private mode; `point #N` and a moved target; all displays; Esc twice clears; an overlay that went away is `noop` from then on; a fake screen whose grabs would show the overlay never does |
| New real-brain test | `guide_ink_lines_from_the_real_brain_are_drawn_on_an_overlay`: all four ink lines reach the client and are drawn, none refused as not shown |
| New Windows and Linux tests | Windows (4): styles and window procedure answers; the window lists see the overlay as click-through and see-through; only a confirmed exclusion keeps full screen clear, anything else goes back to WDA_NONE; one surface per monitor with its scaling. Linux (5): an overlay only on X11 with a compositor, ARGB and XFixes; the root capture never keeps it out; surfaces per monitor; byte order and request size; a window with an empty input shape lets clicks through to a never-touch app or another app under it |
| Mutation checks | each fails a test: drawing in full screen with an overlay the capture shows (2 tests), Esc twice not clearing, `click_through` not read from the input shape |
| Rust: whole suite (`--test-threads=1`) | **433 passed**, 0 failed, 4 ignored |
| `make check-windows`, `make check-linux`; clippy `-D warnings` for the host, Windows and Linux targets; `cargo fmt --check` | clean |
| Python: whole suite (one brain comment changed, `gateway/wire.py`); ruff check, ruff format --check | **6521 passed**, 27 skipped, 2 xfailed; clean |

**Not done or not measured:**
- The Win32 and X11 overlay code has never run on a real Windows or X11 desktop: type-checked from macOS only. Not
  verified there: that WDA_EXCLUDEFROMCAPTURE keeps the windows out of the Windows.Graphics.Capture monitor frames;
  that WindowFromPoint (Private-mode input checks) skips a layered transparent window (if it does not, a click under
  a showing overlay is refused as off the target, failing closed); the X11 input shape and stacking under real
  compositors.
- X11 full screen draws nothing (see above); a point's label text is not drawn; the brain's own `ink.draw` events
  (inspect's rectangle) are not drawn; the full drawing set and `draw` are not implemented.
- `docs/architecture/file-inventory.md` not refreshed (it reads committed files; run `tools/docs/inventory.py` after
  this commit).

### 2026-12-23 — S-16: Linux Background fails a typed line before the password question

**Done:**
- Defect (low): the Linux client posts no keys in Background (`ElementsOnly`), but the session ran the
  password-field check before posting. A `type` (or a typing press, or a paste) into a focused password field got
  `secure_field`, the real brain asked the user "into a password field", and after a yes the resent line failed
  with the Background refusal anyway: a question whose yes could not work.
- Fix: a new `Input::never_posts(mode)` (default `None`) says when a backend posts nothing at all in a mode, with
  the refusal its `post` would return. `Client::run` fails the line with it after the dry-run return and right
  before `check_secure`, so the order stays: stale mapping, plan, never-touch, dry run, (this refusal), the
  password check, post. `ElementsOnly` returns its refusal for every mode (`BACKGROUND_REFUSAL` in Background);
  `XTestInput` and `RemoteInput` return the same outside Drive. Windows (`WinInput`) keeps the default: its
  Background posts keys to the target and keeps the check. No hole: the session never posts after a `Some`, so a
  wrong answer fails lines and never types unchecked.

**Results** (this Mac; worktree venv `.venv-t`, `SKYDIVE_PYTHON` set to it):

| Check | Result |
|---|---|
| New tests, failing before the fix | core `session_fake.rs` `background_that_cannot_post_keys_fails_before_the_password_check` (text, a key, a paste and a `secure_ok` resend all get the Background refusal; the focus is never read; nothing posted; a pointer line from an unknown frame still fails on its mapping first); Linux `input::tests::background_typing_fails_before_the_password_field_check` (the session with the real `ElementsOnly`); real-brain `brain_e2e.rs` `a_linux_background_client_fails_typing_before_the_password_question` (before: `secure_field`, then the refusal after the yes; now: the refusal only, no `confirm`, nothing typed) |
| New tests, passing before and after | `background_that_posts_keys_still_refuses_a_password_field` (Windows-like Background still gets `secure_field` on the target's focus); `dry_run_still_plans_when_the_input_cannot_post_keys_in_background`; the existing Windows real-brain ask/yes/no tests unchanged |
| Rust: whole suite (`--test-threads=1`) | **438 passed**, 0 failed, 4 ignored |
| `make check-windows`, `make check-linux`; clippy `-D warnings` for the host, Windows and Linux targets; `cargo fmt --check` | clean |

**Not done or not measured:**
- Nothing ran on real Windows or Linux; the Linux behaviour is tested with the real `ElementsOnly` and fakes.
- `docs/architecture/file-inventory.md` not refreshed (run `tools/docs/inventory.py` after this commit).

### 2026-12-23 — Backlog P-14: the focused window's title in the pre-send recipient check

The recipient check saw only element rows, so a chat app that shows the contact only as plain text in its header got
"unsure". `client.state` now carries the focused window's title, and the check reads it as one more source.

- **Protocol (`spec/skydive-protocol.v1.json`, `spec/README.md`):** optional, additive `client.state.window_title`
  (string, 1 to 200 characters). The generated wire types cover brain-to-client events only, so
  `tools/protocol/wire_types.py` regenerated nothing (`--check` clean).
- **Cleaning, the same in all three clients and the brain:** control characters and line or paragraph separators
  become spaces, bidirectional controls go, runs of white space become one space, at most 200 characters (Unicode
  scalars), cut before a space rather than ending on one.
- **macOS (`SkyDiveCore/Protocol/WindowTitle.swift`, `ClientSession.publishState`, `AXSearch.windowTitle`):** the
  focused window's AXTitle is read off the main thread with the focus, from the app AX may read (the target in
  Private mode, else the frontmost app; never a never-touch app). `WindowTitleReporter` sends it only when the read
  is of the app that may be read now (a read that finished after an app switch is dropped), never for a listed app,
  in Private mode only the target's, and holds a title that keeps changing within one app to one change a second;
  another app's title, or none, goes at once. `client.state` still goes only on change.
- **Windows and Linux (`native/core/src/privacy.rs` `title_for_wire`, `session.rs`):** `FrontApp` carries every
  name the app answers to and the window title. Windows reads GetWindowTextW of the foreground window (no message is
  sent to another process, so a hung app cannot stall it); X11 reads the active window's `_NET_WM_NAME`. The title is
  sent only when `frontmost_for_wire` would name the app (Private mode: only the target instance) and neither the
  name nor any other name it answers to (Windows image path, Linux process names and WM_CLASS) is on the never-touch
  list. A title change is a `client.state` change; the app in front is read at most once per `state_interval`.
- **Brain (`policy/recipient.py`, `gateway/session.py`, `gateway/wire.py`, `agent/observer.py`):** each report
  replaces the title (a report without one leaves none, so an earlier app's title never stays); anything but text is
  dropped without an error; a title whose app (the target, else the reported front app) is on the never-touch list is
  dropped, so it reaches neither the planner nor the check. The check: a row naming someone else stays a mismatch
  whatever the title says; a row that matches beside a title "Chat with X" naming someone else is unsure; with no
  row, a title naming the recipient as a whole word is a match, "Chat with X" naming someone else is a mismatch (as
  the same header row), any other title leaves it unsure.
- **How the title reaches the model and the logs:** like other client state, in the planner's "Client state
  (untrusted)" hint (JSON, 1 KB for the whole state), which the system prompt already treats as untrusted screen
  text. In the check's evidence (confirmation, receipt, audit log, run log) it is quoted and capped at 80 characters
  and marked untrusted app text, exactly as To-field text is; nothing else logs it.

**Results** (this Mac; worktree venv `.venv-t`, `SKYDIVE_PYTHON` set to it):

| Check | Result |
|---|---|
| New Python tests (`engine/tests/policy/test_recipient_window_title.py`, 39) | a title-only contact matches (5 title shapes); no title, or one that names no one, stays unsure; "Chat with Bob" alone is a mismatch; a title never turns a mismatching To field into a match; a title conflicting with a matching To field is unsure; malformed titles (number, list, dict, bytes, empty, controls only, bidi only) are ignored; evidence is cleaned and capped; the brain's run asks with a title match and still denies a wrong To field; session ingress cleans, caps, drops malformed titles without an error, forgets an older title, never keeps a never-touch app's title (macOS, Windows and Linux naming) nor shows it to the planner; the title reaches the planner as untrusted client state |
| New Swift tests (`WindowTitleTests`, 7; `clientPayloadsEncodeOnlySpecKeys` extended) | sent and sent on change; throttled within one app, never across apps; capped and cleaned; never for a never-touch app (by name or bundle id); in Private mode never another app's, nor any while the target is missing; a stale read of another app is not sent |
| New Rust tests (8: `session_fake.rs` 4, `privacy::tests` 2, Windows 1, Linux 1; spec and schema tests send a title) | sent on change, cleaned and capped, key left out when empty; one read and send per interval; never for a never-touch app by its name, image path or another name; in Private mode never another app's or a reused pid's; `window_text` and `_NET_WM_NAME` decoding |
| Mutation checks | each fails a test: keeping an older title across reports, not dropping a never-touch app's title in the brain, a title overriding a mismatching row, the Rust rule not checking other names or Private mode |
| Python: whole suite; ruff check, ruff format --check; mypy gate | **6588 passed**, 27 skipped, 2 xfailed; clean; `types: ok` |
| Swift: whole suite (`macos/scripts/test.sh`); `make ci-swift-lint` | **952 passed** (322 + 369 + 261); clean |
| Rust: whole suite (`--test-threads=1`) | **441 passed**, 0 failed, 4 ignored |
| `make check-windows`, `make check-linux`; clippy `-D warnings` for the host, Windows and Linux targets; `cargo fmt --check` | clean |

**Not done or not measured:**
- No title read has run against real apps: the macOS AXTitle read was not exercised on the live desktop (testers may
  not drive the user's apps), and the GetWindowTextW and `_NET_WM_NAME` reads were type-checked from macOS only.
- In Private mode the Windows and Linux clients send the target's title only while it is in front; macOS reads the
  target's focused window whenever AX can. Wayland sends no title.
- Any title that names the recipient's first name counts, chat window or not (backlog P-14).

### 2026-12-23 — Review follow-ups: P-30 hand-over, run logs beside pruned folders, stale `frontmost_app`

Three defects from a review, each proven by a failing test first and fixed in its own commit.

- **P-30, a hand-over lost saved requests:** a session that waited for the saved queue (an app reconnecting
  before its old session's close is handled) restored only what fitted beside its own waiting requests
  (`store.load()[:MAX_QUEUED - len(queue)]`) and then saved its queue over the file. The rule now
  (`gateway/session.py` `_take_saved_queue`, `storage/queue.py`): a waiting session takes the saved queue only when
  every saved request fits beside its own (at most `MAX_QUEUED`); until then it stays in line and the file is left
  as it was (only the owner writes it). It asks again whenever its own queue shrinks and whenever the owner lets go;
  the store offers the free queue to the sessions in line, in order, until one takes it, so a session first in line
  without room keeps its place but does not block a later one with room. A session that disconnects leaves the
  line. What comes back is still paused behind the session's own requests.
- **Run logs pruned by another folder's rule:** with `runs_dir` set to `data_dir/audit`, the audit retention
  removed any old `*.jsonl` there, an open run log included (the receipt pictures folder had the same shape).
  `system/config.py` now refuses a `runs_dir` that is, or sits inside, `data_dir/audit` or
  `data_dir/receipt-pictures` (resolved: `..`, links, `~`; without case on macOS and Windows), worded like the
  other `runs_dir` refusals. Defence in depth: `policy/audit.prune` now goes through `system/retention.prune_files`
  and removes only names shaped like an audit log (`AUDIT_LOG_NAME`: date-time-pid-6 hex `.jsonl`), and receipt
  pictures prune only their picture ids; run logs already matched only `RUN_LOG_NAME`. The three patterns cannot
  match one another. Not refused: a `runs_dir` that contains those folders (`data_dir` itself, or `.`, which an
  existing test keeps valid): no pruner looks below its own folder.
- **Stale `frontmost_app`:** the brain merged each `client.state` into the previous one, and the macOS client's
  Codable left a nil `frontmost_app` out, so after the user switched away from the target in Private mode the brain
  could keep the target's name: the Private Drive Insert check and `WireGate.app()` / `never_touch_rule` then saw it
  in front. The spec already treated the report as a whole snapshot (`held` and `pointer` required, `window_title`
  and `ax_focus` absent mean none), so: the brain replaces its state with each report (a field left out is unknown
  or none; `drive_consent`, a setting, keeps its own handling); the spec and `spec/README.md` say so, and that
  clients send `frontmost_app` on every report, null included; the macOS `ClientState` encodes `frontmost_app`
  explicitly as null (other optional fields stay out). The Rust clients already serialized it as null; a test now
  checks the key is present. The same merge kept `screen_locked: true` after an unlock (the macOS client sends it
  only while locked), refusing scheduled runs for the rest of the session: fixed by the same change.

**Results** (this Mac; worktree venv `.venv-t`, `SKYDIVE_PYTHON` set to it; every new test failed before its fix):

| Check | Result |
|---|---|
| P-30 tests (`engine/tests/gateway/test_queue_persistence.py`, strict xfail now a test of the rule + 5 new) | no hand-over while the saved requests would not fit, file byte for byte unchanged; taken once a request starts or one is dismissed, saved ones paused and the session's own still run in turn; a later session in line with room takes it, never both; a waiting session that disconnects leaves the line; reorder, dismiss, a new request and Stop by a non-owner never write the file |
| Retention tests (`test_storage_paths.py` 25 new, `test_audit_retention.py` 2 new and names updated, `test_receipt_pictures.py` 1 new) | `runs_dir` in or under `data_dir/audit` or `data_dir/receipt-pictures` refused from the config file, the environment and the command line, also via `..`, a link and `~`; nearby folders still accepted; the audit prune leaves run logs and every other non-audit name; an audit log's own name matches its pattern; the picture prune leaves non-picture names |
| `client.state` tests (`engine/tests/gateway/test_client_state_snapshot.py`, 8; Swift `clientStateSendsAMissingFrontmostAppAsNull`; Rust `client_state_never_names_another_app` checks the key) | a report without `frontmost_app` (or with null) forgets the earlier name; `never_touch_rule` refuses Private Drive input once the target left the front; a Private Drive Insert is refused over the wire; a missing `screen_locked` means unlocked; every optional field left out is gone; consent survives a report without `drive_consent`; macOS encodes the explicit null and round-trips |
| Python: whole suite; ruff check, ruff format --check; mypy gate (`make ci-types`) | **6632 passed**, 27 skipped, 2 xfailed (S-18); clean; `types: ok` |
| Swift: whole suite (`macos/scripts/test.sh`); `make ci-swift-lint` | **953 passed** (322 + 370 + 261); clean |
| Rust: whole suite (`--test-threads=1`); clippy `-D warnings` (host); `cargo fmt --check` | **446 passed**, 0 failed, 4 ignored; clean; clean |

**Not done or not measured:**
- The macOS change was not exercised against the live desktop or a running app (testers may not drive the user's
  apps); the Windows clippy target and `make check-windows` / `check-linux` were not rerun (no Rust source changed,
  only a test).
- Older macOS builds still leave a nil `frontmost_app` out; the brain now reads that as unknown, which is safe.

### 2026-12-23 — Web pages in Chromium and Electron apps reach the element table

From the owner's history: in Background mode on amazon.com in Google Chrome, the model clicked raw pixels on the
search bar (`click 600 226`). Each click failed as `stale_target`, because the page kept changing, and the model
repeated the same pixels until it ran out of turns. The element table had no "Search Amazon" row, so there was no
`#N` to use. The cause: Chromium and Electron build the accessibility tree of web content only when an assistive
app asks for it, and SkyDive never asked.

- **Asking for the tree** (`SkyDiveDesktop/Input/WebAccessibility.swift`): the first time SkyDive reads an app's
  elements (the table for the target, in Private mode for the bound process; `ax.query` for the frontmost app on
  the whole screen) or Background acts on an app, it sets `AXManualAccessibility = true` on the app element. It
  does this once per process instance (pid plus start time), never for a never-touch app or SkyDive itself, and
  only with Accessibility on (a refusal while it is off is not remembered). `AXEnhancedUserInterface` is a
  fallback only for an app that embeds Chromium (its frameworks ship `chrome_100_percent.pak`) and refuses
  the manual attribute. Its side effects (animated window moves, misplaced windows) are not worth it in other
  apps, which build their tree anyway. An app too busy to answer is asked again after 2 s, at most 3 times. After
  an attribute was set, the table read (and the `ax.query` read) is scheduled 0.5 s later on the AX queue. It is
  never slept on and never runs on the main thread. The executor asks but does not wait: it must not hold the
  input queue.
- **What the walk lists** (`AXSearch.walk`, generic over `AXReadable` so tests run on fake nodes): a subtree whose
  frame is off the display, or outside the scroll view or page viewport (`AXScrollArea`, `AXWebArea`) around it,
  is skipped whole. Before, thousands of below-the-fold rows could use up the 4000-node walk before it reached
  the visible ones, and rows scrolled up behind the toolbar were listed. A partly visible element's rect is its
  visible part. An element without a title or description borrows its label element's text (`AXTitleUIElement`,
  where Chromium puts a `<label for>`), or, for a button or link, the static text inside it (16 nodes at most,
  never under a password field). The focused element is listed even when the walk ended before it, with the same
  checks (never a password field or anything inside one; its ancestor name and dialog text from its parents).
  It is never the row the 150 cap cuts.
- **Planner** (`agent/prompts.py`, `agent/dispatcher.py`): the element section now says to use `#N` rather than
  coordinates whenever the list has the element, and never to repeat a coordinate click that failed with
  `stale_target`. A pixel line that fails with `stale_target` now reads, in the next turn's feedback, "the
  screen changed under that point: do not repeat these coordinates", plus "use the element's #N if the list has
  it" when a table is shown.

**Results** (this Mac; worktree venv `.venv-t`; base `77e6e0b`):

| Check | Result |
|---|---|
| `WebAccessibilityTests` (10, fake nodes and a recording setter) | one set per process however often it is read; the remaining settle shrinks, then 0; a reused pid is asked again; never-touch apps (by name or bundle id) and SkyDive itself never asked; the fallback only for Chromium that refuses the manual attribute; a native app is asked the manual attribute once and not waited for; busy app asked 3 times; Accessibility off is not remembered; framework detection on temporary bundles; a Chrome-shaped tree lists the search field by its placeholder, a combo box by its `<label>`, a link by its text; a 500-row subtree below the fold and rows behind the toolbar neither listed nor walked (walk bounded to 40 nodes still reaches the visible button); a half-hidden button reported by its visible part; the focused field listed past the cap and the node bound, once; a focused password field, or text inside one, never listed |
| `ElementTableTests.theFocusedElementSurvivesTheCap` | the focused row takes the last kept place |
| Mutation check (pruning and borrowed names turned off) | 2 walk tests fail with 4 issues |
| Python (`test_elements.py`, 2 new) | a stale pixel click gets the "do not repeat" feedback with the `#N` hint (fails without the change); the prompt carries the stronger nudge only with a table |
| Swift: whole suite (`macos/scripts/test.sh`); `make ci-swift-lint` | **969 passed** (337 + 371 + 261); clean |
| Python: whole suite; `ruff check`, `ruff format --check` | **6634 passed**, 27 skipped, 2 xfailed; clean |

**Not done or not measured:**
- Nothing ran against real Chrome or any real app: testers may not touch the user's apps, and setting an attribute
  on one, or dumping its tree, would. This shell does have Accessibility trust, but no AX dump was run, for that
  reason. Still unproven: that Chrome builds its tree within 0.5 s on a large page, that Amazon's search box shows up
  as `AXTextField` or `AXComboBox` with "Search Amazon" as its placeholder or description, that Chromium's root
  `AXWebArea` frame is the viewport (the clipping assumes so), and what `AXUIElementSetAttributeValue` returns for
  `AXManualAccessibility` in Electron. Some reports say Electron returns `attributeUnsupported` even though the
  attribute takes effect; then the Chromium fallback also sets `AXEnhancedUserInterface`.
- Chromium detection was checked against installed bundles by file name only: Chrome, Cursor and Spotify yes;
  Safari, TextEdit and Mail no.
- The walk now reads every visited node's frame (two more AX calls per container) to decide what to skip; read times
  on large pages were not measured.
- A table is read only when the session has a target app. On the whole screen there is no table, only `ax.query`, so
  a Background run on the whole screen still plans in pixels (its hit test does benefit from the awake tree).
  Pixel `click X Y` lines are not snapped to a listed `#N` the way `point X Y` is (`observer._snap`).

### 2026-12-23 — Anthropic key only: Drive, the screen check, hand-off endings, DeciderRequired

The owner hit these in the app with only an Anthropic key (`anthropic:claude-haiku-5-5`).

**Done:**
- **The planner's model is the checker when the default has no key (D-012 consequence).** The default safety
  checker (`openai:gpt-6-luna`) had no key, so the brain used the offline checker: Drive was refused and every
  Background task ended unverified. The Mac app has no setting for the checker. Now `keys.usable_decider` uses
  `structured:<planner spec>` when three things hold: the configured checker is the built-in default, its key is
  missing, and the planner's vendor has a key and takes images (`supports_images`). Otherwise it uses `local`, as
  before.
  - A checker the user configured is never replaced. A config that names the default spec counts as the default.
  - `skydive serve` prints "safety checker: using structured:... (the planner's model): openai:gpt-6-luna has no
    key". `skydive run` prints the same line, and `skydive doctor` says which checker runs.
  - `decider_sees_screen` is true for the result. Its calls reach the cost ledger as `decider` lines under the
    planner's name (P-06).
  - D-012 records the trade-off: less independent than a separate model, strictly better than the offline checker.
- **The after-task screen check says why it has no answer.** The check is `step_done`, asked of the safety checker.
  With `local` (or a text-only model) it never has an answer, so every acting task ends unverified. The ending now
  says "no safety model that can see the screen is set up, so SkyDive could not check it". A model checker that
  fails says "the safety model gave no answer about the screen". Before, both read "the screen check gave no
  answer".
- **A handed-over open ends with the model's result.** "open chorme" ended its task "done" with "No app or folder
  by that name: asking the model", and the model ran a second task with the same title. The app's record of the
  request kept the hand-off note as its outcome. Now the model's turn runs the same task, started again by id:
  - it stays active through the hand-off;
  - the hand-off is a note on the task;
  - the task ends with the model's result.

  If the model's turn cannot start, the task ends with the reason.
- **DeciderRequired reads plainly on every path.** The instant path builds its brain inside the task, and
  `task_crashed` wrapped the error as "Unexpected error (DeciderRequired: ...)". `task_crashed` and the hand-off now
  send the message as it is, with the `decider_required` code. The message no longer asks an Anthropic user for an
  OpenAI key: "Drive needs a safety model that can see the screen. In Settings > Agent, pick a model that takes
  images and add its API key, or use Background or Dry Run."
- **Instant commands' safety checks are metered.** They ran outside any metered run, so a model checker's calls
  never reached the ledger or the daily cap. They are now charged to the instant task.
- **Brain messages name the app's tab: Settings > Agent.** Eight messages said "Settings > Models"; the Mac app's tab
  is Agent (`SettingsTabs.swift`).

**Results** (this Mac; worktree venv `.venv-t`):

| Check | Result |
|---|---|
| New Python tests (24) | `models/test_planner_decider.py` (16): fallback with only an Anthropic key; default kept when its key is set; explicit checkers kept; no planner key, keyless planners (fake, ollama, ChatGPT plan, Codex), a planner without images and a typo all fall back to `local`; serve, doctor notes. `control/test_instant_requests.py` (7): handed-over open ends with the model's `done` and `asked` result as one task, never shown finished with the note; the model's turn refused (busy, DeciderRequired) ends the task with why; Drive with `local` gives the plain message for an open and a scroll; an instant command's checks reach the ledger. `agent/test_offline_done.py` (1): a failing model checker's wording. Each failed before its fix |
| Python: whole suite; ruff check, ruff format --check; mypy gate | **6615 passed**, 27 skipped, 3 xfailed; clean; `types: ok` |
| Swift, Rust | **not run**: no Swift or Rust file changed |

**Not done or not measured:**
- No real model was called: the fallback was checked with built (never called) provider objects and scripted
  planners. The app was not run.
- Keyless planners never become the checker. With the ChatGPT plan or Local (Ollama), Drive is still refused
  unless an OpenAI key or another checker is set.
- The Mac app still has no setting for the safety model (D-012's onboarding note). Insert and MCP `act` checks
  are still unmetered: they have no task to charge.

### 2026-12-23 — A click that waited is not lost to a page that never stops moving; 15 turns to act

The owner's task "find white socks on Amazon and add to cart" (Background, Google Chrome) used all six turns on
one line. Each turn the model planned `click 600 226` on the search bar, the gate asked, the user said yes after
1.5–3 s, and the macOS client refused it as `stale_target`: `FrameHistory.isStale` drops a pixel line whose frame
is older than 1500 ms when any later frame's changed rect touches a 48 px box around the point, and Amazon's page
changes constantly. The rest of the batch was skipped and the model planned the same click again. The repeat
detector never tripped: it counts a repeat only on a still screen, and after a `stale_target` the brain waits for
a newer frame, so the screen had always moved.

- **Rebase** (`agent/rebase.py`, `perception/rebase.py`; once per line; pixel action lines only, element lines
  untouched): before a line goes out on a frame the client would refuse (older than 1.5 s, a later frame changed
  near the point by the client's own rule), and after the client refuses one with `stale_target`, the brain
  compares a 96×96 box around each point in the planned and the newest frame. JPEG noise passes; a caret, a
  changed word, a checkbox, the pointer or a dropdown does not. Never across a size, display, scale, region,
  display-layout or window change, nor when a password field appears or goes at the point. The gate judges the
  line again on the newest frame: the same action and categories keep the user's answer, anything else is decided
  again and asks again. Unchanged: the line goes out with the newest `frame_seq` (same `cmd_id`). Changed: it
  does not, and the next turn is told "the screen changed around (x,y) before the click; look again".
- **Fresh picture:** after a `stale_target` the next turn plans on a frame newer than the one the line last went
  out with, and `_turn` asks a `frame.request` client for a new picture when it is old (B-M11); now tested here.
- **Repeat detector:** the same line failing with the same client error as last turn counts however much the
  screen moved. The second failure tells the planner to reach the control another way (its `#N`, or the
  keyboard); a third copy is skipped with the rest of its turn and the run ends stuck: "The same step kept
  failing: click 200 35 (the screen changed first)".
- **Turn limits:** Background and Drive (and a live terminal run) get 15 turns (`ACTING_MAX_TURNS`), Dry-run and
  Guide keep 6; the user's own `max_turns` still wins, and a working-directory config still only lowers it.

**Results** (this Mac; worktree venv `.venv-t`; every new session test failed before the fix):

| Check | Result |
|---|---|
| `engine/tests/gateway/test_stale_rebase.py` (9, scripted planner and fake client over real WebSocket frames) | refused click rebased when its box is unchanged (the rest of the batch runs); not sent when it changed, with the plain feedback; a click that waited for a yes goes out on the newest frame with one question; a still screen needs no rebase and no second check; a changed gate verdict asks again (yes sends, no stops); no rebase across a size change; a fresh picture is asked for after the refusal; the same failing click stops on turn 3 |
| `engine/tests/perception/test_rebase.py` (13) | far change same, JPEG noise same; dropdown, word, checkbox, pointer and caret changed; size, display, scale, region and window changes refused; off-frame point and a broken picture refused; which lines are rebased; element lines never; the client's changed-rect rule; under 0.1 s per check on a 1280×800 frame |
| Turn tests (`test_drive_draw_and_turns.py`, updated) | 15 in Background and Drive, 6 in Dry-run and Guide, the user's value in every mode; the repeat detector still stops at turn 3, a moving screen at 15, Esc twice before 15 |
| Python: whole suite; ruff check, ruff format --check; mypy gate (`tools/ci/gate.py types`) | **6655 passed**, 27 skipped, 2 xfailed; clean; `types: ok` |
| Rust: whole suite (`--test-threads=1`, `SKYDIVE_PYTHON` = the worktree venv) | **446 passed**, 0 failed, 4 ignored (no Rust source changed; the journeys run this brain) |

**Not done or not measured:**
- Not run against the real Amazon page or the user's app (testers may not drive the user's apps). The thresholds
  come from synthetic pages; a blinking caret or the pointer inside the box counts as a change, so such a line is
  not rebased and the planner looks again.
- `max_seconds` stays 120 s and includes confirmation waits: a 15-turn web task with confirmations can hit the
  time limit first. The daily budget is checked when a task starts, so one task can now spend up to 15 planner
  turns past it.
- Importing `skydive.system.telemetry` before anything else in the package fails on an import cycle (policy →
  gate → audit → telemetry); the new perception test imports `skydive.policy` first. Not fixed here.
- No Swift change; the macOS client's own `isStale` rule is unchanged.
