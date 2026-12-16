# Engineering backlog

Open security, correctness and maintainability items, with the code they concern. IDs are referenced by the
[roadmap](roadmap.md), the [implementation plan](implementation-plan.md) and commit messages. Closed items are in
[progress.md](progress.md).

## Security

| ID | Item | Where | Plan |
|---|---|---|---|
| S-01 | Without a model decider the risk score is a keyword list that cannot read most languages, icon buttons or unlabeled controls. A prototype that asks for "blind" actions is designed. | `engine/skydive/policy/gate.py`, `models/deciders/local.py` | T2.4, decision D-012 |
| S-02 | The risk categories cover send, delete, pay and credentials only. Data egress (URLs carrying screen text), shell execution in terminals and "not part of the task" are missing. The deny list is a backstop. | `models/deciders/base.py`, `policy/gate.py`, `control/links.py` | T2.3, M5 |
| S-05 | The release installer checks a same-origin checksum, then clears quarantine. The updater ships no signing key. | `tools/install/release-install.sh`, `system/update_keys.json` | T2.11, M14 |
| S-07 | `skydive run --live --no-tap` runs without Esc-Esc on macOS. The CLI honours `risk_check = "off"` in live mode. Background mode continues without the input tap. | `interfaces/cli.py`, `SkyDiveDesktop/Session/ClientSession.swift` | T2.7 |
| S-08 | `brain.json` picks the engine interpreter without ownership checks. | `SkyDiveCore/Brain/BrainLaunch.swift`, `SkyDiveDesktop/Session/BrainProcess.swift` | T2.8 |
| S-09 | `ax.query` honours an engine-supplied app name in whole-screen mode. | `SkyDiveDesktop/Session/LiveSupport.swift` | T2.9 |
| S-10 | API keys reach the engine as process environment, readable by same-user processes. | `SkyDiveCore/Brain/BrainLaunch.swift` | M2 follow-up: pass over the stdin pipe already used for the session token |
| S-11 | Update rollback copies an unverified path. The DMG is not re-hashed before mount. The test feed is honoured in production builds. | `SkyDiveCore/Updates/UpdateInstall.swift`, `system/updates.py` | M14 |
| S-12 | Typed text, possibly credentials, is kept in plaintext in `history.json` and `runs/*.jsonl` (in the current folder). Some logged errors are not redacted. | `SkyDiveApp/State/AppState.swift`, `system/config.py`, `agent/runtime.py` | T2.10 |
| S-13 | A working-folder `skydive.toml` can raise `max_tokens`, `max_turns`, `fps`, `max_edge` and `jpeg_quality`. | `system/config.py` | M2 follow-up |
| S-14 | App-supplied accessibility names ("Cancel") can steer the name floor and the confirmation text. | `policy/gate.py`, `gateway/wire.py` | M5 |
| S-15 | Token-shape redaction misses `ghp_`, `xox*`, `AKIA` and `gsk_` and some Authorization forms. | `policy/redaction.py` | T2.10 |
| S-16 | The Linux client reads terminal text. The macOS client will type into password fields through Accessibility. | `native/linux/src/atspi.rs`, `SkyDiveDesktop/Input/Executor.swift` | M13, M5 |
| M2a | Hand-started engines accept clients without a session proof until the Rust clients send one. | `gateway/hub.py`, `native/core` | M2a phases A–C |

## Correctness

| ID | Item | Where | Plan |
|---|---|---|---|
| B-P1 | Live `task stop` during a delegated task cancels itself and leaves the session busy. | `gateway/session.py` (`stop`), `live/agent.py` | T3.1 |
| B-P2 | OpenAI Responses treats a token-capped reply as a fatal error; a truncated last line can parse. | `models/providers/openai_responses.py` | T3.2 |
| B-P3 | The CLI change gate misses small changes, so a correct `done` is refused. | `perception/change_gate.py` | M4 |
| B-P5 | Session task lists are never pruned; every publish re-sends all tasks. | `gateway/session.py` | T4.3 |
| B-P7 | The engine's own interrupts are reported to the model as user interrupts. | `agent/runtime.py` | T4.2 |
| B-P8 | Live `act` lines cannot hold input across lines. | `live/agent.py`, `gateway/wire.py` | M4 |
| B-M1 | Stop waits synchronously on the main thread for the running command. | `SkyDiveDesktop/Session/ClientSession.swift` | T3.6 |
| B-M3 | One `URLSession` leaks per reconnect. | `SkyDiveDesktop/Session/BrainConnection.swift` | T3.7 |
| B-M4 | Data races between the audio thread, capture state and the main queue. | `SkyDiveApp/State/AppState.swift`, `SkyDiveDesktop/Capture/Capture.swift` | T3.8 |
| B-M6 | The stale-frame check passes an unknown frame number. | `SkyDiveCore/Safety/Safety.swift` | M3 |
| B-R1 | The Rust clients reject the legacy ink lines and `copy`. | `native/core/src/lines.rs` | T3.4 |
| B-R2 | A transient capture or accessibility error ends a Rust client run. | `native/core/src/session.rs` | T3.5 |
| B-R3 | The Linux Private mode is fixed to display 1. | `native/core/src/runner.rs` | M13 |

## Maintainability

| ID | Item | Where | Plan |
|---|---|---|---|
| A-01 | `Brain` holds about 50 mutable attributes; `_turn`, `_run` and `_dispatch` are 150–220 lines each. | `agent/runtime.py` | T4.1, T4.2 |
| A-02 | `Session` mixes transport, audio, tasks, Live and MCP operations. | `gateway/session.py` | T4.3 |
| A-03 | The CLI is one 1,600-line module. | `interfaces/cli.py` | T4.4 |
| A-07 | `AppState` has 52 published properties with side-effecting setters. | `SkyDiveApp/State/AppState.swift` | M10 |
| A-08 | Swift targets compile in Swift 5 mode, so strict concurrency checking is off. | `macos/Package.swift` | M10 |
| T-01 | mypy reports 131 errors (report-only). | `engine/skydive` | T4.5 |
