# SkyDive master roadmap

The roadmap is ordered by **dependency first, value second**. No milestone starts before the milestones it
depends on are done, unless the plan says the overlap is safe. Each milestone's tasks, acceptance criteria and
tests are in [implementation-plan.md](implementation-plan.md). Status lives in [progress.md](progress.md).

## Priorities

| Priority | Meaning | Milestones |
|---|---|---|
| **P0** | Must be done before SkyDive is offered to anyone: safety, trust, correctness, identity | M0, M1, M2, M3 |
| **P1** | The foundation that makes SkyDive better than its starting point: architecture, policy, models, grounding, verification | M4, M5, M6, M7, M8 |
| **P2** | Product depth: voice, native UX, automation, protocol v2, signed distribution | M9, M10, M11, M12, M14 |
| **P3** | Platform reach and ecosystem | M13, M15 |

## Milestones

| ID | Milestone | Priority | Depends on | Outcome |
|---|---|---|---|---|
| M0 | Baseline and workspace | P0 | — | Reproducible dev setup; recorded baseline for Python, Swift and Rust tests; CI running on the SkyDive repository |
| M1 | Identity and provenance | P0 | M0, decision D-001 | SkyDive name, bundle IDs, CLI, env vars, data dirs, with compatibility shims; NOTICE and attribution; README/SECURITY/CONTRIBUTING rewritten |
| M2 | Critical safety and trust fixes | P0 | M0 | S-01…S-09 closed or mitigated; fail-closed when the policy cannot judge; authenticated brain session |
| M2a | Universal session authentication | P0 | M2 (T2.5); phase B needs the Rust toolchain | Every brain requires auth by default; Windows/Linux clients send proofs; no unauthenticated path in shipped artifacts |
| M3 | Critical correctness fixes | P0 | M0 | B-P1, B-P2, B-P4, B-R1, B-R2, B-M1, B-M3, B-M4 fixed with regression tests; selected upstream fixes integrated with attribution |
| M4 | Core decomposition and typing | P1 | M1, M2, M3 | `Brain`, `Session`, `interfaces/cli.py` split into collaborators behind typed interfaces; mypy gate on core packages; no behaviour change |
| M5 | Policy engine v2 and audit log | P1 | M2, M4 | Declarative policy with categories (send, delete, pay, credentials, shell, settings, egress, misaligned), per-app policy, task-alignment check, redacted audit log |
| M6 | Model router | P1 | M3, M4 | Capability registry, OpenAI-compatible presets, fallback chains (#137), truncation handling across providers, native tool calling, cost meter and budget (#152) |
| M7 | Perception and grounding | P1 | M4 | Element ranking (#127), set-of-mark overlay (#125), OCR fallback (#123), all displays (#126), never-touch apps (#150) |
| M8 | Verification and recovery | P1 | M4, M5, M7 | Pre-send target check and post-action evidence (#131), ask when unsure (#132), undo (#133), compaction (#136), honest done/failed states (#96) |
| M9 | Voice experience | P2 | M4 | Streaming STT, barge-in (#149), voice confirmations (#148), dictation (#147), custom vocabulary (#146), hands-free opt-in (#145) |
| M10 | Native app quality and UX | P2 | M3, M5 | `AppState` split, Swift 6 strict concurrency, receipts (#144), diagnostics bundle (#153), error reporting, localization (#159) |
| M11 | Automation layer | P2 | M5, M8, M10 | Routines with review and recording (#138, #139), schedules (#140), watchers (#141), queue (#142), Shortcuts and URL scheme (#155, #156), MCP servers as tools behind policy (#158) |
| M12 | Protocol v2 | P2 | M4, M5 | Authenticated, typed actions with policy annotations; closed error enum; generated types; v1 compatibility for one release |
| M13 | Windows and Linux parity | P3 | M12 | Drive mode, drawing, voice output, `open`, Wayland verified, signed MSI/AppImage |
| M14 | Trusted distribution | P2 | M1 | Developer ID signing and notarization, signed checksums, update key, Homebrew tap, release gated on CI |
| M15 | Ecosystem | P3 | M11, M12 | Browser lane over CDP (#135), phone pairing designed securely (#154), plugin/tool SDK, MCP registry entry (#163) |

## Dependency graph

```mermaid
flowchart LR
  M0[M0 Baseline] --> M1[M1 Identity]
  M0 --> M2[M2 Safety fixes]
  M0 --> M3[M3 Correctness fixes]
  M2 --> M2a[M2a Universal auth]
  M2a --> M13
  D001{{D-001 name decision}} --> M1
  M1 --> M4[M4 Decomposition]
  M2 --> M4
  M3 --> M4
  M2 --> M5[M5 Policy engine]
  M4 --> M5
  M3 --> M6[M6 Model router]
  M4 --> M6
  M4 --> M7[M7 Perception]
  M4 --> M8[M8 Verification]
  M5 --> M8
  M7 --> M8
  M4 --> M9[M9 Voice]
  M3 --> M10[M10 Native UX]
  M5 --> M10
  M5 --> M11[M11 Automation]
  M8 --> M11
  M10 --> M11
  M4 --> M12[M12 Protocol v2]
  M5 --> M12
  M12 --> M13[M13 Win/Linux parity]
  M1 --> M14[M14 Distribution]
  M11 --> M15[M15 Ecosystem]
  M12 --> M15
```

### Why this order

- **Safety and correctness before identity.** M2 and M3 are independent of the name and close real risks, so they
  run while D-001 is decided. A rename afterwards is mechanical.
- **Identity before decomposition.** M1 renames every package path. Doing it before M4 means files move once.
- **Fixes before refactors.** M4 is a no-behaviour-change refactor. Landing M2/M3 first means the refactor is
  checked against a test suite that already encodes the fixes.
- **Policy before autonomy.** Schedules, watchers, MCP tools and unattended runs (M11) multiply what the agent does
  without a human watching; they wait for the policy engine (M5) and verification (M8).
- **Protocol v2 after the policy engine**, because v2's main addition is carrying policy decisions to the client.
- **Parity after v2**, so the Rust clients implement the typed protocol once rather than the text grammar twice.

## Critical path

`M0 → (M2 ∥ M3) → M1 → M4 → M5 → M8 → M11`. Everything else hangs off it. M6, M7, M9 and M14 can run in
parallel once their dependencies are met.

## Release plan

| Release | Contents | Gate |
|---|---|---|
| 0.3.0 "first SkyDive" | M0–M3, M2a phases A–B, the public repository per public-release-plan.md | All P0 acceptance criteria met; Python, Swift, Rust suites green; security review of M2 |
| 0.4.0 | M4, M5, M6 | Policy engine on by default; mypy gate; provider fallback |
| 0.5.0 | M7, M8, M14 | Grounding benchmarks published from real runs; signed and notarized builds |
| 0.6.0 | M9, M10, M12 | Protocol v2 default |
| 1.0.0 | M11, M13 | Automation behind policy; Windows/Linux out of preview |
