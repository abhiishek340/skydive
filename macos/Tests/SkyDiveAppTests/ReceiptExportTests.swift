import Foundation
import SkyDiveCore
import SkyDiveDesktop
import Testing
@testable import SkyDiveApp

// P-15: History exports a finished task's receipt as text or JSON, masked as history.json is.

private let canary = "hunter2-Zq9Zq9"
private let key = "sk-ant-api03-AbCdEfGhIjKlMnOpQrSt"

private func finishedTask() throws -> TaskRecord {
    let start = Date(timeIntervalSince1970: 1_000)
    var t = TaskRecord(id: "u1", run: "s_a/3", title: #"type "\#(canary)" into Mail"#, state: "stopped",
                       started: start, ended: start.addingTimeInterval(12.34), mode: "background")
    t.steps = [
        Step(id: "c1", line: "click 530 62", text: "Clicked", status: .done, see: 100, think: 300),
        Step(id: "c2", line: #"type "\#(canary)""#, text: Step.words(for: #"type "\#(canary)""#), status: .done, act: 50),
        Step(id: "c3", line: "press cmd+return", text: "Pressed cmd+return", status: .failed, ok: false),
    ]
    t.notes = [#"type "\#(canary)""#]
    t.ending = TaskEnding(status: "stuck", reason: #"Stuck after type "\#(canary)" with key \#(key)"#)
    let json = #"""
    {"request": "type \"\#(canary)\" into Mail", "mode": "background", "planner": "fake", "status": "stuck",
     "reason": "Stuck", "turns": 2, "commands": 3,
     "lines": [{"turn": 1, "line": "click 530 62", "verdict": "confirm", "result": "ok", "asked": true, "approved": true},
               {"turn": 1, "line": "type \"\#(canary)\"", "verdict": "allow", "result": "ok"},
               {"turn": 2, "line": "press cmd+return", "verdict": "deny", "result": "blocked", "asked": true, "approved": false}],
     "lines_left_out": 4, "confirmations": {"asked": 2, "approved": 1},
     "done_check": {"p": 0.12, "threshold": 0.5, "expected": "sent"},
     "evidence": ["match: To 'Anna Lee'", "header api_key=\#(key)"]}
    """#
    t.receipt = try JSONDecoder().decode(Receipt.self, from: Data(json.utf8))
    return t
}

@Test func receiptExportMasksTypedTextAndKeysInBothFormats() throws {
    let t = try finishedTask()
    #expect(t.steps[1].text.contains(canary))  // the live record still has it
    let e = ReceiptExport(t)
    for out in [e.text, e.json] {
        #expect(!out.contains(canary))
        #expect(!out.contains(key))
        #expect(!out.contains("AbCdEfGhIjKl"))
    }
    // Steps are masked exactly as history.json masks them.
    let disk = t.forDisk.steps
    #expect(e.steps.map(\.line) == disk.map(\.line))
    #expect(e.steps.map(\.words) == disk.map(\.text))
    #expect(e.steps[1].line == #"type "[typed text]""#)
    #expect(e.title == #"type "[typed text]" into Mail"#)
    #expect(e.ending?.reason.contains("[redacted]") == true)
    #expect(e.evidence == ["match: To 'Anna Lee'", "header api_key=[redacted]"])
}

@Test func receiptExportTextListsStepsEndingPolicyAndEvidence() throws {
    let text = ReceiptExport(try finishedTask()).text
    let lines = text.components(separatedBy: "\n")
    #expect(lines[0] == "SkyDive receipt")
    #expect(lines.contains("Started: 1970-01-01T00:16:40Z"))
    #expect(lines.contains("Ended: 1970-01-01T00:16:52Z (12.3 s)"))
    #expect(lines.contains { $0.hasPrefix("Ending: Stuck (stuck). Stuck after type \"[typed text]\"") })
    #expect(lines.contains("  1. ok      click 530 62 (Clicked), 0.40 s"))
    #expect(lines.contains(#"  2. ok      type "[typed text]" (Typed text), 0.05 s"#))
    #expect(lines.contains("  3. failed  press cmd+return (Pressed cmd+return), 0.00 s"))
    #expect(lines.contains("Policy: 2 turns, 3 commands, 2 asked, 1 approved, done check p=0.12 (threshold 0.50)"))
    #expect(lines.contains("  turn 1  click 530 62  confirm -> ok, you approved"))
    #expect(lines.contains("  turn 2  press cmd+return  deny -> blocked, you declined"))
    #expect(lines.contains("  4 more lines are in the brain's run log."))
    #expect(lines.contains("Evidence (app text is untrusted)"))
    #expect(lines.contains("  - match: To 'Anna Lee'"))
    #expect(text.hasSuffix(ReceiptExport.footer + "\n"))
}

@Test func receiptExportJSONHasOnlyKnownFieldsAndRoundTrips() throws {
    let e = ReceiptExport(try finishedTask())
    let data = Data(e.json.utf8)
    let obj = try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
    #expect(Set(obj.keys) == ["title", "started", "ended", "seconds", "mode", "state", "ending", "steps", "summary", "policy", "evidence"])
    #expect(try JSONDecoder().decode(ReceiptExport.self, from: data) == e)
    #expect(e.json == ReceiptExport(try finishedTask()).json)  // stable output
    #expect(e.policy[1].approved == nil && e.policy[1].asked == nil)
    #expect(e.summary?.lines_left_out == 4)
}

@Test func receiptExportWithoutBrainReceiptOrEnding() {
    // An instant command or an older record: steps only, no receipt, no ending.
    var t = TaskRecord(id: "u2", title: "scroll down", state: "done", started: Date(timeIntervalSince1970: 0), mode: "drive")
    t.steps = [Step(id: "c1", line: "scroll 0 -5", text: "Scrolled", status: .done)]
    let e = ReceiptExport(t)
    #expect(e.summary == nil && e.policy.isEmpty && e.evidence.isEmpty && e.ended == nil)
    #expect(e.text.contains("Ending: done, no reason recorded"))
    #expect(!e.text.contains("Policy:") && !e.text.contains("Evidence"))
    #expect(HistoryView.finished(t))
    t.state = "active"
    #expect(!HistoryView.finished(t))
}

@Test func receiptFileNamesCarryNoTitle() {
    var cal = Calendar(identifier: .gregorian)
    cal.timeZone = .current
    let d = cal.date(from: DateComponents(year: 2026, month: 12, day: 22, hour: 14, minute: 5))!
    #expect(ReceiptFormat.text.fileName(started: d) == "SkyDive receipt 2026-12-22 1405.txt")
    #expect(ReceiptFormat.json.fileName(started: d) == "SkyDive receipt 2026-12-22 1405.json")
}

@Test func keyRedactionLeavesOrdinaryWordsAlone() {
    #expect(ReceiptExport.redacted("open the desk-organizer list") == "open the desk-organizer list")
    #expect(ReceiptExport.redacted("token sk-or-v1-abcdefghij end") == "token [redacted] end")
    #expect(ReceiptExport.redacted(#"password: "s3cret!!""#) == #"password: "[redacted]""#)
}

/// Every key shape the brain scrubs is scrubbed on the way out too: the
/// title (the user's own words) and the app's errors never went through the
/// brain. Groq and Hugging Face keys used to survive the export.
private func rep(_ s: String, _ n: Int) -> String { String(repeating: s, count: n) }
private let engineKeyShapes: [String] = [
    "sk-ant-api03-" + rep("A1b2", 20),
    "sk-proj-" + rep("Zz9_", 20),
    "sk-or-v1-" + rep("0f", 32),
    "AIza" + rep("Sy-", 12),
    "gsk_" + rep("Gq7", 17),
    "hf_" + rep("Hf3", 12),
    "glpat-" + rep("Gl4", 8),
    "GOCSPX-" + rep("Go5", 10),
    "npm_" + rep("Np6", 12),
    "Bearer " + rep("tok", 8),
]

@Test(arguments: engineKeyShapes)
func receiptExportRedactsEveryEngineKeyShape(_ secret: String) {
    let tail = String(secret.suffix(12))
    let out = ReceiptExport.redacted("set it up with \(secret) please")
    #expect(!out.contains(tail) && out.contains("[redacted]"), "\(out)")
}

private final class BrokenPasteboard: PasteboardWriting {
    func write(_ text: String) -> Bool { false }
}

@Test func savingAReceiptReportsAWriteError() throws {
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-receipt-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: dir) }
    let ok = dir.appendingPathComponent("r.txt")
    #expect(ReceiptMenuItems.write("receipt\n", to: ok) == nil)
    #expect(try String(contentsOf: ok, encoding: .utf8) == "receipt\n")
    // A folder that is not there: the save fails, and says so.
    let why = ReceiptMenuItems.write("receipt\n", to: dir.appendingPathComponent("missing/r.txt"))
    #expect(why?.hasPrefix("Couldn't save") == true)
    #expect(why?.contains("r.txt") == false, "\(why ?? "")")  // a short cause, not macOS's long sentence
}

/// The notice sits on one line beside Export and Done: the usual causes in
/// a few words, macOS's sentence only for the rest.
@Test func aFailedSaveSaysWhyInAFewWords() {
    func why(_ code: Int) -> String { ReceiptMenuItems.failure(NSError(domain: NSCocoaErrorDomain, code: code)) }
    #expect(why(NSFileWriteNoPermissionError) == "Couldn't save there: no permission.")
    #expect(why(NSFileNoSuchFileError) == "Couldn't save: the folder is gone.")
    #expect(why(NSFileWriteOutOfSpaceError) == "Couldn't save: the disk is full.")
    #expect(why(NSFileWriteVolumeReadOnlyError) == "Couldn't save: the disk is read-only.")
    for code in [NSFileWriteNoPermissionError, NSFileNoSuchFileError, NSFileWriteOutOfSpaceError, NSFileWriteVolumeReadOnlyError] {
        #expect(why(code).count <= 40)
    }
    let other = ReceiptMenuItems.failure(NSError(domain: NSPOSIXErrorDomain, code: 5,
                                                 userInfo: [NSLocalizedDescriptionKey: "Input/output error."]))
    #expect(other == "Couldn't save the receipt. Input/output error.")
}

@MainActor @Test func copyingAReceiptReportsAPasteboardError() throws {
    #expect(ReceiptMenuItems.copy(try finishedTask(), as: .text, to: BrokenPasteboard()) == "Couldn't copy the receipt.")
}

@Test func receiptSheetListsOnlyAsksAndDenials() throws {
    // Allowed lines repeat the steps, so the sheet leaves them to the export.
    let e = ReceiptExport(try finishedTask())
    #expect(ReceiptExport.notable(e.policy).map(\.line) == ["click 530 62", "press cmd+return"])
    let allowed = ReceiptExport.PolicyLine(turn: 1, line: "click 1 2", policy: "allow", result: "failed")
    #expect(ReceiptExport.notable([allowed]).isEmpty)
    #expect(e.text.contains(#"  turn 1  type "[typed text]"  allow -> ok"#))  // the export keeps every line
}
