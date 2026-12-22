# Engineering backlog

Open security, correctness and maintainability items, with the code they concern. IDs are referenced by the
[roadmap](roadmap.md), the [implementation plan](implementation-plan.md) and commit messages. Closed items are in
[progress.md](progress.md).

## Security

| ID | Item | Where | Plan |
|---|---|---|---|
| S-05 | The release installer checks a same-origin checksum, then clears quarantine. The updater ships no signing key. | `tools/install/release-install.sh`, `system/update_keys.json` | T2.11, M14 |
| S-11 | Update rollback copies an unverified path. The DMG is not re-hashed before mount. The test feed is honoured in production builds. | `SkyDiveCore/Updates/UpdateInstall.swift`, `system/updates.py` | M14 |
| S-16 | The macOS client will type into password fields through Accessibility. (The Linux client no longer reads terminal text.) | `SkyDiveDesktop/Input/Executor.swift` | M5 |
| S-17 | `pillow==13.0.0` has CVE-2026-137940 (ImageMath divide crash on a crafted TIFF); no fixed release yet. The audit ignores this one id (D-019). | `pyproject.toml`, `tools/release/brain-lock.txt`, `Makefile` (`AUDIT_IGNORE`) | Bump pillow and drop the ignore when a fix ships |

## Correctness

| ID | Item | Where | Plan |
|---|---|---|---|
| B-M9 | Background `type` on macOS reports success when its key-event fallback delivered nothing. Upstream #250 (@giampaolocasolla) verifies delivery by reading the field back, and fails with `type_unverified` when the field cannot be read. Decide first whether an unreadable field (common in Electron apps) should fail or only warn, and how the brain recovers from the new errors; then test against real apps. | `SkyDiveDesktop/Input/Executor.swift`, `gateway/wire.py` | M10 |
| B-R5 | The Windows and Linux clients have no overlay: `point` and the v1 ink lines show nothing. The brain now tells the planner so after the first one (observed via `noop`), but the user still gets words, not a pointer. | `native/core/src/lines.rs`, `native/windows/src/`, `native/linux/src/` | Draw them in each client (M13) |
| B-R9 | Windows background clicks on DPI-unaware windows use physical coordinates, so on a scaled display a click can land at the wrong offset. Needs a Windows machine with scaling to fix and test. | `native/windows/src/win/input.rs` | Convert through the target window's DPI context |
| P-31 | Never-touch app names the app sets reach the brain as `--never-touch` arguments, which `ps` shows to other processes of the same user (not secret, but they say which apps the user hides). | `SkyDiveCore/Brain/BrainTuning.swift`, `interfaces/cli.py` | Send them on stdin with the keys |
| B-R7 | The Windows end-to-end capture test crashed once with `STATUS_ACCESS_VIOLATION` after grabbing its frame (CI on `main`, 2026-12-21, commit `919aff9`). It passed on rerun and on the same commit on its temporary branch. Most likely the capture backend's cleanup; not reproduced yet. | `native/windows/tests/e2e_windows.rs` (`full_screen_capture_sends_the_primary_display`), `native/windows/src/frame.rs` | M13 |
| B-R8 | `private_background_demo_with_the_real_brain_stays_on_the_target` (real brain) timed out twice in 16 local runs on 2026-12-22, both the first run after Python files changed. Not reproduced since: 0 failures in 40 runs on `e91378a` (30 plain, 10 with every core busy, one with the bytecode caches deleted, 2.0-2.6 s each). Cause unknown. | `native/core/tests/brain_e2e.rs` | If it fails again, keep the brain's stderr and the client log of that run |

## Maintainability

| ID | Item | Where | Plan |
|---|---|---|---|
| A-01 | `Brain` holds about 50 mutable attributes; `_turn`, `_run` and `_dispatch` are 150–220 lines each. | `agent/runtime.py` | T4.1, T4.2 |
| A-07 | `AppState` has 52 published properties with side-effecting setters. | `SkyDiveApp/State/AppState.swift` | M10 |
| A-08 | Swift targets compile in Swift 5 mode, so strict concurrency checking is off. | `macos/Package.swift` | M10 |
| P-04 | On Windows and Linux, `skydive run` cannot read the app in front in the form clients report it, so the per-app policy does not apply there (it warns at start). | `interfaces/commands/run.py`, `policy/never_touch.py` | Add foreground-app readers for those hosts, matching the names their clients report |
| P-05 | Measured false positives on benign tasks (T5.9): the name floor asks for "Reply" (opens a draft) and "Remove filter" (a filter chip), and the 48-character egress threshold asks for a long maps share link. | `policy/gate.py`, `policy/categories.py`, `tools/bench/policy_fp.py` | Tune with the corpus; keep fail-closed |
| P-06 | Not metered: the Decisions API (`openai:`, `jev:openrouter:`) and System One (`jev:`, `nemotron`) deciders, whose replies carry no token counts the code reads, and speech-to-text. A Live session is checked against the cap only when it starts. | `models/costs.py`, `models/deciders/`, `live/agent.py` | Read their usage once a documented reply shape is at hand; stop Live at the cap |
| P-08 | The Windows and Linux clients do not declare `never_touch` (no black-out or refusal of listed apps), so the brain refuses their whole-screen sessions while the list is set; they also cannot share all displays in one frame. | `native/windows/src/`, `native/linux/src/`, `native/core/src/session.rs` | Port the macOS black-out, hit test and composition (M13) |
| P-09 | Set-of-mark badges at the default size are hard for Apple Vision to read back (0–36% on FixtureApp, 33–80% at 22 px; T7.6). Vision is a weak stand-in for a vision model, so the default was not changed. | `perception/marks.py`, `tools/bench/grounding.py` | Measure with real model runs, then set the size (marks stay off by default) |
| P-10 | Text recognition runs only on a macOS brain host (Apple Vision). A Windows or Linux brain gets no text rows. | `perception/ocr.py` | Add Windows.Media.Ocr behind the same reader protocol |
| P-11 | No frames recorded from real sessions are in the repository: the grounding benchmark uses FixtureApp's own rendering and synthetic frames and tables. | `tools/bench/grounding.py` | Record redacted FixtureApp sessions with the app's consent flow and add them |
| P-14 | The pre-send recipient check sees only element rows (To, Cc, Bcc, Recipient fields and "Chat with" headers): the protocol carries no window title, and a chat app that shows the contact only as plain text in its header gets "unsure", not a match. Recipient phrases are English (and Spanish "para" fields). | `policy/recipient.py`, spec | Add the focused window's title to `client.state`; more header patterns from real apps |
| P-17 | The pointer lane reports no confidence, so ask-when-unsure cannot apply to its lines: the dexter `actions` reply (protocol 106) carries x, y, button and scroll levels, a timing and a step status, no score. | `pointer/`, `agent/observer.py` | Use a confidence once the pointer protocol sends one |
| P-18 | Compaction's sizes are estimates (text / 4, image pixels / 750), now scaled by the ratio the provider reported on its last turn; no adapter declares its window yet, so the window comes from `context_tokens` or the cached OpenRouter catalog. | `agent/compaction.py`, `models/providers` | Declare `context_tokens` in each adapter, from each vendor's documented limits |
| P-19 | Hands-free, dictation, spoken confirmation answers and streamed transcripts are in the macOS app only; the Windows and Linux clients declare none of these capabilities. | `native/` | M13 (parity) |
| P-20 | Spoken yes/no, dictation punctuation and the hands-free wake word cover English and Spanish only. | `voice/utterance.py`, `voice/dictation.py`, `gateway/handsfree.py` | Add languages as the speech language setting grows |
| P-21 | Barge-in's level (about -20 dBFS held 250 ms) and the hands-free quiet timer were tested with synthetic levels and fake audio, not on real microphones and speakers. | `SkyDiveCore/Speech/BargeIn.swift` | Tune on hardware; consider echo cancellation (voice processing) for barge-in |
| P-22 | Streaming speech-to-text streams only the text of a finished recording (OpenAI `stream=true`); recognition does not start before release. Streaming the audio (OpenAI Realtime transcription) is not implemented. | `voice/stt.py` | A realtime transcription backend behind the same STT protocol |
| P-23 | Only the menu-bar popover's fixed text is translated (Spanish, French), and the translations were written for SkyDive without a native speaker's review. Settings, onboarding, the overlay and strings built with values are English. | `SkyDiveCore/Localization/Strings.swift` | Native review; extend coverage; a String Catalog once the app has an Xcode-built bundle (D-025) |
| P-24 | Only SkyDiveCore builds in Swift 6 language mode; SkyDiveDesktop and SkyDiveApp stay in Swift 5 mode, and AppState is not split into feature stores. | `macos/Package.swift`, `SkyDiveApp/State/AppState.swift` | Convert module by module; split AppState with view tests |
| P-25 | Receipts carry no before and after pictures (#144): frames are not kept. | `agent/receipt.py` | Keep two downscaled frames locally, with the run log's retention |
| P-26 | Recording by demonstration (#139) is not built: it needs a recorder of the user's clicks and keys in the app and a routines screen; the brain slice of upstream #745 was not imported. | `macos/`, `storage/routines.py` | With an app routines screen |
| P-27 | macOS Shortcuts actions (#155, #678) are blocked: Shortcuts finds App Intents through metadata Xcode extracts at build time, and the app is built with SwiftPM. | `macos/Package.swift` | An Xcode project for the app, or Xcode's metadata step in bundle.sh |
| P-30 | The request queue does not survive a brain restart and cannot be reordered by drag (#142). | `gateway/session.py`, `PopoverView.swift` | Persist paused; drag to reorder |
