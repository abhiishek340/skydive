import SkyDiveCore
import SwiftUI

/// Settings > Routines: saved routines, their schedules, and the routines the
/// brain offered on finished tasks. See RoutinesModel for what goes on the wire.
struct RoutinesPane: View {
    @ObservedObject var state: AppState
    @ObservedObject var model: RoutinesModel
    /// Names typed for the offered routines, by candidate.
    @ViewState var names: [UUID: String] = [:]
    @ViewState var saveProblem: [UUID: String] = [:]
    /// The routine Delete is about to remove (asks first).
    @ViewState var deleteName: String?
    @ViewState var scheduleRoutine = ""
    @ViewState var scheduleTime = Calendar.current.date(bySettingHour: 9, minute: 0, second: 0, of: Date()) ?? Date()
    @ViewState var scheduleRepeat = Repeat.everyDay
    @ViewState var scheduleProblem: String?

    init(state: AppState) {
        self.state = state
        _model = ObservedObject(wrappedValue: state.routines)
    }

    /// How often a new schedule repeats.
    enum Repeat: Hashable, Identifiable {
        case everyDay, weekdays, weekends
        case day(Int)  // Calendar weekday, 1 = Sunday

        var id: String { title() }

        static func all(calendar: Calendar = .current) -> [Repeat] {
            let first = calendar.firstWeekday
            return [.everyDay, .weekdays, .weekends] + (0..<7).map { .day((first - 1 + $0) % 7 + 1) }
        }

        /// RoutineSchedule.weekdays: empty means every day.
        var weekdays: [Int] {
            switch self {
            case .everyDay: return []
            case .weekdays: return [2, 3, 4, 5, 6]
            case .weekends: return [1, 7]
            case .day(let d): return [d]
            }
        }

        func title(calendar: Calendar = .current) -> String {
            switch self {
            case .everyDay: return "Every day"
            case .weekdays: return "Weekdays"
            case .weekends: return "Weekends"
            case .day(let d): return "Every " + calendar.weekdaySymbols[d - 1]
            }
        }
    }

    var body: some View {
        Form {
            Section(header: FormHeader("How routines run")) {
                Text("A routine replays the steps of a task that went well, in the app it was recorded in. "
                     + "SkyDive keeps your routines on this Mac and gives them to the brain each time it connects.")
                    .font(T.callout).foregroundStyle(P.ink2)
                Text("Run starts it now in the current input mode (\(state.effectiveMode.title)). "
                     + "A routine runs only while SkyDive shares its app in Private mode, and never in Guide.")
                    .font(T.callout).foregroundStyle(P.ink2)
                Text("Scheduled runs are checked by the brain: the first scheduled run of each routine is a dry run (check it in History), "
                     + "and a scheduled run is skipped while the screen is locked or not shared. SkyDive must be open and connected at that time.")
                    .font(T.callout).foregroundStyle(P.ink2)
                connectionRow
            }
            savedSection
            if !model.library.routines.isEmpty { scheduleSection }
            if !model.candidates.isEmpty { candidatesSection }
            if model.note != nil || model.problem != nil {
                Section {
                    if let note = model.note { Text(note).font(T.callout).foregroundStyle(P.ink2) }
                    if let why = model.problem { Text(why).font(T.callout).foregroundStyle(P.danger) }
                }
            }
        }
        .confirmationDialog(
            "Delete “\(deleteName ?? "this routine")”?",
            isPresented: Binding(get: { deleteName != nil }, set: { if !$0 { deleteName = nil } }),
            titleVisibility: .visible
        ) {
            Button("Delete routine", role: .destructive) {
                if let name = deleteName { model.delete(name: name) }
                deleteName = nil
            }
            Button("Cancel", role: .cancel) { deleteName = nil }
        } message: {
            Text("The routine and its schedules are deleted from this Mac. This cannot be undone.")
        }
    }

    @ViewBuilder var connectionRow: some View {
        LabeledContent("Brain") {
            HStack {
                switch model.brainAccepts {
                case true?:
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(P.success)
                    Text("Connected; it has your routines").font(T.callout)
                case false?:
                    Image(systemName: "exclamationmark.circle").foregroundStyle(P.hold)
                    Text("Connected; it does not accept routines").font(T.callout)
                case nil:
                    Image(systemName: "circle").foregroundStyle(P.ink3)
                    Text("Not connected").font(T.callout)
                    Button("Connect") { model.connect() }
                }
            }
        }
    }

    var savedSection: some View {
        Section(header: FormHeader("Saved routines")) {
            if model.library.routines.isEmpty {
                Text("No routines yet. When a task in a shared app goes well, the brain may offer it as a routine; it appears below to save.")
                    .font(T.callout).foregroundStyle(P.ink3)
            }
            ForEach(model.library.routines, id: \.name) { r in
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(r.name).font(T.body)
                            Text("\(r.plan.target) · \(r.plan.steps.count) step\(r.plan.steps.count == 1 ? "" : "s") · “\(r.plan.request)”")
                                .font(T.caption).foregroundStyle(P.ink3).lineLimit(1)
                        }
                        Spacer()
                        Button("Run") { model.run(name: r.name) }
                            .disabled(model.runBlocked != nil)
                            .help(model.runBlocked ?? "Run it now in the current mode")
                        Button("Delete") { deleteName = r.name }
                    }
                    ForEach(model.library.schedules(for: r.name)) { s in
                        HStack {
                            Image(systemName: "clock").foregroundStyle(P.ink3)
                            Text(s.summary()).font(T.callout)
                            Spacer()
                            Button("Remove") { model.removeSchedule(id: s.id) }
                        }
                        .padding(.leading, 8)
                    }
                }
            }
        }
    }

    var scheduleSection: some View {
        Section(header: FormHeader("Add a schedule")) {
            Picker("Routine", selection: $scheduleRoutine) {
                Text("Choose a routine").tag("")
                ForEach(model.library.routines, id: \.name) { Text($0.name).tag($0.name) }
            }
            DatePicker("Time", selection: $scheduleTime, displayedComponents: .hourAndMinute)
            Picker("Repeat", selection: $scheduleRepeat) {
                ForEach(Repeat.all()) { Text($0.title()).tag($0) }
            }
            Button("Add schedule") {
                let c = Calendar.current.dateComponents([.hour, .minute], from: scheduleTime)
                scheduleProblem = model.addSchedule(routine: scheduleRoutine, hour: c.hour ?? 0, minute: c.minute ?? 0,
                                                    weekdays: scheduleRepeat.weekdays)
            }
            .disabled(scheduleRoutine.isEmpty)
            if let why = scheduleProblem { Text(why).font(T.callout).foregroundStyle(P.danger) }
        }
    }

    var candidatesSection: some View {
        Section(header: FormHeader("Offered by the brain")) {
            Text("Recent tasks the brain can replay. Nothing is kept until you save it.")
                .font(T.callout).foregroundStyle(P.ink2)
            ForEach(model.candidates) { c in
                VStack(alignment: .leading, spacing: 4) {
                    Text("\(c.plan.target) · \(c.plan.steps.count) step\(c.plan.steps.count == 1 ? "" : "s") · “\(c.plan.request)”")
                        .font(T.caption).foregroundStyle(P.ink3).lineLimit(2)
                    HStack {
                        TextField("Name", text: Binding(get: { names[c.id] ?? RoutinesModel.suggestedName(c) },
                                                        set: { names[c.id] = $0 }),
                                  prompt: Text("Name, up to 80 characters"))
                        Button("Save") {
                            let name = names[c.id] ?? RoutinesModel.suggestedName(c)
                            saveProblem[c.id] = model.save(c, name: name)
                        }
                        Button("Dismiss") { model.dismiss(c) }
                    }
                    if let why = saveProblem[c.id] { Text(why).font(T.callout).foregroundStyle(P.danger) }
                }
            }
        }
    }
}
