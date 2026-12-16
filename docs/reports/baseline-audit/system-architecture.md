# SkyDive system architecture

> **Baseline report.** Written on 2026-12-15 about the original code base (Freefall 0.2.0, commit `736c837`)
> before SkyDive's restructure. File paths use the original layout; [path-map.md](path-map.md) gives each file's
> current location. Status updates since then are in [../../project/progress.md](../../project/progress.md).

This document has two parts: the architecture as it exists (inherited from upstream Freefall 0.2.0) and the target
architecture SkyDive is moving to. Every target change is tied to a roadmap milestone in
[roadmap.md](../../project/roadmap.md). The guiding rule is **evolve, don't rewrite**: the inherited
brain/client split is sound and stays; the work is in the policy, protocol, and decomposition of three god objects.

## Part 1 — Current architecture

### 1.1 Processes

```mermaid
flowchart LR
  subgraph Client["Native client (one per OS)"]
    CAP[Capture<br/>SCK / WGC / X11+portal]
    AX[Accessibility<br/>AX / UIA / AT-SPI]
    EXE[Executor<br/>AX actions, per-process events, HID]
    TAP[Input tap<br/>kill switch, takeover]
    UI[UI<br/>popover, companion, confirm pill]
  end
  subgraph Brain["Python brain (freefall serve)"]
    WS[WebSocket server<br/>/v1/session]
    SES[Session<br/>audio, tasks, live, mcp ops]
    LOOP[Brain loop<br/>plan → gate → dispatch → verify]
    GATE[Safety gate]
    DEC[Decider]
    PROV[Providers]
    STT[Speech-to-text]
  end
  MCP[MCP server<br/>freefall mcp] -- unix socket / token --> SES
  CAP -- JPEG frames (binary) --> WS
  AX -- element tables --> WS
  WS --> SES --> LOOP
  LOOP --> PROV
  LOOP --> GATE --> DEC
  LOOP -- computer.commands (text lines) --> EXE
  EXE -- ack / observed --> WS
  TAP -. stop / takeover .-> EXE
  SES --> STT
```

- **Brain**: `src/freefall`. One asyncio loop. Started by the macOS app (`BrainProcess.swift`) as a child process
  on `127.0.0.1:8765`, or by the user (`freefall serve`), or embedded in-process by `freefall run` (CLI, with its
  own capture and executor in `capture/` and `act/`).
- **Clients**: macOS Swift app (`app/`), Rust Windows and Linux clients (`clients/`).
- **Protocol**: `protocol/freefall-protocol.v1.json`. JSON envelopes `{type,id,session,ts,data}` on text frames, a
  13-byte header plus payload on binary frames (JPEG frames, PCM16 audio). 34 event types.
- **MCP**: `freefall mcp` (stdio or HTTP with bearer token) talks to a running brain over an owner-only unix socket
  (POSIX) or token-protected loopback port (Windows); with no brain it captures locally in dry-run.

### 1.2 Brain modules

| Package | Responsibility | Key files |
|---|---|---|
| `brain/` | Planner loop and prompts | `loop.py` (1,653), `prompt.py` |
| `server/` | WebSocket hub, session state, wire dispatch, routines | `session.py` (1,298), `dispatch.py`, `__init__.py`, `routines.py` |
| `providers/` | 13 adapters behind a `Provider` protocol (`stream()` async generator) | `base.py`, `_http.py`, one module per vendor |
| `decide/` | Fast typed decisions: target, step_done, risk, needs_replan, addressed_to_agent | `base.py`, `structured.py`, `openai_decisions.py`, `local.py`, `jev.py`, `nemotron.py` |
| `safety/` | Rule checks, deny list, risk combination, name floor, confirmation, kill switch | `gate.py` (766), `killswitch.py` |
| `act/` | CLI executor and OS backends (Quartz, Windows), key maps, interrupt monitors | `executor.py`, `quartz.py`, `windows.py`, `events.py`, `keys.py` |
| `capture/` | CLI capture backends, change gate, frame ring | `capturer.py`, `gate.py`, `ring.py` |
| `audio/` | VAD, utterance assembly, cloud and local STT, voice loop | `stt.py`, `local_speech.py`, `vad.py`, `voice.py` |
| `live/` | Realtime agent and backends (Gemini Live, OpenAI Realtime, Qwen) with tools | `agent.py`, `resolve.py` |
| `point/` | Optional Dexter pointer-model lane | `dexter.py`, `wire.py` |
| `tasks/` | SQLite task store, routines | `__init__.py`, `routines.py` |
| top level | Command grammar, instant commands, drawing, config, catalog, update, redaction, privacy, CLI, MCP | `commands.py`, `instant.py`, `draw.py`, `config.py`, `catalog.py`, `update.py`, `redact.py`, `privacy.py`, `cli.py`, `mcp/` |

### 1.3 Request lifecycle (server mode)

1. Voice arrives as PCM16 binary frames (capped 120 s) → on `input.audio.end`, STT → noise filter → spoken
   "stop" short-circuit → `addressed_to_agent` decision → `start()`. Text input calls `start()` directly.
2. `start()`: idle check → routine match → instant grammar → key check → build `SessionBrain` (provider, decider,
   `WireSink`, `WireGate`, hints) → `plan()` under `asyncio.timeout(max_seconds)`.
3. `_turn`: newest frame (+ up to 0.3 s for its element table) → prompt → stream provider → `LineParser` → for each
   complete line, start `gate.assess()` concurrently and queue it → a single dispatcher drains in order: repeat
   guard → mode refusals → `gate.finalize()` (confirmation, strictly ordered) → `computer.commands` → wait ≤30 s
   for client ack.
4. `_run`: loop turns until kill switch, `max_turns`, `done` (settle on a changed frame, then `step_done`
   verification), say-only turn ("asked"), or stuck (third identical sequence on an unchanged screen). An early
   `step_done` overlaps the next turn.

### 1.4 Client internals (macOS)

- `FreefallCore` (pure Foundation, unit-testable): protocol types, parser, coordinate mapping, event planner,
  `InputArbiter`, capture plan, brain launch, update logic.
- `FreefallClient` (frameworks): `ScreenCapturer` (SCK 4 fps, luma-grid change gate), `Executor` (AX first, then
  `CGEventPostToPid`, or HID in Drive), `ClientSession` (queue, generation token, element tables, confirmations),
  `UserInputTap`, overlay and companion UI, `BrainProcess`, Keychain.
- `FreefallApp` (SwiftUI): `AppState` god object, onboarding, settings, history, updates.

### 1.4a Keyboard confinement in Private Drive (T2.6)

Upstream #614 plus a SkyDive follow-up in `Executor.postAll`.

**Before each key-down and text chunk, the executor checks that:**
- capture is bound to a process instance (pid plus start time);
- that instance is frontmost;
- it is not SkyDive itself;
- it is still the same instance (no relaunch reusing the pid).

**Otherwise:**
- the command fails with `off_target_app`;
- held keys are released;
- nothing more is typed.

**Where keys go:**
- keys go to the shared app's process (`.process(pid)`), not the HID stream, so a focus change between the check
  and the post cannot deliver them to another app;
- modifier flags travel on each event;
- releases go where the keys went down;
- whole-screen Drive and all mouse events are unchanged, and Private-mode clicks are checked separately against
  the window stack.

**Known limits:**
- it identifies an application instance, not a window, so input reaches whichever of that app's windows has
  focus;
- text typed before a focus change stays typed;
- an app that ignores process-targeted key events would not receive Drive keys in Private mode, the same
  dependency Background mode already has.

### 1.5 Trust boundaries today

| Boundary | Control |
|---|---|
| Web page → brain | WebSocket Origin must be absent (browsers blocked) |
| Local process → brain | Mutual HMAC handshake with a per-run token (T2.5). Required for app-started brains, `--require-auth` and `--allow-remote`; optional for hand-started brains until M2a |
| MCP client → brain | unix socket 0700 / Windows token; HTTP bearer token |
| Screen content → planner | fenced as untrusted text in prompts; gate on every action |
| Brain → client | client enforces mode, Guide allowlist, Private scope, element re-validation; trusts brain for risk |
| Brain → providers | HTTPS, credential/cleartext URL checks, redacted errors |

## Part 2 — Target architecture

### 2.1 Principles

1. **Keep the split.** One portable brain, thin native clients, a schema-checked protocol. It is the right shape
   for a cross-platform agent and it is already tested in three languages.
2. **Safety is a subsystem, not a function.** A policy engine with explicit inputs (action, target, app, task,
   data flow), explicit outputs (allow / ask / deny + reason) and a fail-closed default, mirrored in clients for the
   highest-risk categories.
3. **Typed at every boundary.** Typed actions on the wire, typed provider capabilities, typed decisions, mypy and
   Swift 6 strict concurrency as gates.
4. **State machines over flags.** The agent loop is an explicit observe → plan → gate → act → verify machine whose
   state (held input, focus, pending confirmations) lives in one place.
5. **Evidence over claims.** Every completed task has a receipt: what was asked, what ran, what the screen showed
   before and after, what the policy decided.
6. **Local-first and private by default.** Local models, local STT and redaction are first-class paths.

### 2.2 Target components

```mermaid
flowchart TB
  subgraph Interfaces
    APP[Native clients<br/>macOS · Windows · Linux]
    CLI[CLI]
    MCPS[MCP server]
    URL[Shortcuts / URL scheme]
  end
  subgraph Brain
    GW[Session gateway<br/>authenticated protocol v2]
    ORCH[Task orchestrator<br/>queue, routines, schedules, watchers]
    AGENT[Agent state machine<br/>observe → plan → gate → act → verify → recover]
    PERC[Perception<br/>frames, element graph, OCR, set-of-mark, multi-display]
    POL[Policy engine<br/>capabilities, task alignment, data egress, app policy]
    AUD[Audit & receipts<br/>append-only, redacted]
    ROUTER[Model router<br/>capability registry, fallback, budget]
    VOICE[Voice service<br/>streaming STT, TTS, barge-in]
    STORE[Stores<br/>tasks, history, memory, notes, routines]
    TOOLS[External tools<br/>MCP client behind policy]
  end
  APP & CLI & MCPS & URL --> GW --> ORCH --> AGENT
  AGENT --> PERC
  AGENT --> ROUTER
  AGENT --> POL --> AUD
  AGENT --> TOOLS
  GW --> VOICE
  ORCH --> STORE
  APP -. client policy mirror .- POL
```

| Component | Built from (current) | Key changes | Milestone |
|---|---|---|---|
| Session gateway | `server/__init__.py`, `session.py` transport parts | Per-launch token, protocol v2 negotiation, v1 compatibility shim | M2, M4 |
| Task orchestrator | `session.py` task parts, `tasks/`, `server/routines.py` | Queue, routines with review, schedules, watchers, pruning | M4, M11 |
| Agent state machine | `brain/loop.py` | Split into `Observer`, `Planner`, `Gate`, `Actuator`, `Verifier`, `Recovery`; explicit `InputState` | M4, M8 |
| Perception | `capture/`, element tables, `prompt.py` | Element graph with ranking, OCR fallback, set-of-mark overlay, all displays | M7 |
| Policy engine | `safety/gate.py`, `decide/local.py`, `open_links.py` | Declarative policy, categories (send, delete, pay, credentials, shell, settings, egress, misaligned), fail-closed, per-app policy, client mirror | M2, M5 |
| Audit & receipts | `telemetry.py`, history | Redacted append-only log, before/after receipts, diagnostics bundle | M5, M10 |
| Model router | `providers/`, `decide/`, `catalog.py` | Capability registry, presets for OpenAI-compatible vendors, fallback chains, native tool calling, cost meter | M6 |
| Voice service | `audio/`, Live | Streaming STT, barge-in, voice confirmations, dictation, custom vocabulary | M9 |
| External tools | — (new) | MCP client: other MCP servers as tools behind the policy engine | M11 |
| Clients | `app/`, `clients/` | Swift 6 concurrency, `AppState` split, typed protocol v2, Rust typed errors and parity | M3, M10, M12 |

### 2.3 Protocol v2 (sketch)

- New path `/v2/session`; v1 kept for one release with a compatibility adapter.
- `session.create` carries `auth` (HMAC of a nonce with the per-launch token) and a `capabilities` list.
- `computer.commands` carries typed actions: `{"kind":"click","x":..,"y":..,"button":"left","frame_seq":..}`,
  `{"kind":"type","text":..,"target":{"element":12}}`, not text lines. The text grammar remains only between model
  and brain.
- Every action carries `policy`: `{"decision":"allow|ask","category":"...","reason":"..."}` so clients can enforce
  their own floor (for example, never type into a secure field; never act in a never-touch app).
- Error codes are a closed enum in the schema; the schema is the single source for Python, Swift and Rust types
  (generated where practical).

### 2.4 Repository layout

The proposed top-level tree in the project brief (`core/`, `providers/`, `computer/`, …) was evaluated and **not
adopted wholesale** (see DECISIONS D-004). The current layout already separates brain, macOS client, Rust clients
and protocol; moving every package would break the DMG packager, installers, CI, protocol tests and contributors'
open branches for little gain. The target layout changes only what the decomposition needs:

```text
skydive/                      (repository root; rename in M1)
├── src/skydive/              Python brain (renamed from src/freefall in M1)
│   ├── agent/                state machine, planner, verifier, recovery   (from brain/)
│   ├── perception/           frames, element graph, OCR, marks            (from capture/, parts of brain/)
│   ├── policy/               policy engine, rules, confirmations, audit   (from safety/, decide/local.py)
│   ├── providers/            adapters, presets, router, capability registry
│   ├── decide/               typed decision backends
│   ├── voice/                STT, TTS, VAD                                (from audio/)
│   ├── live/                 realtime agent
│   ├── gateway/              WebSocket server, protocol v1/v2, auth       (from server/)
│   ├── orchestrator/         tasks, routines, schedules, watchers         (from tasks/, server/routines.py)
│   ├── interfaces/           cli/, mcp/
│   └── platform/             CLI-mode capture and input backends          (from act/, capture/ backends)
├── apps/macos/               Swift package (from app/)
├── clients/                  Rust workspace: core, windows, linux (unchanged)
├── protocol/                 v1 and v2 schemas
├── tests/                    unit/, integration/, e2e/ (gradual split)
├── docs/                     audit/, architecture/, roadmap/, user and developer docs
└── scripts/, .github/, LICENSE, NOTICE, README.md, CONTRIBUTING.md, SECURITY.md
```

Moves happen inside the milestone that changes the code being moved, never as a standalone mass move.

### 2.5 Compatibility commitments

- `freefall` CLI name kept as an alias for one minor release after the rename; `FREEFALL_*` environment variables
  read as fallbacks with a deprecation warning; `~/.freefall` and `~/.config/freefall` migrated on first run with a
  copy (never a move) and a notice.
- Protocol v1 accepted for one release after v2 ships.
- MCP tool names gain `skydive_*`; `freefall_*` names kept as aliases for one release.
