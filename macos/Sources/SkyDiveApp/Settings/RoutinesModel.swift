import Foundation
import SkyDiveCore

/// History > Routines: the user's saved routines and their schedules.
///
/// The client owns routines; the brain keeps them for one session only and
/// has no event that lists them. So this model keeps the library on this Mac
/// (RoutineLibrary, routines.json), sends it with routines.set when a brain
/// that accepts it connects and after every change, offers the routine
/// candidates the brain attaches to finished tasks (task.updated `routine`)
/// for the user to save, and runs a routine by name (input.text.append with
/// routine_only, plus scheduled for the app's own schedules). The brain
/// enforces the scheduled-run rules; this model never decides a dry run.
final class RoutinesModel: ObservableObject {
    /// A routine the brain offered on a finished task; kept in memory only
    /// until the user saves or dismisses it.
    struct Candidate: Identifiable, Equatable {
        let id: UUID
        var title: String
        var plan: RoutinePlan
    }

    static let maxCandidates = 5
    /// How often the schedules are checked.
    static let tick: TimeInterval = 20

    @Published private(set) var library: RoutineLibrary
    @Published private(set) var candidates: [Candidate] = []
    /// nil: no brain connected; false: the connected brain did not say
    /// `routines: true` in session.created, so it refuses routines.set.
    @Published private(set) var brainAccepts: Bool?
    /// The last thing that happened (sent, skipped, saved), in plain words.
    @Published private(set) var note: String?
    @Published private(set) var problem: String?

    /// Sends routines.set; false when no session is connected.
    var sendList: (RoutinesSet) -> Bool = { _ in false }
    /// Sends a routine run (name, scheduled); false when no session is connected.
    var startRun: (String, Bool) -> Bool = { _, _ in false }
    /// Opens a session to the brain (the Routines tab's Connect button).
    var connect: () -> Void = {}
    /// The user has not agreed to share with everyone who would get data now.
    var consentMissing: () -> Bool = { false }
    /// Shows the sharing consent screen (as a request does).
    var askConsent: () -> Void = {}

    static let consentProblem = "Allow sharing first, then run it again."

    private let url: URL?
    private let now: () -> Date
    private var lastCheck: Date
    private var timer: Timer?

    /// `url` nil: nothing is read or written (tests, `--self-test`).
    init(url: URL?, now: @escaping () -> Date = Date.init) {
        self.url = url
        self.now = now
        let loaded = url.map(RoutineLibrary.loadReporting(from:))
        self.library = loaded?.library ?? RoutineLibrary()
        self.lastCheck = now()
        if let bad = loaded?.keptAside {
            problem = "The saved routines could not be read. A copy was kept as \(bad.lastPathComponent)."
        }
    }

    deinit { timer?.invalidate() }

    // MARK: - Brain session

    func connected(accepts: Bool) {
        brainAccepts = accepts
        if accepts { push() }
    }

    func disconnected() { brainAccepts = nil }

    /// A finished task's routine candidate (task.updated `routine`).
    func offer(_ t: TaskUpdated) {
        guard t.state == "done", let plan = t.routine else { return }
        guard !candidates.contains(where: { $0.plan == plan }), !library.routines.contains(where: { $0.plan == plan }) else { return }
        candidates.insert(Candidate(id: UUID(), title: t.title, plan: plan), at: 0)
        candidates = Array(candidates.prefix(Self.maxCandidates))
    }

    /// A name to suggest for a candidate: its title, cut to the brain's limit.
    static func suggestedName(_ c: Candidate) -> String {
        let words = c.title.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return String(String.UnicodeScalarView(words.unicodeScalars.prefix(RoutineLibrary.maxNameLength)))
            .trimmingCharacters(in: .whitespaces)
    }

    // MARK: - Library changes

    /// Saves a candidate under `name`; returns why not, or nil.
    @discardableResult
    func save(_ c: Candidate, name: String) -> String? {
        var lib = library
        if let why = lib.save(name: name, plan: c.plan) { return why }
        candidates.removeAll { $0.id == c.id }
        commit(lib, note: "Saved “\(name.trimmingCharacters(in: .whitespacesAndNewlines))”.")
        return nil
    }

    func dismiss(_ c: Candidate) { candidates.removeAll { $0.id == c.id } }

    /// Drops the last note (another routine was selected: it no longer applies).
    func clearNote() { note = nil }

    /// Deletes a routine and its schedules.
    func delete(name: String) {
        var lib = library
        lib.delete(name: name)
        commit(lib, note: "Deleted “\(name)” and its schedules.")
    }

    @discardableResult
    func addSchedule(routine: String, hour: Int, minute: Int, weekdays: [Int]) -> String? {
        var lib = library
        let s = RoutineSchedule(routine: routine, hour: hour, minute: minute, weekdays: weekdays)
        if let why = lib.addSchedule(s) { return why }
        commit(lib, note: "Scheduled “\(routine)”: \(s.summary()).", push: false)
        return nil
    }

    func removeSchedule(id: UUID) {
        var lib = library
        lib.removeSchedule(id: id)
        commit(lib, note: "Schedule removed.", push: false)
    }

    /// Schedules stay on this Mac: only a change to the routines is sent.
    private func commit(_ lib: RoutineLibrary, note: String, push sendIt: Bool = true) {
        library = lib
        self.note = note
        problem = nil
        if let url {
            do { try lib.save(to: url) } catch { problem = "Could not save the routines: \(error.localizedDescription)" }
        }
        if sendIt { push() }
    }

    private func push() {
        guard brainAccepts == true else { return }
        _ = sendList(library.wire)
    }

    // MARK: - Running

    /// Why Run is unavailable now, or nil.
    var runBlocked: String? {
        switch brainAccepts {
        case nil: return "Connect to the brain to run a routine."
        case false?: return "The connected brain does not accept routines."
        default: return nil
        }
    }

    /// The Run button: an explicit run in the session's current mode.
    func run(name: String) {
        guard library.routine(named: name) != nil else { return }
        if let why = runBlocked {
            problem = why
            return
        }
        if consentMissing() {  // connected, but nothing may be shared yet
            problem = Self.consentProblem
            askConsent()
            return
        }
        if startRun(name, false) {
            note = "Sent “\(name)”. It runs in the current mode; see History."
            problem = nil
        } else {
            problem = "Not connected to the brain."
        }
    }

    /// Checks the schedules: sends each routine due since the last check as a
    /// scheduled run. The brain may still skip it (screen locked or not
    /// shared) and makes each routine's first scheduled run a dry run.
    func check() {
        let t = now()
        defer { lastCheck = t }
        for name in library.due(from: lastCheck, to: t) {
            if brainAccepts == true, startRun(name, true) {
                note = "Scheduled “\(name)” sent."
            } else {
                let why = runBlocked ?? (consentMissing() ? "Sharing is not allowed yet." : "Not connected to the brain.")
                note = "Scheduled “\(name)” skipped: \(why)"
            }
        }
    }

    /// Starts checking the schedules (the app's launch; never in tests).
    func startSchedules() {
        guard timer == nil else { return }
        lastCheck = now()
        timer = Timer.scheduledTimer(withTimeInterval: Self.tick, repeats: true) { [weak self] _ in self?.check() }
    }
}
