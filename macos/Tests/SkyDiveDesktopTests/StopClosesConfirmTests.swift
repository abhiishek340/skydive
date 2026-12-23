import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// A stop while a confirmation shows closes the prompt, answered no once.
/// The brain sends no `confirm.closed` for a stop (the spec does not ask for
/// one); its next label ("Paused" after a stop, "Listening" when the task
/// ends) closes it (engine/tests/gateway/test_stop_during_confirmation.py).
/// Stop and Esc twice close it at once, without waiting for that label.
/// Offline: dry-run, no capture, the overlay is never shown.
@MainActor @Suite struct StopClosesConfirmTests {
    final class Box { var answers: [(String, Bool)] = []; var sent: [Envelope] = [] }

    func asking() -> (ClientSession, BuddyModel, Box) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg, overlay: OverlayController())
        let box = Box()
        s.connection.sentTap = { box.sent.append($0) }
        let m = s.overlay!.model
        m.onConfirm = { id, ok in box.answers.append((id, ok)) }  // start() sends these as confirm.reply
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Waiting for you"]))
        s.handle(Envelope(type: EventType.confirmRequest, ts: 0,
                          data: ["confirm_id": "k1", "cmd_id": "c1", "summary": "type \"hunter2\"", "countdown_s": 10]))
        #expect(m.confirm?.id == "k1" && m.state == .waiting)
        return (s, m, box)
    }

    @Test func theBrainsPausedLabelAfterAStopClosesThePrompt() {
        let (s, m, box) = asking()
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Paused"]))
        #expect(m.confirm == nil && m.state == .paused)
        #expect(box.answers.count == 1 && box.answers[0] == ("k1", false))
    }

    @Test func theTaskEndingClosesThePrompt() {
        let (s, m, box) = asking()
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Listening"]))
        #expect(m.confirm == nil)
        #expect(box.answers.count == 1 && box.answers[0] == ("k1", false))
    }

    @Test func stopClosesThePromptAtOnce() {
        let (s, m, box) = asking()
        s.userStop()
        #expect(m.confirm == nil && m.state == .paused)
        #expect(box.answers.count == 1 && box.answers[0] == ("k1", false))
        // The brain hears the stop first; its "Paused" then answers nothing twice.
        #expect(box.sent.contains { $0.type == EventType.inputNack })
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Paused"]))
        #expect(box.answers.count == 1)
    }

    @Test func escTwiceClosesThePromptAtOnce() {
        let (s, m, box) = asking()
        s.userInput(.killAll)
        #expect(m.confirm == nil && m.state == .paused)
        #expect(box.answers.count == 1 && box.answers[0] == ("k1", false))
    }

    @Test func stopWithNoPromptAnswersNothing() {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg, overlay: OverlayController())
        var answers = 0
        s.overlay!.model.onConfirm = { _, _ in answers += 1 }
        s.userStop()
        #expect(answers == 0 && s.overlay!.model.state == .paused)
    }
}
