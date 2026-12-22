# Engineering backlog

Open security, correctness and maintainability items, with the code they concern. IDs are referenced by the
[roadmap](roadmap.md), the [implementation plan](implementation-plan.md) and commit messages. Closed items are in
[progress.md](progress.md).

## Security

| ID | Item | Where | Plan |
|---|---|---|---|
| S-05 | The release installer checks a same-origin checksum, then clears quarantine. The updater ships no signing key. | `tools/install/release-install.sh`, `system/update_keys.json` | T2.11, M14 |
| S-07 | `skydive run --live --no-tap` runs without Esc-Esc on macOS. The CLI honours `risk_check = "off"` in live mode. Background mode continues without the input tap. | `interfaces/cli.py`, `SkyDiveDesktop/Session/ClientSession.swift` | T2.7 |
| S-08 | `brain.json` picks the engine interpreter without ownership checks. | `SkyDiveCore/Brain/BrainLaunch.swift`, `SkyDiveDesktop/Session/BrainProcess.swift` | T2.8 |
| S-09 | `ax.query` honours an engine-supplied app name in whole-screen mode. | `SkyDiveDesktop/Session/LiveSupport.swift` | T2.9 |
| S-10 | API keys reach the engine as process environment, readable by same-user processes. | `SkyDiveCore/Brain/BrainLaunch.swift` | M2 follow-up: pass over the stdin pipe already used for the session token |
| S-11 | Update rollback copies an unverified path. The DMG is not re-hashed before mount. The test feed is honoured in production builds. | `SkyDiveCore/Updates/UpdateInstall.swift`, `system/updates.py` | M14 |
| S-13 | A working-folder `skydive.toml` can raise `max_tokens`, `max_turns`, `fps`, `max_edge` and `jpeg_quality`. | `system/config.py` | M2 follow-up |
| S-16 | The Linux client reads terminal text. The macOS client will type into password fields through Accessibility. | `native/linux/src/atspi.rs`, `SkyDiveDesktop/Input/Executor.swift` | M13, M5 |
| S-17 | `pillow==13.0.0` has CVE-2026-137940 (ImageMath divide crash on a crafted TIFF); no fixed release yet. The audit ignores this one id (D-019). | `pyproject.toml`, `tools/release/brain-lock.txt`, `Makefile` (`AUDIT_IGNORE`) | Bump pillow and drop the ignore when a fix ships |

## Correctness

| ID | Item | Where | Plan |
|---|---|---|---|
| B-P3 | The CLI change gate misses small changes, so a correct `done` is refused. | `perception/change_gate.py` | M4 |
| B-P8 | Live `act` lines cannot hold input across lines. | `live/agent.py`, `gateway/wire.py` | M4 |
| B-M8 | CI does not run the Swift tests under Thread Sanitizer, so a new data race is caught only by running `make test-swift-tsan` by hand. | `.github/workflows/ci.yml`, `Makefile` | M10 |
| B-M9 | Background `type` on macOS reports success when its key-event fallback delivered nothing. Upstream #250 (@giampaolocasolla) verifies delivery by reading the field back, and fails with `type_unverified` when the field cannot be read. Decide first whether an unreadable field (common in Electron apps) should fail or only warn, and how the brain recovers from the new errors; then test against real apps. | `SkyDiveDesktop/Input/Executor.swift`, `gateway/wire.py` | M10 |
| B-M6 | The stale-frame check passes an unknown frame number. | `SkyDiveCore/Safety/Safety.swift` | M3 |
| B-M7 | A stop cancels the commands still queued, but not one that has already started: if that command is held up (for example in a slow accessibility call), it can still post its input when it returns, after the stop. Its result is dropped, and held input is let go after it. | `SkyDiveDesktop/Input/Executor.swift`, `SkyDiveDesktop/Session/ClientSession.swift` | M10 |
| B-R3 | The Linux Private mode is fixed to display 1. | `native/core/src/runner.rs` | M13 |
| B-R5 | The Windows and Linux clients have no overlay: `point` and the v1 ink lines are acknowledged but not shown, so the model believes it showed the user something. Draw them, or have the brain refuse them and drop them from the prompt for these clients. | `native/core/src/lines.rs`, `agent/prompts.py` | M13 |
| B-R6 | The Windows and Linux clients treat the screenshot-pixel distance of `scroll X Y DX DY` as wheel notches: an ordinary `scroll 640 400 0 360` exceeds the Windows wheel range and is refused, and Linux scrolls far too much. Convert pixels to notches in each platform's encoder. Upstream #322 converted in the shared planner and was closed over that design (it double-converted with #1195); the review there suggests per-platform conversion. | `native/windows/src/keys.rs`, `native/windows/src/background.rs`, `native/linux/src/input.rs` | M13 |
| B-R7 | The Windows end-to-end capture test crashed once with `STATUS_ACCESS_VIOLATION` after grabbing its frame (CI on `main`, 2026-12-21, commit `919aff9`). It passed on rerun and on the same commit on its temporary branch. Most likely the capture backend's cleanup; not reproduced yet. | `native/windows/tests/e2e_windows.rs` (`full_screen_capture_sends_the_primary_display`), `native/windows/src/frame.rs` | M13 |

## Maintainability

| ID | Item | Where | Plan |
|---|---|---|---|
| A-01 | `Brain` holds about 50 mutable attributes; `_turn`, `_run` and `_dispatch` are 150–220 lines each. | `agent/runtime.py` | T4.1, T4.2 |
| A-07 | `AppState` has 52 published properties with side-effecting setters. | `SkyDiveApp/State/AppState.swift` | M10 |
| A-08 | Swift targets compile in Swift 5 mode, so strict concurrency checking is off. | `macos/Package.swift` | M10 |
| T-01 | Outside the gated packages, mypy reports 117 errors (report-only): `control` 41, `interfaces` 31, `live` 16, `perception` 11, the rest 18. | `engine/skydive` | Widen the T4.5 gate package by package (unscheduled) |
| P-04 | On Windows and Linux, `skydive run` cannot read the app in front in the form clients report it, so the per-app policy does not apply there (it warns at start). | `interfaces/commands/run.py`, `policy/never_touch.py` | Add foreground-app readers for those hosts, matching the names their clients report |
| P-05 | Measured false positives on benign tasks (T5.9): the name floor asks for "Reply" (opens a draft) and "Remove filter" (a filter chip), and the 48-character egress threshold asks for a long maps share link. | `policy/gate.py`, `policy/categories.py`, `tools/bench/policy_fp.py` | Tune with the corpus; keep fail-closed |
| P-06 | Not metered: the Decisions API (`openai:`, `jev:openrouter:`) and System One (`jev:`, `nemotron`) deciders, whose replies carry no token counts the code reads, and speech-to-text. A Live session is checked against the cap only when it starts. | `models/costs.py`, `models/deciders/`, `live/agent.py` | Read their usage once a documented reply shape is at hand; stop Live at the cap |
| P-08 | The Windows and Linux clients do not declare `never_touch` (no black-out or refusal of listed apps), so the brain refuses their whole-screen sessions while the list is set; they also cannot share all displays in one frame. | `native/windows/src/`, `native/linux/src/`, `native/core/src/session.rs` | Port the macOS black-out, hit test and composition (M13) |
| P-09 | Set-of-mark badges at the default size are hard for Apple Vision to read back (0–36% on FixtureApp, 33–80% at 22 px; T7.6). Vision is a weak stand-in for a vision model, so the default was not changed. | `perception/marks.py`, `tools/bench/grounding.py` | Measure with real model runs, then set the size (marks stay off by default) |
| P-10 | Text recognition runs only on a macOS brain host (Apple Vision). A Windows or Linux brain gets no text rows. | `perception/ocr.py` | Add Windows.Media.Ocr behind the same reader protocol |
| P-11 | No frames recorded from real sessions are in the repository: the grounding benchmark uses FixtureApp's own rendering and synthetic frames and tables. | `tools/bench/grounding.py` | Record redacted FixtureApp sessions with the app's consent flow and add them |
| P-12 | Never-touch apps and Share all displays have no list editor in the app yet: `never_touch` is set in the config file; Share all displays is one toggle. | `SkyDiveApp/Settings/SettingsView.swift` | M10 (settings) |
| P-13 | At a small row budget, ranking can push out a row the request names with another word (budget 20: 82% kept against 100% for the client's order in the toolbar layout; T7.6). At the default budget of 80 it kept every such row. | `perception/ranking.py` | Keep the budget at 80 or more; add synonyms if smaller budgets are wanted |
| P-14 | The pre-send recipient check sees only element rows (To, Cc, Bcc, Recipient fields and "Chat with" headers): the protocol carries no window title, and a chat app that shows the contact only as plain text in its header gets "unsure", not a match. Recipient phrases are English (and Spanish "para" fields). | `policy/recipient.py`, spec | Add the focused window's title to `client.state`; more header patterns from real apps |
| P-15 | Receipts are in the run log and printed by `skydive run`, and the task list shows each ending, but the app has no receipt view or export yet. | `SkyDiveApp/MenuBar/HistoryView.swift` | M10 (receipts view, #144) |
| P-16 | `act_min_confidence`, `context_tokens` and `compact_at` are set in the config file only; the app has no setting for them. | `SkyDiveApp/Settings` | M10 (settings) |
| P-17 | Ask-when-unsure applies only to "this"/"that" resolved by the decider at the start of a task; the pointer lane reports no confidence. Lines assessed in the same streamed batch can each ask once. | `agent/observer.py`, `pointer/` | Report a confidence from the pointer lane |
| P-18 | Compaction's sizes are estimates (text / 4, image pixels / 750); no adapter declares its window yet, so the window comes from `context_tokens` or the cached OpenRouter catalog. | `agent/compaction.py`, `models/providers` | Declare `context_tokens` in each adapter; use the provider's reported tokens to calibrate |
| P-19 | Hands-free, dictation, spoken confirmation answers and streamed transcripts are in the macOS app only; the Windows and Linux clients declare none of these capabilities. | `native/` | M13 (parity) |
| P-20 | Spoken yes/no, dictation punctuation and the hands-free wake word cover English and Spanish only. | `voice/utterance.py`, `voice/dictation.py`, `gateway/handsfree.py` | Add languages as the speech language setting grows |
| P-21 | Barge-in's level (about -20 dBFS held 250 ms) and the hands-free quiet timer were tested with synthetic levels and fake audio, not on real microphones and speakers. | `SkyDiveCore/Speech/BargeIn.swift` | Tune on hardware; consider echo cancellation (voice processing) for barge-in |
| P-22 | Streaming speech-to-text streams only the text of a finished recording (OpenAI `stream=true`); recognition does not start before release. Streaming the audio (OpenAI Realtime transcription) is not implemented. | `voice/stt.py` | A realtime transcription backend behind the same STT protocol |
| P-23 | Only the menu-bar popover's fixed text is translated (Spanish, French), and the translations were written for SkyDive without a native speaker's review. Settings, onboarding, the overlay and strings built with values are English. | `SkyDiveCore/Localization/Strings.swift` | Native review; extend coverage; a String Catalog once the app has an Xcode-built bundle (D-025) |
| P-24 | Only SkyDiveCore builds in Swift 6 language mode; SkyDiveDesktop and SkyDiveApp stay in Swift 5 mode, and AppState is not split into feature stores. | `macos/Package.swift`, `SkyDiveApp/State/AppState.swift` | Convert module by module; split AppState with view tests |
| P-25 | Receipts carry no before and after pictures (#144): frames are not kept. | `agent/receipt.py` | Keep two downscaled frames locally, with the run log's retention |
| P-26 | Recording by demonstration (#139) is not built: it needs a recorder of the user's clicks and keys in the app and a routines screen; the brain slice of upstream #745 was not imported. | `macos/`, `storage/routines.py` | With an app routines screen |
| P-27 | macOS Shortcuts actions (#155, #678) are blocked: Shortcuts finds App Intents through metadata Xcode extracts at build time, and the app is built with SwiftPM. | `macos/Package.swift` | An Xcode project for the app, or Xcode's metadata step in bundle.sh |
| P-28 | The app has no routines or schedules screen: routines and scheduled runs work through the protocol (other clients), and the brain enforces the scheduled-run rules. | `SkyDiveApp/` | M10-style settings pane for routines and schedules |
| P-29 | External MCP tools are for the planner only, not Live mode (#474); a `use` line's JSON arguments are kept in the run log as written (typed text masking covers `type` lines only). | `agent/external_tools.py`, `system/telemetry.py` | Live tools behind the same gate; mask tool arguments in logs |
| P-30 | The request queue does not survive a brain restart and cannot be reordered by drag (#142). | `gateway/session.py`, `PopoverView.swift` | Persist paused; drag to reorder |
| P-07 | Native tool calls are offered only by the OpenAI-compatible family (Vercel, OpenRouter, user presets with tools = true). Anthropic, Gemini and OpenAI Responses take lines only. | `models/providers/anthropic.py`, `gemini.py`, `openai_responses.py` | Add their tool-call streams, then declare native_tools |
