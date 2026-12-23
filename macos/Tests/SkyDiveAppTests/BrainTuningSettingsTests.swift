import Foundation
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// P-16, P-12: the brain settings reach the brain the app starts, and a
/// change restarts it once, the way a model change does.

@MainActor
private func tuningState(_ suite: String) -> (AppState, UserDefaults)? {
    guard let store = UserDefaults(suiteName: suite) else { return nil }
    store.removePersistentDomain(forName: suite)
    return (AppState(store: store), store)
}

@MainActor
@Test func brainTuningIsPassedToTheBrainTheAppStarts() {
    let suite = "ai.skydive.app.brain-tuning-args-tests"
    guard let (state, store) = tuningState(suite) else { return }
    defer { store.removePersistentDomain(forName: suite) }
    state.applyBrainSettings = {}
    #expect(!state.brainArguments.contains { $0.hasPrefix("--act-min-confidence") || $0.hasPrefix("--never-touch") })

    state.setBrainTuning(BrainTuning(actMinConfidence: 0.8, contextTokens: 32_000, compactAt: 0.5, neverTouch: ["1Password"]))
    let args = state.brainArguments
    for flag in ["--act-min-confidence=0.8", "--context-tokens=32000", "--compact-at=0.5"] {
        #expect(args.contains(flag), "\(flag)")
    }
    // P-31: never-touch apps reach the brain on stdin, never as arguments `ps` shows.
    #expect(!args.contains { $0.hasPrefix("--never-touch") || $0.contains("1Password") })
    #expect(state.brainTuning.settingsLine == #"{"never_touch":["1Password"]}"#)
    // Saved in the injected store and read back by the next launch.
    #expect(AppState(store: store).brainTuning == state.brainTuning)
}

@MainActor
@Test func aTuningChangeRestartsTheBrainOnceAndNoChangeRestartsNothing() async throws {
    let suite = "ai.skydive.app.brain-tuning-restart-tests"
    guard let (state, store) = tuningState(suite) else { return }
    defer { store.removePersistentDomain(forName: suite) }
    var applied = 0
    state.applyBrainSettings = { applied += 1 }
    state.tuningRestartDelay = 0.05

    // A slider drag: several changes in a row restart once.
    for v in [0.65, 0.7, 0.75] { state.setBrainTuning(BrainTuning(actMinConfidence: v)) }
    try await Task.sleep(for: .milliseconds(400))
    #expect(applied == 1)

    // The same flags again, or a value the brain would refuse: nothing to restart.
    state.setBrainTuning(BrainTuning(actMinConfidence: 0.75))
    state.setBrainTuning(BrainTuning(actMinConfidence: 0.75, compactAt: 0))
    try await Task.sleep(for: .milliseconds(400))
    #expect(applied == 1)

    var t = state.brainTuning
    t.neverTouch = BrainTuning.adding("Banking", to: t.neverTouch)
    state.setBrainTuning(t)
    try await Task.sleep(for: .milliseconds(400))
    #expect(applied == 2)
}
