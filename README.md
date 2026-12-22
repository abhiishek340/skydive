# SkyDive

SkyDive is a desktop agent you talk to. You hold a shortcut, say what you want done ("find the March invoice and
reply to Dana"), and SkyDive watches the screen, plans the clicks and keystrokes with the AI model you choose, and
carries them out. Every action passes a safety check first, risky ones wait for your approval, and two taps of Esc
stop everything.

It runs on macOS 14 or later. Windows and Linux clients are in preview.

> **Status:** pre-release. There are no published binaries yet; build from source (below).

---

## What it can do

| Area | Capabilities |
|---|---|
| **Talk or type** | Push-to-talk (⌃Space by default) or a text box. Speech-to-text in the cloud or fully on-device (Parakeet, Canary, Whisper), with your own custom words. A dictation shortcut types what you say into the field you are in. Opt-in hands-free listening, with an optional "SkyDive" wake word. Answer a confirmation with a spoken yes or no. Optional spoken replies, which start with the first sentence and stop when you talk over them. |
| **See the screen** | Streams only frames that changed, downscaled and timestamped, plus the target app's accessibility elements as a numbered list the model can act on by number: ranked by your request when the list is long, optionally numbered on the screenshot itself, and backed by on-device text recognition when an app exposes few elements. Optionally every display in one frame. |
| **Act** | Four modes: **Dry-run** (shows the plan, posts nothing), **Background** (acts inside one app without moving your pointer), **Drive** (real mouse and keyboard, opt-in) and **Guide** (points and draws on screen, never acts). |
| **Stay safe** | Every action runs through a policy pipeline: hard-deny rules for dangerous shell text, a floor that always asks before sending, deleting, paying or entering credentials, risk scoring with a check that the action belongs to your task, and per-app rules. Terminals, system settings and links that carry data out always ask; every decision lands in a tamper-evident audit log. Private mode (one app only), password fields never read, Esc-Esc kill switch, takeover when you touch the mouse or keyboard. |
| **Any model** | OpenAI, Anthropic, Google Gemini, OpenRouter, DeepSeek, Vercel AI Gateway, Ollama, LM Studio, vLLM, any OpenAI-compatible server, or a ChatGPT plan through the Codex CLI. A separate fast "decider" answers quick yes/no questions. |
| **Quick commands** | "Scroll down", "next tab", "open Safari", "type hello" and similar run instantly with no model call. "Undo that" takes back what SkyDive last typed, in the app it typed in, and says so when the last step was a send or anything else it cannot undo. |
| **Live mode** (preview) | One realtime model hears you and watches the screen continuously, acting through tools while you speak. |
| **Automation hooks** | An MCP server so other agents (Claude Code, Codex, Cursor) can observe the screen and run tasks through the same safety checks; your own MCP servers as tools for the planner and Live mode, each call through the same checks; saved routines that replay without the model, with scheduled runs whose first run is always a dry run; a queue for requests made while a task runs; "tell me when …" watches that notify and never act; `skydive://ask?text=…` links that fill the request box. |

## How it is built

SkyDive is three cooperating parts that speak one versioned protocol:

```mermaid
flowchart LR
  subgraph Desktop client
    C[Capture + accessibility] --> W
    X[Executor: AX actions, input events] 
    K[Kill switch + overlay]
  end
  W((WebSocket\nspec/skydive-protocol.v1.json)) --> E
  subgraph Engine
    E[Gateway] --> A[Agent runtime]
    A --> M[Models: planner + decider]
    A --> P[Policy: safety gate]
    P --> E
  end
  E --> X
```

- **Engine** (`engine/skydive`, Python 3.11+): the agent runtime, model adapters, safety policy, voice pipeline,
  WebSocket gateway, CLI and MCP server. It never touches the OS directly when a client is connected.
- **macOS client** (`macos/`, Swift): menu-bar app and headless agent. Captures the screen with ScreenCaptureKit,
  reads accessibility trees, executes actions, draws the companion overlay, and starts the engine for you.
- **Windows and Linux clients** (`native/`, Rust): a shared protocol core plus UI Automation / SendInput on
  Windows and X11, AT-SPI and portals on Linux.

Every session between a client and the engine is authenticated: each engine run has a random token, published
owner-only in `~/.skydive/session-<port>.token`, and both sides prove they know it before any screen, audio or
accessibility data is exchanged. The macOS app, the headless agent and the Windows and Linux clients all do this;
`skydive serve --allow-unauthenticated` exists only for third-party clients that cannot yet.

## Repository layout

```text
engine/
  skydive/
    agent/        planner runtime and prompts
    gateway/      WebSocket hub, sessions, wire dispatch, session auth, routine replay
    policy/       safety gate, kill switch, redaction, privacy rules
    control/      command grammar, quick commands, drawing, open-link rules, input backends
    perception/   capture backends, change gate, frame ring, element tables
    models/       planner providers, decision backends, model catalog, agent accounts
    voice/        VAD, utterances, cloud and on-device speech-to-text
    live/         realtime agent and backends
    pointer/      optional pointer-model lane
    storage/      task store, routines, per-app notes
    system/       configuration, platforms, clock, telemetry, updates
    interfaces/   command line, MCP server, Live benchmark
  tests/          grouped like the package (agent/, gateway/, policy/, ...) with support/ and fixtures/
macos/            Swift package: SkyDiveCore, SkyDiveDesktop, SkyDiveApp, skydive-agent, FixtureApp
native/           Rust workspace: core, windows, linux
spec/             protocol schema shared by all three languages
tools/            install, release, benchmark and CI scripts
docs/             guides, architecture, project plans and reports
```

## Install from source

**Requirements:** macOS 14+, the Command Line Tools (`xcode-select --install`; full Xcode is not needed), Python 3.11+
(3.12 recommended) or [uv](https://docs.astral.sh/uv/). Rust 1.98.1 via rustup only if you work on the Windows or
Linux clients.

```bash
make app            # engine in .venv + macos/build/SkyDive.app
make open           # launch it
```

`make app-stable` signs builds with a local self-signed identity so macOS keeps the permissions you grant across
rebuilds. The first launch walks you through Screen Recording, Accessibility and Microphone access, picking a model,
and a disclosure of what will be sent where, then offers a safe dry run.

Engine only, no app:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'      # add ,voice for the microphone; ,local-stt for on-device speech
.venv/bin/skydive doctor                                  # permissions, keys and models, with fixes
.venv/bin/skydive doctor --bundle                         # a redacted diagnostics zip for a bug report
.venv/bin/skydive run --provider fake:demo --decider local --text "show me a dry run"   # no key, no network
```

## Configuration

Settings are read in this order, later sources winning: built-in defaults → `~/.config/skydive/config.toml` →
`./skydive.toml` → `SKYDIVE_*` environment variables → command-line flags. A `./skydive.toml` in the working folder
can never change keys, endpoints, the model, fallbacks, presets, prices, the budget, the safety settings or logging;
it can only add per-app rules (`app_policy`) and never-touch apps (`never_touch`), never remove one. It can lower
`max_tokens`, `max_turns`, `max_seconds`, `frames_per_turn`, `fps`, `max_edge`, `jpeg_quality`, `watch_minutes`,
`watch_checks_per_minute`, `pointer_max_presses` and `handsfree_quiet_s` but not raise them above the user's values
(or set them below what still works, such as `fps = 0`).

```toml
# ~/.config/skydive/config.toml
provider = "anthropic:claude-haiku-5.5"   # the planner: vendor:model
decider  = "openai:gpt-6-luna"            # fast yes/no decisions; "local" = offline heuristics (cannot see
                                          # the screen: done is reported unverified, Drive is refused and
                                          # clicks, presses and links ask in Background)
stt      = "parakeet:v3"                  # speech-to-text; on-device models keep audio on this Mac
stt_language = "fr"                       # optional language hint
confirmations = true                      # ask before sending, deleting, paying, entering credentials
audit_log = true                          # hash-chained log of every safety decision (skydive audit verify)
audit_keep_days = 365                     # earlier runs' logs older than this are removed (0 = keep)
audit_keep_mb = 100                       # then the oldest, until the folder fits (0 = no limit)

fallback = ["openrouter:google/gemini-3.1-flash-lite"]  # tried on 429, 5xx or timeout, before any reply
daily_budget_usd = 5                      # refuse new tasks and Live past today's model spend (0 = no cap)
tool_calls = false                        # true: offer commands as native tools to planners that take them

never_touch = ["1Password", "com.example.bank"]  # names or bundle ids: blacked out of every frame and never given
                                          # input; whole-screen sessions need a client that can do this
element_budget = 80                       # most accessibility rows per prompt; over it, ranked by the request
marks = false                             # true: number the listed rows on the model's copy of the screenshot
ocr = "auto"                              # read on-screen words (Apple Vision) when an app exposes < ocr_min_elements
ocr_min_elements = 10                     # rows; "off" never reads them
act_min_confidence = 0.6                  # "click this" resolved with less confidence asks first (0 = off)
context_tokens = 0                        # the planner's window; 0 = the adapter's or the cached catalog's
compact_at = 0.7                          # past this share of the window, the prompt sheds frames and rows
custom_words = ["Kubernetes", "Jev"]      # names and terms speech-to-text should get right (at most 100)
voice_confirm = true                      # a spoken yes or no answers a confirmation (never payments or passwords)
handsfree_quiet_s = 600                   # hands-free turns itself off after this long without speech
watch_minutes = 30                        # "tell me when ..." watches end after this long

[mcp_servers.notes]                       # an MCP server as tools; a working-folder config cannot add one
command = ["npx", "-y", "@modelcontextprotocol/server-filesystem", "~/Notes"]
allow = ["read_file", "list_directory"]   # only these tools are offered; each call asks first
trusted = ["list_directory"]              # these run without asking (never one named for sending or deleting)

[costs."anthropic:claude-haiku-5.5"]      # USD per million tokens; OpenRouter's catalog supplies its own
input = 1.0
output = 5.0

[presets.mygateway]                       # any OpenAI-compatible gateway, no code: --provider mygateway:<model>
base_url = "https://gateway.example.com/v1"
key_env = "MYGATEWAY_API_KEY"

[app_policy.Mail]                         # per-app rules: they only tighten
ask = ["send", "delete"]                  # send, delete, pay, credentials, shell, settings, egress,
[app_policy."My Bank"]                    # misaligned, or "all" for every input
deny = ["all"]
```

The app sets some of these for the engine it starts: Settings > Models > Brain tuning (`act_min_confidence`,
`context_tokens`, `compact_at`; each left to the config file until turned on) and Settings > Privacy > Never touch
(apps added to the config file's `never_touch` list, never removed from it). A change restarts that engine. For
`skydive serve` they are the flags `--act-min-confidence`, `--context-tokens`, `--compact-at` and `--never-touch APP`
(repeatable).

**API keys** are read from the environment at call time and are never written to disk. In the app they are stored
in your login Keychain and handed only to the engine process the app starts, on its stdin (not in its starting
environment, which other programs you run can read).

| Variable | Used for |
|---|---|
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `AI_GATEWAY_API_KEY`, `OPENAI_COMPATIBLE_API_KEY` | Model providers |
| `SKYDIVE_PROVIDER`, `SKYDIVE_DECIDER`, `SKYDIVE_STT`, `SKYDIVE_STT_LANGUAGE` | Override the matching setting |
| `SKYDIVE_<FIELD>` | Any other setting, e.g. `SKYDIVE_MAX_TURNS=6`, `SKYDIVE_OLLAMA_BASE_URL=http://localhost:11434/v1` |
| `SKYDIVE_POINTER`, `SKYDIVE_DEXTER_URL`, `SKYDIVE_DEXTER_KEY` | Optional pointer-model lane |
| `SKYDIVE_MCP_TOKEN` | Bearer token for the MCP server over HTTP |
| `SKYDIVE_RELEASE_REPO` | `owner/name` of the repository that publishes releases (updater and release installer) |

A template is in `.env.example`. Use another variable name for a key with `--key-env anthropic=MY_KEY`.

Local data lives in `~/.skydive` (tasks, session token, per-app notes). On-device speech models are stored in
`~/Library/Application Support/SkyDive/models` on macOS (`~/.skydive/models` elsewhere; override with
`SKYDIVE_MODELS_DIR`), and the app's engine log is `~/Library/Logs/SkyDive/brain.log`.

## Usage

**In the app:** hold ⌃Space (⌃⇧Space when you have several keyboard layouts) and speak, or type in the menu-bar
popover. Pick Dry-run, Background, Drive or Guide in the popover; Settings > Privacy switches between the whole
screen and Private mode for one app, and **Share all displays** sends every display in one frame, as they are
arranged (off by default).

**From the terminal:**

```bash
skydive run --dry-run --text "open the downloads folder"          # plan on the real screen, post nothing
skydive run --live --text "search for Jev in the browser"         # act for real (asks to confirm first)
skydive run --voice --provider gemini:gemini-3.1-flash-lite       # talk instead of typing
skydive serve                                                     # engine for a client you start yourself
skydive models                                                    # tested models per provider
skydive replay ~/.skydive/runs/                                   # per-action timing of the last run
skydive notes add Mail "Sign emails with 'Best, Sam'"             # instructions for one app only
```

**From another agent (MCP):** `skydive mcp` serves MCP over stdio, for example
`claude mcp add skydive -- skydive mcp`. For HTTP, set `SKYDIVE_MCP_TOKEN` and run
`skydive mcp --http 127.0.0.1:8766`. MCP clients always use your configured model and safety checker.

## Safety and privacy

- **What is sent:** while SkyDive works, frames of your screen (or of one app in Private mode), the text of the app
  being acted on and your request go to the model you picked; push-to-talk audio goes to your speech-to-text
  provider unless an on-device model is selected. Password fields are never read. A local model keeps everything on
  your machine.
- **What asks first:** sending messages, deleting, payments and entering credentials; dangerous shell commands are
  refused outright. Before a send, the recipient the request names is checked against the To field or chat header
  on screen: a different name blocks the send (even with confirmations off) and a match is shown on the
  confirmation. When the safety model is unsure which element "this" means, SkyDive asks before acting on it.
- **How a task ended:** every task ends with a status and a reason in plain words (done, waiting for your answer,
  not verified, out of turns, timed out, stopped, stuck, failed), shown in History, and a receipt: each action with
  the policy's verdict and its result, the confirmations and the done check, typed text masked. History shows it and
  exports it as one Markdown file.
- **Bug reports:** Save Diagnostics (the menu-bar icon's right-click menu, or `skydive doctor --bundle`) writes one
  zip of versions, the doctor report, permissions, the brain log's last 200 lines and the last run's timings, with
  keys redacted and typed text masked. Nothing is uploaded.
- **Never-touch apps:** apps listed in `never_touch` (or in Settings > Privacy > Never touch) are blacked out of
  every frame and never get input, in any mode. A whole-screen session from a client that cannot black them out (the Windows and Linux clients today) is
  refused while the list is set; Private mode still works for any other app.
- **Hands-free:** off by default and whenever the app starts; the menu-bar icon shows it the whole time it is on.
  Every utterance is checked for whether it was meant for SkyDive (and, with the wake word setting, must start with
  "SkyDive"); speech that was not is dropped without its words being shown or logged. While it is on, your
  speech-to-text service hears the room: SkyDive warns you first unless speech stays on this Mac. It turns off after
  10 minutes without speech, when the screen locks or sleeps, and on Esc.
- **What stays private:** keys and tokens are scrubbed from every log and error; run logs (`~/.skydive/runs`) and
  history never store what was typed or what was on screen, only timings and command shapes.
- **What stops it:** Esc twice, or touching the mouse or keyboard in Drive and Dry-run.
- Open security work: [`docs/project/backlog.md`](docs/project/backlog.md). Vulnerability reports:
  [`SECURITY.md`](SECURITY.md).

## Development

```bash
make test           # Python and Swift suites (offline: fake models, synthetic frames, no real input)
make test-all       # plus the Rust clients and the protocol checks
make ci             # the full merge gate
```

Guides, architecture and plans are indexed in [`docs/README.md`](docs/README.md); contributing rules are in
[`CONTRIBUTING.md`](CONTRIBUTING.md).

## License

MIT, see [`LICENSE`](LICENSE). SkyDive was developed from the MIT-licensed Freefall code base, whose copyright
notice `LICENSE` keeps as the licence requires. [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) lists every
dependency, its licence, and what redistributing builds requires.
