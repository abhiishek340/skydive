import Foundation
import SkyDiveCore
import SkyDiveDesktop
import Testing
@testable import SkyDiveApp

// Every control does what it says: each test drives the same AppState call
// (or the same notice action) a button, toggle, picker or menu item makes,
// and checks its effect: state, a saved setting read back by a fresh
// AppState, a request queued for the brain, or a window asked for.
//
// Isolation: its own settings suite, a temporary memory folder, a test
// Keychain service, no brain (ensureBrain is replaced), no history written
// and the user's routines never touched.

private final class FakePasteboard: PasteboardWriting {
    var written: [String] = []
    var works = true
    func write(_ text: String) -> Bool {
        guard works else { return false }
        written.append(text)
        return true
    }
}

@MainActor
private final class Rig {
    let suite: String
    let store: UserDefaults
    let memoryDir: URL
    var brainStarts = 0

    init(_ name: String) {
        KeychainStore.service = "ai.skydive.control-wiring-tests"  // never the real keys
        suite = "ai.skydive.app.control-wiring.\(name)"
        store = UserDefaults(suiteName: suite)!  // never the real settings
        store.removePersistentDomain(forName: suite)
        memoryDir = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-wiring-\(UUID().uuidString)")
    }

    /// A state on a fresh copy of this rig's store.
    func state() -> AppState {
        store.removePersistentDomain(forName: suite)
        let s = AppState(store: store, memory: MemoryStore(directory: memoryDir))
        s.tasks = []  // never the user's history
        s.keyIsSaved = { _ in false }
        s.chatgptSignIn = .missing  // no `codex` process
        s.autoStartBrain = true
        s.brainURL = "ws://127.0.0.1:8765/v1/session"
        s.ensureBrain = { [weak self] _, _ in self?.brainStarts += 1 }  // stays Connecting: no brain
        s.applyBrainSettings = {}
        return s
    }

    /// What a relaunch reads from this rig's store (nothing set over it).
    func reload() -> AppState {
        let s = AppState(store: store, memory: MemoryStore(directory: memoryDir))
        s.tasks = []
        return s
    }

    /// A state whose consent covers everyone who would receive data.
    func consented() -> AppState {
        let s = state()
        s.provider = "OpenAI"
        s.model = "gpt-6-luna"
        s.captureMode = .screen
        s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
        return s
    }

    func tearDown() {
        store.removePersistentDomain(forName: suite)
        try? FileManager.default.removeItem(at: memoryDir)
    }
}

private func notice(_ id: String, in s: AppState) -> NoticeRow? {
    PopoverView(state: s).slotNotices.first { $0.id == id }?.row
}

private func action(_ title: String, of row: NoticeRow?) -> NoticeAction? {
    row?.actions.first {
        switch $0.look {
        case .text(let t): return t == title
        case .icon(_, let help): return help == title
        }
    }
}

// MARK: - Popover notices: every button acts

@MainActor
@Suite struct PopoverNoticeActionTests {
    @Test func retryOnTheBrainNoticeConnectsAgain() {
        let rig = Rig("retry")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.status = .unreachable("refused")
        let retry = action("Retry", of: notice("brain", in: s))
        #expect(retry != nil)
        retry?.perform()
        #expect(rig.brainStarts == 1)
        #expect(s.status == .connecting)
        #expect(notice("brain", in: s)?.actions.isEmpty == true)  // Connecting: a spinner, no Retry
    }

    @Test func theModelNoticeWithNothingReadyOpensSettingsOnAgent() {
        let rig = Rig("model-settings")
        defer { rig.tearDown() }
        let s = rig.state()
        s.provider = "OpenAI"  // no key saved, no ChatGPT plan
        var shown = 0
        s.showSettings = { shown += 1 }
        s.settingsTab = .privacy
        let row = notice("model", in: s)
        let add = action("Add Key…", of: row)
        #expect(add != nil)
        #expect(action("Other…", of: row) == nil)  // nothing to switch to: one button
        add?.perform()
        #expect(shown == 1 && s.settingsTab == .agent)
        #expect(s.provider == "OpenAI")
    }

    @Test func theModelNoticeSwitchesToTheProviderWhoseKeyIsSaved() {
        let rig = Rig("model-switch")
        defer { rig.tearDown() }
        let s = rig.state()
        s.provider = "Demo"
        s.model = BrainLaunch.provider(named: "Demo").defaultModel
        s.keyIsSaved = { $0 == "ANTHROPIC_API_KEY" }
        var shown = 0
        s.showSettings = { shown += 1 }
        let row = notice("model", in: s)
        let use = action("Use Anthropic", of: row)
        #expect(use != nil)
        use?.perform()
        #expect(s.provider == "Anthropic")
        #expect(s.model == BrainLaunch.provider(named: "Anthropic").defaultModel)
        #expect(rig.store.string(forKey: "provider") == "Anthropic")
        #expect(shown == 0)
        // "Other…" opens Settings > Agent instead of switching.
        s.provider = "Demo"
        s.settingsTab = .general
        action("Other…", of: notice("model", in: s))?.perform()
        #expect(shown == 1 && s.settingsTab == .agent && s.provider == "Demo")
    }

    @Test func theProblemNoticeDismisses() {
        let rig = Rig("problem")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.status = .connected
        s.keyIsSaved = { _ in true }
        s.lastProblem = "Mail did not answer."
        let row = notice("problem", in: s)
        #expect(action("Copy", of: row) != nil)  // not pressed: it writes the system pasteboard
        action("Dismiss", of: row)?.perform()
        #expect(s.lastProblem == nil)
        #expect(notice("problem", in: s) == nil)
    }

    @Test func theShortcutNoticesActAndGoAway() {
        let rig = Rig("shortcut")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.status = .connected
        s.keyIsSaved = { _ in true }
        s.talkMovedNote = "Talk is now ⌃⇧Space."
        action("OK", of: notice("shortcut", in: s))?.perform()
        #expect(s.talkMovedNote == nil)

        s.shortcutNote = "⌃Space is used by macOS."
        var shown = 0
        s.showSettings = { shown += 1 }
        s.settingsTab = .voice
        action("Change…", of: notice("shortcut", in: s))?.perform()
        #expect(shown == 1 && s.settingsTab == .general)
    }

    @Test func theUpdateNoticeDownloadsOrWaits() {
        let rig = Rig("update")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.status = .connected
        s.keyIsSaved = { _ in true }
        s.updateNote = "SkyDive 9 is available."
        var opened = 0
        s.openUpdate = { opened += 1 }
        action("Download…", of: notice("update", in: s))?.perform()
        #expect(opened == 1)
        action("Later", of: notice("update", in: s))?.perform()
        #expect(s.updateNote == nil && notice("update", in: s) == nil)
    }

    @Test func noNoticeButtonIsWithoutAnAction() {
        let rig = Rig("all-notices")
        defer { rig.tearDown() }
        let s = rig.state()
        s.status = .unreachable("refused")
        s.lastProblem = "x"
        s.shortcutNote = "y"
        s.updateNote = "z"
        let notices = PopoverView(state: s).slotNotices
        #expect(notices.count == 5)
        for n in notices where n.id != "brain" || s.status != .connecting {
            #expect(!n.row.actions.isEmpty, "\(n.id) has no action")
        }
    }
}

// MARK: - Answer card, Stop, Replay

@MainActor
@Suite struct TaskActionTests {
    @Test func copyAnswerWritesTheAnswerAndSaysSo() {
        let rig = Rig("copy")
        defer { rig.tearDown() }
        let s = rig.state()
        let board = FakePasteboard()
        s.pasteboard = board
        s.copyAnswer()  // no answer: nothing happens
        #expect(board.written.isEmpty && s.answerNote == nil)
        s.answer = "  The meeting is at 3 pm.\n"
        s.copyAnswer()
        #expect(board.written == ["The meeting is at 3 pm."])
        #expect(s.answerNote == "Copied")
        board.works = false
        s.copyAnswer()
        #expect(s.answerNote == "Could not copy")
    }

    @Test func insertWithoutABrainSaysSoInsteadOfDoingNothing() {
        let rig = Rig("insert")
        defer { rig.tearDown() }
        let s = rig.state()
        s.answer = "hello"
        s.insertAnswer(after: 0)
        #expect(s.answerNote == "Not connected")  // a short note, like "Copied"; no "brain"
        #expect(!s.insertPending)
    }

    @Test func aNewAnswerClearsTheOldNoteAndDismissClearsTheCard() {
        let rig = Rig("answer")
        defer { rig.tearDown() }
        let s = rig.state()
        s.answerNote = "Copied"
        s.showAnswer("  Done.  ")
        #expect(s.answer == "Done." && s.answerNote == nil)
        s.showAnswer("   ")  // an empty say keeps the card
        #expect(s.answer == "Done.")
        s.answer = nil  // the card's ✕
        #expect(!PopoverView(state: s).hasActivity)
    }

    @Test func stopDropsRequestsStillWaitingForTheBrain() {
        let rig = Rig("stop")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.ask("open Safari")
        #expect(s.pendingText == ["open Safari"] && rig.brainStarts == 1)
        s.stop()
        #expect(s.pendingText.isEmpty)
        #expect(!s.handsFree)
    }

    @Test func askTrimsQueuesClearsTheFieldAndIgnoresBlankText() {
        let rig = Rig("ask")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.draft = "   "
        s.ask(s.draft)
        #expect(s.pendingText.isEmpty && rig.brainStarts == 0)
        s.draft = "  open Notes \n"
        s.ask(s.draft)
        #expect(s.pendingText == ["open Notes"])
        #expect(s.draft.isEmpty)
        // A second request while the brain starts joins the queue; no second start.
        s.ask("scroll down")
        #expect(s.pendingText.map(\.text) == ["open Notes", "scroll down"])
        #expect(rig.brainStarts == 1)
    }

    @Test func askBeforeConsentShowsTheDisclosureAndSendsNothing() {
        let rig = Rig("ask-consent")
        defer { rig.tearDown() }
        let s = rig.state()
        s.consent = Disclosure.Consent()
        var shown = 0
        s.showDisclosure = { shown += 1 }
        s.ask("open Safari")
        #expect(shown == 1 && s.needsDisclosure && s.status == .off && rig.brainStarts == 0)
        // Accepting sends the waiting request.
        s.acceptDisclosure()
        #expect(rig.brainStarts == 1 && s.status == .connecting)
        #expect(s.pendingText == ["open Safari"])
    }

    /// History's Replay as Dry Run: the request goes out as a replay, and the
    /// session it opens runs in Dry Run.
    @Test func replayQueuesAReplayThatRunsInDryRun() {
        let rig = Rig("replay")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.mode = .background
        s.mode = .dryRun  // what the Replay button does first
        s.ask("open Safari", replay: true)
        #expect(s.pendingText == [PendingText(text: "open Safari", replay: true)])
        #expect(s.effectiveMode == .dryRun)
        #expect(rig.brainStarts == 1)
    }

    @Test func dropWaitingWithoutASessionIsHarmless() {
        let rig = Rig("drop")
        defer { rig.tearDown() }
        let s = rig.state()
        s.dropWaiting(TaskRecord(id: "a", run: "s1/4", title: "x", state: "queued", started: Date(), mode: "background"))
        s.dropWaiting(TaskRecord(id: "b", title: "no run", state: "queued", started: Date(), mode: "background"))
    }

    @Test func copyLogIsOneLinePerStepWithTypedTextMasked() {
        var t = TaskRecord(id: "1", title: "x", state: "done", started: Date(), mode: "background")
        t.steps = [Step(id: "1", line: "click 10 20", text: "Clicked", status: .done, see: 100, think: 400),
                   Step(id: "2", line: #"type "hunter2""#, text: #"Typed "hunter2""#, status: .done, act: 500)]
        let log = HistoryView.logText(t)
        #expect(log.split(separator: "\n").count == 2)
        #expect(log.hasPrefix("click 10 20\t0.50 s"))
        #expect(!log.contains("hunter2"))
    }

    @Test func receiptActionsAreOnlyForFinishedTasks() {
        for (state, finished) in [("active", false), ("queued", false), ("done", true), ("stopped", true)] {
            let t = TaskRecord(id: "1", title: "x", state: state, started: Date(), mode: "background")
            #expect(HistoryView.finished(t) == finished, "\(state)")
        }
    }
}

// MARK: - Settings: every setting is saved and read back

@MainActor
@Suite struct PreferenceRoundTripTests {
    @Test func everySettingWithAControlSurvivesARelaunch() {
        let rig = Rig("round-trip")
        defer { rig.tearDown() }
        let s = rig.state()
        s.mode = .guide
        s.provider = "Anthropic"
        s.model = "claude-haiku-5-5"
        s.brainURL = "ws://127.0.0.1:9911/v1/session"
        s.driveConsent = true
        s.confirmRisky = false
        s.countdown = 10
        s.companionPresence = .staysPut
        s.shareScope = .oneApp
        s.privateApp = "Notes"
        s.updateDaily = true
        s.voiceLanguage = "fr"
        s.pointerTolerance = PointerTolerance.allCases.last!
        s.voiceOn = true
        s.voiceEngine = .openai
        s.voiceName = "alloy"
        s.voiceRate = 0.8
        s.handsFreeWakeWord = false
        s.setFallback("Gemini", on: true)
        s.speechModel = LocalSpeechModel.all[0].id
        s.companion.microphoneUID = "usb-1"
        s.companion.memoryEnabled = false
        s.receiptPictures = true

        let r = rig.reload()
        #expect(r.mode == .guide)
        #expect(r.provider == "Anthropic" && r.model == "claude-haiku-5-5")
        #expect(r.brainURL == "ws://127.0.0.1:9911/v1/session")
        #expect(r.driveConsent && !r.confirmRisky && r.countdown == 10)
        #expect(r.companionPresence == .staysPut)
        #expect(r.shareScope == .oneApp && r.privateApp == "Notes")
        #expect(r.updateDaily)
        #expect(r.voiceLanguage == "fr")
        #expect(r.pointerTolerance == PointerTolerance.allCases.last!)
        #expect(r.voiceOn && r.voiceEngine == .openai && r.voiceName == "alloy" && r.voiceRate == 0.8)
        #expect(!r.handsFreeWakeWord)
        #expect(r.fallbackProviders == ["Gemini"])
        #expect(r.speechModel == LocalSpeechModel.all[0].id)
        #expect(r.companion.microphoneUID == "usb-1" && !r.companion.memoryEnabled)
        #expect(r.receiptPictures)
    }

    /// P-25: receipt pictures are off until turned on, and the brain the app
    /// starts gets the switch as `--receipt-pictures=on|off`, so the switch
    /// decides whatever the brain's config file or environment says.
    @Test func receiptPicturesStartOffAndReachTheBrainArguments() {
        let rig = Rig("receipt-pictures")
        defer { rig.tearDown() }
        let s = rig.state()
        #expect(!s.receiptPictures)
        #expect(s.brainArguments.filter { $0.hasPrefix("--receipt-pictures") } == ["--receipt-pictures=off"])
        s.receiptPictures = true
        #expect(s.brainArguments.filter { $0.hasPrefix("--receipt-pictures") } == ["--receipt-pictures=on"])
        #expect(rig.store.bool(forKey: "receiptPictures"))
        #expect(!rig.reload().brainArguments.contains("--receipt-pictures=off"))
        // The switch's sentence: where they stay and when they are not kept.
        let note = PrivacySettings.receiptPicturesNote
        // "One App" is the Share choice's own name, not "one-app sessions"; one short line pair, not three.
        for words in ["this Mac", "One App", "password", "30 days"] { #expect(note.contains(words), "\(words)") }
        #expect(note.count <= 100)
    }

    @Test func driveOffLeavesDriveModeAndIsSaved() {
        let rig = Rig("drive")
        defer { rig.tearDown() }
        let s = rig.state()
        s.driveConsent = true
        s.mode = .drive
        s.driveConsent = false  // Settings > Privacy > Drive mode off
        #expect(s.mode == .background)
        let r = rig.reload()
        #expect(!r.driveConsent && r.mode == .background)
    }

    @Test func timeToDecideIsClampedAndReachesTheSession() {
        let rig = Rig("countdown")
        defer { rig.tearDown() }
        let s = rig.state()
        s.countdown = 0
        #expect(s.countdown == 1)
        s.countdown = 99
        #expect(s.countdown == 10 && rig.store.integer(forKey: "countdown") == 10)
        let session = ClientSession(config: SessionConfig())  // never started
        s.session = session
        s.countdown = 5
        #expect(session.confirmCountdown == 5)
        s.session = nil
    }

    @Test func voiceLanguageAndSpeechModelReachTheBrainArguments() {
        let rig = Rig("voice-args")
        defer { rig.tearDown() }
        let s = rig.state()
        s.voiceLanguage = "de"
        s.speechModel = LocalSpeechModel.all[0].id
        let expected = BrainLaunch.Voice(local: false, language: "de", model: LocalSpeechModel.all[0].id).serveArguments
        #expect(!expected.isEmpty)
        #expect(Array(s.brainArguments.prefix(expected.count)) == expected)
        #expect(s.voiceKeptLocal)
    }

    @Test func spokenReplySettingsBuildTheSpeechSettings() {
        let rig = Rig("speech")
        defer { rig.tearDown() }
        let s = rig.state()
        s.voiceOn = true
        s.voiceEngine = .system
        s.voiceName = ""
        s.voiceRate = 0.3
        #expect(s.speechSettings == SpeechSettings(enabled: true, engine: .system, voice: nil, rate: 0.3))
        s.voiceName = "com.apple.voice.Samantha"
        #expect(s.speechSettings.voice == "com.apple.voice.Samantha")
        s.voiceOn = false
        #expect(!s.speechSettings.enabled && !s.liveVoice)
    }

    @Test func openSettingsPicksTheTabEvenWhenTheWindowIsOpen() {
        let rig = Rig("open-settings")
        defer { rig.tearDown() }
        let s = rig.state()
        var shown = 0
        s.showSettings = { shown += 1 }
        for tab in SettingsTab.allCases {
            s.openSettings(tab: tab)
            #expect(s.settingsTab == tab)
        }
        #expect(shown == SettingsTab.allCases.count)
    }
}

// MARK: - Shortcuts: record, clear, Use Default

@MainActor
@Suite struct ShortcutWiringTests {
    static let custom = Shortcut(keyCode: 40, modifiers: [.option, .cmd])  // ⌥⌘K
    static let dictate = Shortcut(keyCode: 2, modifiers: [.control, .option])  // ⌃⌥D

    @Test func recordedShortcutsAreSavedAndReRegistered() {
        let rig = Rig("shortcuts")
        defer { rig.tearDown() }
        let s = rig.state()
        #expect(ShortcutRules.allowed(Self.custom))
        var registered = 0
        s.shortcutsChanged = { registered += 1 }
        s.companion.talk = Self.custom
        s.companion.dictate = Self.dictate
        s.companion.open = nil  // the ✕ on Open SkyDive
        #expect(registered == 3)
        let r = rig.reload()
        #expect(r.companion.talk == Self.custom)
        #expect(r.companion.dictate == Self.dictate)
        #expect(r.companion.open == nil)  // a cleared open shortcut never comes back as the default
        // Use Default.
        r.companion.talk = .defaultTalk
        #expect(rig.reload().companion.talk == .defaultTalk)
    }

    @Test func useDefaultAvoidsTheInputSourceShortcut() {
        let rig = Rig("shortcuts-default")
        defer { rig.tearDown() }
        let s = rig.state()
        s.systemHoldsShortcut = { _ in false }
        s.companion.talk = Self.custom
        s.useDefaultTalk()
        #expect(s.companion.talk == .defaultTalk)  // ⌃Space where nothing holds it
        s.systemHoldsShortcut = { $0 == .defaultTalk }  // macOS switches input sources on ⌃Space
        #expect(s.defaultTalk == SystemShortcuts.fallbackTalk)
        s.companion.talk = Self.custom
        s.companion.stop = SystemShortcuts.fallbackTalk
        s.useDefaultTalk()
        #expect(s.companion.talk == SystemShortcuts.fallbackTalk)  // ⌃⇧Space, never ⌃Space
        #expect(s.companion.stop == nil)  // it had the same keys
        #expect(rig.reload().companion.talk == SystemShortcuts.fallbackTalk)
    }

    @Test func memoryAndMicrophoneChangesDoNotReRegisterShortcuts() {
        let rig = Rig("shortcuts-quiet")
        defer { rig.tearDown() }
        let s = rig.state()
        var registered = 0
        s.shortcutsChanged = { registered += 1 }
        s.companion.memoryEnabled = false
        s.companion.microphoneUID = "usb"
        #expect(registered == 0)
    }

    @Test func theOpenShortcutWorksOnlyWithoutAProblem() {
        let rig = Rig("open-shortcut")
        defer { rig.tearDown() }
        let s = rig.state()
        #expect(s.workingOpenShortcut == s.companion.open)
        s.openShortcutNote = "Held by macOS."
        #expect(s.workingOpenShortcut == nil)
    }
}

// MARK: - Memory: remember, turn off, clear

@MainActor
@Suite struct MemoryWiringTests {
    @Test func clearMemoryEmptiesTheFileAndTheSheet() throws {
        let rig = Rig("memory-clear")
        defer { rig.tearDown() }
        let s = rig.state()
        s.remember(task: "open Safari and find the weather")
        s.remember(task: "I prefer dark mode")
        #expect(FileManager.default.fileExists(atPath: s.memory.url.path))
        #expect(s.memory.load().tasks.count == 2)
        #expect(s.memory.load().preferences.map(\.text) == ["I prefer dark mode"])
        #expect(s.memoryContext.contains("dark mode"))
        s.clearMemory()  // Settings > Privacy > Memory > Show… > Clear Memory
        #expect(s.memory.load().isEmpty)  // what the sheet reloads
        #expect(s.memory.contents.isEmpty)
        #expect(!FileManager.default.fileExists(atPath: s.memory.url.path))
        #expect(s.memoryContext.isEmpty)
    }

    @Test func rememberOffSendsNothingToThePlanner() {
        let rig = Rig("memory-off")
        defer { rig.tearDown() }
        let s = rig.state()
        s.remember(task: "open Safari")
        #expect(!s.memoryContext.isEmpty)
        s.companion.memoryEnabled = false  // the Remember recent tasks switch
        #expect(s.memoryContext.isEmpty)
        let started = TaskUpdated(taskID: "1", state: "active", title: "open Notes", origin: "user")
        #expect(!MemoryPolicy.remembers(started, memoryOn: s.companion.memoryEnabled, firstRun: false))
        s.companion.memoryEnabled = true
        #expect(MemoryPolicy.remembers(started, memoryOn: s.companion.memoryEnabled, firstRun: false))
    }
}

// MARK: - Never touch: add and remove

@MainActor
@Suite struct NeverTouchWiringTests {
    @Test func addAndRemoveAreSavedAndReachEverySession() {
        let rig = Rig("never-touch")
        defer { rig.tearDown() }
        let s = rig.state()
        var t = s.brainTuning
        t.neverTouch = BrainTuning.adding("  1Password ", to: t.neverTouch)
        t.neverTouch = BrainTuning.adding("com.example.bank", to: t.neverTouch)
        t.neverTouch = BrainTuning.adding("1password", to: t.neverTouch)  // already listed, any case
        s.setBrainTuning(t)
        #expect(s.brainTuning.neverTouch == ["1Password", "com.example.bank"])
        #expect(s.brainTuning.settingsLine.contains("1Password"))
        #expect(!s.brainArguments.joined(separator: " ").contains("1Password"))  // stdin only, never argv
        #expect(rig.reload().brainTuning.neverTouch == ["1Password", "com.example.bank"])

        var r = s.brainTuning
        r.neverTouch.removeAll { $0 == "1Password" }  // the row's ⊖
        s.setBrainTuning(r)
        #expect(rig.reload().brainTuning.neverTouch == ["com.example.bank"])
    }

    @Test func blankOrFullAddsChangeNothing() {
        #expect(BrainTuning.adding("   ", to: ["Mail"]) == ["Mail"])
        let full = (0..<BrainTuning.maxApps).map { "App \($0)" }
        #expect(BrainTuning.adding("One More", to: full) == full)
    }
}

// MARK: - Speech to text: pick, download, cancel

@MainActor
@Suite(.serialized) struct SpeechPickerWiringTests {
    static var ready: String { LocalSpeechModel.all[0].id }
    static var missing: String { LocalSpeechModel.all[1].id }

    func models(tool script: String? = nil) throws -> SpeechModels {
        var flow = SpeechInstall()
        flow.status(line: "\(Self.ready) ready")
        flow.status(line: "\(Self.missing) missing")
        let m = SpeechModels(preview: flow)
        if let script {
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-speech-\(UUID().uuidString)")
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let tool = dir.appendingPathComponent("tool").path
            try ("#!/bin/sh\n" + script + "\n").write(toFile: tool, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool)
            m.tool = { (tool, $0) }
        } else {
            m.tool = { _ in throw CocoaError(.featureUnsupported) }  // never the brain's tool
        }
        return m
    }

    @Test func pickingAReadyModelOrCloudSwitchesAtOnce() throws {
        let rig = Rig("speech-pick")
        defer { rig.tearDown() }
        let s = rig.state()
        let picker = SpeechModelPicker(state: s, models: try models())
        #expect(picker.selection.wrappedValue == "")
        picker.selection.wrappedValue = Self.ready
        #expect(s.speechModel == Self.ready)
        #expect(rig.store.string(forKey: "speechModel") == Self.ready)
        #expect(picker.selection.wrappedValue == Self.ready)
        picker.selection.wrappedValue = ""  // Cloud
        #expect(s.speechModel == "")
    }

    @Test func pickingAMissingModelDownloadsItAndUsesItOnceReady() async throws {
        let rig = Rig("speech-download")
        defer { rig.tearDown() }
        let s = rig.state()
        let m = try models(tool: #"echo "progress 0.5"; sleep 0.2; echo "progress 1"; echo ready"#)
        let picker = SpeechModelPicker(state: s, models: m)
        picker.selection.wrappedValue = Self.missing
        #expect(m.working == Self.missing)
        #expect(s.speechModel == "")  // only once it is ready
        for _ in 0..<250 where s.speechModel.isEmpty { try await Task.sleep(nanoseconds: 20_000_000) }
        #expect(s.speechModel == Self.missing)
        #expect(m.state(Self.missing) == .ready)
    }

    @Test func cancelKeepsTheModelInUse() async throws {
        let rig = Rig("speech-cancel")
        defer { rig.tearDown() }
        let s = rig.state()
        let m = try models(tool: #"echo "progress 0.1"; exec sleep 30"#)
        let picker = SpeechModelPicker(state: s, models: m)
        picker.selection.wrappedValue = Self.ready
        picker.selection.wrappedValue = Self.missing
        #expect(m.working == Self.missing)
        m.cancel()  // the row's Cancel
        #expect(m.working == nil)
        try await Task.sleep(nanoseconds: 300_000_000)
        #expect(s.speechModel == Self.ready)
        #expect(m.state(Self.missing) == .missing)
    }

    @Test func pickingAModelEndsLive() throws {
        let rig = Rig("speech-live")
        defer { rig.tearDown() }
        let s = rig.state()
        s.live = true
        s.speechModel = Self.ready
        #expect(!s.live)
    }
}

// MARK: - Routines: the app's side of Run and Connect

/// A finished task with a routine candidate, as the brain reports it.
private func finished(_ title: String, id: String) -> TaskUpdated {
    var t = TaskUpdated(taskID: id, state: "done", title: title, origin: "user")
    t.routine = RoutinePlan(request: title, target: "FixtureApp",
                            steps: [RoutineStep(action: "press", role: "AXButton", label: title)])
    return t
}

@MainActor
@Suite struct RoutineWiringTests {
    @Test func runAndConnectNeedTheBrain() {
        let rig = Rig("routines")
        defer { rig.tearDown() }
        let s = rig.consented()
        // Read only: nothing here saves, deletes or schedules (the library may be the user's).
        let routines = s.routines
        #expect(!routines.startRun("Export", false))  // not connected: nothing is sent
        routines.connect()  // the Not connected notice's Connect
        #expect(rig.brainStarts == 1 && s.status == .connecting)
        routines.connect()  // already connecting: no second start
        #expect(rig.brainStarts == 1)
        #expect(!routines.sendList(RoutinesSet(routines: [])))
    }

    @Test func aRoutineWithoutConsentOffersTheConsentScreen() {
        let rig = Rig("routines-consent")
        defer { rig.tearDown() }
        let s = rig.consented()
        var shown = 0
        s.showDisclosure = { shown += 1 }
        #expect(!s.routines.consentMissing())
        s.consent = Disclosure.Consent()  // nothing accepted
        #expect(s.routines.consentMissing())
        s.routines.askConsent()
        #expect(shown == 1 && s.needsDisclosure)
    }

    @Test func savedRoutinesAndSchedulesSurviveARelaunch() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-routines-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let url = dir.appendingPathComponent("routines.json")
        let m = RoutinesModel(url: url)
        m.offer(finished("Export the report", id: "1"))
        let c = try #require(m.candidates.first)
        #expect(m.save(c, name: "Export") == nil)
        #expect(m.candidates.isEmpty)
        #expect(m.addSchedule(routine: "Export", hour: 9, minute: 30, weekdays: [2]) == nil)
        let reloaded = RoutinesModel(url: url)
        #expect(reloaded.library.routine(named: "Export") != nil)
        let schedule = try #require(reloaded.library.schedules(for: "Export").first)
        #expect(schedule.hour == 9 && schedule.minute == 30 && schedule.weekdays == [2])
        reloaded.removeSchedule(id: schedule.id)
        #expect(RoutinesModel(url: url).library.schedules(for: "Export").isEmpty)
        reloaded.delete(name: "Export")
        #expect(RoutinesModel(url: url).library.routines.isEmpty)
    }

    @Test func dismissDropsOnlyThatSuggestion() {
        let m = RoutinesModel(url: nil)
        for (i, title) in ["A", "B"].enumerated() {
            m.offer(finished(title, id: "\(i)"))
        }
        #expect(m.candidates.map(\.title) == ["B", "A"])
        m.dismiss(m.candidates[0])
        #expect(m.candidates.map(\.title) == ["A"])
    }
}

// Share, "Ask before…" and Pointer reach the brain in a new session; while a
// task runs (or waits), the reconnect waits for it instead of ending it.
@MainActor
@Suite struct SettingsDuringATaskTests {
    fileprivate func running(_ rig: Rig, queued: Bool = false, mode: InputMode = .background) -> AppState {
        let s = rig.consented()
        var cfg = SessionConfig()
        cfg.mode = mode
        s.session = ClientSession(config: cfg)  // never started
        s.brainSession = "s1"
        s.tasks = [TaskRecord(id: "a", run: TaskBook.run(session: "s1", task: "1"), title: "Book the hotel", state: queued ? "queued" : "active",
                              started: Date(), mode: mode.rawValue)]
        return s
    }

    @Test func changesWaitForTheRunningTaskThenApply() {
        let rig = Rig("settings-wait")
        defer { rig.tearDown() }
        let s = running(rig)
        let session = s.session
        s.confirmRisky.toggle()
        s.shareScope = .allDisplays
        s.pointerTolerance = .assistive
        #expect(rig.brainStarts == 0 && s.session === session)  // the task keeps its session
        #expect(s.settingsWaitForTask)
        s.applyWaitingSettings()  // a task update while it still runs: nothing yet
        #expect(rig.brainStarts == 0)
        s.tasks[0].state = "done"
        s.applyWaitingSettings()
        #expect(rig.brainStarts == 1 && !s.settingsWaitForTask)  // one reconnect, with every change
        s.session = nil
    }

    static func receipt(task: String) -> TaskReceipt {
        let json = #"""
        {"task_id": \#(task), "receipt": {"request": "Book the hotel", "mode": "background", "planner": "fake",
         "status": "done", "reason": "Done", "turns": 1, "commands": 1,
         "lines": [{"turn": 1, "line": "click 10 10", "verdict": "allow", "result": "ok"}],
         "lines_left_out": 0, "confirmations": {"asked": 0, "approved": 0}, "evidence": []}}
        """#
        return try! JSONDecoder().decode(TaskReceipt.self, from: Data(json.utf8))
    }

    /// The brain sends the ended task's receipt just after its last
    /// task.updated, on the same session: a waiting setting reconnects only
    /// once it arrived, so History keeps it.
    @Test func aWaitingChangeAppliesAfterTheEndedTasksReceipt() {
        let rig = Rig("settings-wait-receipt")
        defer { rig.tearDown() }
        let s = running(rig)
        s.receiptGrace = 60
        let session = s.session
        s.confirmRisky = false  // waits
        s.taskUpdated(TaskUpdated(taskID: "1", state: "done", title: "Book the hotel", origin: "user"))
        #expect(s.tasks[0].state == "done")
        #expect(rig.brainStarts == 0 && s.session === session, "the receipt still comes on this session")
        s.taskReceipt(Self.receipt(task: "1"))
        #expect(s.tasks[0].receipt?.commands == 1)
        #expect(rig.brainStarts == 1 && !s.settingsWaitForTask, "applied once the receipt arrived")
        s.session = nil
    }

    /// Not every run sends a receipt: the change applies shortly after anyway.
    @Test func withoutAReceiptAWaitingChangeAppliesShortlyAfter() async {
        let rig = Rig("settings-wait-no-receipt")
        defer { rig.tearDown() }
        let s = running(rig)
        s.receiptGrace = 0.05
        s.confirmRisky = false  // waits
        s.taskUpdated(TaskUpdated(taskID: "1", state: "stopped", title: "Book the hotel", origin: "user"))
        #expect(rig.brainStarts == 0)
        let deadline = Date().addingTimeInterval(5)
        while rig.brainStarts == 0 && Date() < deadline { try? await Task.sleep(nanoseconds: 20_000_000) }
        #expect(rig.brainStarts == 1 && !s.settingsWaitForTask)
        s.session = nil
    }

    /// A request queued behind the ended task starts instead: nothing applies.
    @Test func aReceiptWhileARequestWaitsKeepsTheChangeWaiting() {
        let rig = Rig("settings-wait-receipt-queued")
        defer { rig.tearDown() }
        let s = running(rig)
        s.receiptGrace = 60
        s.confirmRisky = false  // waits
        s.tasks.insert(TaskRecord(id: "b", run: TaskBook.run(session: "s1", task: "2"), title: "Then the flight", state: "queued",
                                  started: Date(), mode: "background"), at: 0)
        s.taskUpdated(TaskUpdated(taskID: "1", state: "done", title: "Book the hotel", origin: "user"))
        s.taskReceipt(Self.receipt(task: "1"))
        #expect(rig.brainStarts == 0 && s.settingsWaitForTask)
        s.session = nil
    }

    /// Accessibility came or went (a rebuild dropped it, the user turned it
    /// back on): the brain learns only from a new session.create, so the app
    /// reconnects, after the running task like any other session setting.
    @Test func anAccessibilityChangeReconnectsWhenIdle() {
        let rig = Rig("settings-accessibility-idle")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.session = ClientSession(config: SessionConfig())  // never started
        s.accessibilityChanged(false)
        #expect(s.accessibilityOff && rig.brainStarts == 1)
        s.session = ClientSession(config: SessionConfig())
        s.accessibilityChanged(true)
        #expect(!s.accessibilityOff && rig.brainStarts == 2)
        s.session = nil
    }

    @Test func anAccessibilityChangeWaitsForTheRunningTask() {
        let rig = Rig("settings-accessibility-task")
        defer { rig.tearDown() }
        let s = running(rig)
        let session = s.session
        s.accessibilityChanged(false)
        #expect(s.accessibilityOff && rig.brainStarts == 0 && s.session === session)  // the task keeps its session
        #expect(s.settingsWaitForTask && !s.stoppedForSettings)
        s.tasks[0].state = "done"
        s.applyWaitingSettings()
        #expect(rig.brainStarts == 1 && !s.settingsWaitForTask)
        s.session = nil
    }

    @Test func accessibilityBackBeforeTheTaskEndedLeavesNothingToApply() {
        let rig = Rig("settings-accessibility-undone")
        defer { rig.tearDown() }
        let s = running(rig)
        s.accessibilityChanged(false)
        s.accessibilityChanged(true)
        #expect(!s.settingsWaitForTask && rig.brainStarts == 0)
        s.session = nil
    }

    @Test func aQueuedRequestAlsoHoldsTheChange() {
        let rig = Rig("settings-wait-queued")
        defer { rig.tearDown() }
        let s = running(rig, queued: true)
        s.confirmRisky.toggle()
        s.applyWaitingSettings()
        #expect(rig.brainStarts == 0 && s.settingsWaitForTask)
        s.session = nil
    }

    /// P-30: a paused request never starts on its own, and the brain keeps it
    /// across the reconnect (restored paused): it holds no change back.
    @Test func aPausedRequestDoesNotHoldTheChange() {
        let rig = Rig("settings-paused-queue")
        defer { rig.tearDown() }
        let s = running(rig, queued: true)
        s.tasks[0].paused = true
        #expect(!s.taskInFlight)
        s.confirmRisky.toggle()
        #expect(rig.brainStarts == 1 && !s.settingsWaitForTask)
        s.session = nil
    }

    @Test func startWaitingWithoutASessionIsHarmless() {
        let rig = Rig("start-waiting")
        defer { rig.tearDown() }
        let s = rig.state()
        s.startWaiting(TaskRecord(id: "a", run: "s1/4", title: "x", state: "queued", started: Date(), mode: "background"))
        s.startWaiting(TaskRecord(id: "b", title: "no run", state: "queued", started: Date(), mode: "background"))
    }

    @Test func withNoTaskTheChangeAppliesAtOnce() {
        let rig = Rig("settings-now")
        defer { rig.tearDown() }
        let s = running(rig, mode: .drive)
        s.tasks = []
        s.pointerTolerance = .sensitive
        #expect(rig.brainStarts == 1 && !s.settingsWaitForTask)
        s.session = nil
    }

    /// A change that shares less or asks more, made during a task: it applies
    /// at once (the task stops) and says so in the popover and Settings.
    fileprivate func expectStoppedNow(_ rig: Rig, _ s: AppState, _ what: String) {
        #expect(rig.brainStarts == 1, "\(what): reconnects now")
        #expect(s.stoppedForSettings && !s.settingsWaitForTask, "\(what)")
        #expect(s.tasks[0].state == "stopped" && s.tasks[0].ending?.reason == AppState.stoppedForChange, "\(what)")
        #expect(notice("settings", in: s)?.text == AppState.stoppedForChange, "\(what): never silent")
        #expect(PrivacySettings(state: s).waitingNotice?.text == AppState.stoppedForChange, "\(what)")
    }

    @Test func saferChangesApplyNowAndSaySo() {
        let changes: [(String, (AppState) -> Void, (AppState) -> Void)] = [
            ("Ask before on", { $0.confirmRisky = false }, { $0.confirmRisky = true }),
            ("Share to one app", { $0.shareScope = .allDisplays }, { $0.shareScope = .oneApp }),
            ("Share to this display", { $0.shareScope = .allDisplays }, { $0.shareScope = .thisDisplay }),
            ("Another shared app", { $0.shareScope = .oneApp; $0.privateApp = "Mail" }, { $0.privateApp = "Notes" }),
            ("All displays off", { $0.shareAllDisplays = true }, { $0.shareAllDisplays = false }),
            ("SkyDive hidden", { $0.letModelSeeSkyDive = true }, { $0.letModelSeeSkyDive = false }),
            ("Drawings hidden", { $0.drawingsVisible = true }, { $0.drawingsVisible = false }),
            ("Pointer stricter", { $0.pointerTolerance = .standard }, { $0.pointerTolerance = .sensitive }),
            ("Pointer stricter than assistive", { $0.pointerTolerance = .assistive }, { $0.pointerTolerance = .standard }),
            ("Receipt pictures off", { $0.receiptPictures = true }, { $0.receiptPictures = false }),
        ]
        for (what, before, change) in changes {
            let rig = Rig("settings-safer")
            defer { rig.tearDown() }
            let s = rig.consented()
            before(s)  // no session yet: nothing reconnects
            let r = running(rig, mode: .drive)  // Pointer only counts in Drive and Dry Run
            s.session = r.session
            s.brainSession = r.brainSession
            s.tasks = r.tasks
            change(s)
            expectStoppedNow(rig, s, what)
            s.session = nil
        }
    }

    @Test func looserChangesWaitForTheTask() {
        let changes: [(String, (AppState) -> Void, (AppState) -> Void)] = [
            ("Ask before off", { $0.confirmRisky = true }, { $0.confirmRisky = false }),
            ("Share wider", { $0.shareScope = .oneApp }, { $0.shareScope = .thisDisplay }),
            ("All displays on", { $0.shareAllDisplays = false }, { $0.shareAllDisplays = true }),
            ("SkyDive shown", { $0.letModelSeeSkyDive = false }, { $0.letModelSeeSkyDive = true }),
            ("Drawings shown", { $0.drawingsVisible = false }, { $0.drawingsVisible = true }),
            ("Pointer looser", { $0.pointerTolerance = .standard }, { $0.pointerTolerance = .assistive }),
            ("Pointer looser than sensitive", { $0.pointerTolerance = .sensitive }, { $0.pointerTolerance = .standard }),
            ("Receipt pictures on", { $0.receiptPictures = false }, { $0.receiptPictures = true }),
        ]
        for (what, before, change) in changes {
            let rig = Rig("settings-looser")
            defer { rig.tearDown() }
            let s = rig.consented()
            before(s)
            let r = running(rig, mode: .drive)  // Pointer only counts in Drive and Dry Run
            s.session = r.session
            s.brainSession = r.brainSession
            s.tasks = r.tasks
            change(s)
            #expect(rig.brainStarts == 0 && s.tasks[0].state == "active", "\(what): the task keeps running")
            #expect(s.settingsWaitForTask && !s.stoppedForSettings, "\(what)")
            #expect(PrivacySettings(state: s).waitingNotice?.text == "Applies after this task.", "\(what)")
            s.session = nil
        }
    }

    /// Background takeover detection always uses Standard, whatever Pointer
    /// says: a Pointer change during a Background task leaves it running and
    /// leaves nothing waiting. A Drive session started later reads it.
    @Test func pointerChangesLeaveABackgroundTaskAlone() {
        for (what, before, change) in [("stricter", PointerTolerance.standard, PointerTolerance.sensitive),
                                       ("looser", .standard, .assistive), ("stricter than assistive", .assistive, .standard)] {
            let rig = Rig("settings-pointer-background")
            defer { rig.tearDown() }
            let s = rig.consented()
            s.pointerTolerance = before  // no session yet: nothing reconnects
            let r = running(rig, mode: .background)
            s.session = r.session
            s.brainSession = r.brainSession
            s.tasks = r.tasks
            let session = s.session
            s.pointerTolerance = change
            #expect(rig.brainStarts == 0 && s.session === session, "Pointer \(what): the task keeps its session")
            #expect(s.tasks[0].state == "active" && !s.stoppedForSettings, "Pointer \(what): not stopped")
            #expect(!s.settingsWaitForTask, "Pointer \(what): nothing waits, Background never reads it")
            s.tasks[0].state = "done"
            s.applyWaitingSettings()
            #expect(rig.brainStarts == 0, "Pointer \(what): no reconnect after the task either")
            s.mode = .drive  // a Drive session starts fresh and reads it
            s.session = ClientSession(config: { var c = SessionConfig(); c.mode = .drive; return c }())
            #expect(s.sessionStartedWith?.pointerTolerance == change, "Pointer \(what): Drive uses it")
            s.session = nil
        }
    }

    /// The same change during a Drive task still applies at once.
    @Test func aStricterPointerStillStopsADriveTask() {
        let rig = Rig("settings-pointer-drive")
        defer { rig.tearDown() }
        let s = running(rig, mode: .drive)
        s.pointerTolerance = .sensitive
        expectStoppedNow(rig, s, "Pointer stricter in Drive")
        s.session = nil
    }

    @Test func aSaferChangeAlsoAppliesOneThatWaited() {
        let rig = Rig("settings-safer-after-wait")
        defer { rig.tearDown() }
        let s = running(rig, mode: .drive)
        s.pointerTolerance = .assistive  // waits
        #expect(s.settingsWaitForTask && rig.brainStarts == 0)
        s.confirmRisky = false  // Ask before off: waits too
        #expect(s.settingsWaitForTask && rig.brainStarts == 0)
        s.shareScope = .oneApp  // shares less: now, with the others
        expectStoppedNow(rig, s, "Share to one app")
        s.session = nil
    }

    /// Undoing a change that waits leaves the session as it started: the
    /// task keeps running and nothing is left to apply. "Safer" is judged
    /// against what the session started with, not the value just before.
    @Test func undoingAWaitingChangeKeepsTheTask() {
        let undos: [(String, (AppState) -> Void, (AppState) -> Void)] = [
            ("Ask before", { $0.confirmRisky = false }, { $0.confirmRisky = true }),
            ("Share", { $0.shareScope = .allDisplays }, { $0.shareScope = .thisDisplay }),
            ("SkyDive shown", { $0.letModelSeeSkyDive = true }, { $0.letModelSeeSkyDive = false }),
            ("Drawings shown", { $0.drawingsVisible = true }, { $0.drawingsVisible = false }),
            ("Pointer", { $0.pointerTolerance = .assistive }, { $0.pointerTolerance = .standard }),
            ("Receipt pictures", { $0.receiptPictures = true }, { $0.receiptPictures = false }),
        ]
        for (what, change, undo) in undos {
            let rig = Rig("settings-undo")
            defer { rig.tearDown() }
            let s = rig.consented()
            s.confirmRisky = true  // no session yet: nothing reconnects
            s.shareScope = .thisDisplay
            s.letModelSeeSkyDive = false
            s.drawingsVisible = false
            s.pointerTolerance = .standard
            let r = running(rig, mode: .drive)  // Pointer only counts in Drive and Dry Run
            s.session = r.session  // started with the values above
            s.brainSession = r.brainSession
            s.tasks = r.tasks
            change(s)
            #expect(s.settingsWaitForTask, "\(what): waits")
            undo(s)
            #expect(rig.brainStarts == 0 && s.tasks[0].state == "active", "\(what): the task keeps running")
            #expect(!s.settingsWaitForTask && !s.stoppedForSettings, "\(what): nothing left to apply")
            s.session = nil
        }
    }

    @Test func anotherSharedAppAndBackKeepsTheTask() {
        let rig = Rig("settings-undo-app")
        defer { rig.tearDown() }
        let s = rig.consented()
        s.shareScope = .oneApp
        s.privateApp = "Mail"
        let r = running(rig)
        s.session = r.session
        s.brainSession = r.brainSession
        s.tasks = r.tasks
        s.shareScope = .allDisplays  // wider: waits
        s.shareScope = .oneApp  // back to Mail only
        #expect(rig.brainStarts == 0 && !s.settingsWaitForTask && !s.stoppedForSettings)
        s.privateApp = "Notes"  // another app: now
        expectStoppedNow(rig, s, "Another shared app")
        s.session = nil
    }

    /// The task a safer change stopped is saved at once: the closed session
    /// never sends its end, so nothing else would write it.
    @Test func aTaskStoppedForAChangeIsSaved() async {
        let rig = Rig("settings-stopped-saved")
        defer { rig.tearDown() }
        let s = running(rig)
        let w = HistorySaveCostTests.Writes()
        s.history = HistorySaveCostTests.saver(w, delay: 60)  // only an immediate write lands in time
        s.shareScope = .oneApp  // shares less: the task stops
        #expect(s.stoppedForSettings)
        let deadline = Date().addingTimeInterval(5)
        while w.list.isEmpty && Date() < deadline { try? await Task.sleep(nanoseconds: 20_000_000) }
        #expect(w.list.last?.first?.state == "stopped")
        #expect(w.list.last?.first?.ending?.reason == AppState.stoppedForChange)
        s.session = nil
    }

    @Test func theStoppedNoteGoesWithTheNextTaskOrDismiss() {
        let rig = Rig("settings-stopped-note")
        defer { rig.tearDown() }
        let s = running(rig)
        s.shareScope = .oneApp
        #expect(s.stoppedForSettings)
        action("Dismiss", of: notice("settings", in: s))?.perform()
        #expect(!s.stoppedForSettings)
        s.stoppedForSettings = true
        s.ask("open Notes")
        #expect(!s.stoppedForSettings)
        s.session = nil
    }

    @Test func stopTaskInSettingsStopsTheTask() {
        let rig = Rig("settings-stop")
        defer { rig.tearDown() }
        let s = running(rig)
        s.confirmRisky.toggle()
        let row = PrivacySettings(state: s).waitingNotice
        #expect(row?.text == "Applies after this task.")
        s.pendingText = [PendingText(text: "next")]
        row?.actions.first?.perform()  // Stop Task: the brain ends the task, and its update applies the change
        #expect(s.pendingText.isEmpty)
        s.session = nil
    }
}

// MARK: - A new task clears the last answer

@MainActor
@Suite struct AnswerClearsOnNextTaskTests {
    @Test func aNewTaskClearsTheAnswerOfTheOneBefore() {
        let rig = Rig("answer-next-task")
        defer { rig.tearDown() }
        let s = rig.state()
        s.taskUpdated(TaskUpdated(taskID: "1", state: "active", title: "How do I make this look warmer?", origin: "user"))
        s.showAnswer("Drag Temperature to the right.")
        s.taskUpdated(TaskUpdated(taskID: "1", state: "done", title: "How do I make this look warmer?", origin: "user"))
        #expect(s.answer == "Drag Temperature to the right.")  // stays while nothing new runs
        s.taskUpdated(TaskUpdated(taskID: "2", state: "active", title: "Actually, you do it.", origin: "user"))
        #expect(s.answer == nil)
    }

    @Test func aTasksOwnProgressNeverClearsItsAnswer() {
        let rig = Rig("answer-same-task")
        defer { rig.tearDown() }
        let s = rig.state()
        s.taskUpdated(TaskUpdated(taskID: "3", state: "active", title: "What is this?", origin: "user"))
        s.showAnswer("The National Pantheon.")
        s.taskUpdated(TaskUpdated(taskID: "3", state: "active", title: "What is this?", origin: "user"))
        #expect(s.answer == "The National Pantheon.")
    }
}
