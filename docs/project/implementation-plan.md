# Implementation plan

Tasks per milestone. P0 and P1 milestones are broken down to task level; P2 and P3 at deliverable level, refined
when their dependencies land. IDs: `T<milestone>.<n>`. Finding IDs (S-, B-, A-) are defined in [backlog.md](backlog.md).

## Working rules for every task

- One feature branch per task or tight group of tasks (`skydive/<milestone>-<topic>`); `main` stays green.
- A task is done only when:
  - its acceptance criteria hold;
  - its tests are written and pass;
  - the full Python suite, and the Swift suite if Swift changed, pass locally;
  - ruff is clean;
  - [progress.md](progress.md) is updated with the real results.
- **Integrating an upstream PR:**
  - Bring the change in, keeping the contributor's credit: their own commit (cherry-pick or patch) where it applies as is, else a SkyDive commit with a `Co-authored-by:` trailer for them.
  - Otherwise re-implement and credit with a `Co-authored-by:` trailer only when their code is substantially reused, or "Based on upstream #N by @user" when only the idea is reused.
  - Every integrated contribution is credited in `THIRD_PARTY_NOTICES.md`.
- No new dependency without a recorded reason in [decisions.md](decisions.md).

---

## M0 — Baseline and workspace (P0)

| Task | Description | Acceptance criteria | Tests |
|---|---|---|---|
| T0.1 | Local workspace: upstream remote fetch-only with push disabled, feature branch, PR refs fetched | `git remote -v` shows upstream push disabled | — |
| T0.2 | Python baseline on macOS | Recorded pass/skip/fail counts and environment in progress.md | `pytest` |
| T0.3 | Swift baseline | Recorded counts per target | `macos/scripts/test.sh` |
| T0.4 | Rust baseline (install pinned toolchain 1.98.1 with clippy, rustfmt) | `cargo test --locked` result recorded; `make check-windows` and `make check-linux` type-check | `make test-clients` |
| T0.5 | Lint/type baseline: ruff, ruff format check, mypy error count | Counts recorded | `make ci-lint`, `make ci-types` |
| T0.6 | SkyDive GitHub repository and CI | **Needs the target repository from the owner.** Workflows run on PRs; branch protection on `main` | CI run link |

## M1 — Identity and provenance (P0)

Done by the restructure (D-016) as a clean break: no `freefall` aliases, no `FREEFALL_*` fallbacks, no data migration. The aliases and migration steps below were superseded.

| Task | Description | Acceptance criteria | Tests |
|---|---|---|---|
| T1.1 ✅ D-016 | `NOTICE` and `docs/PROVENANCE.md`: upstream URL, commit `736c837`, MIT notice, list of inherited components, contributor attribution | Upstream MIT text preserved verbatim in `LICENSE`; SkyDive copyright line added, not substituted | `engine/tests/release/test_release_files.py` extended to require NOTICE |
| T1.2 ✅ D-016 | Python package rename `freefall` → `skydive`; `freefall` console script and `import freefall` kept as deprecated aliases | `skydive --help` works; `freefall --help` works with a deprecation note | New `test_compat_aliases.py`; full suite |
| T1.3 ✅ D-016 | Env vars `SKYDIVE_*` with `FREEFALL_*` fallback and one warning per variable | Both forms honoured; the new name wins if both are set | Unit tests for config resolution |
| T1.4 ✅ D-016 | Data dirs: `~/.skydive`, `~/.config/skydive`, `~/Library/Logs/SkyDive`; first-run copy migration from old paths with 0700 checks | Old data visible after upgrade; old dirs untouched | Migration tests with tmp homes |
| T1.5 ✅ D-016 | macOS: targets, bundle IDs (new reverse-DNS owned by the project), Keychain service with read-fallback from `ai.freefall.app`, app name, UI strings | App builds; existing Keychain keys found once and re-saved under the new service | Swift tests for Keychain fallback and strings |
| T1.6 ✅ D-016 | Rust crates and binaries, MSI/AppImage names | `cargo test` green | Rust suite |
| T1.7 ✅ D-016 | Protocol: `$id`, title, MCP tool names `skydive_*` with `freefall_*` aliases | Schema tests pass in all three languages | `make test-protocol` |
| T1.8 ◐ (README, CONTRIBUTING, SECURITY, NOTICE done; CODE_OF_CONDUCT, CHANGELOG, issue templates open) | Docs: README, CONTRIBUTING, SECURITY, CODE_OF_CONDUCT, CHANGELOG, issue templates; remove SEO comparison pages; correct install domain | No unsupported claims; every feature claim maps to FEATURE_INVENTORY | Link check |
| T1.9 — not needed: clean break with no existing users (D-016) | `docs/BREAKING_CHANGES.md` for 0.3.0 | Lists every renamed surface and its alias lifetime | — |

## M2 — Critical safety and trust fixes (P0)

| Task | Finding | Description | Upstream input | Acceptance criteria | Tests |
|---|---|---|---|---|---|
| T2.1 ✅ `71f0583` | S-04 | MCP `run_task` cannot select a decider or provider weaker than the brain's; `fake` decider and scripted provider only when `SKYDIVE_TESTING=1`/tests | #479 (keep 16 MiB bridge limit) | `run_task(decider="fake"/"local")` is rejected or ignored with a logged reason; tests can still use fakes | MCP unit tests; registry test |
| T2.2 ✅ `fc599c6` | S-02 | Shell deny list: split `rm` flags, long options, downloads piped to interpreters, base64-to-shell, split-across-lines, Windows `^`/backtick, Linux privilege commands | #417, #665, #314 (re-implement), #607, #402 | Each listed bypass string is denied; no regression in existing deny tests | Parametrised deny tests per bypass |
| T2.3 ✅ (in T5.4) | S-02 | Terminal and script-runner policy: typing or Return in a terminal, code editor or script runner (bundle-ID list, plus AX role) always asks | — | `type` + `press return` into Terminal/iTerm/VS Code terminal asks even in a benign task | Gate tests with synthetic client state |
| T2.4 ✅ (in T5.3; D-012 accepted) | S-01 | **Was blocked on DECISIONS D-012** (the prototype was lost with the original .git; its design is in D-012). Fail closed without a model decider: in acting modes, pixel clicks, Return/Space with unknown focus and `open` ask; app and CLI show "offline safety checker" | #408 (offline decider returns None for questions it cannot judge) | With `decider=local`, an untranslated button click asks; benign scroll/type into a named text field does not | Gate tests across modes |
| T2.5 ✅ `0e851ef` | S-03 | Per-launch session token: app generates it and passes it to the brain via stdin; `session.create.auth`; brain verifies with `compare_digest`; app refuses an unauthenticated brain; `serve --host` non-loopback refused without `--allow-remote` | #615 | A second local client without the token is refused; port-squatter brain is refused by the app | Server tests; Swift `BrainProcess` tests |
| T2.6 ✅ `5a16f71` | S-06 | Drive + Private: target must be frontmost before every keyboard event | #614 | Keys never post while another app is frontmost in Private Drive | Swift executor tests with fake frontmost |
| T2.7 | S-07 | Refuse `--live --no-tap` on every OS; CLI live forces risk check `mutating`; Background without tap shows a persistent warning | — | `run --live --no-tap` exits non-zero on macOS | CLI tests |
| T2.8 | S-08 | `brain.json` interpreter path passes trusted-executable checks (owner, mode, symlink target) | reuse Codex checks | Group/world-writable or foreign-owned interpreter refused | Swift `BrainLaunch` tests |
| T2.9 | S-09 | Clients ignore brain-supplied `ax.query` app; Private mode guard | — | `ax.query` returns only the target/frontmost app | Swift `LiveSupport` tests |
| T2.10 ✅ | S-12, S-15 | Redaction: mask typed text in history and run logs; runs dir under data dir; redact every logged error; broaden token patterns (`ghp_`, `gho_`, `xox?-`, `AKIA`, `gsk_`, `Bearer v1:`) | #571 (split), #213, #261 | No typed text or key-shaped string in `runs/*.jsonl`, `history.json` or `brain.log` from a scripted session | Redaction tests; end-to-end fake session log scan |
| T2.11 | S-05 (interim) | Installer: verify code signature/attestation before clearing quarantine; otherwise leave quarantine and print Gatekeeper steps | — | Unsigned or ad-hoc app keeps quarantine | `engine/tests/release/test_install_script.py` cases |

### M2a — Universal session authentication (P0 before the first public release)

T2.5 made authentication mandatory for app-started brains and optional for hand-started ones. Hand-started
brains stay optional because the Windows and Linux preview clients send no proof yet.

| Phase | Task | Description | Needs | Acceptance criteria | Tests |
|---|---|---|---|---|---|
| A ✅ | T2.5a | `serve` requires auth by default. A new `--allow-unauthenticated` flag is logged loudly on each session. The Windows `freefall-brain.cmd` and Linux `AppRun` launchers, the Rust e2e tests, `tools/release/check-dmg.sh` and any other brain starters pass it until phase B. | Python and shell only | A hand-started brain refuses clients without a proof; packaged Windows/Linux launches keep working | `test_session_auth.py`; launcher script tests |
| B ✅ | T2.5b | Rust core reads `~/.freefall/session-<port>.token` (owner-only checks with the same rules as Swift `SessionAuth.readToken`) and sends the proof; it verifies the brain's proof before streaming | Rust toolchain | Rust clients authenticate; `spec.rs` covers `auth` | `cargo test` incl. `brain_e2e.rs` |
| C ✅ (no launcher ever needed the flag: phase B landed first) | T2.5c | Remove `--allow-unauthenticated` from the launchers; keep the flag one release for developers, then delete it | A and B | No unauthenticated path in shipped artifacts | Release-file checks |

Token lifecycle covered by T2.5 tests:
- a per-run random 256-bit token;
- stdin delivery from the app;
- a 0600 file in a 0700, owner-checked folder;
- atomic replace;
- removal on normal exit and on SIGTERM, but only if the file is still this run's;
- nonce replay refused for the life of the brain.

A file left behind after a SIGKILL is harmless: a new brain overwrites it, and an impostor cannot produce proofs
from it.

## M3 — Critical correctness fixes (P0)

| Task | Bug | Description | Upstream input | Acceptance criteria | Tests |
|---|---|---|---|---|---|
| T3.1 ✅ | B-P1 | Live `task stop` no longer cancels its own tool task | #287 | Session idle after Live stop during delegated job | Live agent test |
| T3.2 ✅ | B-P2 | Truncated output: `StreamTiming.truncated` across providers; partial last line is never executed; `response.incomplete` and Anthropic `max_tokens` continue to the next turn | #470, #722, #364 | A stream cut mid-line runs no partial command; task continues | Provider SSE tests per vendor |
| T3.3 ✅ `47e296d` | B-P4 | Parser rejects trailing tokens on key and pointer verbs | — | "Press Enter to search." is rejected as prose | `test_commands` additions |
| T3.4 ✅ | B-R1 | Rust parser accepts legacy ink lines and `copy`, or the brain stops sending them to clients without the `draw` capability | — | Guide session on Rust client produces no `bad_command` for ink lines | Rust `lines.rs` tests; brain dispatch test |
| T3.5 ✅ | B-R2 | Rust session treats capture and AX errors as retryable, with a bounded retry budget | — | A single transient grab error does not end the run | Rust fake-backend tests |
| T3.6 ✅ | B-M1 | `halt()` never blocks main: generation bump plus async drain; AX calls get a short messaging timeout | — | Esc-twice responds within 100 ms while an AX call hangs (fake) | Swift client test with blocking fake |
| T3.7 ✅ | B-M3 | `BrainConnection.close()` invalidates its `URLSession` | — | No leaked sessions across 100 reconnects | Swift test via weak reference |
| T3.8 ✅ | B-M4 | Data races: audio callback hops to a serial queue; `ScreenCapturer` state behind a lock or actor; `executor.held` snapshot under `work` | — | Thread Sanitizer clean on the client test target | `swift test --sanitize=thread` |
| T3.9 ✅ | B-P10 | Offline `step_done` returns "unknown" so done is unverified, not verified | #408 | `local` decider never reports verified done | Loop tests |
| T3.10 ✅ (12 of 14; #250, #322 → backlog) | — | Selected high-value upstream fixes (UPSTREAM_REVIEW §3):<ul><li>Live: wrong-target click #307, pump death #204</li><li>Decisions: malformed decisions #255</li><li>Streaming: SSE U+2028 #475, Codex interrupted turn #693</li><li>Ordering: takeover drops a gated line #327, skip turn after a rejected element line #289, refused lines start no watchers #328</li><li>Voice: whole PTT recording dropped after a bad chunk #292</li><li>macOS: Background `type` false success #250, lost frame change #681, monotonic frame seq #319</li><li>Rust: scroll units #322, CI: skipped Windows privacy e2e #99</li></ul> | listed | Each lands with its tests and attribution | Per PR |

## M4 — Core decomposition and typing (P1)

| Task | Description | Acceptance criteria |
|---|---|---|
| T4.1 ✅ | Extract `InputState` (held keys, buttons, hold points, planned focus) from `Brain` into one typed object shared by loop and dispatch | No behaviour change; full suite green |
| T4.2 ✅ (role classes sharing `BrainState`) | Split `Brain` into `Observer` (frames, element tables), `Planner` (prompt + stream + parse), `Dispatcher` (ordered gate + execute), `Verifier` (settle, step_done), `Recovery` (repeat guard, interrupts with a distinct brain-interrupt reason, fixing B-P7) | `agent/runtime.py` < 500 lines; each collaborator unit-tested |
| T4.3 ✅ | Split `Session` into gateway (transport, auth), `TaskService` (pruned store, publish deltas, fixing B-P5), `VoiceService`, `LiveService` | `receive` dispatches to handlers; no handler > 60 lines |
| T4.4 ✅ | CLI built on the same services (no duplicate wiring) | `interfaces/cli.py` < 600 lines |
| T4.5 ✅ | Type the server package; complete `FrameSource`/`CommandSink` protocols; mypy gate on `agent`, `policy`, `providers`, `gateway` | mypy 0 errors on gated packages in CI |
| T4.6 ✅ (events, not `asyncio.Condition`: pushes come from threads) | `FrameRing` waiters use `asyncio.Condition` (A-10); frame decode and crop compare off the event loop (P-01) | Latency bench no worse; CPU lower in idle bench |

## M5 — Policy engine v2 and audit log (P1)

**Deliverables:**
- A `policy/` package with:
  - action normalisation into `Action(kind, target, app, text, url, chord)`;
  - categories `send | delete | pay | credentials | shell | settings | egress | misaligned | benign`;
  - a rule pipeline:
    1. hard deny;
    2. client-mirrored floor;
    3. category classifier, combining model and heuristic;
    4. task-alignment check;
    5. per-app policy from user settings;
  - decision `allow | ask | deny` with a reason and evidence;
  - fail-closed on any error.
- An append-only, redacted audit log (JSONL with a hash chain) of every policy decision and confirmation answer.

**Acceptance:**
- Every finding S-01, S-02 and S-14 has a policy test.
- The existing gate tests pass unchanged or are migrated one to one.
- Benign-task false-positive rate is measured on a scripted corpus and recorded.

| Task | Description | Acceptance criteria |
|---|---|---|
| T5.1 ✅ | `Action` normalisation (kind, target, app, text, url, chord) and a heuristic category classifier with evidence | Every command verb normalises; each category has classifier tests |
| T5.2 ✅ | Rule pipeline: hard deny → client-mirrored floor → classifier → task alignment → per-app policy; decisions carry a reason, evidence and the deciding stage; fail closed on any error | Existing gate tests pass unchanged; an exception in any stage asks |
| T5.3 ✅ | D-012: Drive refused without a model decider; blind actions ask in Background (S-01) | S-01 policy tests; migrated tests listed one to one |
| T5.4 ✅ | S-02: terminals and script runners (T2.3), data egress in links, settings apps | S-02 policy tests per category |
| T5.5 ✅ | S-14: app-supplied names cannot loosen a decision or disguise the confirmation text | S-14 policy tests |
| T5.6 ✅ | Task-alignment check (`misaligned`) in the same decider call as the risk question | No extra decider round trip; misaligned actions ask |
| T5.7 ✅ | Per-app policy from user settings: tighten only (ask or deny per category or app) | Config tests; a looser setting is refused |
| T5.8 ✅ | Append-only redacted audit log (JSONL, hash chain) of every decision and confirmation answer; `skydive audit verify` | A tampered or truncated log fails verification; no typed text or key in the log |
| T5.9 ✅ | Benign-task false-positive rate on a scripted corpus | Rate measured and recorded, with and without a model decider |

## M6 — Model router (P1)

**Deliverables:**
- `ProviderCapabilities` (vision, tools, coordinate space, context, cost table, streaming).
- Declarative presets for OpenAI-compatible vendors (replacing the one-module-per-gateway PRs #27, #170, #444, #546, #641, #649, #396).
- Fallback chain on 429, 5xx and timeouts (#137).
- Native tool-call mode next to the line grammar.
- Cost meter with a daily cap (#152).
- `openai_responses.py` moved onto the shared `_http` client (#656, #433).

**Acceptance:** fallback proven with mocked failures; cost recorded per task; every adapter passes one shared conformance test.

| Task | Description | Acceptance criteria |
|---|---|---|
| T6.1 ✅ | `ProviderCapabilities` (vision, tools, coordinate space, context, streaming, audio) read the same way for every adapter | Every adapter reports capabilities; the planner reads them from one place |
| T6.2 ✅ | One shared conformance test for every adapter (streams text, marks timing, scrubbed `ProviderError` on HTTP errors, flags truncation) | Every adapter in `VENDORS` passes it with mocked HTTP |
| T6.3 ✅ | `openai_responses.py` on the shared `_http` client (#656, #433) | Pooled client, same SSE reader as the other adapters |
| T6.4 ✅ | Declarative OpenAI-compatible presets: a gateway is a table row (base URL, key env, headers, payload extras, coordinate space), not a module | OpenRouter and DeepSeek become presets with unchanged behaviour; new presets need no code |
| T6.5 ✅ | Fallback chain on 429, 5xx and timeouts before the first token (#137) | Proven with mocked failures; never after a token streamed |
| T6.6 ✅ | Cost meter per task and a daily cap (#152). Prices come only from the user's config or the public catalog | Cost recorded per task; a task past the cap is refused; no invented prices |
| T6.7 ✅ | Native tool-call mode next to the line grammar: command tools for providers that declare tools; tool calls become lines and pass the same parser and gate | Opt-in; tool calls and text lines reach the gate identically |

## M7 — Perception and grounding (P1)

**Deliverables:**
- Element ranking by request (#127).
- Set-of-mark numbered overlay on frames (#125).
- On-device OCR fallback when the AX tree is thin (#123, upstream #611/#668; OCR click path behind policy).
- All displays in one turn (#126, #657, with a per-display stale check).
- Never-touch apps blacked out and refused (#150).

**Acceptance:** an offline grounding benchmark on FixtureApp and recorded frames shows the accuracy change; numbers are published only from real runs.

| Task | Description | Acceptance criteria |
|---|---|---|
| T7.1 ✅ | Element ranking by request (#127): rows scored by word and near-word match with the task and the last note; the focused element, dialog rows, rows the task quotes and rows acted on recently always kept; a row budget (`element_budget`) | Ranking tests; the parser and the safety gate still see the whole table |
| T7.2 ✅ | Set-of-mark overlay (#125): numbered marks drawn on the planner's copy of the newest frame, for the rows the prompt shows (`marks`, off by default) | The gate, verifier, `copy` and logs keep the unmarked frame; mark placement tested |
| T7.3 ✅ | On-device OCR fallback (#123): macOS Vision on the brain host when a target app's table is thin; a text row is clicked at its centre as a pixel click | Text rows never reach the client as element ids; an OCR click is a blind click (D-012) and its text can only tighten the gate |
| T7.4 ✅ | Never-touch apps (#150): `never_touch` (tighten only); the brain refuses input in them and `open` of them; the macOS client blacks out their windows and refuses input aimed at them; a client that cannot black them out gets no whole-screen session while the list is set | Policy tests; Swift mask and hit tests; fails closed |
| T7.5 ✅ | All displays in one turn (#126): an opt-in composite frame of every display from the macOS client, each display's rectangle in the frame metadata; the brain names the displays in the prompt and checks staleness per display | Mapping and composite tests; a change on one display does not make lines aimed at another stale |
| T7.6 ✅ | Offline grounding benchmark: element recall within the budget, OCR hit rate, mark legibility (marks read back by OCR), never-touch leak | Numbers from real runs only, recorded in `progress.md` |

## M8 — Verification and recovery (P1)

**Deliverables:**
- Pre-send target check and post-action evidence (#131; re-implement #188 so it only adds caution).
- Ask-when-unsure threshold (#132).
- Undo of the last typed or changed step (#133).
- Context compaction (#136).
- Distinct terminal states with user-visible reasons (#96).
- Takeover wins over in-flight verification (#495).

**Acceptance:** scripted failure scenarios end in the right state, with a receipt.

| Task | Description | Acceptance criteria |
|---|---|---|
| T8.1 ✅ | A stop or a takeover wins over an in-flight completion check (#495, idea from @Theskr142's PR): checked after the early check, after the done check and after the speculative turn is cancelled. A stop keeps its reason; a takeover discards the done claim, gives the unused turn back and forgets the field the dropped turn planned to type in | Scripted cases: high, low and missing scores with a stop or a takeover, the last turn, a stop during stream cleanup, the first key after a takeover |
| T8.2 ✅ | Distinct terminal states with user-visible reasons, and a receipt (#96): every run ends with a status and a plain reason; the receipt holds the request, mode, ending, each line with its verdict and result (typed text masked), the confirmations and the done check. The run log keeps it; `task.updated` carries the ending and reason; the CLI and the macOS task list show the reason | Every status has its own reason; receipt fields tested; spec, brain and Swift agree |
| T8.3 ✅ | Pre-send target check (#131; re-implements the idea of #188 by @giampaolocasolla so it only adds caution): before a line the gate marks as a send, the recipient named in the task is compared with the visible recipient and header fields. Mismatch: denied with the evidence, the model replans (with confirmations off too). Unsure or match: the evidence is added to the confirmation. The done check gets the expected evidence | No decider call and no change for lines that are not sends; mismatch denies; match and unsure only add words; local heuristic only |
| T8.4 ✅ | Ask when unsure (#132): when the decider resolves "this" or "that" below `act_min_confidence` (default 0.6, 0 turns it off), the first acting line on any candidate asks with the confidence; yes runs it, no denies it and the model replans | The low-confidence path asks and the high one does not; the confidence is in the run log; holds with confirmations off because its own setting turns it off |
| T8.5 ✅ | Undo of the last typed or changed step (#133): a per-session journal of acting lines; "undo", "undo that", "take that back" (and Spanish) press the platform's undo shortcut in the app that got the typing, through the gate. After a send, delete, payment, credential entry or a non-editing step it says what it cannot undo and does nothing | Journal rules tested; no model or key needed; a refused undo posts nothing |
| T8.6 ✅ | Context compaction (#136): prompt size per turn in the run log (reported tokens, else an estimate); confirmed steps and notes past the prompt's windows fold into one progress line instead of being dropped; past `compact_at` of the model's window (config, adapter or cached catalog) the prompt sheds history frames and element rows. Deterministic, no extra model call | The prompt after the threshold is smaller; the task list and notes survive; every compaction logged |
| T8.7 ✅ | Scripted failure scenarios: the full brain with the scripted model through every ending (error, max_turns, timeout, stuck, stopped, unverified, asked, takeover during the done check, target mismatch, unsure ask, refused undo) | Each ends in the right state with a receipt |

## M9 — Voice experience (P2)

**Deliverables:**
- Streaming STT where providers support it.
- Barge-in on spoken replies (#149).
- Voice yes/no for confirmations (#148), never for categories marked "click only".
- Dictation shortcut (#147).
- Custom vocabulary (#146).
- Hands-free opt-in with a visible microphone indicator (#145, #585 after a security review).
- Voice fails closed on incomplete decisions (#445).
- Multi-channel input fix (#713).
- Memory fix for long utterances (#674).

**Acceptance:** offline voice scenarios (synthetic audio, scripted speech-to-text and decider) pass; no microphone
is opened that the user did not allow; nothing spoken can confirm what only a click may confirm.

| Task | Description | Acceptance criteria |
|---|---|---|
| T9.1 ✅ | Voice fails closed on incomplete decisions (#445, idea from @Theskr142's PR): a partial starts a task only with a valid answer to both questions; a missing or invalid answer leaves the final transcript to be judged afresh | Scripted deciders: one answer, wrong kinds, out-of-range values, reverse order |
| T9.2 ✅ | No whole-utterance copy between partials (#674, idea from @Theskr142's PR): the detector hands out a snapshot only when a partial will be transcribed | Snapshot count and bytes copied drop for long speech; events and audio unchanged |
| T9.3 ✅ | Multi-channel input fix (#713, the fix by @jiangjiangshishi123): discrete multichannel microphones map their first channel instead of converting to silence | Synthetic 3- and 9-channel inputs keep the tone on channel 0 |
| T9.4 ✅ | Custom words (#146): a capped list in the config, sent to speech-to-text where the backend takes a prompt, and close mishearings corrected afterwards | Words reach the request (mock transport); only near matches change; capped |
| T9.5 ✅ | Voice yes/no for confirmations (#148): while a confirmation is open, a short spoken yes or no answers it; anything else is ignored; never for credentials or payments ("click only"); off switch | Yes runs, no cancels, unclear does nothing, click-only categories ignore speech |
| T9.6 ✅ | Dictation (#147): a dictation press types its cleaned transcript into the focused field as one `type` line through the gate, never a task; spoken punctuation, fillers dropped; secure fields refused | Never starts a task; punctuation and filler rules; line breaks still ask |
| T9.7 ✅ | Barge-in on spoken replies (#149): replies speak sentence by sentence as they arrive; holding the talk key (or speaking in hands-free) stops playback and drops queued sentences; no microphone opened only for barge-in | Sentence splitting and stop behaviour tested on the client |
| T9.8 ✅ | Hands-free opt-in (#145; the design of #585 by @ThalesMMS reviewed, not imported): off by default, a constant listening indicator, every utterance through the addressed-to-agent check, optional wake word, auto-off after quiet and on screen lock | Off by default; dropped speech visible; wake word; auto-off; Esc twice and "stop" |
| T9.9 ✅ | Streaming speech-to-text where the provider supports it: partials from a streaming backend instead of re-transcribing the whole utterance | A streaming backend's partials reach the pipeline; others unchanged |

## M10 — Native app quality and UX (P2)

**Deliverables:**
- `AppState` split into feature stores.
- Swift 6 language mode with strict concurrency.
- Receipts view (#144).
- Diagnostics bundle with adversarially tested redaction (#153, #394).
- Clear error reporting.
- Localization scaffold (#159).
- Settings for provider presets and fallback.
- History without plaintext typed text.

**Acceptance:** the app keeps no typed text at rest; a run's receipt is viewable and exportable; a diagnostics bundle
leaks no canary key or typed text; Swift and Python suites pass.

| Task | Description | Acceptance criteria |
|---|---|---|
| T10.1 ✅ | History without plaintext typed text: step lines are masked before they are stored, and history files written before are masked when loaded | A typed canary never reaches history.json; older files are cleaned on load |
| T10.2 ✅ | Receipts view (#144): the brain sends each finished run's receipt (`task.receipt`, capability-gated); History shows it and exports one Markdown file | Receipt decoded, shown and exported; typed text masked; older brains still work |
| T10.3 ✅ | Diagnostics bundle (#153; idea from upstream #394): `skydive doctor --bundle [PATH]` writes a zip of versions, doctor output, permissions, the brain log tail and the last run's timings, redacted; the app's Help menu saves one | Exact entries; canary key and typed text absent; nothing uploaded |
| T10.4 ✅ | Clear error reporting: the popover keeps the last problem in full (the overlay shows 40 characters), with a copy button | Full message shown and copyable; cleared on the next success |
| T10.5 ✅ | Settings for the fallback chain: an ordered list of planners in Settings > Models, passed to the brain the app starts | Saved, validated, reaches the brain's config |
| T10.6 ✅ | Localization scaffold (#159): a String Catalog for the app, English source, Spanish and French for the menu-bar popover and onboarding; a test fails on a missing translation | Catalog loads; two languages complete for the covered views; test catches gaps |
| T10.7 ✅ (partly) | Swift 6 language mode and strict concurrency for the core module, and the history and voice state moved out of `AppState` into stores (done: the core module; not done: the other modules and the AppState split, P-24) | Core builds in Swift 6 mode with no data-race diagnostics; suites pass |

## M11 — Automation layer (P2)

**Deliverables:**
- Routines with review before save (#138, #745).
- Recording by demonstration (#139).
- Schedules with brain-enforced first-run dry-run and an unlocked-session check (#140; #749 needs the brain to enforce that first run).
- Watchers (#141).
- Request queue (#142).
- macOS Shortcuts actions, opt-in (#155, #678).
- `skydive://` URL scheme (#156).
- External MCP servers as tools with a per-tool allow-list (#158, #474, #471).

Routines that replay without the model, offered for review after a successful task (#138), are already in SkyDive
(`storage/routines.py`, `gateway/routine_runner.py`); M11 builds on them.

| Task | Description | Acceptance criteria |
|---|---|---|
| T11.1 ✅ | Request queue (#142): requests made while a task runs wait in order (at most 5) instead of being refused; each runs after the one before ends; a stop clears the queue; the task list shows them as queued | Order kept; stop clears; queue capped; a failed task does not run the rest unless the user asks |
| T11.2 ✅ | `skydive://ask?text=...` links (#156): open the popover with the request filled in; never run it by themselves | A link fills the box and runs nothing; long or malformed links refused |
| T11.3 ✅ | Schedules (#140; the app slice of #749 reviewed): a saved routine on a schedule; the brain enforces that a schedule's first run is a dry run, and refuses a scheduled run while the session is locked or asleep | First run dry-run enforced by the brain; locked session refused; schedules listed and removable |
| T11.4 ✅ | Watchers (#141): "tell me when X appears": a watcher checks frames with the decider at a bounded rate and notifies (never acts) when the condition holds | Bounded checks; notifies once; stops on demand and after a timeout |
| T11.5 ⏸ (P-26) | Recording by demonstration (#139; the brain slice of #745 reviewed): the user's own clicks and keys in the target app become a routine candidate, reviewed before save | Recorded steps become portable routine steps; typed text masked; review before save |
| T11.6 ✅ | External MCP servers as tools (#158; #471 and #474 reviewed): stdio MCP servers named in the config, each tool allowed one by one; every call goes through the safety gate | Only allowed tools offered; each call gated and audited; a server that fails is dropped |
| T11.7 ⛔ blocked (P-27) | macOS Shortcuts actions (#155, #678): only if App Intents register in a SwiftPM-built app; otherwise recorded as blocked | Works from Shortcuts, or a recorded reason why not |

## M12 — Protocol v2 (P2)

Typed actions with policy annotations, an auth handshake, a closed error enum and generated types for Swift and
Rust, as sketched in SYSTEM_ARCHITECTURE §2.3. The v1 adapter is kept for one release.

The additive parts come first; the breaking ones (typed actions replacing command lines, dropping v1) need their own
design review before they start.

| Task | Description | Acceptance criteria |
|---|---|---|
| T12.1 | Closed error enum: every `error` event code the brain can send is listed in the spec, with what a client should do; the brain's events are validated against it | A test finds every code the brain emits and fails on one the spec does not list |
| T12.2 | Generated wire types: Swift and Rust types for the brain-to-client events generated from the spec, checked in CI against the hand-written ones until they replace them | Generator in `tools/`; CI fails when generated and spec disagree |
| T12.3 | Typed actions with policy annotations: each `computer.commands` line also carries its action kind, target and the gate's categories, so clients and receipts need not re-parse lines (additive in v1) | Spec, brain, Swift and Rust agree; v1 clients ignore the fields |
| T12.4 | v2 design review: typed actions as the only form, the auth handshake as the first frame, the v1 adapter for one release | A written decision; no code before it |


## M13 — Windows and Linux parity (P3)

Most of this milestone needs real Windows and Linux desktops, signing keys or owner decisions. These tasks can be
built and tested from the development Mac (fakes, cross-target type checks) and on CI's Windows and Linux runners.
The rest stay listed below with what blocks them.

| Task | Description | Acceptance criteria |
|---|---|---|
| T13.1 | Protocol v2 endpoint and typed commands, if D-027 is accepted | Blocked on D-027 |
| T13.2 | Live monitor layout on Windows (upstream #748): the monitors are read again for every frame; a monitor that moved, resized, changed or went away loses its capture stream | The change detection is unit-tested; the Windows code type-checks; a real rearrangement is not testable on CI runners (one monitor) |
| T13.3 | Background mode and the foreground on Windows (upstream #747): a background action that takes the foreground turns takeover on for the rest of the run; a `SetFocus` the foreground app blocked is refused as `ax_focus_failed` instead of reported as done | Core rule tested with fakes; Windows code type-checks; the Windows e2e tests do not exercise element focus |

Blocked here: Drive mode (the consent flow and a run on a real desktop, `runner.rs`), the drawing overlay and voice
output (#161) (native UI and audio on each OS), `open` (a launcher design for what a name may resolve to), Wayland
runtime checks, owner-only ACLs (#575, #632), the Codex trust check on Windows (#282,
#633), signed MSI and AppImage.

**Deliverables:**
- Drive mode with held-input tracking.
- Drawing.
- Voice output (#161).
- `open`.
- Display-layout refresh (#748).
- No focus stealing in Background mode (#747).
- Wayland runtime verification.
- Owner-only ACLs on Windows (#575, #632, after testing on real hosts).
- Codex trust check on Windows (#282, #633 after review).
- Signed MSI and AppImage.

## M14 — Trusted distribution (P2)

| Task | Description | Acceptance criteria |
|---|---|---|
| T14.1 | Release gated on CI: nothing is built from a tag whose commit is not on main or has no successful CI run | `tools/ci/release_gate.py` with tests; every build job in `release.yml` needs it; workflow lint passes |
| T14.2 | Hashed installs for the AppImage and MSI brains: the DMG's hash lock, filtered per OS, `--require-hashes` from PyPI, the brain offline | Tests on the filter and the scripts; the locked wheels for Linux and Windows download and match their hashes |

Blocked here:
- Developer ID signing and notarization need the owner's Apple certificate and notary key, set in the `release`
  environment; the workflow already uses them when present.
- A signed SHA256SUMS and an update key in `system/update_keys.json` need a key the owner generates and keeps
  offline.
- A Homebrew tap and an install domain need a repository and a domain the owner creates.

**Deliverables:**
- Developer ID signing and notarization.
- SHA256SUMS signed with an offline key.
- An update key shipped in `system/update_keys.json`.
- Release workflow gated on CI success for the tagged commit.
- Hashed installs for the MSI and AppImage brains.
- A Homebrew tap.
- An owned install domain.

## M15 — Ecosystem (P3)

Each part widens what SkyDive can reach or who can reach it, so each starts with a written design and an owner
decision, as T12.4 did. No code before the decision.

| Task | Design question to settle first | Then |
|---|---|---|
| T15.1 Browser lane (#135; ideas from upstream #728, #742) | Which browser and profile SkyDive may attach to over CDP (a separate profile only, never the user's own with its sessions); how page text reaches the planner as untrusted data; DOM roles kept out of the gate's fast path; how Private mode and never-touch apply to tabs | The lane behind a capability, gate categories for page actions, tests against a local headless browser |
| T15.2 Phone pairing (#154; upstream #673 rejected as built) | Mutual authentication with keys exchanged in person (QR); what a phone may do (watch, stop, answer low-risk questions) and never do (approve send, delete, pay or credentials); revocation | Pairing and the limited remote surface, with tests that high-risk approvals stay local |
| T15.3 Plugin and tool SDK | Whether plugins are only MCP servers (D-026 already gates them) or a new in-process kind; if new, what they may import and how they are reviewed | Probably documentation and templates for MCP servers under D-026, not a new runtime |
| T15.4 MCP registry entry (#163) | Publishing SkyDive's MCP server to a public registry is an outward step for the owner to take | The entry text and checks; the owner publishes |

**Deliverables:**
- Browser lane over CDP (#135; #728 and #742 with DOM roles excluded from the gate fast path).
- Phone pairing redesigned with mutual authentication and no remote approval of high-risk categories (#154; upstream #673 rejected as built).
- A plugin and tool SDK.
- An MCP registry entry (#163).

---

## First five tasks to implement

| Order | Task | Why first |
|---|---|---|
| 1 | **T2.1** MCP decider/provider downgrade and test-only fakes | Smallest change that closes a verified bypass; touches few files |
| 2 | **T2.2** Shell deny-list bypasses | Verified bypasses with ready test strings from upstream PRs; contained in `policy/gate.py` |
| 3 | **T3.3** Parser rejects trailing tokens | Prose turning into `press delete` is a correctness and safety bug in one place |
| 4 | **T2.4** Fail closed without a model decider | Largest real-world safety gap; builds on T2.2 tests |
| 5 | **T2.5** Authenticated brain session | Closes the local attack surface; needs Swift and Python together, so it follows the smaller Python-only fixes |

T0.4 (Rust toolchain) and T0.6 (repository and CI) run alongside these as soon as the owner provides the
repository and confirms installing the Rust toolchain.
