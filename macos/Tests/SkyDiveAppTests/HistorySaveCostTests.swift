import Foundation
import SkyDiveCore
import SkyDiveDesktop
import Testing
@testable import SkyDiveApp

/// What a History save costs with a full History, and how AppState's saves
/// are coalesced (HistorySaver): a running task changed its record several
/// times a step and each change rewrote all of history.json on the main
/// thread. Measured (debug build, M-series Mac, December 2026): 200 records
/// of 40 steps, 1.28 MB on disk, ~130 ms a save, ~110 ms of it masking typed text.
@Suite struct HistorySaveCostTests {
    static func full(records: Int = 200, steps: Int = 40) -> [TaskRecord] {
        (0..<records).map { i in
            var r = HistoryFileTests.record(i)
            r.title = "search for flights to Lisbon number \(i) and type \"secret \(i)\""
            r.steps = (0..<steps).map { j in
                var s = Step(id: "c_\(i)_\(j)", line: j % 3 == 0 ? "type \"hello \(j)\"" : "click \(j) \(j)",
                             text: "Clicked", status: .done)
                s.see = 12; s.send = 3; s.think = 400; s.act = 9; s.app = 120; s.check = 30
                return s
            }
            return r
        }
    }

    /// Every write a saver made, from its queue.
    final class Writes: @unchecked Sendable {
        private let lock = NSLock()
        private var all: [[TaskRecord]] = []
        func add(_ t: [TaskRecord]) { lock.lock(); all.append(t); lock.unlock() }
        var list: [[TaskRecord]] { lock.lock(); defer { lock.unlock() }; return all }
    }

    static func saver(_ w: Writes, delay: TimeInterval = 0.2, enabled: Bool = true) -> HistorySaver {
        HistorySaver(delay: delay, enabled: { enabled }, write: { t, _ in w.add(t) })
    }

    @Test func aFullHistorySaveStaysUnderItsBudget() throws {
        let (dir, url) = HistoryFileTests.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        let records = Self.full()
        var ms: [Double] = []
        for _ in 0..<3 {
            let t0 = Date()
            HistoryStore.save(records, session: "s", to: url)
            ms.append(Date().timeIntervalSince(t0) * 1000)
        }
        let size = try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int ?? 0
        print("history save, 200 records x 40 steps: \(ms.map { Int($0) }) ms, \(size) bytes")
        #expect(HistoryStore.load(from: url).count == 200)
        // ~130 ms here: the limit catches a save that became many times slower.
        #expect(ms.min()! < 3_000, "\(ms)")
    }

    @MainActor
    @Test func changesWhileATaskRunsAreWrittenOnceWithTheNewest() async throws {
        let w = Writes()
        let saver = Self.saver(w)
        let records = Self.full(records: 3, steps: 2)
        for n in 1...50 { saver.later(Array(records.prefix(n % 3 + 1)), session: "s") }
        #expect(w.list.isEmpty, "nothing is written while changes keep coming")
        try await Task.sleep(for: .milliseconds(600))
        saver.flush()
        #expect(w.list.count == 1)
        #expect(w.list.first?.count == 50 % 3 + 1, "the newest records")
    }

    @MainActor
    @Test func aTaskEndIsWrittenAtOnceAndReplacesThePendingSave() async throws {
        let w = Writes()
        let saver = Self.saver(w)
        let records = Self.full(records: 2, steps: 1)
        saver.later([records[0]], session: "s")
        saver.now(records, session: "s")
        saver.flush()  // waits for the queue only: the end needs no timer
        #expect(w.list.map(\.count) == [2])
        try await Task.sleep(for: .milliseconds(600))
        saver.flush()
        #expect(w.list.map(\.count) == [2], "the replaced save never runs")
    }

    @MainActor
    @Test func quittingWritesThePendingSave() {
        let w = Writes()
        let saver = Self.saver(w, delay: 60)
        saver.later(Self.full(records: 4, steps: 1), session: "s")
        saver.flush()
        #expect(w.list.map(\.count) == [4])
        saver.flush()
        #expect(w.list.count == 1, "nothing is written twice")
    }

    @MainActor
    @Test func aDisabledStoreWritesNothing() async throws {
        let w = Writes()
        let saver = Self.saver(w, delay: 0.05, enabled: false)
        saver.later(Self.full(records: 1, steps: 1), session: "s")
        saver.now(Self.full(records: 1, steps: 1), session: "s")
        try await Task.sleep(for: .milliseconds(200))
        saver.flush()
        #expect(w.list.isEmpty)
    }

    @MainActor
    @Test func theMainThreadNoLongerPaysForTheSave() async throws {
        let (dir, url) = HistoryFileTests.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        let saver = HistorySaver(delay: 0.05, enabled: { true }, write: { HistoryStore.save($0, session: $1, to: url) })
        let records = Self.full()
        let t0 = Date()
        for _ in 0..<20 { saver.later(records, session: "s") }
        saver.now(records, session: "s")
        let ms = Date().timeIntervalSince(t0) * 1000
        saver.flush()
        print("20 progress saves and a task end, on the main thread: \(Int(ms)) ms")
        #expect(ms < 100, "\(ms) ms")  // was 21 full saves, ~2.7 s
        #expect(HistoryStore.load(from: url).count == 200)
    }

    @MainActor
    @Test func appStateWritesATasksProgressSoonAndItsEndAtOnce() async throws {
        let suite = "ai.skydive.tests.history-saver"
        let store = try #require(UserDefaults(suiteName: suite))
        store.removePersistentDomain(forName: suite)
        defer { store.removePersistentDomain(forName: suite) }
        let s = AppState(store: store)
        s.tasks = []
        let w = Writes()
        s.history = Self.saver(w, delay: 0.3)
        s.brainSession = "s1"
        s.taskUpdated(TaskUpdated(taskID: "1", state: "active", title: "open Notes", origin: "user"))
        for n in 0..<10 {
            let cmd = "c_\(n)"
            let line = #"{"cmd_id": "\#(cmd)", "line": "click 1 1", "seq": 1, "frame_seq": 1, "mode": "background"}"#
            s.commandDone(try JSONDecoder().decode(WireCommand.self, from: Data(line.utf8)), ExecOutcome(ok: true, via: "test"))
            s.clock(try JSONDecoder().decode(ClockReport.self, from: Data(#"{"cmd_id": "\#(cmd)", "obs": 3}"#.utf8)))
        }
        s.history.flush()
        #expect(w.list.map(\.count) == [1], "ten steps' clocks and the start: one write, when flushed")
        s.taskUpdated(TaskUpdated(taskID: "1", state: "done", title: "open Notes", origin: "user"))
        s.history.flush()  // the queue only: the end was written at once
        #expect(w.list.count == 2)
        #expect(w.list.last?.first?.state == "done" && w.list.last?.first?.steps.count == 10)
    }
}
