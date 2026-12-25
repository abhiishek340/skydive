import CoreGraphics
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// A prompt whose countdown runs out was not declined by the user: the session
/// tells the brain it timed out (seen live: "You declined press #16" after the
/// 3 s default ran out while nobody looked). A click on Cancel is still a no.
@Suite struct ConfirmTimeOutTests {
    final class Answers {
        var plain: [(String, Bool)] = []
        var timedOut: [String] = []
    }

    func model(_ a: Answers) -> BuddyModel {
        let m = BuddyModel()
        m.onConfirm = { id, ok in a.plain.append((id, ok)) }
        m.onConfirmTimedOut = { a.timedOut.append($0) }
        return m
    }

    @Test func aCountdownThatRunsOutIsReportedAsATimeOut() throws {
        let a = Answers(), m = model(a)
        m.requestConfirm(id: "c1", summary: "Press Delete", countdown: 3)
        let start = try #require(m.confirm?.start)
        m.advance(pointer: .zero, now: start + 1)
        #expect(m.confirm != nil && a.timedOut.isEmpty)  // still waiting
        m.advance(pointer: .zero, now: start + 3.5)
        #expect(m.confirm == nil)
        #expect(a.timedOut == ["c1"])
        #expect(a.plain.isEmpty)  // never also sent as the user's no
    }

    @Test func cancelIsStillTheUsersNo() {
        let a = Answers(), m = model(a)
        m.requestConfirm(id: "c2", summary: "Press Delete", countdown: 3)
        m.answerConfirm(false)
        #expect(a.plain.count == 1 && a.plain[0].0 == "c2" && a.plain[0].1 == false)
        #expect(a.timedOut.isEmpty)
    }

    @Test func withoutTheTimeOutHandlerItIsANoAsBefore() throws {
        let m = BuddyModel()
        var plain: [(String, Bool)] = []
        m.onConfirm = { id, ok in plain.append((id, ok)) }
        m.requestConfirm(id: "c3", summary: "Press Delete", countdown: 3)
        let start = try #require(m.confirm?.start)
        m.advance(pointer: .zero, now: start + 3.5)
        #expect(plain.count == 1 && plain[0].1 == false)
    }

    @Test func theReplyCarriesTheFlagOnlyWhenItTimedOut() throws {
        let enc = JSONEncoder()
        let timed = String(decoding: try enc.encode(ConfirmReply(confirmID: "c", approved: false, timedOut: true)), as: UTF8.self)
        #expect(timed.contains("\"timed_out\":true"))
        let plain = String(decoding: try enc.encode(ConfirmReply(confirmID: "c", approved: false)), as: UTF8.self)
        #expect(!plain.contains("timed_out"))
    }
}
