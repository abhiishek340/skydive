import Foundation
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// history.json keeps no typed text; the live popover still shows it (S-12).
@Test func historyOnDiskHidesTypedText() throws {
    let secret = "hunter2-Zq9Zq9"
    let typed = Step(id: "c1", line: #"type "\#(secret)""#, text: Step.words(for: #"type "\#(secret)""#), status: .done)
    let element = Step(id: "c2", line: #"type #3 "\#(secret)""#, text: Step.words(for: #"type #3 "\#(secret)""#), status: .done)
    let click = Step(id: "c3", line: "click 10 20", text: "Clicked", status: .done)
    #expect(typed.text.contains(secret))  // in memory, while the task runs
    var record = TaskRecord(id: "1", title: "log in", state: "done", started: Date(timeIntervalSince1970: 0), mode: "background")
    record.steps = [typed, element, click]

    let data = try JSONEncoder().encode([record.forDisk])
    let json = String(decoding: data, as: UTF8.self)
    #expect(!json.contains(secret))
    #expect(record.forDisk.steps.map(\.text) == ["Typed text", "Typed text", "Clicked"])
    #expect(record.forDisk.steps[2] == click)  // other steps are untouched
}

/// Copy Log puts the steps on the clipboard: typed text is masked there too.
@Test func copyLogHidesTypedText() {
    let secret = "hunter2-Zq9Zq9"
    var record = TaskRecord(id: "1", title: "log in", state: "done", started: Date(timeIntervalSince1970: 0), mode: "background")
    record.steps = [
        Step(id: "c1", line: #"type "\#(secret)""#, text: Step.words(for: #"type "\#(secret)""#), status: .done),
        Step(id: "c2", line: #"write "\#(secret)""#, text: "Typed", status: .done),
        Step(id: "c3", line: "click 10 20", text: "Clicked", status: .done),
    ]
    let log = HistoryView.logText(record)
    #expect(!log.contains(secret))
    #expect(log.contains("click 10 20"))
}
