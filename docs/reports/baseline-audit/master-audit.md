# SkyDive master audit

> **Baseline report.** Written on 2026-12-15 about the original code base (Freefall 0.2.0, commit `736c837`)
> before SkyDive's restructure. File paths use the original layout; [path-map.md](path-map.md) gives each file's
> current location. Status updates since then are in [../../project/progress.md](../../project/progress.md).

Status: first full audit, written 2026-12-15 against upstream `walidboulanouar/freefall` at commit `736c837`
(version 0.2.0). "SkyDive" is a working name; see [decisions.md](../../project/decisions.md) D-001 before any rename.

This is the hub document. Details live in:

| Document | Contents |
|---|---|
| [feature-inventory.md](feature-inventory.md) | Every user-facing feature, its state (works / partial / broken / preview) and evidence |
| [technical-debt.md](technical-debt.md) | Bugs, debt, duplication, performance and architecture weaknesses, with file references |
| [security-audit.md](security-audit.md) | Threat model and ranked security and privacy findings |
| [upstream-review.md](upstream-review.md) | All 662 upstream pull requests and 86 issues, each with a verdict |
| [file-inventory.md](file-inventory.md) | All 550 tracked files with line counts and each file's own description |
| [system-architecture.md](system-architecture.md) | Current architecture and the target architecture |
| [../../project/roadmap.md](../../project/roadmap.md) | P0–P3 roadmap and milestone dependency graph |
| [../../project/implementation-plan.md](../../project/implementation-plan.md) | Tasks, acceptance criteria and tests per milestone |
| [../../project/progress.md](../../project/progress.md) | What has been done, verified results |
| [../../project/decisions.md](../../project/decisions.md) | Architecture and process decisions with reasons |

## 1. Method and limits

- The whole tree was read by five reviewers in parallel: brain core, safety/security, macOS app, Rust clients plus
  tests and CI, and the upstream PR backlog. The highest-impact claims were then re-checked by reading the code
  again; those are marked **verified** in the linked documents.
- Upstream PRs were fetched as local refs (`refs/upstream-pr/<N>`) and pre-triaged mechanically: does the patch
  already exist on main (reverse-apply check), does it merge cleanly, does main cite its number. Every PR was then
  reviewed by reading its diff against current main.
- Baseline test results are in [progress.md](../../project/progress.md). Python was executed on macOS. The Rust
  workspace was **not** executed (no Rust toolchain on the audit machine). No test used real screen capture, real
  input injection, real microphones or real model APIs; those paths are untested here.
- The upstream git history is an export from a private repository (tests cite commits and files that are not in
  it), so history was not used to judge how the code evolved.

## 2. What the project is

A voice-and-screen computer-use agent. A Python **brain** (`src/freefall`, ~22.7K lines) runs the planner model,
a fast decision model, a safety gate, a task store, a local WebSocket server and an MCP server. Native **clients**
capture the screen and accessibility tree and execute input: a macOS menu-bar app in Swift (`app/`, ~28K lines,
macOS 14+) and preview Windows and Linux clients in Rust (`clients/`, ~14K lines). A JSON Schema
(`protocol/freefall-protocol.v1.json`) is the wire contract, checked by tests in all three languages.

| Measure | Value |
|---|---|
| Tracked files | 550 |
| Python / Swift / Rust lines | 49.2K (22.7K src + ~24K tests + scripts) / 28.0K / 14.2K |
| Tests | 1,134 Python test functions (2,498 collected cases with parametrisation), 438 Swift, ~146 Rust |
| Runtime Python dependencies | 47 exact pins (incl. transitive), 9 PyObjC on macOS; optional `voice`, `local-stt` |
| Swift dependencies | none (Apple frameworks only) |
| Rust dependencies | serde, serde_json, tungstenite, windows 0.62, x11rb, zbus, jpeg-encoder, pipewire (optional) |
| Upstream activity | 7.1K stars, 1.2K forks, 662 PRs (503 open), 86 issues, all within ~2 days of launch |

## 3. Health scorecard

| Area | Grade | One-line verdict |
|---|---|---|
| Brain architecture | B | Sound streaming design (gate lines while the model writes); god classes and weak typing |
| Provider layer | B+ | 13 thin httpx adapters, no SDKs, good redaction; no capability model, no fallback, one outlier adapter |
| Safety model | C | Strong engineering on scope (modes, Private mode, kill switch); **risk detection is a keyword blocklist without a model decider** |
| macOS app | B | Clean Core/Client split, careful AX execution; data races, main-thread blocking, 1.1K-line god objects |
| Windows/Linux clients | C+ | Good core and sound `unsafe`; preview quality, drive mode refused, draw/voice missing, run aborts on transient errors |
| Protocol | B+ | Schema-checked in three languages; schema drift in error codes; no session authentication |
| Tests | A- | Large, behavioural, offline; gaps in real-thread paths, Windows skips, Rust e2e silently skipped |
| CI / supply chain | A- | SHA-pinned actions, gitleaks, pip-audit, cargo-deny, CodeQL, hashed DMG lock |
| Release / distribution | D+ | Unsigned or ad-hoc builds, `curl \| sh` removes quarantine, updater has no key, docs disagree on domain |
| Documentation | B- | Thorough README; marketing copy mixed in; references to files not in the tree |

## 4. Component assessment

### Works well (keep)

- **Streaming plan-and-act loop.** Each planner line is risk-scored as soon as it is complete, while the model is
  still writing; lines execute strictly in order (`src/freefall/brain/loop.py` `_turn`/`_dispatch`).
- **Brain/client split over a schema-checked protocol.** Lets one portable brain drive three native clients.
- **Scope enforcement in the clients.** Mode checks, Guide allowlist, dry-run inert poster, Private mode bound to
  pid plus start time with pixel masking and fail-closed capture, secure-field exclusion, element re-validation
  before acting (`app/Sources/FreefallCore/ElementTable.swift`, `CapturePlan.swift`, `Capture.swift`).
- **Kill switch in the client**, independent of the brain (`app/Sources/FreefallCore/Safety.swift` `InputArbiter`).
- **Provider adapters without vendor SDKs**, shared pooled HTTP client and error redaction (`providers/_http.py`).
- **ChatGPT-plan provider lockdown** of the Codex CLI (`providers/chatgpt.py`) — thorough and fail-closed.
- **Instant commands** that skip the model for simple requests (`instant.py`).
- **Test culture and CI gate.**

### Incomplete

- Windows and Linux clients: no drive mode, no `open`, no drawing, no voice output, Wayland portals never run.
- Live mode: preview; OpenAI Realtime backend never run against the live API (README says so).
- Built-in updater: designed and implemented, inert (`src/freefall/update_keys.json` has no key).
- Routines: protocol and replay exist; recording, scheduling and UI review are partial.
- Type checking: mypy report-only.

### Broken (verified or high confidence; full list in technical-debt.md)

- Every legacy ink line (`circle`, `arrow`, `highlight`, `clear`) and `copy` fails on Windows/Linux: the Rust
  parser has no such verbs (`clients/core/src/lines.rs`) — **verified**.
- Live `task stop` during a delegated task can leave the session permanently busy (`server/session.py:1177-1199`).
- OpenAI Responses treats `response.incomplete` (token cap reached) as a fatal provider error
  (`providers/openai_responses.py:84`) — **verified**.
- Rust clients abort the whole run on a transient capture or accessibility error (`clients/core/src/session.rs`).
- macOS: one `URLSession` and `BrainConnection` leak per reconnect (`BrainConnection.swift:13,28-31`) — **verified**.

### Needs redesign

1. **Risk policy** — from keyword blocklists to a policy engine with task-alignment checks and fail-closed defaults.
2. **Session trust** — the local brain accepts any non-browser local process; needs per-launch authentication.
3. **Brain core decomposition** — `Brain` (~50 mutable attributes), `Session` (transport + audio + tasks + live +
   MCP), `cli.py` (1.6K lines).
4. **macOS `AppState`** — 52 `@Published` properties, side-effecting `didSet`, Keychain and disk reads during render.
5. **Distribution and update trust** — signing, notarization, signed checksums, a real update key.

### Can be removed or demoted

- `fake` decider and scripted `fake:` provider from production registries (keep for tests).
- Apple Events entitlement and usage string (never used).
- SEO comparison pages and traction claims in `docs/` (product site content, not engineering docs; rewrite for
  the new identity).
- Dead parser state (`LineParser.in_fence`), duplicate Gemini payload code.

## 5. The 10 biggest opportunities

1. **A real safety policy engine** with task alignment, exfiltration and code-execution categories, per-app
   policy, fail-closed defaults and an audit log. This is the single largest trust gap and differentiator.
2. **Authenticated, typed protocol v2** (per-launch token, typed actions instead of text lines on the wire,
   client-side policy mirror).
3. **Grounding upgrades**: numbered marks drawn on frames (upstream #125), ranked element lists (#127), on-device
   OCR fallback (#123), all displays in one turn (#126). Biggest win for click accuracy, especially on small models.
4. **Verification and recovery**: check target before and evidence after a send (#131), ask when unsure (#132),
   undo (#133), context compaction for long tasks (#136).
5. **Provider capability registry with fallback chains** (#137), native tool-calling where supported, cost meter
   and budget cap (#152).
6. **Brain core decomposition** into an explicit observe → plan → gate → act → verify state machine with typed
   interfaces and mypy as a gate.
7. **Voice pipeline**: streaming transcription, barge-in (#149), voice confirmations (#148), dictation (#147),
   custom vocabulary (#146).
8. **Trustworthy distribution**: Developer ID signing and notarization, signed SHA256SUMS, update key, Homebrew.
9. **Automation layer**: routines with recording (#139), schedules (#140), watchers (#141), queue (#142), macOS
   Shortcuts and URL scheme (#155, #156), MCP servers as tools behind the gate (#158).
10. **Windows and Linux to parity**, with a shared Rust core that also hosts the policy mirror.

## 6. Critical issues needing immediate attention (P0)

| ID | Issue | Where | Doc |
|---|---|---|---|
| S-01 | Without an OpenAI key the risk score is a keyword heuristic; unknown-language buttons, icon buttons and "type then Return" run unconfirmed | `cli.py:1437`, `decide/local.py`, `safety/gate.py:610-656` | SECURITY_AUDIT |
| S-02 | Risk categories omit exfiltration, shell execution and task misalignment; shell deny-list misses `rm -r -f ~` (**verified**) | `decide/base.py:115`, `safety/gate.py:96-124` | SECURITY_AUDIT |
| S-03 | Brain WebSocket has no authentication; app trusts whatever listens on 8765 | `server/__init__.py:183`, `BrainProcess.swift:100` | SECURITY_AUDIT |
| S-04 | MCP `run_task(decider="fake")` disables model risk scoring (**verified**) | `mcp/__init__.py:145`, `decide/__init__.py:29` | SECURITY_AUDIT |
| S-05 | `curl \| sh` installer removes quarantine after a same-origin hash check; updater keyless | `docs/install.sh`, `update_keys.json` | SECURITY_AUDIT |
| S-06 | Drive + Private mode confines clicks but not keystrokes (**verified**) | `Executor.swift:220` | SECURITY_AUDIT |
| N-01 | Product name collides with "OpenAI Skydive" | — | DECISIONS D-001 |

## 7. Retain / refactor / redesign / remove summary

| Retain as is | Refactor (same behaviour) | Redesign | Remove or demote |
|---|---|---|---|
| Protocol schema approach, provider adapters, Codex lockdown, Private mode, kill switch, instant commands, CI gate, test suites | `Brain`, `Session`, `cli.py`, `AppState`, `ClientSession`, Gemini adapters, `openai_responses.py` | Safety policy, session trust, distribution/update trust, Rust error handling | `fake` in prod registries, Apple Events entitlement, marketing pages, dead code |
