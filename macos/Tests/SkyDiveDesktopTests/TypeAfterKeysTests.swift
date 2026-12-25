import ApplicationServices
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// Background typing right after keys to the same app: a Return posted to a
/// process is handled later, so the field can still show the text that Return
/// submits. The next line must not be typed on top of it (seen live in a to-do
/// app: "call the bankwater plants").
@Suite struct TypeAfterKeysTests {
    func executor(now: TimeInterval, keysAt: TimeInterval) -> (Executor, () -> Int) {
        let ex = Executor(mode: .background, poster: RecordingPoster())
        ex.axTypeSettleTimeout = 0.03
        var sleeps = 0
        ex.axTypeSleep = { _ in sleeps += 1 }
        ex.uptime = { now }
        ex.lastProcessKeysAt = keysAt
        return (ex, { sleeps })
    }

    @Test func textRightAfterAReturnGoesIntoTheClearedField() {
        let (ex, _) = executor(now: 100, keysAt: 99.99)  // keys 10 ms ago
        var reads = 0
        var written: String?
        let field = Executor.AXTextField(
            readValue: {
                if let written { return written }
                reads += 1
                return reads == 1 ? "call the bank" : ""  // the page clears it a moment later
            },
            isSettable: { $0 == kAXValueAttribute },
            set: { _, value in written = value; return true }
        )
        let out = ex.axType("water plants", field: field, planned: [])
        #expect(out?.ok == true)
        #expect(written == "water plants")
    }

    @Test func withoutRecentKeysTheFieldIsReadOnceAndKept() {
        let (ex, sleeps) = executor(now: 100, keysAt: 98)  // keys 2 s ago
        var written: String?
        let field = Executor.AXTextField(
            readValue: { written ?? "draft " },
            isSettable: { $0 == kAXValueAttribute },
            set: { _, value in written = value; return true }
        )
        #expect(ex.axType("more", field: field, planned: []).map(\.ok) == true)
        #expect(written == "draft more")
        #expect(sleeps() == 0)
    }

    @Test func aFieldThatKeepsItsTextAfterTheKeysIsKept() {
        // A search box keeps its text after Return: typing goes on after it,
        // after one extra read, not the whole wait.
        let (ex, sleeps) = executor(now: 100, keysAt: 99.9)
        var written: String?
        let field = Executor.AXTextField(
            readValue: { written ?? "socks" },
            isSettable: { $0 == kAXValueAttribute },
            set: { _, value in written = value; return true }
        )
        #expect(ex.axType(" white", field: field, planned: []).map(\.ok) == true)
        #expect(written == "socks white")
        #expect(sleeps() == 1)
    }
}
