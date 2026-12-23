import Foundation
import SkyDiveDesktop
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// An AppState on its own settings suite with a local brain that never starts.
@MainActor
private func sessionState(_ suite: String, starts: @escaping () -> Void = {}) -> AppState {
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
    s.ensureBrain = { _, _ in starts() }  // stays Connecting: nothing answers
    s.tasks = []  // never the user's history
    return s
}

// MARK: 1. The request text stays out of history.json and memory

@Test func historyOnDiskMasksTypedTextInTheTitle() throws {
    let secret = "hunter2-Tt7Tt7"
    let record = TaskRecord(id: "1", title: #"log in to the bank and type "\#(secret)""#, state: "done",
                            started: Date(timeIntervalSince1970: 0), mode: "background")
    let json = String(decoding: try JSONEncoder().encode([record.forDisk]), as: UTF8.self)
    #expect(!json.contains(secret))
    #expect(record.forDisk.title.contains(TypedText.placeholder))
    let plain = TaskRecord(id: "2", title: "open Safari", state: "done", started: Date(timeIntervalSince1970: 0), mode: "background")
    #expect(plain.forDisk.title == "open Safari")
    #expect(HistoryStore.cleaned([record]).1)  // an older file is rewritten masked
}

@Test func aRequestWithTypedTextIsNeverRemembered() {
    #expect(!AppState.memorable(title: #"type "hunter2" into the password field"#))
    #expect(AppState.memorable(title: "open Safari and find the weather"))
}

// MARK: 2. A record left active by an earlier session blocks nothing

@MainActor
@Test func anEarlierSessionsActiveRecordIsNotTheCurrentTask() {
    let state = sessionState("ai.skydive.app.session-fixes-current")
    state.tasks = [TaskRecord(id: "a", run: "s_old/1", title: "old", state: "active", started: Date(), mode: "background"),
                   TaskRecord(id: "b", title: "older, no run", state: "active", started: Date(), mode: "background")]
    state.brainSession = "s_new"
    #expect(state.current == nil)
    let updates = UpdateController(state: state, appURL: URL(fileURLWithPath: "/nonexistent/SkyDive.app"), current: "0.2.0")
    #expect(!updates.taskRunning)

    state.tasks.insert(TaskRecord(id: "c", run: "s_new/1", title: "new", state: "active", started: Date(), mode: "background"), at: 0)
    #expect(state.current?.id == "c")
    #expect(updates.taskRunning)
}

@Test func connectingStopsUnfinishedRecordsOfEarlierSessions() {
    let now = Date(timeIntervalSince1970: 500)
    var tasks = [TaskRecord(id: "a", run: "s_old/1", title: "old", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background"),
                 TaskRecord(id: "b", run: "s_old/2", title: "waiting", state: "queued", started: Date(timeIntervalSince1970: 0), mode: "background"),
                 TaskRecord(id: "c", title: "no run", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background"),
                 TaskRecord(id: "d", run: "s_new/1", title: "mine", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background"),
                 TaskRecord(id: "e", run: "s_old/3", title: "done", state: "done", started: Date(timeIntervalSince1970: 0),
                            ended: Date(timeIntervalSince1970: 10), mode: "background")]
    #expect(TaskBook.stopStale(session: "s_new", in: &tasks, now: now))
    #expect(tasks.map(\.state) == ["stopped", "stopped", "stopped", "active", "done"])
    #expect(tasks[0].ended == now && tasks[4].ended == Date(timeIntervalSince1970: 10))
    #expect(!TaskBook.stopStale(session: "s_new", in: &tasks, now: now))  // nothing left to stop
}

@Test func losingTheBrainStopsThisSessionsUnfinishedRecordsWithAReason() {
    let now = Date(timeIntervalSince1970: 500)
    var tasks = [TaskRecord(id: "a", run: "s_now/1", title: "running", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background"),
                 TaskRecord(id: "b", run: "s_now/2", title: "waiting", state: "queued", started: Date(timeIntervalSince1970: 0), mode: "background"),
                 TaskRecord(id: "c", run: "s_old/1", title: "other session", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background"),
                 TaskRecord(id: "d", run: "s_now/3", title: "done", state: "done", started: Date(timeIntervalSince1970: 0),
                            ended: Date(timeIntervalSince1970: 10), mode: "background")]
    #expect(TaskBook.stopOnDisconnect(session: "s_now", why: "The brain stopped", in: &tasks, now: now))
    #expect(tasks.map(\.state) == ["stopped", "stopped", "active", "done"])
    #expect(tasks[0].ended == now && tasks[3].ended == Date(timeIntervalSince1970: 10))
    #expect(tasks[0].ending == TaskEnding(status: "stopped", reason: "Lost the connection to the brain: The brain stopped"))
    #expect(tasks[3].ending == nil)
    #expect(!TaskBook.stopOnDisconnect(session: "s_now", why: "again", in: &tasks, now: now))  // nothing left to stop
    #expect(!TaskBook.stopOnDisconnect(session: nil, why: "never connected", in: &tasks, now: now))
}

@MainActor
@Test func connectResetsTheLabelAndTheWatches() {
    let state = sessionState("ai.skydive.app.session-fixes-connect")
    state.label = .working
    state.watches = [WatchUpdated(watchID: "w1", condition: "the export finishes", state: "watching")]
    state.connect()
    #expect(state.label == .idle)
    #expect(state.watches.isEmpty)
}

// MARK: 3. "Let the model see SkyDive" applies to the running session

@MainActor
@Test func lettingTheModelSeeSkyDiveReconnectsLikeTheOtherCaptureSettings() {
    var starts = 0
    let state = sessionState("ai.skydive.app.session-fixes-see") { starts += 1 }
    state.letModelSeeSkyDive = true  // no session yet: nothing to reconnect
    #expect(starts == 0)
    state.session = ClientSession(config: SessionConfig())
    state.letModelSeeSkyDive = false
    #expect(starts == 1)
    #expect(state.defaults.object(forKey: "seeSkyDive") as? Bool == false)
    state.letModelSeeSkyDive = false  // unchanged: no reconnect
    #expect(starts == 1)
}

// MARK: 5. A mode change strands nothing

@MainActor
@Test func aModeChangeDuringTheDryRunEndsItAndItsForcedMode() {
    var starts = 0
    let state = sessionState("ai.skydive.app.session-fixes-demo") { starts += 1 }
    state.mode = .background
    state.session = ClientSession(config: SessionConfig())
    state.demo = .running
    state.forcedMode = .dryRun
    state.pendingText = ["Find the most obvious button on screen and say what it does."]
    state.label = .thinking

    state.mode = .guide

    #expect(state.demo == .failed("The mode changed before the dry run finished."))
    #expect(state.forcedMode == nil && state.effectiveMode == .guide)
    #expect(state.pendingText.isEmpty)
    #expect(state.label == .idle)
    #expect(starts == 0)  // nothing left to send
}

@MainActor
@Test func aModeChangeSendsAWaitingRequestToTheNewSession() {
    var starts = 0
    let state = sessionState("ai.skydive.app.session-fixes-pending") { starts += 1 }
    state.mode = .background
    state.session = ClientSession(config: SessionConfig())  // still connecting: the request waits
    state.pendingText = ["open Safari"]

    state.mode = .guide

    #expect(starts == 1)  // reconnected
    #expect(state.pendingText == ["open Safari"])  // sent once the new session is up
    #expect(state.status == .connecting)
}
