import Foundation
import Testing
@testable import SkyDiveCore

/// routines.json on disk, and schedules across sleep and clock changes:
/// a damaged, partial, hand-edited or newer file never costs the user the
/// routines that can still be read, and a schedule fires once at its time.
@Suite struct RoutinePersistenceTests {
    static let plan = RoutineLibraryTests.plan

    static func tempURL() -> (dir: URL, url: URL) {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("routines-\(UUID().uuidString)")
        return (dir, dir.appendingPathComponent("routines.json"))
    }

    static func write(_ text: String, to url: URL) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try text.write(to: url, atomically: true, encoding: .utf8)
    }

    static let goodRoutine = #"{"name":"weekly report","plan":{"request":"Export this week","target":"FixtureApp","steps":[{"action":"press","role":"AXButton","label":"Export"}]}}"#

    @Test func aBadRoutineDoesNotLoseTheOthers() throws {
        let (dir, url) = Self.tempURL()
        defer { try? FileManager.default.removeItem(at: dir) }
        let broken = #"{"name":"broken","plan":{"request":"x"}}"#  // no target, no steps
        let notAnObject = #""just text""#
        try Self.write(#"{"routines":[\#(broken),\#(Self.goodRoutine),\#(notAnObject)],"schedules":[]}"#, to: url)
        let lib = RoutineLibrary.load(from: url)
        #expect(lib.routines.map(\.name) == ["weekly report"])
    }

    @Test func routinesTheBrainWouldRefuseAreDroppedSoTheRestStillWork() throws {
        // routines.set is all or nothing: a repeated name, a bad name or a 33rd
        // routine in a hand-edited file would make the brain refuse every one.
        let (dir, url) = Self.tempURL()
        defer { try? FileManager.default.removeItem(at: dir) }
        func r(_ name: String) -> String { Self.goodRoutine.replacingOccurrences(of: "weekly report", with: name) }
        var rows = [r("Weekly Report"), r("weekly  report"), r(""), r("tab\\there"), r(String(repeating: "x", count: 81)), r(" padded ")]
        rows += (0..<40).map { r("r\($0)") }
        try Self.write(#"{"routines":[\#(rows.joined(separator: ","))],"schedules":[]}"#, to: url)
        let lib = RoutineLibrary.load(from: url)
        #expect(lib.routines.first?.name == "Weekly Report")
        #expect(lib.routines.count == RoutineLibrary.maxRoutines)
        let keys = lib.routines.map { RoutineLibrary.key($0.name) }
        #expect(Set(keys).count == keys.count)
        #expect(lib.routines.allSatisfy { RoutineLibrary().nameProblem($0.name) == nil })
    }

    @Test func aNewerOrOlderFileShapeStillLoads() throws {
        let (dir, url) = Self.tempURL()
        defer { try? FileManager.default.removeItem(at: dir) }
        // A later version's extra keys are ignored; a file without schedules loads with none.
        try Self.write(#"{"version":9,"extra":{"a":1},"routines":[\#(Self.goodRoutine)]}"#, to: url)
        let lib = RoutineLibrary.load(from: url)
        #expect(lib.routines.map(\.name) == ["weekly report"] && lib.schedules.isEmpty)
    }

    @Test(arguments: ["", "{", "null", "[]", "\u{0}\u{1}garbage", #"{"routines":"#, #"{"schedules":[]}"#])
    func anUnreadableFileIsKeptAsideBeforeTheNextSaveReplacesIt(_ body: String) throws {
        let (dir, url) = Self.tempURL()
        defer { try? FileManager.default.removeItem(at: dir) }
        try Self.write(body, to: url)
        let (lib, aside) = RoutineLibrary.loadReporting(from: url)
        #expect(lib == RoutineLibrary())
        let kept = try #require(aside)
        #expect(try Data(contentsOf: kept) == Data(body.utf8))
        let mode = try FileManager.default.attributesOfItem(atPath: kept.path)[.posixPermissions] as? Int
        #expect(mode == 0o600)
        var next = lib
        next.save(name: "new", plan: Self.plan)
        try next.save(to: url)
        #expect(try Data(contentsOf: kept) == Data(body.utf8))  // still there after the save
        #expect(RoutineLibrary.loadReporting(from: url).keptAside == nil)
    }

    @Test func aMissingFileIsAnEmptyLibraryAndNothingIsKeptAside() {
        let (dir, url) = Self.tempURL()
        #expect(RoutineLibrary.loadReporting(from: url).keptAside == nil)
        #expect(!FileManager.default.fileExists(atPath: dir.path))
    }

    @Test func aHugeLibraryRoundTrips() throws {
        let (dir, url) = Self.tempURL()
        defer { try? FileManager.default.removeItem(at: dir) }
        var lib = RoutineLibrary()
        let steps = (0..<500).map { RoutineStep(action: "press", role: "AXButton", label: "Button \($0)") }
        for i in 0..<RoutineLibrary.maxRoutines {
            lib.save(name: "routine \(i)", plan: RoutinePlan(request: String(repeating: "r", count: 2000), target: "App", steps: steps))
            lib.addSchedule(RoutineSchedule(routine: "routine \(i)", hour: i % 24, minute: i, weekdays: [1, 7]))
        }
        try lib.save(to: url)
        #expect(RoutineLibrary.load(from: url) == lib)
    }

    @Test func aReadOnlyFolderFailsTheSaveAndKeepsTheOldFile() throws {
        let (dir, url) = Self.tempURL()
        defer {
            try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path)
            try? FileManager.default.removeItem(at: dir)
        }
        var lib = RoutineLibrary()
        lib.save(name: "a", plan: Self.plan)
        try lib.save(to: url)
        try FileManager.default.setAttributes([.posixPermissions: 0o500], ofItemAtPath: dir.path)
        var more = lib
        more.save(name: "b", plan: Self.plan)
        #expect(throws: (any Error).self) { try more.save(to: url) }
        #expect(RoutineLibrary.load(from: url) == lib)
    }

    // MARK: - Schedules over sleep and clock changes

    static func cal(_ tz: String) -> Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: tz)!
        return c
    }

    static func date(_ s: String) -> Date { ISO8601DateFormatter().date(from: s)! }

    /// Ticks every `step` seconds from `from` to `to` like the app's timer; the names sent.
    static func run(_ lib: RoutineLibrary, from: Date, to: Date, step: TimeInterval = 20, calendar: Calendar) -> [(Date, String)] {
        var sent: [(Date, String)] = []
        var last = from
        var t = from
        while t < to {
            t = t.addingTimeInterval(step)
            sent += lib.due(from: last, to: t, calendar: calendar).map { (t, $0) }
            last = t
        }
        return sent
    }

    @Test func afterSleepingPastSeveralTimesOnlyOneJustMissedStillRuns() {
        var lib = RoutineLibrary()
        lib.save(name: "daily", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "daily", hour: 9, minute: 0))
        let utc = Self.cal("UTC")
        // Asleep from Monday 08:00 to Tuesday 09:01: Monday's 09:00 is a day late
        // and skipped, Tuesday's was a minute ago and runs.
        #expect(lib.due(from: Self.date("2026-12-21T08:00:00Z"), to: Self.date("2026-12-22T09:01:00Z"), calendar: utc) == ["daily"])
        // Woken at 09:03, both are too late.
        #expect(lib.due(from: Self.date("2026-12-21T08:00:00Z"), to: Self.date("2026-12-22T09:03:00Z"), calendar: utc).isEmpty)
        // Exactly the grace late still runs; it never runs twice.
        #expect(lib.due(from: Self.date("2026-12-22T08:00:00Z"), to: Self.date("2026-12-22T09:02:00Z"), calendar: utc) == ["daily"])
        #expect(lib.due(from: Self.date("2026-12-22T09:02:00Z"), to: Self.date("2026-12-22T09:02:20Z"), calendar: utc).isEmpty)
    }

    @Test func aClockSetBackNeverRunsTwiceInOneTick() {
        var lib = RoutineLibrary()
        lib.save(name: "daily", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "daily", hour: 9, minute: 0))
        let utc = Self.cal("UTC")
        #expect(lib.due(from: Self.date("2026-12-22T09:00:10Z"), to: Self.date("2026-12-22T08:59:00Z"), calendar: utc).isEmpty)
    }

    @Test func aTimeTheSpringForwardSkipsRunsOnceThatNight() {
        var lib = RoutineLibrary()
        lib.save(name: "night", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "night", hour: 2, minute: 30))
        let ny = Self.cal("America/New_York")
        // 2026-03-08: 02:00 EST jumps to 03:00 EDT; 02:30 does not exist.
        let sent = Self.run(lib, from: Self.date("2026-03-08T05:00:00Z"), to: Self.date("2026-03-08T09:00:00Z"), calendar: ny)
        #expect(sent.count == 1)
    }

    @Test func aTimeTheFallBackRepeatsRunsOnce() {
        var lib = RoutineLibrary()
        lib.save(name: "night", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "night", hour: 1, minute: 30))
        let ny = Self.cal("America/New_York")
        // 2026-11-01: 01:00-02:00 happens twice (EDT, then EST).
        let sent = Self.run(lib, from: Self.date("2026-11-01T04:00:00Z"), to: Self.date("2026-11-01T08:00:00Z"), calendar: ny)
        #expect(sent.count == 1)
        #expect(sent.first.map { $0.0 } ?? .distantPast <= Self.date("2026-11-01T05:32:00Z"))  // the first 01:30 (EDT)
    }

    @Test func weekdayTimesAcrossAWeekWithADSTChangeEachRunOnce() {
        var lib = RoutineLibrary()
        lib.save(name: "workday", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "workday", hour: 9, minute: 15, weekdays: [2, 3, 4, 5, 6]))
        let ny = Self.cal("America/New_York")
        // Sat 2026-10-31 to Sat 2026-11-07, across the fall-back night.
        let sent = Self.run(lib, from: Self.date("2026-10-31T04:00:00Z"), to: Self.date("2026-11-07T04:00:00Z"), step: 60, calendar: ny)
        #expect(sent.count == 5)
        let local = sent.map { ny.dateComponents([.weekday, .hour, .minute], from: $0.0) }
        #expect(local.allSatisfy { (2...6).contains($0.weekday!) && $0.hour == 9 && ($0.minute! >= 15 && $0.minute! <= 17) })
    }
}
