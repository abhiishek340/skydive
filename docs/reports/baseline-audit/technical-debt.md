# Technical debt, bugs and architectural weaknesses

> **Baseline report.** Written on 2026-12-15 about the original code base (Freefall 0.2.0, commit `736c837`)
> before SkyDive's restructure. File paths use the original layout; [path-map.md](path-map.md) gives each file's
> current location. Status updates since then are in [../../project/progress.md](../../project/progress.md).

Against upstream `736c837`. Paths are repository-relative, with line numbers from that commit.

**Confidence:**
- **verified**: re-read after the first review.
- **high**: the code path was read end to end.
- **medium**: the mechanism was read but no concrete trigger was reproduced.

Security-specific findings live in [security-audit.md](security-audit.md) (`S-` IDs).

## 1. Correctness bugs

### Python brain (`B-P`)

| ID | Bug | Where | Failure scenario | Conf. | Priority |
|---|---|---|---|---|---|
| B-P1 | `Session.stop()` called from a Live tool task cancels itself. When a delegated job is running, the `await gather()` raises `CancelledError` before `stopping=False`, so `current` is never cleared | `src/freefall/server/session.py:1177-1199`, `live/agent.py:629-631` | User says "stop that" during a delegated Live task; every later request is refused as busy until Esc-twice | high | P0 |
| B-P2 | `response.incomplete` raises `ProviderError` | `providers/openai_responses.py:80-87` | Reasoning tokens use up the 600-token default cap; task ends as `error` instead of continuing | **verified** | P0 |
| B-P3 | CLI change gate cannot see small changes (96×60 thumbnails, mean-abs-diff 1.5) | `capture/gate.py:10,52-67` | Toggling a 16 px checkbox reads as "nothing changed", so a correct `done` is refused | high (arithmetic) | P1 |
| B-P4 | Parser ignores trailing tokens for `press/hold/release/move/double/scroll/drag` | `commands.py:496-519` | "Press Enter to search." runs `press return`; "press delete would remove it" runs `press delete` | high | P0 |
| B-P5 | Session `TaskStore`, `user_tasks`, `stopped` never pruned; `publish_tasks` re-sends all tasks every time | `server/session.py:194,210,269,695-700` | Cost grows O(N²) over a long session; Live `trace` grows unbounded and keeps speech text | high | P1 |
| B-P6 | Per-message handler omits `IndexError`/`LookupError` | `server/__init__.py:72-88` | A stray `IndexError` closes the session as "invalid session.create or missing consent" | medium | P2 |
| B-P7 | Interrupts from the brain itself (replan, rejected command) take the user-interrupt branch | `brain/loop.py:1301,1494-1503`, `server/dispatch.py:439` | Model is told "the user interrupted"; CLI live releases held keys mid-task | high | P1 |
| B-P8 | Each Live `act` line runs in a fresh brain that releases held input and sets "Listening" | `live/agent.py:548-551`, `server/dispatch.py:511-514` | Drag or held-modifier sequences cannot span lines in Live mode | high | P1 |
| B-P9 | `WireSink.release_all()` posts to a `DryRunBackend`; releasing held keys relies on the client's label handling | `server/dispatch.py:205` | Crash between run end and label leaves keys held until Esc | medium | P2 |
| B-P10 | Smaller logic issues: `done` doesn't stop stream consumption; `start()` permanently changes `self.mode` (MCP `run_task(mode=)` leaks into later user tasks); CLI early returns skip `tele.close()`; offline `step_done` is exactly 0.5 against a `p < 0.5` threshold; Gemini Computer Use can never write `done`; Live prompt uses brain OS, not client `platform` | `loop.py:1147,1593`, `session.py:853,960`, `cli.py:850-866`, `decide/local.py:239`, `gemini_computer_use.py:481-528`, `live/agent.py:33` | Various | high | P1–P2 |

### macOS app (`B-M`)

| ID | Bug | Where | Conf. | Priority |
|---|---|---|---|---|
| B-M1 | `halt()` does `work.sync` on the main thread; a slow AX call to a hung app (≈6 s per call, up to 3000-node walks) freezes UI, overlay and the input tap | `ClientSession.swift:1120`, `AX.swift:138` | high | P0 |
| B-M2 | Quit can block up to ~28 s: `BrainProcess.stop()` does `queue.sync` while a start polls | `BrainProcess.swift:146-151,186`, `main.swift:222` | high | P1 |
| B-M3 | One `URLSession` + `BrainConnection` leaked per reconnect (never invalidated) | `BrainConnection.swift:13,28-31` | **verified** | P1 |
| B-M4 | Data races: audio render thread touches `AppState.audioSeq/session/live`; `ScreenCapturer.bound/stream/display` written in `async start()` and read on capture and main queues; `executor.held` read on main | `AppState.swift:870-874,904-908`, `Capture.swift:155-176,226,289-293,335`, `ClientSession.swift:122,639` | high | P0 |
| B-M5 | Crash-release signal handler runs Swift code, CGEvent creation and locks (not async-signal-safe); `atexit` registered on every session | `ClientSession.swift:1133-1143` | medium | P1 |
| B-M6 | Stale-target check fails open for unknown or evicted `frame_seq` and maps with the latest mapping | `FreefallCore/Safety.swift:232`, `ClientSession.swift:970` | **verified** | P1 |
| B-M7 | `recipients()` reads Keychain and `config.toml` during every menu-bar refresh; `HistoryStore.save` writes JSON on main per update | `AppState.swift:468-484,1005,1023` | high | P2 |
| B-M8 | `UserInputTap` passes unretained `self`, no `deinit` safety net | `InputTap.swift:79` | medium | P2 |
| B-M9 | `takeoverPending` clears only on `Paused`/`Listening` labels; commands dropped silently until then | `ClientSession.swift:669-677,692` | medium | P2 |
| B-M10 | Updates hardcode `macos-arm64`; Intel Macs never update | `UpdateCheck.swift:129,133` | high | P2 |

### Rust clients (`B-R`)

| ID | Bug | Where | Conf. | Priority |
|---|---|---|---|---|
| B-R1 | Legacy ink lines (`circle arrow highlight clear`) and `copy` are unknown verbs, so every one fails as `bad_command`. Guide mode is effectively broken | `clients/core/src/lines.rs:323-325` vs `src/freefall/brain/loop.py:469`, `server/dispatch.py:233-248` | **verified** | P0 |
| B-R2 | Any transient capture, element-table or `ax.query` error propagates with `?` and aborts the run | `clients/core/src/session.rs:204,245,334`, `runner.rs:193,261` | high | P0 |
| B-R3 | Linux Private mode is fixed to display 1 | `clients/core/src/runner.rs:172-181`, `privacy.rs:123-130` | high | P1 |
| B-R4 | Windows hook loss is undetected when the OS silently removes a slow low-level hook; a late hook install can happen after the 5 s handshake times out | `clients/windows/src/win/monitor.rs:104-118` | medium | P1 |
| B-R5 | UIA `TreeScope_Subtree` cache fetch is unbounded; `MAX_NODES` only bounds the local walk | `clients/windows/src/win/ax.rs:48,190` | medium | P2 |
| B-R6 | `wait` only resumes on recv timeout or a new batch; keyboard-only lines require a recent frame mapping | `clients/core/src/session.rs:285-298,437-443` | medium | P2 |
| B-R7 | Windows caches monitor layout at startup (upstream #748); Background UIA actions steal focus (#747) | `clients/windows/src/win/capture.rs`, `session.rs:592-595` | reported upstream | P1 |

## 2. Architectural weaknesses

| ID | Weakness | Impact | Direction (see SYSTEM_ARCHITECTURE.md) |
|---|---|---|---|
| A-01 | `Brain` holds ~50 mutable attributes; `_turn` 220 lines, `_run` 175, `_dispatch` 157 (`brain/loop.py`, 1,653 lines). Behaviour is varied through class flags and template-method overrides | Hard to reason about safety-relevant state (held keys, planned focus) | Explicit state machine with small collaborators: `Observer`, `Planner`, `Gate`, `Actuator`, `Verifier` |
| A-02 | `Session` (`server/session.py`, 1,298 lines) mixes transport, audio, tasks, Live, MCP ops and memory; `receive` is a 145-line `match` | Changes in one concern break others | Split into transport, session state, task service, voice service, live service |
| A-03 | `cli.py` 1,643 lines; `_run_async` 224 lines | Duplicates wiring done by the server | CLI becomes a thin client of the same services |
| A-04 | Wire commands are text lines re-parsed by three parsers (Python, Swift, Rust) | Parser drift (B-R1), prose-to-key bugs (B-P4) | Protocol v2: typed action objects on the wire; text grammar only at the model boundary |
| A-05 | Risk policy is regexes and word lists spread across `safety/gate.py` (766 lines) and `decide/local.py`, patched case by case (tests `test_gate_round3/4/5`, `test_gate_bypasses`) | Endless bypass whack-a-mole | Policy engine: capabilities, app categories, task alignment, fail-closed |
| A-06 | Provider `Protocol` has no capability description (vision, tools, coordinate space, context size, cost) | No fallback, no routing, no budget | Capability registry + router |
| A-07 | macOS `AppState`: 52 `@Published` properties, `didSet` side effects trigger reconnects; computed properties hit Keychain and disk | UI jank, reconnect storms, test difficulty | Split into feature stores; side effects in explicit actions |
| A-08 | Swift targets compile in Swift 5 mode, so strict concurrency checking is off | Races in B-M4 go unflagged | Adopt Swift 6 language mode per target with actors / `@MainActor` |
| A-09 | Rust errors are `String`s with a `code: detail` convention | No typed recovery (B-R2) | `thiserror` enum with retryable/fatal classes |
| A-10 | `FrameRing` waiters poll every 15 ms under a `threading.Lock` (`capture/ring.py:52-63`) with many concurrent pollers | CPU and latency | `asyncio.Condition` / event per sequence |

## 3. Code quality and duplication

- Element hit-test written twice (`brain/loop.py:493-498` and `685-689`); gate context string built three times (`:766,816,1169`).
- Gemini payload building and thinking-retry duplicated (`providers/gemini.py:108-115` vs `gemini_computer_use.py:349-407,534-539`).
- `plan` and `run_instant` tails in `session.py` repeat timeout/failure handling.
- `openai_responses.py` is inconsistent with the other adapters: own `httpx.AsyncClient` per turn, reads the key directly from the environment, raises bare `KeyError`/`json` errors.
- Untyped modules: `server/session.py`, `server/dispatch.py`, `server/routines.py`. `FrameSource` / `CommandSink` protocols omit attributes reached via `getattr`. mypy is report-only.
- Dead state: `LineParser.in_fence` (`commands.py:634,662`).
- `Session.brain()` rebuilds provider, decider and `AppNotes` for every task, Insert and Live `act`; for `chatgpt:` that includes filesystem scans.

## 4. Performance

| ID | Issue | Where |
|---|---|---|
| P-01 | Frame decode and stale-crop JPEG comparison run on the event loop | `server/session.py:428-436`, `server/dispatch.py:54-76` |
| P-02 | New TLS connection per OpenAI turn | `providers/openai_responses.py:54` |
| P-03 | 15 ms polling waiters (A-10) | `capture/ring.py` |
| P-04 | Full element table (up to 150 rows) sent every turn; no ranking (#127) | `brain/prompt.py` |
| P-05 | Main-thread Keychain/disk work in SwiftUI renders (B-M7) | `AppState.swift` |
| P-06 | Unbounded UIA subtree fetch (B-R5) | `clients/windows/src/win/ax.rs` |
| P-07 | `done` waits for the stream to finish (B-P10) | `brain/loop.py:1147-1151` |

## 5. Test, CI and release debt

- Coverage floor 80.11% enforced on macOS only; Windows job skips 36 tests by node id (`tests/conftest.py:22-64`).
- Rust end-to-end tests pass silently when `FREEFALL_PYTHON` / `FREEFALL_WINDOWS_E2E` are unset (`clients/core/tests/brain_e2e.rs:51-54`).
- Rust `spec.rs` checks key sets, not types or constraints.
- Workspace claims `rust-version = "1.85"`; CI tests only 1.98.1.
- `make ci-conflicts` is not run by any CI job.
- Release builds start on any `v*` tag regardless of CI status; only the DMG brain uses `--require-hashes`.
- Untested anywhere: real ScreenCaptureKit threading, tap installation, signal handlers, Wayland/PipeWire runtime, drive mode on Windows/Linux, MSI install.
- `tests/test_migrate_monorepo.py` always skips (its script is not in the tree).
- Docs drift: release notes use `freefall.run`, everything else uses `walidboulanouar.github.io/freefall`; `pyproject.toml` description omits Linux; `release.yml` references `packaging/homebrew/freefall.rb` (absent); `update.py` references `scripts/export_public.py` (absent).

## 6. Protocol schema drift

- `x-default-mode` is `dry-run` but the macOS app defaults to Background.
- `x-client-errors` lists 10 codes; clients also emit `mode_unavailable`, `guide_mode`, `off_target_app`, `target_changed`, `selection_unverified`, `replacement_unverified`, `open_*`, `copy_failed`, `ax_focus_failed` and raw error text.
- `x-observed-via` lacks `ax-read`, `workspace`, `clipboard`, `ax-select-all`, `none`.
- Rust `WireCommand` silently drops `ax_only` and `image`; Swift lacks typed `platform`, `app_notes`, `seq`, `audio_rate`; `drive_consent` bypasses the typed struct.
