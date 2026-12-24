# SkyDive

A desktop agent you talk to. Hold a shortcut, say what you want ("find the March invoice and reply to Dana"), and
SkyDive watches the screen, plans the steps with the AI model you choose, and does them. Every action passes a safety
check, risky ones wait for your approval, and Esc twice stops everything.

- macOS 14 or later. Windows and Linux clients are in preview.
- **Pre-release:** no published binaries yet. Build from source.

## Features

| Area | What you get |
|---|---|
| **Talk or type** | Push-to-talk (⌃Space; ⌃⇧Space with several keyboard layouts) or a text box (⇧⌘Space). Cloud or on-device speech-to-text with custom words. Dictation into any field. Opt-in hands-free with an optional "SkyDive" wake word. Spoken replies you can talk over. |
| **See the screen** | Only changed frames, downscaled, plus the app's accessibility elements as a numbered list. On-device text recognition fills in when an app exposes few. |
| **Act** | **Dry Run** (plans, never acts), **Background** (acts in one app, pointer stays put; where a new install starts), **Drive** (real mouse and keyboard, opt-in), **Guide** (points and draws, never acts). |
| **Any model** | OpenAI, Anthropic, Gemini, OpenRouter, DeepSeek, Vercel AI Gateway, Ollama, LM Studio, vLLM, any OpenAI-compatible server, or a ChatGPT plan via the Codex CLI. A fast "decider" model answers yes/no checks. |
| **Quick commands** | "Scroll down", "next tab", "open Safari", "Can you open Chrome?", "open Safari now", "switch to Finder", "select all" run with no model call. "Undo that" takes back SkyDive's last typing (and says when a step, such as a send, cannot be undone). |
| **Live mode** (preview) | One realtime model hears you and watches the screen, acting while you speak. |
| **Automation** | MCP server for other agents (Claude Code, Codex, Cursor). Your MCP servers as tools. Routines that replay without the model; a scheduled routine's first run is a dry run. Requests queue while a task runs. "Tell me when …" watches notify, never act. `skydive://ask?text=…` links fill the request box. |

## Install from source

Needs: macOS 14+, Command Line Tools (`xcode-select --install`; Xcode not needed), Python 3.11+ (3.12 recommended)
or [uv](https://docs.astral.sh/uv/). Rust 1.98.1 (rustup) only for the Windows and Linux clients.

```bash
make app            # engine in .venv + macos/build/SkyDive.app
make open           # launch it
make app-stable     # same as app, signed locally so macOS keeps permissions across rebuilds
```

First launch walks you through Screen Recording, Accessibility and Microphone access, a model, and what is sent
where, then offers a safe dry run. A request you type or speak during that dry run ends it and runs in the mode you
picked.

If a rebuild drops the permissions (a plain `make app` signs ad hoc, and the signature changes each build), rebuild
with `make app-stable` and grant them once more; later `make app-stable` builds keep them.

Engine only:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'   # add ,voice for the microphone; ,local-stt for on-device speech
.venv/bin/skydive doctor                               # permissions, keys, models, with fixes
.venv/bin/skydive run --provider fake:demo --decider local --text "show me a dry run"   # no key, no network
```

## Use

**App:** hold ⌃Space and speak, or type in the menu-bar popover. Pick Dry Run, Background, Drive or Guide in the
popover (a new install starts in Background). Settings > Privacy > Share: This Display (default), All Displays, or
One App (Private mode).

- **Dry Run** plans and never acts. The task ends "Dry Run, nothing was done (planned: …)". When it planned
  actions, the popover offers **Run in Background**, which switches to Background and asks the same request again
  (with the Demo model, which only plans, the button is Choose Model… instead).
- **History > Replay as Dry Run** replays that one task as a dry run. Your mode stays as it was.
- **Opening things:** "open Music" opens the Music app; "open the Music folder" opens the folder. A path (`~/…`,
  `/…`) only ever opens a folder. Loose app names work ("chrome", "vs code"). A name that matches no app or folder,
  or more than one app, goes to the model (when a model with a key is set up). An open you ask for comes to the
  front, in Background too; in Background, other apps the model opens during a task stay behind your window.
- **Settings during a task:** a change that shares less or asks more (narrowing Share, turning on "Ask before
  sending, deleting or paying", a stricter Pointer) applies at once and stops the task ("Stopped to apply your
  change."). One that shares more or asks less, or a looser Pointer, waits for the task to end ("Applies after this
  task."). Undoing a waiting change leaves the task running. Background always uses the Standard Pointer, so a
  Pointer change during a Background task neither stops it nor waits for it.

**Terminal:**

| Command | Does |
|---|---|
| `skydive run --dry-run --text "open the downloads folder"` | Plan on the real screen, post nothing (default) |
| `skydive run --live --text "…"` | Act for real (asks first; `--yes-live` skips) |
| `skydive run --voice --provider gemini:gemini-3.1-flash-lite` | Talk instead of typing |
| `skydive serve` | Engine for a client you start yourself (`ws://127.0.0.1:8765`; `--port` or `SKYDIVE_PORT` picks another) |
| `skydive doctor [--ping] [--bundle] [--port N]` | Check setup, and the engine on serve's port (`--port`, else `SKYDIVE_PORT`, else 8765); `--bundle` writes a redacted diagnostics zip |
| `skydive models --provider openrouter --vision` | Public model list (OpenRouter or Vercel); no key sent |
| `skydive replay [run]` | Per-action timing of the last (or given) run |
| `skydive notes add Mail "Sign emails with 'Best, Sam'"` | Instructions for one app only (`list`, `remove`, `clear`) |
| `skydive speech-model install parakeet:v3` | Download an on-device speech model (`status`, `remove`) |
| `skydive audit verify` | Check the safety audit logs are intact |
| `skydive update check` | Look for a signed newer release (`download` fetches and verifies it) |
| `skydive bench [capture\|live]` | Measure capture and model latency |

**MCP:** `skydive mcp` serves stdio (`claude mcp add skydive -- skydive mcp`). For HTTP: set `SKYDIVE_MCP_TOKEN`,
then `skydive mcp --http 127.0.0.1:8766`. MCP clients use your configured model and safety checks.

## Safety and privacy

**What is sent where**
- Screen frames (or one app's, in Private mode), the target app's text and your request go to your chosen model.
- Push-to-talk audio goes to your speech-to-text provider, unless an on-device model is selected.
- A local model keeps everything on your machine.
- The app shows what goes to which company before the first frame leaves the machine.
- No telemetry. Diagnostics zips are written locally, never uploaded.

**What asks first or is refused**
- Sending, deleting, paying and entering credentials ask first. Dangerous shell commands are refused.
- Typing into a password field asks, also right after a click into one (unless confirmations are off), and so
  do character keys pressed one at a time and pasting into one. The Mac app checks the focused field itself right
  before typing, so a field SkyDive has not seen yet asks too. The confirmation shows how many characters, never
  the text or the keys.
- Terminals, system settings and links that carry data out always ask.
- Before a send, the named recipient is checked against the To field or chat header: a mismatch blocks the send
  (even with confirmations off); a match is shown on the confirmation.
- When unsure which element "this" means, SkyDive asks.
- Per-app rules (`app_policy`) can only tighten.
- Never-touch apps are blacked out of every frame and never get input. `open` checks the app a name resolves to and
  the app that handles a link, so a listed app cannot be opened by another name or through a link. A whole-screen
  session from a client that cannot black them out (Windows and Linux today) is refused while the list is set.
- Password fields are never read.

**What stops it**
- Esc twice (also releases held keys).
- Touching the mouse or keyboard in Drive and Dry-run.

**Hands-free**
- Off by default and at every start; the menu-bar icon shows when it is on.
- Speech not meant for SkyDive (or not starting with "SkyDive", with the wake word on) is dropped unshown and unlogged.
- Your speech-to-text service hears the room while it is on; SkyDive warns first unless speech stays on this Mac.
- Turns off after 10 minutes without speech, on screen lock or sleep, and on Esc.

**Records**
- Each task ends with a status (done, waiting, not verified, out of turns, timed out, stopped, stuck, failed), a
  plain reason, and a receipt of actions, verdicts, results and confirmations, typed text masked. History exports it
  as Markdown.
- Every safety decision goes into a tamper-evident audit log (`skydive audit verify`).
- Keys and tokens are scrubbed from logs and errors. Run logs (`~/.skydive/runs`) and history keep timings and
  command shapes, never typed text or screen content.
- Receipt pictures are off by default (Settings > Privacy > "Keep before and after pictures with receipts", or
  `receipt_pictures`; the app's switch decides for the brain it starts). With them on, a Private (One App) task from
  the Mac app keeps two small pictures in `~/.skydive/receipt-pictures`: the screen before its first action and after
  its last. They are owner-only, never sent anywhere, and removed after `receipt_pictures_keep_days`. The receipt in
  History shows them, read from that folder; Export leaves them out unless you choose Save Receipt with Pictures. A
  screen with a password field is not kept. Whole-screen sessions keep none for now, and the receipt says why: a
  password field in another window would not be noticed.
- Save Diagnostics (menu-bar icon, right-click; or `skydive doctor --bundle`): versions, doctor report,
  permissions, last 200 brain-log lines, last run's timings. Keys redacted, typed text masked.

**Sessions**
- Each engine run has a random token in `~/.skydive/session-<port>.token` (owner-only). Client and engine prove
  they know it before any screen, audio or accessibility data moves.
- `skydive serve --allow-unauthenticated` exists only for third-party clients that cannot authenticate yet.

Open security work: [`docs/project/backlog.md`](docs/project/backlog.md). Report vulnerabilities:
[`SECURITY.md`](SECURITY.md).

## Configuration

Later sources win: defaults → `~/.config/skydive/config.toml` → `./skydive.toml` → `SKYDIVE_*` environment → flags.

A `./skydive.toml` in the working folder is untrusted (it may come with a cloned repo). It cannot change keys,
endpoints, models, fallbacks, presets, prices, the budget, safety settings, MCP servers or logging. It can only add
to `app_policy`, `never_touch` and `exclude_bundle_ids`, and only lower the limits marked "lower only" below (not to
values that stop working, such as `fps = 0`). `--config PATH` gets full trust.

```toml
# ~/.config/skydive/config.toml
provider = "anthropic:claude-haiku-5-5"   # planner, vendor:model
decider  = "openai:gpt-6-luna"            # yes/no decisions
stt      = "parakeet:v3"                  # on-device speech-to-text
fallback = ["openrouter:google/gemini-3.1-flash-lite"]
daily_budget_usd = 5
never_touch = ["1Password", "com.example.bank"]

[app_policy.Mail]
ask = ["send", "delete"]
[app_policy."My Bank"]
deny = ["all"]
```

<details>
<summary><b>All settings</b></summary>

"Repo file" says what `./skydive.toml` may do: **no** (ignored), **lower only**, **add only**, or blank (allowed).

| Key | Default | Meaning | Repo file |
|---|---|---|---|
| **Models** | | | |
| `provider` | `openrouter:google/gemini-3.1-flash-lite` | Planner, `vendor:model` | no |
| `decider` | `openai:gpt-6-luna` | Fast yes/no model: `local`, `openai:<model>`, `structured:<provider>`, `jev`, `nemotron`. Left at the default with no OpenAI key, the planner's own model checks (`structured:<provider>`) when its key is set and it takes images, else `local` (D-012). `local` is offline but cannot see the screen: done is unverified, Drive is refused, clicks/presses/links ask in Background | no |
| `fallback` | `[]` | Planners tried in order on 429, 5xx, timeout or refused connection, before any reply | no |
| `presets.<name>` | — | OpenAI-compatible gateway: `base_url`, `key_env`, optional `coordinate_space`, `headers`, `payload`. Use as `--provider <name>:<model>` | no |
| `base_urls.<vendor>` | built in | Endpoint per vendor (also `SKYDIVE_<VENDOR>_BASE_URL`). Cleartext `http://` only to loopback unless `SKYDIVE_ALLOW_CLEARTEXT_BASE_URL=1` | no |
| `keys.<vendor>` | — | Environment variable to read that vendor's key from (same as `--key-env vendor=VAR`) | no |
| `tool_calls` | `false` | Offer commands as native tools to planners that take them | |
| `coordinate_space` | `auto` | How the planner writes coordinates: `auto`, `pixels`, `norm1000` | |
| `reasoning_effort` | `""` | Sent to OpenAI-compatible servers (e.g. `none`); not sent when empty | no |
| `ollama.think` | `false` | Keep Ollama thinking on: `true`, or a list of model names | |
| `codex_bin` | `""` | Codex CLI for the ChatGPT plan; empty = find a trusted `codex`. Never installed by SkyDive | no |
| `codex_effort` | `low` | Codex reasoning effort per turn; empty = model default | no |
| `context_tokens` | `0` | Planner context window; 0 = from the adapter or catalog | |
| `compact_at` | `0.7` | Share of the window past which the prompt sheds frames and rows | |
| **Cost** | | | |
| `costs."vendor:model"` | — | `input`, `output` in USD per million tokens. Without it: OpenRouter's own price, then the vendor's listed price for SkyDive's default models and Claude Sonnet 5.5 and Opus 5.5; any other model shows "price not listed" | no |
| `daily_budget_usd` | `0` | Refuse new tasks and Live past today's spend, or when the model has no price; 0 = no cap | no |
| `cost_log` | `true` | Per-call ledger in `data_dir/costs.jsonl` | no |
| **Safety** | | | |
| `confirmations` | `true` | Ask before send, delete, pay, credentials. Deny rules apply either way | no |
| `app_policy.<App>` | — | `ask` / `deny` lists of `send`, `delete`, `pay`, `credentials`, `shell`, `settings`, `egress`, `misaligned`, `all`. Tighten only; asks hold with confirmations off | add only |
| `never_touch` | `[]` | App names or bundle ids: blacked out, never given input | add only |
| `act_min_confidence` | `0.6` | Ask when "this"/"that" resolves below this confidence; 0 = off | no |
| `risk_check` | `mutating` | Risk-check mutating actions, or `off` | no |
| `risk_threshold` | `0.6` | Risk (0–1) at or above which an action needs confirmation | no |
| `risk_timeout_s` | `6.0` | Decider time limit for a risk check (a timeout asks) | no |
| `risk_fast_path` | `true` | Skip the decider for a press on, or one-line typing into, a named text field | no |
| `audit_log` | `true` | Hash-chained log of every safety decision | no |
| `audit_keep_days` | `365` | Remove earlier logs older than this; 0 = keep | no |
| `audit_keep_mb` | `100` | Then remove the oldest until the folder fits; 0 = no limit | no |
| `receipt_pictures` | `false` | Keep the screen before and after each task, on this machine (Mac app, Private mode only) | no |
| `receipt_pictures_keep_days` | `30` | Remove receipt pictures older than this; 0 = keep | no |
| `receipt_pictures_keep_mb` | `100` | Then remove the oldest until the folder fits; 0 = no limit | no |
| `dry_run` | `true` | Plan without posting input | |
| **Run limits** | | | |
| `max_turns` | `0` | 0 = 15 in Background, Drive and live terminal runs, 6 in Dry-run and Guide | lower only |
| `max_seconds` | `120` | Time limit per task | lower only |
| `max_tokens` | `600` | Reply size per planner turn | lower only |
| `frames_per_turn` | `1` | Frames per planner turn | lower only |
| `app_response_timeout_s` | `1.5` | Wait for the screen to change after an action | |
| `ax_response_timeout_s` | `0.3` | The same wait after an action the app confirmed through accessibility; none after one that cannot change the screen (a modifier press, `copy`) | |
| **Capture** | | | |
| `fps` | `4` | Capture rate | lower only |
| `max_edge` | `1280` | Longest frame edge, pixels | lower only |
| `jpeg_quality` | `70` | Frame quality, 1–100 | lower only |
| `change_threshold` | `1.5` | How much a frame must change to be sent | |
| `heartbeat_s` | `2` | Send a frame at least this often | |
| `ring_size` | `8` | Frames kept in memory | |
| `display` | `0` | 0 = display under the cursor, N = Nth display | no |
| `exclude_bundle_ids` | `[]` | Apps hidden from capture (macOS) | add only |
| `element_budget` | `80` | Most accessibility rows per prompt; 0 = all | no |
| `marks` | `false` | Number listed rows on the model's screenshot | |
| `ocr` | `auto` | On-device text recognition, or `off` | |
| `ocr_min_elements` | `10` | Use OCR when an app exposes fewer rows | |
| **Voice** | | | |
| `stt` | `openai:gpt-4o-mini-transcribe` | Speech-to-text; see [Voice that stays on your Mac](#voice-that-stays-on-your-mac) | no |
| `stt_language` | `""` | ISO 639-1 hint (`fr`, `pt-BR`); empty = detect | |
| `custom_words` | `[]` | Names speech-to-text should get right (max 100) | |
| `partial_every_s` | `1` | Seconds between partial transcripts (each is a paid call) | no |
| `voice_confirm` | `true` | Spoken yes/no answers confirmations (never payments or passwords) | no |
| `handsfree_quiet_s` | `600` | Hands-free turns off after this much silence | lower only |
| **Live mode** | | | |
| `live_provider` | `gemini-live:gemini-4-live` | Realtime model | no |
| `grounder` | `gemini-computer-use:gemini-3.5-flash-lite` | Finds on-screen targets; empty = accessibility only | no |
| `live_silence_ms` | `300` | Silence before the live model answers | |
| **Watches and tools** | | | |
| `watch_minutes` | `30` | "Tell me when …" watches end after this | lower only |
| `watch_checks_per_minute` | `6` | Most decider checks per minute (1–60) | lower only |
| `mcp_servers.<name>` | — | `command`, `allow` (tools offered; each call asks), `trusted` (run without asking; never send/delete tools). API keys and tokens are kept out of the servers' environment | no |
| **Pointer lane** | | | |
| `pointer` | `""` | `dexter` or `dexter:ws://host:port/ws` (also `SKYDIVE_POINTER`) | no |
| `dexter_url` | `""` | dexter-server URL (also `SKYDIVE_DEXTER_URL`) | no |
| `pointer_max_seconds` | `20` | Time limit per `point` | |
| `pointer_max_presses` | `2` | Most repeated presses | lower only |
| `pointer_guard_box` | `""` | `x0,y0,x1,y1`: refuse frames lit outside it (benches) | no |
| `dexter_allow_cleartext` | `false` | Allow `ws://` to another host | no |
| **Storage** | | | |
| `data_dir` | `~/.skydive` | Tasks, session token, notes, audit and cost logs | no |
| `runs_dir` | `data_dir/runs` | Run timing logs; never in (or under) `data_dir/audit` or `data_dir/receipt-pictures` | no |
| `log_sessions` | `false` | `serve`: one timing log per app session | no |
| `run_log_keep_days` | `30` | At each brain start and after each run, remove run logs older than this; 0 = keep | no |
| `run_log_keep_mb` | `100` | Then remove the oldest until the runs folder's logs fit; 0 = no limit | no |
| `app_notes` | `true` | Send per-app notes to the model, for their app only | no |

Any setting also works as `SKYDIVE_<KEY>` (lists comma-separated; tables not supported), e.g. `SKYDIVE_MAX_TURNS=6`.

</details>

- **App:** `act_min_confidence`, `context_tokens` and `compact_at` come from the config file (or the defaults);
  the app no longer sets them. Settings > Privacy > Never Touch adds to `never_touch`
  (sent to the engine on stdin, not as arguments other programs can read). Changes restart the engine.
- **`skydive serve` flags:** `--act-min-confidence`, `--context-tokens`, `--compact-at`, `--never-touch APP` and
  `--fallback SPEC` (both repeatable), `--pointer`.

### API keys

Read from the environment at call time, never written to disk. The app keeps them in your login Keychain and passes
them to its engine on stdin, not in its environment (which other programs can read).

| Variable | For |
|---|---|
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` (or `CLAUDE_API_KEY`), `GEMINI_API_KEY` (or `GOOGLE_API_KEY`), `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `AI_GATEWAY_API_KEY`, `OPENAI_COMPATIBLE_API_KEY` | Model providers |
| `TYPESAFE_API_KEY` | `jev` decider |
| `DASHSCOPE_API_KEY` | Qwen Live (experimental, CLI only) |
| `SKYDIVE_DEXTER_KEY` | dexter-server, if it requires a key |
| `SKYDIVE_MCP_TOKEN` | MCP server over HTTP |
| `SKYDIVE_RELEASE_REPO` | `owner/name` that publishes releases (updater, release installer) |
| `SKYDIVE_MODELS_DIR` | On-device speech models folder |

Template: `.env.example`. Another variable name: `--key-env anthropic=MY_KEY`.

### Where files live

| Path | Holds |
|---|---|
| `~/.skydive` | Tasks, session token, per-app notes, run logs (`runs/`, kept 30 days or 100 MB), audit and cost logs |
| `~/Library/Application Support/SkyDive/models` | On-device speech models (`~/.skydive/models` off macOS) |
| `~/Library/Logs/SkyDive/brain.log` | The app's engine log |

## Voice that stays on your Mac

Pick one; the text of your request still goes to your model.

- **On-device model** (Python 3.12–3.13, `local-stt` extra): `skydive speech-model install parakeet:v3`, then
  `stt = "parakeet:v3"`. Also `canary:180m-flash`, `whisper:small`, `whisper:turbo`.
- **Local Whisper server** (whisper.cpp): run
  `whisper-server --host 127.0.0.1 --port 8178 --inference-path /v1/audio/transcriptions -l auto -m <model.bin>`,
  then `--stt whisper-local` (in the app: `defaults write ai.skydive.app voiceLocal -bool YES`). Loopback only:
  any other host is refused. Other port: `SKYDIVE_WHISPER_LOCAL_BASE_URL=http://127.0.0.1:<port>/v1`.

`skydive doctor` checks either. Live mode stays off while voice is local, because it streams your voice.

Push to talk takes up to 120 s per press; past that, nothing is sent and SkyDive says so. The on-device Whisper
models hear the whole press (in 30 s parts cut at pauses), not only its first 30 s.

## Live mode

Preview. Toggle Live in the popover. One realtime model (`live_provider`: Gemini Live by default, or
`openai-realtime:<model>`) hears the microphone and watches the screen, acting through the same safety checks.
A `grounder` model locates on-screen targets. `qwen:<model>` (DashScope) is experimental, untested and CLI only.

## Pointer lane

Optional. The planner writes `point "Click the Apply button"` and a dexter-server does the mouse work, in Private
mode only. Set `SKYDIVE_POINTER=dexter` and `SKYDIVE_DEXTER_URL=ws://127.0.0.1:8770/ws` (see the table above).

## How it is built

Three parts speak one versioned protocol ([`spec/skydive-protocol.v1.json`](spec/skydive-protocol.v1.json)):

| Part | Where | Does |
|---|---|---|
| Engine | `engine/skydive` (Python 3.11+) | Agent, model adapters, safety policy, voice, WebSocket gateway, CLI, MCP. Never touches the OS when a client is connected |
| macOS client | `macos/` (Swift) | Menu-bar app and headless agent: capture, accessibility, actions, overlay; starts the engine |
| Windows/Linux clients | `native/` (Rust) | Shared core; UI Automation and SendInput on Windows; X11, AT-SPI and portals on Linux |

Details: [`docs/architecture/overview.md`](docs/architecture/overview.md).

## Development

```bash
make test           # Python and Swift (offline: fake models, synthetic frames, no real input)
make test-all       # plus Rust clients and protocol checks
make ci             # the full merge gate
```

Guides and plans: [`docs/README.md`](docs/README.md). Rules: [`CONTRIBUTING.md`](CONTRIBUTING.md).

## License

MIT, see [`LICENSE`](LICENSE). SkyDive was developed from the MIT-licensed
[Freefall](https://github.com/walidboulanouar/freefall) code base, whose copyright notice `LICENSE` keeps as the
licence requires. [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) lists every dependency, its licence, and what
redistributing builds requires.
