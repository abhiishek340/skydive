import Foundation
import SkyDiveCore
import Testing
@testable import SkyDiveApp

@Test func historyDetailIgnoresASelectionHiddenBySearch() {
    let date = Date(timeIntervalSince1970: 0)
    let unrelated = TaskRecord(id: "1", title: "Shopping", state: "done", started: date, mode: "dryRun")
    let matching = TaskRecord(id: "2", title: "Draft notes", state: "done", started: date, mode: "dryRun")

    #expect(HistoryView.detailTask(from: [unrelated, matching], matching: "NOTES", selection: unrelated.id)?.id == matching.id)
    #expect(HistoryView.detailTask(from: [unrelated], matching: "notes", selection: unrelated.id) == nil)
    #expect(HistoryView.detailTask(from: [unrelated, matching], matching: "", selection: unrelated.id)?.id == unrelated.id)
}

@Test func historySearchIgnoresLeadingAndTrailingWhitespace() {
    let date = Date(timeIntervalSince1970: 0)
    let unrelated = TaskRecord(id: "1", title: "Shopping", state: "done", started: date, mode: "dryRun")
    let matching = TaskRecord(id: "2", title: "Draft notes", state: "done", started: date, mode: "dryRun")
    let tasks = [unrelated, matching]

    #expect(HistoryView.filter(tasks, matching: "  draft notes\n") == [matching])
    #expect(HistoryView.detailTask(from: tasks, matching: "\t \n", selection: unrelated.id)?.id == unrelated.id)
    #expect(HistoryView.filter(tasks, matching: "draft  notes").isEmpty)
}

@Test func historyDetailLeadsWithPlainWords() {
    let start = Date()
    var t = TaskRecord(id: "1", title: "Search", state: "done", started: start, ended: start.addingTimeInterval(12.3), mode: "dry-run")
    t.steps = [Step(id: "a", line: "click 712 116", text: "Clicked the search field", status: .done),
               Step(id: "b", line: "scroll 0 -5", text: "", status: .done)]
    #expect(HistoryView.meta(t).hasPrefix("Today "))
    #expect(HistoryView.meta(t).hasSuffix(" · Dry Run · 2 steps · 12 s"))
    #expect(HistoryView.words(t.steps[0]) == "Clicked the search field")
    #expect(HistoryView.words(t.steps[1]) == "scroll 0 -5")  // no words recorded: the line is all there is
    t.steps.removeLast()
    #expect(HistoryView.meta(t).contains(" · 1 step · "))
}

@MainActor @Test func historyEndingNoticeOnlyWhenNotPlainDone() {
    var t = TaskRecord(id: "1", title: "Send", state: "stopped", started: Date(), mode: "background")
    #expect(HistoryView.endingNotice(t)?.text == "Stopped.")
    t.ending = TaskEnding(status: "stuck", reason: "No Attach button.")
    #expect(HistoryView.endingNotice(t)?.text == "Stuck. No Attach button.")
    t.ending = TaskEnding(status: "timeout", reason: "  ")
    #expect(HistoryView.endingNotice(t)?.text == "Timed out.")
    // The brain's reason is the sentence itself: never "Stopped: Stopped".
    t.ending = TaskEnding(status: "stopped", reason: "You declined press cmd+delete")
    #expect(HistoryView.endingNotice(t)?.text == "Stopped. You declined press cmd+delete")
    t.ending = TaskEnding(status: "stopped", reason: "Stopped")
    #expect(HistoryView.endingNotice(t)?.text == "Stopped.")
    t.ending = TaskEnding(status: "error", reason: "Failed")
    #expect(HistoryView.endingNotice(t)?.text == "Failed.")
    t.state = "done"
    t.ending = TaskEnding(status: "done", reason: "Sent.")
    #expect(HistoryView.endingNotice(t) == nil)
}
