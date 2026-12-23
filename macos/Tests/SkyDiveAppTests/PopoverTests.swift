import AppKit
import Foundation
import SwiftUI
import SkyDiveCore
import SkyDiveDesktop
import Testing
@testable import SkyDiveApp

/// An AppState on its own settings suite: no Keychain, no brain, no history.
@MainActor
private func popoverState(_ suite: String) -> AppState {
    KeychainStore.service = "ai.skydive.popover-tests"  // never the real keys
    let store = UserDefaults(suiteName: suite)!  // never the real settings
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store)
    s.keyIsSaved = { _ in true }
    s.chatgptSignIn = .missing
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.tasks = []
    return s
}

/// The popover shows at most one notice in its slot, highest priority first;
/// the background-control safety warning (S-07) is pinned outside the slot,
/// so no other notice and no "+N" cycling can hide it.
@MainActor
@Suite struct PopoverNoticeTests {
    @Test func theSlotOrdersNoticesBrainModelProblemShortcutUpdate() {
        let s = popoverState("ai.skydive.tests.popover.order")
        s.status = .unreachable("refused")
        s.keyIsSaved = { _ in false }  // OpenAI without a key: the model notice
        s.lastProblem = "Mail did not answer."
        s.shortcutNote = "⌃Space is used by macOS."
        s.updateNote = "SkyDive 9 is available."
        let ids = PopoverView(state: s).slotNotices.sorted { $0.priority < $1.priority }.map(\.id)
        #expect(ids == ["brain", "model", "problem", "shortcut", "update"])
    }

    @Test func copyingAProblemNeverCopiesTypedText() {
        let message = "“type 'don't tell: hunter2-Zq9'” did not run: no app is in front"
        let copied = PopoverView.clipboardText(problem: message)
        #expect(!copied.contains("hunter2") && copied.contains(TypedText.placeholder), "\(copied)")
        #expect(PopoverView.clipboardText(problem: "Mail did not answer.") == "Mail did not answer.")
    }

    @Test func theTakeoverWarningIsPinnedAndNeverInTheCyclingSlot() {
        let s = popoverState("ai.skydive.tests.popover.takeover")
        s.session = ClientSession(config: SessionConfig())  // never started
        s.takeoverNote = "Moving the mouse will not stop Background tasks."
        s.status = .unreachable("refused")
        s.lastProblem = "The brain stopped answering."
        let view = PopoverView(state: s)
        #expect(view.pinnedNotice?.id == "takeover")
        #expect(!view.slotNotices.contains { $0.id == "takeover" })
        #expect(view.pinnedNotice?.row.actions.count == 1)  // Open Settings…, and no dismiss
        #expect(view.pinnedNotice?.row.actions.allSatisfy { $0.id != NoticeAction.dismiss {}.id } == true)
        s.session = nil  // the note belongs to a session
        #expect(PopoverView(state: s).pinnedNotice == nil)
    }

    @Test func connectedAndReadyShowsNoBrainNotice() {
        let s = popoverState("ai.skydive.tests.popover.ready")
        s.status = .connected
        #expect(PopoverView(state: s).brainNotice == nil)
        s.status = .connecting
        #expect(PopoverView(state: s).brainNotice?.row.busy == true)  // a spinner, no action
        s.status = .unreachable("refused")
        #expect(PopoverView(state: s).brainNotice?.row.actions.count == 1)  // Retry
    }

    @Test func idleWithNothingPendingIsOnlyTheFieldAndTheBar() {
        let s = popoverState("ai.skydive.tests.popover.idle")
        let view = PopoverView(state: s)
        #expect(!view.hasActivity)
        #expect(!view.hasNotice)
        #expect(s.recent.isEmpty)  // Recent is hidden when empty
        s.answer = "42"
        #expect(PopoverView(state: s).hasActivity)
    }

    @Test func theDataCaptionIsShortAndNamesWhereFramesGo() {
        let s = popoverState("ai.skydive.tests.popover.caption")
        #expect(PopoverView(state: s).dataCaption == "Screen → OpenAI")
        s.captureMode = .app
        s.privateApp = "Safari"
        #expect(PopoverView(state: s).dataCaption == "Safari → OpenAI")
    }
}

/// The menu-bar text: the short recipient line only while SkyDive is active
/// (which includes an open microphone, so hands-free stays indicated).
@Test func menuBarTextOnlyWhileActive() {
    #expect(MenuBarTitle.text(connected: true, active: false, title: "Screen → OpenAI") == "")
    #expect(MenuBarTitle.text(connected: true, active: true, title: "Screen → OpenAI") == " Screen → OpenAI")
    #expect(MenuBarTitle.text(connected: false, active: true, title: "Screen → OpenAI") == "")
    let handsFree = MenuBarActivity(label: .idle, microphoneOpen: true)
    #expect(MenuBarTitle.text(connected: true, active: handsFree.isActive, title: "Screen → OpenAI") == " Screen → OpenAI")
}

@Suite struct ConfirmStripWordsTests {
    /// The waiting step sits right under the strip: when it already says what is asked, the strip
    /// asks the question; a summary that says more (who, what) is kept, as the thing to approve.
    @Test func theStripDoesNotRepeatTheWaitingStep() {
        #expect(ConfirmControls.words(summary: "Press Search", step: "Press Search") == "Allow this step?")
        #expect(ConfirmControls.words(summary: "Press search ", step: "Press Search") == "Allow this step?")
        #expect(ConfirmControls.words(summary: "Send the weekly report to everyone", step: "Press Send")
            == "Send the weekly report to everyone")
        #expect(ConfirmControls.words(summary: "Press Search", step: nil) == "Press Search")
    }
}

/// What the confirm strip asks must be readable: a long summary wraps to a
/// second line in the popover instead of being cut to its first words.
@MainActor
@Suite struct ConfirmStripLayoutTests {
    func height(_ summary: String) -> CGFloat {
        let model = BuddyModel()
        model.requestConfirm(id: "t", summary: summary, countdown: 8)
        let width = Theme.Metric.popoverWidth - 2 * Theme.Space.l
        let host = NSHostingView(rootView: ConfirmControls(model: model, time: Date()).frame(width: width))
        return host.fittingSize.height
    }

    @Test func aLongSummaryWrapsInsteadOfTruncating() {
        let short = height("Press Search")
        let long = height("Send the message to everyone on the Design team list")
        #expect(short > 0)
        #expect(long > short + 8)  // a second line of 13 pt text
    }
}
