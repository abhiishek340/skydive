import Foundation
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// history.json in a temp folder: round trip, masking at rest, the cap, and
/// files that are damaged, partial, hand-edited or from another version.
/// Never the user's own file: the suite runs with HistoryStore disabled.
@Suite struct HistoryFileTests {
    static func temp() -> (URL, URL) {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("history-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return (dir, dir.appendingPathComponent("history.json"))
    }

    static func record(_ i: Int, state: String = "done", session: String = "s_old") -> TaskRecord {
        TaskRecord(id: "id-\(i)", run: "\(session)/\(i)", title: "task \(i)", state: state,
                   started: Date(timeIntervalSince1970: TimeInterval(1_000_000 + i)),
                   ended: state == "done" ? Date(timeIntervalSince1970: TimeInterval(1_000_010 + i)) : nil, mode: "background",
                   notes: ["note \(i)"], steps: [Step(id: "c\(i)", line: "click 1 1", text: "Clicked", status: .done)],
                   ending: TaskEnding(status: "done", reason: "ok"), origin: i % 2 == 0 ? "user" : "model")
    }

    @Test func theSuiteNeverTouchesTheUsersHistory() {
        #expect(HistoryStore.isTestProcess)
        #expect(!HistoryStore.enabled)
        #expect(HistoryStore.load().isEmpty)
        #expect(AppState.memoryDirectory != MemoryStore.defaultDirectory)
    }

    @Test func aRoundTripIsOwnerOnly() throws {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        let records = (0..<5).map { Self.record($0) }
        HistoryStore.save(records, session: "s_new", to: url)
        #expect(HistoryStore.load(from: url) == records)
        let mode = try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
        #expect(mode == 0o600)
    }

    @Test func typedTextIsMaskedOnDiskButNothingElse() throws {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        let canary = "canary-7781"
        var r = Self.record(1)
        r.title = "type \"\(canary)\" in the search box"
        r.steps.append(Step(id: "t", line: "type \"\(canary)\"", text: "Typed \"\(canary)\"", status: .done))
        HistoryStore.save([r], session: "s", to: url)
        let raw = try String(contentsOf: url, encoding: .utf8)
        #expect(!raw.contains(canary) && raw.contains("note 1"))
    }

    @Test func theCapKeepsTheNewest200AndThisSessionsRunningTasks() {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        var records = [Self.record(9_000, state: "active", session: "s_now")]
        records += (0..<450).map { Self.record($0) }
        HistoryStore.save(records, session: "s_now", to: url)
        let loaded = HistoryStore.load(from: url)
        #expect(loaded.count == 201)
        #expect(loaded.first?.state == "active")
        #expect(loaded.last?.id == "id-199")
    }

    @Test func aBadRecordDoesNotLoseTheOthers() throws {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        HistoryStore.save([Self.record(1), Self.record(2)], session: nil, to: url)
        var rows = try #require(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [[String: Any]])
        rows.insert(["id": 5, "title": NSNull()], at: 1)  // unreadable
        rows.append(["nonsense": true])
        try JSONSerialization.data(withJSONObject: rows).write(to: url)
        #expect(HistoryStore.load(from: url).map(\.id) == ["id-1", "id-2"])
    }

    @Test func olderAndNewerRecordShapesStillLoad() throws {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        let started = 1_000_000.0  // seconds since 2001 (the default date encoding)
        // An older record: no run, notes, steps, ending or receipt.
        let old: [String: Any] = ["id": "7", "title": "old one", "state": "done", "started": started, "mode": "drive"]
        // A newer one: a step status this version does not know, a receipt of another shape, extra keys.
        let newer: [String: Any] = [
            "id": "8", "title": "new one", "state": "done", "started": started, "mode": "background", "future": [1, 2],
            "notes": ["n"], "receipt": ["v": 2], "ending": ["status": "done"],
            "steps": [["id": "a", "line": "click 1 1", "text": "Clicked", "status": "skipped", "ok": true, "via": ""],
                      ["id": "b", "line": "click 2 2", "text": "Clicked", "status": "done", "ok": true, "via": ""]],
        ]
        try JSONSerialization.data(withJSONObject: [old, newer]).write(to: url)
        let loaded = HistoryStore.load(from: url)
        #expect(loaded.map(\.id) == ["7", "8"])
        #expect(loaded[0].steps.isEmpty && loaded[0].notes.isEmpty && loaded[0].run == nil)
        #expect(loaded[1].steps.map(\.id) == ["b"] && loaded[1].receipt == nil && loaded[1].ending == nil)
    }

    @Test(arguments: ["", "{", "{}", "null", "[{\"id\":\"1\",", "\u{0}\u{ff}"])
    func anUnreadableFileIsKeptAsideBeforeItIsReplaced(_ body: String) throws {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        try Data(body.utf8).write(to: url)
        #expect(HistoryStore.load(from: url).isEmpty)
        let bad = url.appendingPathExtension("bad")
        #expect(try Data(contentsOf: bad) == Data(body.utf8))
        HistoryStore.save([Self.record(1)], session: nil, to: url)
        #expect(try Data(contentsOf: bad) == Data(body.utf8))
        #expect(HistoryStore.load(from: url).count == 1)
    }

    @Test func aReadOnlyFolderKeepsTheOldFileAndNeverCrashes() throws {
        let (dir, url) = Self.temp()
        defer {
            try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path)
            try? FileManager.default.removeItem(at: dir)
        }
        HistoryStore.save([Self.record(1)], session: nil, to: url)
        try FileManager.default.setAttributes([.posixPermissions: 0o500], ofItemAtPath: dir.path)
        HistoryStore.save([Self.record(1), Self.record(2)], session: nil, to: url)
        #expect(HistoryStore.load(from: url).map(\.id) == ["id-1"])
    }

    @Test func concurrentSavesLeaveOneWholeFile() {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        DispatchQueue.concurrentPerform(iterations: 40) { i in
            HistoryStore.save((0...(i % 7)).map { Self.record($0) }, session: nil, to: url)
        }
        let loaded = HistoryStore.load(from: url)
        #expect(!loaded.isEmpty && loaded.count <= 7)
        #expect(!FileManager.default.fileExists(atPath: url.appendingPathExtension("bad").path))
    }

    @Test func aHugeFileLoads() {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        var r = Self.record(1)
        r.steps = (0..<1_000).map { Step(id: "c\($0)", line: "click \($0) 1", text: "Clicked", status: .done) }
        let records = (0..<200).map { i -> TaskRecord in var x = r; x.id = "id-\(i)"; x.run = "s/\(i)"; return x }
        HistoryStore.save(records, session: nil, to: url)
        #expect(HistoryStore.load(from: url).count == 200)
    }
}
