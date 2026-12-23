import Foundation

/// When the app starts a saved routine on its own (T11.3). Kept on this Mac
/// only: the protocol has no schedule event, so a schedule is never sent.
/// At its time the app sends the routine as a scheduled run
/// (input.text.append with routine_only and scheduled), and the brain decides
/// whether it runs: refused while the screen is locked or not shared, and the
/// first scheduled run of each routine is a dry run.
public struct RoutineSchedule: Codable, Equatable, Identifiable, Sendable {
    public var id: UUID
    /// The routine's name, as saved.
    public var routine: String
    public var hour: Int
    public var minute: Int
    /// Calendar weekdays (1 = Sunday ... 7 = Saturday); empty = every day.
    public var weekdays: [Int]

    public init(id: UUID = UUID(), routine: String, hour: Int, minute: Int, weekdays: [Int] = []) {
        self.id = id
        self.routine = routine
        self.hour = min(max(hour, 0), 23)
        self.minute = min(max(minute, 0), 59)
        self.weekdays = Array(Set(weekdays.filter { (1...7).contains($0) })).sorted()
    }

    enum CodingKeys: String, CodingKey { case id, routine, hour, minute, weekdays }

    /// A hand-edited or damaged routines.json goes through the limits above:
    /// hour and minute are clamped, weekdays outside 1...7 dropped. Only a
    /// list of weekdays with none valid left is refused, since an empty list
    /// would mean every day.
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let weekdays = try c.decode([Int].self, forKey: .weekdays)
        self.init(id: try c.decode(UUID.self, forKey: .id), routine: try c.decode(String.self, forKey: .routine),
                  hour: try c.decode(Int.self, forKey: .hour), minute: try c.decode(Int.self, forKey: .minute),
                  weekdays: weekdays)
        if !weekdays.isEmpty, self.weekdays.isEmpty {
            throw DecodingError.dataCorruptedError(forKey: .weekdays, in: c, debugDescription: "no valid weekday")
        }
    }

    /// "Every day at 9:30 AM", "Mon, Fri at 6:05 PM": the time in the user's
    /// locale (12- or 24-hour), as History shows task times.
    public func summary(calendar: Calendar = .current, locale: Locale = .current) -> String {
        var cal = calendar
        cal.locale = locale
        let time = timeText(calendar: cal)
        guard !weekdays.isEmpty, weekdays.count < 7 else { return "Every day at \(time)" }
        let names = cal.shortWeekdaySymbols
        return weekdays.map { names[$0 - 1] }.joined(separator: ", ") + " at \(time)"
    }

    /// The hour and minute as a short time in `calendar`'s locale.
    func timeText(calendar: Calendar) -> String {
        guard let date = calendar.date(from: DateComponents(year: 2001, month: 1, day: 1, hour: hour, minute: minute)) else {
            return String(format: "%02d:%02d", hour, minute)
        }
        let style = Date.FormatStyle(date: .omitted, time: .shortened, locale: calendar.locale ?? .current,
                                     calendar: calendar, timeZone: calendar.timeZone)
        return date.formatted(style)
    }

    /// The first time this schedule fires after `date`, or nil. A time the
    /// clocks skip (spring forward) fires at the next time that exists; a
    /// time they repeat (fall back) fires at its first occurrence only.
    public func next(after date: Date, calendar: Calendar = .current) -> Date? {
        let at = DateComponents(hour: hour, minute: minute, second: 0)
        var from = date
        for _ in 0..<9 {  // a week and a day covers every weekday set, plus one repeated time
            guard let t = calendar.nextDate(after: from, matching: at, matchingPolicy: .nextTime) else { return nil }
            from = t
            // The second occurrence of a repeated time: that day already had it.
            if let first = calendar.nextDate(after: calendar.startOfDay(for: t).addingTimeInterval(-1), matching: at,
                                             matchingPolicy: .nextTime, repeatedTimePolicy: .first),
               first < t, calendar.isDate(first, inSameDayAs: t) {
                continue
            }
            if weekdays.isEmpty || weekdays.contains(calendar.component(.weekday, from: t)) { return t }
        }
        return nil
    }
}

/// The user's saved routines and their schedules. The client owns them
/// (the brain keeps routines for one session only): the app saves a routine
/// the brain offered on a finished task (task.updated `routine`), sends the
/// list with routines.set after each connect and on every change, and runs
/// one by name. The rules below are the brain's (gateway/routine_runner.py),
/// so a list the app sends is never refused for its names.
public struct RoutineLibrary: Codable, Equatable, Sendable {
    public static let maxRoutines = 32
    public static let maxNameLength = 80

    public private(set) var routines: [NamedRoutine]
    public private(set) var schedules: [RoutineSchedule]

    public init(routines: [NamedRoutine] = [], schedules: [RoutineSchedule] = []) {
        self.routines = routines
        self.schedules = schedules
    }

    enum CodingKeys: String, CodingKey { case routines, schedules }

    /// A routine or schedule that cannot be read is dropped on its own: the
    /// others still load. So is a routine the brain would refuse (a bad or
    /// repeated name, one past the 32nd): routines.set is all or nothing, so
    /// one hand-edited name would otherwise make every routine unusable. A
    /// file without schedules (an older or hand-written one) loads with none.
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        var kept = RoutineLibrary()
        for r in try c.decode([Lenient<NamedRoutine>].self, forKey: .routines).compactMap(\.value) {
            let name = r.name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard name == r.name, kept.nameProblem(name) == nil, kept.routines.count < Self.maxRoutines else { continue }
            kept.routines.append(r)
        }
        routines = kept.routines
        schedules = (try c.decodeIfPresent([Lenient<RoutineSchedule>].self, forKey: .schedules) ?? []).compactMap(\.value)
    }

    /// The brain's lookup key: words joined by one space, case folded
    /// (Python's casefold: "Straße" and "STRASSE" are the same name).
    public static func key(_ name: String) -> String {
        name.split(whereSeparator: \.isWhitespace).joined(separator: " ").folding(options: .caseInsensitive, locale: nil)
    }

    /// Why the brain would refuse this name, or nil.
    public func nameProblem(_ name: String) -> String? {
        if Self.key(name).isEmpty { return "Enter a name." }
        if name.unicodeScalars.count > Self.maxNameLength { return "Up to \(Self.maxNameLength) characters." }
        if !Self.printable(name) { return "Letters, digits, punctuation and spaces only." }
        if routine(named: name) != nil { return "That name is taken." }
        return nil
    }

    /// Python's str.isprintable: no control, format, private-use or
    /// unassigned characters, and no separator but the ASCII space.
    static func printable(_ s: String) -> Bool {
        s.unicodeScalars.allSatisfy { u in
            if u == " " { return true }
            switch u.properties.generalCategory {
            case .control, .format, .surrogate, .privateUse, .unassigned, .spaceSeparator, .lineSeparator, .paragraphSeparator:
                return false
            default:
                return true
            }
        }
    }

    public func routine(named name: String) -> NamedRoutine? {
        let k = Self.key(name)
        return routines.first { Self.key($0.name) == k }
    }

    /// Saves `plan` under `name`; returns why it was not saved, or nil.
    @discardableResult
    public mutating func save(name: String, plan: RoutinePlan) -> String? {
        let name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if let why = nameProblem(name) { return why }
        if routines.count >= Self.maxRoutines { return "Up to \(Self.maxRoutines) routines. Delete one first." }
        routines.append(NamedRoutine(name: name, plan: plan))
        return nil
    }

    /// Deletes the routine and every schedule for it.
    public mutating func delete(name: String) {
        let k = Self.key(name)
        routines.removeAll { Self.key($0.name) == k }
        schedules.removeAll { Self.key($0.routine) == k }
    }

    /// Adds a schedule for a saved routine; returns why not, or nil.
    @discardableResult
    public mutating func addSchedule(_ s: RoutineSchedule) -> String? {
        guard let r = routine(named: s.routine) else { return "Save the routine first." }
        var s = s
        s.routine = r.name
        if schedules.contains(where: { Self.key($0.routine) == Self.key(r.name) && $0.hour == s.hour && $0.minute == s.minute && $0.weekdays == s.weekdays }) {
            return "Already scheduled at that time."
        }
        schedules.append(s)
        return nil
    }

    public mutating func removeSchedule(id: UUID) {
        schedules.removeAll { $0.id == id }
    }

    public func schedules(for name: String) -> [RoutineSchedule] {
        let k = Self.key(name)
        return schedules.filter { Self.key($0.routine) == k }
    }

    /// What routines.set carries.
    public var wire: RoutinesSet { RoutinesSet(routines: routines) }

    /// Routine names due in (`from`, `to`], each once. A time missed by more
    /// than `grace` (the Mac slept, the app was closed) is skipped, never
    /// caught up: nobody expects a routine to run hours late. Only the last
    /// `grace` of the window is looked at, so after a long sleep a time that
    /// fell just before waking still runs while older ones are skipped.
    public func due(from: Date, to: Date, grace: TimeInterval = 120, calendar: Calendar = .current) -> [String] {
        guard to > from else { return [] }
        // next(after:) is strictly after: start a moment before the grace
        // window so a time exactly `grace` ago still counts.
        let start = max(from, to.addingTimeInterval(-grace - 0.001))
        var names: [String] = []
        for s in schedules {
            guard let t = s.next(after: start, calendar: calendar), t > from, t <= to, to.timeIntervalSince(t) <= grace,
                  let r = routine(named: s.routine), !names.contains(r.name)
            else { continue }
            names.append(r.name)
        }
        return names
    }

    // MARK: - Storage

    /// Application Support/SkyDive/routines.json, owner-only.
    public static var defaultURL: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("SkyDive").appendingPathComponent("routines.json")
    }

    public static func load(from url: URL) -> RoutineLibrary { loadReporting(from: url).library }

    /// The library, and where an unreadable file was kept. A file that
    /// exists but cannot be read at all (damaged, cut off, not JSON) loads as
    /// an empty library, but is first copied beside itself as
    /// routines.json.bad (owner-only): the next save replaces routines.json,
    /// and the user's routines must not be lost with it.
    public static func loadReporting(from url: URL) -> (library: RoutineLibrary, keptAside: URL?) {
        guard let d = try? Data(contentsOf: url) else { return (RoutineLibrary(), nil) }
        if let lib = try? JSONDecoder().decode(RoutineLibrary.self, from: d) { return (lib, nil) }
        let bad = url.appendingPathExtension("bad")
        do {
            try d.write(to: bad, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: bad.path)
            return (RoutineLibrary(), bad)
        } catch {
            return (RoutineLibrary(), nil)
        }
    }

    public func save(to url: URL) throws {
        let fm = FileManager.default
        try fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true,
                               attributes: [.posixPermissions: 0o700])
        let enc = JSONEncoder()
        enc.outputFormatting = [.sortedKeys]
        try enc.encode(self).write(to: url, options: .atomic)
        try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }
}

/// Decodes `T`, or nil when that one value is bad.
private struct Lenient<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}
