import AppKit
import SkyDiveCore
import SkyDiveDesktop
import SwiftUI
import Testing
@testable import SkyDiveApp

// VoiceOver labels and keyboard paths on the popover, History, the receipt,
// the consent window and Settings > Agent. Onboarding has its own suite
// (OnboardingAccessibilityTests).
//
// SwiftUI builds its AppKit accessibility tree only for a connected client,
// so a test sees none. Instead the views set their labels through `axControl`
// and `axText`, which record what they set while the real body runs; each
// screen is laid out once in an off-screen window and the record checked.

@MainActor
private func a11yState(_ suite: String) -> AppState {
    KeychainStore.service = "ai.skydive.a11y-tests"  // never the real keys
    let store = UserDefaults(suiteName: suite)!  // never the real settings
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store)
    s.keyIsSaved = { _ in true }
    s.chatgptSignIn = .missing
    s.agentAccounts = [.codex: .missing, .claude: .missing, .antigravity: .missing]  // no CLI runs
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    _ = Shots.sample(s)
    var failed = TaskRecord(id: "f1", title: "Send the weekly report to Anna", state: "stopped",
                            started: Date().addingTimeInterval(-3_600), ended: Date().addingTimeInterval(-3_580), mode: "background")
    failed.steps = [Step(id: "f1", line: "click 640 410", text: "Could not find Attach", status: .failed, ok: false)]
    s.tasks.insert(failed, at: 2)
    return s
}

/// Lays `view` out in an off-screen window and returns what it gave VoiceOver.
@MainActor
private func spokenEntries<V: View>(_ view: V, size: CGSize? = nil) async -> [AccessibilityLog.Entry] {
    try? await Task.sleep(nanoseconds: 2_000_000)  // let other suites waiting on the main actor run
    _ = NSApplication.shared
    AccessibilityLog.entries = []
    AccessibilityLog.recording = true
    defer { AccessibilityLog.recording = false }
    let host = NSHostingController(rootView: view.environment(\.uiSnapshot, true))
    let w = OffscreenWindow(contentViewController: host)
    w.isReleasedWhenClosed = false
    if let size { w.setContentSize(size) }
    w.setFrameOrigin(OffscreenWindow.origin)
    w.orderFrontRegardless()
    w.contentView?.layoutSubtreeIfNeeded()
    w.displayIfNeeded()
    // Lists build their rows on the next pass.
    for _ in 0..<3 {
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        w.contentView?.layoutSubtreeIfNeeded()
        w.displayIfNeeded()
    }
    let entries = AccessibilityLog.entries
    w.orderOut(nil)
    w.contentViewController = nil
    return entries
}

/// No control may be unlabelled or read as an SF Symbol name ("xmark", "ellipsis.circle").
private func expectReadable(_ entries: [AccessibilityLog.Entry], _ screen: String) {
    #expect(entries.contains { $0.control }, "\(screen): no controls recorded")
    let symbolName = try! NSRegularExpression(pattern: #"^[a-z]+(\.[a-z0-9]+)+$|^(xmark|ellipsis|checkmark|circle)$"#)
    for e in entries {
        #expect(!e.label.trimmingCharacters(in: .whitespaces).isEmpty, "\(screen): an element with no label")
        let range = NSRange(e.label.startIndex..., in: e.label)
        #expect(symbolName.firstMatch(in: e.label, range: range) == nil, "\(screen): \"\(e.label)\" is a symbol name")
    }
}

private func labels(_ entries: [AccessibilityLog.Entry]) -> [String] { entries.map(\.label) }

@MainActor
@Suite(.serialized) struct AppAccessibilityTests {
    @Test func thePopoverLabelsEveryControlAndSaysStatusInWords() async {
        let s = a11yState("ai.skydive.tests.a11y.popover")
        s.tasks.insert(TaskRecord(id: "q1", run: "shots/q1", title: "Book the hotel in Lisbon", state: "queued",
                                  started: Date(), mode: "background"), at: 0)
        var paused = TaskRecord(id: "q2", run: "shots/q2", title: "Reply to Anna", state: "queued", started: Date(),
                                mode: "background")
        paused.paused = true
        s.tasks.insert(paused, at: 0)
        s.watches = [WatchUpdated(watchID: "w1", condition: "when the build finishes", state: "watching")]
        let entries = await spokenEntries(PopoverView(state: s))
        expectReadable(entries, "popover")
        // P-30: a paused request says so, and offers to start it.
        #expect(labels(entries).contains("Start “Reply to Anna” now"))
        #expect(!labels(entries).contains("Start “Book the hotel in Lisbon” now"))  // it runs in turn
        #expect(entries.contains { $0.label == "Reply to Anna" && $0.value == "paused: waits for you to start it" })
        let all = labels(entries)
        for want in ["Ask SkyDive", "Talk", "Stop task", "Mode", "More", "Show All in History"] {
            #expect(all.contains(want), "popover: nothing labelled \"\(want)\"")
        }
        #expect(entries.first { $0.label == "Talk" }?.hint?.contains("from any app") == true)
        #expect(all.contains("Remove “Book the hotel in Lisbon” from Up Next"))
        #expect(all.contains("Stop watching for “when the build finishes”"))
        // A step's glyph and a recent task's tick or cross are said in words.
        #expect(entries.contains { $0.label == "Press Search" && $0.value == "waiting for you" })
        #expect(entries.contains { $0.label == "Clicked the search field" && $0.value == "done" })
        #expect(entries.contains { $0.label == "Send the weekly report to Anna" && $0.value?.hasPrefix("did not finish") == true })
        #expect(entries.contains { $0.label == "Rename the Q4 deck in Finder" && $0.value?.hasPrefix("done, 2 hours ago") == true })
        #expect(entries.contains { $0.label == "Running for 6 seconds" || $0.label.hasPrefix("Running for") })
    }

    @Test func aPendingConfirmationCanBeAnsweredFromThePopover() async {
        let s = a11yState("ai.skydive.tests.a11y.confirm")
        let model = s.overlay.model
        var answers: [(String, Bool)] = []
        model.onConfirm = { answers.append(($0, $1)) }
        // Nothing pending: no Allow anywhere.
        var entries = await spokenEntries(PopoverView(state: s))
        #expect(!labels(entries).contains("Allow"))
        model.requestConfirm(id: "c1", summary: "Press Search", countdown: 8)
        entries = await spokenEntries(PopoverView(state: s))
        let all = labels(entries)
        #expect(all.contains("SkyDive asks to press search"))
        #expect(entries.first { $0.label == "SkyDive asks to press search" }?.value?.hasSuffix("seconds to decide") == true)
        #expect(all.contains("Allow") && all.contains("Cancel"))
        #expect(entries.first { $0.label == "Cancel" }?.hint == "SkyDive does not press search")
        // The buttons answer the same pending request the pill does, once.
        model.answerConfirm(false)
        #expect(answers.count == 1 && answers.first?.0 == "c1" && answers.first?.1 == false)
        #expect(model.confirm == nil)
    }

    @Test func historyRowsSayHowEachTaskEnded() async {
        let s = a11yState("ai.skydive.tests.a11y.history")
        let entries = await spokenEntries(HistoryView(state: s, selection: "8"), size: HistoryView.size)
        expectReadable(entries, "history")
        let all = labels(entries)
        for want in ["Replay as Dry Run", "Share", "Show"] {
            #expect(all.contains(want), "history: nothing labelled \"\(want)\"")
        }
        #expect(entries.first { $0.label == "Replay as Dry Run" }?.hint?.contains("clicks nothing") == true)
        #expect(entries.contains { $0.label == "Find Jev in Directory" && $0.value?.hasPrefix("done") == true })
        #expect(entries.contains { $0.label == "Send the weekly report to Anna" && $0.value?.hasPrefix("failed") == true })
    }

    @Test func theReceiptReadsEachStepWithItsOutcome() async {
        let s = a11yState("ai.skydive.tests.a11y.receipt")
        guard let task = s.tasks.first(where: { $0.id == "f1" }) else { Issue.record("no sample task"); return }
        let entries = await spokenEntries(ReceiptView(task: task))
        expectReadable(entries, "receipt")
        #expect(entries.contains { $0.label == "Step 1, Could not find Attach" && $0.value?.hasPrefix("failed") == true })
        #expect(labels(entries).contains("Export"))
    }

    /// P-25: each receipt picture is named for VoiceOver, and says when it
    /// is missing, damaged or was not kept. A receipt without pictures has none.
    @Test func theReceiptNamesItsPictures() async throws {
        let stem = "20261223-140501-0123456789ab"
        let d = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-a11y-pictures-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: d) }
        try receiptTestJPEGForApp().write(to: d.appendingPathComponent("\(stem)-before.jpg"))
        let task = try receiptTask(pictures: #"{"before": "\#(stem)-before.jpg", "after": "\#(stem)-after.jpg"}"#)
        var entries = await spokenEntries(ReceiptView(task: task, picturesFolder: d))
        expectReadable(entries, "receipt with pictures")
        #expect(entries.contains { $0.label == "Screen before the first action" && $0.value == nil })
        #expect(entries.contains { $0.label == "Screen after the last action" && $0.value == "missing" })
        let notKept = try receiptTask(pictures: #"{"before": null, "after": null, "not_kept": {"before": "a password field may be on screen"}}"#)
        entries = await spokenEntries(ReceiptView(task: notKept, picturesFolder: d))
        #expect(entries.contains { $0.label == "Screen before the first action" && $0.value == "not kept, a password field may be on screen" })
        #expect(entries.contains { $0.label == "Screen after the last action" && $0.value == "not kept" })
        entries = await spokenEntries(ReceiptView(task: try receiptTask(pictures: nil), picturesFolder: d))
        #expect(!entries.contains { $0.label.hasPrefix("Screen ") })
        #expect(labels(entries).contains("Export"))
    }

    @Test func theConsentWindowNamesItsControls() async {
        let s = a11yState("ai.skydive.tests.a11y.consent")
        var entries = await spokenEntries(DisclosureView(state: s))
        expectReadable(entries, "consent")
        #expect(labels(entries).contains(s.disclosureText))
        #expect(labels(entries).contains("Use One App Instead") && labels(entries).contains("Continue"))
        s.captureMode = .app
        s.privateApp = "Safari"
        entries = await spokenEntries(DisclosureView(state: s))
        #expect(entries.contains { $0.label == "App to share" && $0.value == "Safari" })
        #expect(labels(entries).contains("Share Whole Screen"))
    }

    @Test func eachPermissionInSettingsSaysItsStateOrNamesItsButton() async {
        let s = a11yState("ai.skydive.tests.a11y.privacy")
        // Rows built as the pane builds them, whatever this Mac allows.
        let entries = await spokenEntries(PermissionRowsProbe(privacy: PrivacySettings(state: s)))
        #expect(labels(entries).contains("Accessibility: allowed"))
        #expect(entries.first { $0.label == "Open System Settings for Screen Recording" }?.hint?
            .contains("Privacy & Security > Screen Recording") == true)
        #expect(entries.first { $0.label == "Allow Microphone" }?.hint == "macOS asks you once")
        #expect(!labels(entries).contains("Open Settings…") && !labels(entries).contains("Allow…"))
    }

    @Test func agentRowsAreARadioGroupForVoiceOverAndTheArrowKeys() async {
        let s = a11yState("ai.skydive.tests.a11y.agent")
        let entries = await spokenEntries(SettingsView(state: s, tab: .agent))
        expectReadable(entries, "settings-agent")
        #expect(entries.contains { $0.label == "OpenAI" && $0.value == "Selected" })
        #expect(entries.contains { $0.label == "Anthropic" && $0.value == "Not selected" })
        #expect(entries.contains { $0.label == "Demo" && $0.hint == "Shows a plan, never acts" })
        // ↑ and ↓ move between rows that can be picked and stop at the ends.
        let all: (String) -> Bool = { _ in true }
        #expect(AgentSettings.row(after: "OpenAI", .down, enabled: all) == "Anthropic")
        #expect(AgentSettings.row(after: "OpenAI", .up, enabled: all) == ChatGPTPlan.providerName)
        #expect(AgentSettings.row(after: "OpenAI", .up, enabled: { $0 != ChatGPTPlan.providerName }) == nil)
        #expect(AgentSettings.row(after: "Demo", .down, enabled: all) == nil)
        #expect(AgentSettings.row(after: "OpenAI", .left, enabled: all) == nil)
    }
}

/// Settings > Privacy's three permission rows in fixed states (the pane
/// itself shows this Mac's real ones). Built in `body`, while recording.
private struct PermissionRowsProbe: View {
    let privacy: PrivacySettings
    var body: some View {
        Form {
            privacy.permissionRow("Accessibility", true) {}
            privacy.permissionRow("Screen Recording", false) {}
            privacy.permissionRow("Microphone", false, button: "Allow…") {}
        }
        .formStyle(.grouped)
        .frame(width: 480)
    }
}

// MARK: - Words for what colour and shape say

@Test func noticesSayTheirToneBeforeTheText() {
    #expect(NoticeRow(.critical, "Mail did not answer.").spoken == "Problem: Mail did not answer.")
    #expect(NoticeRow(.warning, "Shortcut in use.").spoken == "Warning: Shortcut in use.")
    #expect(NoticeRow(.progress, "Connecting…").spoken == "In progress: Connecting…")
    #expect(NoticeRow(icon: "lock", tint: .gray, text: "Plain").spoken == "Plain")
}

@Test func everyStepStatusHasItsOwnWords() {
    let all: [Step.Status] = [.done, .active, .waiting, .todo, .failed]
    #expect(Set(all.map(\.words)).count == all.count)
    #expect(all.allSatisfy { !$0.words.isEmpty })
}

@Test func timesAreSpokenInWordsNotAbbreviations() {
    #expect(PopoverView.spokenDuration(5) == "5 seconds")
    #expect(PopoverView.spokenDuration(61) == "1 minute 1 second")
    let now = Date()
    #expect(PopoverView.spokenAgo(now.addingTimeInterval(-60), now: now) == "1 minute ago")
    #expect(PopoverView.spokenAgo(now.addingTimeInterval(-7_200), now: now) == "2 hours ago")
}

// MARK: - Keyboard

@MainActor
@Test func theMainMenuCarriesTheStandardShortcuts() {
    let menu = AppDelegate.mainMenu(target: nil, updateItem: NSMenuItem())
    func item(_ key: String, _ title: String) -> NSMenuItem? {
        menu.items.compactMap(\.submenu).flatMap(\.items).first { $0.keyEquivalent == key && $0.title == title }
    }
    #expect(item(",", "Settings…") != nil)
    #expect(item("y", "History…") != nil)  // also shown in the popover's More menu
    #expect(item("w", "Close")?.action == #selector(NSWindow.performClose(_:)))
    #expect(item("m", "Minimize")?.action == #selector(NSWindow.performMiniaturize(_:)))
    #expect(item("q", "Quit SkyDive") != nil)
    for key in ["c", "v", "x", "a", "z"] { #expect(menu.items.compactMap(\.submenu).flatMap(\.items).contains { $0.keyEquivalent == key }) }
}

@Test func theConfirmationPillKeepsItsKeysOffTheUsersApp() throws {
    // The overlay panel never activates SkyDive: Return typed in the user's
    // app must never approve a pending action. Allow and Cancel are reached
    // with the pointer, the popover, or a spoken yes or no.
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    let overlay = try String(contentsOf: root.appendingPathComponent("Sources/SkyDiveDesktop/Overlay/Overlay.swift"), encoding: .utf8)
    #expect(overlay.contains(".nonactivatingPanel"))
    #expect(overlay.contains("becomesKeyOnlyIfNeeded = true"))
    #expect(!overlay.contains("makeKey"))
}

/// A small JPEG, as the brain writes a receipt picture.
func receiptTestJPEGForApp() -> Data {
    let ctx = CGContext(data: nil, width: 40, height: 24, bitsPerComponent: 8, bytesPerRow: 0,
                        space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
    ctx.setFillColor(CGColor(red: 0.1, green: 0.6, blue: 0.3, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: 40, height: 24))
    let rep = NSBitmapImageRep(cgImage: ctx.makeImage()!)
    return rep.representation(using: .jpeg, properties: [:])!
}
