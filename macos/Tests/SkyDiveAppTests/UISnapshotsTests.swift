import AppKit
import SkyDiveCore
import SkyDiveDesktop
import SwiftUI
import Testing
@testable import SkyDiveApp

// UI snapshots for design review: every main screen to PNG, light and dark,
// at its real size (2x pixels), with sample state.
//
//   SKYDIVE_SNAPSHOT_DIR=/path scripts/test.sh --filter UISnapshots
//   scripts/snapshots.sh /path
//
// Without SKYDIVE_SNAPSHOT_DIR the test returns at once, so CI is unaffected.
// Nothing real is read or written: settings live in a throwaway suite, keys
// come from a stub (no Keychain read), history and routines are off, memory
// sits in a temporary folder, and no brain, CLI or microphone is started.

@MainActor
@Suite(.serialized) struct UISnapshots {
    @Test func renderEveryScreen() throws {
        guard let path = ProcessInfo.processInfo.environment["SKYDIVE_SNAPSHOT_DIR"], !path.isEmpty else { return }
        let out = URL(fileURLWithPath: path)
        try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
        let harness = try SnapshotHarness(out: out)
        defer { harness.tearDown() }
        harness.renderAll()
        #expect(harness.failures.isEmpty, "not rendered: \(harness.failures)")
        print("UISnapshots: wrote \(harness.written.count) PNGs to \(out.path)")
    }
}

/// Login item that is never registered.
private final class FakeLoginItem: LoginItemService {
    var state: LoginItemState = .off
    func register() throws { state = .on }
    func unregister() throws { state = .off }
}

/// Microphones with made-up names (never this Mac's devices).
private struct FakeMicrophones: AudioInputListing {
    func inputDevices() -> [AudioInputDevice] {
        [AudioInputDevice(id: 1, uid: "builtin", name: "MacBook Pro Microphone"), AudioInputDevice(id: 2, uid: "usb", name: "USB Audio Device")]
    }
}

@MainActor
final class SnapshotHarness {
    let out: URL
    let suite = "ai.skydive.app.ui-snapshots"
    let store: UserDefaults
    let memoryDir: URL
    let before: (UserDefaults, Bool, String)
    var written: [String] = []
    var failures: [String] = []

    init(out: URL) throws {
        self.out = out
        guard let store = UserDefaults(suiteName: suite) else { throw CocoaError(.featureUnsupported) }
        store.removePersistentDomain(forName: suite)
        self.store = store
        memoryDir = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-ui-snapshots-\(UUID().uuidString)")
        before = (AppState.store, HistoryStore.enabled, KeychainStore.service)
        AppState.store = store
        HistoryStore.enabled = false  // no history.json or routines read
        KeychainStore.service = "ai.skydive.ui-snapshots"  // never the real keys
        _ = NSApplication.shared
    }

    func tearDown() {
        (AppState.store, HistoryStore.enabled, KeychainStore.service) = before
        store.removePersistentDomain(forName: suite)
        try? FileManager.default.removeItem(at: memoryDir)
        NSApplication.shared.appearance = nil
    }

    // MARK: - Sample state

    /// A fresh isolated state: connected, a running task with steps, and
    /// history with finished, stopped and failed tasks.
    func state(_ setup: (AppState) -> Void = { _ in }) -> AppState {
        store.removePersistentDomain(forName: suite)
        let s = AppState(store: store, memory: MemoryStore(directory: memoryDir), loginItem: LaunchAtLogin(service: FakeLoginItem()),
                         microphones: FakeMicrophones())
        s.agentAccounts = OnboardingRender.accounts([.codex, .claude])  // no CLI runs
        s.systemHoldsShortcut = { _ in false }  // the same shots on every Mac
        s.onboarded = true
        s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
        _ = Shots.sample(s)
        s.tasks.insert(Self.failedTask(), at: 2)
        setup(s)
        return s
    }

    static func failedTask() -> TaskRecord {
        let start = Date().addingTimeInterval(-3_600)
        var t = TaskRecord(id: "f1", title: "Send the weekly report to Anna", state: "stopped", started: start,
                           ended: start.addingTimeInterval(18.4), mode: "background")
        t.steps = [
            Step(id: "f1", line: "click 120 64", text: "Opened Mail", status: .done, see: 110, send: 40, think: 480, act: 60, app: 220, check: 90),
            Step(id: "f2", line: "click 530 62", text: "Clicked New Message", status: .done, see: 90, send: 40, think: 520, act: 50, app: 180, check: 80),
            Step(id: "f3", line: "click 640 410", text: "Could not find the Attach button", status: .failed, ok: false,
                 see: 100, send: 40, think: 900, act: 0, app: 0, check: 120),
        ]
        t.ending = TaskEnding(status: "stuck", reason: "The Attach button was not on screen after two tries.")
        let json = #"""
        {"request": "Send the weekly report to Anna", "mode": "background", "planner": "openai:gpt-6-luna", "status": "stuck",
         "reason": "The Attach button was not on screen after two tries.", "turns": 3, "commands": 3,
         "lines": [{"turn": 1, "line": "click 120 64", "verdict": "allow", "result": "ok"},
                   {"turn": 2, "line": "click 530 62", "verdict": "allow", "result": "ok"},
                   {"turn": 3, "line": "click 640 410", "verdict": "allow", "result": "failed"}],
         "lines_left_out": 0, "confirmations": {"asked": 0, "approved": 0},
         "done_check": {"p": 0.08, "threshold": 0.5, "expected": "Report sent"},
         "evidence": ["no element named 'Attach' in Mail"]}
        """#
        t.receipt = try? JSONDecoder().decode(Receipt.self, from: Data(json.utf8))
        return t
    }

    // MARK: - Screens

    func renderAll() {
        for dark in [false, true] {
            popovers(dark)
            translated(dark)
            settings(dark)
            history(dark)
            onboarding(dark)
            companion(dark)
        }
    }

    func popovers(_ dark: Bool) {
        let shapes: [(String, (AppState) -> Void)] = [
            ("popover-connected", { _ in }),
            ("popover-idle", { s in
                s.label = .idle
                s.tasks.removeAll { $0.state == "active" }
            }),
            ("popover-answer", { s in
                s.label = .idle
                s.tasks.removeAll { $0.state == "active" }
                s.answer = "Your next meeting is Design review at 3 pm with Sam and Jev, in the Kitehouse room."
            }),
            ("popover-not-connected", { s in
                s.status = .unreachable("refused")
                s.label = .idle
                s.brainNote = BrainLaunch.explain(logTail: "OSError: [Errno 48] Address already in use", port: 8787)
                s.tasks.removeAll { $0.state == "active" }
            }),
            ("popover-demo-model", { s in
                s.provider = "Demo"
                s.model = "demo"
                s.status = .off
                s.tasks = []
                s.chatgptSignIn = .chatgpt
                s.keyIsSaved = { _ in false }
            }),
            ("popover-problem", { s in  // two notices: the slot shows one, with "+1"
                s.label = .idle
                s.tasks.removeAll { $0.state == "active" }
                s.lastProblem = "Mail did not answer in time. The Send button was not clicked."
                s.updateNote = "SkyDive 1.4 is available."
            }),
            ("popover-takeover", { s in  // the safety warning stays pinned above the slot
                s.session = ClientSession(config: SessionConfig())  // never started
                s.takeoverNote = ClientSession.takeoverOffNote(mode: .background)  // the real words
                s.lastProblem = "The brain stopped answering."
            }),
            ("popover-settings-stopped", { s in  // a safer setting stopped the running task
                s.label = .idle
                s.tasks.removeAll { $0.state == "active" }
                s.stoppedForSettings = true
            }),
            ("popover-confirm", { s in  // a pending confirmation: Allow and Cancel under the running task
                s.overlay.model.requestConfirm(id: "shot", summary: "Press Search", countdown: 8)
            }),
            ("popover-queue", { s in  // a queued request, a watch and Live listening
                s.tasks.insert(TaskRecord(id: "10", run: "shots/10", title: "Book the hotel in Lisbon", state: "queued",
                                          started: Date(), mode: "background"), at: 0)
                s.watches = [WatchUpdated(watchID: "w1", condition: "when the build finishes", state: "watching")]
                s.live = true
            }),
            ("popover-dry-run", { s in  // a dry run planned "open Chrome": Run in Background, Dry Run in the field
                s.mode = .dryRun
                s.label = .idle
                s.tasks.removeAll { $0.state == "active" }
                var t = TaskRecord(id: "11", run: "shots/11", title: "open Chrome", state: "done", started: Date(), ended: Date(),
                                   mode: "dry-run", ending: TaskEnding(status: "done", reason: "Dry Run, nothing was done"),
                                   origin: "user")
                t.steps = [Step(id: "c11", line: #"open "Google Chrome""#, text: "Opened Google Chrome", status: .done)]
                s.tasks.insert(t, at: 0)
            }),
            ("popover-up-next-paused", { s in  // Up Next after a restart: one paused (P-30), one waiting
                s.tasks.insert(TaskRecord(id: "12", run: "shots/12", title: "Book the hotel in Lisbon", state: "queued",
                                          started: Date(), mode: "background"), at: 0)
                var paused = TaskRecord(id: "13", run: "shots/13", title: "Reply to Sam about the Thursday design review and attach the deck",
                                        state: "queued", started: Date(), mode: "background")
                paused.paused = true
                s.tasks.insert(paused, at: 0)
            }),
            ("popover-long", { s in  // long titles, steps, app name and confirm summary
                s.captureMode = .app
                s.privateApp = "Microsoft Remote Desktop Connection"
                if let i = s.tasks.firstIndex(where: { $0.state == "active" }) {
                    s.tasks[i].title = "Find every invoice from Kitehouse Studio in Mail and save them as PDFs in the Accounts folder"
                    s.tasks[i].steps.append(Step(id: "long", line: "click 1 1", text: "Clicked “Export all selected messages as PDF documents”",
                                                 status: .done))
                }
                s.overlay.model.requestConfirm(id: "shot", summary: "Send the message to everyone on the Design team list", countdown: 8)
                s.tasks.insert(TaskRecord(id: "14", run: "shots/14", title: "Archive every newsletter older than a week in the Promotions folder",
                                          state: "queued", started: Date(), mode: "background"), at: 0)
            }),
        ]
        for (name, setup) in shapes {
            let s = state(setup)
            let view = PopoverView(state: s)
                .background(P.surface)
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.popover))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.popover).stroke(P.hairline, lineWidth: 0.5))
            render(view, name, dark)
        }
    }

    /// The popover in Spanish and French (the translated views), with a
    /// request in that language: running, Up Next, Watching, an answer.
    func translated(_ dark: Bool) {
        let before = Strings.current
        defer { Strings.current = before }
        let samples: [(String, String, String, String)] = [
            ("es", "Reserva el hotel en Lisboa para el próximo jueves", "cuando termine la compilación",
             "Tu próxima reunión es la revisión de diseño a las 15:00 con Sam y Jev."),
            ("fr", "Réserve l’hôtel à Lisbonne pour jeudi prochain", "quand la compilation sera terminée",
             "Ta prochaine réunion est la revue de design à 15 h avec Sam et Jev."),
        ]
        for (lang, request, watch, answer) in samples {
            Strings.current = lang
            let s = state { s in
                var paused = TaskRecord(id: "20", run: "shots/20", title: request, state: "queued", started: Date(), mode: "background")
                paused.paused = true
                s.tasks.insert(paused, at: 0)
                s.watches = [WatchUpdated(watchID: "w1", condition: watch, state: "watching")]
                s.answer = answer
                s.live = true
            }
            let view = PopoverView(state: s)
                .background(P.surface)
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.popover))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.popover).stroke(P.hairline, lineWidth: 0.5))
            render(view, "popover-\(lang)", dark)
        }
    }

    /// The Settings window as the app shows it (toolbar tabs), one shot per
    /// tab; `-open` shots expand the collapsed groups and turn on spoken
    /// replies; the sheets render on their own.
    func settings(_ dark: Bool) {
        SettingsView.uncapped = true  // every row in the shot, not just what fits a small screen
        defer { SettingsView.uncapped = false }
        var speech = SpeechInstall()  // one model downloaded, one downloading, the rest not
        for m in LocalSpeechModel.all { speech.status(line: "\(m.id) \(m.id == "whisper:small" ? "ready" : "missing")") }
        if speech.begin(LocalSpeechModel.defaultID) { speech.install(line: "progress 0.42") }
        for tab in SettingsTab.allCases {
            for open in [false, true] where !open || tab != .privacy {
                let s = state { s in
                    s.settingsTab = tab
                    s.keyIsSaved = { $0 == "OPENAI_API_KEY" }  // the selected provider's key is saved
                    s.brainTuning = BrainTuning(neverTouch: ["1Password", "com.example.bank"])
                    if open { s.voiceOn = true }
                }
                let controller = SettingsTabController(state: s, snapshot: true, expanded: open, speechPreview: speech)
                renderController(controller, "settings-\(tab.rawValue)\(open ? "-open" : "")", dark, .settings)
            }
        }
        // Share changed while a task runs: it applies after the task.
        let waiting = state { s in
            s.settingsTab = .privacy
            s.settingsWaitForTask = true
        }
        renderController(SettingsTabController(state: waiting, snapshot: true, expanded: false, speechPreview: speech),
                         "settings-privacy-waiting", dark, .settings)
        let stopped = state { s in  // a safer Share stopped the task
            s.settingsTab = .privacy
            s.stoppedForSettings = true
        }
        renderController(SettingsTabController(state: stopped, snapshot: true, expanded: false, speechPreview: speech),
                         "settings-privacy-stopped", dark, .settings)
        // A second model picked while the first downloads: it waits its turn.
        let queued = SpeechModels(preview: speech, queued: "whisper:turbo")
        render(Form { Section { SpeechModelPicker(state: state(), models: queued) } }.formStyle(.grouped).sheetFrame(width: 500),
               "settings-voice-queued", dark)
        let keys = state { s in s.keyIsSaved = { $0 == "OPENAI_API_KEY" || $0 == "ANTHROPIC_API_KEY" } }
        render(APIKeysSheet(state: keys), "settings-sheet-keys", dark)
        let replacing = state { s in s.keyIsSaved = { $0 == "OPENAI_API_KEY" } }  // Replace clicked: the field, Save and Cancel
        render(Form { Section { KeyField(state: replacing, account: "OPENAI_API_KEY", hint: "platform.openai.com/api-keys", replacing: true) } }
                   .formStyle(.grouped).sheetFrame(width: 500),
               "settings-key-replacing", dark)
        render(MemorySheet(state: state()), "settings-sheet-memory", dark)
        render(AppNotesSheet(state: state(), notes: AppNotesModel()), "settings-sheet-notes", dark)
        render(DisclosureView(state: state { s in s.consent = Disclosure.Consent() }), "disclosure", dark, .window(title: "SkyDive", fullSize: false))
    }

    func history(_ dark: Bool) {
        let s = state()
        render(HistoryView(state: s, selection: "8"), "history", dark, .window())
        render(HistoryView(state: s, selection: "8", timingOpen: true), "history-timing", dark, .window())
        render(HistoryView(state: s, selection: "f1"), "history-failed", dark, .window())
        render(HistoryView(state: state { $0.tasks = [] }), "history-empty", dark, .window())
        render(HistoryView(state: routinesState(), tab: .routines), "history-routines", dark, .window())
        let r = routinesState()
        r.routines.clearNote()  // picking the suggestion drops the "Scheduled …" note
        render(HistoryView(state: r, tab: .routines, routine: r.routines.candidates.first.map { .suggested($0.id) }),
               "history-routines-suggested", dark, .window())
        render(HistoryView(state: state(), tab: .routines), "history-routines-empty", dark, .window())
        render(ReceiptView(task: Self.failedTask()), "receipt-failed", dark)  // a sheet over History
        render(ReceiptView(task: Self.failedTask(),
                           problem: ReceiptMenuItems.failure(NSError(domain: NSCocoaErrorDomain, code: NSFileWriteNoPermissionError))),
               "receipt-save-failed", dark)
        // P-25: the before picture kept, the after one not (a password field), from a temporary folder.
        let pics = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-snapshot-pictures-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: pics, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: pics) }
        let stem = "20261223-140501-0123456789ab"
        try? Self.samplePicture().write(to: pics.appendingPathComponent("\(stem)-before.jpg"))
        var shot = Self.failedTask()
        shot.receipt?.pictures = ReceiptPictures(before: "\(stem)-before.jpg", after: nil,
                                                 not_kept: .init(after: "a password field may be on screen"))
        render(ReceiptView(task: shot, picturesFolder: pics), "receipt-pictures", dark)
        // Both pictures kept, on a task that landed.
        try? Self.samplePicture().write(to: pics.appendingPathComponent("\(stem)-after.jpg"))
        var landed = shot
        landed.ending = TaskEnding(status: "done", reason: "Sent the report to Anna.")
        landed.receipt?.pictures = ReceiptPictures(before: "\(stem)-before.jpg", after: "\(stem)-after.jpg", not_kept: nil)
        render(ReceiptView(task: landed, picturesFolder: pics), "receipt-pictures-both", dark)
        // A long title and reason, in History.
        let long = state { s in
            if let i = s.tasks.firstIndex(where: { $0.id == "f1" }) {
                s.tasks[i].title = "Send the weekly report to Anna, Sam and everyone on the Design team list before the Friday review"
            }
        }
        render(HistoryView(state: long, selection: "f1"), "history-long", dark, .window())
    }

    /// A window-like picture for the receipt shot: a title bar and two panes.
    static func samplePicture() -> Data {
        let w = 640, h = 400
        let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
        ctx.setFillColor(CGColor(gray: 0.96, alpha: 1)); ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
        ctx.setFillColor(CGColor(gray: 0.85, alpha: 1)); ctx.fill(CGRect(x: 0, y: h - 36, width: w, height: 36))
        ctx.setFillColor(CGColor(red: 0.85, green: 0.9, blue: 0.97, alpha: 1)); ctx.fill(CGRect(x: 0, y: 0, width: 180, height: h - 36))
        ctx.setFillColor(CGColor(red: 0.04, green: 0.48, blue: 0.53, alpha: 1)); ctx.fill(CGRect(x: 220, y: h - 90, width: 200, height: 26))
        let rep = NSBitmapImageRep(cgImage: ctx.makeImage()!)
        return rep.representation(using: .jpeg, properties: [.compressionFactor: 0.7])!
    }

    /// Two saved routines (one scheduled) and a suggestion; the brain has them.
    func routinesState() -> AppState {
        let s = state()
        let m = s.routines
        func offer(_ title: String, _ plan: RoutinePlan) {
            var t = TaskUpdated(taskID: UUID().uuidString, state: "done", title: title)
            t.routine = plan
            m.offer(t)
        }
        offer("Archive read newsletters", RoutinePlan(request: "archive read newsletters", target: "Mail", steps: [
            RoutineStep(action: "press", role: "AXButton", label: "Newsletters"),
            RoutineStep(action: "press", role: "AXButton", label: "Archive"),
        ]))
        offer("Export this week's timesheet", RoutinePlan(request: "export this week's timesheet", target: "Numbers", steps: [
            RoutineStep(action: "press", role: "AXMenuItem", label: "File"),
            RoutineStep(action: "press", role: "AXMenuItem", label: "Export To"),
            RoutineStep(action: "press", role: "AXButton", label: "PDF…"),
            RoutineStep(action: "press", role: "AXButton", label: "Save"),
        ]))
        for c in m.candidates { m.save(c, name: RoutinesModel.suggestedName(c)) }
        m.addSchedule(routine: "Export this week's timesheet", hour: 17, minute: 30, weekdays: [6])
        offer("Rename screenshots by date", RoutinePlan(request: "rename screenshots by date", target: "Finder", steps: [
            RoutineStep(action: "press", role: "AXMenuItem", label: "Rename…"),
            RoutineStep(action: "type", role: "AXTextField"),
        ]))
        m.connected(accepts: true)
        return s
    }

    func onboarding(_ dark: Bool) {
        for shot in OnboardingRender.shots {
            let s = state()
            OnboardingRender.reset(s)
            shot.setup(s)
            render(OnboardingRender.view(shot, s), "onboarding-\(shot.name)", dark, .window())
        }
    }

    func companion(_ dark: Bool) {
        let t = 100.0  // a fixed clock: every frame is the same
        let scenes: [(String, BuddyState, String, BuddyModel.Bubble?, Bool)] = [
            ("idle", .idle, "", nil, false),
            ("listening", .listening, "Listening", .init(text: "search for Je", style: .transcript, start: t - 1), false),
            ("thinking", .thinking, "Thinking", .init(text: "search for Jev", style: .say, start: t - 2), false),
            ("working", .working, "Typing in Search", nil, false),
            ("waiting", .waiting, "", nil, true),
            ("paused", .paused, "Paused", nil, false),
            ("error", .error, "Can't find Search", nil, false),
            ("done", .done, "Done", nil, false),
        ]
        for (name, st, label, bubble, confirm) in scenes {
            render(CompanionScene(state: st, label: label, bubble: bubble, confirm: confirm, time: t), "companion-\(name)", dark)
        }
        render(BuddySheetView(), "companion-states", dark)
        render(CardSheetView(), "companion-cards", dark)
    }

    // MARK: - Rendering

    /// Names to render: SKYDIVE_SNAPSHOT_ONLY=popover,settings-voice keeps
    /// the shots whose name contains one of the words (all when unset).
    let only: [String] = (ProcessInfo.processInfo.environment["SKYDIVE_SNAPSHOT_ONLY"] ?? "")
        .split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }

    /// Hosts `view` the way the app does (an NSHostingController sizing its
    /// window) in a window far off every screen, forces the appearance, lets
    /// SwiftUI lay out, and writes a PNG. The window server draws the
    /// picture, so sidebars, materials and selections look as on screen;
    /// SkyDive may capture its own windows without Screen Recording.
    /// How the screen sits on the desktop. `.window` mirrors AppWindows.make;
    /// `.plain` is a borderless surface (popover, sheet, companion).
    /// `.settings` is the Settings window (toolbar tabs, AppWindows.make("settings")).
    enum Chrome { case plain, window(title: String? = nil, fullSize: Bool = true), settings }

    func render<V: View>(_ view: V, _ name: String, _ dark: Bool, _ chrome: Chrome = .plain) {
        guard only.isEmpty || only.contains(where: { name.contains($0) }) else { return }
        renderController(NSHostingController(rootView: view.environment(\.uiSnapshot, true)), name, dark, chrome)
    }

    func renderController(_ controller: NSViewController, _ name: String, _ dark: Bool, _ chrome: Chrome = .plain) {
        guard only.isEmpty || only.contains(where: { name.contains($0) }) else { return }
        let file = "\(name)-\(dark ? "dark" : "light").png"
        let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        NSApplication.shared.appearance = appearance
        let w = OffscreenWindow(contentViewController: controller)
        w.isReleasedWhenClosed = false
        w.appearance = appearance
        if case .settings = chrome {
            SettingsTabs.style(w)
        } else if case .window(let title, let fullSize) = chrome {
            w.styleMask = fullSize ? [.titled, .closable, .miniaturizable, .fullSizeContentView] : [.titled, .closable, .miniaturizable]
            w.title = title ?? "SkyDive"
            w.titlebarAppearsTransparent = fullSize
            w.titleVisibility = title == nil ? .hidden : .visible
        } else {
            w.styleMask = [.borderless]
            w.isOpaque = false
            w.backgroundColor = .clear
            w.hasShadow = false
        }
        w.setFrameOrigin(OffscreenWindow.origin)
        w.orderFrontRegardless()
        defer {
            w.orderOut(nil)
            w.contentViewController = nil
            w.close()
        }
        for _ in 0..<5 {
            w.contentView?.layoutSubtreeIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.06))
        }
        (controller as? SettingsTabController)?.fitWindow(animated: false)
        w.contentView?.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.06))
        guard w.frame.width >= 10, w.frame.height >= 10, !w.frame.intersects(NSScreen.screens.reduce(.null) { $0.union($1.frame) }) else {
            failures.append("\(file): window \(w.frame) is empty or on screen")
            return
        }
        guard let image = Self.windowImage(w) ?? Self.cachedImage(w) else {
            failures.append("\(file): no image")
            return
        }
        let url = out.appendingPathComponent(file)
        guard let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]), (try? png.write(to: url)) != nil else {
            failures.append("\(file): not written")
            return
        }
        written.append(url.path)
    }

    /// The window as the window server composites it (this process's own
    /// window only). CGWindowListCreateImage is looked up at run time: the
    /// SDK marks it obsolete from macOS 15, and it still captures a
    /// process's own windows.
    static func windowImage(_ w: NSWindow) -> CGImage? {
        typealias Create = @convention(c) (CGRect, UInt32, UInt32, UInt32) -> Unmanaged<CGImage>?
        guard let sym = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGWindowListCreateImage") else { return nil }  // RTLD_DEFAULT
        let create = unsafeBitCast(sym, to: Create.self)
        let options = CGWindowImageOption([.boundsIgnoreFraming, .bestResolution]).rawValue
        return create(.null, CGWindowListOption.optionIncludingWindow.rawValue, CGWindowID(w.windowNumber), options)?.takeRetainedValue()
    }

    /// Fallback: AppKit's own drawing of the window at 2x (no materials).
    static func cachedImage(_ w: NSWindow) -> CGImage? {
        guard let view = w.contentView?.superview ?? w.contentView else { return nil }
        let b = view.bounds
        guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(b.width * 2), pixelsHigh: Int(b.height * 2),
                                         bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                         colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
        rep.size = b.size
        w.appearance?.performAsCurrentDrawingAppearance { view.cacheDisplay(in: b, to: rep) }
        return rep.cgImage
    }
}

/// A window AppKit never moves back onto a screen, so a snapshot never
/// shows up on the display (titled windows are otherwise pulled on screen).
final class OffscreenWindow: NSWindow {
    static let origin = NSPoint(x: -40_000, y: -40_000)
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}

/// The companion over the demo stage at a fixed clock: body, pill or
/// confirmation, and bubble, placed as the overlay places them.
struct CompanionScene: View {
    let state: BuddyState
    let label: String
    let bubble: BuddyModel.Bubble?
    let confirm: Bool
    let time: Double

    var body: some View {
        let tip = CGPoint(x: 330, y: 150)
        let center = CGPoint(x: tip.x + Theme.Buddy.tipToCenter.width, y: tip.y + Theme.Buddy.tipToCenter.height)
        ZStack(alignment: .topLeading) {
            DemoStageView(card: {
                let c = DemoCard()
                if state == .working || state == .waiting || state == .done { c.query = "Jev" }
                if state == .done { c.result = "1 result: Jev Lindqvist" }
                return c
            }())
            if state == .working {
                Canvas { ctx, _ in
                    for i in 0..<10 {
                        let k = Double(i) / 10
                        let p = CGPoint(x: tip.x - 150 * (1 - k), y: tip.y + 10 * (1 - k))
                        let d = 3 + 4 * k
                        ctx.fill(Path(ellipseIn: CGRect(x: p.x - d / 2, y: p.y - d / 2, width: d, height: d)),
                                 with: .color(Theme.Palette.accent.opacity(0.15 + 0.5 * k)))
                    }
                }
            }
            BuddyView(state: state, micLevel: state == .listening ? 0.6 : 0, time: time, breath: 0.5)
                .position(x: tip.x - 3 + 14, y: tip.y - 3 + 14)
            if let bubble {  // flips left near the edge, as on a real screen
                let place = SpeechBubble.placement(center: center, width: 600)
                SpeechBubble(bubble: bubble, time: time, tailOnLeft: !place.flipped)
                    .frame(width: SpeechBubble.frame.width, height: SpeechBubble.frame.height,
                           alignment: place.flipped ? .trailing : .leading)
                    .position(place.center)
            }
            Group {
                if confirm {
                    ConfirmPill(summary: "Press Search", remaining: 2.2, total: 3, onApprove: {}, onCancel: {})
                } else if state != .idle && !label.isEmpty {
                    LabelPill(state: state, text: label, time: time, onStop: {})
                }
            }
            .frame(width: 600, height: 60)
            .position(x: center.x, y: center.y + Theme.Buddy.pillGap + 15)
        }
        .frame(width: 600, height: 360)
        .clipped()
    }
}
