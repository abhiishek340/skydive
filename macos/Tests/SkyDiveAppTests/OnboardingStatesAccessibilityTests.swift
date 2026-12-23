import AVFoundation
import AppKit
import SkyDiveCore
@testable import SkyDiveDesktop
import SwiftUI
import Testing
@testable import SkyDiveApp

// What VoiceOver gets on each onboarding page in every state a first run
// meets: each permission allowed, missing, not asked yet, denied or turned
// off again; a key being checked, refused, unanswered, over its limit or
// saved unverified; the agent radio list; and the dry run's result.
// (OnboardingAccessibilityTests covers each page in its usual state.)

/// Renders one page with the given grants and microphone state.
@MainActor
private func render(_ step: OnboardingStep, _ state: AppState, grants: [Bool] = [true, false, false],
                    mic: AVAuthorizationStatus = .notDetermined, keyCheck: KeyCheckPhase = .idle,
                    keyFieldOpen: Bool? = nil) async -> [OBAccessibilityLog.Entry] {
    try? await Task.sleep(nanoseconds: 2_000_000)  // let other suites waiting on the main actor run
    _ = NSApplication.shared
    OBAccessibilityLog.entries = []
    OBAccessibilityLog.recording = true
    defer { OBAccessibilityLog.recording = false }
    let micState = MicrophonePermission(readStatus: { mic }, request: { false })
    let r = ImageRenderer(content: OnboardingView(state: state, flow: .walked(to: step), previewGrants: grants,
                                                  keyCheck: keyCheck, keyFieldOpen: keyFieldOpen, mic: micState)
        .environment(\.onboardingStatic, true))
    r.scale = 0.25  // only the view bodies matter here, not the pixels
    #expect(r.cgImage != nil, "\(step.name): did not render")
    // A body can run more than once per render: each element once, in order.
    var seen: [OBAccessibilityLog.Entry] = []
    for e in OBAccessibilityLog.entries where !seen.contains(e) { seen.append(e) }
    return seen
}

private func entry(_ entries: [OBAccessibilityLog.Entry], _ label: String) -> OBAccessibilityLog.Entry? {
    entries.first { $0.label == label }
}

private func labels(_ entries: [OBAccessibilityLog.Entry]) -> [String] { entries.map(\.label) }

@MainActor
@Suite(.serialized) struct OnboardingStatesAccessibilityTests {
    // MARK: Allow access

    @Test func everyPermissionStateIsSaidInWordsWithTheRightButton() async {
        let s = onboardingState()
        // None allowed, microphone never asked: one button per missing permission.
        var e = await render(.permissions, s, grants: [false, false, false], mic: .notDetermined)
        #expect(labels(e).contains("Allow access"))
        for name in ["Accessibility", "Screen Recording", "Microphone"] {
            #expect(labels(e).contains { $0.hasPrefix("\(name): not allowed yet.") }, "\(name)")
        }
        #expect(entry(e, "Open System Settings for Accessibility")?.hint?.contains("Privacy & Security > Accessibility") == true)
        #expect(entry(e, "Open System Settings for Screen Recording") != nil)
        #expect(entry(e, "Allow Microphone")?.hint == "macOS asks you once")
        #expect(entry(e, "Open System Settings for Microphone") == nil)

        // Microphone denied: the row says where to turn it on, and the button opens it.
        e = await render(.permissions, s, grants: [true, true, false], mic: .denied)
        let micRow = labels(e).first { $0.hasPrefix("Microphone:") }
        #expect(micRow?.contains("Turn on SkyDive in Privacy & Security > Microphone.") == true)
        #expect(entry(e, "Open System Settings for Microphone") != nil)
        #expect(entry(e, "Allow Microphone") == nil)
        #expect(labels(e).contains("Accessibility: allowed") && labels(e).contains("Screen Recording: allowed"))

        // Restricted by the Mac's owner: said plainly.
        e = await render(.permissions, s, grants: [true, true, false], mic: .restricted)
        #expect(labels(e).first { $0.hasPrefix("Microphone:") }?.contains("Your Mac restricts microphone access.") == true)

        // All allowed: one heading, no buttons left but Back and Continue.
        e = await render(.permissions, s, grants: [true, true, true], mic: .authorized)
        #expect(labels(e).contains("All set") && !labels(e).contains("Allow access"))
        #expect(!labels(e).contains { $0.hasPrefix("Open System Settings") || $0.hasPrefix("Allow ") })
        #expect(e.filter(\.control).map(\.label) == ["Back", "Continue"])

        // Screen Recording turned off again in System Settings: back to asking for it.
        e = await render(.permissions, s, grants: [true, false, true], mic: .authorized)
        #expect(labels(e).contains("Allow access"))
        #expect(labels(e).contains { $0.hasPrefix("Screen Recording: not allowed yet.") })
        #expect(entry(e, "Open System Settings for Screen Recording") != nil)
    }

    // MARK: Agent and key

    @Test func theAgentListIsARadioGroupWithOneSelectedRow() async {
        let s = onboardingState()
        s.agentAccounts = [.codex: .missing, .claude: .missing, .antigravity: .missing]
        s.chatgptSignIn = .missing
        for provider in ["OpenAI", "Anthropic", "Gemini", "Local", "Demo"] {
            s.provider = provider
            let e = await render(.agent, s)
            let rows = e.filter { $0.value == "Selected" || $0.value == "Not selected" }
            #expect(rows.count == OnboardingView.agentRows(accounts: [], provider: provider, chatgpt: .missing).count)
            let picked = rows.filter { $0.value == "Selected" }.map(\.label)
            #expect(picked == [provider == "Demo" ? "Just looking (Demo)" : AgentSettings.title(provider)], "\(provider)")
        }
    }

    @Test func eachKeyCheckAnswerIsReadWithItsWayForward() async {
        let s = onboardingState()
        s.agentAccounts = [.codex: .missing, .claude: .missing, .antigravity: .missing]
        s.chatgptSignIn = .missing
        s.provider = "Anthropic"
        s.model = BrainLaunch.provider(named: "Anthropic").defaultModel

        // No key yet: the field keeps its own value (an empty one would hide whether it holds a key).
        var e = await render(.agent, s, keyFieldOpen: true)
        #expect(entry(e, "Anthropic API key")?.value == nil)
        #expect(entry(e, "Anthropic API key")?.hint?.contains("login Keychain") == true)
        #expect(entry(e, "Get a key from Anthropic")?.hint == "Opens console.anthropic.com in your browser")
        #expect(entry(e, "Save key")?.value == nil)

        e = await render(.agent, s, keyCheck: .checking, keyFieldOpen: true)
        #expect(entry(e, "Save key")?.value == "Checking")

        e = await render(.agent, s, keyCheck: .done(.refused), keyFieldOpen: true)
        #expect(labels(e).contains("Anthropic refused this key. Check it and paste it again."))

        e = await render(.agent, s, keyCheck: .done(.unreachable), keyFieldOpen: true)
        #expect(labels(e).contains("Couldn't check the key."))

        // Saved: over its limit, or saved without an answer.
        s.keyIsSaved = { $0 == "ANTHROPIC_API_KEY" }
        e = await render(.agent, s, keyCheck: .done(.limited), keyFieldOpen: true)
        #expect(labels(e).contains("Key saved"))
        #expect(labels(e).contains("Saved, but it is over its limit or out of credit."))
        #expect(entry(e, "Replace key")?.hint == "Paste a new Anthropic key")
        e = await render(.agent, s, keyCheck: .done(.notVerified), keyFieldOpen: true)
        #expect(labels(e).contains("Key saved, not verified"))
        #expect(!labels(e).contains("Anthropic API key"))
    }

    // MARK: Share and Try it

    @Test func theShareChoicesSayWhatIsPicked() async {
        let s = onboardingState()
        var e = await render(.share, s)
        #expect(entry(e, "Share")?.value == "Whole Screen")
        s.captureMode = .app
        s.privateApp = ""
        e = await render(.share, s)
        #expect(entry(e, "Share")?.value == "One App")
        #expect(entry(e, "App to share")?.value == "None")
        s.privateApp = "Safari"
        e = await render(.share, s)
        #expect(entry(e, "App to share")?.value == "Safari")
    }

    @Test func theDryRunResultIsReadBesideItsLink() async {
        let s = onboardingState()
        var e = await render(.practice, s)
        #expect(!labels(e).contains { $0.hasPrefix("Dry run: ") })  // nothing run yet
        #expect(entry(e, "Open SkyDive at login")?.value == "Off")
        #expect(entry(e, "Try on My Screen")?.hint?.contains(AppState.instantDemoText) == true)  // no key: the instant one

        s.demo = .running
        e = await render(.practice, s)
        #expect(labels(e).contains("Dry run: Planning on your screen…"))
        s.demo = .done(planned: 2, said: "")
        s.demoInstant = false
        e = await render(.practice, s)
        #expect(labels(e).contains("Dry run: Planned 2 steps. Nothing clicked."))
        s.demoInstant = true
        e = await render(.practice, s)
        #expect(labels(e).contains("Dry run: Done. Nothing moved."))
        s.demo = .failed("OpenAI needs an API key. Or go back and pick the Demo model.")
        e = await render(.practice, s)
        #expect(labels(e).contains("Dry run: OpenAI needs an API key. Or go back and pick the Demo model."))

        // With a key the button plans with the picked model.
        s.keyIsSaved = { _ in true }
        e = await render(.practice, s)
        #expect(entry(e, "Try on My Screen")?.hint?.contains("Uses the model you picked") == true)
    }
}
