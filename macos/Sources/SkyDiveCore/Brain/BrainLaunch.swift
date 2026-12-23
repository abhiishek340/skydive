import Foundation

/// Pure logic for starting the local brain from the app: which provider spec,
/// which keys, which command, and what to tell the user when it fails.
/// The process itself lives in SkyDiveDesktop/BrainProcess.swift.
public enum BrainLaunch {
    /// A provider the app offers, with the brain's vendor prefix and key name.
    public struct Provider: Equatable, Sendable {
        public let name: String  // shown in the UI and stored in UserDefaults
        public let vendor: String  // brain spec prefix
        public let keyAccount: String?  // Keychain account = env var name
        public let defaultModel: String
        public let keyHint: String  // where to get a key, plain words
        /// Replays a fixed script without looking at the screen: dry run only.
        public var scripted: Bool { vendor == "fake" }
    }

    /// What a change of provider, model or key does to a running setup.
    public enum SettingsChange: Equatable, Sendable {
        /// Nothing is connected (first run): the next connect uses the new settings.
        case nothing
        /// A brain someone else started: reopen the session (re-applies the mode; Demo = dry run).
        case reconnect
        /// The brain the app started: stop it and start it again with the new model and keys.
        case restart
    }

    public static func settingsChange(brainRunning: Bool, sessionOpen: Bool) -> SettingsChange {
        if brainRunning { return .restart }
        return sessionOpen ? .reconnect : .nothing
    }

    /// The mode a session really gets. The Demo model is always a dry run (its
    /// script would click and type blindly) or Guide (which never acts), and
    /// Drive needs consent.
    public static func effectiveMode(requested: InputMode, provider name: String, driveConsent: Bool) -> InputMode {
        if provider(named: name).scripted { return requested == .guide ? .guide : .dryRun }
        if requested == .drive && !driveConsent { return .background }
        return requested
    }

    public static let providers: [Provider] = [
        Provider(name: "OpenRouter", vendor: "openrouter", keyAccount: "OPENROUTER_API_KEY",
                 defaultModel: "google/gemini-3.1-flash-lite", keyHint: "One key for many models: openrouter.ai/keys"),
        Provider(name: "OpenAI", vendor: "openai", keyAccount: "OPENAI_API_KEY",
                 defaultModel: "gpt-6-luna", keyHint: "platform.openai.com/api-keys"),
        Provider(name: "Anthropic", vendor: "anthropic", keyAccount: "ANTHROPIC_API_KEY",
                 defaultModel: "claude-haiku-5-5", keyHint: "console.anthropic.com/settings/keys"),
        Provider(name: "Gemini", vendor: "gemini", keyAccount: "GEMINI_API_KEY",
                 defaultModel: "gemini-3.1-flash-lite", keyHint: "aistudio.google.com/apikey"),
        Provider(name: "DeepSeek", vendor: "deepseek", keyAccount: "DEEPSEEK_API_KEY",
                 defaultModel: "deepseek-flash", keyHint: "platform.deepseek.com/api_keys"),
        Provider(name: "Local", vendor: "ollama", keyAccount: nil,
                 defaultModel: "qwen2.5vl:7b", keyHint: "Runs on this Mac with Ollama, no key needed"),
        Provider(name: ChatGPTPlan.providerName, vendor: "chatgpt", keyAccount: nil,
                 defaultModel: "default", keyHint: "Uses your own Codex CLI (codex login), no API key"),
        Provider(name: "Demo", vendor: "fake", keyAccount: nil,
                 defaultModel: "demo", keyHint: "A scripted model for a first look: no key, no network"),
    ]

    /// Planners the brain tries, in order, when the chosen one is busy or down
    /// (T10.5): `serve --fallback` arguments for the app's own provider names
    /// only, so a stored value can never inject another flag. The chosen
    /// provider, the scripted Demo and duplicates are left out; at most three.
    public static func fallbackArguments(_ names: [String], primary: String) -> [String] {
        var seen: Set<String> = [primary.lowercased()]
        var out: [String] = []
        for name in names {
            guard let p = providers.first(where: { $0.name.lowercased() == name.lowercased() }), !p.scripted,
                  seen.insert(p.name.lowercased()).inserted else { continue }
            out += ["--fallback", "\(p.vendor):\(p.defaultModel)"]
            if out.count == 6 { break }
        }
        return out
    }

    /// Every Keychain account the app can store (Settings > Models > API keys).
    public static var keyAccounts: [String] { providers.compactMap(\.keyAccount) }

    /// The accounts handed to the brain the app starts: the selected
    /// provider's key, the Live model's key, and the OpenAI key, which the
    /// brain uses for push-to-talk speech-to-text and the safety checker (it
    /// falls back to an offline checker without one). Other saved keys stay
    /// in the Keychain.
    public static func brainKeyAccounts(provider name: String, liveProvider: String) -> [String] {
        let liveVendor = liveProvider.split(separator: ":").first.map { $0.lowercased() } ?? ""
        let liveKey = ["gemini-live": "GEMINI_API_KEY", "gemini": "GEMINI_API_KEY",
                       "openai-realtime": "OPENAI_API_KEY", "realtime": "OPENAI_API_KEY",
                       "openai": "OPENAI_API_KEY"][liveVendor]
        var out: [String] = []
        for a in [provider(named: name).keyAccount, liveKey, "OPENAI_API_KEY"].compactMap({ $0 }) where !out.contains(a) {
            out.append(a)
        }
        return out
    }

    /// Environment for the brain the app starts: the app's own environment,
    /// plus the names (never values) of the Keychain keys it sends, so the
    /// brain can say where its key came from, plus the exit-with-app switch:
    /// the brain quits when the app closes its stdin, so a crashed app never
    /// leaves a brain with stale keys behind. The key values go down stdin
    /// after the session token (`keysLine`), never into the environment,
    /// which other processes of this user can read (S-10); the app's
    /// never-touch apps follow them (`BrainTuning.settingsLine`, P-31).
    public static func childEnvironment(base: [String: String], keys: [String: String]) -> [String: String] {
        var env = base
        let given = keys.filter { !$0.value.isEmpty }
        env["SKYDIVE_APP_KEYS"] = given.keys.sorted().joined(separator: ",")
        env["SKYDIVE_KEYS_STDIN"] = "1"
        env["SKYDIVE_SETTINGS_STDIN"] = "1"
        env["SKYDIVE_EXIT_WITH_APP"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        return env
    }

    /// The stdin line after the token: the non-empty keys as one JSON object
    /// (engine/skydive/gateway/auth.py `read_keys_line`). One line: JSON
    /// escapes any control character.
    public static func keysLine(_ keys: [String: String]) -> String {
        let given = keys.filter { !$0.value.isEmpty }
        guard let data = try? JSONSerialization.data(withJSONObject: given, options: [.sortedKeys]),
              let text = String(data: data, encoding: .utf8) else { return "{}" }
        return text
    }

    /// In-memory fingerprint of the keys a brain was started with, so a
    /// changed key restarts it. Hasher is seeded per process; never persisted.
    public static func fingerprint(_ keys: [String: String]) -> Int {
        var h = Hasher()
        for (k, v) in keys.filter({ !$0.value.isEmpty }).sorted(by: { $0.key < $1.key }) {
            h.combine(k)
            h.combine(v)
        }
        return h.finalize()
    }

    /// Plain words when the app talks to a brain it did not start: keys saved
    /// in the app are not pushed to it.
    public static func externalBrainNote(brainURL: String, provider name: String, keySaved: Bool) -> String {
        let p = provider(named: name)
        var note = "Using the brain at \(brainURL)."
        if let account = p.keyAccount, keySaved {
            note += " It was started outside SkyDive, so it uses its own \(account), not your saved \(p.name) key."
        }
        return note
    }

    /// Scrub key values and common token shapes from text shown in the UI.
    public static func redact(_ text: String, secrets: [String]) -> String {
        var t = text
        for s in secrets where s.count >= 8 { t = t.replacingOccurrences(of: s, with: "[redacted]") }
        // The same shapes the engine scrubs (engine/skydive/policy/redaction.py).
        let patterns = [
            (#"\b(Bearer|Basic)\s+(?=(?:[A-Za-z0-9._~+/=\-]|:(?=[A-Za-z0-9])){6,})(?:[A-Za-z0-9._~+/=\-]|:(?=[A-Za-z0-9]))+"#, "$1 [redacted]", true),
            (#"([?&;](?:key|api[_-]?key|apikey|(?:access|refresh|auth|id)[_-]?token|token|(?:client|api)[_-]?secret|secret|password)=)[^&\s"'<>]+"#, "$1[redacted]", true),
            (#"((?:x-goog-api-key|x-api-key|x-auth-token|api[_-]?key|(?:access|refresh|auth|id)[_-]?token|(?:client|api)[_-]?secret|password|passwd)["']?\s*[:=]\s*["']?)(?!Bearer\b|Basic\b)[^\s"',;&}]{6,}"#, "$1[redacted]", true),
            (#"\bsk-[A-Za-z0-9_\-]{8,}"#, "[redacted]", false),
            (#"\bvck_[A-Za-z0-9_\-]{16,}"#, "[redacted]", false),
            (#"\bAIza[0-9A-Za-z_\-]{30,}"#, "[redacted]", false),
            (#"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})"#, "[redacted]", false),
            (#"\bGOCSPX-[A-Za-z0-9_-]{28,}"#, "[redacted]", false),
            (#"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"#, "[redacted]", false),
            (#"\bxox[baprs]-[A-Za-z0-9-]{10,}"#, "[redacted]", false),
            (#"\bglpat-[A-Za-z0-9_-]{20,}"#, "[redacted]", false),
            (#"\bnpm_[A-Za-z0-9]{36,}\b"#, "[redacted]", false),
            (#"\bpypi-[A-Za-z0-9_-]{20,}"#, "[redacted]", false),
            (#"\bdckr_(?:pat|oat)_[A-Za-z0-9_-]{27,}"#, "[redacted]", false),
            (#"\bgsk_[A-Za-z0-9]{20,}"#, "[redacted]", false),
            (#"\bhf_[A-Za-z0-9]{30,}"#, "[redacted]", false),
            (#"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"#, "[redacted]", false),
        ]
        for (p, r, anyCase) in patterns {
            t = t.replacingOccurrences(of: p, with: r, options: anyCase ? [.regularExpression, .caseInsensitive] : [.regularExpression])
        }
        return t
    }

    public static func provider(named name: String) -> Provider {
        providers.first { $0.name.lowercased() == name.lowercased() } ?? providers[0]
    }

    /// "OpenRouter" + "google/gemini-3.1-flash-lite" -> "openrouter:google/gemini-3.1-flash-lite".
    public static func spec(provider name: String, model: String) -> String {
        let p = provider(named: name)
        let m = model.trimmingCharacters(in: .whitespacesAndNewlines)
        return "\(p.vendor):\(m.isEmpty ? p.defaultModel : m)"
    }

    /// An absolute WebSocket endpoint from the app's Brain settings.
    public static func sessionURL(_ value: String) -> URL? {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(), ["ws", "wss"].contains(scheme),
              let host = components.host, !host.isEmpty,
              components.fragment == nil,
              components.port.map({ (1...65535).contains($0) }) ?? true
        else { return nil }
        return components.url
    }

    /// Host and port when the brain URL points at this Mac (the only case the app starts a brain).
    public static func localEndpoint(_ urlString: String) -> (host: String, port: Int)? {
        guard let u = URL(string: urlString), let host = u.host?.lowercased(),
              ["127.0.0.1", "localhost", "::1"].contains(host) else { return nil }
        return (host == "localhost" ? "127.0.0.1" : host, u.port ?? 8765)
    }

    /// Which session token a connection to `url` uses (SessionAuth).
    public enum SessionToken: Equatable, Sendable {
        case token(String)
        /// A brain the user pointed the app at on another host: no token is
        /// known, so no handshake (the user chose that brain).
        case remote
        /// A local brain answers but published no token: it may not be the
        /// user's, so nothing is sent to it.
        case unverifiable(String)
    }

    /// The token of the brain the app started (`started`), else the one a
    /// local brain published in ~/.skydive (`published(port)`).
    public static func sessionToken(url: String, started: String?, published: (Int) -> String?) -> SessionToken {
        guard let ep = localEndpoint(url) else { return .remote }
        if let t = started { return .token(t) }
        if let t = published(ep.port) { return .token(t) }
        return .unverifiable(
            "A brain is answering on port \(ep.port), but it published no session token, so SkyDive cannot tell it is yours "
                + "and sends it nothing. Quit it so SkyDive can start its own, or restart it with `skydive serve`.")
    }

    /// Where `make app` / `tools/install/source-install.sh` recorded the brain.
    public struct Install: Codable, Equatable, Sendable {
        public var python: String?
        public var root: String?
        public init(python: String? = nil, root: String? = nil) {
            self.python = python
            self.root = root
        }
    }

    public struct Command: Equatable, Sendable {
        public var executable: String
        public var arguments: [String]
        /// True for the brain shipped inside SkyDive.app (the DMG build).
        public var bundled = false
    }

    /// The brain shipped inside SkyDive.app by tools/release/build-dmg.sh: a
    /// relocatable CPython with the pinned brain in its site-packages.
    public static let bundledBrainDir = "Contents/Resources/brain"
    public static func bundledPython(bundlePath: String) -> String {
        bundlePath + "/" + bundledBrainDir + "/python/bin/python3"
    }

    /// Flags for the bundled interpreter: -I isolates it from the user's
    /// Python (no PYTHON* variables, user site-packages or current folder on
    /// the path), -B never writes bytecode into the signed bundle (it ships
    /// compiled), -u keeps the log unbuffered (-I ignores PYTHONUNBUFFERED).
    public static let bundledFlags = ["-I", "-B", "-u"]

    public enum LaunchError: Error, Equatable {
        case notInstalled
    }

    /// The repo root when the app runs from `<root>/app/build/SkyDive.app`.
    public static func rootNextTo(bundlePath: String) -> String {
        URL(fileURLWithPath: bundlePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().path
    }

    /// Voice settings for the brain the app starts. `local` keeps the audio on
    /// this Mac: speech-to-text goes to a Whisper server on 127.0.0.1 (the
    /// brain refuses any other host). `language` is an ISO 639-1 code, "" =
    /// detect. Command and setting names stay English whatever it is.
    public struct Voice: Equatable, Sendable {
        public var local: Bool
        public var language: String
        /// A speech model the brain runs on this Mac (LocalSpeechModel id),
        /// "" = none. When set it is the speech-to-text, whatever `local` says.
        public var model: String
        public init(local: Bool = false, language: String = "", model: String = "") {
            self.local = local
            self.language = language
            self.model = model
        }

        public static let localSTT = "whisper-local"
        public static let localURL = "http://127.0.0.1:8178/v1"

        /// Shown in Settings > Voice; English names, codes as Whisper takes them.
        public static let languages: [(code: String, name: String)] = [
            ("", "Automatic"), ("en", "English"), ("es", "Spanish"), ("fr", "French"),
            ("de", "German"), ("pt", "Portuguese (Brazil)"), ("ar", "Arabic"), ("hi", "Hindi"),
            ("zh", "Chinese"), ("ja", "Japanese"), ("ko", "Korean"), ("ru", "Russian"),
        ]

        /// Extra `serve` arguments. Only known codes pass, so a stored value
        /// can never inject another flag.
        public var serveArguments: [String] {
            var out: [String] = []
            if let m = LocalSpeechModel.named(model) {
                out += ["--stt", m.id]  // a speech model the brain runs itself
            } else if local {
                out += ["--stt", Self.localSTT]
            }
            if Self.languages.contains(where: { $0.code == language && !$0.code.isEmpty }) {
                out += ["--stt-language", language]
            }
            return out
        }

        /// Whether the disclosure may say "your voice stays on this Mac" and
        /// leave out the Live model's company. The setting alone is not
        /// enough (a brain someone else started ignores it, and our own may
        /// not have restarted yet): true only when the connected brain
        /// reported local speech-to-text (`session.created.voice_local`).
        /// Before it reports, or for an older brain, false.
        public static func staysLocal(brainReported: Bool?) -> Bool { brainReported == true }
    }

    /// Pick the command: the brain bundled in the app (DMG build), then the
    /// recorded venv Python, then the venv next to the app, then `uv run` in
    /// the repo. `exists` is injected for tests; so are `trusted` (an
    /// interpreter or uv only root, admins or this user can replace) and
    /// `safeFolder` (a repo root only they can change), S-08.
    public static func command(install: Install?, bundlePath: String, uvCandidates: [String],
                               host: String, port: Int, providerSpec: String, extraArguments: [String] = [],
                               exists: (String) -> Bool,
                               trusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) },
                               safeFolder: (String) -> Bool = { ChatGPTPlan.safeItem($0) }) throws -> Command {
        let serve = ["-m", "skydive.interfaces.cli", "serve", "--host", host, "--port", String(port), "--provider", providerSpec]
            + extraArguments
        return try pythonCommand(serve, install: install, bundlePath: bundlePath, uvCandidates: uvCandidates,
                                 exists: exists, trusted: trusted, safeFolder: safeFolder)
    }

    /// Any `skydive-agent` subcommand (Settings > Voice runs `speech-model`), with the
    /// same Python as the brain: the one bundled in the app first.
    public static func tool(install: Install?, bundlePath: String, uvCandidates: [String], arguments: [String],
                            exists: (String) -> Bool,
                            trusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) },
                            safeFolder: (String) -> Bool = { ChatGPTPlan.safeItem($0) }) throws -> Command {
        try pythonCommand(["-m", "skydive.interfaces.cli"] + arguments, install: install, bundlePath: bundlePath,
                          uvCandidates: uvCandidates, exists: exists, trusted: trusted, safeFolder: safeFolder)
    }

    /// The same interpreter search for any `python ARGS` (the updater runs
    /// `-m skydive.interfaces.cli update ...` with it).
    public static func pythonCommand(_ pythonArguments: [String], install: Install?, bundlePath: String,
                                     uvCandidates: [String], exists: (String) -> Bool,
                                     trusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) },
                                     safeFolder: (String) -> Bool = { ChatGPTPlan.safeItem($0) }) throws -> Command {
        let cli = pythonArguments
        let bundled = bundledPython(bundlePath: bundlePath)
        if exists(bundled) {
            return Command(executable: bundled, arguments: bundledFlags + cli, bundled: true)
        }
        let nearRoot = rootNextTo(bundlePath: bundlePath)
        // Code we run: a root, an interpreter and uv that another user could
        // replace are skipped as if missing (S-08).
        let roots = [install?.root, nearRoot].compactMap { $0 }
            .filter { exists($0 + "/pyproject.toml") && safeFolder($0) }
        let pythons = [install?.python] + roots.map { $0 + "/.venv/bin/python" }
        if let py = pythons.compactMap({ $0 }).first(where: { exists($0) && trusted($0) }) {
            return Command(executable: py, arguments: cli)
        }
        if let root = roots.first, let uv = uvCandidates.first(where: { exists($0) && trusted($0) }) {
            return Command(executable: uv, arguments: ["run", "--quiet", "--project", root, "python"] + cli)
        }
        throw LaunchError.notInstalled
    }

    public static let notInstalledMessage =
        "SkyDive can't find its brain. In the SkyDive folder, run: make app"

    /// Turn the tail of the brain's log into one plain sentence. `bundled`:
    /// the brain shipped inside the app, so the fix is a fresh download, not
    /// `make app`.
    public static func explain(logTail: String, port: Int, bundled: Bool = false) -> String {
        let t = logTail
        if bundled && (t.contains("No module named") || t.contains("ModuleNotFoundError")
            || t.contains("Library not loaded") || t.contains("code signature")) {
            return "SkyDive's brain is damaged. Download SkyDive again."
        }
        if t.contains("No module named") || t.contains("ModuleNotFoundError") {
            return "The brain's setup is incomplete. In the SkyDive folder, run: make app"
        }
        if t.contains("already in use") || t.contains("Address already in use") || t.contains("Errno 48") {
            return "Port \(port) is in use by another app. Quit it, or change the brain address in Settings."
        }
        if t.contains("must be private") {
            return "~/.skydive is open to other users. Run: chmod 700 ~/.skydive"
        }
        if t.contains("requires a different Python") || t.contains("SyntaxError") {
            return "The brain needs Python 3.11 or later. Run: make app"
        }
        let last = t.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.last { !$0.isEmpty }
        if let last, !last.isEmpty {
            return "The brain stopped: \(last.prefix(160))"
        }
        return "SkyDive couldn't start. See ~/Library/Logs/SkyDive/brain.log"
    }
}
