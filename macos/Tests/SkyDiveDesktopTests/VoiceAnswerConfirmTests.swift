import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// Answering a confirmation by voice (T9.5): pressing push to talk must not
/// close the prompt. Leaving the waiting state answers no, so the talk key
/// used to decline every prompt before the spoken yes was heard (seen live:
/// "Send this to Alex" … "Yes." was declined, and "Yes." became a new task).
@MainActor @Suite struct VoiceAnswerConfirmTests {
    final class Box { var answers: [(String, Bool)] = [] }

    func asking() -> (ClientSession, BuddyModel, Box) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg, overlay: OverlayController())
        let box = Box()
        let m = s.overlay!.model
        m.onConfirm = { id, ok in box.answers.append((id, ok)) }
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Waiting for you"]))
        s.handle(Envelope(type: EventType.confirmRequest, ts: 0,
                          data: ["confirm_id": "k1", "cmd_id": "c1", "summary": "press \"Send\" — say yes or no", "countdown_s": 15, "voice": true]))
        #expect(m.confirm?.id == "k1" && m.state == .waiting)
        return (s, m, box)
    }

    @Test func theTalkKeyKeepsThePromptOpen() {
        let (_, m, box) = asking()
        m.talking(true)
        m.talking(false)
        #expect(m.confirm?.id == "k1" && m.state == .waiting)
        #expect(box.answers.isEmpty)  // nothing answered: the spoken word does
    }

    @Test func theBrainClosesItWhenTheSpokenAnswerArrives() {
        let (s, m, box) = asking()
        m.talking(true)
        m.talking(false)
        s.handle(Envelope(type: EventType.confirmClosed, ts: 0, data: ["confirm_id": "k1", "approved": true, "by": "voice"]))
        #expect(m.confirm == nil && m.state == .working)
        #expect(box.answers.isEmpty)  // the brain answered it; the client sends no second reply
    }

    @Test func aSayYesOrNoHintKeepsThePromptOpen() {
        let (s, m, box) = asking()
        s.handle(Envelope(type: EventType.error, ts: 0, data: ["code": "confirm_voice", "message": "Say yes or no, or answer on screen"]))
        #expect(m.confirm?.id == "k1" && m.state == .waiting)
        #expect(m.bubble?.text == "Say yes or no, or answer on screen")
        #expect(box.answers.isEmpty)
    }

    @Test func withoutAPromptTheTalkKeyStillShowsListeningAndThinking() {
        let m = BuddyModel()
        m.talking(true)
        #expect(m.state == .listening)
        m.talking(false)
        #expect(m.state == .thinking)
    }

    @Test func withoutAPromptAnErrorStillShowsAsAnError() {
        let m = BuddyModel()
        m.notice("No speech heard")
        #expect(m.state == .error)
    }
}
