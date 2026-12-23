# Architecture overview

SkyDive is an engine plus thin native clients, joined by one schema-checked protocol. This page describes the
system as it is today and where each concern lives. For the plan of what changes next, see
[../project/roadmap.md](../project/roadmap.md).

## Runtime picture

```mermaid
flowchart LR
  subgraph Client["Desktop client (macos/ or native/)"]
    CAP[Capture<br/>ScreenCaptureKit · WGC · X11/portal]
    AX[Accessibility<br/>AX · UIA · AT-SPI]
    EXE[Executor<br/>AX actions · per-process events · HID]
    TAP[Input monitor<br/>Esc-Esc · takeover]
    UI[Companion overlay<br/>confirm pill · drawings]
  end
  subgraph Engine["Engine (engine/skydive)"]
    GW[gateway<br/>hub · session · auth · wire]
    AG[agent<br/>runtime · prompts]
    POL[policy<br/>gate · kill switch · redaction]
    MOD[models<br/>providers · deciders]
    VO[voice]
    LV[live]
  end
  CAP -- frames --> GW
  AX -- element tables --> GW
  GW --> AG --> MOD
  AG --> POL
  GW -- computer.commands --> EXE
  EXE -- results --> GW
  GW --> VO
  GW --> LV
  TAP -. stop .-> EXE
```

1. **Connect.** The client opens `ws://127.0.0.1:8765/v1/session`. Its `session.create` carries an HMAC proof of the
   engine run's token, and the engine answers with its own proof (`gateway/auth.py`,
   `macos/Sources/SkyDiveCore/Protocol/SessionAuth.swift`). Until both check out, nothing else flows.
2. **Ask.** Text, or push-to-talk audio transcribed by `voice/`. Quick commands (`control/quick_commands.py`)
   run without a model.
3. **Plan.** `agent/runtime.py` streams the planner model (`models/providers/`). Each completed line is parsed by
   `control/grammar.py` and risk-scored by `policy/gate.py` while the model keeps writing; a fast decider
   (`models/deciders/`) answers bounded yes/no questions.
4. **Act.** Lines run strictly in order. Risky ones wait for the user's confirmation, then go to the client as
   `computer.commands`; the client executes them and reports back.
5. **Verify.** The runtime waits for the screen to settle and asks the decider whether the step is done.

## Where things live

| Concern | Engine | macOS client | Windows/Linux |
|---|---|---|---|
| Wire protocol | `gateway/wire.py`, `gateway/session.py` | `SkyDiveCore/Protocol/` | `native/core/src/protocol.rs` |
| Session authentication | `gateway/auth.py` | `SkyDiveCore/Protocol/SessionAuth.swift`, `SkyDiveDesktop/Session/` | `native/core/src/auth.rs` |
| Command grammar | `control/grammar.py` | `SkyDiveCore/Commands/` | `native/core/src/lines.rs` |
| Safety | `policy/` | `SkyDiveCore/Safety/`, `SkyDiveDesktop/Input/` | `native/core/src/safety.rs` |
| Capture | `perception/` (CLI mode) | `SkyDiveDesktop/Capture/` | `native/windows/src/win/capture.rs`, `native/linux/src/`; change gate `native/core/src/frame_gate.rs` |
| Input | `control/` backends (CLI mode) | `SkyDiveDesktop/Input/` | `native/*/src/` |
| Overlay and drawing | `control/drawing.py` (lines) | `SkyDiveDesktop/Overlay/` | not yet |
| Engine launch and updates | `system/updates.py` | `SkyDiveCore/Brain/`, `SkyDiveCore/Updates/` | packaging scripts |
| UI | — | `SkyDiveApp/` (MenuBar, Onboarding, Settings, State); interface text in `SkyDiveCore/Localization` | terminal |

## Engine package map

| Package | Responsibility |
|---|---|
| `agent` | The planner loop (`runtime.py`) and the per-turn prompt (`prompts.py`); how a run ended and its receipt (`receipt.py`), compaction (`compaction.py`), the session's undo journal (`undo.py`) (M8); external MCP tools (`external_tools.py`) (M11) |
| `gateway` | WebSocket hub and owner-only control channel (`hub.py`), per-connection transport, handshake and event dispatch (`session.py`) with its task list (`tasks.py`), push to talk (`voice.py`), hands-free listening (`handsfree.py`), watches (`watchers.py`), scheduled-run rules (`schedules.py`) and Live mode (`live_service.py`), wire dispatch and the gate wiring for clients (`wire.py`), session auth (`auth.py`), saved-routine replay (`routine_runner.py`) |
| `policy` | The safety policy: the gate's rule pipeline (`gate.py`), action normalisation (`action.py`) and categories (`categories.py`), the audit log (`audit.py`), never-touch apps (`never_touch.py`), the pre-send recipient check (`recipient.py`); kill switch, secret redaction, privacy rules |
| `control` | Command grammar, quick commands, drawing lines, `open` link rules, and the CLI's own input backends |
| `perception` | Capture backends, change gate, frame ring, element tables; element ranking, set-of-mark overlay, on-device text recognition, all-displays layout (M7) |
| `models` | Planner providers (one conformance contract; capabilities in `capabilities.py`; OpenAI-compatible gateways as presets in `presets.py`; the fallback chain in `router.py`), decision backends, model catalog, cost meter (`costs.py`), agent accounts |
| `voice` | VAD, utterance assembly, cloud and on-device speech-to-text; custom words (`words.py`), dictation tidy-up (`dictation.py`) (M9) |
| `live` | Realtime agent and its backends |
| `pointer` | Optional pointer-model lane |
| `storage` | SQLite task store, saved routines, per-app notes |
| `system` | Configuration, platform rules, clocks, telemetry (run logs) and log retention (`retention.py`), shared types, signed updates, which key a model spec needs (`keys.py`) |
| `interfaces` | CLI: the parser in `cli.py`, one module per command in `commands/` (`run`, `doctor`, `serve`, `notes`, `replay`, `bench`); MCP server (`mcp_server.py`), Live benchmark |

Imports are absolute (`from skydive.policy.gate import SafetyGate`), and packages never import "up" into
`interfaces`.

## Trust boundaries

| Boundary | Control |
|---|---|
| Web page → engine | WebSocket handshakes carrying an `Origin` header are refused |
| Local program → engine | HMAC session handshake with a per-run token, required by every engine (the app, the headless agent and the Windows and Linux clients all send it); `--allow-unauthenticated` exists for clients that cannot yet, loopback only |
| MCP client → engine | Owner-only control socket (Windows: token); HTTP needs a bearer token; MCP clients cannot pick the model or the decider |
| Screen content → planner | Fenced as untrusted text; every action goes through the gate |
| Engine → client | The client enforces the mode, Guide's allow-list, Private-mode scope (keys go only to the shared app), element re-validation |
| Engine → providers | HTTPS only for remote hosts, credentials refused in URLs, errors redacted |

## Tests and tooling

- `engine/tests/<area>/` mirrors the engine packages; shared helpers are in `engine/tests/support/`.
- `macos/Tests/` has one target per Swift module; `native/*/tests/` hold the Rust integration tests.
- The protocol schema (`spec/skydive-protocol.v1.json`) is checked from all three languages.
- `tools/ci/` holds the merge-gate helpers; `tools/release/` builds and checks the DMG; `tools/install/` holds the
  source and release installers.

A per-file listing with each file's own description is in [file-inventory.md](file-inventory.md).
