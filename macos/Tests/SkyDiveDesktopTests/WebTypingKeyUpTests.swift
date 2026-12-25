import ApplicationServices
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// Text written into a web page's field through accessibility is followed by
/// one Shift press to the page's process. The page sees `input` and `change`
/// but no key, and a date picker that reads typed text only on a key up kept
/// no date, so it wiped the field when its calendar closed (seen live on a
/// practice form: the date read right until the next click).
@Suite struct WebTypingKeyUpTests {
    /// Calls `onKeyUp` when a key-up is posted, so a test can act as a page
    /// that reformats the field on that key.
    final class Poster: EventPoster {
        var log: [(OSEvent, PostTarget)] = []
        var onKeyUp: () -> Void = {}
        func post(_ e: OSEvent, to target: PostTarget) throws {
            log.append((e, target))
            if e.kind == .keyUp { onKeyUp() }
        }
    }

    func executor(_ poster: Poster) -> Executor {
        let ex = Executor(mode: .background, poster: poster)
        ex.axTypeSettleTimeout = 0.02
        ex.axTypeSleep = { _ in }
        return ex
    }

    /// A field whose selected-text insert has no effect (as in Chromium for an
    /// empty field) unless `insertWorks`, so typing may reach the value step.
    func field(web: Bool, pid: pid_t = 4242, insertWorks: Bool = false, value: @escaping () -> String,
               write: @escaping (String) -> Void) -> Executor.AXTextField
    {
        var f = Executor.AXTextField(
            readValue: value,
            isSettable: { _ in true },
            set: { attr, v in
                if attr == kAXValueAttribute { write(v) }
                if attr == kAXSelectedTextAttribute, insertWorks { write(value() + v) }
                return true
            }
        )
        f.inWebContent = web
        f.pid = pid
        return f
    }

    func keys(_ poster: Poster) -> [String] {
        poster.log.map { e, target in
            "\(e.kind == .keyDown ? "down" : e.kind == .keyUp ? "up" : "\(e.kind)") \(e.key ?? "-") \(target)"
        }
    }

    @Test func aWebFieldGetsAShiftPressAfterTheValueIsSet() {
        let poster = Poster()
        var current = ""
        let f = field(web: true, value: { current }, write: { current = $0 })
        let out = executor(poster).axType("03/15/2026", field: f, planned: [])
        #expect(out?.ok == true && out?.via == "ax-value")
        #expect(current == "03/15/2026")
        #expect(keys(poster) == ["down shift process(4242)", "up shift process(4242)"])
        // Down carries the Shift flag and up clears it: the page sees a whole press.
        #expect(poster.log.first?.0.flags != 0)
        #expect(poster.log.last?.0.flags == 0)
    }

    @Test func aWebFieldGetsAShiftPressAfterAnInsertToo() {
        let poster = Poster()
        var current = "hello"
        let f = field(web: true, insertWorks: true, value: { current }, write: { current = $0 })
        let out = executor(poster).axType(" world", field: f, planned: [])
        #expect(out?.ok == true && out?.via == "ax-insert")
        #expect(keys(poster).count == 2)
    }

    @Test func anAppsFieldGetsNoKey() {
        let poster = Poster()
        var current = ""
        let f = field(web: false, value: { current }, write: { current = $0 })
        #expect(executor(poster).axType("notes", field: f, planned: [])?.ok == true)
        #expect(poster.log.isEmpty)
    }

    @Test func noKeyWhenNothingWasTyped() {
        let poster = Poster()
        let f = field(web: true, value: { "" }, write: { _ in })  // the page refuses every write
        #expect(executor(poster).axType("x", field: f, planned: []) == nil)
        #expect(poster.log.isEmpty)
    }

    @Test func noKeyAfterARefusedRichEditor() {
        let poster = Poster()
        var f = field(web: true, value: { "Heading\nA list" }, write: { _ in })
        f.holdsStructure = { true }
        #expect(executor(poster).axType(" more", field: f, planned: [])?.error == "rich_text_unreachable")
        #expect(poster.log.isEmpty)
    }

    @Test func noKeyOnceTheCommandWasStopped() {
        let poster = Poster()
        var current = ""
        var typed = false
        let f = field(web: true, value: { current }, write: { current = $0; typed = true })
        let ex = executor(poster)
        ex.isCurrent = { !typed }  // stopped right after the text went in
        _ = ex.axType("abc", field: f, planned: [])
        #expect(poster.log.isEmpty)
    }

    @Test func theReportedTextIsWhatThePageMadeOfItAfterTheKey() {
        let poster = Poster()
        var current = ""
        poster.onKeyUp = { if current == "3/5/26" { current = "03/05/2026" } }  // the page reformats on key up
        let f = field(web: true, value: { current }, write: { current = $0 })
        let ex = executor(poster)
        ex.uptime = { 100 }
        let out = ex.axType("3/5/26", field: f, planned: [])
        #expect(out?.observed["value"] == "03/05/2026")
    }
}
