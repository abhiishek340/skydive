import AppKit
import Foundation
import SkyDiveDesktop
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// Settings simplified (UI spec section 4): removed controls fall back to
/// their defaults, merged controls drive the same settings as before, the
/// one-time migration resets what could no longer be seen, and every safety
/// and privacy control is still there.

@MainActor
private func freshStore(_ suite: String) -> UserDefaults {
    let store = UserDefaults(suiteName: suite)!  // never the real settings
    store.removePersistentDomain(forName: suite)
    return store
}

// MARK: - The migration

@MainActor
@Test func theMigrationClearsHiddenTuningButNeverTheNeverTouchList() {
    let suite = "ai.skydive.app.settings-migration-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    // What an earlier version stored: "never ask" (0), a context window,
    // compaction, SkyDive in the frames, the dead speed, and never-touch apps.
    BrainTuning(actMinConfidence: 0, contextTokens: 64_000, compactAt: 0.4, neverTouch: ["1Password", "com.example.bank"]).save(to: store)
    store.set(true, forKey: "seeSkyDive")
    store.set(1.0, forKey: "speed")

    let state = AppState(store: store)
    #expect(state.brainTuning == BrainTuning(neverTouch: ["1Password", "com.example.bank"]))
    #expect(!state.letModelSeeSkyDive)
    #expect(store.object(forKey: "speed") == nil)
    // The brain gets no tuning flag (its own defaults: asks when unsure at
    // 60%), and still every never-touch app, on its stdin.
    state.applyBrainSettings = {}
    let args = state.brainArguments
    #expect(!args.contains { $0.hasPrefix("--act-min-confidence") || $0.hasPrefix("--context-tokens") || $0.hasPrefix("--compact-at") })
    // Never-touch apps go down stdin, not in the arguments (P-31).
    #expect(!args.contains { $0.hasPrefix("--never-touch") })
    #expect(state.brainTuning.settingsLine == #"{"never_touch":["1Password","com.example.bank"]}"#)
    // Saved: the next launch reads the same.
    #expect(BrainTuning.load(from: store) == BrainTuning(neverTouch: ["1Password", "com.example.bank"]))
    #expect(!store.bool(forKey: "seeSkyDive"))
}

@MainActor
@Test func theMigrationRunsOnce() {
    let suite = "ai.skydive.app.settings-migration-once-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    _ = AppState(store: store)  // first launch of this version
    #expect(store.bool(forKey: AppState.simplifiedSettingsKey))
    // Set later (by `defaults write`, for example): a later launch keeps it.
    BrainTuning(actMinConfidence: 0.8, neverTouch: ["Banking"]).save(to: store)
    store.set(true, forKey: "seeSkyDive")
    let again = AppState(store: store)
    #expect(again.brainTuning == BrainTuning(actMinConfidence: 0.8, neverTouch: ["Banking"]))
    #expect(again.letModelSeeSkyDive)
}

// MARK: - Removed controls: their defaults

@MainActor
@Test func removedControlsUseTheirDefaults() {
    let suite = "ai.skydive.app.settings-defaults-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    let s = AppState(store: store)
    #expect(s.drawingOn && s.drawingsVisible)  // drawing on, and the model sees its drawings
    #expect(s.cursorSpeed == .normal)
    #expect(s.autoStartBrain)  // connect() starts the brain with the Keychain keys
    #expect(!s.voiceLocal)  // cloud speech unless a downloaded model is chosen
    #expect(!s.letModelSeeSkyDive)  // SkyDive's own windows stay out of the frames
    #expect(s.mode == .background)
    // Nothing extra goes to the brain: no Whisper server, no tuning, no
    // fallback. Only receipt pictures, off (P-25): the switch decides.
    #expect(s.brainArguments == ["--receipt-pictures=off"], "\(s.brainArguments)")
}

@MainActor
@Test func storedValuesOfRemovedControlsStayHonoured() {
    let suite = "ai.skydive.app.settings-honoured-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    store.set(false, forKey: "drawingOn")
    store.set(false, forKey: "autoStartBrain")
    store.set(true, forKey: "voiceLocal")
    store.set("slow", forKey: "cursorSpeed")
    let s = AppState(store: store)
    #expect(!s.drawingOn && !s.autoStartBrain && s.voiceLocal && s.cursorSpeed == .slow)
    #expect(s.voiceKeptLocal)  // Live stays refused, as before
    #expect(s.brainArguments == BrainLaunch.Voice(local: true, language: "", model: "").serveArguments + ["--receipt-pictures=off"])
}

// MARK: - Merged controls

@MainActor
@Test func theCompanionPickerDrivesShowAndFollow() {
    let suite = "ai.skydive.app.settings-companion-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    let s = AppState(store: store)
    #expect(s.companionPresence == .followsPointer)
    s.companionPresence = .staysPut
    #expect(s.showBuddy && !s.followCursor && !s.overlay.model.followPointer)
    s.companionPresence = .hidden
    #expect(!s.showBuddy && !s.overlay.model.visible)
    #expect(s.companionPresence == .hidden)
    s.companionPresence = .followsPointer
    #expect(s.showBuddy && s.followCursor)
    #expect(store.bool(forKey: "showBuddy") && store.bool(forKey: "followCursor"))
}

@MainActor
@Test func theSharePickerDrivesCaptureModeAndDisplays() {
    let suite = "ai.skydive.app.settings-share-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    let s = AppState(store: store)
    #expect(s.shareScope == .thisDisplay)
    s.shareScope = .allDisplays
    #expect(s.captureMode == .screen && s.shareAllDisplays)
    s.shareScope = .oneApp
    #expect(s.captureMode == .app)
    #expect(s.shareScope == .oneApp)  // all displays never applies to one app
    s.shareScope = .thisDisplay
    #expect(s.captureMode == .screen && !s.shareAllDisplays)
}

@Test func timeToDecideKeepsAStoredValueOutsideTheChoices() {
    #expect(AppState.countdownChoices(current: 3) == [3, 5, 10])
    #expect(AppState.countdownChoices(current: 10) == [3, 5, 10])
    #expect(AppState.countdownChoices(current: 7) == [3, 5, 7, 10])
    #expect(AppState.countdownChoices(current: 1) == [1, 3, 5, 10])
}

// MARK: - Privacy: who receives data

@MainActor
@Test func fallbackPlannersAreNamedWhereverRecipientsAre() {
    KeychainStore.service = "ai.skydive.settings-tests"  // never the real keys (no OpenAI key here)
    let suite = "ai.skydive.app.settings-fallback-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    let s = AppState(store: store)
    s.applyBrainSettings = {}
    s.provider = "Anthropic"
    s.model = "claude-haiku-5-5"
    #expect(s.shownRecipients == ["Anthropic"])
    s.setFallback("Gemini", on: true)
    // The fallback gets the same frames when it answers: in the disclosure
    // recipients (so consent covers it), the Agent footer and the notes line.
    #expect(s.shownRecipients == ["Anthropic", "Google"])
    #expect(s.notesRecipients == ["Anthropic", "Google"])
    #expect(notesLine(s).contains("Anthropic and Google"))
    #expect(s.brainArguments.contains("--fallback"))
    // Saved in this store only, and read back from it.
    #expect(AppState(store: store).fallbackProviders == ["Gemini"])
    // At most three, in the order chosen.
    for p in ["OpenAI", "DeepSeek", "OpenRouter"] { s.setFallback(p, on: true) }
    #expect(s.fallbackProviders == ["Gemini", "OpenAI", "DeepSeek"])
    s.setFallback("Gemini", on: false)
    #expect(s.fallbackProviders == ["OpenAI", "DeepSeek"])
}

@MainActor
@Test func aNewFallbackCompanyNeedsConsentBeforeAnyFrame() {
    KeychainStore.service = "ai.skydive.settings-tests"
    let suite = "ai.skydive.app.settings-fallback-consent-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    let s = AppState(store: store)
    s.applyBrainSettings = {}
    s.provider = "OpenAI"
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    #expect(s.disclosureAccepted)
    s.setFallback("Anthropic", on: true)
    #expect(!s.disclosureAccepted)  // connect() shows the disclosure first
    var shown = false
    s.showDisclosure = { shown = true }
    s.connect()
    #expect(shown && s.needsDisclosure && s.status == .off)
}

// MARK: - Settings window

@MainActor
@Test func settingsHasFourToolbarTabsAndOpensOnTheOneAskedFor() {
    let suite = "ai.skydive.app.settings-tabs-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    _ = NSApplication.shared
    let s = AppState(store: store)
    #expect(SettingsTab.allCases.map(\.title) == ["General", "Agent", "Voice", "Privacy"])
    #expect(SettingsTabs.all(state: s).map(\.symbol) == ["gearshape", "sparkles", "waveform", "hand.raised"])
    var shown = 0
    s.showSettings = { shown += 1 }
    s.openSettings(tab: .agent)
    #expect(shown == 1 && s.settingsTab == .agent)
    let tabs = SettingsTabController(state: s, snapshot: true)
    #expect(tabs.tabStyle == .toolbar)
    #expect(tabs.tabViewItems.map(\.label) == ["General", "Agent", "Voice", "Privacy"])
    #expect(tabs.selectedTabViewItemIndex == 1)
    s.openSettings(tab: .privacy)  // while open: the window follows
    #expect(tabs.selectedTabViewItemIndex == 3)
}

@MainActor
@Test func messagesNameTheNewSettingsPlaces() {
    KeychainStore.service = "ai.skydive.settings-tests"
    let suite = "ai.skydive.app.settings-messages-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    let s = AppState(store: store)
    s.provider = "Anthropic"
    #expect(s.missingKey == "Anthropic needs an API key.")
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    s.brainURL = "http://not-a-brain"
    s.connect()
    #expect(s.brainNote?.contains("Settings > Agent") == true)
    #expect(s.brainNote?.contains("Settings > Brain") == false)
}

/// Every control's setting still reaches the session or the brain.
@MainActor
@Test func safetyAndPrivacyControlsStillApply() {
    let suite = "ai.skydive.app.settings-safety-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    let s = AppState(store: store)
    #expect(s.confirmRisky && s.countdown == 3 && !s.driveConsent && s.pointerTolerance == .standard)
    s.mode = .drive
    #expect(s.effectiveMode == .background)  // no consent: never Drive
    s.driveConsent = true
    s.mode = .drive
    s.driveConsent = false  // revoked in Settings > Privacy > Safety
    #expect(s.mode == .background)
    s.countdown = 10
    #expect(AppState(store: store).countdown == 10)
    s.pointerTolerance = .assistive
    #expect(AppState(store: store).pointerTolerance == .assistive)
}

/// Every shortcut recorder takes effect at once, Dictate included (it used
/// to wait for the next launch).
@MainActor
@Test func changingAnyShortcutRegistersThemAgain() {
    let suite = "ai.skydive.app.settings-shortcut-tests"
    let store = freshStore(suite)
    defer { store.removePersistentDomain(forName: suite) }
    let s = AppState(store: store)
    var registered = 0
    s.shortcutsChanged = { registered += 1 }
    s.companion.dictate = Shortcut(keyCode: 2, modifiers: [.control, .option])
    #expect(registered == 1)
    s.companion.stop = Shortcut(keyCode: 1, modifiers: [.control, .option])
    #expect(registered == 2)
    s.companion.microphoneUID = "usb"  // not a shortcut: nothing to register
    #expect(registered == 2)
}

// MARK: - Empty states

/// An empty Memory sheet says what will appear there, not only "No Memories".
@Test func anEmptyMemorySheetSaysWhatWillAppear() {
    let hint = MemorySheet.emptyHint
    #expect(hint.contains("recent tasks") && hint.contains("preferences"))
    #expect(hint.hasSuffix("."))
}
