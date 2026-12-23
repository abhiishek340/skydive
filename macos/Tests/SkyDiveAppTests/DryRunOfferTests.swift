import Foundation
import SkyDiveDesktop
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// A finished dry-run task of session "s1", started by the user, that planned `lines`.
private func dryRun(_ lines: [String], title: String = "open Chrome", origin: String? = "user", mode: String = "dry-run",
                    state: String = "done", ending: String = "done", run: String = "s1/1") -> TaskRecord {
    var t = TaskRecord(id: "rec-1", run: run, title: title, state: state, started: Date(), mode: mode,
                       ending: TaskEnding(status: ending, reason: "Dry Run, nothing was done"), origin: origin)
    t.steps = lines.enumerated().map { i, l in Step(id: "c\(i)", line: l, text: Step.words(for: l), status: .done) }
    return t
}

private func offer(_ t: TaskRecord?, effective: InputMode = .dryRun, firstRun: Bool = false, scripted: Bool = false) -> DryRunOffer? {
    DryRunOffer.make(latest: t, session: "s1", effective: effective, firstRun: firstRun, scripted: scripted)
}

@MainActor
private func offerState(_ suite: String) -> AppState {
    KeychainStore.service = "ai.skydive.onboarding-tests"  // never the real keys
    let store = UserDefaults(suiteName: suite)!  // never the real settings
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store)
    s.keyIsSaved = { _ in false }
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    s.autoStartBrain = true
    s.brainURL = "ws://127.0.0.1:8765/v1/session"
    s.ensureBrain = { _, _ in }  // stays Connecting: nothing answers
    s.tasks = []  // never the user's history
    return s
}

// MARK: Visibility

@Test func aDryRunThatPlannedAnActionOffersBackground() {
    let o = offer(dryRun([#"open "Google Chrome""#]))
    #expect(o == DryRunOffer(task: "rec-1", request: "open Chrome", action: .background))
    #expect(o?.button == "Run in Background")
    #expect(o?.text == "Dry Run: nothing was done.")
}

@Test func anAnswerOnlyDryRunOffersNothing() {
    #expect(offer(dryRun([#"say "It is 4 pm""#, "done"])) == nil)
    #expect(offer(dryRun(["wait 500", #"point 10 10 "here""#])) == nil)
    #expect(offer(dryRun([])) == nil)
}

@Test func onlyAUserTaskThatEndedDoneInThisSessionsDryRunIsOffered() {
    let acts = [#"open "Google Chrome""#]
    #expect(offer(dryRun(acts, origin: "model")) == nil)  // a model task, or a History replay
    #expect(offer(dryRun(acts, origin: nil)) == nil)  // an older brain says nothing
    #expect(offer(dryRun(acts, mode: "background")) == nil)  // it acted
    #expect(offer(dryRun(acts, state: "active")) == nil)  // still running
    #expect(offer(dryRun(acts, state: "stopped", ending: "stopped")) == nil)
    #expect(offer(dryRun(acts, ending: "asked")) == nil)  // a question is not a plan
    #expect(offer(dryRun(acts, run: "s0/1")) == nil)  // an earlier session's record
    #expect(offer(nil) == nil)
}

@Test func noOfferOnceTheModeActsOrDuringTheFirstRunDryRun() {
    let t = dryRun(["click 10 10"])
    #expect(offer(t, effective: .background) == nil)
    #expect(offer(t, effective: .guide) == nil)
    #expect(offer(t, firstRun: true) == nil)
}

@Test func aFailedPlannedLineDoesNotCount() {
    var t = dryRun(["click 10 10"])
    t.steps[0].ok = false
    #expect(offer(t) == nil)
}

@Test func theDemoModelOffersAModelInsteadOfBackground() {
    let o = offer(dryRun(["click 10 10"]), scripted: true)
    #expect(o?.action == .chooseModel)
    #expect(o?.button == "Choose Model…")
}

@Test func theAskFieldSaysDryRunPlansOnly() {
    #expect(DryRunOffer.placeholder(effective: .dryRun, language: "en").contains("Dry Run"))
    #expect(DryRunOffer.placeholder(effective: .background, language: "en") == "Ask SkyDive…")
}

@Test func theAskFieldSpeaksTheUsersLanguage() {
    // The popover's labels were translated, but the field's prompt stayed English.
    #expect(DryRunOffer.placeholder(effective: .background, language: "es") == "Pide algo a SkyDive…")
    #expect(DryRunOffer.placeholder(effective: .background, language: "fr") == "Demandez à SkyDive…")
    for lang in Strings.languages {
        let dry = DryRunOffer.placeholder(effective: .dryRun, language: lang)
        #expect(dry != "Ask SkyDive (Dry Run)…" && dry.contains("Dry Run"))  // the mode keeps the menu's name
    }
}

@Test func taskBookKeepsTheOrigin() {
    var tasks: [TaskRecord] = []
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "open Chrome", origin: "user"), session: "s1",
                    mode: "dry-run", in: &tasks)
    #expect(tasks.first?.origin == "user")
    TaskBook.update(TaskUpdated(taskID: "1", state: "done", title: "open Chrome"), session: "s1", mode: "dry-run", in: &tasks)
    #expect(tasks.first?.origin == "user")  // an update without one keeps it
}

// MARK: Re-run

@MainActor
@Test func runInBackgroundSwitchesTheModeAndAsksTheSameRequestAgain() {
    let state = offerState("ai.skydive.app.dry-run-offer-rerun")
    state.mode = .dryRun
    state.brainSession = "s1"
    state.tasks = [dryRun([#"open "Google Chrome""#])]
    let o = try! #require(state.dryRunOffer)
    state.take(o)
    #expect(state.mode == .background)
    #expect(state.effectiveMode == .background)
    #expect(state.pendingText == [PendingText(text: "open Chrome")])  // waits for the new session
    #expect(state.status == .connecting)
}

@MainActor
@Test func theOfferGoesOnceTheModeActs() {
    let state = offerState("ai.skydive.app.dry-run-offer-gone")
    state.mode = .dryRun
    state.brainSession = "s1"
    state.tasks = [dryRun(["click 10 10"])]
    #expect(state.dryRunOffer != nil)
    state.mode = .background
    #expect(state.dryRunOffer == nil)
}

@MainActor
@Test func theDemoModelNeverRerunsInBackground() {
    let state = offerState("ai.skydive.app.dry-run-offer-demo")
    state.useDemoModel()
    state.mode = .background  // Demo runs as Dry Run whatever the mode
    state.brainSession = "s1"
    state.tasks = [dryRun(["click 10 10"])]
    var shown = false
    state.showSettings = { shown = true }
    let o = try! #require(state.dryRunOffer)
    #expect(o.action == .chooseModel)
    state.take(o)
    #expect(state.pendingText.isEmpty)
    #expect(state.settingsTab == .agent && shown)
}
