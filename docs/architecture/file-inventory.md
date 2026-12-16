# File and directory inventory

Generated from `git ls-files` of the working tree. The description column is each file's own leading docstring or comment, trimmed; blank means the file has none. Binary assets show no line count.

## `(root)` (9 files)

| File | Lines | Description |
|---|---:|---|
| `.env.example` | 23 |  |
| `.gitignore` | 17 |  |
| `CONTRIBUTING.md` | 48 | Contributing to SkyDive |
| `LICENSE` | 22 |  |
| `Makefile` | 262 |  |
| `NOTICE` | 19 |  |
| `README.md` | 190 | SkyDive |
| `SECURITY.md` | 31 | Security policy |
| `pyproject.toml` | 163 |  |

## `.github` (7 files)

| File | Lines | Description |
|---|---:|---|
| `.github/CODEOWNERS` | 3 |  |
| `.github/dependabot.yml` | 37 | Weekly, grouped update pull requests for the workflows' actions, the Python pins (pyproject.toml, the CI tools' lock) and the Rust lock. Every bump still passes the full merge gate (make ci) before it lands. |
| `.github/pull_request_template.md` | 13 | What and why |
| `.github/workflows/ci.yml` | 298 | The merge gate. Every pull request and every push to main runs the same checks as `make ci` (CONTRIBUTING.md), one job per part, so each job name is a short, stable required check: lint, schema, python-*, rust-*, linu... |
| `.github/workflows/codeql.yml` | 52 | CodeQL on every pull request, every push to main and weekly, for every language here that CodeQL reads: Python, Rust, Swift and the workflows themselves. Results go to code scanning. Required checks: codeql-python, co... |
| `.github/workflows/release.yml` | 241 | On a v* tag: build the downloads whose build scripts are in the tree, then a DRAFT release with them, SHA256SUMS, an SBOM and build provenance attestations. Never publishes: a maintainer reads the draft and publishes... |
| `.github/workflows/scorecard.yml` | 38 | OpenSSF Scorecard: weekly and on every push to main, results to code scanning. Never runs on pull requests. |

## `docs/architecture` (1 files)

| File | Lines | Description |
|---|---:|---|
| `docs/architecture/overview.md` | 102 | Architecture overview |

## `docs/guides` (1 files)

| File | Lines | Description |
|---|---:|---|
| `docs/guides/development.md` | 99 | Development guide |

## `docs/project` (6 files)

| File | Lines | Description |
|---|---:|---|
| `docs/project/decisions.md` | 174 | Decisions |
| `docs/project/implementation-plan.md` | 258 | Implementation plan |
| `docs/project/progress.md` | 221 | Progress |
| `docs/project/public-release-plan.md` | 101 | Public repository plan (clean history) |
| `docs/project/roadmap.md` | 98 | SkyDive master roadmap |
| `docs/project/upstream-integrations.md` | 18 | Upstream integrations |

## `docs/reports` (9 files)

| File | Lines | Description |
|---|---:|---|
| `docs/reports/baseline-audit/data/upstream_pr_verdicts.jsonl` | 662 |  |
| `docs/reports/baseline-audit/feature-inventory.md` | 131 | Feature inventory |
| `docs/reports/baseline-audit/file-inventory.md` | 758 | File and directory inventory |
| `docs/reports/baseline-audit/master-audit.md` | 160 | SkyDive master audit |
| `docs/reports/baseline-audit/path-map.md` | 542 | Path map: original layout → SkyDive layout |
| `docs/reports/baseline-audit/security-audit.md` | 212 | Security and privacy audit |
| `docs/reports/baseline-audit/system-architecture.md` | 247 | SkyDive system architecture |
| `docs/reports/baseline-audit/technical-debt.md` | 114 | Technical debt, bugs and architectural weaknesses |
| `docs/reports/baseline-audit/upstream-review.md` | 879 | Upstream review: pull requests and issues |

## `engine/skydive/` (2 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/__init__.py` | 3 | SkyDive: open-source, model-agnostic voice-and-screen computer-use agent for macOS and Windows. |
| `engine/skydive/__main__.py` | 3 |  |

## `engine/skydive/agent` (3 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/agent/__init__.py` | 15 | The planner loop: context in, streamed command lines out, dispatched live. |
| `engine/skydive/agent/prompts.py` | 369 | Planner prompt and per-turn context. |
| `engine/skydive/agent/runtime.py` | 1653 | The planner loop. |

## `engine/skydive/control` (15 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/control/__init__.py` | 0 |  |
| `engine/skydive/control/ax.py` | 107 | Accessibility (AX) helpers: read the element under a point, press it. |
| `engine/skydive/control/backend.py` | 21 | Choose the OS input backend: dry-run records events, live posts them. |
| `engine/skydive/control/drawing.py` | 654 | Draw lines: shapes, ink and the answer card on the client's overlay. |
| `engine/skydive/control/events.py` | 187 | Command -> list of OS input events. Pure, so dry-run and tests see exactly what live mode would post. |
| `engine/skydive/control/executor.py` | 146 | Executor: runs validated commands as OS input (live) or prints them (dry-run). |
| `engine/skydive/control/grammar.py` | 738 | Line-command grammar, incremental parser and validation. |
| `engine/skydive/control/interrupt.py` | 142 | Listen-only OS input monitor: real user input interrupts the agent, Esc x2 kills. |
| `engine/skydive/control/interrupt_win.py` | 183 | Windows low-level input hooks: WH_KEYBOARD_LL + WH_MOUSE_LL (ctypes). |
| `engine/skydive/control/keys.py` | 206 | Key names -> macOS virtual key codes (ANSI layout) and modifier flags. |
| `engine/skydive/control/links.py` | 53 | URL rules for open. No DNS, network calls or application lookup. |
| `engine/skydive/control/mapping.py` | 48 | Screenshot pixels <-> global display points. Pure math, unit tested. |
| `engine/skydive/control/quartz.py` | 173 | Live input injection with Quartz CGEvent. Only used with --live. |
| `engine/skydive/control/quick_commands.py` | 354 | Instant commands: a small English grammar matched before any model call. |
| `engine/skydive/control/windows.py` | 267 | Live input injection on Windows via SendInput (ctypes, no new dependencies). |

## `engine/skydive/gateway` (6 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/gateway/__init__.py` | 1 | WebSocket gateway: sessions, wire dispatch, authentication and saved-routine replay. |
| `engine/skydive/gateway/auth.py` | 148 | Session authentication between a client and the brain (S-03, DECISIONS D-008). |
| `engine/skydive/gateway/hub.py` | 225 | WebSocket sessions and an owner-only local control channel. |
| `engine/skydive/gateway/routine_runner.py` | 93 | Session-only routine lookup and gated replay. The client owns its local files. |
| `engine/skydive/gateway/session.py` | 1314 |  |
| `engine/skydive/gateway/wire.py` | 536 | Per-run bridge from the streaming planner to an acknowledging client. |

## `engine/skydive/interfaces` (4 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/interfaces/__init__.py` | 1 | Entry points: the command line, the MCP server and the Live benchmark. |
| `engine/skydive/interfaces/cli.py` | 1676 |  |
| `engine/skydive/interfaces/live_bench.py` | 701 | `skydive bench live`: Live mode vs the planner loop on FixtureApp. |
| `engine/skydive/interfaces/mcp_server.py` | 215 | SkyDive MCP tools. The app is the only live input backend. |

## `engine/skydive/live` (8 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/live/__init__.py` | 49 | Live mode: one always-on realtime session (voice + screen) that acts through SkyDive line commands. See the Live mode section of the README. |
| `engine/skydive/live/agent.py` | 659 | The always-on live session: one realtime model hears the user and watches the screen; its function calls become SkyDive line commands. |
| `engine/skydive/live/base.py` | 110 | Shared types for always-on live sessions. |
| `engine/skydive/live/fake.py` | 106 | Scripted live backend for tests and offline benches (no network). |
| `engine/skydive/live/gemini.py` | 186 | Gemini Live backend for the always-on session (default: gemini-4-live). |
| `engine/skydive/live/openai.py` | 240 | OpenAI Realtime backend for the always-on session (gpt-realtime-2.1). |
| `engine/skydive/live/qwen.py` | 76 | Qwen Omni realtime backend (Alibaba Model Studio, qwen3.8-omni-flash-realtime). |
| `engine/skydive/live/resolve.py` | 367 | Resolve a spoken target ("the search field", "the second result") to a point. |

## `engine/skydive/models` (27 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/models/__init__.py` | 1 | Model access: planner providers, fast decision backends, the model catalog and agent accounts. |
| `engine/skydive/models/accounts.py` | 209 | Agent CLIs signed in on this computer ("Signed in on this Mac"). |
| `engine/skydive/models/catalog.py` | 268 | Live model catalogs (OpenRouter, Vercel AI Gateway) filtered to models that can drive SkyDive: they take images and call tools. |
| `engine/skydive/models/deciders/__init__.py` | 50 | Decider registry. |
| `engine/skydive/models/deciders/base.py` | 140 | Decider contract: bounded, typed judgments answered by a fast backend. |
| `engine/skydive/models/deciders/fake.py` | 49 | Scripted decider for tests: answers come from a dict, calls are recorded. |
| `engine/skydive/models/deciders/jev.py` | 112 | Opt-in TypeSafe System One adapter. No network access until decide(). |
| `engine/skydive/models/deciders/local.py` | 255 | Offline heuristic decider. No network, instant, deliberately conservative. |
| `engine/skydive/models/deciders/nemotron.py` | 60 | NVIDIA Nemotron 3.5 Decision on your own vLLM or SGLang server (`nemotron[:<model>]`). |
| `engine/skydive/models/deciders/openai_decisions.py` | 62 | One Decisions request per shared observation. |
| `engine/skydive/models/deciders/structured.py` | 140 | Portable JSON fallback and shared answer validation. |
| `engine/skydive/models/providers/__init__.py` | 70 | Provider registry: "vendor:model" -> Provider instance (lazy imports). |
| `engine/skydive/models/providers/_http.py` | 139 | Small shared HTTP helpers for adapters (httpx only, no vendor SDKs). |
| `engine/skydive/models/providers/anthropic.py` | 88 | Anthropic Messages API (streaming SSE) over httpx. |
| `engine/skydive/models/providers/base.py` | 86 | Provider contract shared by every model adapter. |
| `engine/skydive/models/providers/chatgpt.py` | 891 | ChatGPT plan provider: plans through the user's own Codex CLI. |
| `engine/skydive/models/providers/deepseek.py` | 38 | DeepSeek Chat Completions (OpenAI format), streamed. |
| `engine/skydive/models/providers/fake.py` | 106 | Scripted provider for tests and offline demos: streams canned text in small chunks with optional delays, like a real model. |
| `engine/skydive/models/providers/gemini.py` | 118 | Google Gemini `streamGenerateContent` (SSE) over httpx. |
| `engine/skydive/models/providers/gemini_computer_use.py` | 558 | Google Gemini Computer Use provider (`streamGenerateContent` SSE over httpx). |
| `engine/skydive/models/providers/gemini_live.py` | 740 | Google Gemini Live API provider (bidirectional WebSocket). |
| `engine/skydive/models/providers/openai_compatible.py` | 142 | OpenAI-compatible Chat Completions streaming: Ollama, LM Studio, vLLM, any server that speaks /v1/chat/completions. OpenRouter subclasses this. |
| `engine/skydive/models/providers/openai_realtime.py` | 121 | One explicit turn per WebSocket. Audio chunks are raw mono PCM16LE at 24 kHz. |
| `engine/skydive/models/providers/openai_responses.py` | 96 | Stream text commands from the OpenAI Responses SSE endpoint. |
| `engine/skydive/models/providers/openrouter.py` | 40 | OpenRouter: one key, most models. Any model id OpenRouter lists works, e.g. openrouter:google/gemini-3.1-flash-lite or openrouter:qwen/qwen2.5-vl-72b-instruct. |
| `engine/skydive/models/providers/vercel.py` | 135 | Vercel AI Gateway: one key (AI_GATEWAY_API_KEY), models from many labs. |
| `engine/skydive/models/tested_models.json` | 8 |  |

## `engine/skydive/perception` (8 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/perception/__init__.py` | 6 | Screen capture: continuous, change-gated, downscaled, timestamped frames. |
| `engine/skydive/perception/backends.py` | 155 | Screen grab backends. Each returns a PIL image already at the target size. |
| `engine/skydive/perception/capturer.py` | 109 | Continuous change-gated capture loop on a background thread. |
| `engine/skydive/perception/change_gate.py` | 67 | Pure-Pillow image helpers: downscale, JPEG encode and change gating. |
| `engine/skydive/perception/displays.py` | 81 | Display enumeration and cursor position: Quartz on macOS, Win32 on Windows. |
| `engine/skydive/perception/displays_win.py` | 90 | Display enumeration and cursor position via Win32 (ctypes). |
| `engine/skydive/perception/elements.py` | 233 | Accessibility element tables from the client (`ax.elements`, PROTOCOL.md). |
| `engine/skydive/perception/frame_ring.py` | 84 | Thread-safe ring buffer of timestamped frames with async waiting. |

## `engine/skydive/pointer` (4 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/pointer/__init__.py` | 78 | Pointer lanes: a fast model that does the mouse work for one instruction. |
| `engine/skydive/pointer/dexter.py` | 479 | DexterPointer: a fast pointer lane backed by a dexter-server. |
| `engine/skydive/pointer/gestures.py` | 123 | Dexter step rows to SkyDive command lines (pure, no I/O). |
| `engine/skydive/pointer/wire.py` | 215 | dexter-server wire format (protocol 106): msgpack maps over one WebSocket. |

## `engine/skydive/policy` (5 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/policy/__init__.py` | 6 | Safety: allow/deny rules, decider risk scores, confirmations, kill switch. |
| `engine/skydive/policy/gate.py` | 872 | Safety gate: allow / confirm / deny every command before it runs. |
| `engine/skydive/policy/killswitch.py` | 31 | Kill switch: Esc twice within 1 s stops everything. Pure logic + flag. |
| `engine/skydive/policy/privacy.py` | 145 | Frame privacy guard for tests and benchmarks against one target app. |
| `engine/skydive/policy/redaction.py` | 151 | Scrub credentials from text before it is shown or logged. |

## `engine/skydive/storage` (4 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/storage/__init__.py` | 1 | Local state: the task store, saved routines and per-app notes. |
| `engine/skydive/storage/app_notes.py` | 264 | Per-app notes: short instructions the user wants followed in one app only. |
| `engine/skydive/storage/routines.py` | 169 | Portable steps from an acknowledged task. Never serialize a raw command or AX value. |
| `engine/skydive/storage/tasks.py` | 137 | Task store (SQLite): active / queued / done tasks, notes and history. |

## `engine/skydive/system` (9 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/system/__init__.py` | 1 | Process-wide plumbing: configuration, platforms, clocks, telemetry, shared types and updates. |
| `engine/skydive/system/clock.py` | 106 | Monotonic session clock and the six per-action clocks. |
| `engine/skydive/system/config.py` | 479 | Typed configuration from TOML + environment + CLI overrides. |
| `engine/skydive/system/platforms.py` | 27 | The client's OS, from `platform` in session.create: macos, windows, linux. |
| `engine/skydive/system/telemetry.py` | 87 | Local-only JSONL log of timings and events. Nothing ever leaves the machine. |
| `engine/skydive/system/types.py` | 71 | Shared value types used across providers, deciders, capture and the brain. |
| `engine/skydive/system/update_keys.json` | 4 |  |
| `engine/skydive/system/updates.py` | 598 | Built-in updates: find, fetch and prove a newer SkyDive release. |
| `engine/skydive/system/win32.py` | 44 | Small Win32 helpers shared by the Windows-only backends. |

## `engine/skydive/voice` (7 files)

| File | Lines | Description |
|---|---:|---|
| `engine/skydive/voice/__init__.py` | 19 | Audio: sources (WAV, mic), energy VAD, pluggable STT, voice pipeline. |
| `engine/skydive/voice/local_speech.py` | 388 | Speech-to-text on this computer: a small catalog of open models, run by ONNX Runtime on the CPU through onnx-asr. |
| `engine/skydive/voice/sources.py` | 102 | Audio sources yielding mono PCM16 chunks: WAV files (real-time paced or fast) and the live microphone (optional `voice` extra). |
| `engine/skydive/voice/stt.py` | 401 | Pluggable speech-to-text. Specs: |
| `engine/skydive/voice/utterance.py` | 142 | What a push-to-talk recording asks for, before anything is planned. |
| `engine/skydive/voice/vad.py` | 134 | Energy VAD with adaptive noise floor and hangover. Pure Python. |
| `engine/skydive/voice/voice.py` | 213 | Voice pipeline: audio chunks -> VAD -> partial + final STT -> `addressed_to_agent` decision -> utterance callbacks. |

## `engine/tests/` (1 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/conftest.py` | 127 | Shared test setup. |

## `engine/tests/agent` (17 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/agent/test_background_done_after_open.py` | 165 | Issue #86: Background mode never plans global shortcuts, and in Drive mode `done` after `open "App"` is checked against the frontmost app. (The prompt side, open "Name" for the macOS app client, is in test_background_... |
| `engine/tests/agent/test_background_recovery.py` | 338 | Background mode: a refused first step is feedback, not the end of the task. |
| `engine/tests/agent/test_brain.py` | 501 |  |
| `engine/tests/agent/test_drive_draw_and_turns.py` | 198 | Drive mode: the planner knows it can draw with the mouse, and gets 10 turns. |
| `engine/tests/agent/test_fake_script_file.py` | 31 | `fake` replays a script from SKYDIVE_FAKE_SCRIPT_FILE for offline benches. |
| `engine/tests/agent/test_frame_counts.py` | 48 | Bad frame counts should stop before capture or a planner turn. |
| `engine/tests/agent/test_frame_wait_budget.py` | 24 |  |
| `engine/tests/agent/test_inspect_context.py` | 56 | Keep the planner's zooms and accessibility hints tied to the same region. |
| `engine/tests/agent/test_let_go_where_pressed.py` | 111 | Review findings 5 and 6 on #73: the mouse button is let go where it went down, not over whatever a drag ended on. |
| `engine/tests/agent/test_mouse_hold.py` | 53 |  |
| `engine/tests/agent/test_planner_repeats.py` | 108 | Repeat detection also applies to failed completion checks and app sessions (#95). |
| `engine/tests/agent/test_point_decline.py` | 124 | A line inside a `point` instruction that the user declines, or that fails, stops the CLI run: the lines after the point never run. |
| `engine/tests/agent/test_refused_retry_asks_again.py` | 102 | Public #391 + #416: a refused action that the planner retries asks the user again. |
| `engine/tests/agent/test_settle_race.py` | 200 | _settle and the frame that beats the acknowledgement (docs/perf.md, "Two-tier safety check"). |
| `engine/tests/agent/test_task_asked.py` | 30 | #94: a run that ends by asking the user is not reported as a failure. |
| `engine/tests/agent/test_task_failure_messages.py` | 106 | A planned task that ends without `done` says why, in the overlay, in History and in brain.log (#96). |
| `engine/tests/agent/test_task_note_ack.py` | 96 | A rejected or interrupted note must not reach task history or the client. |

## `engine/tests/control` (16 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/control/test_act.py` | 316 |  |
| `engine/tests/control/test_commands.py` | 92 |  |
| `engine/tests/control/test_coordinates.py` | 252 | Per-provider coordinate conventions: Gemini points on a 0-1000 grid. |
| `engine/tests/control/test_demo_coordinates.py` | 51 | The first-run demo must fit the downscaled screenshot. |
| `engine/tests/control/test_draw.py` | 453 | Drawing on screen: the draw grammar, its limits, the capability gate, soft failures, draw.event feedback and the answer card (docs/draw.md). |
| `engine/tests/control/test_elements.py` | 408 | Accessibility-first executor: element tables, element commands, safety. |
| `engine/tests/control/test_gestures.py` | 27 | Pointer lane: the move threshold must compare against the last sent point. |
| `engine/tests/control/test_instant.py` | 468 | Instant commands: matched before any model call, run through the safety gate and the session's mode. No TCP, no model, no key, no real input. |
| `engine/tests/control/test_instant_shortcuts.py` | 151 | Local shortcuts (find bar, back, forward, reload, new tab, undo), English and Spanish: one key chord each, matched without a model, and still decided by the safety gate like any line a model writes. No TCP, model or r... |
| `engine/tests/control/test_open_links.py` | 93 | Link commands use the normal gate. No browser, mail app or provider is run. |
| `engine/tests/control/test_parser_trailing_words.py` | 77 | Words after a command's arguments are never silently dropped (B-P4 in docs/audit/TECHNICAL_DEBT.md). |
| `engine/tests/control/test_platform.py` | 144 | `platform` in session.create: the planner, the safety gate and instant commands use ctrl shortcuts for Windows and Linux clients, cmd for macOS. |
| `engine/tests/control/test_pointer.py` | 584 | Pointer lane (Dexter): wire format, gesture mapping, a fake dexter-server over a unix socket, the frame guard and the session wiring. No TCP, no model. |
| `engine/tests/control/test_windows_display.py` | 46 | Windows display/capture/doctor selection. Skipped on other platforms. |
| `engine/tests/control/test_windows_hook.py` | 68 | Windows low-level input hooks: parsing logic + hook install/stop smoke test. |
| `engine/tests/control/test_windows_input.py` | 169 | Windows SendInput backend: pure translations tested with a fake dispatcher. |

## `engine/tests/fixtures` (16 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/fixtures/voice-bench/answer.wav` |  |  |
| `engine/tests/fixtures/voice-bench/click.wav` |  |  |
| `engine/tests/fixtures/voice-bench/find.wav` |  |  |
| `engine/tests/fixtures/voice-bench/pause.wav` |  |  |
| `engine/tests/fixtures/voice-bench/scroll.wav` |  |  |
| `engine/tests/fixtures/voice-bench/search.wav` |  |  |
| `engine/tests/fixtures/voice-bench/trailing.wav` |  |  |
| `engine/tests/fixtures/voice/ar_open_type.wav` |  |  |
| `engine/tests/fixtures/voice/ar_stop.wav` |  |  |
| `engine/tests/fixtures/voice/cough.wav` |  |  |
| `engine/tests/fixtures/voice/en_fast.wav` |  |  |
| `engine/tests/fixtures/voice/en_open_type.wav` |  |  |
| `engine/tests/fixtures/voice/en_stop.wav` |  |  |
| `engine/tests/fixtures/voice/fr_open_type.wav` |  |  |
| `engine/tests/fixtures/voice/fr_stop.wav` |  |  |
| `engine/tests/fixtures/voice/silence.wav` |  |  |

## `engine/tests/gateway` (16 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/gateway/test_companion.py` | 369 | Companion polish on the brain side: memory as planner context, and Insert (an answer typed through the safety gate in the session's mode). Fake provider, dry run, no real input. |
| `engine/tests/gateway/test_disconnect_cleanup.py` | 47 |  |
| `engine/tests/gateway/test_firstrun.py` | 381 | First-run helpers: doctor fixes in plain words, serve fallbacks, the no-key demo. |
| `engine/tests/gateway/test_guide.py` | 385 | Guide mode: explain, point and draw, never act. |
| `engine/tests/gateway/test_mcp_decide_label.py` | 71 | An MCP `decide` sends the newest frames to the decider's model, so the menu bar must not read idle meanwhile (#108 review note): the session shows Thinking for the call and goes back to Listening, and a running task k... |
| `engine/tests/gateway/test_mcp_overrides.py` | 80 | A control client (MCP, brain_ctl) cannot weaken the safety decider or redirect the screen. |
| `engine/tests/gateway/test_protocol_spec.py` | 432 | The machine-readable protocol (spec/skydive-protocol.v1.json) against the Python brain and the Swift client. No sockets, no models, no OS input. |
| `engine/tests/gateway/test_routine_replay_asks_again.py` | 112 | Release-lead checks for saved-task replay (#138, public #539). |
| `engine/tests/gateway/test_routine_steps.py` | 142 | Recording and resolving routine steps does not need a screen or a model. |
| `engine/tests/gateway/test_routines.py` | 387 | A synthetic app drives real session jobs. No WebSocket, capture, input or model service. |
| `engine/tests/gateway/test_server.py` | 640 | No TCP, external services or real OS input. Exercise actual WebSocket frames. |
| `engine/tests/gateway/test_session_audio_stop.py` | 68 | A push-to-talk recognizer can take time to close after cancellation. |
| `engine/tests/gateway/test_session_auth.py` | 217 | Session authentication between a client and the brain (S-03, server/auth.py). |
| `engine/tests/gateway/test_session_auth_e2e.py` | 129 | End to end: a real `skydive serve` started the way the app starts it (S-03). |
| `engine/tests/gateway/test_session_timeout.py` | 29 |  |
| `engine/tests/gateway/test_windows_control.py` | 103 | Windows control channel: loopback TCP port + per-run token. |

## `engine/tests/interfaces` (14 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/interfaces/test_bench_client.py` | 58 | A failed bench client start must not leak the log file or the child. |
| `engine/tests/interfaces/test_bench_client_startup.py` | 63 | The benchmark owns the process and its log until the first frame arrives. |
| `engine/tests/interfaces/test_bench_speed.py` | 142 | tools/bench/bench_speed.py (make bench-speed): the end-of-speech timing trace runs offline and reports what it measured. Exported with the public tree. |
| `engine/tests/interfaces/test_cli_capture_loss.py` | 81 | Drive the standalone planner with generated frames and a recording backend. |
| `engine/tests/interfaces/test_cli_stops_on_refusal.py` | 216 | The CLI planner stops when an action fails or the user declines it. |
| `engine/tests/interfaces/test_cli_task_history.py` | 102 | One-shot CLI requests share a database, not a task's notes. |
| `engine/tests/interfaces/test_cli_task_input.py` | 33 | Validate the request before starting a CLI session, including in dry-run mode. |
| `engine/tests/interfaces/test_doctor_local_servers.py` | 48 |  |
| `engine/tests/interfaces/test_doctor_ping.py` | 86 | Exercise doctor through the real Gemini adapter without sending requests. |
| `engine/tests/interfaces/test_doctor_selected_local.py` | 119 | doctor must not say "All good" when the selected local provider cannot serve a model (#113). |
| `engine/tests/interfaces/test_python_dash_m.py` | 34 |  |
| `engine/tests/interfaces/test_replay.py` | 64 |  |
| `engine/tests/interfaces/test_replay_bom.py` | 37 |  |
| `engine/tests/interfaces/test_replay_tail.py` | 73 |  |

## `engine/tests/live` (3 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/live/test_bench_live.py` | 315 | Offline regressions for FixtureApp benchmark setup (no Mac, capture, or input). |
| `engine/tests/live/test_live.py` | 976 | Live mode: offline tests (fake backend, local session, no network). |
| `engine/tests/live/test_live_agent_refs.py` | 128 | Tests for LiveAgent target reference resolution in act() command lines. |

## `engine/tests/models` (19 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/models/test_accounts.py` | 123 | Agent CLIs signed in on this computer, with fake CLIs in a throwaway home. |
| `engine/tests/models/test_catalog_cache_rows.py` | 63 | Only well-formed saved model lists can answer a request or provide an offline fallback. |
| `engine/tests/models/test_catalog_tested_metadata.py` | 24 |  |
| `engine/tests/models/test_catalog_writes.py` | 97 | A cache write must not cost the caller a successful model lookup. |
| `engine/tests/models/test_chatgpt_provider.py` | 732 | `chatgpt:` provider: the user's own Codex CLI in app-server mode. |
| `engine/tests/models/test_decide_malformed.py` | 69 | A malformed decision answer must be a ValueError, not KeyError/TypeError. |
| `engine/tests/models/test_gemini_providers.py` | 786 | Offline unit tests for Gemini Live and Gemini Computer Use providers. |
| `engine/tests/models/test_http_client_loops.py` | 131 | The pooled httpx client must not cross event loops. |
| `engine/tests/models/test_key_vendor_aliases.py` | 69 | Every spec name maps to the vendor whose key it reads. |
| `engine/tests/models/test_local_decider.py` | 107 | The offline decider the safety gate falls back to when the remote one is slow or down. |
| `engine/tests/models/test_local_decider_word_forms.py` | 103 | Word forms in the offline decider's risk check (issue #193). |
| `engine/tests/models/test_missing_key.py` | 32 | A model that needs an API key says so up front, as the `missing_key` error. |
| `engine/tests/models/test_missing_key_hints.py` | 139 | #544: a model with no key fails every request. The app and doctor must say so plainly. |
| `engine/tests/models/test_nemotron_decider.py` | 185 | Nemotron 3.5 Decision (`--decider nemotron`), ported from public #583. |
| `engine/tests/models/test_openai_adapters.py` | 249 |  |
| `engine/tests/models/test_provider_sse.py` | 50 |  |
| `engine/tests/models/test_provider_warm.py` | 173 | Warm only the selected path: a session with the Codex planner starts its app-server when it opens, so the first request does not wait for it. One app-server, never two; nothing about the screen is sent; closing the se... |
| `engine/tests/models/test_providers.py` | 356 |  |
| `engine/tests/models/test_providers_plus.py` | 532 | Vercel AI Gateway provider, live model catalogs and Ollama thinking off. |

## `engine/tests/policy` (17 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/policy/test_deny_list_more.py` | 89 | Shell text the deny list must catch however it is spelled, and look-alikes it must leave alone. |
| `engine/tests/policy/test_gate_bypasses.py` | 294 | Bypasses of the safety gate's name floor found in review of #69, worst first, each replayed with the fake planner writing the lines a model could write and a fake decider scoring every action low (0.1), as the live de... |
| `engine/tests/policy/test_gate_fast_path.py` | 511 | Only `press #N` on, and `type #N` of one plain line into, a named, ordinary text field (text field or search field) skips the decider call. Pixel clicks and pixel typing never do. The deny and confirm rules (line brea... |
| `engine/tests/policy/test_gate_floor.py` | 150 | A target named delete/send/submit/pay asks, whatever the decider's score. |
| `engine/tests/policy/test_gate_focus_holds.py` | 309 | Second review of the name floor (on #73 at 21d6dbe), each replayed with the fake planner and, where it matters, a decider that fails so the offline check answers. No real model is called. |
| `engine/tests/policy/test_gate_preview.py` | 146 | computer.safety.started names where a line will act, so the overlay can fly there while the gate decides. Feedback only: a line the user declines still never reaches the client. |
| `engine/tests/policy/test_gate_round3.py` | 297 | Third review of the safety gate (on #73 at 360b03ab), F1 to F9, each reproduced with the fake planner and a fake decider scoring every action low. No real model is called. |
| `engine/tests/policy/test_gate_round4.py` | 123 | Fourth review of the safety gate (on #73 at 63fd16b4), each reproduced with the fake planner and a fake decider scoring every action low. No real model is called. |
| `engine/tests/policy/test_gate_round5.py` | 108 | Fifth review of the safety gate (on #73 at fc0c6633), each reproduced with the fake planner and a fake decider scoring every action low. No real model is called. |
| `engine/tests/policy/test_hold_bypass_probes.py` | 215 | A delete shortcut split across hold and press lines must still ask. |
| `engine/tests/policy/test_linux_gate.py` | 110 | A Linux client's safety gate: shell text that gains root, powers off or wipes disks is denied in command position, after wrapper words too, and prose that only mentions those words is not. |
| `engine/tests/policy/test_privacy.py` | 121 |  |
| `engine/tests/policy/test_redact.py` | 208 | Provider failures that echo a credential never show it. |
| `engine/tests/policy/test_risk_word_forms.py` | 228 | Word forms in the offline risk check and the gate's name floor. |
| `engine/tests/policy/test_safety_decider_fallback.py` | 152 | SafetyGate when the decider answers with nothing usable. |
| `engine/tests/policy/test_safety_tasks_capture.py` | 449 |  |
| `engine/tests/policy/test_windows_policy.py` | 137 | Exercise Windows command handling on every CI host without touching the desktop. |

## `engine/tests/release` (7 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/release/test_ci_gate.py` | 174 | The CI gate's own checks (tools/ci/gate.py) and the Windows skip list (engine/tests/conftest.py). |
| `engine/tests/release/test_install_script.py` | 239 | The one-line installer (install.sh served by the website). |
| `engine/tests/release/test_msi_paths.py` | 55 | Exercise the MSI staging step without a toolchain or downloads. |
| `engine/tests/release/test_msi_rustflags.py` | 61 | The MSI build's remapping flags are temporary, even when Cargo fails. |
| `engine/tests/release/test_msi_wix.py` | 51 | The MSI tool cache must respect the WiX version selected for this build. |
| `engine/tests/release/test_open_links_release_checks.py` | 101 | Release-lead checks for `open` links (#134, public #543). |
| `engine/tests/release/test_release_files.py` | 100 | tools/ci/release_files.py: only installers, the cask, the SBOM and SHA256SUMS reach a release, and release.yml checks dist/ before uploading it. |

## `engine/tests/support` (4 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/support/brain_host.py` | 42 | Run the brain's host-dependent parts as on one OS, whatever OS runs the tests. |
| `engine/tests/support/codex_stub.py` | 322 | A stand-in for the Codex CLI, for tests only. No model, no network. |
| `engine/tests/support/fake_github.py` | 226 | A fake GitHub releases feed on 127.0.0.1, for update tests only. |
| `engine/tests/support/ws_test_server.py` | 49 | Cross-platform WebSocket test transport. |

## `engine/tests/system` (7 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/system/test_app_notes.py` | 539 | Per-app notes (#143): the user's notes for one app reach the model only in that app, stay capped, can be turned off, and never weaken safety. |
| `engine/tests/system/test_config_errors.py` | 35 |  |
| `engine/tests/system/test_config_key_map_types.py` | 13 |  |
| `engine/tests/system/test_config_validation.py` | 81 | A TOML value must match the field it sets. |
| `engine/tests/system/test_data_dir.py` | 42 | ~/.skydive holds the brain's control socket, so it must stay private (0700). |
| `engine/tests/system/test_storage_paths.py` | 54 | Blank directory settings must never silently select the working directory. |
| `engine/tests/system/test_update.py` | 446 | Built-in updates against a fake GitHub on 127.0.0.1 (engine/tests/support/fake_github.py). |

## `engine/tests/voice` (20 files)

| File | Lines | Description |
|---|---:|---|
| `engine/tests/voice/test_audio_cli.py` | 424 |  |
| `engine/tests/voice/test_bench_voiced_boundaries.py` | 12 |  |
| `engine/tests/voice/test_canary_language.py` | 59 | Use the configured language for each utterance, including on a warm model. |
| `engine/tests/voice/test_local_speech.py` | 210 | On-device speech-to-text: catalog and install, offline. |
| `engine/tests/voice/test_mic_feedback.py` | 75 | A microphone stays open after an utterance, even when recognition fails. |
| `engine/tests/voice/test_push_to_talk_busy_session.py` | 60 | Issue #264: push to talk must never answer with the generic bad_event. |
| `engine/tests/voice/test_speech_model_storage.py` | 71 | Speech model commands report storage failures over the app's line protocol. |
| `engine/tests/voice/test_stale_voice.py` | 101 |  |
| `engine/tests/voice/test_vad_empty_frame.py` | 14 |  |
| `engine/tests/voice/test_vad_noise_escape.py` | 116 | Noise escape: a steady sound well below the speech level after a request (a fan or a hum near the mic) ends the utterance instead of holding it open; speech, its pauses and softer words are never cut short by it. |
| `engine/tests/voice/test_voice_decision_errors.py` | 80 | A failed decision after successful transcription is different from a negative answer. |
| `engine/tests/voice/test_voice_e2e.py` | 379 | Voice end to end through the brain session, the app's own wire. |
| `engine/tests/voice/test_voice_file_stt_errors.py` | 126 | Public issue #166: `run --voice-file` told a transcription outage apart from silence. A failed final transcription (503, no server) used to print "no utterance addressed to the agent", the same as a silent WAV. Now it... |
| `engine/tests/voice/test_voice_local.py` | 668 | Voice that stays on the Mac (whisper-local) and the spoken-language setting. |
| `engine/tests/voice/test_voice_missing_key.py` | 55 | CLI voice never listens in silence. |
| `engine/tests/voice/test_voice_partial_cancel.py` | 98 | A recognizer or decider can return a result even after being cancelled. |
| `engine/tests/voice/test_voice_session_errors.py` | 98 | Push-to-talk errors should say which part failed, even in the 40-character overlay. |
| `engine/tests/voice/test_voice_startup.py` | 113 |  |
| `engine/tests/voice/test_wav_truncation.py` | 40 |  |
| `engine/tests/voice/test_wav_write_validation.py` | 13 |  |

## `macos` (21 files)

| File | Lines | Description |
|---|---:|---|
| `macos/.gitignore` | 5 |  |
| `macos/Package.swift` | 82 | swift-tools-version: 6.0 SkyDive macOS client. Builds with Command Line Tools only (no Xcode): swift build && swift test |
| `macos/Resources/AppIcon.icns` |  |  |
| `macos/Resources/Brain.entitlements` | 12 |  |
| `macos/Resources/FixtureApp-Info.plist` | 28 |  |
| `macos/Resources/FixtureApp.entitlements` | 8 |  |
| `macos/Resources/SkyDive-Info.plist` | 46 |  |
| `macos/Resources/SkyDive.entitlements` | 15 |  |
| `macos/scripts/bench_pointer.py` | 157 | Pointer bench on FixtureApp: per-step latency and click accuracy. |
| `macos/scripts/brain_ctl.py` | 53 | Talk to a running brain's owner-only control socket (stdlib only). |
| `macos/scripts/bundle.sh` | 94 | Build SkyDive.app and FixtureApp.app into macos/build/. scripts/bundle.sh release build, ad-hoc signature SKYDIVE_CONFIG=debug scripts/bundle.sh debug build (faster, smaller disk use) SKYDIVE_SIGN_ID="Developer ID App... |
| `macos/scripts/compare_ui.py` | 52 | Build side-by-side images: design mock (left) vs real SkyDive capture (right). |
| `macos/scripts/draw-shots.sh` | 13 | Screenshots of every drawing over FixtureApp, into .scratch/draw-shots. Offscreen only: FixtureApp renders its own window content (never shown) and skydive-agent composites the drawings with ImageRenderer. No screen c... |
| `macos/scripts/e2e_background.sh` | 66 | End-to-end: real brain (fake provider) + skydive-agent in background mode + FixtureApp. Types "Jev" into FixtureApp's search field and presses Search through the brain's command path, then reads the result back over A... |
| `macos/scripts/e2e_guide.sh` | 76 | Guide mode, end to end and dry: FixtureApp asks "where do I search", the scripted fake planner answers with a spoken line, a point at the search field's pixels and an acting click. Pass when the brain snapped the poin... |
| `macos/scripts/e2e_update.sh` | 134 | Built-in updates end to end, all on this Mac (design: engine/skydive/system/updates.py): two ad-hoc signed stub apps (0.2.0 and 0.3.0) in .scratch/e2e-update, 0.3.0 in a DMG published on a fake GitHub on 127.0.0.1 wit... |
| `macos/scripts/frame_guard.py` | 37 | Refuse to continue an E2E run when the brain's newest frame shows more than the target app. Needs PYTHONPATH=src (Pillow). |
| `macos/scripts/local-identity.sh` | 69 | Print the SHA-1 of a stable, self-signed code signing identity for local builds, creating it on first use. Why: an ad-hoc signature changes with every build, and macOS ties Screen Recording, Accessibility, Input Monit... |
| `macos/scripts/make_icon.swift` | 203 |  |
| `macos/scripts/test.sh` | 22 | Run the Swift test suite. With full Xcode, plain `swift test` works. With Command Line Tools only, SwiftPM cannot locate swift-testing's Testing.framework for the test runner it synthesises, so plain `swift test` buil... |
| `macos/scripts/ui-shots.sh` | 61 | Capture SkyDive UI screenshots into ../.scratch/ui/, each cropped to a SkyDive-owned window (the demo stage or an app window), never the desktop. scripts/ui-shots.sh [overlay\|windows\|all] Uses `skydive-agent overlay... |

## `macos/Sources/FixtureApp` (1 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/FixtureApp/main.swift` | 212 | FixtureApp: a tiny, deterministic target for SkyDive's input tests. A search field, a Search button, a result label, and a Send button that asks for confirmation. Every control has an accessibility identifier so tests... |

## `macos/Sources/SkyDiveApp` (1 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveApp/main.swift` | 437 | SkyDive: menu-bar app. The Drop lives on screen; this shell is the quiet utility around it (popover, onboarding, settings, history). SkyDive.app normal launch SkyDiveApp --shot popover\|onboarding\|settings\|history [... |

## `macos/Sources/SkyDiveApp/MenuBar` (5 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveApp/MenuBar/Components.swift` | 193 |  |
| `macos/Sources/SkyDiveApp/MenuBar/HistoryView.swift` | 203 | History: tasks by day, each action with its six clocks (See, Send, Think, Act, App, Check). 780 x 520. |
| `macos/Sources/SkyDiveApp/MenuBar/PopoverView.swift` | 340 | Menu-bar popover: ask, pick a mode, watch the steps. Width 360. |
| `macos/Sources/SkyDiveApp/MenuBar/ShareView.swift` | 74 | The one plain screen shown once before any frame is sent: what SkyDive sends, and to whom, with a way to switch to Private mode. |
| `macos/Sources/SkyDiveApp/MenuBar/ViewState.swift` | 8 | SwiftUI's `State` property wrapper under a name that is not a macro. From the macOS 27 SDK on, `@State` resolves to the `State()` macro, whose plugin (SwiftUIMacros) ships with Xcode but not with the Command Line Tool... |

## `macos/Sources/SkyDiveApp/Onboarding` (6 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveApp/Onboarding/OnboardingAgentStep.swift` | 303 | Where a pasted key is: not checked yet, being checked, or the answer. |
| `macos/Sources/SkyDiveApp/Onboarding/OnboardingArt.swift` | 230 | Decorative art for the onboarding sky band. All of it is hidden from VoiceOver; every fact it shows is also in text. |
| `macos/Sources/SkyDiveApp/Onboarding/OnboardingRender.swift` | 148 | `SkyDiveApp --render-onboarding DIR`: every onboarding screen to PNG with SwiftUI's ImageRenderer, light and dark, at 2x. Needs no visible screen, no window server capture, no brain, no microphone. A throwaway Keychai... |
| `macos/Sources/SkyDiveApp/Onboarding/OnboardingStyle.swift` | 306 | Onboarding look: big type, few colours, every text pair at least WCAG AA (4.5:1) in light and dark. The colours are hex pairs so the contrast test can check the exact values drawn. |
| `macos/Sources/SkyDiveApp/Onboarding/OnboardingView.swift` | 659 | First run: three steps (Agent, Permissions, Voice), then an optional practice run. SkyDiveCore `OnboardingFlow` holds the order and the gates. 720 x 700, hidden title bar. The agent page and the voice page live in Onb... |
| `macos/Sources/SkyDiveApp/Onboarding/OnboardingVoiceStep.swift` | 191 | Step 3, Voice: the talk shortcut, then speech to text. The on-device models are the installer from Settings > Voice (`SpeechModels`): size, installed state, the recommended default, download progress and Cancel. Nothi... |

## `macos/Sources/SkyDiveApp/Settings` (5 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveApp/Settings/AppNotesModel.swift` | 61 | Settings > Privacy's per-app notes: runs the brain's `notes --json` with its own Python (the bundled one first), off the main thread, and keeps what it answered. The brain stores the notes; this only shows and edits t... |
| `macos/Sources/SkyDiveApp/Settings/ChatGPTPlanOption.swift` | 151 | "Use my ChatGPT plan" for Settings and onboarding. Off by default: it is on only while the provider is ChatGPT plan, which the user picks. |
| `macos/Sources/SkyDiveApp/Settings/SettingsView.swift` | 551 | Settings: 700 x 520, sidebar + grouped forms. |
| `macos/Sources/SkyDiveApp/Settings/ShortcutRecorder.swift` | 61 | Shows a shortcut and records a new one: press Change, then the keys. Esc cancels. A shortcut macOS already uses is refused with the reason; a soft conflict (input source switching) is kept with a warning. |
| `macos/Sources/SkyDiveApp/Settings/SpeechModel.swift` | 181 | The on-device speech models: asks the brain's `speech-model` command to check, download or remove them, one at a time, and follows its output. The states live in `SpeechInstall` (SkyDiveCore), which is tested. Used by... |

## `macos/Sources/SkyDiveApp/State` (4 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveApp/State/AppState.swift` | 1129 | One executed line and its six clocks (ms), for the popover and History. |
| `macos/Sources/SkyDiveApp/State/SelfTest.swift` | 152 | `SkyDive --self-test DIR`: proves this copy of the app works on this Mac, the way a first launch would, without touching the user's setup. It walks the onboarding to the model page, picks the Demo model the way the "U... |
| `macos/Sources/SkyDiveApp/State/Shots.swift` | 128 | `SkyDiveApp --shot NAME`: render one window with sample data so the design can be checked against the mock. No brain, no microphone, no prompts. |
| `macos/Sources/SkyDiveApp/State/UpdateController.swift` | 311 | "Check for Updates..." and the opt-in daily check (design: engine/skydive/system/updates.py). Flow: check (one GET, in the brain), then "SkyDive X is available (you have Y). Download?", download with progress in the m... |

## `macos/Sources/SkyDiveCore/Brain` (5 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveCore/Brain/AgentAccounts.swift` | 296 | "Signed in on this Mac": which agent CLIs are installed and signed in, found by running each CLI's own status command. Onboarding shows these first, so a user with a plan already set up does not paste a key. Same boun... |
| `macos/Sources/SkyDiveCore/Brain/BrainLaunch.swift` | 346 | Pure logic for starting the local brain from the app: which provider spec, which keys, which command, and what to tell the user when it fails. The process itself lives in SkyDiveDesktop/BrainProcess.swift. |
| `macos/Sources/SkyDiveCore/Brain/ChatGPTPlan.swift` | 126 | "Use my ChatGPT plan": the brain plans through the Codex CLI the user installed and signed in with (`codex login`). Pure logic here, so it is testable: where to look for `codex`, and how to read `codex login status`.... |
| `macos/Sources/SkyDiveCore/Brain/KeyCheck.swift` | 140 | Checks a pasted API key before it is saved to the Keychain: one free request that lists models or describes the key. No screenshot, no prompt, nothing billed. The request goes where the brain will send that key: the c... |
| `macos/Sources/SkyDiveCore/Brain/ModelChoice.swift` | 72 | Pure logic for "is the selected model able to do real work, and if not, what do we tell the user and what do we offer". The Demo model plans and never acts; a user who lands on it (or on a provider with no key) must b... |

## `macos/Sources/SkyDiveCore/Commands` (7 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveCore/Commands/CommandBox.swift` | 52 | Where the command box (the popover with the ask field) opens. On a MacBook with a camera notch and a full menu bar, macOS can put the SkyDive icon behind the notch or drop it, and then the popover has nothing to hang... |
| `macos/Sources/SkyDiveCore/Commands/Commands.swift` | 488 | Line-command grammar, mirror of `skydive/commands.py`. move X Y click X Y [left\|right\|middle] [xN] double X Y drag X1 Y1 X2 Y2 scroll X Y DX DY type "text" press KEY[+KEY] hold KEY \| release KEY wait MS hold mouse... |
| `macos/Sources/SkyDiveCore/Commands/EventPlan.swift` | 215 | One OS input event. Pure value, so dry-run, tests and live backends see exactly the same plan. Mirrors `act/events.py`. |
| `macos/Sources/SkyDiveCore/Commands/Keys.swift` | 84 | Key names -> macOS virtual key codes (ANSI layout) and modifier flags. Mirrors `skydive/act/keys.py`. |
| `macos/Sources/SkyDiveCore/Commands/Mapping.swift` | 72 | A display in Quartz global points: origin at the main display's top-left, Y down, secondary displays offset by their bounds origin (can be negative). |
| `macos/Sources/SkyDiveCore/Commands/OpenTarget.swift` | 82 | An app, plain folder, web link or mail draft. Pure: the file system is injected, so tests need no real apps. Paths resolve only to existing plain folders (never a file, a package or a program); names resolve to a well... |
| `macos/Sources/SkyDiveCore/Commands/Shortcuts.swift` | 304 | A global keyboard shortcut: one key plus modifiers. Pure, so the rules (defaults, display, conflicts) are tested without registering anything. |

## `macos/Sources/SkyDiveCore/Drawing` (2 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveCore/Drawing/Draw.swift` | 372 | Draw lines (docs/draw.md), mirror of `skydive/draw.py`: shapes, ink and the answer card on the overlay. They never act. box X Y W H ["label"] \| box #N circle X Y R \| circle #N ellipse X Y W H \| ellipse #N line X1 Y... |
| `macos/Sources/SkyDiveCore/Drawing/DrawGeometry.swift` | 547 | Pure geometry and state for drawings (docs/draw.md). Global coordinates are Quartz points: origin at the main display's top-left, Y down, secondary displays at their bounds origin (may be negative). Unit tested. Where... |

## `macos/Sources/SkyDiveCore/Elements` (2 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveCore/Elements/ElementContext.swift` | 53 | What the brain's safety gate reads around an element besides its own name: the dialog it sits in and, for an element with no name, its nearest named ancestor. Pure rules, so they are testable without the Accessibility... |
| `macos/Sources/SkyDiveCore/Elements/ElementTable.swift` | 121 | What the client remembers about an element when it lists it in an `ax.elements` table, and reads again right before acting on it. Pure value, so the stale check is testable without the Accessibility API. |

## `macos/Sources/SkyDiveCore/Preferences` (5 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveCore/Preferences/AppNotes.swift` | 61 | Per-app notes (public issue #143): instructions the model follows in one app only. The brain keeps them (its `notes` command, engine/skydive/storage/app_notes.py); Settings > Privacy lists, adds and removes them throu... |
| `macos/Sources/SkyDiveCore/Preferences/Companion.swift` | 152 | Companion settings: shortcuts, microphone, memory. Stored as one JSON value in UserDefaults so a new field never breaks older saved settings. Launch at login is not stored here: SMAppService is the source of truth. |
| `macos/Sources/SkyDiveCore/Preferences/Memory.swift` | 164 | A small local memory of the user's recent tasks and stated preferences. Stored only in `~/.skydive/memory.json` (folder 0700, file 0600). It leaves the Mac only inside the planner prompt sent to the model the user cho... |
| `macos/Sources/SkyDiveCore/Preferences/Onboarding.swift` | 221 | The first-run flow as a pure state machine, so its gates are tested. Three steps on screen (Agent, Permissions, Voice), then an optional practice run. The Agent tab has two pages: pick the agent, then what is sent and... |
| `macos/Sources/SkyDiveCore/Preferences/SpeechInstall.swift` | 84 |  |

## `macos/Sources/SkyDiveCore/Protocol` (4 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveCore/Protocol/JSONValue.swift` | 82 | A small dynamic JSON value, used for event payloads whose shape the brain may extend. Typed accessors keep call sites short. |
| `macos/Sources/SkyDiveCore/Protocol/MediaFrame.swift` | 51 | Binary media frame: `[1 byte kind][8 bytes float64 ts][4 bytes uint32 seq][payload]`. Header fields are big-endian (network order, Python `struct.pack(">BdI", ...)`). PCM16 audio samples inside the payload stay little... |
| `macos/Sources/SkyDiveCore/Protocol/Protocol.swift` | 714 | Client <-> brain wire contract (protocol v1). |
| `macos/Sources/SkyDiveCore/Protocol/SessionAuth.swift` | 92 | Session authentication with the brain (S-03; the brain side is engine/skydive/gateway/auth.py). Each brain run has one random token. The app makes it for a brain it starts and writes it as the first line of the brain'... |

## `macos/Sources/SkyDiveCore/Safety` (3 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveCore/Safety/CapturePlan.swift` | 183 | The capture setting. `screen` (the default) streams the whole display the user works on, every window, like other screen agents. `app` is Private mode: only the target app's windows, fail-closed, masked, first frame c... |
| `macos/Sources/SkyDiveCore/Safety/Disclosure.swift` | 261 | What SkyDive tells people about the data it sends, and to whom. Pure, so the wording is tested and the same in onboarding, the popover and the menu bar. |
| `macos/Sources/SkyDiveCore/Safety/Safety.swift` | 246 | Monotonic session clock in seconds; starts at 0 on `session.create`. |

## `macos/Sources/SkyDiveCore/Updates` (2 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveCore/Updates/UpdateCheck.swift` | 271 | Built-in updates, the app's half of the check (design: engine/skydive/system/updates.py). The network, the signed manifest and the SHA-256 live in the brain (`skydive/update.py`); the app runs it as `python -I -m skyd... |
| `macos/Sources/SkyDiveCore/Updates/UpdateInstall.swift` | 404 | Built-in updates, the install half (design: engine/skydive/system/updates.py): stage the verified DMG's app next to the running one, check its code signature, swap the bundle keeping the old one, and go back if the ne... |

## `macos/Sources/SkyDiveDesktop/Audio` (2 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveDesktop/Audio/Audio.swift` | 183 | Converts any PCM buffer to 24 kHz mono 16-bit little-endian samples. |
| `macos/Sources/SkyDiveDesktop/Audio/Speech.swift` | 256 | Spoken replies: every `say` line is spoken as it arrives. The default engine is the on-device voice (AVSpeechSynthesizer): no key, no network. The optional cloud voice uses the OpenAI key the app already keeps for the... |

## `macos/Sources/SkyDiveDesktop/Capture` (5 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveDesktop/Capture/Capture.swift` | 475 | One encoded screen frame, ready for the wire. |
| `macos/Sources/SkyDiveDesktop/Capture/Displays.swift` | 53 |  |
| `macos/Sources/SkyDiveDesktop/Capture/FrameGate.swift` | 58 | Cheap change detection for screen frames: a dense 256 x 160 luma sample grid per frame (one point every ~5 px of a 1280 px frame); a frame counts as changed when any point moves by more than `threshold`. Returns the c... |
| `macos/Sources/SkyDiveDesktop/Capture/OwnWindows.swift` | 55 | SkyDive's own windows as the drive-mode click check sees them. AppKit state lives on the main thread, but commands run on the input queue, and `ClientSession.halt` waits on that queue from main, so the check cannot as... |
| `macos/Sources/SkyDiveDesktop/Capture/ProcessIdentity+Darwin.swift` | 15 |  |

## `macos/Sources/SkyDiveDesktop/Input` (6 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveDesktop/Input/AX.swift` | 225 | Thin, fail-soft wrapper over the Accessibility API. Every call returns nil or false instead of throwing, so the executor can fall back to events. |
| `macos/Sources/SkyDiveDesktop/Input/Elements.swift` | 34 | Reads the target app's element table (`ax.elements`) with the same walk `ax.query` uses (`AXSearch`), and re-reads one element before acting. Privacy: only the app the capture is bound to (pid plus start time) is read... |
| `macos/Sources/SkyDiveDesktop/Input/EventPoster.swift` | 159 | Where OS events go. |
| `macos/Sources/SkyDiveDesktop/Input/Executor.swift` | 911 | What happened when one command ran. |
| `macos/Sources/SkyDiveDesktop/Input/InputTap.swift` | 109 | Listen-only CGEventTap: tells the session when the user touches the mouse or keyboard (stop, NACK) and when Esc is pressed twice (stop everything). It never modifies or blocks events. Events SkyDive posts carry `SkyDi... |
| `macos/Sources/SkyDiveDesktop/Input/KeyboardLayout.swift` | 195 |  |

## `macos/Sources/SkyDiveDesktop/Overlay` (10 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveDesktop/Overlay/BuddyModel.swift` | 369 | State of the companion and everything around it (label pill, bubble, confirmation pill, ink). Positions are Quartz global points. Advanced at 60 Hz by `OverlayController`; views read `pose` and the published fields. |
| `macos/Sources/SkyDiveDesktop/Overlay/BuddyViews.swift` | 310 | The Drop: a circle (r 9, centre 16,16 in a 28 pt box) with a tangent point at (3, 3), which is the hotspot. |
| `macos/Sources/SkyDiveDesktop/Overlay/DemoStage.swift` | 110 | A self-contained backdrop for overlay demos and screenshots: an Altitude sky with a small search card, so captures never include the user's own windows. Used by `skydive-agent overlay-demo` and the app's onboarding pr... |
| `macos/Sources/SkyDiveDesktop/Overlay/DrawLayer.swift` | 522 | Sizes shared by the renderer and the click test, so a click lands on what is drawn. |
| `macos/Sources/SkyDiveDesktop/Overlay/DrawOverlay.swift` | 513 | Every drawing on screen (docs/draw.md). Main thread only. |
| `macos/Sources/SkyDiveDesktop/Overlay/DrawShots.swift` | 138 | Offscreen pictures of the drawing layer, for tests and the screenshot tool (`skydive-agent draw-shots`). Nothing on screen is read: the background is a picture of FixtureApp that FixtureApp rendered itself. A plain ma... |
| `macos/Sources/SkyDiveDesktop/Overlay/Flight.swift` | 71 | The Drop's flight from S to T: a quadratic Bezier that always arcs over (up the screen) to the target of an action. Coordinates are Quartz global points (Y down). Pure math, unit tested. |
| `macos/Sources/SkyDiveDesktop/Overlay/Overlay.swift` | 286 | Transparent panel covering one screen at screen-saver level. Click-through everywhere except over a pill (stop, cancel, now): `OverlayController` turns mouse events on only while the pointer is over one. Never activat... |
| `macos/Sources/SkyDiveDesktop/Overlay/Theme.swift` | 190 | SkyDive design tokens. Every colour, font, radius, spring and timing used by the overlay and the app comes from here. |
| `macos/Sources/SkyDiveDesktop/Overlay/ViewState.swift` | 8 | SwiftUI's `State` property wrapper under a name that is not a macro. From the macOS 27 SDK on, `@State` resolves to the `State()` macro, whose plugin (SwiftUIMacros) ships with Xcode but not with the Command Line Tool... |

## `macos/Sources/SkyDiveDesktop/Security` (3 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveDesktop/Security/KeychainDraft.swift` | 34 | Editable state for a credential form. The submitted text is retained until the Keychain accepts the replacement. |
| `macos/Sources/SkyDiveDesktop/Security/KeychainWrite.swift` | 60 |  |
| `macos/Sources/SkyDiveDesktop/Security/PermissionAdvance.swift` | 9 | A delayed transition belongs to the permission page which scheduled it. |

## `macos/Sources/SkyDiveDesktop/Session` (5 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/SkyDiveDesktop/Session/BrainConnection.swift` | 93 | One WebSocket to the brain (`/v1/session`). Text frames are JSON envelopes, binary frames are media. Callbacks arrive on the main queue. |
| `macos/Sources/SkyDiveDesktop/Session/BrainProcess.swift` | 209 | Starts the local brain when nothing listens on the brain port, and stops it when the app quits. Keys come in as environment variables for the child only (never arguments, files, logs or the WebSocket), and are read fr... |
| `macos/Sources/SkyDiveDesktop/Session/ClientSession.swift` | 1195 |  |
| `macos/Sources/SkyDiveDesktop/Session/Companion.swift` | 136 | MARK: - Copy the answer Where Copy writes. The app uses the general pasteboard; tests use a fake. |
| `macos/Sources/SkyDiveDesktop/Session/LiveSupport.swift` | 187 | Answers `ax.query`: the actionable elements of the target app (or, only in a session without a target, the frontmost app) with their frames in screenshot pixels. The brain matches spoken targets ("the search field", "... |

## `macos/Sources/skydive-agent` (6 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Sources/skydive-agent/Connect.swift` | 149 | `skydive-agent connect`: the full client stack without the menu-bar UI. |
| `macos/Sources/skydive-agent/DrawShotsCommand.swift` | 127 | `skydive-agent draw-shots --fixture PATH [--fixture-dark PATH] --out DIR` Screenshots of every drawing over FixtureApp, rendered offscreen with ImageRenderer: the background is FixtureApp's own render (`FixtureApp --r... |
| `macos/Sources/skydive-agent/OverlayDemo.swift` | 130 | `skydive-agent overlay-demo [--state listening\|thinking\|working\|waiting\|paused\|error\|done\|all] [--seconds N] [--sheet] [--theme light\|dark] [--frame-file PATH]` Shows the real overlay over its own stage window... |
| `macos/Sources/skydive-agent/Probe.swift` | 155 | Local, brain-free commands: read the AX tree, locate elements, run lines. |
| `macos/Sources/skydive-agent/Update.swift` | 122 | `skydive-agent update ...`: the app's updater without the UI, for macos/scripts/e2e_update.sh. Same code path as "Check for Updates…" (UpdateCheck + UpdateInstaller); the two dialogs are stood in for by `--confirm dow... |
| `macos/Sources/skydive-agent/main.swift` | 137 | skydive-client: headless SkyDive client. Same stack as the app, no menu-bar UI. skydive-agent connect [--brain URL] [--mode background\|dry-run\|drive\|guide] [--target-app NAME] [--capture screen\|app] [--confirmatio... |

## `macos/Tests/SkyDiveAppTests` (9 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Tests/SkyDiveAppTests/HistoryViewTests.swift` | 24 |  |
| `macos/Tests/SkyDiveAppTests/LiveReconnectFailureTests.swift` | 43 |  |
| `macos/Tests/SkyDiveAppTests/MenuBarActivityTests.swift` | 32 |  |
| `macos/Tests/SkyDiveAppTests/OnboardingAccessibilityTests.swift` | 146 |  |
| `macos/Tests/SkyDiveAppTests/OnboardingModelChangeTests.swift` | 104 |  |
| `macos/Tests/SkyDiveAppTests/ShotsSettingsTests.swift` | 33 |  |
| `macos/Tests/SkyDiveAppTests/SpeechModelsTests.swift` | 75 |  |
| `macos/Tests/SkyDiveAppTests/TaskBookTests.swift` | 98 |  |
| `macos/Tests/SkyDiveAppTests/UpdateSettingsTests.swift` | 39 |  |

## `macos/Tests/SkyDiveCoreTests` (29 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Tests/SkyDiveCoreTests/AgentAccountsTests.swift` | 161 |  |
| `macos/Tests/SkyDiveCoreTests/AppNotesTests.swift` | 64 |  |
| `macos/Tests/SkyDiveCoreTests/BrainLaunchTests.swift` | 191 |  |
| `macos/Tests/SkyDiveCoreTests/BrainURLTests.swift` | 13 |  |
| `macos/Tests/SkyDiveCoreTests/CapturePlanTests.swift` | 173 |  |
| `macos/Tests/SkyDiveCoreTests/ChatGPTPlanTests.swift` | 99 |  |
| `macos/Tests/SkyDiveCoreTests/CommandBoxTests.swift` | 102 |  |
| `macos/Tests/SkyDiveCoreTests/CompanionTests.swift` | 230 |  |
| `macos/Tests/SkyDiveCoreTests/DisclosureTests.swift` | 276 |  |
| `macos/Tests/SkyDiveCoreTests/DrawTests.swift` | 332 |  |
| `macos/Tests/SkyDiveCoreTests/ElementContextTests.swift` | 50 |  |
| `macos/Tests/SkyDiveCoreTests/ElementTableTests.swift` | 98 |  |
| `macos/Tests/SkyDiveCoreTests/GuideParserTests.swift` | 82 |  |
| `macos/Tests/SkyDiveCoreTests/KeyCheckTests.swift` | 113 | Credentials in a URL, written in pieces so the export leak scan does not read them as an email. |
| `macos/Tests/SkyDiveCoreTests/LiveProtocolTests.swift` | 90 |  |
| `macos/Tests/SkyDiveCoreTests/MappingAndPlanTests.swift` | 104 |  |
| `macos/Tests/SkyDiveCoreTests/ModelChoiceTests.swift` | 71 |  |
| `macos/Tests/SkyDiveCoreTests/OnboardingFlowTests.swift` | 186 |  |
| `macos/Tests/SkyDiveCoreTests/OpenCommandTests.swift` | 54 |  |
| `macos/Tests/SkyDiveCoreTests/ParserTests.swift` | 103 |  |
| `macos/Tests/SkyDiveCoreTests/PointerToleranceTests.swift` | 122 |  |
| `macos/Tests/SkyDiveCoreTests/ProtocolSpecTests.swift` | 101 |  |
| `macos/Tests/SkyDiveCoreTests/ProtocolTests.swift` | 79 |  |
| `macos/Tests/SkyDiveCoreTests/SafetyTests.swift` | 161 |  |
| `macos/Tests/SkyDiveCoreTests/SessionAuthTests.swift` | 75 |  |
| `macos/Tests/SkyDiveCoreTests/SpeechInstallTests.swift` | 77 |  |
| `macos/Tests/SkyDiveCoreTests/SystemShortcutsTests.swift` | 150 |  |
| `macos/Tests/SkyDiveCoreTests/UpdateCheckTests.swift` | 167 |  |
| `macos/Tests/SkyDiveCoreTests/UpdateInstallTests.swift` | 310 |  |

## `macos/Tests/SkyDiveDesktopTests` (21 files)

| File | Lines | Description |
|---|---:|---|
| `macos/Tests/SkyDiveDesktopTests/AXSearchTests.swift` | 55 |  |
| `macos/Tests/SkyDiveDesktopTests/BackgroundSelectAllTests.swift` | 126 |  |
| `macos/Tests/SkyDiveDesktopTests/BrainProcessTests.swift` | 238 |  |
| `macos/Tests/SkyDiveDesktopTests/CaptureStartTests.swift` | 62 |  |
| `macos/Tests/SkyDiveDesktopTests/ClientTests.swift` | 930 |  |
| `macos/Tests/SkyDiveDesktopTests/CompanionClientTests.swift` | 193 |  |
| `macos/Tests/SkyDiveDesktopTests/DrawClientTests.swift` | 226 |  |
| `macos/Tests/SkyDiveDesktopTests/DriveKeyboardTests.swift` | 168 |  |
| `macos/Tests/SkyDiveDesktopTests/FlightDispatchTests.swift` | 266 |  |
| `macos/Tests/SkyDiveDesktopTests/FrameGateDriftTests.swift` | 17 |  |
| `macos/Tests/SkyDiveDesktopTests/GuideEndToEndTests.swift` | 188 |  |
| `macos/Tests/SkyDiveDesktopTests/GuideTests.swift` | 306 |  |
| `macos/Tests/SkyDiveDesktopTests/InstantClientTests.swift` | 244 |  |
| `macos/Tests/SkyDiveDesktopTests/KeychainDraftTests.swift` | 33 |  |
| `macos/Tests/SkyDiveDesktopTests/KeysEndToEndTests.swift` | 118 |  |
| `macos/Tests/SkyDiveDesktopTests/MaskTests.swift` | 135 |  |
| `macos/Tests/SkyDiveDesktopTests/PermissionAdvanceTests.swift` | 23 |  |
| `macos/Tests/SkyDiveDesktopTests/PlanningTakeoverTests.swift` | 63 |  |
| `macos/Tests/SkyDiveDesktopTests/ProcessIdentityTests.swift` | 24 |  |
| `macos/Tests/SkyDiveDesktopTests/SessionHandshakeTests.swift` | 91 |  |
| `macos/Tests/SkyDiveDesktopTests/SpokenReplyTests.swift` | 61 |  |

## `native/.gitignore` (1 files)

| File | Lines | Description |
|---|---:|---|
| `native/.gitignore` | 1 |  |

## `native/Cargo.lock` (1 files)

| File | Lines | Description |
|---|---:|---|
| `native/Cargo.lock` | 1579 |  |

## `native/Cargo.toml` (1 files)

| File | Lines | Description |
|---|---:|---|
| `native/Cargo.toml` | 27 | SkyDive Windows and Linux clients (Rust). The macOS client is Swift (macos/, later native/macos/). Build and test from the repo root with `make test-clients`. Dependencies are pinned exactly here (`=x.y.z`) and every... |

## `native/MONOREPO.md` (1 files)

| File | Lines | Description |
|---|---:|---|
| `native/MONOREPO.md` | 122 | SkyDive repository layout and the Windows and Linux clients |

## `native/README.md` (1 files)

| File | Lines | Description |
|---|---:|---|
| `native/README.md` | 82 | SkyDive clients for Windows and Linux |

## `native/core` (17 files)

| File | Lines | Description |
|---|---:|---|
| `native/core/Cargo.toml` | 13 |  |
| `native/core/fixtures/frame.jpg` |  |  |
| `native/core/src/backend.rs` | 87 | The OS seams. Each client implements these for its platform; `fakes` implements them for tests on any OS. |
| `native/core/src/fakes.rs` | 226 | Fake OS backends: a fixture frame, a scripted accessibility tree, an input recorder. They run on any OS and never touch the real screen, pointer or keyboard, so the whole client is testable on a Mac. |
| `native/core/src/lib.rs` | 21 | Shared core of the SkyDive Windows and Linux clients. Everything here is OS-neutral and runs on any machine: the wire protocol, the session, the command grammar and event planning, the safety and privacy rules, and fa... |
| `native/core/src/lines.rs` | 511 | The command lines the brain sends in `computer.commands`, the same grammar as the Python and Swift parsers: ```text move X Y click X Y [left\|right\|middle] [xN] double X Y drag X1 Y1 X2 Y2 scroll X Y DX DY type "text... |
| `native/core/src/media.rs` | 64 | Binary media frames: `[1 byte kind][8 bytes float64 ts][4 bytes uint32 seq][payload]`, header big endian (struct `>BdI`, 13 bytes). |
| `native/core/src/plan.rs` | 319 | Frame pixels to global points, and a parsed line to the OS-neutral events an input backend posts. Dry-run reports these as `observed.planned`. |
| `native/core/src/privacy.rs` | 447 | What a client may capture and read. Two capture scopes. Full screen is the default: the display the user picked. Private mode binds the session to one app instance (pid plus process start time) and fails closed: frame... |
| `native/core/src/protocol.rs` | 498 | Client <-> brain wire contract, v1. The source of truth is `spec/skydive-protocol.v1.json`; `native/core/tests/spec.rs` checks this file against it. |
| `native/core/src/runner.rs` | 337 | The command line both client binaries share. ```text skydive-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..."] [--mode dry-run\|background\|drive] [--private NAME] [--seconds N] ``` Dry-run is the... |
| `native/core/src/safety.rs` | 230 | Client-side safety: Esc twice stops everything, user input interrupts the agent, the session mode gates every command, and confirmations default to deny. Mirrors `KillSwitch` and `InputArbiter` in the Swift client. |
| `native/core/src/session.rs` | 648 | One client session with the brain: send frames and element tables, run the brain's commands through the mode gate, answer confirmations and queries. Defaults are the safe ones: dry-run mode (plan, post nothing), full-... |
| `native/core/src/transport.rs` | 145 | The WebSocket to the brain, and an in-memory pair for tests. The skeleton speaks plain `ws://` to a brain on this machine only (127.0.0.1, ::1 or localhost). A remote brain over `wss://` is a later, opt-in step. |
| `native/core/tests/brain_e2e.rs` | 262 | The client against the real Python brain with the scripted fake model (`fake:demo`), over a loopback WebSocket. Fake OS backends: nothing on this machine is captured or touched. Runs when SKYDIVE_PYTHON points at a Py... |
| `native/core/tests/session_fake.rs` | 759 | A whole client session against a scripted brain in memory, with the fake OS backends. Nothing on this machine is captured or touched. |
| `native/core/tests/spec.rs` | 217 | The Rust protocol against spec/skydive-protocol.v1.json: the same events in each direction, client payloads with only spec keys and every required key, and every brain example parses. |

## `native/deny.toml` (1 files)

| File | Lines | Description |
|---|---:|---|
| `native/deny.toml` | 46 | cargo-deny policy for the Rust clients (make ci-deps, CI job "security"). Advisories: any RustSec advisory, unmaintained or yanked crate fails. Licenses: permissive only. Sources: crates.io only, no git dependencies.... |

## `native/linux` (25 files)

| File | Lines | Description |
|---|---:|---|
| `native/linux/Cargo.toml` | 35 |  |
| `native/linux/fixtures/gtk_fixture.py` | 93 | GTK 3 fixture app for the Linux end-to-end test (Xvfb, at-spi2-core). |
| `native/linux/packaging/AppRun` | 45 |  |
| `native/linux/packaging/build-appimage.sh` | 103 | Build SkyDive-x86_64.AppImage: the Linux client plus the brain on a standalone CPython, in one file. Builds only; never uploads or publishes. native/linux/packaging/build-appimage.sh [--no-pipewire] Linux x86_64 only.... |
| `native/linux/packaging/skydive.desktop` | 8 |  |
| `native/linux/packaging/skydive.svg` | 4 |  |
| `native/linux/scripts/e2e.sh` | 95 | Linux end-to-end test of the real backends: Xvfb, a private session bus, at-spi2-core and two GTK fixture windows (the target, and another app stacked over it). Runs on Linux only (CI: ubuntu-latest). Nothing on a rea... |
| `native/linux/src/atspi.rs` | 680 | AT-SPI accessibles to the core's normalized nodes, and the walk over one application's tree. The walk is pure over [`Source`]: the real source talks D-Bus (`atspi_dbus`, Linux only), tests use a scripted one. Rules it... |
| `native/linux/src/atspi_dbus.rs` | 218 | The AT-SPI bus over zbus (Linux only): the registry's applications, the pid behind each connection, and per-object Accessible, Component, Text, Action and EditableText calls. The walk rules live in `atspi`. Never run... |
| `native/linux/src/ax.rs` | 112 | The core's `Accessibility` over AT-SPI: read the bound target's tree, and act on its elements without the pointer (Action, Component.GrabFocus, EditableText). Generic over the D-Bus seam so it is tested on any OS. |
| `native/linux/src/display.rs` | 83 | Which display server the session runs on, and which backends that means. |
| `native/linux/src/input.rs` | 162 | Planned events to Linux input operations, and the background-mode rule. Background mode never touches the pointer or the keyboard: on Linux it acts only through AT-SPI on the bound target's elements (`press #N`, `type... |
| `native/linux/src/keysyms.rs` | 140 | Key names (the brain's `press` grammar) to X keysyms, and pointer buttons to X button numbers and evdev codes. Pure, so it is tested on any OS. XTest (X11 drive mode) needs a keycode: the backend looks the keysym up i... |
| `native/linux/src/lib.rs` | 336 | SkyDive client for Linux. The session, protocol, safety and privacy rules come from `skydive-client-core`. This crate adds the Linux backends: - X11 ([`x11`]): full screen from the root window (the default); Private m... |
| `native/linux/src/main.rs` | 3 |  |
| `native/linux/src/monitor.rs` | 237 | The user's input, watched without consuming it, for the core runner's `RunHooks.user_events`. X11: XInput2 raw events on the root window (every key, button and motion, whatever window has focus). Events from an XTest... |
| `native/linux/src/pixels.rs` | 261 | Pixels: X11 ZPixmap (or PipeWire BGRx/RGBx) rows to RGB, a black canvas that only the target's windows are pasted on (Private mode), downscaling and JPEG. Pure, so it is tested on any OS. How one pixel is laid out in... |
| `native/linux/src/portal.rs` | 126 | xdg-desktop-portal rules for Wayland, pure so they are tested on any OS. The D-Bus calls are in `portal_dbus` (Linux only). - ScreenCast: full screen is a monitor source; Private mode a window source, so the composito... |
| `native/linux/src/portal_dbus.rs` | 528 | Wayland backends over xdg-desktop-portal (Linux only): ScreenCast capture (frames from PipeWire), RemoteDesktop input for drive mode, and the GlobalShortcuts stop shortcut. Never run on real Linux by its author: cross... |
| `native/linux/src/proc.rs` | 75 | Process identity on Linux: a pid plus its start time from /proc, so a reused pid never passes as the bound target. |
| `native/linux/src/pw.rs` | 228 | Frames of a portal ScreenCast stream from PipeWire (Linux, `pipewire` feature). The PipeWire loop runs on its own thread and keeps the newest frame; capture takes a copy when it needs one. Only shared-memory buffers i... |
| `native/linux/src/target.rs` | 109 | `--private NAME` to one app instance (pid plus /proc start time). Candidates are the processes that own a top-level window (X11) or an AT-SPI application (both sessions). NAME matches the process name (/proc/PID/comm)... |
| `native/linux/src/windows.rs` | 390 | Top-level windows as X11 lists them, and which of them a Private-mode frame may be built from. Pure: the X11 backend fills `X11Window` from `_NET_CLIENT_LIST_STACKING` (or the root's children without a window manager)... |
| `native/linux/src/x11.rs` | 792 | X11 backends (Linux only): the window list, full-screen capture from the root window, Private-mode capture from the target's own window pixmaps (Composite), XTest input for drive mode and the XInput2 monitor. Never ru... |
| `native/linux/tests/xvfb_e2e.rs` | 239 | The real Linux backends against Xvfb, at-spi2-core and two GTK fixture windows (one the target, one another app stacked over it). Run by `native/linux/scripts/e2e.sh`, which starts all of that on a Linux machine (CI:... |

## `native/rustfmt.toml` (1 files)

| File | Lines | Description |
|---|---:|---|
| `native/rustfmt.toml` | 2 | cargo fmt (make fmt; make ci-lint checks it). Same line length as the Python code. |

## `native/scripts` (1 files)

| File | Lines | Description |
|---|---:|---|
| `native/scripts/fake_brain.py` | 33 | The real brain with the scripted fake model, for client tests. |

## `native/windows` (23 files)

| File | Lines | Description |
|---|---:|---|
| `native/windows/Cargo.toml` | 57 |  |
| `native/windows/README.md` | 124 | SkyDive for Windows |
| `native/windows/packaging/SkyDive.wxs` | 38 |  |
| `native/windows/packaging/build-msi.ps1` | 123 |  |
| `native/windows/packaging/skydive-brain.cmd` | 4 |  |
| `native/windows/src/background.rs` | 273 | Background mode for raw lines (click X Y, type, press): window messages posted to the bound target only, pure. The user's pointer never moves and nothing goes to the foreground app: each message is posted to a window... |
| `native/windows/src/bin/fixture.rs` | 179 | FixtureApp for Windows: the end-to-end test's target. A borderless window (no title bar, so its accessibility tree holds only these controls) with a Name field, a Password field holding a known secret, and a button. I... |
| `native/windows/src/frame.rs` | 394 | Captured pixels to the frame that is sent, pure: D3D11 readback rows to a packed BGRA image, the full-screen crop, the Private-mode composite (only the target's own window captures on black, nothing else), downscaling... |
| `native/windows/src/hooks.rs` | 141 | Low-level keyboard and mouse hook data to the core's user events, pure. The real monitor (`win::monitor`) installs WH_KEYBOARD_LL and WH_MOUSE_LL on a thread of its own, never swallows an event (always CallNextHookEx)... |
| `native/windows/src/keys.rs` | 774 | Key names to Windows virtual-key codes, and planned events to SendInput records. Pure: no Win32 calls, so it is tested on any OS. Ported from the Windows port in the aievolutionpl/Voice-control-agent fork of SkyDive,... |
| `native/windows/src/lib.rs` | 125 | SkyDive client for Windows. The session, protocol, safety and privacy rules come from `skydive-client-core`. This crate adds the Windows backends: - capture: Windows.Graphics.Capture. Full screen (the default): one mo... |
| `native/windows/src/main.rs` | 3 |  |
| `native/windows/src/uia.rs` | 481 | UI Automation elements to the core's normalized accessibility nodes. Pure: the real backend reads these fields with IUIAutomation (cached properties, a cache request scoped to the target's top-level windows) and hands... |
| `native/windows/src/win/ax.rs` | 256 | UI Automation on the bound target only: ElementFromHandleBuildCache on each of the target's top-level windows with one cache request (control view, subtree), then `uia::to_ax`. Field values are read afterwards for pla... |
| `native/windows/src/win/capture.rs` | 406 | Windows.Graphics.Capture. Full screen (the default): one capture item for the chosen monitor. Private mode (opt-in): one item per top-level window of the bound app instance, composited on black; no window means no fra... |
| `native/windows/src/win/input.rs` | 306 | Input. Background mode: window messages posted to the bound target only (the window under the point, or the target's focused window), checked against the target's pid and start time; the pointer never moves. Drive mod... |
| `native/windows/src/win/jpeg.rs` | 99 | JPEG encoding with the Windows Imaging Component: part of Windows, so no third-party encoder ships in the client. |
| `native/windows/src/win/mod.rs` | 48 | The real Windows backends. Compiled on Windows only; every decision they make lives in the OS-neutral modules next to this one, tested on any OS. |
| `native/windows/src/win/monitor.rs` | 145 | The user-input monitor: WH_KEYBOARD_LL and WH_MOUSE_LL on a thread of its own with a message loop. Every event is passed on (CallNextHookEx); a copy goes to the session through a channel, via [`crate::hooks`]. Esc twi... |
| `native/windows/src/win/probe.rs` | 239 | Process identity (OpenProcess plus GetProcessTimes) and the top-level window list (EnumWindows, visible, not cloaked). The decisions are in [`crate::winlist`]; this only reads the raw values. |
| `native/windows/src/winlist.rs` | 345 | Top-level windows and process identity, pure: the real backend reads the raw values with EnumWindows, GetWindowThreadProcessId, IsWindowVisible, IsIconic, DwmGetWindowAttribute (DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOU... |
| `native/windows/tests/brain_platform.rs` | 87 | The Windows client against the real Python brain (fake model, fake OS backends, any OS): session.create says platform windows, so the brain plans ctrl, never cmd (the Windows key). Dry-run: nothing is posted. Runs whe... |
| `native/windows/tests/e2e_windows.rs` | 424 | End to end on a real Windows desktop (the windows-latest runner): the real backends against the Win32 fixture app and the real brain with a scripted fake model. Private mode, background mode: the client reads the fixt... |

## `spec` (2 files)

| File | Lines | Description |
|---|---:|---|
| `spec/README.md` | 91 | SkyDive protocol |
| `spec/skydive-protocol.v1.json` | 533 |  |

## `tools/bench` (1 files)

| File | Lines | Description |
|---|---:|---|
| `tools/bench/bench_speed.py` | 742 | Speed benchmark: from the end of speech to what the user sees. |

## `tools/ci` (6 files)

| File | Lines | Description |
|---|---:|---|
| `tools/ci/fill_cask.py` | 39 | Fill a Homebrew cask's `version` and `sha256` for a release. Stdlib only. |
| `tools/ci/gate.py` | 209 | Small checks of the CI gate (make ci) that no off-the-shelf tool does. Stdlib only. |
| `tools/ci/release_files.py` | 68 | Check the release folder before anything is attested or uploaded. Stdlib only. |
| `tools/ci/requirements-tools.in` | 9 |  |
| `tools/ci/requirements-tools.txt` | 728 |  |
| `tools/ci/tools.sh` | 105 | Install the pinned tools the CI gate (make ci) runs, into .tools/ in this checkout. Nothing global, nothing unpinned: .tools/venv ruff, mypy, pip-audit, zizmor from tools/ci/requirements-tools.txt (exact versions, eve... |

## `tools/install` (2 files)

| File | Lines | Description |
|---|---:|---|
| `tools/install/release-install.sh` | 184 | Install SkyDive from a published release: SKYDIVE_RELEASE_REPO=owner/name sh release-install.sh macOS 14+: downloads SkyDive-macOS.dmg from the latest release of that repository, checks it against SHA256SUMS from the... |
| `tools/install/source-install.sh` | 105 | From a fresh clone to a working SkyDive.app in one command. tools/install/source-install.sh Python brain in .venv + SkyDive.app (release build) tools/install/source-install.sh --debug faster debug build of the app too... |

## `tools/release` (4 files)

| File | Lines | Description |
|---|---:|---|
| `tools/release/brain-lock.txt` | 974 |  |
| `tools/release/build-dmg.sh` | 146 | Build dist/SkyDive.dmg: SkyDive.app with its brain inside, for a Mac with no Command Line Tools, no Python and no clone (macOS 14+, Apple silicon). tools/release/build-dmg.sh build, sign, and notarize when credentials... |
| `tools/release/check-dmg.sh` | 117 | Prove a SkyDive.dmg works on this Mac without any outside Python: mount it read-only, run the app's own self-test from the mounted volume with a PATH that has no Homebrew, pyenv, uv or system Python, and check that th... |
| `tools/release/dmg_brain.py` | 711 | Build helper for SkyDive.dmg: the bundled brain, its signature, the notary plan. |

