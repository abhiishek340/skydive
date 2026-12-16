# Feature inventory

> **Baseline report.** Written on 2026-12-15 about the original code base (Freefall 0.2.0, commit `736c837`)
> before SkyDive's restructure. File paths use the original layout; [path-map.md](path-map.md) gives each file's
> current location. Status updates since then are in [../../project/progress.md](../../project/progress.md).

Every user-facing feature in upstream 0.2.0 (`736c837`), with its state and the evidence for that state.

**State values:**
- **Works**: implemented and covered by tests that ran in the baseline. Real-device behaviour was not exercised; see [progress.md](../../project/progress.md).
- **Partial**: some paths are missing or limited.
- **Broken**: a verified or high-confidence defect stops it working as described.
- **Preview**: upstream itself labels it untested or experimental.
- **Inert**: the code exists but cannot run as shipped.

Bug IDs (B-, S-) refer to [technical-debt.md](technical-debt.md) and [security-audit.md](security-audit.md).

## 1. Interaction surfaces

| Feature | State | Evidence / notes |
|---|---|---|
| macOS menu-bar app (popover, ask field, mode switch, task list) | Works | `app/Sources/FreefallApp`; 32 App tests; data races and main-thread stalls (B-M1..M5) |
| Onboarding (agent → disclosure → permissions → voice → practice), resumable | Works | `FreefallCore/Onboarding.swift`; no frame captured before disclosure accepted (`AppState.swift:588-593`) |
| Settings (models, voice, privacy, safety, shortcuts, updates, per-app notes) | Works | `SettingsView.swift` (551 lines) |
| Task history view | Partial | Stores typed text verbatim in `history.json` (S-12); no before/after receipts (#144) |
| On-screen companion (7 states), confirmation pill with countdown | Works | `FreefallClient/UI/*`; timeout means no (`BuddyModel.swift:146-171`) |
| Headless macOS client `freefall-client` (doctor, connect, probe) | Works | `app/Sources/freefall-client` |
| CLI `freefall` (`run doctor models replay bench serve speech-model mcp notes`) | Works | `src/freefall/cli.py`; dry-run by default, `--live` asks first |
| MCP server (stdio; HTTP with bearer token on 127.0.0.1) | Works | `mcp/__init__.py`: 9 tools; decider override can downgrade safety (S-04) |
| Windows client (Rust, MSI) | Preview | Background and dry-run only; drive refused (`clients/core/src/runner.rs:55-65`); MSI never installed on a real machine |
| Linux client (Rust, AppImage; X11 + Wayland portals) | Preview | X11 tested in Xvfb CI; Wayland portals never run; Private mode fixed to display 1 (B-R3) |

## 2. Modes

| Mode | State | Notes |
|---|---|---|
| Dry-run (plan only, post nothing) | Works | Default for CLI and protocol; app default is Background (protocol says `dry-run`: schema drift) |
| Background (AX actions and per-process events, pointer never moves) | Works | `Executor.swift:272-334`; acts on whatever app is under the point when no target app is set |
| Drive (real HID mouse/keyboard) | Works (macOS only) | Needs "Allow Drive mode"; Private mode confines clicks but not keys (S-06) |
| Guide (explain, point, draw; never acts) | Works on macOS, Broken on Win/Linux | Client allowlist `Commands.swift:76-84`; Rust clients reject ink lines (B-R1) |
| Private mode (one app only: capture, AX, input) | Works on macOS | pid + start-time binding, pixel mask, fail-closed; Rust `FrameGuard` equivalent |

## 3. Perception

| Feature | State | Notes |
|---|---|---|
| ScreenCaptureKit streaming, change-gated, timestamped, 4 fps, ≤1280 px | Works | `Capture.swift`, `FrameGate.swift` |
| CLI capture via mss/Quartz with thumbnail change gate | Partial | 96×60 gate misses small changes, so a correct `done` is refused (B-P3) |
| Multi-display awareness | Partial | Captures display under the pointer only; all-displays view requested (#126) |
| Accessibility element table (`#N`), re-validated before acting | Works | macOS `ElementTable.swift`; Windows UIA; Linux AT-SPI |
| Exclude apps from capture (`--exclude-app`) | Works (CLI) | No "never-touch apps" in whole-screen mode (#150) |
| Password and secure-field exclusion | Works | All three clients; but the macOS client will type into password fields via AX |
| OCR fallback for apps with poor accessibility | Missing | #123 |
| Numbered marks on frames (set-of-mark grounding) | Missing | #125 |

## 4. Planning and decisions

| Feature | State | Notes |
|---|---|---|
| Streaming planner, one command per line, gated as written | Works | `brain/loop.py` `_turn`, `_dispatch` |
| Command grammar (pointer, keys, text, element, open, draw, task/note) | Works | `commands.py`; executes keys from prose lines (B-P4) |
| Instant commands (no model) | Works | `instant.py`; minor edge cases (#422, trailing punctuation) |
| Fast decision model (target, step_done, risk, needs_replan, addressed_to_agent) | Works | `decide/`: openai-decisions, structured:, jev, nemotron, local heuristic |
| Done verification and settle | Partial | Offline decider returns exactly 0.5, so "verified" means nothing (B-P10) |
| Repeat / stuck guard | Works | `loop.py:1242-1277` |
| Interrupt and re-plan | Partial | Brain-internal interrupts are reported to the model as "the user interrupted" (B-P7) |
| Task list and notes (`task add/activate/done`, `note`) | Works | In-memory per session; never pruned (B-P5) |
| Saved routines (replay without the model) | Partial | Protocol + server routines; recording (#139), schedules (#140) missing |
| Per-app notes | Works | `app_notes.py`, Settings > Privacy |
| Memory (`memory.set`) | Works | Capped, fenced as untrusted |
| Context compaction for long tasks | Missing | #136 |
| Provider fallback on 429/outage | Missing | #137 |

## 5. Providers

| Provider string | State | Notes |
|---|---|---|
| `openai:` (Responses) | Broken on long replies | `response.incomplete` is fatal (B-P2, **verified**); new HTTP client per turn |
| `anthropic:` / `claude:` | Works | Mocked tests |
| `gemini:` / `google:` | Works | One retry without `thinkingConfig` on 400 |
| `gemini-computer-use:` | Partial | Can never write `done`; runs end as "asked" (B-P10) |
| `openrouter:`, `deepseek:`, `vercel:` | Works | Mocked tests |
| `ollama:`, `lmstudio:`, `vllm:`, `openai-compatible:` | Works | Loopback proxy bypass |
| `chatgpt:` / `codex:` (ChatGPT plan through the Codex CLI) | Works on macOS/Linux | POSIX-only trust check refuses every Windows install (#282) |
| `openai-realtime:`, `gemini-live:`, `qwen:` (Live) | Preview | OpenAI Realtime never run against the live API; Qwen untested |
| `fake:` scripted demo | Works | Must not be reachable as a safety bypass (S-04) |
| Model catalog (`freefall models`, `tested_models.json`) | Works | Cached under `data_dir/catalog` |

## 6. Voice

| Feature | State | Notes |
|---|---|---|
| Push to talk (⌃Space; ⌃⇧Space with several layouts) | Works | Mic open only while held |
| Cloud STT: OpenAI, DeepSeek ASR, Gemini, Groq/compatible | Works | `audio/stt.py` |
| Local STT: whisper-local server (loopback only) | Works | Literal loopback IP, no proxy, no redirects |
| On-device STT: Parakeet v3, Canary 180M, Whisper small/turbo (ONNX) | Works | `audio/local_speech.py`; SHA-256 pinned downloads |
| Language hint (`stt_language`) | Works | |
| Spoken replies (local voice, optional OpenAI voice) | Works | Off by default |
| Streaming transcription, barge-in, voice confirmations, dictation, custom vocabulary, hands-free | Missing | #149, #148, #147, #146, #145 |

## 7. Live mode

| Feature | State | Notes |
|---|---|---|
| Always-on realtime voice + screen with tools `act find check say draw task` | Preview | `live/agent.py`; `task stop` can wedge the session (B-P1) |
| Raw coordinates only near a `find` result | Works | `live/resolve.py` |
| Multi-line gestures across `act` calls | Broken | Each `act` line runs in a fresh brain that releases held input (B-P8) |

## 8. Safety and privacy

| Feature | State | Notes |
|---|---|---|
| Esc twice kill switch | Works | Client-side; `--live --no-tap` on macOS runs without it (S-07) |
| User takeover detection (Drive, Dry-run) | Works | Pointer tolerance setting for assistive devices |
| Confirmation before send/delete/pay/credentials | Partial | Only as good as the risk scorer (S-01, S-02) |
| Shell-command deny list | Partial | Bypassable (S-02, **verified**) |
| Disclosure screen, per-provider recipients in menu bar | Works | Asks again for each new company |
| Key storage in Keychain; keys only to an app-started brain | Works | Passed through environment variables (S-10) |
| Secret redaction in errors and logs | Partial | Narrow token patterns (S-15) |
| Local timing telemetry (`runs/*.jsonl`), `freefall replay` | Works | Contains typed text; written to the current folder (S-12) |

## 9. Distribution and updates

| Feature | State | Notes |
|---|---|---|
| `make app` source build, `make app-stable` self-signed | Works | Baseline Swift build and tests passed |
| DMG with bundled brain (hashed lock, python-build-standalone) | Works | Ad-hoc signed unless signing secrets exist |
| One-line installer (`docs/install.sh`) | Works, weak trust | Same-origin SHA256SUMS, then removes quarantine (S-05) |
| Homebrew cask | Unverified | `packaging/homebrew/freefall.rb` referenced by release.yml but not in the tree |
| Built-in signed updates (Ed25519 manifest) | Inert | `update_keys.json` has no keys |
| Windows MSI, Linux AppImage | Preview | Unsigned; not installed on real machines per upstream |
