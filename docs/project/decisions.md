# Decisions

Architecture and process decisions, newest last. Status: **Proposed** (needs owner sign-off), **Accepted**, or
**Superseded**. An Accepted decision changes only by a new entry that supersedes it.

---

## D-001 — Product name "SkyDive" (Accepted 2026-12-15; **superseded the same day**: the owner chose "skydive" as the name everywhere, see D-016)

- **Decision (owner).** Option (c): SkyDive stays the internal codename for documents, branches and plans. The
  public name is still to be chosen. M1 renames public surfaces (package, CLI, bundle IDs, env vars, data folders)
  only once it exists, so M1 stays blocked on choosing the public name.

- **Context.** The brief names the project SkyDive. Upstream markets itself as "the #1 open-source alternative to
  **OpenAI Skydive**" (README line 15 and the comparison pages in `docs/`). "Skydive" is therefore the name of a
  competing commercial product, and one upstream issue (#423) already calls it "the original skydrive".
- **Risk.** Shipping an open-source desktop agent named SkyDive invites trademark and confusion problems:
  - users will assume an affiliation with OpenAI;
  - app stores and package registries may refuse or take down the listing;
  - a forced rename after release breaks bundle IDs, Keychain items, data folders and user trust.
- **Options.**
  - (a) Choose a distinct name before M1.
  - (b) Keep SkyDive after a trademark search and legal advice.
  - (c) Keep SkyDive as an internal codename only.
- **Recommendation.** (a) or (c): choose the public name before M1 starts.
- **Status.** M1 (rename) is **blocked** on this decision. All other work proceeds, using "SkyDive" in documents
  as a working name.

## D-002 — Documentation layout (Accepted)

The second brief's layout (`docs/reports/baseline-audit/`, `docs/architecture/`, `docs/project/`) is canonical. The first brief's
files map as follows; none are duplicated:

| First brief | Canonical location |
|---|---|
| `docs/ARCHITECTURE.md` | `docs/architecture/SYSTEM_ARCHITECTURE.md` |
| `docs/TECHNICAL_AUDIT.md` | `docs/reports/baseline-audit/master-audit.md` + `technical-debt.md` + `feature-inventory.md` + `file-inventory.md` |
| `docs/ROADMAP.md` | `docs/project/roadmap.md` |
| `docs/SECURITY.md` | `docs/reports/baseline-audit/security-audit.md` (root `SECURITY.md` stays the disclosure policy) |
| `docs/UPSTREAM_PR_AUDIT.md` | `docs/reports/baseline-audit/upstream-review.md` |
| `docs/guides/development.md` | `docs/guides/development.md` (created) |

`docs/` also hosts the inherited GitHub Pages site. It will be moved to `site/` in M1, so that engineering docs and
the product website are separate.

## D-003 — Repository and remotes (Accepted)

- **Superseded on 2026-12-15 by D-015** (repository rebuilt with no upstream remote or history). Originally: the local clone kept upstream as remote `upstream`, fetch-only; its push URL was set to an
  invalid value so nothing can be pushed to the original author's repository.
- **Branches.** Work happens on feature branches (`skydive/<milestone>-<topic>`).
- **Owner input needed.** No SkyDive GitHub repository has been created or pushed to. The owner needs to supply the
  target repository, and this needs owner authorization (task T0.6).
- **History.** Upstream history is kept intact. We never rewrite it, and add our commits on top.

## D-004 — Do not adopt the proposed top-level tree wholesale (Superseded by D-016)

- **Context.** The brief proposes `core/`, `providers/`, `computer/`, `voice/` and so on at the top level.
- **Decision.** Keep `src/<package>`, the macOS Swift package, `clients/` (Rust) and `protocol/`. Restructure
  *inside* the Python package (target layout in SYSTEM_ARCHITECTURE §2.4). Move files only within the milestone
  that changes them.
- **Why.** The DMG packager, installers, CI workflows, protocol tests in three languages, and roughly 450 open
  upstream PRs reference current paths. A mass move would cost weeks of fixes and make upstream fixes impossible to
  port, and buys nothing the in-package restructure doesn't.

## D-005 — Order: safety and correctness before rename (Accepted)

- **Context.** The brief orders work as branding first, then build reliability, then architecture, and so on.
- **Decision.** M2 (safety) and M3 (correctness) run before M1 (rename).
- **Why.** They don't depend on the name, they close verified risks, and M1 is blocked by D-001. A rename afterwards
  is mechanical.

## D-006 — Integrating upstream contributions (Accepted)

- **Cherry-pick or patch** (keeps the author as committer of record) when the PR applies and is the right design; or a SkyDive commit with a `Co-authored-by:` trailer (used for the rebuilt history, D-015).
- **Re-implement** when it doesn't apply or needs redesign. Then credit the contributor:
  - with a `Co-authored-by:` trailer when their code is substantially reused;
  - with "Based on upstream #N by @user" in the commit body when only the idea is reused.
- **Record** every integration in `docs/upstream-integrations.md`.
- **Licence.** All upstream contributions are under the repository's MIT licence. The upstream copyright notice is
  preserved in `LICENSE` and `NOTICE`.

## D-007 — Safety direction: policy engine, fail closed (Accepted)

- **Decision.** Replace keyword blocklists as the primary control with a policy engine (M5) that:
  - classifies actions into categories;
  - checks task alignment;
  - applies per-app policy;
  - fails closed whenever it cannot judge.
- **What stays.** Blocklists remain as a backstop. M2 delivers the fail-closed behaviour on the current gate first.

## D-008 — Authenticated brain sessions (Accepted)

A per-launch secret is generated by the client that starts the brain and is passed over stdin. It is required in
`session.create` and compared in constant time. Any non-loopback bind needs an explicit flag plus the token. This
closes S-03 without adding dependencies.

## D-009 — Decision-model timeout asks the user (Accepted)

- **Decision.** When the risk decider times out, errors or returns a malformed answer, the action asks the user.
  Upstream deliberately falls back to the offline heuristic; upstream #33 proposed refusing.
- **Why.** Asking is the fail-closed choice that still lets the user proceed.

## D-010 — No new dependencies in P0 (Accepted)

M0–M3 add no runtime dependencies. Later additions need an entry here with the reason, licence and pin.

## D-011 — Upstream is an export, not a development history (Accepted)

The upstream repository is a public export from a private repository: tests cite commits and files that are absent,
and comments mention a "dev repo". We don't infer development history from it, and SkyDive's own history starts at
the first SkyDive commit on top of `736c837`.

## D-013 — Clean public history (Accepted 2026-12-15, owner)

- **Decision.** The public SkyDive repository starts with one genuine initial commit, the project at first
  release. No upstream commits, branches, tags or PR refs are pushed to it.
- **Provenance.** Provenance lives in `NOTICE`, `LICENSE` (upstream MIT text verbatim), `docs/PROVENANCE.md`,
  `CONTRIBUTORS.md` and `docs/upstream-integrations.md`.
- **The working clone and its history are kept** as a private backup. Nothing is deleted or rewritten, and nothing
  is pushed to the original repository.
- **Execution.** Execution needs owner approval at the time it runs. The plan and checklist are in
  [public-release-plan.md](public-release-plan.md).

## D-014 — Authentication by default for every brain (Proposed; plan in IMPLEMENTATION_PLAN M2a)

- **Today (T2.5).** App-started brains require auth. Hand-started brains accept unauthenticated clients, with a
  log line, unless started with `--require-auth`; with `--allow-remote`, auth is always required.
- **Proposal.**
  - **Phase A (no Rust needed):** flip the default to required, add `--allow-unauthenticated` for the packaged
    Windows/Linux launchers and test harnesses.
  - **Phase B:** the Rust clients send proofs.
  - **Phase C:** remove the flag from shipped launchers.
- **Constraint.** This does not break the preview clients: their launchers opt in until phase B ships.

## D-012 — What the gate does when no model can see the screen (Accepted 2026-12-21, owner: option (c) for Drive, (a) for Background)

- **Context.** S-01: with no model decider (no OpenAI key, `decider = "local"`), a text-only decider or a failed
  one, the risk score comes from a keyword list that cannot read most languages, icon buttons or unlabeled
  controls ("Invia", "Approve", "Merge" and "Skicka" all pass).
- **Prototype.** Built on a side branch that was lost with the original .git on 2026-12-15; it is about 60 lines and can be redone from this description. With no model watching, these ask:
  - clicks, button presses, drops and mouse releases;
  - Return or Space outside a search field;
  - web and mail links.

  Typing into fields, focusing text fields, scrolling and moving don't. Instant commands are exempt.
- **Impact.** 46 existing tests encode the opposite upstream design and fail. Users without a model decider would
  see a question for nearly every click.
- **Options.**
  - (a) Adopt the prototype and update the tests.
  - (b) Adopt it only in Drive mode; Background keeps today's behaviour plus a visible "offline safety check"
    warning.
  - (c) Refuse acting modes (Background, Drive) without a model decider; dry-run and Guide still work.
  - (d) Keep upstream behaviour and only show the warning.
- **Recommendation.** (c) for Drive and (a) for Background. With a vision-capable decider configured, nothing
  changes. The onboarding flow should make configuring a decider part of choosing a model, so few users ever see
  the offline path.
- **Decision (owner, 2026-12-21).** The recommendation. Without a model decider:
  - Drive is refused;
  - in Background, the "blind" actions listed above ask;
  - Dry-run and Guide are unchanged.

  Implemented in M5 (T5.3), with the existing tests that encode the upstream design migrated.
- **Consequence: the planner's model as the checker (2026-12-23).** The Mac app has no setting for the safety
  model, and the default one is OpenAI's. An owner with only an Anthropic key was refused Drive, and every
  Background task ended unverified. Now, when the default checker has no key, the brain uses the planner's own
  model as the checker (`structured:<planner spec>`) if the planner's vendor has a key and the model takes images.
  Otherwise it uses the offline checker, as before. A checker the user configured is never replaced. The brain
  prints which checker it uses when it starts.
  - Planner and checker from the same vendor, often the same model, are less independent than a separate model:
    they can share blind spots, and a page that misleads the planner may mislead the check too.
  - It is still strictly better than the offline checker, which cannot see the screen at all. That model already
    receives the screen, so no new company sees it.
  - A separate checker (`decider = "openai:gpt-6-luna"` with its key) remains the stronger setup.
  - Keyless planners never become the checker: scripted fakes, local servers that may run a text-only model, and
    the ChatGPT plan.

## D-015 — Local repository rebuilt with only SkyDive's own commits (Accepted 2026-12-15, owner)

- **Context.** At about 20:49 on 2026-12-15 the clone's `.git` folder was deleted by something outside the work
  session. No command in the session removes files, and the Swift test script and the tests were checked. The
  working tree survived and was backed up to `freefall-worktree-backup-20261215-205144.tgz`.
- **Decision (owner).** Rebuild only SkyDive's own commits, nothing else:
  - no upstream history, branches, tags, PR refs or remote;
  - the first commit is a plain snapshot of upstream `736c8378bb37fabd003f4554ce3ec6a4c71f6af8` (MIT), labelled
    as such;
  - then one commit per task, rebuilt from the preserved tree with real dates and "rebuilt" notes;
  - upstream contributions inside those commits credit their authors with `Co-authored-by:` trailers (GitHub
    noreply addresses) and PR numbers.
- **Lost.** The T2.4 prototype branch (design kept in D-012) and the earlier per-commit authorship of the five
  cherry-picks (credited by trailers now).
- **Consequence.** The upstream repository is now referenced only by URL and commit, in NOTICE-to-be,
  public-release-plan.md, upstream-review.md and upstream-integrations.md. Reviewing new upstream PRs needs a
  separate scratch clone; it is never added to this repository.

## D-016 — Full restructure and rename to SkyDive (Accepted 2026-12-15, owner)

- **Decision (owner).** Reorganize the whole repository and rename the project to SkyDive everywhere.
  - **Spelling:** `skydive` in package, command, env vars and data folders; "SkyDive" in prose and type names.
  - **Clean break:** no compatibility aliases for the old names.
  - **Rust toolchain:** installed so the Rust clients are built and tested.
- **Layout.**
  - **Top level:** `engine/` (Python package `skydive` and its tests), `macos/`, `native/`, `spec/`, `tools/`,
    `docs/`.
  - **Engine packages:** `agent`, `gateway`, `policy`, `control`, `perception`, `models`, `voice`, `live`,
    `pointer`, `storage`, `system`, `interfaces`, with absolute imports.
  - **Swift modules:** SkyDiveCore, SkyDiveDesktop, SkyDiveApp, skydive-agent, with feature folders.
  - **Rust crates:** skydive-client-core, skydive-windows, skydive-linux.
- **Why D-004 no longer holds.** D-004 avoided a mass move to keep upstream PRs portable and the tooling stable. The
  owner has since decided on an independent history (D-013, D-015), so porting upstream PRs as patches is no
  longer a goal, and the move was done in one validated step with every suite green.
- **Behaviour.** Behaviour is unchanged. Identity changes:
  - command `skydive`, `SKYDIVE_*` variables, `~/.skydive`, `~/.config/skydive`;
  - bundle IDs `ai.skydive.*`, `SkyDive.app`;
  - `urn:skydive:protocol:v1`, session-auth roles `skydive-client:` and `skydive-brain:`.

  The updater and the release installer take the release repository from `SKYDIVE_RELEASE_REPO`; the default names
  no real repository.
- **Removed.** The original product website and comparison pages, the original brand images, and a test for a
  script not in the repository.
- **Kept.** The upstream MIT notice in `LICENSE`, a new `NOTICE`, and the baseline audit as a dated report with a
  path map.
- **Trademark risk (D-001) remains.** "SkyDive" is also the name of an OpenAI product.

## D-017 — Independent branding pass (Accepted 2026-12-15, owner)

- **Done.**
  - New visual identity: a delta-wing mark (`SkyDiveMark`), a teal and indigo palette, a new app icon, a new Linux
    icon, and the companion and menu-bar icon redrawn.
  - The project folder renamed to `skydive`, with the virtual environment recreated.
  - Product version reset to 0.1.0.
  - The unused Apple Events entitlement removed.
  - Legacy references to the original project's issues, PRs and export process removed from code and tests.
  - Dead code removed.
  - The baseline audit reports and the upstream-integrations page removed; their open items now live in
    `backlog.md`.
- **Not done, on purpose.** The owner asked to remove LICENSE, NOTICE and copyright files where legally permitted.
  - The MIT License of the inherited code requires its copyright and permission notice in all copies, so `LICENSE`
    stays, with both copyright lines.
  - `NOTICE`, which no licence required, was replaced by `THIRD_PARTY_NOTICES.md`. That file states the inherited
    origin, credits the included community contributions, and lists every dependency's licence and the
    obligations for redistributing builds (including the IJG statement for jpeg-encoder).

## D-018 — Publish SkyDive's own commit history (Accepted 2026-12-20, owner)

- **Decision (owner).** Push the local `skydive/develop` history, as multiple commits, to
  https://github.com/abhiishek340/skydive as `main`, instead of the single squashed initial commit planned in
  D-013.
- **Why this still meets D-013's goals.**
  - The history holds no upstream commits, branches, tags or PR refs. Its first commit is the labelled plain
    snapshot of the original code (D-015), and every later commit is real SkyDive work with real dates.
  - Contributors keep their credit through `Co-authored-by` trailers and `THIRD_PARTY_NOTICES.md`.
- **Checks before the push:**
  - a full backup bundle;
  - gitleaks over all 12 commits and the working tree: no leaks;
  - personal paths removed from the documents;
  - only `skydive/develop` pushed: no other local branch, and no tags.

## D-019 — Accept pillow advisory CVE-2026-137940 until a fixed release ships (Accepted 2026-12-21, owner)

- **Context.** The dependency audit (`make ci-deps`, pip-audit) flagged `pillow==13.0.0` for CVE-2026-137940
  (GHSA-rr9w-vmjp-9cg9). `ImageMath`'s integer divide and modulo check for a zero divisor but not for
  `INT32_MIN / -1`, which traps. A crafted 32-bit signed TIFF can supply that value. The advisory lists no fixed
  version. The audit failed every CI run, `main` included.
- **Reachability.** SkyDive never calls `ImageMath`. Client frames are decoded with `formats=["JPEG"]` when they
  arrive (`gateway/session.py`), and the CLI's frames are JPEGs it encodes itself. The crash needs both a TIFF
  and an `ImageMath` divide, so it is not reachable in this code base today.
- **Decision (owner).** Ignore this one advisory, by its id only (`AUDIT_IGNORE` in the Makefile), for the Python
  pins and the DMG's brain lock. Every other advisory still fails the audit.
- **Exit.** Backlog item S-17: bump pillow and remove the ignore as soon as a fixed release exists. Any new use of
  `ImageMath` or of TIFF input reopens this decision.


## D-020 — Never-touch apps fail closed on clients that cannot honour them (Accepted 2026-12-21)

- **Context.** #150 asks for apps that never reach a model and never take input, without single-app Private mode.
  Only the client sees which window is under a point and can paint those windows out of its frames; the brain
  sees app names, not windows.
- **Decision.** Three layers. The gate denies, in its first stage, any input while the app it knows is listed and
  any `open` of one, whatever the confirmation setting. A client that declares the `never_touch` capability gets the
  list in `session.created`, streams nothing before it, blacks out those windows in every frame and refuses input
  aimed at them (`never_touch`). A whole-screen session from a client without the capability is refused while the
  list is set, and so is a Private session on a listed app. `skydive run` uses ScreenCaptureKit's filter plus a
  per-frame black-out, and refuses any other capture backend.
- **Trade-off.** The Windows and Linux clients lose whole-screen sessions while the list is set (backlog P-08).
  Leaking a listed app into a frame was judged worse than refusing the session.

## D-021 — A click on recognised text is a pixel click (Accepted 2026-12-21)

- **Context.** On-device text recognition (#123) lists words as rows the model can name, but the client cannot
  re-check words the way it re-checks an accessibility element before acting.
- **Decision.** `press #N` on a text row becomes `click X Y` at the middle of the words, in frame pixels, and goes
  through the gate like any pixel click: a blind click asks in Background without a watching model (D-012), and the
  words are untrusted app text that can only make the gate stricter. `type`, `focus` and drawing on a text row are
  refused, and text row numbers never reach the client.

## D-022 — Compaction is deterministic, with no extra model call (Accepted 2026-12-22)

- **Context.** #136 proposes replacing old turns with a summary written by the planner or the decider. SkyDive's
  prompt is one context message per turn, so what was lost was older confirmed lines and notes falling out of
  fixed windows, not a growing transcript.
- **Decision.** Older confirmed lines fold into one progress line counted from the dispatcher's own outcomes, and
  older notes into one capped line. Past `compact_at` of the window the prompt sheds history frames, then element
  rows, then shows fewer lines. No model writes the summary.
- **Trade-off.** The progress line cannot describe what a step meant, only what came of it; facts the model wants
  kept go in `note` lines, which survive. In exchange no step is invented, no extra call costs time or money, and
  nothing new leaves the machine.

## D-023 — Checks that only add caution hold with confirmations off (Accepted 2026-12-22)

- **Context.** M8 adds two checks that can stop an action: the pre-send recipient check (#131) and ask-when-unsure
  (#132). With confirmations off the gate turns every ask into an allow.
- **Decision.** A recipient mismatch denies, whatever the confirmation setting, and the model replans instead of the
  run stopping. Ask-when-unsure asks with confirmations off too, because its own setting (`act_min_confidence = 0`)
  turns it off; a working-folder config cannot change that setting. A match or an unsure recipient check only adds
  its evidence to the confirmation and never skips one.
- **Trade-off.** A user who turned confirmations off can still be asked once per uncertain "this", and a send whose
  recipient field shows someone else cannot go out until the model finds the right chat.

## D-024 — Hands-free listens only with consent, checks every utterance, and keeps no ignored words (Accepted 2026-12-22)

- **Context.** #145 asks for talking without a key; #585 proposed one design. An open microphone in a room hears
  conversation not meant for SkyDive, and with a cloud speech service that audio leaves the machine.
- **Decision.** Off by default and at every launch, with a constant menu-bar indicator. Room audio goes to a cloud
  speech service only after a warning the user accepts (the app sends `cloud_ok`); otherwise the brain refuses unless
  speech stays on the machine. Every utterance passes the addressed-to-agent check; with no safety model the wake word
  is required. Ignored speech is reported without its words. No partial transcripts: nothing starts before an
  utterance ends. It turns off after a quiet period, on screen lock or sleep, on Esc and Stop, and when Live starts.
  A spoken yes never approves a payment or credential entry.
- **Trade-off.** No early start on long requests, and the wake word (on by default) makes casual use stricter. The
  user can turn the wake word off; the addressed check stays.

## D-025 — Interface translations live in a Swift table for now (Accepted 2026-12-22)

- **Context.** #159 proposes a String Catalog. The app is built with SwiftPM and assembled by `bundle.sh`; a SwiftPM
  resource bundle would need packaging changes, and its generated accessor stops the app when the bundle is not
  where it looks inside a signed `.app`.
- **Decision.** Translations are a table in SkyDiveCore keyed by the English text (`L("...")`), English as source and
  fallback, chosen from the system's preferred languages. Tests fail on a missing translation or on a covered view
  showing a string that is not in the table.
- **Trade-off.** No Xcode tooling for translators; moving to a String Catalog later means copying the table. No
  packaging risk now.

## D-026 — External tools ask by default; trust never covers what cannot be undone (Accepted 2026-12-22)

- **Context.** #158 asks for MCP servers as tools. A tool can read files, send mail or reach the network; the planner
  that calls it reads untrusted screen text.
- **Decision.** Only tools the user lists in `allow` are offered. Every call is a gate decision in a new `tool`
  category that always asks, unless the user listed the tool in `trusted`; a trusted tool whose name says send,
  delete, pay or credentials still asks. Arguments go through the deny and egress checks; results reach the planner as
  untrusted data. Servers get no API keys or tokens, and a working-folder config cannot add one.
- **Trade-off.** More questions than an allow-all design; the `trusted` list is the user's explicit way out for
  read-only tools.

## D-027 — Protocol v2 is built with M13, not before (Proposed 2026-12-22; needs owner sign-off)

- **Context.** T12.1–T12.3 put the additive parts of v2 into v1: a closed error list, generated types checked
  against the hand-written ones, and a typed `action` on every command line. The session handshake was already
  required (D-014). What is left is breaking: typed actions as the only form, so the clients' own safety checks
  move from parsed lines to typed fields, and v1 is retired after one release. Design review:
  `docs/architecture/protocol-v2.md`.
- **Proposal.** Option (b): keep v1 with additive fields now; build `/v2/session`, the typed command schema, the v1
  adapter and the client-check parity tests as the first task of M13, while the Windows and Linux clients are
  reworked; the macOS client follows in the same milestone; `/v1/session` goes one release after all three clients
  ship v2. Auth stays inside `session.create`; v2 does not accept `--allow-unauthenticated`.
- **Alternatives.** (a) v2 now, rewriting the client checks before M13 changes them again; (c) no v2, keeping the
  line authoritative and the typed fields descriptive for good.
- **Trade-off.** Clients keep parsing the grammar for one more milestone; in exchange the safety-critical client
  checks are rewritten once.
