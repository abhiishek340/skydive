import Foundation
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// History > Routines with a real routines.json in a temp folder: what the
/// model keeps on disk, and what it does with a file it cannot read.
@Suite struct RoutinesModelFileTests {
    static let plan = RoutinesModelTests.plan

    static func temp() -> (URL, URL) {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("routines-model-\(UUID().uuidString)")
        return (dir, dir.appendingPathComponent("routines.json"))
    }

    @Test func savedRoutinesAndSchedulesSurviveARestart() {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        let m = RoutinesModel(url: url)
        m.offer(RoutinesModelTests.done("Export this week", Self.plan))
        #expect(m.save(m.candidates[0], name: "weekly report") == nil)
        #expect(m.addSchedule(routine: "weekly report", hour: 9, minute: 0, weekdays: [2, 6]) == nil)
        let again = RoutinesModel(url: url)
        #expect(again.library == m.library && again.problem == nil)
        again.delete(name: "weekly report")
        #expect(RoutinesModel(url: url).library == RoutineLibrary())
    }

    @Test func anUnreadableFileIsReportedAndKeptAsideNotSilentlyReplaced() throws {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try Data("{\"routines\":[{\"name\":\"mine\",".utf8).write(to: url)  // cut off mid-write
        let m = RoutinesModel(url: url)
        #expect(m.library == RoutineLibrary())
        #expect(m.problem?.contains("routines.json.bad") == true)
        m.offer(RoutinesModelTests.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "new one")
        #expect(FileManager.default.fileExists(atPath: url.appendingPathExtension("bad").path))
        #expect(RoutinesModel(url: url).library.routines.map(\.name) == ["new one"])
    }

    @Test func aRoutineDeletedBeforeItsTimeIsNeverSent() {
        let (dir, url) = Self.temp()
        defer { try? FileManager.default.removeItem(at: dir) }
        var clock = Date()
        let m = RoutinesModel(url: url, now: { clock })
        var runs: [(String, Bool)] = []
        m.startRun = { runs.append(($0, $1)); return true }
        m.sendList = { _ in true }
        m.connected(accepts: true)
        m.offer(RoutinesModelTests.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "weekly report")
        let c = Calendar.current.dateComponents([.hour, .minute], from: clock.addingTimeInterval(60))
        m.addSchedule(routine: "weekly report", hour: c.hour!, minute: c.minute!, weekdays: [])
        m.check()
        m.delete(name: "weekly report")
        clock = clock.addingTimeInterval(90)
        m.check()
        #expect(runs.isEmpty)
        #expect(RoutinesModel(url: url).library.schedules.isEmpty)
    }

    @Test func aSaveThatFailsSaysSoAndKeepsTheChangeInMemory() throws {
        let (dir, url) = Self.temp()
        defer {
            try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path)
            try? FileManager.default.removeItem(at: dir)
        }
        let m = RoutinesModel(url: url)
        m.offer(RoutinesModelTests.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "first")
        try FileManager.default.setAttributes([.posixPermissions: 0o500], ofItemAtPath: dir.path)
        m.delete(name: "first")
        #expect(m.problem?.contains("Could not save") == true)
        #expect(m.library.routines.isEmpty)
    }
}
