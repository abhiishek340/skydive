import SkyDiveCore
import SkyDiveDesktop
import SwiftUI

// History > Routines: saved routines with their schedules, and the routines
// the brain suggested on finished tasks. The sidebar lists them
// (`RoutinesList`); the detail shows one (`RoutineDetail`,
// `SuggestedRoutineDetail`). See RoutinesModel for what goes on the wire.

/// A row in the Routines sidebar: a saved routine (by name) or a suggestion.
enum RoutineSelection: Hashable {
    case saved(String)
    case suggested(UUID)
}

/// How often a new schedule repeats.
enum RoutineRepeat: Hashable, Identifiable {
    case everyDay, weekdays, weekends
    case day(Int)  // Calendar weekday, 1 = Sunday

    var id: String { title() }

    static func all(calendar: Calendar = .current) -> [RoutineRepeat] {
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

enum Routines {
    /// The one line under a routine: how it runs.
    static let footer = "Runs in the current mode, in its own app only. The first scheduled run is a dry run."

    /// "FixtureApp · 3 steps".
    static func meta(_ plan: RoutinePlan) -> String {
        "\(plan.target) · \(plan.steps.count) step\(plan.steps.count == 1 ? "" : "s")"
    }

    /// A recorded step in plain words: "Press “Export”", "Type in text field".
    static func words(_ s: RoutineStep) -> String {
        let verb = s.action.prefix(1).uppercased() + s.action.dropFirst()
        if let label = s.label, !label.isEmpty { return "\(verb) “\(label)”" }
        if let role = s.role, !role.isEmpty {
            return verb + (s.action == "type" ? " in " : " ") + roleWords(role).lowercased()
        }
        return verb
    }

    /// "AXMenuItem" → "Menu item".
    static func roleWords(_ role: String) -> String {
        let bare = role.hasPrefix("AX") ? String(role.dropFirst(2)) : role
        var out = ""
        for (i, ch) in bare.enumerated() {
            if i > 0 && ch.isUppercase { out += " " + ch.lowercased() } else { out.append(ch) }
        }
        return out
    }

    /// Saved routines and suggestions whose name contains `query`.
    static func filter(_ model: RoutinesModel, _ query: String) -> (saved: [NamedRoutine], suggested: [RoutinesModel.Candidate]) {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !term.isEmpty else { return (model.library.routines, model.candidates) }
        return (model.library.routines.filter { $0.name.localizedCaseInsensitiveContains(term) },
                model.candidates.filter { $0.title.localizedCaseInsensitiveContains(term) })
    }

    /// The row the detail shows: the selection while it still exists, else the first.
    static func shown(_ model: RoutinesModel, _ query: String, selection: RoutineSelection?) -> RoutineSelection? {
        let (saved, suggested) = filter(model, query)
        let all = saved.map { RoutineSelection.saved($0.name) } + suggested.map { RoutineSelection.suggested($0.id) }
        if let selection, all.contains(selection) { return selection }
        return all.first
    }
}

/// The Routines sidebar: Saved, then Suggested.
struct RoutinesList: View {
    @ObservedObject var model: RoutinesModel
    let query: String
    @Binding var selection: RoutineSelection?
    /// Delete asks first; the dialog lives on the window.
    let onDelete: (String) -> Void

    var body: some View {
        let (saved, suggested) = Routines.filter(model, query)
        List(selection: $selection) {
            if !saved.isEmpty {
                Section("Saved") {
                    ForEach(saved, id: \.name) { r in
                        row(r.name, caption: model.library.schedules(for: r.name).first?.summary() ?? Routines.meta(r.plan),
                            symbol: model.library.schedules(for: r.name).isEmpty ? "arrow.triangle.2.circlepath" : "clock")
                            .tag(RoutineSelection.saved(r.name))
                            .contextMenu {
                                Button("Run Now") { model.run(name: r.name) }.disabled(model.runBlocked != nil)
                                Divider()
                                Button("Delete…", role: .destructive) { onDelete(r.name) }
                            }
                    }
                }
            }
            if !suggested.isEmpty {
                Section("Suggested") {
                    ForEach(suggested) { c in
                        row(c.title, caption: Routines.meta(c.plan), symbol: "lightbulb")
                            .tag(RoutineSelection.suggested(c.id))
                            .contextMenu { Button("Dismiss") { model.dismiss(c) } }
                    }
                }
            }
        }
        .onDeleteCommand {
            if case .saved(let name)? = selection { onDelete(name) }
        }
    }

    func row(_ title: String, caption: String, symbol: String) -> some View {
        HStack(spacing: Theme.Space.s) {
            Image(systemName: symbol).font(.system(size: Theme.Metric.icon)).foregroundStyle(.secondary)
                .frame(width: 16)
                .accessibilityHidden(true)  // the section (Saved, Suggested) and the caption say it
            VStack(alignment: .leading, spacing: 1) {
                // System colours, as in the Tasks sidebar: title and caption dim together.
                Text(title).font(T.body).foregroundStyle(.primary).lineLimit(1)
                Text(caption).font(T.caption).foregroundStyle(.secondary).lineLimit(1)
            }
        }
        .frame(minHeight: 32)
        .accessibilityElement(children: .ignore)
        .axText(title, value: caption)
    }
}

/// Connection and problem, above the routine detail (the last note sits at the bottom). Nothing when
/// the brain has the routines and nothing went wrong.
struct RoutinesNotices: View {
    @ObservedObject var model: RoutinesModel

    /// Whether there is anything to show.
    static func shows(_ model: RoutinesModel) -> Bool { model.brainAccepts != true || model.problem != nil }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            switch model.brainAccepts {
            case nil: NoticeRow(.warning, "Not connected", actions: [.button("Connect") { model.connect() }])
            case false?: NoticeRow(.warning, "This brain doesn't accept routines.")
            case true?: EmptyView()
            }
            if let why = model.problem { NoticeRow(.critical, why) }
        }
    }
}

/// One saved routine: what it does, when it runs, Run and Schedule.
struct RoutineDetail: View {
    @ObservedObject var model: RoutinesModel
    let routine: NamedRoutine
    @ViewState var scheduling = false
    @ViewState var time = Calendar.current.date(bySettingHour: 9, minute: 0, second: 0, of: Date()) ?? Date()
    @ViewState var repeatChoice = RoutineRepeat.everyDay
    @ViewState var problem: String?

    var body: some View {
        let schedules = model.library.schedules(for: routine.name)
        VStack(alignment: .leading, spacing: Theme.Space.l) {
            HStack(alignment: .top, spacing: Theme.Space.m) {
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    Text(routine.name).font(T.title).lineLimit(2).textSelection(.enabled)
                        .accessibilityAddTraits(.isHeader)
                    Text(Routines.meta(routine.plan)).font(T.caption).foregroundStyle(P.secondaryText)
                }
                Spacer(minLength: Theme.Space.m)
                // The tooltip says why it is blocked; VoiceOver hears "Run Now", dimmed, and why.
                IconButton("play.fill", help: model.runBlocked ?? "Run Now", label: "Run Now",
                           hint: model.runBlocked ?? "Runs \(routine.name) in the current mode") { model.run(name: routine.name) }
                    .disabled(model.runBlocked != nil)
            }
            DetailSection("Schedule") {
                if schedules.isEmpty {
                    Text("Runs only when you start it.").font(T.secondary).foregroundStyle(P.secondaryText)
                        .frame(minHeight: Theme.Metric.row)
                }
                ForEach(schedules) { s in
                    HStack(spacing: Theme.Space.s) {
                        Image(systemName: "clock").font(.system(size: Theme.Metric.icon)).foregroundStyle(P.secondaryText)
                            .accessibilityHidden(true)
                        Text(s.summary()).font(T.body)
                        Spacer()
                        IconButton("xmark", help: "Remove Schedule", hint: s.summary()) { model.removeSchedule(id: s.id) }
                    }
                    .frame(minHeight: Theme.Metric.row)
                    .accessibilityElement(children: .contain)
                }
                Button("Schedule…") {
                    problem = nil
                    scheduling = true
                }
                .buttonStyle(.secondaryAction).controlSize(.small)
                .padding(.top, Theme.Space.xs)
                .popover(isPresented: $scheduling, arrowEdge: .bottom) { schedulePopover }
            }
            StepsPreview(plan: routine.plan)
            Text(Routines.footer).font(T.caption).foregroundStyle(P.secondaryText)
        }
    }

    var schedulePopover: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            Grid(alignment: .leading, horizontalSpacing: Theme.Space.s, verticalSpacing: Theme.Space.s) {
                GridRow {
                    Text("Time").gridColumnAlignment(.trailing)
                    DatePicker("Time", selection: $time, displayedComponents: .hourAndMinute).labelsHidden()
                }
                GridRow {
                    Text("Repeat")
                    Picker("Repeat", selection: $repeatChoice) {
                        ForEach(RoutineRepeat.all()) { Text($0.title()).tag($0) }
                    }
                    .labelsHidden().fixedSize()
                }
            }
            if let why = problem { Text(why).font(T.secondary).foregroundStyle(P.dangerText).fixedSize(horizontal: false, vertical: true) }
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { scheduling = false }.keyboardShortcut(.cancelAction)
                Button("Add") {
                    let c = Calendar.current.dateComponents([.hour, .minute], from: time)
                    problem = model.addSchedule(routine: routine.name, hour: c.hour ?? 0, minute: c.minute ?? 0,
                                                weekdays: repeatChoice.weekdays)
                    if problem == nil { scheduling = false }
                }
                .buttonStyle(.primaryAction).keyboardShortcut(.defaultAction)
            }
        }
        .padding(Theme.Space.l)
        .frame(width: 280)
        .announcing(problem)
    }
}

/// A routine the brain suggested: name it and save it, or dismiss it.
struct SuggestedRoutineDetail: View {
    @ObservedObject var model: RoutinesModel
    let candidate: RoutinesModel.Candidate
    @ViewState var name: String
    @ViewState var problem: String?

    init(model: RoutinesModel, candidate: RoutinesModel.Candidate) {
        self.model = model
        self.candidate = candidate
        _name = ViewState(initialValue: RoutinesModel.suggestedName(candidate))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.l) {
            HStack(alignment: .top, spacing: Theme.Space.m) {
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    Text(candidate.title).font(T.title).lineLimit(2)
                        .accessibilityAddTraits(.isHeader)
                    Text("Suggested · " + Routines.meta(candidate.plan)).font(T.caption).foregroundStyle(P.secondaryText)
                }
                Spacer(minLength: Theme.Space.m)
                IconButton("xmark", help: "Dismiss Suggestion") { model.dismiss(candidate) }
            }
            VStack(alignment: .leading, spacing: Theme.Space.xs) {
                HStack(spacing: Theme.Space.s) {
                    TextField("Name", text: $name, prompt: Text("Up to 80 characters"))
                        .textFieldStyle(.roundedBorder)
                        .onSubmit(save)
                        .axControl("Routine name", hint: "Up to 80 characters. Return saves it.")
                    Button("Save", action: save).buttonStyle(.primaryAction)
                        .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                if let why = problem { Text(why).font(T.secondary).foregroundStyle(P.dangerText) }
            }
            StepsPreview(plan: candidate.plan)
            Text(Routines.footer).font(T.caption).foregroundStyle(P.secondaryText)
        }
        .announcing(problem)
    }

    func save() { problem = model.save(candidate, name: name) }
}

/// The recorded request and steps of a routine, numbered.
struct StepsPreview: View {
    let plan: RoutinePlan

    var body: some View {
        DetailSection("Steps") {
            Text("“\(plan.request)”").font(T.secondary).foregroundStyle(P.secondaryText).lineLimit(2)
                .padding(.bottom, Theme.Space.xs)
            ForEach(Array(plan.steps.enumerated()), id: \.offset) { i, s in
                HStack(spacing: Theme.Space.s) {
                    Text("\(i + 1)").font(T.caption.monospacedDigit()).foregroundStyle(P.tertiaryText)
                        .frame(minWidth: 16, alignment: .trailing)
                    Text(Routines.words(s)).font(T.body).lineLimit(1)
                    Spacer(minLength: Theme.Space.s)
                    if let role = s.role, s.label?.isEmpty == false {
                        Text(Routines.roleWords(role)).font(T.caption).foregroundStyle(P.secondaryText)
                    }
                }
                .frame(minHeight: Theme.Metric.row)
                .accessibilityElement(children: .combine)
                if i < plan.steps.count - 1 { Divider().padding(.leading, HistoryView.rowTextInset) }
            }
        }
    }
}

extension View {
    /// Reads a problem out as it appears: red text under a control is easy to miss without sight.
    func announcing(_ problem: String?) -> some View {
        onChange(of: problem) { _, why in
            if let why, !why.isEmpty { AccessibilityNotification.Announcement(why).post() }
        }
    }
}

/// A titled block in a detail pane: a small header, then rows.
struct DetailSection<Content: View>: View {
    let title: String
    let content: Content

    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(T.caption.weight(.semibold)).foregroundStyle(P.secondaryText)
                .accessibilityAddTraits(.isHeader)
                .padding(.bottom, Theme.Space.xs)
            content
        }
    }
}

