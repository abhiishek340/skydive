import Foundation
import SkyDiveDesktop
import SkyDiveCore
import Testing
@testable import SkyDiveApp

// First run, end to end in AppState: the mode a new user starts in, the
// first-run dry run ("Try on My Screen") and everything that can end it, and
// finishing or re-opening onboarding. The rule under test: the dry run is
// forced for that one request only, so no path leaves the user in Dry Run.

/// A brand-new install: its own empty settings suite, a local brain that
/// never answers (each start is counted), no key saved.
@MainActor
private func firstRunState(_ suite: String, starts: @escaping () -> Void = {}) -> AppState {
    KeychainStore.service = "ai.skydive.onboarding-tests"  // never the real keys
    let store = UserDefaults(suiteName: suite)!  // never the real settings
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store)
    s.keyIsSaved = { _ in false }
    s.autoStartBrain = true
    s.brainURL = "ws://127.0.0.1:8765/v1/session"
    s.ensureBrain = { _, _ in starts() }  // stays Connecting: nothing answers
    s.applyBrainSettings = {}  // a model pick restarts nothing here
    s.tasks = []  // never the user's history
    return s
}

/// The share page's I Agree.
@MainActor
private func agree(_ s: AppState) {
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
}

/// The brain's view of the demo task: active, then ended.
@MainActor
private func brainSays(_ s: AppState, task: String = "1", _ state: String, title: String = AppState.instantDemoText) {
    s.taskUpdated(TaskUpdated(taskID: task, state: state, title: title, origin: "user"))
}

/// The demo's request reached the brain: the session is up and took it.
@MainActor
private func demoSent(_ s: AppState) {
    s.session = ClientSession(config: SessionConfig())
    s.status = .connected
    s.brainSession = "s1"
    s.pendingText.removeAll()
}

/// What a user is left in: the saved switch, and what a session really gets.
@MainActor
private func expectNotStuck(_ s: AppState, _ context: Comment) {
    #expect(s.forcedMode == nil, context)
    #expect(s.mode == .background, context)
    #expect(s.effectiveMode == .background, context)
    #expect(s.defaults.string(forKey: "mode") != InputMode.dryRun.rawValue, context)
}

@MainActor
@Suite(.serialized) struct OnboardingFirstRunTests {
    // MARK: The mode a new user starts in

    @Test func aNewInstallStartsInBackgroundNotDryRun() {
        let s = firstRunState("ai.skydive.tests.first-run.default")
        #expect(!s.onboarded)
        #expect(s.demo == .idle)
        expectNotStuck(s, "fresh install")
        #expect(s.defaults.string(forKey: "mode") == nil)  // nothing is saved until the user picks
    }

    @Test func pickingEachAgentInOnboardingLeavesTheModeAlone() {
        let s = firstRunState("ai.skydive.tests.first-run.agents")
        for name in ["Anthropic", "Gemini", "Local", "OpenRouter", "DeepSeek", "OpenAI"] {
            s.chooseModel(name)
            #expect(s.provider == name)
            expectNotStuck(s, "after picking \(name)")
        }
    }

    @Test func theDemoModelPlansOnlyButNeverSavesDryRunAndAModelLaterActs() {
        let s = firstRunState("ai.skydive.tests.first-run.demo-model")
        s.chooseModel("Demo")
        #expect(s.provider == "Demo" && s.model == "demo")
        // Demo is a scripted model: every session is a dry run, and the
        // request box says so, but the user's own switch stays Background.
        #expect(s.effectiveMode == .dryRun)
        #expect(DryRunOffer.placeholder(effective: s.effectiveMode).contains("Dry Run"))
        #expect(s.mode == .background && s.defaults.string(forKey: "mode") == nil)
        // Picking a real model afterwards acts at once, with nothing else to undo.
        s.chooseModel("Anthropic")
        expectNotStuck(s, "Demo, then a real model")
    }

    // MARK: Try on My Screen, the first-run dry run

    @Test func theInstantDryRunIsForcedForItsOwnRequestThenTheModeComesBack() {
        var starts = 0
        let s = firstRunState("ai.skydive.tests.first-run.instant") { starts += 1 }
        agree(s)
        s.runInstantDemo()
        #expect(s.demo == .running && s.demoInstant)
        #expect(s.forcedMode == .dryRun && s.effectiveMode == .dryRun)
        #expect(s.pendingText == [PendingText(text: AppState.instantDemoText)])
        #expect(s.status == .connecting && starts == 1)
        #expect(s.mode == .background)  // only forced, never saved

        demoSent(s)
        brainSays(s, "active")
        #expect(s.demo == .running && s.demoTaskID == "1")
        #expect(s.forcedMode == .dryRun)
        brainSays(s, "done")
        #expect(s.demo == .done(planned: 0, said: ""))
        expectNotStuck(s, "after the instant dry run")
        #expect(starts == 2)  // reconnected in the user's mode
        // The first-run dry run's request is not offered as Run in Background.
        #expect(s.dryRunOffer == nil)
    }

    @Test func theModelDryRunEndsTheSameWayWhetherItFinishesOrIsStopped() {
        for ending in ["done", "stopped"] {
            let s = firstRunState("ai.skydive.tests.first-run.model-\(ending)")
            s.chooseModel("Demo")  // no key needed: runDemo, not the instant one
            agree(s)
            s.runDemo()
            #expect(s.demo == .running && !s.demoInstant)
            #expect(s.forcedMode == .dryRun)
            demoSent(s)
            brainSays(s, "active", title: "Find the most obvious button")
            brainSays(s, ending, title: "Find the most obvious button")
            #expect(s.forcedMode == nil, "\(ending)")
            if ending == "done" { #expect(s.demo == .done(planned: 0, said: "")) } else {
                #expect(s.demo == .failed("The dry run stopped before it finished."))
            }
            s.chooseModel("OpenAI")
            expectNotStuck(s, "after a \(ending) dry run")
        }
    }

    @Test func aDryRunWithNoKeyFailsInWordsAndForcesNothing() {
        let s = firstRunState("ai.skydive.tests.first-run.no-key")
        s.chooseModel("Anthropic")
        agree(s)
        s.runDemo()
        guard case .failed(let why) = s.demo else { Issue.record("no failure: \(s.demo)"); return }
        #expect(why.contains("Anthropic needs an API key"))
        #expect(why.contains("Demo model"))
        #expect(s.pendingText.isEmpty && s.session == nil)
        expectNotStuck(s, "after a refused dry run")
    }

    @Test func aBrainThatCannotStartEndsTheDryRunAndItsForcedMode() {
        let s = firstRunState("ai.skydive.tests.first-run.brain-fails")
        s.ensureBrain = { _, done in done(.failed("Python is missing")) }
        agree(s)
        s.runInstantDemo()
        #expect(s.demo == .failed("Python is missing"))
        #expect(s.pendingText.isEmpty)
        expectNotStuck(s, "after the brain failed")
    }

    @Test func losingTheBrainMidDryRunEndsItAndItsForcedMode() {
        let s = firstRunState("ai.skydive.tests.first-run.lost")
        agree(s)
        s.runInstantDemo()
        demoSent(s)
        brainSays(s, "active")
        s.failPending("The brain stopped.")  // what the session's disconnect does
        #expect(s.demo == .failed("The brain stopped."))
        expectNotStuck(s, "after the brain went away")
    }

    @Test func theDryRunWaitsForConsentWithoutSendingAndThenRuns() {
        var starts = 0
        let s = firstRunState("ai.skydive.tests.first-run.consent") { starts += 1 }
        var asked = 0
        s.showDisclosure = { asked += 1 }
        s.runInstantDemo()  // consent not given: nothing connects
        #expect(s.status == .off && s.needsDisclosure && asked == 1 && starts == 0)
        #expect(s.session == nil)
        s.acceptDisclosure()
        #expect(starts == 1 && s.status == .connecting)
        #expect(s.pendingText == [PendingText(text: AppState.instantDemoText)])
    }

    // MARK: Ways a dry run can be cut short

    /// "Start Using SkyDive" while the dry run is still planning: the window
    /// closes and the app connects in the user's mode. Before the fix that
    /// connect reopened a session still forced to Dry Run, and the demo task
    /// it was waiting for was gone with the old session, so every request
    /// after setup planned and did nothing.
    @Test func finishingSetupWhileTheDryRunPlansNeverLeavesDryRunOn() {
        var starts = 0
        let s = firstRunState("ai.skydive.tests.first-run.finish-early") { starts += 1 }
        agree(s)
        s.runInstantDemo()
        demoSent(s)
        brainSays(s, "active")
        // OnboardingView.complete(), then AppDelegate's onboardingDone.
        s.onboarded = true
        s.onboardingResumeStep = nil
        s.connect()
        #expect(s.demo != .running)
        expectNotStuck(s, "finished setup mid dry run")
        #expect(starts == 2)
        #expect(s.pendingText.isEmpty)  // the demo request is not sent again
    }

    @Test func aSettingsChangeThatReconnectsMidDryRunEndsIt() {
        let s = firstRunState("ai.skydive.tests.first-run.reconnect")
        s.applyBrainSettings = { [unowned s] in s.brainSettingsChanged() }
        agree(s)
        s.runInstantDemo()
        demoSent(s)
        s.chooseModel("Anthropic")  // Set Up Again: back to the agent page, another model
        #expect(s.demo != .running)
        #expect(s.forcedMode == nil && s.effectiveMode == .background)
    }

    @Test func aReconnectBeforeTheDryRunWasSentKeepsItWaiting() {
        var starts = 0
        let s = firstRunState("ai.skydive.tests.first-run.reconnect-early") { starts += 1 }
        agree(s)
        s.runInstantDemo()
        s.session = ClientSession(config: SessionConfig())  // still connecting: nothing sent yet
        s.connect()
        #expect(s.demo == .running && s.forcedMode == .dryRun)
        #expect(s.pendingText == [PendingText(text: AppState.instantDemoText)])
        #expect(starts == 2)
    }

    /// A request typed into the popover while the first-run dry run runs is
    /// the user's own: it is not planned as part of the dry run.
    @Test func aRequestDuringTheDryRunRunsInTheUsersMode() {
        var starts = 0
        let s = firstRunState("ai.skydive.tests.first-run.ask") { starts += 1 }
        agree(s)
        s.runInstantDemo()
        demoSent(s)
        s.ask("open Safari")
        #expect(s.demo != .running)
        #expect(s.forcedMode == nil && s.effectiveMode == .background)
        #expect(s.pendingText == ["open Safari"])  // waits for the new session
        #expect(starts == 2 && s.status == .connecting)
    }

    @Test func aModeChangeMidDryRunKeepsTheNewModeSaved() {
        let s = firstRunState("ai.skydive.tests.first-run.mode")
        agree(s)
        s.runInstantDemo()
        demoSent(s)
        s.mode = .guide
        #expect(s.demo == .failed("The mode changed before the dry run finished."))
        #expect(s.forcedMode == nil && s.effectiveMode == .guide)
        #expect(s.defaults.string(forKey: "mode") == "guide")
    }

    // MARK: Finishing and re-opening onboarding

    @Test func finishingRemembersSetupAndForgetsWhereItWas() {
        let s = firstRunState("ai.skydive.tests.first-run.finish")
        s.onboardingResumeStep = OnboardingStep.permissions.key
        // A relaunch mid-setup resumes on the page it left, through the gates.
        let resumed = OnboardingFlow.resume(saved: s.onboardingResumeStep, .init(consentCovered: false))
        #expect(resumed.step == .share)  // no consent yet: stops at the disclosure
        agree(s)
        let after = OnboardingFlow.resume(saved: s.onboardingResumeStep, .init(consentCovered: true))
        #expect(after.step == .permissions)
        // complete()
        s.onboarded = true
        s.onboardingResumeStep = nil
        #expect(s.defaults.bool(forKey: "onboarded"))
        #expect(s.defaults.string(forKey: "onboardingStep") == nil)
        let reopened = AppState(store: s.defaults)
        #expect(reopened.onboarded)
        #expect(reopened.mode == .background)
    }

    @Test func eachPermissionStateWalksToTheEndAndOnlyAllowedSkipsThePage() {
        // Facts as OnboardingView computes them: consent, and all three grants.
        for granted in [false, true] {
            let facts = OnboardingFlow.Facts(consentCovered: true, permissionsGranted: granted)
            var flow = OnboardingFlow()
            var moved = flow.next(facts)
            #expect(moved && flow.step == .share)
            moved = flow.next(facts)
            #expect(moved && flow.step == (granted ? .practice : .permissions))
            if !granted {
                #expect(flow.canContinue(facts))  // denied or not asked yet: Continue still works
                moved = flow.next(facts)
                #expect(moved && flow.step == .practice)
            }
            #expect(flow.maySend(facts) && flow.canFinish(facts))
            moved = flow.next(facts)
            #expect(moved && flow.finished)
        }
    }
}
