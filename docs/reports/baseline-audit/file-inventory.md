# File and directory inventory

> **Baseline report.** Written on 2026-12-15 about the original code base (Freefall 0.2.0, commit `736c837`)
> before SkyDive's restructure. File paths use the original layout; [path-map.md](path-map.md) gives each file's
> current location. Status updates since then are in [../../project/progress.md](../../project/progress.md).

Generated from `git ls-files` at upstream commit `736c837`. The description column is each file's own leading docstring or comment, trimmed; blank means the file has none. Binary assets show no line count.

## `(root)` (8 files)

| File | Lines | Description |
|---|---:|---|
| `.env.example` | 23 |  |
| `.gitignore` | 17 |  |
| `CONTRIBUTING.md` | 83 | Contributing |
| `LICENSE` | 21 |  |
| `Makefile` | 262 |  |
| `README.md` | 500 | Install |
| `SECURITY.md` | 24 | Security |
| `pyproject.toml` | 147 |  |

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

## `app` (21 files)

| File | Lines | Description |
|---|---:|---|
| `app/.gitignore` | 5 |  |
| `app/Package.swift` | 82 | swift-tools-version: 6.0 Freefall macOS client. Builds with Command Line Tools only (no Xcode): swift build && swift test |
| `app/Resources/AppIcon.icns` |  |  |
| `app/Resources/Brain.entitlements` | 12 |  |
| `app/Resources/FixtureApp-Info.plist` | 28 |  |
| `app/Resources/FixtureApp.entitlements` | 8 |  |
| `app/Resources/Freefall-Info.plist` | 46 |  |
| `app/Resources/Freefall.entitlements` | 15 |  |
| `app/scripts/bench_pointer.py` | 157 | Pointer bench on FixtureApp: per-step latency and click accuracy. |
| `app/scripts/brain_ctl.py` | 53 | Talk to a running brain's owner-only control socket (stdlib only). |
| `app/scripts/bundle.sh` | 94 | Build Freefall.app and FixtureApp.app into app/build/. scripts/bundle.sh release build, ad-hoc signature FREEFALL_CONFIG=debug scripts/bundle.sh debug build (faster, smaller disk use) FREEFALL_SIGN_ID="Developer ID Ap... |
| `app/scripts/compare_ui.py` | 52 | Build side-by-side images: design mock (left) vs real Freefall capture (right). |
| `app/scripts/draw-shots.sh` | 13 | Screenshots of every drawing over FixtureApp, into .scratch/draw-shots. Offscreen only: FixtureApp renders its own window content (never shown) and freefall-client composites the drawings with ImageRenderer. No screen... |
| `app/scripts/e2e_background.sh` | 66 | End-to-end: real brain (fake provider) + freefall-client in background mode + FixtureApp. Types "Jev" into FixtureApp's search field and presses Search through the brain's command path, then reads the result back over... |
| `app/scripts/e2e_guide.sh` | 76 | Guide mode, end to end and dry: FixtureApp asks "where do I search", the scripted fake planner answers with a spoken line, a point at the search field's pixels and an acting click. Pass when the brain snapped the poin... |
| `app/scripts/e2e_update.sh` | 134 | Built-in updates end to end, all on this Mac (design: src/freefall/update.py): two ad-hoc signed stub apps (0.2.0 and 0.3.0) in .scratch/e2e-update, 0.3.0 in a DMG published on a fake GitHub on 127.0.0.1 with a signed... |
| `app/scripts/frame_guard.py` | 37 | Refuse to continue an E2E run when the brain's newest frame shows more than the target app. Needs PYTHONPATH=src (Pillow). |
| `app/scripts/local-identity.sh` | 69 | Print the SHA-1 of a stable, self-signed code signing identity for local builds, creating it on first use. Why: an ad-hoc signature changes with every build, and macOS ties Screen Recording, Accessibility, Input Monit... |
| `app/scripts/make_icon.swift` | 203 |  |
| `app/scripts/test.sh` | 22 | Run the Swift test suite. With full Xcode, plain `swift test` works. With Command Line Tools only, SwiftPM cannot locate swift-testing's Testing.framework for the test runner it synthesises, so plain `swift test` buil... |
| `app/scripts/ui-shots.sh` | 61 | Capture Freefall UI screenshots into ../.scratch/ui/, each cropped to a Freefall-owned window (the demo stage or an app window), never the desktop. scripts/ui-shots.sh [overlay\|windows\|all] Uses `freefall-client ove... |

## `app/Sources/FixtureApp` (1 files)

| File | Lines | Description |
|---|---:|---|
| `app/Sources/FixtureApp/main.swift` | 212 | FixtureApp: a tiny, deterministic target for Freefall's input tests. A search field, a Search button, a result label, and a Send button that asks for confirmation. Every control has an accessibility identifier so test... |

## `app/Sources/FreefallApp` (21 files)

| File | Lines | Description |
|---|---:|---|
| `app/Sources/FreefallApp/AppNotesModel.swift` | 61 | Settings > Privacy's per-app notes: runs the brain's `notes --json` with its own Python (the bundled one first), off the main thread, and keeps what it answered. The brain stores the notes; this only shows and edits t... |
| `app/Sources/FreefallApp/AppState.swift` | 1116 | One executed line and its six clocks (ms), for the popover and History. |
| `app/Sources/FreefallApp/ChatGPTPlanOption.swift` | 151 | "Use my ChatGPT plan" for Settings and onboarding. Off by default: it is on only while the provider is ChatGPT plan, which the user picks. |
| `app/Sources/FreefallApp/Components.swift` | 193 |  |
| `app/Sources/FreefallApp/HistoryView.swift` | 203 | History: tasks by day, each action with its six clocks (See, Send, Think, Act, App, Check). 780 x 520. |
| `app/Sources/FreefallApp/OnboardingAgentStep.swift` | 303 | Where a pasted key is: not checked yet, being checked, or the answer. |
| `app/Sources/FreefallApp/OnboardingArt.swift` | 230 | Decorative art for the onboarding sky band. All of it is hidden from VoiceOver; every fact it shows is also in text. |
| `app/Sources/FreefallApp/OnboardingRender.swift` | 148 | `FreefallApp --render-onboarding DIR`: every onboarding screen to PNG with SwiftUI's ImageRenderer, light and dark, at 2x. Needs no visible screen, no window server capture, no brain, no microphone. A throwaway Keycha... |
| `app/Sources/FreefallApp/OnboardingStyle.swift` | 306 | Onboarding look: big type, few colours, every text pair at least WCAG AA (4.5:1) in light and dark. The colours are hex pairs so the contrast test can check the exact values drawn. |
| `app/Sources/FreefallApp/OnboardingView.swift` | 659 | First run: three steps (Agent, Permissions, Voice), then an optional practice run. FreefallCore `OnboardingFlow` holds the order and the gates. 720 x 700, hidden title bar. The agent page and the voice page live in On... |
| `app/Sources/FreefallApp/OnboardingVoiceStep.swift` | 191 | Step 3, Voice: the talk shortcut, then speech to text. The on-device models are the installer from Settings > Voice (`SpeechModels`): size, installed state, the recommended default, download progress and Cancel. Nothi... |
| `app/Sources/FreefallApp/PopoverView.swift` | 340 | Menu-bar popover: ask, pick a mode, watch the steps. Width 360. |
| `app/Sources/FreefallApp/SelfTest.swift` | 152 | `Freefall --self-test DIR`: proves this copy of the app works on this Mac, the way a first launch would, without touching the user's setup. It walks the onboarding to the model page, picks the Demo model the way the "... |
| `app/Sources/FreefallApp/SettingsView.swift` | 551 | Settings: 700 x 520, sidebar + grouped forms. |
| `app/Sources/FreefallApp/ShareView.swift` | 74 | The one plain screen shown once before any frame is sent: what Freefall sends, and to whom, with a way to switch to Private mode. |
| `app/Sources/FreefallApp/ShortcutRecorder.swift` | 61 | Shows a shortcut and records a new one: press Change, then the keys. Esc cancels. A shortcut macOS already uses is refused with the reason; a soft conflict (input source switching) is kept with a warning. |
| `app/Sources/FreefallApp/Shots.swift` | 128 | `FreefallApp --shot NAME`: render one window with sample data so the design can be checked against the mock. No brain, no microphone, no prompts. |
| `app/Sources/FreefallApp/SpeechModel.swift` | 181 | The on-device speech models: asks the brain's `speech-model` command to check, download or remove them, one at a time, and follows its output. The states live in `SpeechInstall` (FreefallCore), which is tested. Used b... |
| `app/Sources/FreefallApp/UpdateController.swift` | 311 | "Check for Updates..." and the opt-in daily check (design: src/freefall/update.py). Flow: check (one GET, in the brain), then "Freefall X is available (you have Y). Download?", download with progress in the menu (the... |
| `app/Sources/FreefallApp/ViewState.swift` | 8 | SwiftUI's `State` property wrapper under a name that is not a macro. From the macOS 27 SDK on, `@State` resolves to the `State()` macro, whose plugin (SwiftUIMacros) ships with Xcode but not with the Command Line Tool... |
| `app/Sources/FreefallApp/main.swift` | 437 | Freefall: menu-bar app. The Drop lives on screen; this shell is the quiet utility around it (popover, onboarding, settings, history). Freefall.app normal launch FreefallApp --shot popover\|onboarding\|settings\|histor... |

## `app/Sources/FreefallClient` (31 files)

| File | Lines | Description |
|---|---:|---|
| `app/Sources/FreefallClient/AX.swift` | 225 | Thin, fail-soft wrapper over the Accessibility API. Every call returns nil or false instead of throwing, so the executor can fall back to events. |
| `app/Sources/FreefallClient/Audio.swift` | 183 | Converts any PCM buffer to 24 kHz mono 16-bit little-endian samples. |
| `app/Sources/FreefallClient/BrainConnection.swift` | 87 | One WebSocket to the brain (`/v1/session`). Text frames are JSON envelopes, binary frames are media. Callbacks arrive on the main queue. |
| `app/Sources/FreefallClient/BrainProcess.swift` | 187 | Starts the local brain when nothing listens on the brain port, and stops it when the app quits. Keys come in as environment variables for the child only (never arguments, files, logs or the WebSocket), and are read fr... |
| `app/Sources/FreefallClient/Capture.swift` | 475 | One encoded screen frame, ready for the wire. |
| `app/Sources/FreefallClient/ClientSession.swift` | 1146 |  |
| `app/Sources/FreefallClient/Companion.swift` | 136 | MARK: - Copy the answer Where Copy writes. The app uses the general pasteboard; tests use a fake. |
| `app/Sources/FreefallClient/Displays.swift` | 53 |  |
| `app/Sources/FreefallClient/Elements.swift` | 34 | Reads the target app's element table (`ax.elements`) with the same walk `ax.query` uses (`AXSearch`), and re-reads one element before acting. Privacy: only the app the capture is bound to (pid plus start time) is read... |
| `app/Sources/FreefallClient/EventPoster.swift` | 157 | Where OS events go. |
| `app/Sources/FreefallClient/Executor.swift` | 871 | What happened when one command ran. |
| `app/Sources/FreefallClient/FrameGate.swift` | 58 | Cheap change detection for screen frames: a dense 256 x 160 luma sample grid per frame (one point every ~5 px of a 1280 px frame); a frame counts as changed when any point moves by more than `threshold`. Returns the c... |
| `app/Sources/FreefallClient/InputTap.swift` | 109 | Listen-only CGEventTap: tells the session when the user touches the mouse or keyboard (stop, NACK) and when Esc is pressed twice (stop everything). It never modifies or blocks events. Events Freefall posts carry `Free... |
| `app/Sources/FreefallClient/KeyboardLayout.swift` | 195 |  |
| `app/Sources/FreefallClient/KeychainDraft.swift` | 34 | Editable state for a credential form. The submitted text is retained until the Keychain accepts the replacement. |
| `app/Sources/FreefallClient/KeychainWrite.swift` | 60 |  |
| `app/Sources/FreefallClient/LiveSupport.swift` | 187 | Answers `ax.query`: the actionable elements of the target app (or, only in a session without a target, the frontmost app) with their frames in screenshot pixels. The brain matches spoken targets ("the search field", "... |
| `app/Sources/FreefallClient/OwnWindows.swift` | 55 | Freefall's own windows as the drive-mode click check sees them. AppKit state lives on the main thread, but commands run on the input queue, and `ClientSession.halt` waits on that queue from main, so the check cannot a... |
| `app/Sources/FreefallClient/PermissionAdvance.swift` | 9 | A delayed transition belongs to the permission page which scheduled it. |
| `app/Sources/FreefallClient/ProcessIdentity+Darwin.swift` | 15 |  |
| `app/Sources/FreefallClient/Speech.swift` | 256 | Spoken replies: every `say` line is spoken as it arrives. The default engine is the on-device voice (AVSpeechSynthesizer): no key, no network. The optional cloud voice uses the OpenAI key the app already keeps for the... |
| `app/Sources/FreefallClient/UI/BuddyModel.swift` | 369 | State of the companion and everything around it (label pill, bubble, confirmation pill, ink). Positions are Quartz global points. Advanced at 60 Hz by `OverlayController`; views read `pose` and the published fields. |
| `app/Sources/FreefallClient/UI/BuddyViews.swift` | 310 | The Drop: a circle (r 9, centre 16,16 in a 28 pt box) with a tangent point at (3, 3), which is the hotspot. |
| `app/Sources/FreefallClient/UI/DemoStage.swift` | 110 | A self-contained backdrop for overlay demos and screenshots: an Altitude sky with a small search card, so captures never include the user's own windows. Used by `freefall-client overlay-demo` and the app's onboarding... |
| `app/Sources/FreefallClient/UI/DrawLayer.swift` | 522 | Sizes shared by the renderer and the click test, so a click lands on what is drawn. |
| `app/Sources/FreefallClient/UI/DrawOverlay.swift` | 513 | Every drawing on screen (docs/draw.md). Main thread only. |
| `app/Sources/FreefallClient/UI/DrawShots.swift` | 138 | Offscreen pictures of the drawing layer, for tests and the screenshot tool (`freefall-client draw-shots`). Nothing on screen is read: the background is a picture of FixtureApp that FixtureApp rendered itself. A plain... |
| `app/Sources/FreefallClient/UI/Flight.swift` | 71 | The Drop's flight from S to T: a quadratic Bezier that always arcs over (up the screen) to the target of an action. Coordinates are Quartz global points (Y down). Pure math, unit tested. |
| `app/Sources/FreefallClient/UI/Overlay.swift` | 286 | Transparent panel covering one screen at screen-saver level. Click-through everywhere except over a pill (stop, cancel, now): `OverlayController` turns mouse events on only while the pointer is over one. Never activat... |
| `app/Sources/FreefallClient/UI/Theme.swift` | 190 | Freefall design tokens. Every colour, font, radius, spring and timing used by the overlay and the app comes from here. |
| `app/Sources/FreefallClient/UI/ViewState.swift` | 8 | SwiftUI's `State` property wrapper under a name that is not a macro. From the macOS 27 SDK on, `@State` resolves to the `State()` macro, whose plugin (SwiftUIMacros) ships with Xcode but not with the Command Line Tool... |

## `app/Sources/FreefallCore` (29 files)

| File | Lines | Description |
|---|---:|---|
| `app/Sources/FreefallCore/AgentAccounts.swift` | 296 | "Signed in on this Mac": which agent CLIs are installed and signed in, found by running each CLI's own status command. Onboarding shows these first, so a user with a plan already set up does not paste a key. Same boun... |
| `app/Sources/FreefallCore/AppNotes.swift` | 61 | Per-app notes (public issue #143): instructions the model follows in one app only. The brain keeps them (its `notes` command, src/freefall/app_notes.py); Settings > Privacy lists, adds and removes them through that co... |
| `app/Sources/FreefallCore/BrainLaunch.swift` | 324 | Pure logic for starting the local brain from the app: which provider spec, which keys, which command, and what to tell the user when it fails. The process itself lives in FreefallClient/BrainProcess.swift. |
| `app/Sources/FreefallCore/CapturePlan.swift` | 183 | The capture setting. `screen` (the default) streams the whole display the user works on, every window, like other screen agents. `app` is Private mode: only the target app's windows, fail-closed, masked, first frame c... |
| `app/Sources/FreefallCore/ChatGPTPlan.swift` | 126 | "Use my ChatGPT plan": the brain plans through the Codex CLI the user installed and signed in with (`codex login`). Pure logic here, so it is testable: where to look for `codex`, and how to read `codex login status`.... |
| `app/Sources/FreefallCore/CommandBox.swift` | 52 | Where the command box (the popover with the ask field) opens. On a MacBook with a camera notch and a full menu bar, macOS can put the Freefall icon behind the notch or drop it, and then the popover has nothing to hang... |
| `app/Sources/FreefallCore/Commands.swift` | 488 | Line-command grammar, mirror of `freefall/commands.py`. move X Y click X Y [left\|right\|middle] [xN] double X Y drag X1 Y1 X2 Y2 scroll X Y DX DY type "text" press KEY[+KEY] hold KEY \| release KEY wait MS hold mouse... |
| `app/Sources/FreefallCore/Companion.swift` | 152 | Companion settings: shortcuts, microphone, memory. Stored as one JSON value in UserDefaults so a new field never breaks older saved settings. Launch at login is not stored here: SMAppService is the source of truth. |
| `app/Sources/FreefallCore/Disclosure.swift` | 261 | What Freefall tells people about the data it sends, and to whom. Pure, so the wording is tested and the same in onboarding, the popover and the menu bar. |
| `app/Sources/FreefallCore/Draw.swift` | 372 | Draw lines (docs/draw.md), mirror of `freefall/draw.py`: shapes, ink and the answer card on the overlay. They never act. box X Y W H ["label"] \| box #N circle X Y R \| circle #N ellipse X Y W H \| ellipse #N line X1... |
| `app/Sources/FreefallCore/DrawGeometry.swift` | 547 | Pure geometry and state for drawings (docs/draw.md). Global coordinates are Quartz points: origin at the main display's top-left, Y down, secondary displays at their bounds origin (may be negative). Unit tested. Where... |
| `app/Sources/FreefallCore/ElementContext.swift` | 53 | What the brain's safety gate reads around an element besides its own name: the dialog it sits in and, for an element with no name, its nearest named ancestor. Pure rules, so they are testable without the Accessibility... |
| `app/Sources/FreefallCore/ElementTable.swift` | 121 | What the client remembers about an element when it lists it in an `ax.elements` table, and reads again right before acting on it. Pure value, so the stale check is testable without the Accessibility API. |
| `app/Sources/FreefallCore/EventPlan.swift` | 213 | One OS input event. Pure value, so dry-run, tests and live backends see exactly the same plan. Mirrors `act/events.py`. |
| `app/Sources/FreefallCore/JSONValue.swift` | 82 | A small dynamic JSON value, used for event payloads whose shape the brain may extend. Typed accessors keep call sites short. |
| `app/Sources/FreefallCore/KeyCheck.swift` | 140 | Checks a pasted API key before it is saved to the Keychain: one free request that lists models or describes the key. No screenshot, no prompt, nothing billed. The request goes where the brain will send that key: the c... |
| `app/Sources/FreefallCore/Keys.swift` | 84 | Key names -> macOS virtual key codes (ANSI layout) and modifier flags. Mirrors `freefall/act/keys.py`. |
| `app/Sources/FreefallCore/Mapping.swift` | 72 | A display in Quartz global points: origin at the main display's top-left, Y down, secondary displays offset by their bounds origin (can be negative). |
| `app/Sources/FreefallCore/MediaFrame.swift` | 51 | Binary media frame: `[1 byte kind][8 bytes float64 ts][4 bytes uint32 seq][payload]`. Header fields are big-endian (network order, Python `struct.pack(">BdI", ...)`). PCM16 audio samples inside the payload stay little... |
| `app/Sources/FreefallCore/Memory.swift` | 164 | A small local memory of the user's recent tasks and stated preferences. Stored only in `~/.freefall/memory.json` (folder 0700, file 0600). It leaves the Mac only inside the planner prompt sent to the model the user ch... |
| `app/Sources/FreefallCore/ModelChoice.swift` | 72 | Pure logic for "is the selected model able to do real work, and if not, what do we tell the user and what do we offer". The Demo model plans and never acts; a user who lands on it (or on a provider with no key) must b... |
| `app/Sources/FreefallCore/Onboarding.swift` | 221 | The first-run flow as a pure state machine, so its gates are tested. Three steps on screen (Agent, Permissions, Voice), then an optional practice run. The Agent tab has two pages: pick the agent, then what is sent and... |
| `app/Sources/FreefallCore/OpenTarget.swift` | 82 | An app, plain folder, web link or mail draft. Pure: the file system is injected, so tests need no real apps. Paths resolve only to existing plain folders (never a file, a package or a program); names resolve to a well... |
| `app/Sources/FreefallCore/Protocol.swift` | 692 | Client <-> brain wire contract (protocol v1). |
| `app/Sources/FreefallCore/Safety.swift` | 246 | Monotonic session clock in seconds; starts at 0 on `session.create`. |
| `app/Sources/FreefallCore/Shortcuts.swift` | 304 | A global keyboard shortcut: one key plus modifiers. Pure, so the rules (defaults, display, conflicts) are tested without registering anything. |
| `app/Sources/FreefallCore/SpeechInstall.swift` | 84 |  |
| `app/Sources/FreefallCore/UpdateCheck.swift` | 271 | Built-in updates, the app's half of the check (design: src/freefall/update.py). The network, the signed manifest and the SHA-256 live in the brain (`freefall/update.py`); the app runs it as `python -I -m freefall.cli... |
| `app/Sources/FreefallCore/UpdateInstall.swift` | 404 | Built-in updates, the install half (design: src/freefall/update.py): stage the verified DMG's app next to the running one, check its code signature, swap the bundle keeping the old one, and go back if the new brain fa... |

## `app/Sources/freefall-client` (6 files)

| File | Lines | Description |
|---|---:|---|
| `app/Sources/freefall-client/Connect.swift` | 143 | `freefall-client connect`: the full client stack without the menu-bar UI. |
| `app/Sources/freefall-client/DrawShotsCommand.swift` | 127 | `freefall-client draw-shots --fixture PATH [--fixture-dark PATH] --out DIR` Screenshots of every drawing over FixtureApp, rendered offscreen with ImageRenderer: the background is FixtureApp's own render (`FixtureApp -... |
| `app/Sources/freefall-client/OverlayDemo.swift` | 130 | `freefall-client overlay-demo [--state listening\|thinking\|working\|waiting\|paused\|error\|done\|all] [--seconds N] [--sheet] [--theme light\|dark] [--frame-file PATH]` Shows the real overlay over its own stage wind... |
| `app/Sources/freefall-client/Probe.swift` | 155 | Local, brain-free commands: read the AX tree, locate elements, run lines. |
| `app/Sources/freefall-client/Update.swift` | 122 | `freefall-client update ...`: the app's updater without the UI, for app/scripts/e2e_update.sh. Same code path as "Check for Updates…" (UpdateCheck + UpdateInstaller); the two dialogs are stood in for by `--confirm dow... |
| `app/Sources/freefall-client/main.swift` | 137 | freefall-client: headless Freefall client. Same stack as the app, no menu-bar UI. freefall-client connect [--brain URL] [--mode background\|dry-run\|drive\|guide] [--target-app NAME] [--capture screen\|app] [--confirm... |

## `app/Tests/FreefallAppTests` (9 files)

| File | Lines | Description |
|---|---:|---|
| `app/Tests/FreefallAppTests/HistoryViewTests.swift` | 24 |  |
| `app/Tests/FreefallAppTests/LiveReconnectFailureTests.swift` | 43 |  |
| `app/Tests/FreefallAppTests/MenuBarActivityTests.swift` | 32 |  |
| `app/Tests/FreefallAppTests/OnboardingAccessibilityTests.swift` | 146 |  |
| `app/Tests/FreefallAppTests/OnboardingModelChangeTests.swift` | 104 |  |
| `app/Tests/FreefallAppTests/ShotsSettingsTests.swift` | 33 |  |
| `app/Tests/FreefallAppTests/SpeechModelsTests.swift` | 75 |  |
| `app/Tests/FreefallAppTests/TaskBookTests.swift` | 98 |  |
| `app/Tests/FreefallAppTests/UpdateSettingsTests.swift` | 39 |  |

## `app/Tests/FreefallClientTests` (19 files)

| File | Lines | Description |
|---|---:|---|
| `app/Tests/FreefallClientTests/AXSearchTests.swift` | 55 |  |
| `app/Tests/FreefallClientTests/BackgroundSelectAllTests.swift` | 126 |  |
| `app/Tests/FreefallClientTests/BrainProcessTests.swift` | 238 |  |
| `app/Tests/FreefallClientTests/CaptureStartTests.swift` | 62 |  |
| `app/Tests/FreefallClientTests/ClientTests.swift` | 930 |  |
| `app/Tests/FreefallClientTests/CompanionClientTests.swift` | 193 |  |
| `app/Tests/FreefallClientTests/DrawClientTests.swift` | 226 |  |
| `app/Tests/FreefallClientTests/FlightDispatchTests.swift` | 266 |  |
| `app/Tests/FreefallClientTests/FrameGateDriftTests.swift` | 17 |  |
| `app/Tests/FreefallClientTests/GuideEndToEndTests.swift` | 188 |  |
| `app/Tests/FreefallClientTests/GuideTests.swift` | 306 |  |
| `app/Tests/FreefallClientTests/InstantClientTests.swift` | 244 |  |
| `app/Tests/FreefallClientTests/KeychainDraftTests.swift` | 33 |  |
| `app/Tests/FreefallClientTests/KeysEndToEndTests.swift` | 118 |  |
| `app/Tests/FreefallClientTests/MaskTests.swift` | 135 |  |
| `app/Tests/FreefallClientTests/PermissionAdvanceTests.swift` | 23 |  |
| `app/Tests/FreefallClientTests/PlanningTakeoverTests.swift` | 63 |  |
| `app/Tests/FreefallClientTests/ProcessIdentityTests.swift` | 24 |  |
| `app/Tests/FreefallClientTests/SpokenReplyTests.swift` | 61 |  |

## `app/Tests/FreefallCoreTests` (28 files)

| File | Lines | Description |
|---|---:|---|
| `app/Tests/FreefallCoreTests/AgentAccountsTests.swift` | 161 |  |
| `app/Tests/FreefallCoreTests/AppNotesTests.swift` | 64 |  |
| `app/Tests/FreefallCoreTests/BrainLaunchTests.swift` | 191 |  |
| `app/Tests/FreefallCoreTests/BrainURLTests.swift` | 13 |  |
| `app/Tests/FreefallCoreTests/CapturePlanTests.swift` | 173 |  |
| `app/Tests/FreefallCoreTests/ChatGPTPlanTests.swift` | 99 |  |
| `app/Tests/FreefallCoreTests/CommandBoxTests.swift` | 102 |  |
| `app/Tests/FreefallCoreTests/CompanionTests.swift` | 230 |  |
| `app/Tests/FreefallCoreTests/DisclosureTests.swift` | 276 |  |
| `app/Tests/FreefallCoreTests/DrawTests.swift` | 332 |  |
| `app/Tests/FreefallCoreTests/ElementContextTests.swift` | 50 |  |
| `app/Tests/FreefallCoreTests/ElementTableTests.swift` | 98 |  |
| `app/Tests/FreefallCoreTests/GuideParserTests.swift` | 82 |  |
| `app/Tests/FreefallCoreTests/KeyCheckTests.swift` | 113 | Credentials in a URL, written in pieces so the export leak scan does not read them as an email. |
| `app/Tests/FreefallCoreTests/LiveProtocolTests.swift` | 90 |  |
| `app/Tests/FreefallCoreTests/MappingAndPlanTests.swift` | 104 |  |
| `app/Tests/FreefallCoreTests/ModelChoiceTests.swift` | 71 |  |
| `app/Tests/FreefallCoreTests/OnboardingFlowTests.swift` | 186 |  |
| `app/Tests/FreefallCoreTests/OpenCommandTests.swift` | 54 |  |
| `app/Tests/FreefallCoreTests/ParserTests.swift` | 103 |  |
| `app/Tests/FreefallCoreTests/PointerToleranceTests.swift` | 122 |  |
| `app/Tests/FreefallCoreTests/ProtocolSpecTests.swift` | 101 |  |
| `app/Tests/FreefallCoreTests/ProtocolTests.swift` | 79 |  |
| `app/Tests/FreefallCoreTests/SafetyTests.swift` | 161 |  |
| `app/Tests/FreefallCoreTests/SpeechInstallTests.swift` | 77 |  |
| `app/Tests/FreefallCoreTests/SystemShortcutsTests.swift` | 150 |  |
| `app/Tests/FreefallCoreTests/UpdateCheckTests.swift` | 167 |  |
| `app/Tests/FreefallCoreTests/UpdateInstallTests.swift` | 310 |  |

## `assets` (13 files)

| File | Lines | Description |
|---|---:|---|
| `assets/freefall-app-confirm-light.png` |  |  |
| `assets/freefall-app-onboarding-light.png` |  |  |
| `assets/freefall-app-popover-dark.png` |  |  |
| `assets/freefall-app-popover-light.png` |  |  |
| `assets/freefall-app-states-dark.png` |  |  |
| `assets/freefall-feature-compare.png` |  |  |
| `assets/freefall-feature-how-it-works.png` |  |  |
| `assets/freefall-feature-modes.png` |  |  |
| `assets/freefall-hook-talk-small.gif` |  |  |
| `assets/freefall-logo-dark.png` |  |  |
| `assets/freefall-logo-light.png` |  |  |
| `assets/freefall-readme-hero-dark.png` |  |  |
| `assets/freefall-readme-hero-light.png` |  |  |

## `clients/.gitignore` (1 files)

| File | Lines | Description |
|---|---:|---|
| `clients/.gitignore` | 1 |  |

## `clients/Cargo.lock` (1 files)

| File | Lines | Description |
|---|---:|---|
| `clients/Cargo.lock` | 1579 |  |

## `clients/Cargo.toml` (1 files)

| File | Lines | Description |
|---|---:|---|
| `clients/Cargo.toml` | 27 | Freefall Windows and Linux clients (Rust). The macOS client is Swift (app/, later clients/macos/). Build and test from the repo root with `make test-clients`. Dependencies are pinned exactly here (`=x.y.z`) and every... |

## `clients/MONOREPO.md` (1 files)

| File | Lines | Description |
|---|---:|---|
| `clients/MONOREPO.md` | 122 | Freefall repository layout and the Windows and Linux clients |

## `clients/README.md` (1 files)

| File | Lines | Description |
|---|---:|---|
| `clients/README.md` | 82 | Freefall clients for Windows and Linux |

## `clients/core` (17 files)

| File | Lines | Description |
|---|---:|---|
| `clients/core/Cargo.toml` | 13 |  |
| `clients/core/fixtures/frame.jpg` |  |  |
| `clients/core/src/backend.rs` | 87 | The OS seams. Each client implements these for its platform; `fakes` implements them for tests on any OS. |
| `clients/core/src/fakes.rs` | 226 | Fake OS backends: a fixture frame, a scripted accessibility tree, an input recorder. They run on any OS and never touch the real screen, pointer or keyboard, so the whole client is testable on a Mac. |
| `clients/core/src/lib.rs` | 21 | Shared core of the Freefall Windows and Linux clients. Everything here is OS-neutral and runs on any machine: the wire protocol, the session, the command grammar and event planning, the safety and privacy rules, and f... |
| `clients/core/src/lines.rs` | 511 | The command lines the brain sends in `computer.commands`, the same grammar as the Python and Swift parsers: ```text move X Y click X Y [left\|right\|middle] [xN] double X Y drag X1 Y1 X2 Y2 scroll X Y DX DY type "text... |
| `clients/core/src/media.rs` | 64 | Binary media frames: `[1 byte kind][8 bytes float64 ts][4 bytes uint32 seq][payload]`, header big endian (struct `>BdI`, 13 bytes). |
| `clients/core/src/plan.rs` | 319 | Frame pixels to global points, and a parsed line to the OS-neutral events an input backend posts. Dry-run reports these as `observed.planned`. |
| `clients/core/src/privacy.rs` | 447 | What a client may capture and read. Two capture scopes. Full screen is the default: the display the user picked. Private mode binds the session to one app instance (pid plus process start time) and fails closed: frame... |
| `clients/core/src/protocol.rs` | 498 | Client <-> brain wire contract, v1. The source of truth is `protocol/freefall-protocol.v1.json`; `clients/core/tests/spec.rs` checks this file against it. |
| `clients/core/src/runner.rs` | 337 | The command line both client binaries share. ```text freefall-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..."] [--mode dry-run\|background\|drive] [--private NAME] [--seconds N] ``` Dry-run is th... |
| `clients/core/src/safety.rs` | 230 | Client-side safety: Esc twice stops everything, user input interrupts the agent, the session mode gates every command, and confirmations default to deny. Mirrors `KillSwitch` and `InputArbiter` in the Swift client. |
| `clients/core/src/session.rs` | 648 | One client session with the brain: send frames and element tables, run the brain's commands through the mode gate, answer confirmations and queries. Defaults are the safe ones: dry-run mode (plan, post nothing), full-... |
| `clients/core/src/transport.rs` | 145 | The WebSocket to the brain, and an in-memory pair for tests. The skeleton speaks plain `ws://` to a brain on this machine only (127.0.0.1, ::1 or localhost). A remote brain over `wss://` is a later, opt-in step. |
| `clients/core/tests/brain_e2e.rs` | 262 | The client against the real Python brain with the scripted fake model (`fake:demo`), over a loopback WebSocket. Fake OS backends: nothing on this machine is captured or touched. Runs when FREEFALL_PYTHON points at a P... |
| `clients/core/tests/session_fake.rs` | 759 | A whole client session against a scripted brain in memory, with the fake OS backends. Nothing on this machine is captured or touched. |
| `clients/core/tests/spec.rs` | 217 | The Rust protocol against protocol/freefall-protocol.v1.json: the same events in each direction, client payloads with only spec keys and every required key, and every brain example parses. |

## `clients/deny.toml` (1 files)

| File | Lines | Description |
|---|---:|---|
| `clients/deny.toml` | 46 | cargo-deny policy for the Rust clients (make ci-deps, CI job "security"). Advisories: any RustSec advisory, unmaintained or yanked crate fails. Licenses: permissive only. Sources: crates.io only, no git dependencies.... |

## `clients/linux` (25 files)

| File | Lines | Description |
|---|---:|---|
| `clients/linux/Cargo.toml` | 35 |  |
| `clients/linux/fixtures/gtk_fixture.py` | 93 | GTK 3 fixture app for the Linux end-to-end test (Xvfb, at-spi2-core). |
| `clients/linux/packaging/AppRun` | 45 |  |
| `clients/linux/packaging/build-appimage.sh` | 103 | Build Freefall-x86_64.AppImage: the Linux client plus the brain on a standalone CPython, in one file. Builds only; never uploads or publishes. clients/linux/packaging/build-appimage.sh [--no-pipewire] Linux x86_64 onl... |
| `clients/linux/packaging/freefall.desktop` | 8 |  |
| `clients/linux/packaging/freefall.svg` | 4 |  |
| `clients/linux/scripts/e2e.sh` | 95 | Linux end-to-end test of the real backends: Xvfb, a private session bus, at-spi2-core and two GTK fixture windows (the target, and another app stacked over it). Runs on Linux only (CI: ubuntu-latest). Nothing on a rea... |
| `clients/linux/src/atspi.rs` | 680 | AT-SPI accessibles to the core's normalized nodes, and the walk over one application's tree. The walk is pure over [`Source`]: the real source talks D-Bus (`atspi_dbus`, Linux only), tests use a scripted one. Rules it... |
| `clients/linux/src/atspi_dbus.rs` | 218 | The AT-SPI bus over zbus (Linux only): the registry's applications, the pid behind each connection, and per-object Accessible, Component, Text, Action and EditableText calls. The walk rules live in `atspi`. Never run... |
| `clients/linux/src/ax.rs` | 112 | The core's `Accessibility` over AT-SPI: read the bound target's tree, and act on its elements without the pointer (Action, Component.GrabFocus, EditableText). Generic over the D-Bus seam so it is tested on any OS. |
| `clients/linux/src/display.rs` | 83 | Which display server the session runs on, and which backends that means. |
| `clients/linux/src/input.rs` | 162 | Planned events to Linux input operations, and the background-mode rule. Background mode never touches the pointer or the keyboard: on Linux it acts only through AT-SPI on the bound target's elements (`press #N`, `type... |
| `clients/linux/src/keysyms.rs` | 140 | Key names (the brain's `press` grammar) to X keysyms, and pointer buttons to X button numbers and evdev codes. Pure, so it is tested on any OS. XTest (X11 drive mode) needs a keycode: the backend looks the keysym up i... |
| `clients/linux/src/lib.rs` | 336 | Freefall client for Linux. The session, protocol, safety and privacy rules come from `freefall-client-core`. This crate adds the Linux backends: - X11 ([`x11`]): full screen from the root window (the default); Private... |
| `clients/linux/src/main.rs` | 3 |  |
| `clients/linux/src/monitor.rs` | 237 | The user's input, watched without consuming it, for the core runner's `RunHooks.user_events`. X11: XInput2 raw events on the root window (every key, button and motion, whatever window has focus). Events from an XTest... |
| `clients/linux/src/pixels.rs` | 261 | Pixels: X11 ZPixmap (or PipeWire BGRx/RGBx) rows to RGB, a black canvas that only the target's windows are pasted on (Private mode), downscaling and JPEG. Pure, so it is tested on any OS. How one pixel is laid out in... |
| `clients/linux/src/portal.rs` | 126 | xdg-desktop-portal rules for Wayland, pure so they are tested on any OS. The D-Bus calls are in `portal_dbus` (Linux only). - ScreenCast: full screen is a monitor source; Private mode a window source, so the composito... |
| `clients/linux/src/portal_dbus.rs` | 528 | Wayland backends over xdg-desktop-portal (Linux only): ScreenCast capture (frames from PipeWire), RemoteDesktop input for drive mode, and the GlobalShortcuts stop shortcut. Never run on real Linux by its author: cross... |
| `clients/linux/src/proc.rs` | 75 | Process identity on Linux: a pid plus its start time from /proc, so a reused pid never passes as the bound target. |
| `clients/linux/src/pw.rs` | 228 | Frames of a portal ScreenCast stream from PipeWire (Linux, `pipewire` feature). The PipeWire loop runs on its own thread and keeps the newest frame; capture takes a copy when it needs one. Only shared-memory buffers i... |
| `clients/linux/src/target.rs` | 109 | `--private NAME` to one app instance (pid plus /proc start time). Candidates are the processes that own a top-level window (X11) or an AT-SPI application (both sessions). NAME matches the process name (/proc/PID/comm)... |
| `clients/linux/src/windows.rs` | 390 | Top-level windows as X11 lists them, and which of them a Private-mode frame may be built from. Pure: the X11 backend fills `X11Window` from `_NET_CLIENT_LIST_STACKING` (or the root's children without a window manager)... |
| `clients/linux/src/x11.rs` | 792 | X11 backends (Linux only): the window list, full-screen capture from the root window, Private-mode capture from the target's own window pixmaps (Composite), XTest input for drive mode and the XInput2 monitor. Never ru... |
| `clients/linux/tests/xvfb_e2e.rs` | 239 | The real Linux backends against Xvfb, at-spi2-core and two GTK fixture windows (one the target, one another app stacked over it). Run by `clients/linux/scripts/e2e.sh`, which starts all of that on a Linux machine (CI:... |

## `clients/rustfmt.toml` (1 files)

| File | Lines | Description |
|---|---:|---|
| `clients/rustfmt.toml` | 2 | cargo fmt (make fmt; make ci-lint checks it). Same line length as the Python code. |

## `clients/scripts` (1 files)

| File | Lines | Description |
|---|---:|---|
| `clients/scripts/fake_brain.py` | 33 | The real brain with the scripted fake model, for client tests. |

## `clients/windows` (23 files)

| File | Lines | Description |
|---|---:|---|
| `clients/windows/Cargo.toml` | 57 |  |
| `clients/windows/README.md` | 124 | Freefall for Windows |
| `clients/windows/packaging/Freefall.wxs` | 38 |  |
| `clients/windows/packaging/build-msi.ps1` | 123 |  |
| `clients/windows/packaging/freefall-brain.cmd` | 4 |  |
| `clients/windows/src/background.rs` | 273 | Background mode for raw lines (click X Y, type, press): window messages posted to the bound target only, pure. The user's pointer never moves and nothing goes to the foreground app: each message is posted to a window... |
| `clients/windows/src/bin/fixture.rs` | 179 | FixtureApp for Windows: the end-to-end test's target. A borderless window (no title bar, so its accessibility tree holds only these controls) with a Name field, a Password field holding a known secret, and a button. I... |
| `clients/windows/src/frame.rs` | 394 | Captured pixels to the frame that is sent, pure: D3D11 readback rows to a packed BGRA image, the full-screen crop, the Private-mode composite (only the target's own window captures on black, nothing else), downscaling... |
| `clients/windows/src/hooks.rs` | 141 | Low-level keyboard and mouse hook data to the core's user events, pure. The real monitor (`win::monitor`) installs WH_KEYBOARD_LL and WH_MOUSE_LL on a thread of its own, never swallows an event (always CallNextHookEx)... |
| `clients/windows/src/keys.rs` | 774 | Key names to Windows virtual-key codes, and planned events to SendInput records. Pure: no Win32 calls, so it is tested on any OS. Ported from the Windows port in the aievolutionpl/Voice-control-agent fork of Freefall,... |
| `clients/windows/src/lib.rs` | 125 | Freefall client for Windows. The session, protocol, safety and privacy rules come from `freefall-client-core`. This crate adds the Windows backends: - capture: Windows.Graphics.Capture. Full screen (the default): one... |
| `clients/windows/src/main.rs` | 3 |  |
| `clients/windows/src/uia.rs` | 481 | UI Automation elements to the core's normalized accessibility nodes. Pure: the real backend reads these fields with IUIAutomation (cached properties, a cache request scoped to the target's top-level windows) and hands... |
| `clients/windows/src/win/ax.rs` | 256 | UI Automation on the bound target only: ElementFromHandleBuildCache on each of the target's top-level windows with one cache request (control view, subtree), then `uia::to_ax`. Field values are read afterwards for pla... |
| `clients/windows/src/win/capture.rs` | 406 | Windows.Graphics.Capture. Full screen (the default): one capture item for the chosen monitor. Private mode (opt-in): one item per top-level window of the bound app instance, composited on black; no window means no fra... |
| `clients/windows/src/win/input.rs` | 306 | Input. Background mode: window messages posted to the bound target only (the window under the point, or the target's focused window), checked against the target's pid and start time; the pointer never moves. Drive mod... |
| `clients/windows/src/win/jpeg.rs` | 99 | JPEG encoding with the Windows Imaging Component: part of Windows, so no third-party encoder ships in the client. |
| `clients/windows/src/win/mod.rs` | 48 | The real Windows backends. Compiled on Windows only; every decision they make lives in the OS-neutral modules next to this one, tested on any OS. |
| `clients/windows/src/win/monitor.rs` | 145 | The user-input monitor: WH_KEYBOARD_LL and WH_MOUSE_LL on a thread of its own with a message loop. Every event is passed on (CallNextHookEx); a copy goes to the session through a channel, via [`crate::hooks`]. Esc twi... |
| `clients/windows/src/win/probe.rs` | 239 | Process identity (OpenProcess plus GetProcessTimes) and the top-level window list (EnumWindows, visible, not cloaked). The decisions are in [`crate::winlist`]; this only reads the raw values. |
| `clients/windows/src/winlist.rs` | 345 | Top-level windows and process identity, pure: the real backend reads the raw values with EnumWindows, GetWindowThreadProcessId, IsWindowVisible, IsIconic, DwmGetWindowAttribute (DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOU... |
| `clients/windows/tests/brain_platform.rs` | 87 | The Windows client against the real Python brain (fake model, fake OS backends, any OS): session.create says platform windows, so the brain plans ctrl, never cmd (the Windows key). Dry-run: nothing is posted. Runs whe... |
| `clients/windows/tests/e2e_windows.rs` | 424 | End to end on a real Windows desktop (the windows-latest runner): the real backends against the Win32 fixture app and the real brain with a scripted fake model. Private mode, background mode: the client reads the fixt... |

## `docs` (22 files)

| File | Lines | Description |
|---|---:|---|
| `docs/.nojekyll` | 0 |  |
| `docs/404.html` | 20 |  |
| `docs/assets/freefall-hook-talk-small.gif` |  |  |
| `docs/assets/freefall-logo-dark.png` |  |  |
| `docs/assets/freefall-logo-light.png` |  |  |
| `docs/best-openai-skydive-alternatives/index.html` | 197 |  |
| `docs/dee8404ce0aee35aaf893b67ccdd3dc5.txt` | 0 |  |
| `docs/favicon.svg` | 1 |  |
| `docs/freefall-vs-openai-skydive/index.html` | 161 |  |
| `docs/freefall-vs-opensky/index.html` | 153 |  |
| `docs/index.html` | 152 |  |
| `docs/install.sh` | 183 | Install Freefall, the open-source voice and screen agent, in one line: curl -fsSL https://walidboulanouar.github.io/freefall/install.sh \| sh macOS 14+: downloads Freefall-macOS.dmg from the latest release of https://... |
| `docs/llms.txt` | 51 |  |
| `docs/og.png` |  |  |
| `docs/openai-skydive-alternative-france-eu/index.html` | 147 |  |
| `docs/openai-skydive-alternative-linux/index.html` | 129 |  |
| `docs/openai-skydive-alternative-windows/index.html` | 129 |  |
| `docs/release-notes/v0.2.0.md` | 107 | Download and install |
| `docs/robots.txt` | 4 |  |
| `docs/sitemap.xml` | 8 |  |
| `docs/style.css` | 150 |  |
| `docs/what-leaves-your-computer/index.html` | 163 |  |

## `protocol` (2 files)

| File | Lines | Description |
|---|---:|---|
| `protocol/README.md` | 85 | Freefall protocol |
| `protocol/freefall-protocol.v1.json` | 531 |  |

## `scripts` (12 files)

| File | Lines | Description |
|---|---:|---|
| `scripts/bench_speed.py` | 742 | Speed benchmark: from the end of speech to what the user sees. |
| `scripts/brain-lock.txt` | 974 |  |
| `scripts/build_dmg.sh` | 146 | Build dist/Freefall.dmg: Freefall.app with its brain inside, for a Mac with no Command Line Tools, no Python and no clone (macOS 14+, Apple silicon). scripts/build_dmg.sh build, sign, and notarize when credentials are... |
| `scripts/check_dmg.sh` | 117 | Prove a Freefall.dmg works on this Mac without any outside Python: mount it read-only, run the app's own self-test from the mounted volume with a PATH that has no Homebrew, pyenv, uv or system Python, and check that t... |
| `scripts/ci/fill_cask.py` | 39 | Fill a Homebrew cask's `version` and `sha256` for a release. Stdlib only. |
| `scripts/ci/gate.py` | 209 | Small checks of the CI gate (make ci) that no off-the-shelf tool does. Stdlib only. |
| `scripts/ci/release_files.py` | 68 | Check the release folder before anything is attested or uploaded. Stdlib only. |
| `scripts/ci/requirements-tools.in` | 9 |  |
| `scripts/ci/requirements-tools.txt` | 728 |  |
| `scripts/ci/tools.sh` | 105 | Install the pinned tools the CI gate (make ci) runs, into .tools/ in this checkout. Nothing global, nothing unpinned: .tools/venv ruff, mypy, pip-audit, zizmor from scripts/ci/requirements-tools.txt (exact versions, e... |
| `scripts/dmg_brain.py` | 709 | Build helper for Freefall.dmg: the bundled brain, its signature, the notary plan. |
| `scripts/install.sh` | 105 | From a fresh clone to a working Freefall.app in one command. scripts/install.sh Python brain in .venv + Freefall.app (release build) scripts/install.sh --debug faster debug build of the app scripts/install.sh --brain... |

## `src/freefall/` (23 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/__init__.py` | 3 | Freefall: open-source, model-agnostic voice-and-screen computer-use agent for macOS and Windows. |
| `src/freefall/__main__.py` | 3 |  |
| `src/freefall/_win32.py` | 44 | Small Win32 helpers shared by the Windows-only backends. |
| `src/freefall/accounts.py` | 209 | Agent CLIs signed in on this computer ("Signed in on this Mac"). |
| `src/freefall/app_notes.py` | 264 | Per-app notes: short instructions the user wants followed in one app only. |
| `src/freefall/bench_live.py` | 701 | `freefall bench live`: Live mode vs the planner loop on FixtureApp. |
| `src/freefall/catalog.py` | 268 | Live model catalogs (OpenRouter, Vercel AI Gateway) filtered to models that can drive Freefall: they take images and call tools. |
| `src/freefall/cli.py` | 1643 |  |
| `src/freefall/clock.py` | 106 | Monotonic session clock and the six per-action clocks. |
| `src/freefall/commands.py` | 708 | Line-command grammar, incremental parser and validation. |
| `src/freefall/config.py` | 482 | Typed configuration from TOML + environment + CLI overrides. |
| `src/freefall/draw.py` | 654 | Draw lines: shapes, ink and the answer card on the client's overlay. |
| `src/freefall/elements.py` | 233 | Accessibility element tables from the client (`ax.elements`, PROTOCOL.md). |
| `src/freefall/instant.py` | 354 | Instant commands: a small English grammar matched before any model call. |
| `src/freefall/open_links.py` | 53 | URL rules for open. No DNS, network calls or application lookup. |
| `src/freefall/platforms.py` | 27 | The client's OS, from `platform` in session.create: macos, windows, linux. |
| `src/freefall/privacy.py` | 145 | Frame privacy guard for tests and benchmarks against one target app. |
| `src/freefall/redact.py` | 151 | Scrub credentials from text before it is shown or logged. |
| `src/freefall/telemetry.py` | 87 | Local-only JSONL log of timings and events. Nothing ever leaves the machine. |
| `src/freefall/tested_models.json` | 8 |  |
| `src/freefall/types.py` | 71 | Shared value types used across providers, deciders, capture and the brain. |
| `src/freefall/update.py` | 595 | Built-in updates: find, fetch and prove a newer Freefall release. |
| `src/freefall/update_keys.json` | 4 |  |

## `src/freefall/act` (11 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/act/__init__.py` | 0 |  |
| `src/freefall/act/ax.py` | 107 | Accessibility (AX) helpers: read the element under a point, press it. |
| `src/freefall/act/backend.py` | 21 | Choose the OS input backend: dry-run records events, live posts them. |
| `src/freefall/act/events.py` | 187 | Command -> list of OS input events. Pure, so dry-run and tests see exactly what live mode would post. |
| `src/freefall/act/executor.py` | 146 | Executor: runs validated commands as OS input (live) or prints them (dry-run). |
| `src/freefall/act/interrupt.py` | 142 | Listen-only OS input monitor: real user input interrupts the agent, Esc x2 kills. |
| `src/freefall/act/interrupt_win.py` | 183 | Windows low-level input hooks: WH_KEYBOARD_LL + WH_MOUSE_LL (ctypes). |
| `src/freefall/act/keys.py` | 206 | Key names -> macOS virtual key codes (ANSI layout) and modifier flags. |
| `src/freefall/act/mapping.py` | 48 | Screenshot pixels <-> global display points. Pure math, unit tested. |
| `src/freefall/act/quartz.py` | 173 | Live input injection with Quartz CGEvent. Only used with --live. |
| `src/freefall/act/windows.py` | 267 | Live input injection on Windows via SendInput (ctypes, no new dependencies). |

## `src/freefall/audio` (7 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/audio/__init__.py` | 19 | Audio: sources (WAV, mic), energy VAD, pluggable STT, voice pipeline. |
| `src/freefall/audio/local_speech.py` | 388 | Speech-to-text on this computer: a small catalog of open models, run by ONNX Runtime on the CPU through onnx-asr. |
| `src/freefall/audio/sources.py` | 102 | Audio sources yielding mono PCM16 chunks: WAV files (real-time paced or fast) and the live microphone (optional `voice` extra). |
| `src/freefall/audio/stt.py` | 401 | Pluggable speech-to-text. Specs: |
| `src/freefall/audio/utterance.py` | 142 | What a push-to-talk recording asks for, before anything is planned. |
| `src/freefall/audio/vad.py` | 134 | Energy VAD with adaptive noise floor and hangover. Pure Python. |
| `src/freefall/audio/voice.py` | 213 | Voice pipeline: audio chunks -> VAD -> partial + final STT -> `addressed_to_agent` decision -> utterance callbacks. |

## `src/freefall/brain` (3 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/brain/__init__.py` | 15 | The planner loop: context in, streamed command lines out, dispatched live. |
| `src/freefall/brain/loop.py` | 1653 | The planner loop. |
| `src/freefall/brain/prompt.py` | 369 | Planner prompt and per-turn context. |

## `src/freefall/capture` (7 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/capture/__init__.py` | 6 | Screen capture: continuous, change-gated, downscaled, timestamped frames. |
| `src/freefall/capture/backends.py` | 155 | Screen grab backends. Each returns a PIL image already at the target size. |
| `src/freefall/capture/capturer.py` | 109 | Continuous change-gated capture loop on a background thread. |
| `src/freefall/capture/displays.py` | 81 | Display enumeration and cursor position: Quartz on macOS, Win32 on Windows. |
| `src/freefall/capture/displays_win.py` | 90 | Display enumeration and cursor position via Win32 (ctypes). |
| `src/freefall/capture/gate.py` | 67 | Pure-Pillow image helpers: downscale, JPEG encode and change gating. |
| `src/freefall/capture/ring.py` | 84 | Thread-safe ring buffer of timestamped frames with async waiting. |

## `src/freefall/decide` (8 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/decide/__init__.py` | 50 | Decider registry. |
| `src/freefall/decide/base.py` | 140 | Decider contract: bounded, typed judgments answered by a fast backend. |
| `src/freefall/decide/fake.py` | 49 | Scripted decider for tests: answers come from a dict, calls are recorded. |
| `src/freefall/decide/jev.py` | 112 | Opt-in TypeSafe System One adapter. No network access until decide(). |
| `src/freefall/decide/local.py` | 255 | Offline heuristic decider. No network, instant, deliberately conservative. |
| `src/freefall/decide/nemotron.py` | 60 | NVIDIA Nemotron 3.5 Decision on your own vLLM or SGLang server (`nemotron[:<model>]`). |
| `src/freefall/decide/openai_decisions.py` | 62 | One Decisions request per shared observation. |
| `src/freefall/decide/structured.py` | 140 | Portable JSON fallback and shared answer validation. |

## `src/freefall/live` (8 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/live/__init__.py` | 49 | Live mode: one always-on realtime session (voice + screen) that acts through Freefall line commands. See the Live mode section of the README. |
| `src/freefall/live/agent.py` | 659 | The always-on live session: one realtime model hears the user and watches the screen; its function calls become Freefall line commands. |
| `src/freefall/live/base.py` | 110 | Shared types for always-on live sessions. |
| `src/freefall/live/fake.py` | 106 | Scripted live backend for tests and offline benches (no network). |
| `src/freefall/live/gemini.py` | 186 | Gemini Live backend for the always-on session (default: gemini-4-live). |
| `src/freefall/live/openai.py` | 240 | OpenAI Realtime backend for the always-on session (gpt-realtime-2.1). |
| `src/freefall/live/qwen.py` | 76 | Qwen Omni realtime backend (Alibaba Model Studio, qwen3.8-omni-flash-realtime). |
| `src/freefall/live/resolve.py` | 367 | Resolve a spoken target ("the search field", "the second result") to a point. |

## `src/freefall/mcp` (1 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/mcp/__init__.py` | 211 | Freefall MCP tools. The app is the only live input backend. |

## `src/freefall/point` (4 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/point/__init__.py` | 78 | Pointer lanes: a fast model that does the mouse work for one instruction. |
| `src/freefall/point/dexter.py` | 479 | DexterPointer: a fast pointer lane backed by a dexter-server. |
| `src/freefall/point/gestures.py` | 123 | Dexter step rows to Freefall command lines (pure, no I/O). |
| `src/freefall/point/wire.py` | 215 | dexter-server wire format (protocol 106): msgpack maps over one WebSocket. |

## `src/freefall/providers` (15 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/providers/__init__.py` | 70 | Provider registry: "vendor:model" -> Provider instance (lazy imports). |
| `src/freefall/providers/_http.py` | 139 | Small shared HTTP helpers for adapters (httpx only, no vendor SDKs). |
| `src/freefall/providers/anthropic.py` | 88 | Anthropic Messages API (streaming SSE) over httpx. |
| `src/freefall/providers/base.py` | 86 | Provider contract shared by every model adapter. |
| `src/freefall/providers/chatgpt.py` | 891 | ChatGPT plan provider: plans through the user's own Codex CLI. |
| `src/freefall/providers/deepseek.py` | 38 | DeepSeek Chat Completions (OpenAI format), streamed. |
| `src/freefall/providers/fake.py` | 106 | Scripted provider for tests and offline demos: streams canned text in small chunks with optional delays, like a real model. |
| `src/freefall/providers/gemini.py` | 118 | Google Gemini `streamGenerateContent` (SSE) over httpx. |
| `src/freefall/providers/gemini_computer_use.py` | 558 | Google Gemini Computer Use provider (`streamGenerateContent` SSE over httpx). |
| `src/freefall/providers/gemini_live.py` | 740 | Google Gemini Live API provider (bidirectional WebSocket). |
| `src/freefall/providers/openai_compatible.py` | 142 | OpenAI-compatible Chat Completions streaming: Ollama, LM Studio, vLLM, any server that speaks /v1/chat/completions. OpenRouter subclasses this. |
| `src/freefall/providers/openai_realtime.py` | 121 | One explicit turn per WebSocket. Audio chunks are raw mono PCM16LE at 24 kHz. |
| `src/freefall/providers/openai_responses.py` | 96 | Stream text commands from the OpenAI Responses SSE endpoint. |
| `src/freefall/providers/openrouter.py` | 40 | OpenRouter: one key, most models. Any model id OpenRouter lists works, e.g. openrouter:google/gemini-3.1-flash-lite or openrouter:qwen/qwen2.5-vl-72b-instruct. |
| `src/freefall/providers/vercel.py` | 135 | Vercel AI Gateway: one key (AI_GATEWAY_API_KEY), models from many labs. |

## `src/freefall/safety` (3 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/safety/__init__.py` | 6 | Safety: allow/deny rules, decider risk scores, confirmations, kill switch. |
| `src/freefall/safety/gate.py` | 766 | Safety gate: allow / confirm / deny every command before it runs. |
| `src/freefall/safety/killswitch.py` | 31 | Kill switch: Esc twice within 1 s stops everything. Pure logic + flag. |

## `src/freefall/server` (4 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/server/__init__.py` | 189 | WebSocket sessions and an owner-only local control channel. |
| `src/freefall/server/dispatch.py` | 528 | Per-run bridge from the streaming planner to an acknowledging client. |
| `src/freefall/server/routines.py` | 93 | Session-only routine lookup and gated replay. The client owns its local files. |
| `src/freefall/server/session.py` | 1298 |  |

## `src/freefall/tasks` (2 files)

| File | Lines | Description |
|---|---:|---|
| `src/freefall/tasks/__init__.py` | 137 | Task store (SQLite): active / queued / done tasks, notes and history. |
| `src/freefall/tasks/routines.py` | 169 | Portable steps from an acknowledged task. Never serialize a raw command or AX value. |

## `tests` (152 files)

| File | Lines | Description |
|---|---:|---|
| `tests/brain_host.py` | 42 | Run the brain's host-dependent parts as on one OS, whatever OS runs the tests. |
| `tests/codex_stub.py` | 322 | A stand-in for the Codex CLI, for tests only. No model, no network. |
| `tests/conftest.py` | 123 | Shared test setup. |
| `tests/fake_github.py` | 226 | A fake GitHub releases feed on 127.0.0.1, for update tests only. |
| `tests/fixtures/voice-bench/answer.wav` |  |  |
| `tests/fixtures/voice-bench/click.wav` |  |  |
| `tests/fixtures/voice-bench/find.wav` |  |  |
| `tests/fixtures/voice-bench/pause.wav` |  |  |
| `tests/fixtures/voice-bench/scroll.wav` |  |  |
| `tests/fixtures/voice-bench/search.wav` |  |  |
| `tests/fixtures/voice-bench/trailing.wav` |  |  |
| `tests/fixtures/voice/ar_open_type.wav` |  |  |
| `tests/fixtures/voice/ar_stop.wav` |  |  |
| `tests/fixtures/voice/cough.wav` |  |  |
| `tests/fixtures/voice/en_fast.wav` |  |  |
| `tests/fixtures/voice/en_open_type.wav` |  |  |
| `tests/fixtures/voice/en_stop.wav` |  |  |
| `tests/fixtures/voice/fr_open_type.wav` |  |  |
| `tests/fixtures/voice/fr_stop.wav` |  |  |
| `tests/fixtures/voice/silence.wav` |  |  |
| `tests/test_accounts.py` | 123 | Agent CLIs signed in on this computer, with fake CLIs in a throwaway home. |
| `tests/test_act.py` | 316 |  |
| `tests/test_app_notes.py` | 539 | Per-app notes (#143): the user's notes for one app reach the model only in that app, stay capped, can be turned off, and never weaken safety. |
| `tests/test_audio_cli.py` | 423 |  |
| `tests/test_background_recovery.py` | 338 | Background mode: a refused first step is feedback, not the end of the task. |
| `tests/test_bench_client.py` | 58 | A failed bench client start must not leak the log file or the child. |
| `tests/test_bench_client_startup.py` | 63 | The benchmark owns the process and its log until the first frame arrives. |
| `tests/test_bench_live.py` | 315 | Offline regressions for FixtureApp benchmark setup (no Mac, capture, or input). |
| `tests/test_bench_speed.py` | 140 | scripts/bench_speed.py (make bench-speed): the end-of-speech timing trace runs offline and reports what it measured. Exported with the public tree. |
| `tests/test_bench_voiced_boundaries.py` | 12 |  |
| `tests/test_brain.py` | 501 |  |
| `tests/test_canary_language.py` | 59 | Use the configured language for each utterance, including on a warm model. |
| `tests/test_catalog_cache_rows.py` | 63 | Only well-formed saved model lists can answer a request or provide an offline fallback. |
| `tests/test_catalog_tested_metadata.py` | 24 |  |
| `tests/test_catalog_writes.py` | 97 | A cache write must not cost the caller a successful model lookup. |
| `tests/test_chatgpt_provider.py` | 732 | `chatgpt:` provider: the user's own Codex CLI in app-server mode. |
| `tests/test_ci_gate.py` | 174 | The CI gate's own checks (scripts/ci/gate.py) and the Windows skip list (tests/conftest.py). |
| `tests/test_cli_capture_loss.py` | 80 | Drive the standalone planner with generated frames and a recording backend. |
| `tests/test_cli_stops_on_refusal.py` | 216 | The CLI planner stops when an action fails or the user declines it. |
| `tests/test_cli_task_history.py` | 102 | One-shot CLI requests share a database, not a task's notes. |
| `tests/test_cli_task_input.py` | 33 | Validate the request before starting a CLI session, including in dry-run mode. |
| `tests/test_commands.py` | 92 |  |
| `tests/test_companion.py` | 369 | Companion polish on the brain side: memory as planner context, and Insert (an answer typed through the safety gate in the session's mode). Fake provider, dry run, no real input. |
| `tests/test_config_errors.py` | 35 |  |
| `tests/test_config_key_map_types.py` | 13 |  |
| `tests/test_config_validation.py` | 81 | A TOML value must match the field it sets. |
| `tests/test_coordinates.py` | 252 | Per-provider coordinate conventions: Gemini points on a 0-1000 grid. |
| `tests/test_data_dir.py` | 42 | ~/.freefall holds the brain's control socket, so it must stay private (0700). |
| `tests/test_decide_malformed.py` | 69 | A malformed decision answer must be a ValueError, not KeyError/TypeError. |
| `tests/test_demo_coordinates.py` | 51 | The first-run demo must fit the downscaled screenshot. |
| `tests/test_disconnect_cleanup.py` | 47 |  |
| `tests/test_doctor_local_servers.py` | 48 |  |
| `tests/test_doctor_ping.py` | 86 | Exercise doctor through the real Gemini adapter without sending requests. |
| `tests/test_doctor_selected_local.py` | 119 | doctor must not say "All good" when the selected local provider cannot serve a model (#113). |
| `tests/test_draw.py` | 453 | Drawing on screen: the draw grammar, its limits, the capability gate, soft failures, draw.event feedback and the answer card (docs/draw.md). |
| `tests/test_drive_draw_and_turns.py` | 198 | Drive mode: the planner knows it can draw with the mouse, and gets 10 turns. |
| `tests/test_elements.py` | 408 | Accessibility-first executor: element tables, element commands, safety. |
| `tests/test_fake_script_file.py` | 31 | `fake` replays a script from FREEFALL_FAKE_SCRIPT_FILE for offline benches. |
| `tests/test_firstrun.py` | 381 | First-run helpers: doctor fixes in plain words, serve fallbacks, the no-key demo. |
| `tests/test_frame_counts.py` | 48 | Bad frame counts should stop before capture or a planner turn. |
| `tests/test_frame_wait_budget.py` | 24 |  |
| `tests/test_gate_bypasses.py` | 294 | Bypasses of the safety gate's name floor found in review of #69, worst first, each replayed with the fake planner writing the lines a model could write and a fake decider scoring every action low (0.1), as the live de... |
| `tests/test_gate_fast_path.py` | 511 | Only `press #N` on, and `type #N` of one plain line into, a named, ordinary text field (text field or search field) skips the decider call. Pixel clicks and pixel typing never do. The deny and confirm rules (line brea... |
| `tests/test_gate_floor.py` | 150 | A target named delete/send/submit/pay asks, whatever the decider's score. |
| `tests/test_gate_focus_holds.py` | 309 | Second review of the name floor (on #73 at 21d6dbe), each replayed with the fake planner and, where it matters, a decider that fails so the offline check answers. No real model is called. |
| `tests/test_gate_preview.py` | 146 | computer.safety.started names where a line will act, so the overlay can fly there while the gate decides. Feedback only: a line the user declines still never reaches the client. |
| `tests/test_gate_round3.py` | 297 | Third review of the safety gate (on #73 at 360b03ab), F1 to F9, each reproduced with the fake planner and a fake decider scoring every action low. No real model is called. |
| `tests/test_gate_round4.py` | 123 | Fourth review of the safety gate (on #73 at 63fd16b4), each reproduced with the fake planner and a fake decider scoring every action low. No real model is called. |
| `tests/test_gate_round5.py` | 108 | Fifth review of the safety gate (on #73 at fc0c6633), each reproduced with the fake planner and a fake decider scoring every action low. No real model is called. |
| `tests/test_gemini_providers.py` | 786 | Offline unit tests for Gemini Live and Gemini Computer Use providers. |
| `tests/test_gestures.py` | 27 | Pointer lane: the move threshold must compare against the last sent point. |
| `tests/test_guide.py` | 385 | Guide mode: explain, point and draw, never act. |
| `tests/test_hold_bypass_probes.py` | 215 | A delete shortcut split across hold and press lines must still ask. |
| `tests/test_http_client_loops.py` | 131 | The pooled httpx client must not cross event loops. |
| `tests/test_inspect_context.py` | 56 | Keep the planner's zooms and accessibility hints tied to the same region. |
| `tests/test_install_script.py` | 239 | The one-line installer (install.sh served by the website). |
| `tests/test_instant.py` | 468 | Instant commands: matched before any model call, run through the safety gate and the session's mode. No TCP, no model, no key, no real input. |
| `tests/test_instant_shortcuts.py` | 151 | Local shortcuts (find bar, back, forward, reload, new tab, undo), English and Spanish: one key chord each, matched without a model, and still decided by the safety gate like any line a model writes. No TCP, model or r... |
| `tests/test_issue264_ptt.py` | 60 | Issue #264: push to talk must never answer with the generic bad_event. |
| `tests/test_issue86_background_done.py` | 165 | Issue #86: Background mode never plans global shortcuts, and in Drive mode `done` after `open "App"` is checked against the frontmost app. (The prompt side, open "Name" for the macOS app client, is in test_background_... |
| `tests/test_key_vendor_aliases.py` | 69 | Every spec name maps to the vendor whose key it reads. |
| `tests/test_let_go_where_pressed.py` | 111 | Review findings 5 and 6 on #73: the mouse button is let go where it went down, not over whatever a drag ended on. |
| `tests/test_live.py` | 976 | Live mode: offline tests (fake backend, local session, no network). |
| `tests/test_live_agent_refs.py` | 128 | Tests for LiveAgent target reference resolution in act() command lines. |
| `tests/test_local_decider.py` | 107 | The offline decider the safety gate falls back to when the remote one is slow or down. |
| `tests/test_local_decider_word_forms.py` | 103 | Word forms in the offline decider's risk check (issue #193). |
| `tests/test_local_speech.py` | 210 | On-device speech-to-text: catalog and install, offline. |
| `tests/test_mcp_decide_label.py` | 71 | An MCP `decide` sends the newest frames to the decider's model, so the menu bar must not read idle meanwhile (#108 review note): the session shows Thinking for the call and goes back to Listening, and a running task k... |
| `tests/test_mic_feedback.py` | 74 | A microphone stays open after an utterance, even when recognition fails. |
| `tests/test_migrate_monorepo.py` | 48 | The monorepo migration (scripts/migrate_monorepo.py) still fits the tree: every move has its source and a free destination, and every path edit finds its file and its text. A failure here means a change touched a path... |
| `tests/test_missing_key.py` | 32 | A model that needs an API key says so up front, as the `missing_key` error. |
| `tests/test_missing_key_544.py` | 139 | #544: a model with no key fails every request. The app and doctor must say so plainly. |
| `tests/test_mouse_hold.py` | 53 |  |
| `tests/test_msi_paths.py` | 55 | Exercise the MSI staging step without a toolchain or downloads. |
| `tests/test_msi_rustflags.py` | 61 | The MSI build's remapping flags are temporary, even when Cargo fails. |
| `tests/test_msi_wix.py` | 51 | The MSI tool cache must respect the WiX version selected for this build. |
| `tests/test_nemotron_decider.py` | 185 | Nemotron 3.5 Decision (`--decider nemotron`), ported from public #583. |
| `tests/test_open_links.py` | 93 | Link commands use the normal gate. No browser, mail app or provider is run. |
| `tests/test_open_links_release_checks.py` | 101 | Release-lead checks for `open` links (#134, public #543). |
| `tests/test_openai_adapters.py` | 249 |  |
| `tests/test_planner_repeats.py` | 108 | Repeat detection also applies to failed completion checks and app sessions (#95). |
| `tests/test_platform.py` | 143 | `platform` in session.create: the planner, the safety gate and instant commands use ctrl shortcuts for Windows and Linux clients, cmd for macOS. |
| `tests/test_point_decline.py` | 124 | A line inside a `point` instruction that the user declines, or that fails, stops the CLI run: the lines after the point never run. |
| `tests/test_pointer.py` | 584 | Pointer lane (Dexter): wire format, gesture mapping, a fake dexter-server over a unix socket, the frame guard and the session wiring. No TCP, no model. |
| `tests/test_privacy.py` | 121 |  |
| `tests/test_protocol_spec.py` | 432 | The machine-readable protocol (protocol/freefall-protocol.v1.json) against the Python brain and the Swift client. No sockets, no models, no OS input. |
| `tests/test_provider_sse.py` | 50 |  |
| `tests/test_provider_warm.py` | 173 | Warm only the selected path: a session with the Codex planner starts its app-server when it opens, so the first request does not wait for it. One app-server, never two; nothing about the screen is sent; closing the se... |
| `tests/test_providers.py` | 356 |  |
| `tests/test_providers_plus.py` | 532 | Vercel AI Gateway provider, live model catalogs and Ollama thinking off. |
| `tests/test_python_dash_m.py` | 34 |  |
| `tests/test_redact.py` | 208 | Provider failures that echo a credential never show it. |
| `tests/test_refused_retry_asks_again.py` | 102 | Public #391 + #416: a refused action that the planner retries asks the user again. |
| `tests/test_release_files.py` | 102 | scripts/ci/release_files.py: only installers, the cask, the SBOM and SHA256SUMS reach a release, and release.yml checks dist/ before uploading it. |
| `tests/test_replay.py` | 64 |  |
| `tests/test_replay_bom.py` | 37 |  |
| `tests/test_replay_tail.py` | 73 |  |
| `tests/test_risk_word_forms.py` | 228 | Word forms in the offline risk check and the gate's name floor. |
| `tests/test_routine_replay_asks_again.py` | 112 | Release-lead checks for saved-task replay (#138, public #539). |
| `tests/test_routine_steps.py` | 142 | Recording and resolving routine steps does not need a screen or a model. |
| `tests/test_routines.py` | 387 | A synthetic app drives real session jobs. No WebSocket, capture, input or model service. |
| `tests/test_safety_decider_fallback.py` | 152 | SafetyGate when the decider answers with nothing usable. |
| `tests/test_safety_tasks_capture.py` | 334 |  |
| `tests/test_server.py` | 640 | No TCP, external services or real OS input. Exercise actual WebSocket frames. |
| `tests/test_session_audio_stop.py` | 68 | A push-to-talk recognizer can take time to close after cancellation. |
| `tests/test_session_timeout.py` | 29 |  |
| `tests/test_settle_race.py` | 200 | _settle and the frame that beats the acknowledgement (docs/perf.md, "Two-tier safety check"). |
| `tests/test_speech_model_storage.py` | 71 | Speech model commands report storage failures over the app's line protocol. |
| `tests/test_stale_voice.py` | 101 |  |
| `tests/test_storage_paths.py` | 54 | Blank directory settings must never silently select the working directory. |
| `tests/test_task_asked.py` | 30 | #94: a run that ends by asking the user is not reported as a failure. |
| `tests/test_task_failure_messages.py` | 106 | A planned task that ends without `done` says why, in the overlay, in History and in brain.log (#96). |
| `tests/test_task_note_ack.py` | 96 | A rejected or interrupted note must not reach task history or the client. |
| `tests/test_update.py` | 446 | Built-in updates against a fake GitHub on 127.0.0.1 (tests/fake_github.py). |
| `tests/test_vad_empty_frame.py` | 14 |  |
| `tests/test_vad_noise_escape.py` | 116 | Noise escape: a steady sound well below the speech level after a request (a fan or a hum near the mic) ends the utterance instead of holding it open; speech, its pauses and softer words are never cut short by it. |
| `tests/test_voice_decision_errors.py` | 79 | A failed decision after successful transcription is different from a negative answer. |
| `tests/test_voice_e2e.py` | 379 | Voice end to end through the brain session, the app's own wire. |
| `tests/test_voice_file_stt_errors.py` | 126 | Public issue #166: `run --voice-file` told a transcription outage apart from silence. A failed final transcription (503, no server) used to print "no utterance addressed to the agent", the same as a silent WAV. Now it... |
| `tests/test_voice_local.py` | 668 | Voice that stays on the Mac (whisper-local) and the spoken-language setting. |
| `tests/test_voice_missing_key.py` | 55 | CLI voice never listens in silence. |
| `tests/test_voice_partial_cancel.py` | 98 | A recognizer or decider can return a result even after being cancelled. |
| `tests/test_voice_session_errors.py` | 98 | Push-to-talk errors should say which part failed, even in the 40-character overlay. |
| `tests/test_voice_startup.py` | 113 |  |
| `tests/test_wav_truncation.py` | 40 |  |
| `tests/test_wav_write_validation.py` | 13 |  |
| `tests/test_windows_control.py` | 103 | Windows control channel: loopback TCP port + per-run token. |
| `tests/test_windows_display.py` | 46 | Windows display/capture/doctor selection. Skipped on other platforms. |
| `tests/test_windows_hook.py` | 68 | Windows low-level input hooks: parsing logic + hook install/stop smoke test. |
| `tests/test_windows_input.py` | 169 | Windows SendInput backend: pure translations tested with a fake dispatcher. |
| `tests/test_windows_policy.py` | 137 | Exercise Windows command handling on every CI host without touching the desktop. |
| `tests/ws_test_server.py` | 49 | Cross-platform WebSocket test transport. |

