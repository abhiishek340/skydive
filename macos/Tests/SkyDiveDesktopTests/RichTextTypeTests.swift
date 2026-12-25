import ApplicationServices
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// Background typing never sets the whole value of a rich-text editor that
/// already holds text: its value is plain text, so setting it flattened a
/// page's heading and list into lines and put the new text at the end (seen
/// live on a contenteditable demo page).
@Suite struct RichTextTypeTests {
    func executor() -> Executor {
        let ex = Executor(mode: .background, poster: RecordingPoster())
        ex.axTypeSettleTimeout = 0.02
        ex.axTypeSleep = { _ in }
        return ex
    }

    /// A field whose selected-text insert is accepted but has no effect (as in
    /// Chromium), so typing reaches the whole-value step.
    func field(value: String, rich: Bool, web: Bool, writes: @escaping (String, String) -> Void) -> Executor.AXTextField {
        var current = value
        var f = Executor.AXTextField(
            readValue: { current },
            isSettable: { _ in true },
            set: { attr, v in
                writes(attr, v)
                if attr == kAXValueAttribute { current = v }
                return true
            }
        )
        f.holdsStructure = { rich }
        f.inWebContent = web
        return f
    }

    @Test func aWebPagesRichEditorWithTextRefusesInsteadOfFlattening() {
        var valueWrites: [String] = []
        let f = field(value: "Go ahead, edit away!\nHere's a list", rich: true, web: true) { attr, v in
            if attr == kAXValueAttribute { valueWrites.append(v) }
        }
        let out = executor().axType(" Tested today", field: f, planned: [])
        #expect(out?.ok == false)
        #expect(out?.error == "rich_text_unreachable")
        #expect(valueWrites.isEmpty)  // the editor's content was never replaced
    }

    @Test func anAppsRichEditorWithTextFallsBackToKeys() {
        var valueWrites: [String] = []
        let f = field(value: "A document", rich: true, web: false) { attr, v in
            if attr == kAXValueAttribute { valueWrites.append(v) }
        }
        #expect(executor().axType(" more", field: f, planned: []) == nil)  // nil: key events next
        #expect(valueWrites.isEmpty)
    }

    @Test func anEmptyRichEditorStillTakesTheText() {
        var valueWrites: [String] = []
        let f = field(value: "\n", rich: true, web: true) { attr, v in
            if attr == kAXValueAttribute { valueWrites.append(v) }
        }
        let out = executor().axType("hello", field: f, planned: [])
        #expect(out?.ok == true && out?.via == "ax-value")
        #expect(valueWrites == ["hello"])
    }

    @Test func aPlainTextareaWithTextStillAppends() {
        var valueWrites: [String] = []
        let f = field(value: "first line", rich: false, web: true) { attr, v in
            if attr == kAXValueAttribute { valueWrites.append(v) }
        }
        let out = executor().axType(" more", field: f, planned: [])
        #expect(out?.ok == true)
        #expect(valueWrites == ["first line more"])
    }
}
