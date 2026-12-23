import AppKit
import SkyDiveDesktop
import SkyDiveCore
import SwiftUI
import Testing
@testable import SkyDiveApp

// Contrast (WCAG 2.1 AA) for onboarding and every other app screen: ContrastTests.swift.

// MARK: - VoiceOver labels on every screen
//
// SwiftUI builds its AppKit accessibility tree only for a connected
// accessibility client, so a test process sees an empty tree. Instead every
// onboarding control sets its label and hint through `obControl` (and every
// heading or status through `obLabel`), which records what it set while the
// real view body runs. Each screen is rendered once and the record checked.

@MainActor
func onboardingState() -> AppState {
    KeychainStore.service = "ai.skydive.onboarding-tests"  // never the real keys
    let suite = "ai.skydive.app.onboarding-tests"
    let store = UserDefaults(suiteName: suite)!  // never the real settings
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store)
    s.keyIsSaved = { _ in false }
    s.chatgptSignIn = .chatgpt  // no `codex` process in tests
    s.agentAccounts = [.codex: .signedIn, .claude: .missing, .antigravity: .missing]  // no CLI runs in tests
    s.speechModel = ""
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.voiceOn = true
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    return s
}

/// Renders one screen and returns what it gave VoiceOver. Yields the main
/// actor first, so tests in other suites waiting on the main queue keep running.
@MainActor
func spoken(_ step: OnboardingStep, _ state: AppState) async -> [OBAccessibilityLog.Entry] {
    try? await Task.sleep(nanoseconds: 2_000_000)
    _ = NSApplication.shared
    OBAccessibilityLog.entries = []
    OBAccessibilityLog.recording = true
    defer { OBAccessibilityLog.recording = false }
    let r = ImageRenderer(content: OnboardingView(state: state, flow: .walked(to: step), previewGrants: [true, false, false])
        .environment(\.onboardingStatic, true))
    r.scale = 0.25  // only the view bodies matter here, not the pixels
    let image = r.cgImage
    #expect(image != nil, "\(step.name): did not render")
    return OBAccessibilityLog.entries
}

/// What each screen must give VoiceOver, controls and text.
let expectedLabels: [OnboardingStep: [String]] = [
    .agent: ["Step 1 of 4: Agent", "Choose an agent", "ChatGPT", "OpenAI", "Anthropic", "Gemini", "OpenRouter",
             "Ollama", "Just looking (Demo)", "Skip", "Continue"],
    .share: ["Step 2 of 4: What gets shared", "What gets shared", "SkyDive sends your screen", "Share", "Back", "I Agree"],
    .permissions: ["Step 3 of 4: Access", "Allow access", "Accessibility: ", "Screen Recording: ",
                   "Microphone: ", "Back", "Continue"],
    .practice: ["Step 4 of 4: Try it", "Try it", "Show Me", "Practice: ", "Try on My Screen",
                "Press Escape twice", "asks before sending", "to talk", "to open SkyDive from any app",
                "Open SkyDive at login", "Back", "Start Using SkyDive"],
]

/// What each screen must no longer offer: one clear path per page.
let removedLabels: [OnboardingStep: [String]] = [
    .agent: ["Signed in on this Mac", "Check again", "Configure manually", "Model name"],
    .practice: ["Mode: Background", "Mode: Guide", "Remember my recent tasks"],
]

@MainActor
@Test func everyOnboardingScreenGivesVoiceOverLabelsAndHints() async {
    let state = onboardingState()
    for step in OnboardingStep.allCases {
        let entries = await spoken(step, state)
        let labels = entries.map(\.label)
        #expect(entries.contains { $0.control }, "\(step.name): no controls")
        for want in expectedLabels[step] ?? [] {
            #expect(labels.contains { $0.contains(want) }, "\(step.name): nothing labelled \"\(want)\"")
        }
        for gone in removedLabels[step] ?? [] {
            #expect(!labels.contains(gone), "\(step.name): still offers \"\(gone)\"")
        }
        for e in entries {
            #expect(!e.label.isEmpty, "\(step.name): an element with no label")
            if e.control { #expect(!(e.hint ?? "").isEmpty, "\(step.name): \"\(e.label)\" has no hint") }
        }
    }
}

@MainActor
@Test func skipIsNeverOfferedOnTheDisclosureOrPermissions() async {
    let state = onboardingState()
    for step in OnboardingStep.allCases {
        let offersSkip = await spoken(step, state).contains { $0.control && $0.label == "Skip" }
        #expect(offersSkip == OnboardingFlow.walked(to: step).canSkip, "\(step.name)")
        if step == .share || step == .permissions { #expect(!offersSkip, "\(step.name) offers Skip") }
    }
}

@MainActor
@Test func theDisclosureShownIsTheDisclosureTextWordForWord() async {
    let state = onboardingState()
    let entries = await spoken(.share, state)
    #expect(entries.contains { $0.label == state.disclosureText })
}

@MainActor
@Test func theAgentPageListsSignedInAccountsFirstInOneList() async {
    let state = onboardingState()
    var entries = await spoken(.agent, state)
    var labels = entries.map(\.label)
    // The signed-in account is the first choice; the providers follow in the same list.
    let first = labels.firstIndex(of: "ChatGPT"), openAI = labels.firstIndex(of: "OpenAI")
    #expect(first != nil && openAI != nil && first! < openAI!)
    #expect(entries.first { $0.label == "ChatGPT" }?.hint?.contains("Signed in") == true)
    // Closed while an account is signed in and no key is saved: no key field yet.
    #expect(!labels.contains("OpenAI API key"))
    // Nothing signed in: the selected provider's checked key field is open.
    state.agentAccounts = [.codex: .signedOut, .claude: .missing, .antigravity: .timedOut]
    state.chatgptSignIn = .signedOut
    entries = await spoken(.agent, state)
    labels = entries.map(\.label)
    #expect(labels.contains("OpenAI API key") && labels.contains("Save key") && labels.contains("Get a key from OpenAI"))
    // Codex there but signed out: said plainly, never "Signed in".
    #expect(entries.first { $0.label == "ChatGPT" }?.hint?.contains("Signed in") == false)
    // A Claude sign-in leads to an Anthropic key, never to the Claude plan.
    state.agentAccounts = [.codex: .missing, .claude: .signedIn, .antigravity: .missing]
    labels = await spoken(.agent, state).map(\.label)
    #expect(labels.contains("Claude") && !labels.contains("Anthropic"))
    #expect(!labels.contains { $0.hasPrefix("Use Claude") })
}

@Test func anAccountRowPicksTheProviderItLeadsTo() {
    let rows = OnboardingView.agentRows(accounts: [.codex, .claude, .antigravity], provider: "OpenAI", chatgpt: .chatgpt)
    #expect(rows.map(\.title) == ["ChatGPT", "Claude", "Antigravity", "OpenAI", "OpenRouter", "DeepSeek", "Ollama", "Just looking (Demo)"])
    #expect(rows.first { $0.title == "ChatGPT" }?.provider == ChatGPTPlan.providerName)
    #expect(rows.first { $0.title == "Claude" }?.provider == "Anthropic")  // never a Claude plan
    #expect(rows.first { $0.title == "Antigravity" }?.provider == "Gemini")
    // No provider is offered twice, and the Demo model is always last.
    #expect(Set(rows.map(\.provider)).count == rows.count)
    #expect(rows.last?.provider == "Demo")
    // Nothing signed in: every provider, in Settings' order (one list in both places).
    let plain = OnboardingView.agentRows(accounts: [], provider: "DeepSeek", chatgpt: .missing)
    #expect(plain.map(\.provider) == ["OpenAI", "Anthropic", "Gemini", "OpenRouter", "DeepSeek", "Local", "Demo"])
    #expect(plain.map(\.provider) == AgentSettings.order.filter { $0 != ChatGPTPlan.providerName })
    // Codex found but signed out: shown, and not choosable.
    let out = OnboardingView.agentRows(accounts: [], provider: "OpenAI", chatgpt: .signedOut)
    #expect(out.first?.provider == ChatGPTPlan.providerName && out.first?.enabled == false)
}

/// Each account row's line is one short phrase in the same style: no full
/// stops, and the Claude row says what it needs without a second sentence.
@Test func accountLinesAreOneShortPhrase() {
    for cli in [AgentCLI.codex, .claude, .antigravity] {
        let line = OnboardingView.accountDetail(cli)
        #expect(!line.contains("."), "\(cli): \(line)")
        #expect(line.count <= 48, "\(cli): \(line)")
    }
    #expect(OnboardingView.accountDetail(.claude).contains("Anthropic API key"))
    #expect(OnboardingView.accountDetail(.claude).contains("not a Claude plan"))
}

@Test func onboardingHasNoColourSystemOfItsOwn() throws {
    // One visual system: the old orange is gone from every onboarding file,
    // and the only colours of its own are the sky band's (ContrastTests).
    let dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .appendingPathComponent("../../Sources/SkyDiveApp/Onboarding").standardized
    let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil).filter { $0.pathExtension == "swift" }
    #expect(!files.isEmpty)
    for f in files {
        let text = try String(contentsOf: f, encoding: .utf8)
        #expect(!text.contains("C93C12"), "\(f.lastPathComponent) still uses the old orange")
    }
}
