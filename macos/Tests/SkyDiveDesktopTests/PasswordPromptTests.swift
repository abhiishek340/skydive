import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// The confirm pill shows the brain's summary as sent: it never rebuilds
/// the text from a command line. For typing into a password field the
/// brain sends only the character count (`type 7 characters (into a
/// password field)`, engine/tests/policy/test_gate_secure_rects.py), so the
/// typed text never reaches the screen. Offline: dry-run, no capture, the
/// overlay is never shown.
@MainActor @Suite struct PasswordPromptTests {
    @Test func thePillShowsTheBrainsSummaryVerbatim() {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg, overlay: OverlayController())
        let m = s.overlay!.model
        let summary = "type 7 characters (into a password field)"
        s.handle(Envelope(type: EventType.confirmRequest, ts: 0,
                          data: ["confirm_id": "k1", "cmd_id": "c1", "summary": .string(summary), "countdown_s": 10]))
        #expect(m.confirm?.summary == summary)
        #expect(m.confirm.map { !$0.summary.contains("\"") } == true)
        let pill = ConfirmPill(summary: m.confirm!.summary, remaining: 5, total: 10, onApprove: {}, onCancel: {})
        #expect(pill.summary == summary)
    }
}
