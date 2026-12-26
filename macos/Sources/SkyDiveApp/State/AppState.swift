import AppKit
import AVFoundation
import Combine
import SkyDiveDesktop
import SkyDiveCore
import Security

/// One executed line and its six clocks (ms), for the popover and History.
struct Step: Identifiable, Codable, Equatable {
    enum Status: String, Codable { case done, active, waiting, todo, failed }
    var id: String  // cmd_id
    var line: String
    var text: String  // plain words: "Typed “Jev”"
    var status: Status
    var ok = true
    var via = ""
    var see: Double?, send: Double?, think: Double?, act: Double?, app: Double?, check: Double?
    var waitedMs: Double?  // confirmation wait inside Act
    var totalMs: Double { [see, send, think, act, app, check].compactMap { $0 }.reduce(0, +) }
}

struct TaskRecord: Identifiable, Codable, Equatable {
    /// A UUID the app assigns when it first sees the task. Older history.json
    /// records kept the brain's task id here; they still load.
    var id: String
    /// "<brain session>/<task id>": the brain numbers tasks from 1 in every
    /// session, so the raw task id is not unique. Nil in older records.
    var run: String?
    var title: String
    var state: String  // active | queued | done | stopped
    var started: Date
    var ended: Date?
    var mode: String
    var notes: [String] = []
    var steps: [Step] = []
    /// How it ended (T8.2); nil in older records and while it runs.
    var ending: TaskEnding? = nil
    /// What it did (T10.2), from the brain; nil for instant commands and older records.
    var receipt: Receipt? = nil
    /// "user" when the user asked for it, "model" otherwise (TaskUpdated.origin); nil in older records.
    var origin: String? = nil
    /// A queued request the brain holds for the user (after a failed task or a
    /// restart, P-30): it starts only when the user starts it. Never written
    /// to history.json: it belongs to a live brain session.
    var paused = false
    var duration: Double { (ended ?? Date()).timeIntervalSince(started) }
    var landed: Bool { state == "done" }

    init(id: String, run: String? = nil, title: String, state: String, started: Date, ended: Date? = nil, mode: String,
         notes: [String] = [], steps: [Step] = [], ending: TaskEnding? = nil, receipt: Receipt? = nil, origin: String? = nil) {
        self.id = id
        self.run = run
        self.title = title
        self.state = state
        self.started = started
        self.ended = ended
        self.mode = mode
        self.notes = notes
        self.steps = steps
        self.ending = ending
        self.receipt = receipt
        self.origin = origin
    }

    enum CodingKeys: String, CodingKey { case id, run, title, state, started, ended, mode, notes, steps, ending, receipt, origin }

    /// A record from history.json. Only what identifies it is required; a
    /// list, ending or receipt that is missing (an older file) or cannot be
    /// read (a newer or hand-edited one) loads empty, and a step that cannot
    /// be read is dropped on its own, so one bad value never costs the record.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        run = try? c.decodeIfPresent(String.self, forKey: .run)
        title = try c.decode(String.self, forKey: .title)
        state = try c.decode(String.self, forKey: .state)
        started = try c.decode(Date.self, forKey: .started)
        ended = try? c.decodeIfPresent(Date.self, forKey: .ended)
        mode = (try? c.decodeIfPresent(String.self, forKey: .mode)) ?? ""
        notes = (try? c.decodeIfPresent([String].self, forKey: .notes)) ?? []
        steps = ((try? c.decodeIfPresent([LenientValue<Step>].self, forKey: .steps)) ?? []).compactMap(\.value)
        ending = try? c.decodeIfPresent(TaskEnding.self, forKey: .ending)
        receipt = try? c.decodeIfPresent(Receipt.self, forKey: .receipt)
        origin = try? c.decodeIfPresent(String.self, forKey: .origin)
    }
}

/// Decodes `T`, or nil when that one value is bad (history.json).
struct LenientValue<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

/// A request waiting for the brain. A string literal is a typed request.
struct PendingText: Equatable, ExpressibleByStringLiteral {
    var text: String
    var replay = false
    init(text: String, replay: Bool = false) {
        self.text = text
        self.replay = replay
    }
    init(stringLiteral value: String) { self.init(text: value) }
}

/// A push-to-talk press waiting for the brain, as `PendingText` waits for a
/// typed one: its audio so far, and how it ended (nil: still talking).
struct PendingSpeech: Equatable {
    /// The talk key going up.
    struct Release: Equatable {
        var dictation: Bool
        /// Where the pointer was then, in global points: a spoken "click"
        /// lands there, not where the pointer is once the session is up.
        var pointer: CGPoint
    }

    /// 60 seconds of 24 kHz PCM16; audio past that is dropped.
    static let maxBytes = 24_000 * 2 * 60
    var chunks: [Data] = []
    var bytes = 0
    var release: Release?

    mutating func add(_ chunk: Data) {
        guard bytes + chunk.count <= Self.maxBytes else { return }
        chunks.append(chunk)
        bytes += chunk.count
    }
}

/// History bookkeeping: brain events land on the record of their own run.
enum TaskBook {
    static func run(session: String?, task: String) -> String { "\(session ?? "")/\(task)" }

    /// Applies a task update; a task first seen gets a new record (fresh
    /// UUID, start time and mode) even when an older run had the same task id.
    static func update(_ t: TaskUpdated, session: String?, mode: String, in tasks: inout [TaskRecord], now: Date = Date()) {
        let key = run(session: session, task: t.task_id)
        if let i = tasks.firstIndex(where: { $0.run == key }) {
            tasks[i].state = t.state
            tasks[i].title = t.title
            if let n = t.notes { tasks[i].notes = n }
            if let o = t.origin { tasks[i].origin = o }
            tasks[i].paused = t.state == "queued" && t.paused == true
            if t.state == "done" || t.state == "stopped" { tasks[i].ended = tasks[i].ended ?? now }
            // A re-activated task runs again: its old ending no longer applies.
            tasks[i].ending = t.state == "active" || t.state == "queued" ? nil : t.ending ?? tasks[i].ending
        } else {
            let ended: Date? = t.state == "done" || t.state == "stopped" ? now : nil
            var record = TaskRecord(id: UUID().uuidString, run: key, title: t.title, state: t.state, started: now, ended: ended,
                                    mode: mode, notes: t.notes ?? [], ending: t.ending, origin: t.origin)
            record.paused = t.state == "queued" && t.paused == true
            tasks.insert(record, at: 0)
        }
        tasks = retainingHistory(tasks, session: session)
    }

    /// Keep the newest 200 finished records and this session's unfinished
    /// runs. An unfinished record of an earlier session (the app or the brain
    /// quit mid-task) never finishes, so it counts toward the 200 like a
    /// finished one instead of staying forever.
    static func retainingHistory(_ tasks: [TaskRecord], session: String?) -> [TaskRecord] {
        let prefix = run(session: session, task: "")
        var kept = 0
        return tasks.filter { task in
            if task.state == "active" || task.state == "queued", task.run?.hasPrefix(prefix) ?? false { return true }
            kept += 1
            return kept <= 200
        }
    }

    /// The active task of this session (never a stale record from history).
    static func activeIndex(session: String?, in tasks: [TaskRecord]) -> Int? {
        let prefix = run(session: session, task: "")
        return tasks.firstIndex { $0.state == "active" && ($0.run?.hasPrefix(prefix) ?? false) }
    }

    /// Marks unfinished records of earlier sessions stopped (the brain or the
    /// app quit mid-task): they never finish, and an "active" one would keep
    /// counting as a running task. Returns whether anything changed.
    @discardableResult
    static func stopStale(session: String?, in tasks: inout [TaskRecord], now: Date = Date()) -> Bool {
        let prefix = run(session: session, task: "")
        var changed = false
        for i in tasks.indices where tasks[i].state == "active" || tasks[i].state == "queued" {
            guard !(tasks[i].run?.hasPrefix(prefix) ?? false) else { continue }
            tasks[i].state = "stopped"
            tasks[i].ended = tasks[i].ended ?? now
            changed = true
        }
        return changed
    }

    /// Marks this session's unfinished records stopped when its connection to
    /// the brain drops (the brain quit or restarted mid-task): the brain can
    /// never finish them, and History should say why now, not only once a
    /// new session opens. Returns whether anything changed.
    @discardableResult
    static func stopOnDisconnect(session: String?, why: String, in tasks: inout [TaskRecord], now: Date = Date()) -> Bool {
        let reason = why.isEmpty ? "Lost the connection to the brain" : "Lost the connection to the brain: \(why)"
        return stop(session: session, reason: reason, in: &tasks, now: now)
    }

    /// Marks this session's running and queued records stopped, with `reason`.
    @discardableResult
    static func stop(session: String?, reason: String, in tasks: inout [TaskRecord], now: Date = Date()) -> Bool {
        guard let session else { return false }  // never connected: no record is this session's
        let prefix = run(session: session, task: "")
        var changed = false
        for i in tasks.indices where tasks[i].state == "active" || tasks[i].state == "queued" {
            guard tasks[i].run?.hasPrefix(prefix) ?? false else { continue }
            tasks[i].state = "stopped"
            tasks[i].ended = tasks[i].ended ?? now
            tasks[i].ending = TaskEnding(status: "stopped", reason: String(reason.prefix(300)))
            changed = true
        }
        return changed
    }

    /// Attaches a finished task's receipt to its record in this session (T10.2).
    static func attach(_ r: TaskReceipt, session: String?, in tasks: inout [TaskRecord]) {
        let key = run(session: session, task: r.task_id)
        guard let i = tasks.firstIndex(where: { $0.run == key }) else { return }
        tasks[i].receipt = r.receipt
    }

    /// Records a finished command as a step of the active task, matching
    /// command ids within that record only.
    static func record(_ step: Step, session: String?, in tasks: inout [TaskRecord]) {
        guard let i = activeIndex(session: session, in: tasks) else { return }
        if let j = tasks[i].steps.firstIndex(where: { $0.id == step.id }) { tasks[i].steps[j] = step } else { tasks[i].steps.append(step) }
    }

    /// The step a clock report belongs to: command ids restart with each
    /// brain session, so only this session's records are searched.
    static func stepIndex(cmd: String, session: String?, in tasks: [TaskRecord]) -> (Int, Int)? {
        let prefix = run(session: session, task: "")
        for i in tasks.indices where tasks[i].run?.hasPrefix(prefix) ?? false {
            if let j = tasks[i].steps.firstIndex(where: { $0.id == cmd }) { return (i, j) }
        }
        return nil
    }
}

enum ConnectionStatus: Equatable { case off, connecting, connected, unreachable(String) }

/// The brain uses Listening between tasks even when the client microphone is closed.
struct MenuBarActivity {
    let label: BuddyState
    let microphoneOpen: Bool

    var displayLabel: BuddyState {
        guard label == .idle || label == .listening else { return label }
        return microphoneOpen ? .listening : .idle
    }

    var isActive: Bool {
        microphoneOpen || label == .thinking || label == .working || label == .waiting
    }
}

/// App-wide state. Settings persist in UserDefaults, history in Application
/// Support, API keys in the Keychain (never in files).
final class AppState: ObservableObject {
    /// Where settings persist. `--self-test` swaps in a throwaway suite before
    /// `shared` is first touched, so a test never changes the user's settings.
    /// Only the app's entry points set it. Tests pass their own store to
    /// `init(store:)` instead: tests run in parallel, and one that swapped this
    /// global changed the settings another test's AppState read.
    static var store = UserDefaults.standard
    /// Where task memory lives; `--self-test` points it at its own folder.
    /// ~/.skydive; a throwaway folder in the test suite, which never reads
    /// or writes the user's own memory.json.
    static var memoryDirectory = HistoryStore.isTestProcess
        ? FileManager.default.temporaryDirectory.appendingPathComponent("skydive-tests-memory-\(getpid())", isDirectory: true)
        : MemoryStore.defaultDirectory
    static let shared = AppState(memory: MemoryStore(directory: memoryDirectory))

    @Published var mode: InputMode {
        didSet {
            defaults.set(mode.rawValue, forKey: "mode")
            if mode != oldValue, let active = session {
                active.close()
                session = nil
                takeoverNote = nil
                status = .off
                label = .idle
                // The first-run dry run's session is gone with its task: it
                // fails (and drops its request and forced dry run) instead of
                // staying Running forever.
                if demo == .running { failPending("The mode changed before the dry run finished.") }
                // Live sends no request that would reconnect: without a new
                // session its open mic would stream to nothing. A typed
                // request still waiting for the closed session goes to the
                // new one, as it does when the mode changes while the brain starts.
                if live || !pendingText.isEmpty { connect() }
            }
        }
    }
    @Published var brainURL: String { didSet { defaults.set(brainURL, forKey: "brainURL") } }
    @Published var provider: String { didSet { defaults.set(provider, forKey: "provider") } }
    @Published var model: String { didSet { defaults.set(model, forKey: "model") } }
    @Published var driveConsent: Bool { didSet { defaults.set(driveConsent, forKey: "driveConsent"); if !driveConsent && mode == .drive { mode = .background } } }
    /// Ask before sending, deleting, paying or entering credentials (default
    /// on). Off: SkyDive never asks. Sent to the brain in session.create.
    @Published var confirmRisky: Bool { didSet { defaults.set(confirmRisky, forKey: "confirmRisky"); captureChanged(oldValue != confirmRisky) } }
    /// Settings > Privacy > Safety "Time to decide". A stored value outside
    /// the three choices (1 to 10 s were allowed before) is kept and listed.
    @Published var countdown: Int {
        didSet {
            let clamped = min(10, max(1, countdown))
            if clamped != countdown {
                countdown = clamped
                return
            }
            defaults.set(countdown, forKey: "countdown")
            session?.confirmCountdown = Double(countdown)
        }
    }
    @Published var showBuddy: Bool { didSet { defaults.set(showBuddy, forKey: "showBuddy"); overlay.model.visible = showBuddy } }
    @Published var followCursor: Bool { didSet { defaults.set(followCursor, forKey: "followCursor"); overlay.model.followPointer = followCursor } }

    /// Settings > General > Companion: `showBuddy` and `followCursor` as one choice.
    var companionPresence: CompanionPresence {
        get { !showBuddy ? .hidden : followCursor ? .followsPointer : .staysPut }
        set {
            switch newValue {
            case .followsPointer: showBuddy = true; followCursor = true
            case .staysPut: showBuddy = true; followCursor = false
            case .hidden: showBuddy = false  // following is kept for when it shows again
            }
        }
    }
    /// SkyDive's own windows in the frames. No control (off: the more private
    /// choice); the settings migration resets a stored `true` once. Applied
    /// like the other capture settings: a fresh session picks it up
    /// (capture.includeOwnWindows and the overlay's capture visibility).
    @Published var letModelSeeSkyDive: Bool {
        didSet {
            defaults.set(letModelSeeSkyDive, forKey: "seeSkyDive")
            captureChanged(oldValue != letModelSeeSkyDive)
        }
    }
    /// Settings > Privacy > Share "All displays": every display in each frame
    /// (T7.5), off by default. Whole-screen sharing only; Private mode shares one app.
    @Published var shareAllDisplays: Bool {
        didSet {
            defaults.set(shareAllDisplays, forKey: "shareAllDisplays")
            captureChanged(oldValue != shareAllDisplays)
        }
    }
    /// Drawings: the model may draw on screen, sees its own drawings in the
    /// frames (on by default, so it can check them), and the companion glides
    /// at this speed. No controls: the defaults apply, and a value stored by
    /// an earlier version stays honoured (drawings stay dismissable with Esc,
    /// a click, or the drawing's Erase menu).
    @Published var drawingOn: Bool {
        didSet { defaults.set(drawingOn, forKey: "drawingOn"); overlay.drawing.store.setPaused(!drawingOn) }
    }
    /// Settings > Privacy > Receipts "Keep before and after pictures"
    /// (P-25), off by default: the brain we start keeps two small pictures
    /// per task on this Mac (`--receipt-pictures`), only in one-app sessions
    /// and never when a password field may show. A session setting: turning
    /// it on waits for a running task, turning it off stops it
    /// (`sessionSettingsChanged`); the next session restarts our brain with it.
    @Published var receiptPictures: Bool {
        didSet {
            defaults.set(receiptPictures, forKey: "receiptPictures")
            captureChanged(oldValue != receiptPictures)
        }
    }
    @Published var drawingsVisible: Bool {
        didSet {
            defaults.set(drawingsVisible, forKey: "drawingsVisible")
            overlay.drawing.setVisibleToModel(drawingsVisible)
            captureChanged(oldValue != drawingsVisible)
        }
    }
    @Published var cursorSpeed: Theme.Buddy.Speed {
        didSet { defaults.set(cursorSpeed.rawValue, forKey: "cursorSpeed"); Theme.Buddy.speed = cursorSpeed }
    }
    @Published var onboarded: Bool { didSet { defaults.set(onboarded, forKey: "onboarded") } }
    /// `screen` (default): the whole display goes to the model. `app`: Private
    /// mode, only `privateApp`'s windows.
    @Published var captureMode: CaptureMode { didSet { defaults.set(captureMode.rawValue, forKey: "captureMode"); captureChanged(oldValue != captureMode) } }
    @Published var privateApp: String { didSet { defaults.set(privateApp, forKey: "privateApp"); captureChanged(oldValue != privateApp && captureMode == .app) } }
    /// The companies the user accepted in the disclosure (what SkyDive
    /// sends, and to whom). Stored as a set, so turning Live on or switching
    /// the model to a company not in it asks again before any frame or audio
    /// goes there.
    @Published var consent: Disclosure.Consent {
        didSet { defaults.set(consent.stored, forKey: "disclosureRecipients") }
    }
    /// Live was asked for, but its company is not accepted yet: the
    /// disclosure names it, and accepting turns Live on.
    @Published var wantsLive = false
    /// Who receives data right now (with the Live model while Live is on or asked for).
    var shownRecipients: [String] { recipients(includeLive: live || wantsLive) }
    /// Accepted, and the acceptance covers everyone who would receive data now.
    /// No frame is sent before this (connect() waits for it).
    var disclosureAccepted: Bool { consent.covers(shownRecipients) }
    /// Set when something wanted to connect before the disclosure was accepted.
    @Published var needsDisclosure = false
    /// Shows the disclosure window (set by the app delegate).
    var showDisclosure: () -> Void = {}

    /// Start the local brain when nothing answers at a local address. No
    /// control: on by default; `defaults write ai.skydive.app autoStartBrain -bool NO` turns it off.
    @Published var autoStartBrain: Bool { didSet { defaults.set(autoStartBrain, forKey: "autoStartBrain") } }
    /// Settings > General "Check for updates automatically": check GitHub for a signed newer release once a day.
    /// Off by default: until it is on, or the user clicks "Check for Updates...",
    /// SkyDive makes no update request. It only tells; it never downloads by itself.
    @Published var updateDaily: Bool { didSet { defaults.set(updateDaily, forKey: "updateDailyCheck") } }
    /// Set by the update controller: one line in the popover when the daily check found a release.
    @Published var updateNote: String?
    /// Told after each brain start (updates: two failures in a row offer the previous version).
    var brainHealth: (Bool) -> Void = { _ in }
    /// The popover's "Download…" on the update note (set by the app delegate).
    var openUpdate: () -> Void = {}
    /// Speech-to-text on a local Whisper server (README: Voice that stays on
    /// your Mac). No control: off by default, and a stored `true` stays
    /// honoured. Downloaded speech models (Settings > Voice) cover the same need.
    @Published var voiceLocal: Bool { didSet { defaults.set(voiceLocal, forKey: "voiceLocal") } }
    /// Spoken language, ISO 639-1 ("" = detect).
    @Published var voiceLanguage: String { didSet { defaults.set(voiceLanguage, forKey: "voiceLanguage") } }
    /// How much pointer motion counts as "you took control" in Drive and Dry-run.
    @Published var pointerTolerance: PointerTolerance {
        didSet {
            defaults.set(pointerTolerance.rawValue, forKey: "pointerTolerance")
            if pointerTolerance != oldValue { sessionSettingsChanged() }  // the input tap reads it at session start
        }
    }

    // Spoken replies (Settings > Voice). Applied to the next session.
    @Published var voiceOn: Bool { didSet { defaults.set(voiceOn, forKey: "voiceOn"); speechChanged() } }
    @Published var voiceEngine: SpeechSettings.Engine { didSet { defaults.set(voiceEngine.rawValue, forKey: "voiceEngine"); speechChanged() } }
    @Published var voiceName: String { didSet { defaults.set(voiceName, forKey: "voiceName"); speechChanged() } }
    @Published var voiceRate: Double { didSet { defaults.set(voiceRate, forKey: "voiceRate"); speechChanged() } }

    /// The Live model's voice plays only with Speak replies on (opt-in, off by
    /// default) and never in a quiet session.
    var liveVoice: Bool { voiceOn && !quietSessions }

    var speechSettings: SpeechSettings {
        SpeechSettings(enabled: voiceOn, engine: voiceEngine, voice: voiceName.isEmpty ? nil : voiceName, rate: voiceRate)
    }

    /// The running session keeps its engine; swap it for the new settings.
    func speechChanged() {
        session?.speakLive = liveVoice
        session?.setSpeech(speechSettings, key: { KeychainStore.read(account: "OPENAI_API_KEY") })
    }

    /// "Play a test reply" (onboarding and Settings > Voice): one fixed line in
    /// the picked voice. No microphone, no brain. The cloud voice sends only
    /// this line to OpenAI, and only with its key saved; otherwise it plays on this Mac.
    static let testReplyText = "Hi, I'm SkyDive. Hold the talk keys and tell me what to do."
    var testVoice: SpeechEngine?

    func playTestReply(_ text: String = AppState.testReplyText) {
        testVoice?.stop()
        var s = speechSettings
        s.enabled = true
        testVoice = Speech.make(s, openAIKey: { KeychainStore.read(account: "OPENAI_API_KEY") })
        testVoice?.speak(text)
    }

    /// Opens onboarding again (Settings > General "Set Up Again…"). Set by the app delegate.
    var runOnboarding: () -> Void = {}

    /// The Settings tab shown (and the one the next open shows).
    @Published var settingsTab: SettingsTab = .general
    /// Shows the Settings window (set by the app delegate).
    var showSettings: () -> Void = {}

    /// Opens Settings on `tab`: notices use it instead of naming a path.
    func openSettings(tab: SettingsTab) {
        settingsTab = tab
        showSettings()
    }

    /// Shortcuts, microphone and memory (one JSON value in UserDefaults).
    @Published var companion: CompanionSettings {
        didSet {
            companion.save(to: defaults)
            if companion.talk != oldValue.talk || companion.stop != oldValue.stop || companion.open != oldValue.open
                || companion.dictate != oldValue.dictate {
                shortcutsChanged?()
            }
            if companion.memoryEnabled != oldValue.memoryEnabled { sendMemory() }
        }
    }
    /// Set by the app delegate: re-register the global shortcuts.
    var shortcutsChanged: (() -> Void)?
    /// A shortcut another app or macOS already holds, in plain words.
    @Published var shortcutNote: String?
    /// Why the open shortcut does not work on this Mac (set when shortcuts
    /// are registered); nil when it works. Settings and onboarding show it.
    @Published var openShortcutNote: String?
    /// The open shortcut, only when it works on this Mac.
    var workingOpenShortcut: Shortcut? { openShortcutNote == nil ? companion.open : nil }
    /// Set on the launch where a saved ⌃Space was changed to ⌃⇧Space.
    @Published var talkMovedNote: String?
    /// The latest answer SkyDive gave in words (Copy / Insert).
    @Published var answer: String?
    @Published var answerNote: String?
    let memory: MemoryStore
    let loginItem: LaunchAtLogin
    let microphones: AudioInputListing
    var pasteboard: PasteboardWriting = SystemPasteboard()

    @Published var status: ConnectionStatus = .off
    @Published var label: BuddyState = .idle
    @Published var tasks: [TaskRecord] = []
    @Published var draft = ""
    @Published var listening = false
    @Published var live = false
    @Published var liveDetail: String?
    /// The model that transcribes on this Mac (LocalSpeechModel id); "" = in the cloud.
    @Published var speechModel: String {
        didSet {
            guard speechModel != oldValue else { return }
            defaults.set(speechModel, forKey: "speechModel")
            if !speechModel.isEmpty && live { endLive(notify: true) }
            brainSettingsChanged()
        }
    }
    @Published var liveProvider: String { didSet { defaults.set(liveProvider, forKey: "liveProvider") } }
    /// One line about the brain: who runs it, or what went wrong, in plain words.
    @Published var brainNote: String?
    /// "Use my ChatGPT plan": is the user's Codex CLI there and signed in (category only).
    @Published var chatgptSignIn: ChatGPTPlan.SignIn = .unchecked
    /// Onboarding's "Signed in on this Mac": each agent CLI's own status check (category only).
    @Published var agentAccounts: [AgentCLI: AgentAccount] = [:]
    /// The onboarding page a first run left off on (`OnboardingStep.key`), so a
    /// relaunch (macOS asks to quit and reopen after Screen Recording) resumes there.
    var onboardingResumeStep: String? {
        get { defaults.string(forKey: "onboardingStep") }
        set { defaults.set(newValue, forKey: "onboardingStep") }
    }
    /// The first-run dry run: nil = not run, else what happened.
    @Published var demo: DemoState = .idle

    enum DemoState: Equatable { case idle, running, done(planned: Int, said: String), failed(String) }

    let defaults: UserDefaults
    let overlay = OverlayController()
    /// Writes history.json: soon while a task runs, at once when it ends.
    var history = HistorySaver()
    let brain = BrainProcess()
    /// Keychain read for the brain we start; `--self-test` reads nothing.
    var brainKeys: ([String]) -> [String: String] = { KeychainStore.keys(for: $0) }
    /// Is a key saved for this account (existence only); `--shot` answers without the Keychain.
    var keyIsSaved: (String) -> Bool = { AppState.keyPresence.has($0) }
    /// Remembered for a few seconds: the popover's model card asks on every redraw.
    static let keyPresence = KeyPresence(lookup: { KeychainStore.has(account: $0) })
    /// `--self-test` sessions: no screen capture (plain gray frames instead),
    /// no input tap, no Drop flight and no voice, so its dry run asks for no
    /// permission, records nothing, draws nothing on screen and stays silent.
    var quietSessions = false
    var pendingText: [PendingText] = []
    /// Push-to-talk presses made before the session was up, oldest first; the
    /// last one may still be going (sent once `session.created` arrives).
    var pendingSpeech: [PendingSpeech] = []
    var forcedMode: InputMode?
    var session: ClientSession? {
        // openSession assigns it right after reading these settings into its config.
        didSet { if session !== oldValue { sessionStartedWith = session == nil ? nil : sessionSettingsNow } }
    }
    /// The settings the running session read when it started (Share, "Ask
    /// before…", Pointer): what `sessionSettingsChanged` compares a change with.
    private(set) var sessionStartedWith: SessionSettings?
    /// Replaced in tests by a fake that never opens the microphone.
    var mic: MicInput = MicStreamer()
    /// Where the pointer is, in global points; replaced in tests.
    var pointerNow: () -> CGPoint = { Displays.pointer }
    /// Connects a new session; replaced in tests so no socket opens.
    var startSession: (ClientSession) -> Void = { $0.start() }
    var audioSeq: UInt32 = 0
    var confirmStarted: [String: Date] = [:]
    /// The brain session task and command ids belong to (set on connect).
    var brainSession: String?
    /// Saved routines and their schedules (Settings > Routines). Kept on this
    /// Mac; sent with routines.set to a brain that accepts them.
    lazy var routines: RoutinesModel = {
        let m = RoutinesModel(url: HistoryStore.enabled ? RoutineLibrary.defaultURL : nil)
        m.sendList = { [weak self] list in
            guard let self, let s = self.session, self.status == .connected else { return false }
            s.setRoutines(list.routines)
            return true
        }
        m.startRun = { [weak self] name, scheduled in
            guard let self, let s = self.session, self.status == .connected, self.disclosureAccepted else { return false }
            s.runRoutine(name, scheduled: scheduled)
            return true
        }
        m.connect = { [weak self] in
            guard let self, self.status != .connecting else { return }
            self.connect()
        }
        m.consentMissing = { [weak self] in self.map { !$0.disclosureAccepted } ?? false }
        m.askConsent = { [weak self] in  // as ask() does: accepting connects with sharing on
            self?.needsDisclosure = true
            self?.showDisclosure()
        }
        return m
    }()

    /// `store`: where settings persist (default: `AppState.store`, read once here).
    init(store: UserDefaults = AppState.store, memory: MemoryStore = MemoryStore(directory: AppState.memoryDirectory),
         loginItem: LaunchAtLogin = LaunchAtLogin(), microphones: AudioInputListing = CoreAudioInputs()) {
        self.defaults = store
        self.memory = memory
        self.loginItem = loginItem
        self.microphones = microphones
        let d = store
        Self.simplifySettings(d)  // before anything is read
        // Not ⌃Space on a Mac where macOS switches the input source on it: the
        // default, and a saved ⌃Space once (the popover says so). Sample and
        // self-test settings keep the plain default.
        var talkMoved = false
        if d === UserDefaults.standard {
            let loaded = CompanionSettings.load(from: d, symbolicHotKeys: AppState.symbolicHotKeys,
                                                keyboardSources: AppState.keyboardSources)
            companion = loaded.settings
            talkMoved = loaded.moved
        } else {
            companion = CompanionSettings.load(from: d)
        }
        mode = InputMode(rawValue: d.string(forKey: "mode") ?? "") ?? .background
        brainURL = d.string(forKey: "brainURL") ?? SkyDive.defaultBrainURL
        provider = d.string(forKey: "provider") ?? "OpenAI"
        model = d.string(forKey: "model") ?? "gpt-6-luna"
        driveConsent = d.bool(forKey: "driveConsent")
        confirmRisky = d.object(forKey: "confirmRisky") as? Bool ?? true
        let storedCountdown = d.object(forKey: "countdown") as? Int ?? 3
        countdown = min(10, max(1, storedCountdown))
        showBuddy = d.object(forKey: "showBuddy") as? Bool ?? true
        followCursor = d.object(forKey: "followCursor") as? Bool ?? true
        letModelSeeSkyDive = d.bool(forKey: "seeSkyDive")
        shareAllDisplays = d.bool(forKey: "shareAllDisplays")
        drawingOn = d.object(forKey: "drawingOn") as? Bool ?? true
        drawingsVisible = d.object(forKey: "drawingsVisible") as? Bool ?? true
        receiptPictures = d.bool(forKey: "receiptPictures")  // off unless turned on
        cursorSpeed = Theme.Buddy.Speed(rawValue: d.string(forKey: "cursorSpeed") ?? "") ?? .normal
        onboarded = d.bool(forKey: "onboarded")
        captureMode = CaptureMode(rawValue: d.string(forKey: "captureMode") ?? "") ?? .defaultMode
        privateApp = d.string(forKey: "privateApp") ?? ""
        consent = Disclosure.Consent()
        speechModel = LocalSpeechModel.named(d.string(forKey: "speechModel"))?.id ?? ""
        liveProvider = LiveProviders.forApp(d.string(forKey: "liveProvider"))
        autoStartBrain = d.object(forKey: "autoStartBrain") as? Bool ?? true
        updateDaily = d.bool(forKey: "updateDailyCheck")  // off unless turned on
        voiceLocal = d.bool(forKey: "voiceLocal")
        voiceLanguage = d.string(forKey: "voiceLanguage") ?? ""
        // Answers are written on screen; speaking them is opt-in (off until turned on).
        voiceOn = d.object(forKey: "voiceOn") as? Bool ?? false
        voiceEngine = SpeechSettings.Engine(rawValue: d.string(forKey: "voiceEngine") ?? "") ?? .system  // cloud is opt-in
        voiceName = d.string(forKey: "voiceName") ?? ""
        voiceRate = d.object(forKey: "voiceRate") as? Double ?? 0.5
        pointerTolerance = PointerTolerance(rawValue: d.string(forKey: "pointerTolerance") ?? "") ?? .standard
        brainTuning = BrainTuning.load(from: d)
        // From this store, like every other setting (never the user's own
        // settings when a test or `--self-test` passes its own).
        fallbackProviders = d.stringArray(forKey: "fallbackProviders") ?? []
        handsFreeWakeWord = d.object(forKey: "handsFreeWakeWord") as? Bool ?? true
        tasks = HistoryStore.load()
        // Before the set existed a plain flag was stored. An old `true`
        // counts as accepted for the current recipients (Live off): turning
        // Live on, or a new company, asks again.
        consent = Disclosure.Consent.load(stored: d.stringArray(forKey: "disclosureRecipients"),
                                          legacyAccepted: d.bool(forKey: "disclosureAccepted"),
                                          legacyRecipients: { self.recipients(includeLive: false) })
        if d.object(forKey: "disclosureAccepted") != nil {
            d.set(consent.stored, forKey: "disclosureRecipients")
            d.removeObject(forKey: "disclosureAccepted")
        }
        if talkMoved { talkMovedNote = SystemShortcuts.movedNote() }
        Theme.Buddy.speed = cursorSpeed  // didSet does not run in init
        overlay.drawing.setVisibleToModel(drawingsVisible)
        if !drawingOn { overlay.drawing.store.setPaused(true) }
    }

    /// Settings simplified (one time, on the first launch of this version):
    /// the controls for ask-when-unsure, the context window, compaction and
    /// "Let the model see SkyDive" are gone, so a value stored for them could
    /// no longer be seen or changed. Ask when unsure, the context window and
    /// compaction go back to the brain's own settings (a stored "never ask"
    /// would otherwise stay hidden); SkyDive's own windows leave the frames
    /// again (the more private choice). The never-touch list is never
    /// touched. The dead `speed` value is dropped.
    static let simplifiedSettingsKey = "settingsSimplified"

    static func simplifySettings(_ d: UserDefaults) {
        guard !d.bool(forKey: simplifiedSettingsKey) else { return }
        var t = BrainTuning.load(from: d)
        t.actMinConfidence = nil
        t.contextTokens = nil
        t.compactAt = nil
        t.save(to: d)
        d.set(false, forKey: "seeSkyDive")
        d.removeObject(forKey: "speed")
        d.set(true, forKey: simplifiedSettingsKey)
    }

    /// macOS acts on this shortcut itself (an input-source shortcut); replaced in tests.
    var systemHoldsShortcut: (Shortcut) -> Bool = {
        SystemShortcuts.holds($0, symbolicHotKeys: AppState.symbolicHotKeys, keyboardSources: AppState.keyboardSources)
    }

    /// Talk's default on this Mac: ⌃Space, or ⌃⇧Space where macOS switches
    /// input sources on ⌃Space (as a first launch picks).
    var defaultTalk: Shortcut { systemHoldsShortcut(.defaultTalk) ? SystemShortcuts.fallbackTalk : .defaultTalk }

    /// Settings' "Use Default" for Talk. Another shortcut on the same keys is
    /// cleared: two actions cannot share them.
    func useDefaultTalk() {
        let talk = defaultTalk
        var c = companion
        c.talk = talk
        if c.stop == talk { c.stop = nil }
        if c.open == talk { c.open = nil }
        if c.dictate == talk { c.dictate = nil }
        companion = c
    }

    /// macOS's own shortcut table and enabled keyboards (read-only preferences).
    static var symbolicHotKeys: [String: Any]? {
        UserDefaults(suiteName: "com.apple.symbolichotkeys")?.dictionary(forKey: "AppleSymbolicHotKeys")
    }
    static var keyboardSources: Int {
        SystemShortcuts.keyboardSources(
            UserDefaults(suiteName: "com.apple.HIToolbox")?.array(forKey: "AppleEnabledInputSources") as? [[String: Any]])
    }

    var providerSpec: String { BrainLaunch.spec(provider: provider, model: model) }

    /// Voice flags for the brain we start (a brain someone else runs keeps its own).
    /// The voice is set to stay on this Mac: the Whisper server or a speech
    /// model downloaded in Settings > Voice. Live, which streams the mic, stays off.
    var voiceKeptLocal: Bool { voiceLocal || !speechModel.isEmpty }
    var brainArguments: [String] {
        BrainLaunch.Voice(local: voiceLocal, language: voiceLanguage, model: speechModel).serveArguments
            + BrainLaunch.fallbackArguments(fallbackProviders, primary: provider)
            + brainTuning.serveArguments
            + [BrainTuning.receiptPicturesArgument(receiptPictures)]
    }

    /// Ask when unsure, compaction and never-touch apps for the brain we start
    /// (P-16, P-12; Settings > Models and Privacy). A change restarts it
    /// through `setBrainTuning`.
    @Published var brainTuning: BrainTuning { didSet { brainTuning.save(to: defaults) } }

    /// Saves the change and, when it alters the brain's flags, restarts our
    /// brain once the control has been still for `tuningRestartDelay` (a
    /// slider drag restarts it once, not on every step).
    func setBrainTuning(_ new: BrainTuning) {
        // The flags, and the never-touch apps, which go down stdin (P-31).
        let before = (brainTuning.serveArguments, brainTuning.settingsLine)
        brainTuning = new
        guard brainTuning.serveArguments != before.0 || brainTuning.settingsLine != before.1 else { return }
        tuningRestart?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.applyBrainSettings() }
        tuningRestart = work
        DispatchQueue.main.asyncAfter(deadline: .now() + tuningRestartDelay, execute: work)
    }
    private var tuningRestart: DispatchWorkItem?
    var tuningRestartDelay: TimeInterval = 0.8

    /// Planners to try when the chosen one is busy or down (T10.5), in order.
    @Published var fallbackProviders: [String] = [] {
        didSet { defaults.set(fallbackProviders, forKey: "fallbackProviders") }
    }

    /// What the connected brain says about its speech-to-text
    /// (`session.created.voice_local`); nil before it says so or for an older brain.
    @Published var brainReportsVoiceLocal: Bool?

    /// True only when the connected brain reported that the voice stays on
    /// this Mac: what the disclosure says, and what drops the Live model's
    /// company from the recipients. The setting alone never counts.
    var voiceStaysLocal: Bool { BrainLaunch.Voice.staysLocal(brainReported: brainReportsVoiceLocal) }

    // MARK: - What leaves the Mac

    /// Who receives data: the model's company, the Live model's (only while
    /// Live is on), and OpenAI when its key is saved (speech-to-text and the
    /// safety check).
    func recipients(includeLive: Bool) -> [String] {
        Disclosure.recipients(provider: provider, model: model, liveProvider: includeLive ? LiveProviders.forApp(liveProvider) : nil,
                              openAIKey: KeychainStore.has(account: "OPENAI_API_KEY"), localBaseURL: localBaseURL,
                              voiceLocal: voiceStaysLocal, fallbacks: fallbackProviders)
    }

    /// Where the Local (Ollama) model runs, as the brain will read it.
    var localBaseURL: String? { brainBaseURL(vendor: "ollama") }

    /// A vendor's custom base URL as the brain will read it (environment, then
    /// its config file); nil for the company's own API. The onboarding key
    /// check sends the key there, as the brain will.
    func brainBaseURL(vendor: String) -> String? {
        let config = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/skydive/config.toml")
        return Disclosure.baseURL(vendor: vendor, env: ProcessInfo.processInfo.environment,
                                  configText: try? String(contentsOf: config, encoding: .utf8))
    }

    /// Who receives per-app notes: the planner, and each fallback planner
    /// (the brain hands a fallback the same prompt when it answers), named
    /// like the disclosure. Empty: they stay on this Mac.
    var notesRecipients: [String] {
        var out: [String] = []
        let planners = [(provider, Optional(model))] + fallbackProviders.map { ($0, String?.none) }
        for (name, m) in planners where !BrainLaunch.provider(named: name).scripted {
            if let r = Disclosure.notesRecipient(provider: name, model: m, localBaseURL: localBaseURL), !out.contains(r) {
                out.append(r)
            }
        }
        return out
    }

    var disclosureText: String {
        Disclosure.firstRun(recipients: shownRecipients, voiceLocal: voiceStaysLocal, memoryOn: companion.memoryEnabled)
    }

    /// The app Private mode shares, nil when none is picked.
    var sharedApp: String? { privateApp.isEmpty ? nil : privateApp }

    var menuBarActivity: MenuBarActivity {
        MenuBarActivity(label: status == .connected ? label : .idle, microphoneOpen: listening || live || handsFree)
    }

    /// The streaming indicator line, while connected.
    var sendingText: String {
        Disclosure.indicator(capture: captureMode, targetApp: sharedApp, recipients: recipients(includeLive: live),
                             active: menuBarActivity.isActive, voiceLocal: voiceStaysLocal)
    }

    /// Apps Private mode can share: running apps with a Dock icon, not SkyDive.
    static func shareableApps() -> [String] {
        let own = ProcessInfo.processInfo.processIdentifier
        let names = NSWorkspace.shared.runningApplications
            .filter { $0.activationPolicy == .regular && $0.processIdentifier != own }
            .compactMap(\.localizedName)
        return Array(Set(names)).sorted { $0.localizedCaseInsensitiveCompare($1) == .orderedAscending }
    }

    /// A capture change takes effect on a fresh session.
    func captureChanged(_ changed: Bool) {
        guard changed, !holdingCaptureChanges else { return }
        sessionSettingsChanged()
    }

    /// The settings a session reads when it starts, as it reads them. Pointer
    /// is the tolerance takeover detection uses in the session's mode: a
    /// Background session always uses Standard, so a Pointer change never
    /// counts for it (a mode change starts a new session, which reads it).
    var sessionSettingsNow: SessionSettings {
        let mode = session?.config.mode ?? effectiveMode
        return SessionSettings(confirmRisky: confirmRisky, captureMode: captureMode,
                               privateApp: captureMode == .app ? privateApp : "",
                               allDisplays: shareAllDisplays && captureMode == .screen,
                               seeSkyDive: letModelSeeSkyDive, drawingsVisible: drawingsVisible,
                               pointerTolerance: pointerTolerance.effective(for: mode),
                               receiptPictures: receiptPictures, accessibility: !accessibilityOff)
    }

    /// A setting the session reads when it starts (Share, "Ask before…",
    /// Pointer, receipt pictures) changed; a fresh session picks it up (for
    /// receipt pictures, a restart of our brain, whose flags changed: see
    /// BrainProcess.ensure). Compared with what the
    /// running session started with: back to those, nothing is left to apply.
    /// Reconnecting ends the running task and drops queued requests, so during a task:
    /// - settings that share less or ask more than the session's apply now:
    ///   the task stops, and the popover and Settings say so;
    /// - any other change waits for the task (`applyWaitingSettings`).
    func sessionSettingsChanged() {
        guard session != nil else { return }
        let now = sessionSettingsNow
        if let start = sessionStartedWith, now == start {
            settingsWaitForTask = false  // undone: the session already runs with these
            return
        }
        guard taskInFlight else { return connect() }
        guard let start = sessionStartedWith, now.tighter(than: start) else {
            settingsWaitForTask = true
            return
        }
        // Saved now: the closed session never sends their end.
        TaskBook.stop(session: brainSession, reason: Self.stoppedForChange, in: &tasks)
        history.now(tasks, session: brainSession)
        connect()
        stoppedForSettings = true
    }

    static let stoppedForChange = "Stopped to apply your change."

    /// Set while a changed setting waits for the running task (Settings says so).
    @Published var settingsWaitForTask = false
    /// A safer setting ended the running task (popover and Settings say so
    /// until dismissed or the next task starts).
    @Published var stoppedForSettings = false

    /// A task runs or waits in this session: a reconnect would end it. A
    /// paused request does not count: it never starts on its own, and the
    /// brain gives it back, paused, to the next session (P-30).
    var taskInFlight: Bool { current != nil || waiting.contains { !$0.paused } }

    /// Applies a waiting setting once nothing runs or waits.
    func applyWaitingSettings() {
        waitingApply?.cancel()
        waitingApply = nil
        guard settingsWaitForTask, !taskInFlight else { return }
        connect()
    }

    /// How long a waiting setting waits, after the last task ended, for that
    /// task's receipt (the brain sends it just after the ending task.updated)
    /// before it reconnects anyway: not every run has a receipt.
    var receiptGrace: TimeInterval = 1.5
    private var waitingApply: DispatchWorkItem?

    /// After a task update: once nothing runs or waits, a waiting setting
    /// applies when the ended task's receipt arrives (`taskReceipt`) or after
    /// `receiptGrace`. Reconnecting at once closed the session, and the
    /// receipt sent on it was lost.
    func applyWaitingSettingsSoon() {
        guard settingsWaitForTask, !taskInFlight, waitingApply == nil else { return }
        let item = DispatchWorkItem { [weak self] in self?.applyWaitingSettings() }
        waitingApply = item
        DispatchQueue.main.asyncAfter(deadline: .now() + receiptGrace, execute: item)
    }
    private var holdingCaptureChanges = false

    /// Settings > Privacy > Share: `captureMode` and `shareAllDisplays` as one
    /// choice. A change reconnects once (a fresh session picks it up).
    var shareScope: ShareScope {
        get { captureMode == .app ? .oneApp : shareAllDisplays ? .allDisplays : .thisDisplay }
        set {
            let before = shareScope
            holdingCaptureChanges = true
            switch newValue {
            case .oneApp: captureMode = .app  // all displays only applies to the whole screen
            case .thisDisplay, .allDisplays:
                shareAllDisplays = newValue == .allDisplays
                captureMode = .screen
            }
            holdingCaptureChanges = false
            captureChanged(shareScope != before)
        }
    }

    /// "Time to decide" choices: 3, 5 and 10 s, plus a stored value that is
    /// none of them, so nothing changes without the user choosing it.
    static func countdownChoices(current: Int) -> [Int] {
        let standard = [3, 5, 10]
        return standard.contains(current) ? standard : (standard + [current]).sorted()
    }

    /// Settings > Agent > Advanced "Brain address" was edited: reconnect when
    /// SkyDive is (or was trying to be) connected; otherwise the next connect uses it.
    func brainAddressChanged() {
        guard session != nil || status != .off else { return }
        connect()
    }

    func acceptDisclosure() {
        let wanted = needsDisclosure  // something tried to connect before
        let liveWanted = wantsLive
        consent.accept(shownRecipients)
        needsDisclosure = false
        wantsLive = false
        if liveWanted {
            setLive(true)  // connects too when needed
        } else if wanted || !pendingText.isEmpty || demo == .running {
            connect()
        }
    }

    /// Shown under the disclosure when it comes back: the companies added
    /// since the user last agreed (nil on the first run).
    var disclosureNewLine: String? {
        consent.accepted == nil ? nil : Disclosure.newRecipientsLine(consent.unaccepted(shownRecipients))
    }

    var menuBarTitle: String {
        Disclosure.menuBarTitle(capture: captureMode, targetApp: sharedApp, recipients: recipients(includeLive: live),
                                active: menuBarActivity.isActive)
    }

    /// What the session gets: Demo forces dry run whatever the mode switch says.
    var effectiveMode: InputMode {
        BrainLaunch.effectiveMode(requested: forcedMode ?? mode, provider: provider, driveConsent: driveConsent)
    }

    /// Keychain accounts handed to the brain we start, as environment variables
    /// of that process only: the selected provider's, the Live model's, and
    /// OpenAI's (speech-to-text, safety checker). Read only for our own brain.
    var keyAccountsForBrain: [String] {
        let fallbackKeys = fallbackProviders.compactMap { BrainLaunch.provider(named: $0).keyAccount }
        let accounts = BrainLaunch.brainKeyAccounts(provider: provider, liveProvider: LiveProviders.forApp(liveProvider))
        return accounts + fallbackKeys.filter { !accounts.contains($0) }  // the fallbacks need their keys too
    }

    /// What to say when the app uses a brain it did not start.
    var externalBrainNote: String {
        let account = BrainLaunch.provider(named: provider).keyAccount
        return BrainLaunch.externalBrainNote(brainURL: brainURL, provider: provider,
                                             keySaved: account.map { KeychainStore.has(account: $0) } ?? false)
    }

    /// Plain-words check before a real run: does the picked provider have a key?
    var missingKey: String? {
        let p = BrainLaunch.provider(named: provider)
        guard let account = p.keyAccount, !KeychainStore.has(account: account) else { return nil }
        return "\(p.name) needs an API key."
    }

    /// This session's running task; a record left "active" by an earlier
    /// session never counts (it would block updates forever).
    var current: TaskRecord? { TaskBook.activeIndex(session: brainSession, in: tasks).map { tasks[$0] } }
    var recent: [TaskRecord] { Array(tasks.filter { $0.state != "active" && $0.state != "queued" }.prefix(3)) }
    /// This session's requests waiting behind the running task (T11.1), oldest first.
    var waiting: [TaskRecord] {
        let prefix = TaskBook.run(session: brainSession, task: "")
        return tasks.filter { $0.state == "queued" && ($0.run?.hasPrefix(prefix) ?? false) }.reversed()
    }

    /// Running watches (T11.4): "tell me when ...". Ended ones drop off.
    @Published var watches: [WatchUpdated] = []

    static func applying(_ w: WatchUpdated, to list: [WatchUpdated]) -> [WatchUpdated] {
        var out = list.filter { $0.watch_id != w.watch_id }
        if w.state == "watching" { out.append(w) }
        return out
    }

    /// Start a paused waiting request now (P-30); the brain starts it once
    /// the running task ends, if one runs.
    func startWaiting(_ t: TaskRecord) {
        guard let id = t.run?.split(separator: "/").last.map(String.init) else { return }
        session?.taskAction(EventType.taskActivate, id: id)
    }

    /// Drop a waiting request before it starts.
    func dropWaiting(_ t: TaskRecord) {
        guard let id = t.run?.split(separator: "/").last.map(String.init) else { return }
        session?.taskAction(EventType.taskDismiss, id: id)
    }

    // MARK: - Session

    private var connectionAttempt = UUID()

    /// Start the local brain if needed (and allowed), then open the session.
    func connect() {
        let attempt = UUID()
        connectionAttempt = attempt
        // The first-run dry run's request went to the session closed here, so
        // the next one never sees it end: it ends now, with its forced dry run
        // (finishing setup mid-run left every later request a dry run).
        if demo == .running, session != nil, pendingText.isEmpty {
            failPending("The dry run ended when SkyDive reconnected.")
        }
        settingsWaitForTask = false  // the new session reads every setting
        waitingApply?.cancel()
        waitingApply = nil
        session?.close()
        session = nil
        label = .idle  // the closed session's label no longer applies
        watches = []  // watches live in the brain session that just closed
        brainReportsVoiceLocal = nil  // the next brain says for itself
        // Nothing is captured or sent before the user accepted the disclosure.
        guard disclosureAccepted else {
            status = .off
            needsDisclosure = true
            showDisclosure()
            return
        }
        guard let url = BrainLaunch.sessionURL(brainURL) else {
            let why = "The brain address is not a ws:// or wss:// address (Settings > Agent > Advanced)."
            status = .unreachable(why)
            brainNote = why
            failPending(why)
            endLiveWithoutSession()
            return
        }
        status = .connecting
        guard autoStartBrain, BrainLaunch.localEndpoint(url.absoluteString) != nil else {
            brainNote = brain.running ? nil : externalBrainNote  // keys are never pushed to a brain we did not start
            openSession(at: url)
            return
        }
        brainNote = brain.running ? nil : "Starting the brain"
        ensureBrain(url.absoluteString) { [weak self] outcome in
            // A newer connect() owns the session now; this completion is stale.
            guard let self, self.connectionAttempt == attempt else { return }
            if case .failed = outcome { self.brainHealth(false) } else if outcome == .started { self.brainHealth(true) }
            switch outcome {
            case .started:
                self.brainNote = nil
                self.openSession(at: url)
            case .alreadyRunning:
                self.brainNote = self.brain.running ? nil : self.externalBrainNote
                self.openSession(at: url)
            case .failed(let why):
                self.brainNote = why
                self.status = .unreachable(why)
                self.failPending(why)
                self.endLiveWithoutSession()
            }
        }
    }

    /// Starts the brain we own (or finds one running), then calls `done` on
    /// the main queue; replaced in tests so no real brain starts.
    lazy var ensureBrain: (String, @escaping (BrainProcess.Outcome) -> Void) -> Void = { [unowned self] url, done in
        let accounts = self.keyAccountsForBrain
        let read = self.brainKeys
        // Never-touch apps go down the brain's stdin, never in its arguments (P-31).
        self.brain.ensure(brainURL: url, providerSpec: self.providerSpec, arguments: self.brainArguments,
                          settingsLine: self.brainTuning.settingsLine, keys: { read(accounts) }, done: done)
    }

    /// No session can open (the brain did not start, for example after a
    /// mode change reconnected Live): Live turns off and closes the mic
    /// instead of showing Listening with audio going nowhere.
    private func endLiveWithoutSession() {
        guard live else { return }
        endLive(notify: false)
        overlay.model.showError("Live is off: not connected")
    }

    /// A key or the model changed: restart the brain we started so it picks them up.
    func brainSettingsChanged() {
        switch BrainLaunch.settingsChange(brainRunning: brain.running, sessionOpen: session != nil) {
        case .nothing:
            return
        case .reconnect:
            connect()  // re-apply the effective mode (Demo = dry run)
        case .restart:
            DispatchQueue.global().async { [self] in
                brain.stop()
                DispatchQueue.main.async { self.connect() }
            }
        }
    }

    /// Applies a provider or model change; replaced in tests to count calls.
    lazy var applyBrainSettings: () -> Void = { [unowned self] in self.brainSettingsChanged() }

    /// Onboarding's model cards. On Run onboarding again while connected, the
    /// running brain and session switch to the new model at once, so frames
    /// never keep going to the old company while the menu bar names the new
    /// one; on a first run nothing is connected yet and nothing else happens.
    /// ChatGPT plan restarts through `setUseChatGPTPlan`.
    func chooseModel(_ name: String) {
        if name == ChatGPTPlan.providerName { setUseChatGPTPlan(true); return }
        guard provider != name else { return }
        if name == "Demo" {
            useDemoModel()
        } else {
            provider = name
            model = BrainLaunch.provider(named: name).defaultModel
        }
        applyBrainSettings()
    }

    func failPending(_ why: String) {
        pendingText.removeAll()
        pendingSpeech.removeAll()
        if demo == .running {
            demo = .failed(why)
            forcedMode = nil  // the next session uses the mode the user picked
        }
    }

    func openSession(at url: URL) {
        session?.close()
        var cfg = SessionConfig()
        cfg.brainURL = url
        switch BrainLaunch.sessionToken(url: url.absoluteString, started: brain.running ? brain.token : nil, published: { SessionAuth.readToken(port: $0) }) {
        case .token(let t):
            cfg.sessionToken = t
        case .remote:
            cfg.sessionToken = nil
        case .unverifiable(let why):
            session = nil
            brainNote = why
            status = .unreachable(why)
            failPending(why)
            endLiveWithoutSession()
            return
        }
        cfg.mode = effectiveMode
        cfg.driveConsent = driveConsent
        cfg.captureMode = captureMode
        cfg.targetApp = captureMode == .app ? sharedApp : nil  // Private mode: input and capture stay in that app
        cfg.confirmations = confirmRisky
        cfg.confirmCountdown = Double(countdown)
        cfg.captureEnabled = disclosureAccepted
        cfg.pointerTolerance = pointerTolerance
        cfg.capture.includeOwnWindows = letModelSeeSkyDive
        cfg.capture.allDisplays = shareAllDisplays && captureMode == .screen
        overlay.setVisibleToCapture(letModelSeeSkyDive)
        cfg.drawingsVisible = drawingsVisible
        overlay.drawing.setVisibleToModel(drawingsVisible)
        cfg.neverTouch = brainTuning.neverTouch  // enforced here even when the brain never got it
        cfg.speakLive = liveVoice
        cfg.speech = speechSettings
        // Read only when the cloud voice is picked; it stays in this process.
        cfg.speechKey = { KeychainStore.read(account: "OPENAI_API_KEY") }
        cfg.restoresQueue = true
        if quietSessions {
            cfg.captureEnabled = false
            cfg.blankFrames = true
            cfg.inputTap = false
            cfg.flyToTargets = false
            cfg.speakLive = false
            cfg.speech = nil  // silent: no spoken `say`, no Keychain read for a cloud voice
            cfg.speechKey = { nil }
            cfg.restoresQueue = false  // the self-test's dry run never picks up the user's waiting requests
        }
        let s = ClientSession(config: cfg, overlay: overlay)
        s.events.connected = { [weak self, weak s] created in
            guard let self, let s, self.session === s else { return }
            self.status = .connected
            self.brainSession = created.session
            self.watches = []  // a new brain session starts with none
            if TaskBook.stopStale(session: created.session, in: &self.tasks) {
                self.history.now(self.tasks, session: created.session)
            }
            self.brainReportsVoiceLocal = created.voice_local
            self.rememberedTaskIDs.removeAll()
            self.lastActiveTaskID = nil  // task ids restart with each brain session
            self.sendMemory()  // before any queued request, so its plan gets it
            self.routines.connected(accepts: created.routines == true)  // before a queued "run <name>"
            let queued = self.pendingText
            self.pendingText.removeAll()
            queued.forEach { self.session?.sendText($0.text, replay: $0.replay) }
            self.sendPendingSpeech(to: s)
            // Hands-free turned on while connecting, or kept on across a reconnect.
            if self.handsFree {
                s.setHandsFree(true, wakeWord: self.handsFreeWakeWord, cloudOK: self.handsFreeCloudOK)
            }
            // A reconnect keeps Live on, unless the voice now stays on this Mac.
            if self.live && !self.voiceKeptLocal && !self.voiceStaysLocal {
                s.startLive(provider: LiveProviders.forApp(self.liveProvider))
            } else if self.live {
                self.endLive(notify: false)
            }
        }
        s.events.disconnected = { [weak self, weak s] why in
            // A session we closed on purpose (reconnect, demo) reports late; ignore it.
            guard let self, let s, self.session === s else { return }
            self.status = .unreachable(why)
            self.routines.disconnected()
            self.label = .idle  // no task runs without a session
            if TaskBook.stopOnDisconnect(session: self.brainSession, why: why, in: &self.tasks) {
                self.history.now(self.tasks, session: self.brainSession)
            }
            self.failPending(why)
            if self.live { self.endLive(notify: false) }
        }
        s.events.handsFree = { [weak self, weak s] h in
            guard let self, let s, self.session === s else { return }
            if !h.on { self.endHandsFree(notify: false, reason: h.reason.map { "Off: \($0)" }) }
        }
        s.events.escape = { [weak self] in self?.endHandsFree(notify: true, reason: "Off: Esc") }
        s.events.voiceHeard = { [weak self] v in
            guard let self, self.handsFree else { return }
            self.handsFreeNote = v.started ? "Heard a request" : "Ignored speech (\(v.reason ?? "not for SkyDive"))"
        }
        s.events.liveState = { [weak self, weak s] l in
            guard let self, let s, self.session === s else { return }
            self.liveDetail = l.error ?? l.provider.map { "\($0.split(separator: ":").last ?? "") · \(Int((l.fps ?? 1).rounded())) fps" }
            if !l.on && self.live { self.endLive(notify: false) }
        }
        s.events.say = { [weak self] text in
            self?.demoSaid = text
            self?.showAnswer(text)
        }
        s.events.label = { [weak self] l in self?.label = BuddyState(label: l.label) }
        s.events.task = { [weak self] t in self?.taskUpdated(t) }
        s.events.watch = { [weak self] w in
            guard let self else { return }
            self.watches = AppState.applying(w, to: self.watches)
        }
        s.events.receipt = { [weak self] r in self?.taskReceipt(r) }
        s.events.commandDone = { [weak self] c, out in
            if c.line.hasPrefix("type ") { self?.insertFinished(ok: out.ok, dryRun: c.mode == InputMode.dryRun.rawValue) }
            self?.commandDone(c, out)
        }
        s.events.error = { [weak self] e in
            if e.code == "insert" || e.code == "bad_event" { self?.insertFinished(ok: false, dryRun: false) }
            if let text = AppState.problemText(e) { self?.lastProblem = text }
        }
        s.events.clock = { [weak self] c in self?.clock(c) }
        s.events.log = { NSLog("SkyDive: %@", $0) }
        s.events.takeoverOff = { [weak self, weak s] note in
            guard let self, let s, self.session === s else { return }
            self.takeoverNote = note
        }
        s.events.accessibilityChanged = { [weak self, weak s] on in
            guard let self, let s, self.session === s else { return }
            self.accessibilityChanged(on)
        }
        takeoverNote = nil
        status = .connecting
        session = s
        startSession(s)
    }

    /// Push-to-talk audio held while the session connected, in order, each
    /// press with its end; a press still held streams on from here.
    func sendPendingSpeech(to s: ClientSession) {
        let held = pendingSpeech
        pendingSpeech.removeAll()
        for speech in held {
            for chunk in speech.chunks {
                audioSeq &+= 1
                s.sendAudio(chunk, seq: audioSeq)
            }
            if let r = speech.release { s.endAudio(dictation: r.dictation, pointer: r.pointer) }
        }
    }

    /// `replay`: History's "Replay in Dry-run". The title may have been written
    /// by the model or the Live model, so the brain starts it as a model task
    /// (origin "model") and it never becomes a remembered task or preference.
    func ask(_ text: String, replay: Bool = false) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        stoppedForSettings = false  // a new task: the note was about the last one
        if endFirstRunDryRun() {
            pendingText.append(PendingText(text: t, replay: replay))  // sent once the new session is up
            draft = ""
            return
        }
        if let session, status == .connected, disclosureAccepted {
            session.sendText(t, replay: replay)  // also resumes input after a stop
        } else {
            // Sent once the session is up (the brain may take a few seconds to start).
            pendingText.append(PendingText(text: t, replay: replay))
            if status != .connecting { connect() }
        }
        draft = ""
    }

    // MARK: - First-run dry run

    /// The user's own request (typed, push to talk, hands-free or Live) is
    /// never part of the first-run dry run: it ends the dry run and reconnects
    /// in the mode the user picked, and the request goes to that session.
    /// True when it did.
    @discardableResult
    func endFirstRunDryRun() -> Bool {
        guard demo == .running else { return false }
        failPending("The dry run ended for your request.")
        connect()
        return true
    }

    var demoSaid = ""
    var demoTaskID: String?

    /// Onboarding's "Use the Demo model": the scripted model, no key, no network.
    func useDemoModel() {
        provider = "Demo"
        model = BrainLaunch.provider(named: "Demo").defaultModel
    }

    /// A safe first run: a dry-run session (nothing is posted to any app) with
    /// the picked model, or the scripted Demo model when no key is set.
    func runDemo() {
        if let missing = missingKey {
            demo = .failed(missing + " Or go back and pick the Demo model.")
            return
        }
        demo = .running
        demoInstant = false
        demoSaid = ""
        demoTaskID = nil
        forcedMode = .dryRun
        pendingText = ["Find the most obvious button on screen and say what it does. Dry run: do not change anything."]
        connect()
    }

    /// The first value moment, before any key: an instant command in a dry
    /// run. The brain matches "scroll down" before any model call, so it
    /// works with no model key and makes no network call.
    var demoInstant = false
    static let instantDemoText = "scroll down"

    func runInstantDemo() {
        demo = .running
        demoInstant = true
        demoSaid = ""
        demoTaskID = nil
        forcedMode = .dryRun
        pendingText = [PendingText(text: Self.instantDemoText)]
        connect()
    }

    /// Called from task updates; finishes the demo and returns to the chosen mode.
    func demoProgress(_ t: TaskUpdated) {
        guard demo == .running else { return }
        if demoTaskID == nil { demoTaskID = t.task_id }
        guard t.task_id == demoTaskID, t.state == "done" || t.state == "stopped" else { return }
        let key = TaskBook.run(session: brainSession, task: t.task_id)
        let planned = tasks.first { $0.run == key }?.steps.count ?? 0
        demo = t.state == "done" ? .done(planned: planned, said: demoSaid)
            : .failed(t.notes?.last ?? "The dry run stopped before it finished.")
        forcedMode = nil
        connect()
    }

    func stop() {
        pendingText.removeAll()  // a request still waiting for the brain is dropped too
        pendingSpeech.removeAll()
        session?.userStop()
        endHandsFree(notify: true, reason: "Off: stopped")  // Esc twice and Stop end hands-free too
    }

    // MARK: - Live

    /// Live on: the mic streams continuously to the live model, which watches
    /// the screen and acts through the same safety gate and modes.
    func setLive(_ on: Bool) {
        if on == live { return }
        if !on { wantsLive = false; endLive(notify: true); return }
        // Live streams the mic to its model: refused while the voice stays on
        // this Mac (the brain refuses it too), before asking for any consent.
        if voiceKeptLocal || voiceStaysLocal {
            wantsLive = false
            overlay.model.showError("Live needs cloud voice")
            return
        }
        // The Live model's company must be in what the user accepted; if it
        // is new, ask first (accepting turns Live on). No audio or frame before.
        guard consent.covers(recipients(includeLive: true)) else {
            wantsLive = true
            needsDisclosure = true
            showDisclosure()
            return
        }
        if listening { stopListening() }
        mic.onLevel = { [weak self] lv in self?.overlay.model.setMicLevel(lv) }  // on main
        mic.onChunk = { [weak self] c in
            guard let self, self.live else { return }
            self.audioSeq &+= 1
            self.session?.sendAudio(c, seq: self.audioSeq)
        }
        mic.deviceID = chosenMicrophone
        do { try mic.start() } catch {
            overlay.model.showError("Microphone unavailable")
            return
        }
        live = true
        liveDetail = "Starting"
        endFirstRunDryRun()  // the connected callback starts Live on the new session
        if let session, status == .connected { session.startLive(provider: LiveProviders.forApp(liveProvider)) } else if status != .connecting { connect() }
        overlay.model.set(state: .listening)
    }

    func endLive(notify: Bool) {
        guard live else { return }
        live = false
        liveDetail = nil
        mic.stop()
        if notify { session?.stopLive() }
        overlay.model.setMicLevel(0)
        overlay.model.set(state: .idle)
    }

    // MARK: - Last problem (T10.4)

    /// The last problem the brain reported, in full: the overlay shows 40
    /// characters. Cleared when a task finishes well or the user dismisses it.
    @Published var lastProblem: String?
    /// Shown for the whole session when Background runs without the takeover tap (S-07).
    @Published var takeoverNote: String?

    // MARK: - Permissions the agent needs

    /// SkyDive lacks Accessibility: it can read no button, field or focus in
    /// other apps (a rebuilt, self-signed app loses it). The popover says so
    /// until it is granted. False until first checked (`watchPermissions`).
    @Published var accessibilityOff = false
    /// SkyDive lacks Screen Recording: no frame of the screen can be taken.
    @Published var screenRecordingOff = false
    /// Reads the permissions without prompting; replaced in tests.
    var permissionsNow: () -> AppPermissions = {
        AppPermissions(accessibility: AXPermission.trusted, screenRecording: ScreenCapturer.hasPermission)
    }
    private var permissionTimer: Timer?
    private var permissionObserver: NSObjectProtocol?

    /// Checks the permissions now, every few seconds and whenever SkyDive
    /// comes forward, so the popover's notices come and go with them.
    func watchPermissions() {
        refreshPermissions()
        permissionTimer?.invalidate()
        permissionTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.refreshPermissions() }
        }
        if permissionObserver == nil {
            permissionObserver = NotificationCenter.default.addObserver(forName: NSApplication.didBecomeActiveNotification,
                                                                        object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.refreshPermissions() }
            }
        }
    }

    func refreshPermissions() {
        let p = permissionsNow()
        if accessibilityOff == p.accessibility { accessibilityOff = !p.accessibility }
        if screenRecordingOff == p.screenRecording { screenRecordingOff = !p.screenRecording }
    }

    /// The session reported Accessibility coming or going after it said
    /// otherwise in session.create: a new session tells the brain (after the
    /// running task, like any other session setting).
    func accessibilityChanged(_ on: Bool) {
        accessibilityOff = !on
        sessionSettingsChanged()
    }

    /// Ordinary at the talk keys, not problems worth keeping on screen.
    static let passingCodes: Set<String> = ["audio_busy", "audio_empty", "confirm_voice", "confirm_click"]

    /// The words kept for an error event, or nil for a passing one.
    static func problemText(_ e: ErrorEvent) -> String? {
        guard !passingCodes.contains(e.code) else { return nil }
        let text = e.message.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? nil : text
    }

    // MARK: - Hands-free (T9.8)

    /// Listening without a key. Never saved: off whenever the app starts.
    @Published var handsFree = false
    /// What hands-free is doing, or why it turned off, for the popover.
    @Published var handsFreeNote: String?
    /// Only utterances that start with "SkyDive" count (stricter; on by default).
    @Published var handsFreeWakeWord: Bool = true {
        didSet {
            defaults.set(handsFreeWakeWord, forKey: "handsFreeWakeWord")
            // While hands-free is on, the brain applies it at once.
            guard handsFree, handsFreeWakeWord != oldValue, let session, status == .connected else { return }
            session.setHandsFree(true, wakeWord: handsFreeWakeWord, cloudOK: handsFreeCloudOK)
            handsFreeNote = handsFreeWakeWord ? "Listening for “SkyDive, …”" : "Listening"
        }
    }
    /// The user accepted that room audio goes to the cloud speech service (this time on).
    var handsFreeCloudOK = false
    var bargeIn = BargeIn()
    var handsFreeObservers: [(NotificationCenter, NSObjectProtocol)] = []

    /// Turn hands-free on (after the disclosure, and a warning when speech
    /// goes to a cloud service) or off. The microphone streams while it is on;
    /// the menu-bar icon shows it the whole time.
    func setHandsFree(_ on: Bool) {
        if on == handsFree { return }
        if !on { endHandsFree(notify: true, reason: nil); return }
        guard disclosureAccepted else { needsDisclosure = true; showDisclosure(); return }
        if live { overlay.model.showError("Turn Live off first"); return }
        let local = voiceKeptLocal || voiceStaysLocal
        if !local && !confirmCloudHandsFree() { return }
        handsFreeCloudOK = !local
        if listening { stopListening() }
        bargeIn = BargeIn()
        mic.onLevel = { [weak self] lv in  // on main
            guard let self else { return }
            self.overlay.model.setMicLevel(lv)
            // Talking over a reply stops it (echo guard in BargeIn).
            if self.bargeIn.feed(level: lv, speaking: self.session?.speaking ?? false,
                                 now: Date().timeIntervalSinceReferenceDate) {
                self.session?.stopSpeaking()
            }
        }
        mic.onChunk = { [weak self] c in
            guard let self, self.handsFree else { return }
            self.audioSeq &+= 1
            self.session?.sendAudio(c, seq: self.audioSeq)
        }
        mic.deviceID = chosenMicrophone
        do { try mic.start() } catch {
            overlay.model.showError("Microphone unavailable")
            return
        }
        handsFree = true
        handsFreeNote = handsFreeWakeWord ? "Listening for “SkyDive, …”" : "Listening"
        endFirstRunDryRun()  // the connected callback turns hands-free on at the new session
        if let session, status == .connected {
            session.setHandsFree(true, wakeWord: handsFreeWakeWord, cloudOK: handsFreeCloudOK)
        } else if status != .connecting {
            connect()  // the connected callback turns it on at the brain
        }
        overlay.model.set(state: .listening)
        observeHandsFreeEnds()
    }

    func endHandsFree(notify: Bool, reason: String?) {
        guard handsFree else { return }
        handsFree = false
        handsFreeCloudOK = false
        mic.stop()
        if notify { session?.setHandsFree(false) }
        overlay.model.setMicLevel(0)
        overlay.model.set(state: .idle)
        handsFreeNote = reason
        for (center, token) in handsFreeObservers { center.removeObserver(token) }
        handsFreeObservers = []
    }

    /// Reports the screen lock to the brain, which refuses scheduled runs while it is locked (T11.3).
    var lockObservers: [(NotificationCenter, NSObjectProtocol)] = []
    func observeScreenLock() {
        let dist = DistributedNotificationCenter.default()
        let ws = NSWorkspace.shared.notificationCenter
        let pairs: [(NotificationCenter, Notification.Name, Bool)] = [
            (dist, Notification.Name("com.apple.screenIsLocked"), true),
            (dist, Notification.Name("com.apple.screenIsUnlocked"), false),
            (ws, NSWorkspace.sessionDidResignActiveNotification, true),
            (ws, NSWorkspace.sessionDidBecomeActiveNotification, false),
        ]
        for (center, name, locked) in pairs {
            let token = center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.session?.screenLocked = locked }
            }
            lockObservers.append((center, token))
        }
    }

    /// Hands-free turns off when the screen locks or sleeps, or the Mac sleeps.
    func observeHandsFreeEnds() {
        let ws = NSWorkspace.shared.notificationCenter
        let dist = DistributedNotificationCenter.default()
        let names: [(NotificationCenter, Notification.Name)] = [
            (ws, NSWorkspace.screensDidSleepNotification),
            (ws, NSWorkspace.willSleepNotification),
            (ws, NSWorkspace.sessionDidResignActiveNotification),
            (dist, Notification.Name("com.apple.screenIsLocked")),
        ]
        for (center, name) in names {
            let token = center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.endHandsFree(notify: true, reason: "Off: the screen locked or slept") }
            }
            handsFreeObservers.append((center, token))
        }
    }

    /// Room audio goes to a cloud speech service while hands-free is on: say so first.
    func confirmCloudHandsFree() -> Bool {
        let alert = NSAlert()
        alert.messageText = "Turn on hands-free?"
        alert.informativeText = "While hands-free is on, everything your microphone hears is sent to your speech-to-text "
            + "service (Settings > Voice), including conversation not meant for SkyDive. SkyDive keeps none of it and "
            + "acts only on requests meant for it, but that service has its own retention. Pick an on-device speech "
            + "model in Settings > Voice to keep audio on this Mac."
        alert.addButton(withTitle: "Turn On")
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn
    }

    /// The press in progress is dictation (T9.6): its words are typed, never planned.
    var dictating = false

    /// Hold the dictation shortcut: like push to talk, but the words are typed.
    func startDictating() {
        guard !listening, !live else { return }
        startListening()
        dictating = listening
    }

    /// Push to talk: hold ⌃Space. In Live mode the mic is already open.
    func startListening() {
        session?.stopSpeaking()  // the talk shortcut silences SkyDive at once
        guard !listening, !live else { return }
        guard disclosureAccepted else { needsDisclosure = true; showDisclosure(); return }
        if !endFirstRunDryRun() && (session == nil || status != .connected) { connect() }
        session?.resumeInput()
        // Until the session is up its socket drops audio, so the press waits
        // here and goes out once it is (sendPendingSpeech).
        let waits = status == .connecting
        if waits { pendingSpeech.append(PendingSpeech()) }
        mic.onLevel = { [weak self] lv in self?.overlay.model.setMicLevel(lv) }  // on main
        mic.onChunk = { [weak self] c in
            guard let self else { return }
            if waits, !self.pendingSpeech.isEmpty, self.pendingSpeech[self.pendingSpeech.count - 1].release == nil {
                self.pendingSpeech[self.pendingSpeech.count - 1].add(c)
                return
            }
            self.audioSeq &+= 1
            self.session?.sendAudio(c, seq: self.audioSeq)
        }
        mic.deviceID = chosenMicrophone
        do {
            try mic.start()
            listening = true
            overlay.model.talking(true)
        } catch {
            if waits { pendingSpeech.removeLast() }
            overlay.model.showError("Microphone unavailable")
        }
    }

    func stopListening() {
        guard listening, !live else { return }
        mic.stop()  // hands over the last chunks first
        listening = false
        if let last = pendingSpeech.indices.last, pendingSpeech[last].release == nil {
            // Ends with its audio once the session is up, pointing where the user pointed now.
            pendingSpeech[last].release = PendingSpeech.Release(dictation: dictating, pointer: pointerNow())
        } else {
            session?.endAudio(dictation: dictating)
        }
        dictating = false
        overlay.model.talking(false)
    }

    // MARK: - Companion: microphone, answer, memory

    /// The saved microphone when it is connected; nil = system default.
    var chosenMicrophone: UInt32? {
        guard companion.microphoneUID != nil else { return nil }
        return MicrophoneChoice.resolve(uid: companion.microphoneUID, in: microphones.inputDevices())?.id
    }

    func showAnswer(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, forcedMode == nil else { return }  // the first-run dry run shows its own result
        answer = t
        answerNote = nil
    }

    func copyAnswer() {
        guard let answer else { return }
        answerNote = AnswerActions.copy(answer, to: pasteboard) ? "Copied" : "Could not copy"
    }

    /// Type the answer into the focused field of the app the user was in.
    /// The brain runs it as a `type` command through the safety gate, in the
    /// current mode (Dry run only shows it). The popover closes first so
    /// focus goes back to that app.
    func insertAnswer(after delay: TimeInterval = 0.35) {
        guard let answer else { return }
        guard let session, status == .connected else {
            answerNote = "Not connected"  // short, as "Copied" and "Inserted"
            return
        }
        NSApp.deactivate()
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self, self.session === session else { return }
            self.insertPending = session.insertAnswer(answer)
            self.answerNote = self.insertPending ? "Inserting" : "Nothing to insert"
        }
    }

    /// An Insert waits for its `type` command or for the brain's error.
    var insertPending = false

    func insertFinished(ok: Bool, dryRun: Bool) {
        guard insertPending else { return }
        insertPending = false
        answerNote = !ok ? "Insert did not run" : dryRun ? "Dry run: planned, nothing typed" : "Inserted"
    }

    /// Task ids of this session already in memory (ids restart per brain session).
    var rememberedTaskIDs = Set<String>()
    /// The task that last started, so its start clears the previous answer once.
    var lastActiveTaskID: String?

    func remember(task: String) {
        memory.record(task: task)
        sendMemory()
    }

    /// The planner context for the brain: the memory when on, else "".
    var memoryContext: String { companion.memoryEnabled ? memory.context() : "" }

    func sendMemory() {
        guard status == .connected else { return }
        session?.setMemory(memoryContext)
    }

    func clearMemory() {
        try? memory.clear()
        sendMemory()
        objectWillChange.send()
    }

    // MARK: - Task bookkeeping

    func taskUpdated(_ t: TaskUpdated) {
        TaskBook.update(t, session: brainSession, mode: effectiveMode.rawValue, in: &tasks)
        // A new task starting clears the last answer: it was about the request
        // before, and left open it covers the screen the new task works on
        // (seen while filming: a teaching answer stayed over the photo editor
        // through three later requests). Only the first sight of a task id:
        // its own progress updates must not clear an answer it just gave.
        if t.state == "active", t.task_id != lastActiveTaskID {
            lastActiveTaskID = t.task_id
            answer = nil
            answerNote = nil
        }
        routines.offer(t)  // a routine candidate, for the user to save in Settings > Routines
        // Task ids restart with each brain session; this set is cleared on connect.
        if MemoryPolicy.remembers(t, memoryOn: companion.memoryEnabled, firstRun: forcedMode != nil),
           AppState.memorable(title: t.title),
           rememberedTaskIDs.insert(t.task_id).inserted {
            remember(task: t.title)
        }
        // A task's end is written at once; its progress while it runs, soon.
        if t.state == "done" || t.state == "stopped" {
            history.now(tasks, session: brainSession)
        } else {
            history.later(tasks, session: brainSession)
        }
        demoProgress(t)
        // A task that went well clears the last problem (T10.4).
        if t.state == "done", t.ending.map({ $0.status == "done" || $0.status == "asked" }) ?? true { lastProblem = nil }
        if t.state == "active" { stoppedForSettings = false }  // about the task before this one
        applyWaitingSettingsSoon()
    }

    /// task.receipt: attached to its task's record and saved. It follows the
    /// task.updated that ended the task, so a setting waiting for it applies now.
    func taskReceipt(_ r: TaskReceipt) {
        TaskBook.attach(r, session: brainSession, in: &tasks)
        history.now(tasks, session: brainSession)
        applyWaitingSettings()
    }

    /// Memory goes to the model with later plans: a request that carries
    /// typed text (`type "password"`) is never remembered.
    static func memorable(title: String) -> Bool { !TypedText.hidesText(title) }

    func commandDone(_ c: WireCommand, _ out: ExecOutcome) {
        let text = out.ok ? Step.words(for: c.line) : Step.failedWords(for: c.line)
        var s = Step(id: c.cmd_id, line: c.line, text: text, status: out.ok ? .done : .failed, ok: out.ok, via: out.via)
        if let w = confirmStarted.removeValue(forKey: c.cmd_id) { s.waitedMs = Date().timeIntervalSince(w) * 1000 }
        TaskBook.record(s, session: brainSession, in: &tasks)
    }

    func clock(_ c: ClockReport) {
        guard let (i, j) = TaskBook.stepIndex(cmd: c.cmd_id, session: brainSession, in: tasks) else { return }
        tasks[i].steps[j].see = c.obs
        tasks[i].steps[j].send = c.net
        tasks[i].steps[j].think = c.inf
        tasks[i].steps[j].act = c.disp
        tasks[i].steps[j].app = c.app
        tasks[i].steps[j].check = c.fb
        history.later(tasks, session: brainSession)  // a clock comes with every step
    }
}

extension Step {
    /// This step as history.json keeps it: typed text replaced by a placeholder.
    var forDisk: Step {
        guard TypedText.hidesText(line) else { return self }
        var s = self
        s.line = TypedText.masked(line)
        s.text = ok == false ? "Could not type" : "Typed text"
        return s
    }

    /// Plain words for a line that did not run ("open \"x\"" -> "Could not open x"):
    /// a failed step never reads as done.
    static func failedWords(for line: String) -> String {
        guard let c = CommandParser.parse(line)?.command else { return "Did not run: \(line)" }
        switch c {
        case .type, .typeElement: return "Could not type"
        case .click, .pressElement: return "Could not click"
        case .double: return "Could not double-click"
        case .press(let k): return "Could not press \(keysWords(k))"
        case .scroll: return "Could not scroll"
        case .drag: return "Could not drag"
        case .move: return "Could not move"
        case .focusElement: return "Could not focus"
        case .open(let name): return "Could not open \(name)"
        default: return "Did not run: \(words(for: line))"
        }
    }

    /// Keys as macOS menus show them: ["cmd", "s"] -> "⌘S".
    static func keysWords(_ keys: [String]) -> String {
        let combo = keys.joined(separator: "+")
        return Shortcut(combo)?.display ?? combo
    }

    /// Plain words for a command line ("click 712 116" -> "Clicked").
    static func words(for line: String) -> String {
        guard let c = CommandParser.parse(line)?.command else { return line }
        switch c {
        case .type(let t): return "Typed “\(t)”"
        case .click: return "Clicked"
        case .double: return "Double-clicked"
        case .press(let k): return "Pressed \(keysWords(k))"
        case .scroll: return "Scrolled"
        case .drag: return "Dragged"
        case .move: return "Moved"
        case .wait(let ms): return "Waited \(ms) ms"
        case .say(let t): return "Said “\(t)”"
        case .done(let t): return t.isEmpty ? "Done" : t
        case .inspect: return "Looked closer"
        case .pressElement: return "Pressed"
        case .typeElement(_, let t): return "Typed “\(t)”"
        case .focusElement: return "Focused"
        case .open(let name): return "Opened \(name)"
        case .pointAt(_, _, let l), .pointElement(_, let l): return l.isEmpty ? "Pointed" : "Pointed at “\(l)”"
        case .draw(let d): return DrawWords.done(d)
        case .clearInk: return "Cleared the drawings"
        default: return line
        }
    }
}

extension TaskRecord {
    /// This record as history.json keeps it (see Step.forDisk). The title, notes and the
    /// ending's reason are masked too: an older brain's instant notes quoted
    /// the typed line (T10.1).
    var forDisk: TaskRecord {
        var r = self
        r.title = TypedText.masked(title)  // the user's request: it can say `type "password"`
        r.steps = steps.map(\.forDisk)
        r.notes = notes.map(TypedText.masked)
        if var e = ending {
            e.reason = TypedText.masked(e.reason)
            r.ending = e
        }
        r.receipt = receipt?.masked
        return r
    }
}

/// The settings a session reads when it starts (Share, "Ask before…",
/// Pointer as its mode uses it), as `AppState.sessionStartedWith` keeps them.
struct SessionSettings: Equatable {
    var confirmRisky: Bool
    var captureMode: CaptureMode
    var privateApp: String  // "" unless one app is shared
    var allDisplays: Bool  // whole-screen sharing only
    var seeSkyDive: Bool
    var drawingsVisible: Bool
    var pointerTolerance: PointerTolerance
    var receiptPictures: Bool  // reaches our brain as a serve flag (P-25)
    /// Accessibility, which decides the element capabilities the session
    /// declares (ClientSession.axTrusted). Never "tighter": a change waits
    /// for the running task.
    var accessibility: Bool

    private var shareRank: Int { (captureMode == .app ? ShareScope.oneApp : allDisplays ? .allDisplays : .thisDisplay).rank }

    /// These share less or ask more than `start` in at least one way: a
    /// narrower share or another shared app, "Ask before…" on, SkyDive or
    /// the drawings hidden from the model, a stricter Pointer (a smaller
    /// move stops a task: Sensitive < Standard < Assistive device), or
    /// receipt pictures turned off.
    func tighter(than start: SessionSettings) -> Bool {
        shareRank < start.shareRank || (captureMode == .app && start.captureMode == .app && privateApp != start.privateApp)
            || (confirmRisky && !start.confirmRisky) || (!seeSkyDive && start.seeSkyDive)
            || (!drawingsVisible && start.drawingsVisible) || pointerRank < start.pointerRank
            || (!receiptPictures && start.receiptPictures)
    }

    private var pointerRank: Int {
        switch pointerTolerance {
        case .sensitive: return 0
        case .standard: return 1
        case .assistive: return 2
        }
    }
}

/// Coalesces History saves. A running task changes its record several times
/// a step (progress, each command's clocks), and each save masks and encodes
/// all of History (up to 200 records) and rewrites history.json: about 0.13 s
/// per save on the main thread with a full History of 40-step tasks (debug
/// build). Changes while a task runs are written at most once per `delay`;
/// a task's end, a disconnect and quitting are written at once. Masking,
/// encoding and the file write run in order on a serial queue, off the main
/// thread. `later`, `now` and `flush` are called on the main thread.
final class HistorySaver {
    typealias Write = ([TaskRecord], String?) -> Void
    private let write: Write
    private let enabled: () -> Bool
    private let delay: TimeInterval
    private let queue = DispatchQueue(label: "ai.skydive.history-save", qos: .utility)
    private var pending: DispatchWorkItem?
    private var latest: ([TaskRecord], String?)?

    /// `enabled` is read on the caller's thread (HistoryStore.enabled is off
    /// in tests, `--self-test` and `--shot`); `write` runs on the queue.
    init(delay: TimeInterval = 1.0, enabled: @escaping () -> Bool = { HistoryStore.enabled },
         write: @escaping Write = { HistoryStore.save($0, session: $1, to: HistoryStore.url) }) {
        self.delay = delay
        self.enabled = enabled
        self.write = write
    }

    /// Save these records soon: one write per `delay` however often it is
    /// called, with the newest records it was given.
    func later(_ tasks: [TaskRecord], session: String?) {
        guard enabled() else { return }
        latest = (tasks, session)
        guard pending == nil else { return }
        let item = DispatchWorkItem { [weak self] in
            guard let self else { return }
            self.pending = nil
            if let (t, s) = self.latest {
                self.latest = nil
                self.enqueue(t, s)
            }
        }
        pending = item
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: item)
    }

    /// Save these records now (a task ended): replaces a pending save.
    func now(_ tasks: [TaskRecord], session: String?) {
        pending?.cancel()
        pending = nil
        latest = nil
        guard enabled() else { return }
        enqueue(tasks, session)
    }

    /// Before quitting: write a pending save and wait for every write.
    func flush() {
        pending?.cancel()
        pending = nil
        if let (t, s) = latest {
            latest = nil
            enqueue(t, s)
        }
        queue.sync {}
    }

    private func enqueue(_ tasks: [TaskRecord], _ session: String?) {
        let write = self.write
        queue.async { write(tasks, session) }
    }
}

enum HistoryStore {
    /// Off for `--self-test`, whose dry run never reads or joins the user's
    /// history, and in the test suite, which must never read or rewrite the
    /// user's own history.json or routines.json (tests pass their own URL).
    static var enabled = !isTestProcess
    static var url: URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("SkyDive")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        return dir.appendingPathComponent("history.json")
    }

    /// `swift test` runs the suites in swiftpm-testing-helper (or xctest).
    static let isTestProcess: Bool = {
        let name = ProcessInfo.processInfo.processName
        return name == "swiftpm-testing-helper" || name == "xctest" || name.hasSuffix("PackageTests")
            || Bundle.main.bundlePath.hasSuffix(".xctest")
    }()

    static func load() -> [TaskRecord] { enabled ? load(from: url) : [] }

    /// The records `url` holds. A record that cannot be read is dropped on
    /// its own (see TaskRecord.init(from:)). A file that is not a list at all
    /// (damaged, cut off) loads as no records, but is first copied beside
    /// itself as history.json.bad: the next save replaces history.json.
    static func load(from url: URL) -> [TaskRecord] {
        guard let d = try? Data(contentsOf: url) else { return [] }
        let decoded: [TaskRecord]
        if let rows = try? JSONDecoder().decode([LenientValue<TaskRecord>].self, from: d) {
            decoded = rows.compactMap(\.value)
        } else {
            let bad = url.appendingPathExtension("bad")
            if (try? d.write(to: bad, options: .atomic)) != nil {
                try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: bad.path)
            }
            decoded = []
        }
        let (records, changed) = cleaned(decoded)
        // A file written before typed text was masked is cleaned at once (T10.1).
        if changed, let out = try? JSONEncoder().encode(records) { write(out, to: url) }
        return records
    }

    /// `records` with typed text masked, and whether anything changed.
    static func cleaned(_ records: [TaskRecord]) -> ([TaskRecord], Bool) {
        let out = records.map(\.forDisk)
        return (out, out != records)
    }

    static func save(_ t: [TaskRecord], session: String?) {
        guard enabled else { return }
        save(t, session: session, to: url)
    }

    /// The newest records (TaskBook.retainingHistory), masked for disk.
    static func save(_ t: [TaskRecord], session: String?, to url: URL) {
        let kept = TaskBook.retainingHistory(t, session: session).map(\.forDisk)
        if let d = try? JSONEncoder().encode(kept) { write(d, to: url) }
    }

    /// Owner-only, like routines.json: History holds what the user asked for.
    private static func write(_ data: Data, to url: URL) {
        guard (try? data.write(to: url, options: .atomic)) != nil else { return }
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }
}

/// The permissions the popover warns about, as read without prompting.
struct AppPermissions: Equatable {
    var accessibility: Bool
    var screenRecording: Bool
}

/// Permission checks; none of these prompt.
final class PermissionsModel: ObservableObject {
    @Published var screen = CGPreflightScreenCaptureAccess()
    @Published var accessibility = AXIsProcessTrusted()
    // Microphone state lives in MicrophonePermission (SkyDiveDesktop/Audio.swift).
    private var timer: Timer?

    func poll() {
        stopPolling()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
    }
    func stopPolling() {
        timer?.invalidate()
        timer = nil
    }
    func refresh() {
        screen = CGPreflightScreenCaptureAccess()
        accessibility = AXIsProcessTrusted()
    }
    /// Accessibility, Screen Recording and Microphone are all allowed (no prompt).
    static var allGranted: Bool {
        AXIsProcessTrusted() && CGPreflightScreenCaptureAccess()
            && AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
    }
    static func open(_ pane: String) {
        // macOS lists an app under a privacy setting only after the app has asked for it.
        switch pane {
        case "Privacy_Microphone":
            if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
                AVCaptureDevice.requestAccess(for: .audio) { _ in }
                return
            }
        case "Privacy_ScreenCapture":
            if !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }
        case "Privacy_ListenEvent":
            if !CGPreflightListenEventAccess() { _ = CGRequestListenEventAccess() }
        case "Privacy_Accessibility":
            if !AXIsProcessTrusted() {
                _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
            }
        default: break
        }
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") { NSWorkspace.shared.open(u) }
    }
}
