import Foundation
import SkyDiveCore
import Testing
@testable import SkyDiveApp

private func step(_ id: String, _ line: String) -> Step {
    Step(id: id, line: line, text: line, status: .done)
}

@Test func aRestartedBrainStartsANewRecordForTheSameTaskID() {
    var tasks: [TaskRecord] = []
    let first = Date(timeIntervalSince1970: 1000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "open Google Chrome"), session: "s_a", mode: "background", in: &tasks, now: first)
    TaskBook.record(step("c_000000000001", "press cmd+space"), session: "s_a", in: &tasks)
    TaskBook.update(TaskUpdated(taskID: "1", state: "done", title: "open Google Chrome"), session: "s_a", mode: "background", in: &tasks, now: first.addingTimeInterval(5))

    // The brain restarts: task "1" and command c_000000000001 again.
    let second = Date(timeIntervalSince1970: 2000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "search YouTube"), session: "s_b", mode: "drive", in: &tasks, now: second)
    TaskBook.record(step("c_000000000001", "click 10 10"), session: "s_b", in: &tasks)
    TaskBook.update(TaskUpdated(taskID: "1", state: "done", title: "search YouTube"), session: "s_b", mode: "drive", in: &tasks, now: second.addingTimeInterval(3))

    #expect(tasks.count == 2)
    let new = tasks[0], old = tasks[1]
    #expect(new.id != old.id)
    #expect(new.title == "search YouTube" && new.mode == "drive" && new.started == second)
    #expect(new.ended == second.addingTimeInterval(3))
    #expect(new.steps.map(\.line) == ["click 10 10"])
    #expect(old.title == "open Google Chrome" && old.mode == "background" && old.started == first)
    #expect(old.ended == first.addingTimeInterval(5))
    #expect(old.steps.map(\.line) == ["press cmd+space"])
}

@Test func stepsAndClocksIgnoreStaleRecordsFromHistory() {
    // An older record (raw task id, no run) left "active" when the app quit.
    var tasks = [TaskRecord(id: "1", title: "old", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background",
                            steps: [step("c_000000000001", "press cmd+space")])]
    TaskBook.record(step("c_000000000001", "type x"), session: "s_b", in: &tasks)
    #expect(tasks[0].steps.map(\.line) == ["press cmd+space"])
    #expect(TaskBook.stepIndex(cmd: "c_000000000001", session: "s_b", in: tasks) == nil)

    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "new"), session: "s_b", mode: "drive", in: &tasks)
    TaskBook.record(step("c_000000000001", "type x"), session: "s_b", in: &tasks)
    #expect(tasks.count == 2)
    #expect(tasks[0].steps.map(\.line) == ["type x"])
    #expect(tasks[1].steps.map(\.line) == ["press cmd+space"])
    #expect(TaskBook.stepIndex(cmd: "c_000000000001", session: "s_b", in: tasks)! == (0, 0))
}

@Test func olderHistoryFilesStillLoad() throws {
    let json = """
    [{"id":"2","title":"open Google Chrome","state":"done","started":700000000,"ended":700000010,"mode":"background","notes":[],
      "steps":[{"id":"c_000000000001","line":"press cmd+space","text":"Pressed cmd+space","status":"done","ok":true,"via":"pid-events"}]}]
    """
    let tasks = try JSONDecoder().decode([TaskRecord].self, from: Data(json.utf8))
    #expect(tasks.count == 1 && tasks[0].id == "2" && tasks[0].run == nil && tasks[0].steps.count == 1)
}

@Test func taskHistoryRetainsOnlyNewestFinishedRunsWithoutDroppingPendingRuns() {
    let start = Date(timeIntervalSince1970: 1000)
    var tasks = (1...200).map { number in
        TaskRecord(id: String(number), title: "Finished", state: "done", started: start, ended: start, mode: "guide")
    }
    tasks += [
        TaskRecord(id: "active", run: "test/active", title: "Active", state: "active", started: start, mode: "guide"),
        TaskRecord(id: "queued", run: "test/queued", title: "Queued", state: "queued", started: start, mode: "guide"),
    ]
    TaskBook.update(TaskUpdated(taskID: "new", state: "done", title: "New"), session: "test", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 202)
    #expect(tasks.first?.title == "New")
    #expect(!tasks.contains { $0.id == "200" })
    #expect(tasks.suffix(2).map(\.id) == ["active", "queued"])

    TaskBook.update(TaskUpdated(taskID: "active", state: "done", title: "Active"), session: "test", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201)
    #expect(tasks.last?.id == "queued")
}

@Test func anUnfinishedRecordOfAnEarlierSessionCountsTowardTheHistoryLimit() {
    let start = Date(timeIntervalSince1970: 1000)
    // The app quit mid-task last time: that record stays "active" for good.
    let stale = TaskRecord(id: "stale", run: "old/1", title: "Interrupted", state: "active", started: start, mode: "guide")
    var tasks = [stale] + (1...199).map { number in
        TaskRecord(id: String(number), title: "Finished", state: "done", started: start, ended: start, mode: "guide")
    }
    TaskBook.update(TaskUpdated(taskID: "a", state: "done", title: "A"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 200 && tasks.contains { $0.id == "stale" })
    TaskBook.update(TaskUpdated(taskID: "b", state: "active", title: "B"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201)  // this session's active run is outside the limit
    TaskBook.update(TaskUpdated(taskID: "c", state: "done", title: "C"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201 && tasks.contains { $0.title == "B" })
    #expect(!tasks.contains { $0.id == "199" })
    for n in 0..<200 {
        TaskBook.update(TaskUpdated(taskID: "d\(n)", state: "done", title: "D"), session: "new", mode: "guide", in: &tasks, now: start)
    }
    #expect(!tasks.contains { $0.id == "stale" })
    #expect(tasks.contains { $0.title == "B" && $0.state == "active" })
}

// T8.2: how a task ended travels with task.updated and stays on its record.
@Test func aTaskRecordKeepsHowItEndedAndForgetsItWhenReactivated() throws {
    var tasks: [TaskRecord] = []
    let now = Date(timeIntervalSince1970: 1000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "reply to Anna"), session: "s_a", mode: "drive", in: &tasks, now: now)
    #expect(tasks[0].ending == nil)
    let json = #"{"task_id": 1, "state": "stopped", "title": "reply to Anna", "ending": {"status": "timeout", "reason": "Task exceeded its time limit"}}"#
    let stopped = try JSONDecoder().decode(TaskUpdated.self, from: Data(json.utf8))
    TaskBook.update(stopped, session: "s_a", mode: "drive", in: &tasks, now: now)
    #expect(tasks[0].ending == TaskEnding(status: "timeout", reason: "Task exceeded its time limit"))
    #expect(tasks[0].ending?.headline == "Timed out")
    #expect(HistoryView.rowCaption(tasks[0]).hasSuffix(" · Timed out"))

    // A later update without an ending (an older brain) keeps the one it had.
    TaskBook.update(TaskUpdated(taskID: "1", state: "stopped", title: "reply to Anna"), session: "s_a", mode: "drive", in: &tasks, now: now)
    #expect(tasks[0].ending?.status == "timeout")
    // Re-activated: it runs again, the old ending no longer applies.
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "reply to Anna"), session: "s_a", mode: "drive", in: &tasks, now: now)
    #expect(tasks[0].ending == nil)
}

@Test func aDoneTaskCaptionIsJustItsTimeAndOlderRecordsStillLoad() throws {
    let done = TaskRecord(id: "1", title: "t", state: "done", started: Date(timeIntervalSince1970: 0), mode: "drive",
                          ending: TaskEnding(status: "done", reason: "Done"))
    #expect(!HistoryView.rowCaption(done).contains("·"))
    // history.json written before T8.2 has no "ending".
    let old = #"[{"id": "1", "title": "t", "state": "stopped", "started": 0, "mode": "drive", "notes": [], "steps": []}]"#
    let records = try JSONDecoder().decode([TaskRecord].self, from: Data(old.utf8))
    #expect(records[0].ending == nil)
    // Its row says how it ended, as its detail ("Stopped.") does, not only the time beside a red cross.
    #expect(HistoryView.rowCaption(records[0]).hasSuffix(" · Stopped"))
}

@Test func everyEndingHasItsOwnHeadline() {
    let statuses = ["done", "asked", "unverified", "max_turns", "timeout", "stopped", "stuck", "error"]
    let headlines = statuses.map { TaskEnding(status: $0, reason: "").headline }
    #expect(Set(headlines).count == statuses.count)
    #expect(!headlines.contains("Ended"))
}

// T10.1: no typed text at rest, in steps, notes or the ending, and older files are cleaned.
@Test func historyOnDiskNeverKeepsTypedText() {
    let canary = "canary-secret-4471"
    var r = TaskRecord(id: "1", title: "write it", state: "stopped", started: Date(timeIntervalSince1970: 0), mode: "drive",
                       notes: ["instant: type \"\(canary)\" (ok)"],
                       ending: TaskEnding(status: "error", reason: "type \"\(canary)\" failed"))
    r.steps = [Step(id: "c1", line: "type \"\(canary)\"", text: "Typed \"\(canary)\"", status: .done),
               Step(id: "c2", line: "type #3 \"\(canary)\"", text: "Typed \"\(canary)\"", status: .done),
               Step(id: "c3", line: "click 10 10", text: "Clicked", status: .done)]
    let (clean, changed) = HistoryStore.cleaned([r])
    #expect(changed)
    let json = String(decoding: (try? JSONEncoder().encode(clean)) ?? Data(), as: UTF8.self)
    #expect(!json.contains(canary))
    #expect(clean[0].steps[2].line == "click 10 10")  // nothing else changes
    #expect(HistoryStore.cleaned(clean).1 == false)  // already clean: the file is not rewritten
}

// T10.2: a task's receipt reaches its record, stays masked on disk, and exports as Markdown.
@Test func aReceiptIsAttachedMaskedAndExported() throws {
    var tasks: [TaskRecord] = []
    let now = Date(timeIntervalSince1970: 1000)
    TaskBook.update(TaskUpdated(taskID: "3", state: "done", title: "reply to Anna"), session: "s_a", mode: "background", in: &tasks, now: now)
    let json = #"""
    {"task_id": 3, "receipt": {"request": "reply to Anna", "mode": "background", "planner": "fake", "status": "done",
     "reason": "Done: replied", "turns": 1, "commands": 2,
     "lines": [{"turn": 1, "line": "click 530 62", "verdict": "confirm", "result": "ok", "asked": true, "approved": true},
               {"turn": 1, "line": "type \"leaked words\"", "verdict": "allow", "result": "ok"}],
     "lines_left_out": 0, "confirmations": {"asked": 1, "approved": 1},
     "done_check": {"p": 0.93, "threshold": 0.5, "expected": "replied"}, "evidence": ["match: To 'Anna Lee'"]}}
    """#
    let r = try JSONDecoder().decode(TaskReceipt.self, from: Data(json.utf8))
    TaskBook.attach(r, session: "s_a", in: &tasks)
    #expect(tasks[0].receipt?.lines.count == 2)
    // On disk the typed line is masked, whatever the brain sent.
    let disk = String(decoding: try JSONEncoder().encode([tasks[0].forDisk]), as: UTF8.self)
    #expect(!disk.contains("leaked words"))
    let md = tasks[0].forDisk.receipt!.markdown(title: "reply to Anna", started: now)
    #expect(md.contains("| 1 | `click 530 62` | confirm | ok (you approved) |"))
    #expect(md.contains("Done check: p=0.93 (threshold 0.5)"))
    #expect(md.contains("Evidence (app text is untrusted):") && !md.contains("leaked words"))
    // Another session's task with the same id is never touched.
    TaskBook.attach(TaskReceipt(taskID: "3", receipt: r.receipt), session: "s_b", in: &tasks)
    #expect(tasks.count == 1)
}

// T11.1: a queued request is listed as waiting, never as a finished (failed) recent task.
@Test func queuedRequestsAreWaitingNotRecent() {
    var tasks: [TaskRecord] = []
    let now = Date(timeIntervalSince1970: 1000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "first"), session: "s_a", mode: "drive", in: &tasks, now: now)
    TaskBook.update(TaskUpdated(taskID: "2", state: "queued", title: "second"), session: "s_a", mode: "drive", in: &tasks, now: now)
    TaskBook.update(TaskUpdated(taskID: "3", state: "queued", title: "third"), session: "s_a", mode: "drive", in: &tasks, now: now)
    let queued = tasks.filter { $0.state == "queued" }
    #expect(queued.count == 2)
    #expect(!tasks.filter { $0.state != "active" && $0.state != "queued" }.contains { $0.state == "queued" })
    #expect(Array(queued.reversed()).map(\.title) == ["second", "third"])  // oldest first
}

// P-30: a waiting request the brain holds for the user (after a failure or a
// restart) is marked paused; once it runs, or the queue goes on, it is not.
@Test func pausedWaitingRequestsAreMarkedAndNeverKeptAsPaused() throws {
    var tasks: [TaskRecord] = []
    let now = Date(timeIntervalSince1970: 1000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "queued", title: "Reply to Anna", paused: true), session: "s_a",
                    mode: "drive", in: &tasks, now: now)
    #expect(tasks[0].paused)
    TaskBook.update(TaskUpdated(taskID: "1", state: "queued", title: "Reply to Anna"), session: "s_a", mode: "drive",
                    in: &tasks, now: now)
    #expect(!tasks[0].paused)
    TaskBook.update(TaskUpdated(taskID: "1", state: "queued", title: "Reply to Anna", paused: true), session: "s_a",
                    mode: "drive", in: &tasks, now: now)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "Reply to Anna"), session: "s_a", mode: "drive",
                    in: &tasks, now: now)
    #expect(!tasks[0].paused)
    // history.json never keeps it: a record read back belongs to a session that is gone.
    tasks[0].paused = true
    let back = try JSONDecoder().decode(TaskRecord.self, from: JSONEncoder().encode(tasks[0]))
    #expect(!back.paused)
}

// T11.4: the popover lists running watches; an ended one drops off.
@Test func watchesAreListedWhileTheyRun() {
    var list: [WatchUpdated] = []
    list = AppState.applying(WatchUpdated(watchID: "w1", condition: "the export finishes", state: "watching"), to: list)
    list = AppState.applying(WatchUpdated(watchID: "w2", condition: "Anna replies", state: "watching"), to: list)
    #expect(list.map(\.watch_id) == ["w1", "w2"])
    list = AppState.applying(WatchUpdated(watchID: "w1", condition: "the export finishes", state: "seen", checks: 4), to: list)
    #expect(list.map(\.watch_id) == ["w2"])
}
