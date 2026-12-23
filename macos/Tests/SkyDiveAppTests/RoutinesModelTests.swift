import Foundation
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// History > Routines' model: what it sends, when, and what it keeps. No
/// file is touched (url nil) and no session exists: the send closures record.
@Suite struct RoutinesModelTests {
    static let plan = RoutinePlan(request: "Export this week", target: "FixtureApp",
                                  steps: [RoutineStep(action: "press", role: "AXButton", label: "Export")])

    final class Wire {
        var lists: [RoutinesSet] = []
        var runs: [(String, Bool)] = []
        var connected = true
    }

    static func model(now: @escaping () -> Date = Date.init) -> (RoutinesModel, Wire) {
        let m = RoutinesModel(url: nil, now: now)
        let w = Wire()
        m.sendList = { w.lists.append($0); return w.connected }
        m.startRun = { name, scheduled in
            guard w.connected else { return false }
            w.runs.append((name, scheduled))
            return true
        }
        return (m, w)
    }

    static func done(_ title: String, _ plan: RoutinePlan?, state: String = "done") -> TaskUpdated {
        var obj: [String: Any] = ["task_id": 1, "state": state, "title": title]
        if let plan, let d = try? JSONEncoder().encode(plan) { obj["routine"] = try? JSONSerialization.jsonObject(with: d) }
        let data = try! JSONSerialization.data(withJSONObject: obj)
        return try! JSONDecoder().decode(TaskUpdated.self, from: data)
    }

    @Test func offersOnlyFinishedTasksWithARoutineOnce() {
        let (m, _) = Self.model()
        m.offer(Self.done("a", nil))
        m.offer(Self.done("a", Self.plan, state: "active"))
        #expect(m.candidates.isEmpty)
        m.offer(Self.done("Export this week", Self.plan))
        m.offer(Self.done("Export this week", Self.plan))
        #expect(m.candidates.count == 1)
        for i in 0..<10 {
            m.offer(Self.done("t\(i)", RoutinePlan(request: "r\(i)", target: "FixtureApp", steps: Self.plan.steps)))
        }
        #expect(m.candidates.count == RoutinesModel.maxCandidates)
        #expect(m.candidates.first?.title == "t9")  // newest first
    }

    @Test func sendsTheListOnlyToABrainThatAcceptsIt() {
        let (m, w) = Self.model()
        m.offer(Self.done("Export this week", Self.plan))
        let c = m.candidates[0]
        #expect(m.save(c, name: "weekly report") == nil)
        #expect(w.lists.isEmpty)  // no brain yet
        m.connected(accepts: false)
        #expect(w.lists.isEmpty)
        m.connected(accepts: true)
        #expect(w.lists == [RoutinesSet(routines: [NamedRoutine(name: "weekly report", plan: Self.plan)])])
        #expect(m.candidates.isEmpty)
        // A saved plan is not offered again.
        m.offer(Self.done("Export this week", Self.plan))
        #expect(m.candidates.isEmpty)
    }

    @Test func schedulesStayLocalAndDeleteSendsTheShorterList() {
        let (m, w) = Self.model()
        m.connected(accepts: true)
        m.offer(Self.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "weekly report")
        let sent = w.lists.count
        #expect(m.addSchedule(routine: "weekly report", hour: 9, minute: 0, weekdays: []) == nil)
        #expect(w.lists.count == sent)  // the protocol has no schedule event
        m.delete(name: "weekly report")
        #expect(w.lists.last == RoutinesSet(routines: []))
        #expect(m.library.schedules.isEmpty)
    }

    @Test func badNamesAreNotSaved() {
        let (m, _) = Self.model()
        m.offer(Self.done("Export this week", Self.plan))
        #expect(m.save(m.candidates[0], name: "   ") != nil)
        #expect(m.candidates.count == 1 && m.library.routines.isEmpty)
    }

    @Test func runIsAnExplicitUnscheduledRun() {
        let (m, w) = Self.model()
        m.offer(Self.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "weekly report")
        m.run(name: "weekly report")
        #expect(w.runs.isEmpty && m.problem != nil)  // not connected
        m.connected(accepts: true)
        m.run(name: "weekly report")
        m.run(name: "not saved")
        #expect(w.runs.count == 1 && w.runs[0] == ("weekly report", false))
        m.disconnected()
        #expect(m.runBlocked == "Connect to run a routine.")  // plain words: no "brain"
    }

    @Test func dueSchedulesAreSentAsScheduledRuns() {
        var clock = Date()
        let (m, w) = Self.model(now: { clock })
        m.connected(accepts: true)
        m.offer(Self.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "weekly report")
        let c = Calendar.current.dateComponents([.hour, .minute], from: clock.addingTimeInterval(60))
        m.addSchedule(routine: "weekly report", hour: c.hour!, minute: c.minute!, weekdays: [])
        m.check()
        #expect(w.runs.isEmpty)
        clock = clock.addingTimeInterval(90)
        m.check()
        #expect(w.runs.count == 1 && w.runs[0] == ("weekly report", true))
        m.check()
        #expect(w.runs.count == 1)  // once per time
    }

    @Test func dueScheduleWithoutABrainIsSkippedAndSaysSo() {
        var clock = Date()
        let (m, w) = Self.model(now: { clock })
        m.offer(Self.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "weekly report")
        let c = Calendar.current.dateComponents([.hour, .minute], from: clock.addingTimeInterval(60))
        m.addSchedule(routine: "weekly report", hour: c.hour!, minute: c.minute!, weekdays: [])
        clock = clock.addingTimeInterval(90)
        m.check()
        #expect(w.runs.isEmpty)
        #expect(m.note?.contains("skipped") == true)
    }

    @Test func runWithoutSharingConsentSaysSoAndAsks() {
        let (m, w) = Self.model()
        var asked = 0
        m.consentMissing = { true }
        m.askConsent = { asked += 1 }
        m.connected(accepts: true)
        m.offer(Self.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "weekly report")
        m.run(name: "weekly report")
        #expect(w.runs.isEmpty)
        #expect(m.problem == RoutinesModel.consentProblem && asked == 1)  // not "Not connected."
        m.consentMissing = { false }
        m.run(name: "weekly report")
        #expect(w.runs.count == 1 && m.problem == nil)
    }

    @Test func dueScheduleWithoutConsentSaysWhy() {
        var clock = Date()
        let (m, w) = Self.model(now: { clock })
        w.connected = false  // the app's startRun refuses without consent
        m.consentMissing = { true }
        m.connected(accepts: true)
        m.offer(Self.done("Export this week", Self.plan))
        m.save(m.candidates[0], name: "weekly report")
        let c = Calendar.current.dateComponents([.hour, .minute], from: clock.addingTimeInterval(60))
        m.addSchedule(routine: "weekly report", hour: c.hour!, minute: c.minute!, weekdays: [])
        clock = clock.addingTimeInterval(90)
        m.check()
        #expect(m.note == "Scheduled “weekly report” skipped: Sharing is not allowed yet.")
    }

    @Test func suggestedNameFitsTheBrainsLimit() {
        let long = RoutinesModel.Candidate(id: UUID(), title: "  open   " + String(repeating: "x", count: 100), plan: Self.plan)
        let name = RoutinesModel.suggestedName(long)
        #expect(name.unicodeScalars.count <= 80 && name.hasPrefix("open x"))
        #expect(RoutineLibrary().nameProblem(name) == nil)
    }

    @Test func repeatChoicesMapToWeekdays() {
        let all = RoutineRepeat.all()
        #expect(all.count == 10 && Set(all.map(\.id)).count == 10)
        #expect(RoutineRepeat.everyDay.weekdays.isEmpty)
        #expect(RoutineRepeat.weekdays.weekdays == [2, 3, 4, 5, 6])
        #expect(RoutineRepeat.weekends.weekdays == [1, 7])
        #expect(Set(all.flatMap(\.weekdays)) == Set(1...7))
    }
}

/// History > Routines: recorded steps in plain words, and search.
@MainActor @Suite struct RoutinesViewTests {
    @Test func stepsReadAsPlainWords() {
        #expect(Routines.words(RoutineStep(action: "press", role: "AXButton", label: "Export")) == "Press “Export”")
        #expect(Routines.words(RoutineStep(action: "type", role: "AXTextField")) == "Type in text field")
        #expect(Routines.words(RoutineStep(action: "press", role: "AXMenuItem")) == "Press menu item")
        #expect(Routines.words(RoutineStep(action: "scroll")) == "Scroll")
        #expect(Routines.roleWords("AXMenuItem") == "Menu item")
    }

    @Test func searchAndSelectionFallBackToWhatIsShown() {
        let (m, _) = RoutinesModelTests.model()
        m.offer(RoutinesModelTests.done("Export week", RoutinesModelTests.plan))
        let c = m.candidates[0]
        m.save(c, name: "Export week")
        let other = RoutinePlan(request: "archive", target: "Mail", steps: [])
        m.offer(RoutinesModelTests.done("Archive mail", other))
        #expect(Routines.filter(m, "  export ").saved.map(\.name) == ["Export week"])
        #expect(Routines.filter(m, "export").suggested.isEmpty)
        #expect(Routines.shown(m, "", selection: .saved("Gone")) == .saved("Export week"))
        #expect(Routines.shown(m, "archive", selection: .saved("Export week")) == .suggested(m.candidates[0].id))
        #expect(Routines.shown(m, "nothing", selection: nil) == nil)
    }
}
