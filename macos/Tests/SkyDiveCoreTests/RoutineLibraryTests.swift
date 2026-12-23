import Foundation
import Testing
@testable import SkyDiveCore

/// routines.set and the routine run flags against the spec's own examples,
/// and the app's local routine library (names follow the brain's rules).
@Suite struct RoutineLibraryTests {
    static func examples(_ def: String) throws -> [Any] {
        try #require(ProtocolSpecTests.defs()[def]?["examples"] as? [Any])
    }

    static func object(_ value: some Encodable) throws -> NSDictionary {
        try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(value)) as? NSDictionary)
    }

    static let plan = RoutinePlan(request: "Export this week", target: "FixtureApp",
                                  steps: [RoutineStep(action: "press", role: "AXButton", label: "Export")])

    // MARK: - Wire

    @Test func routinesSetRoundTripsEverySpecExample() throws {
        let examples = try Self.examples("RoutinesSet")
        #expect(examples.count == 2)
        for example in examples {
            let data = try JSONSerialization.data(withJSONObject: example)
            let decoded = try JSONDecoder().decode(RoutinesSet.self, from: data)
            let encoded = try Self.object(decoded)
            #expect(encoded == example as? NSDictionary)  // no extra or missing keys, no nulls
        }
    }

    @Test func libraryWireMatchesTheSpecExample() throws {
        var lib = RoutineLibrary()
        #expect(lib.save(name: "weekly report", plan: Self.plan) == nil)
        let example = try Self.examples("RoutinesSet")[1] as? NSDictionary
        let wire = try Self.object(lib.wire)
        let empty = try Self.object(RoutineLibrary().wire)
        #expect(wire == example)
        #expect(empty == (try Self.examples("RoutinesSet")[0] as? NSDictionary))
    }

    @Test func routineRunsEncodeExactlyTheSpecExamples() throws {
        let examples = try Self.examples("InputTextAppend").compactMap { $0 as? NSDictionary }
        let run = try Self.object(InputTextAppend.routineRun("weekly report"))
        let scheduled = try Self.object(InputTextAppend.routineRun("weekly report", scheduled: true))
        #expect(examples.contains(run))
        #expect(examples.contains(scheduled))
        #expect(run["scheduled"] == nil && run["replay"] == nil)
    }

    @Test func typeStepKeepsItsWordAndPlanStepIsBare() throws {
        let json = #"{"routines":[{"name":"find","plan":{"request":"search cats","target":"Notes","steps":[{"action":"type","role":"AXSearchField","label":"Search","word":2},{"action":"plan"}]}}]}"#
        let set = try JSONDecoder().decode(RoutinesSet.self, from: Data(json.utf8))
        #expect(set.routines[0].plan.steps[0].word == 2)
        let again = try Self.object(set)
        let original = try JSONSerialization.jsonObject(with: Data(json.utf8)) as? NSDictionary
        #expect(again == original)
    }

    @Test func taskUpdatedCarriesItsRoutineCandidate() throws {
        let json = #"{"task_id":3,"state":"done","title":"Export this week","origin":"user","routine":{"request":"Export this week","target":"FixtureApp","steps":[{"action":"press","role":"AXButton","label":"Export"}]}}"#
        let t = try JSONDecoder().decode(TaskUpdated.self, from: Data(json.utf8))
        #expect(t.routine == Self.plan)
    }

    // MARK: - Names (gateway/routine_runner.py)

    @Test func namesFollowTheBrainsKey() {
        #expect(RoutineLibrary.key("  Weekly   Report ") == "weekly report")
        #expect(RoutineLibrary.key("Straße") == RoutineLibrary.key("STRASSE"))
        var lib = RoutineLibrary()
        #expect(lib.save(name: "Weekly Report", plan: Self.plan) == nil)
        #expect(lib.save(name: "weekly   report", plan: Self.plan) != nil)  // the brain refuses duplicates
        #expect(lib.routine(named: "WEEKLY REPORT")?.name == "Weekly Report")
    }

    @Test func refusesNamesTheBrainWouldRefuse() {
        let lib = RoutineLibrary()
        #expect(lib.nameProblem("   ") != nil)
        #expect(lib.nameProblem(String(repeating: "a", count: 81)) != nil)
        #expect(lib.nameProblem(String(repeating: "a", count: 80)) == nil)
        #expect(lib.nameProblem("tab\there") != nil)
        #expect(lib.nameProblem("no\u{00A0}break") != nil)  // Python's isprintable: only the ASCII space
        #expect(lib.nameProblem("Café report, v2!") == nil)
    }

    @Test func keepsAtMostThirtyTwo() {
        var lib = RoutineLibrary()
        for i in 0..<32 { #expect(lib.save(name: "r\(i)", plan: Self.plan) == nil) }
        #expect(lib.save(name: "one more", plan: Self.plan) != nil)
        #expect(lib.routines.count == 32)
    }

    // MARK: - Schedules

    static var utc: Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "UTC")!
        return c
    }

    static func date(_ s: String) -> Date { ISO8601DateFormatter().date(from: s)! }

    @Test func schedulesNeedASavedRoutineAndAreNotDuplicated() {
        var lib = RoutineLibrary()
        #expect(lib.addSchedule(RoutineSchedule(routine: "nope", hour: 9, minute: 0)) != nil)
        lib.save(name: "Weekly Report", plan: Self.plan)
        #expect(lib.addSchedule(RoutineSchedule(routine: "weekly report", hour: 9, minute: 0)) == nil)
        #expect(lib.schedules[0].routine == "Weekly Report")  // stored under the saved name
        #expect(lib.addSchedule(RoutineSchedule(routine: "Weekly Report", hour: 9, minute: 0)) != nil)
        #expect(lib.addSchedule(RoutineSchedule(routine: "Weekly Report", hour: 9, minute: 0, weekdays: [2])) == nil)
        lib.delete(name: "WEEKLY report")
        #expect(lib.routines.isEmpty && lib.schedules.isEmpty)
    }

    @Test func scheduleClampsAndSummarizes() {
        let s = RoutineSchedule(routine: "r", hour: 25, minute: -3, weekdays: [6, 2, 2, 9])
        #expect(s.hour == 23 && s.minute == 0 && s.weekdays == [2, 6])
        let gb = Locale(identifier: "en_GB"), us = Locale(identifier: "en_US")
        let daily = RoutineSchedule(routine: "r", hour: 9, minute: 5).summary(calendar: Self.utc, locale: gb)
        #expect(daily.hasPrefix("Every day at ") && daily.hasSuffix("9:05"))  // "09:05" or "9:05", by ICU version
        #expect(s.summary(calendar: Self.utc, locale: gb) == "Mon, Fri at 23:00")
        // The user's locale decides 12- or 24-hour time, as in History.
        let twelve = s.summary(calendar: Self.utc, locale: us).replacingOccurrences(of: "\u{202F}", with: " ")
        #expect(twelve == "Mon, Fri at 11:00 PM")
    }

    /// A hand-edited routines.json: out-of-range values go through the same
    /// limits as the app's own, and summary never indexes past the week.
    @Test func decodingAppliesTheLimits() throws {
        func decode(_ weekdays: String, hour: Int = 9, minute: Int = 30) throws -> RoutineSchedule {
            let json = #"{"id":"\#(UUID().uuidString)","routine":"r","hour":\#(hour),"minute":\#(minute),"weekdays":\#(weekdays)}"#
            return try JSONDecoder().decode(RoutineSchedule.self, from: Data(json.utf8))
        }
        let s = try decode("[0, 2, 8]", hour: 30, minute: 75)
        #expect(s.weekdays == [2] && s.hour == 23 && s.minute == 59)
        #expect(s.summary(calendar: Self.utc, locale: Locale(identifier: "en_GB")) == "Mon at 23:59")
        #expect(try decode("[]").weekdays.isEmpty)  // every day, as saved
        // Only bad weekdays left: refused, never widened to every day.
        #expect(throws: DecodingError.self) { try decode("[0, 8]") }
    }

    @Test func aBadScheduleDoesNotLoseTheLibrary() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("routines-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let url = dir.appendingPathComponent("routines.json")
        var lib = RoutineLibrary()
        lib.save(name: "weekly report", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "weekly report", hour: 7, minute: 30, weekdays: [2]))
        try lib.save(to: url)
        let good = try String(contentsOf: url, encoding: .utf8)
        let bad = #"{"hour":8,"id":"\#(UUID().uuidString)","minute":0,"routine":"weekly report","weekdays":[0,8]}"#
        try good.replacingOccurrences(of: #""schedules":["#, with: #""schedules":["# + bad + ",").write(to: url, atomically: true, encoding: .utf8)
        #expect(try String(contentsOf: url, encoding: .utf8).contains(#""weekdays":[0,8]"#))
        let loaded = RoutineLibrary.load(from: url)
        #expect(loaded == lib)  // the bad schedule is dropped; the routine and the good schedule stay
    }

    @Test func dueOnlyInsideTheWindowAndNeverCaughtUp() {
        var lib = RoutineLibrary()
        lib.save(name: "daily", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "daily", hour: 9, minute: 0))
        lib.addSchedule(RoutineSchedule(routine: "daily", hour: 9, minute: 0, weekdays: [5]))  // same time: sent once
        let cal = Self.utc
        #expect(lib.due(from: Self.date("2026-12-17T08:59:50Z"), to: Self.date("2026-12-17T09:00:10Z"), calendar: cal) == ["daily"])
        #expect(lib.due(from: Self.date("2026-12-17T09:00:10Z"), to: Self.date("2026-12-17T09:00:30Z"), calendar: cal).isEmpty)
        // The Mac slept through 09:00; woken at 11:00 it does not run late.
        #expect(lib.due(from: Self.date("2026-12-17T08:00:00Z"), to: Self.date("2026-12-17T11:00:00Z"), calendar: cal).isEmpty)
    }

    @Test func weekdaySchedulesSkipOtherDays() {
        var lib = RoutineLibrary()
        lib.save(name: "monday", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "monday", hour: 9, minute: 0, weekdays: [2]))
        let cal = Self.utc
        // 2026-12-21 is a Monday, 2026-12-22 a Tuesday.
        #expect(lib.due(from: Self.date("2026-12-21T08:59:00Z"), to: Self.date("2026-12-21T09:00:30Z"), calendar: cal) == ["monday"])
        #expect(lib.due(from: Self.date("2026-12-22T08:59:00Z"), to: Self.date("2026-12-22T09:00:30Z"), calendar: cal).isEmpty)
        #expect(lib.schedules[0].next(after: Self.date("2026-12-22T00:00:00Z"), calendar: cal) == Self.date("2026-12-28T09:00:00Z"))
    }

    @Test func savesOwnerOnlyAndLoadsBack() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("routines-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let url = dir.appendingPathComponent("routines.json")
        var lib = RoutineLibrary()
        lib.save(name: "weekly report", plan: Self.plan)
        lib.addSchedule(RoutineSchedule(routine: "weekly report", hour: 7, minute: 30, weekdays: [2, 4]))
        try lib.save(to: url)
        #expect(RoutineLibrary.load(from: url) == lib)
        let mode = try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
        #expect(mode == 0o600)
        #expect(RoutineLibrary.load(from: dir.appendingPathComponent("missing.json")) == RoutineLibrary())
    }
}
