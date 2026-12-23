import AppKit
import SkyDiveCore
import SkyDiveDesktop
import SwiftUI

/// History: tasks by day and saved routines, in one window (760 x 500).
/// A task shows its steps in plain words; the raw command lines and the six
/// clocks (See, Send, Think, Act, App, Check) sit in a collapsed Timing
/// section. Two actions: Replay as Dry Run, and Share (receipt and log).
struct HistoryView: View {
    enum Tab: String, CaseIterable {
        case tasks = "Tasks", routines = "Routines"
    }

    static let size = CGSize(width: 760, height: 500)
    /// The sidebar's own row and search-field inset, so the picker lines up with them.
    static let sidebarInset: CGFloat = 10

    @ObservedObject var state: AppState
    @ObservedObject var routines: RoutinesModel
    @ViewState var tab: Tab
    @ViewState var selection: String?
    @ViewState var routineSelection: RoutineSelection?
    @ViewState var query = ""
    @ViewState var receiptFor: TaskRecord?
    /// A receipt save or copy from Share that failed, until dismissed.
    @ViewState var exportProblem: String?
    @ViewState var timingOpen: Bool
    /// The routine Delete is about to remove (asks first).
    @ViewState var deleteRoutine: String?
    /// ⌘F puts the cursor in the sidebar's search field (macOS 15 and later).
    @ViewState var searchFocused = false

    init(state: AppState, selection: String? = nil, tab: Tab = .tasks, timingOpen: Bool = false, routine: RoutineSelection? = nil) {
        _state = ObservedObject(wrappedValue: state)
        _routines = ObservedObject(wrappedValue: state.routines)
        _selection = ViewState(initialValue: selection)
        _tab = ViewState(initialValue: tab)
        _timingOpen = ViewState(initialValue: timingOpen)
        _routineSelection = ViewState(initialValue: routine)
    }

    // MARK: - Tasks

    var filtered: [TaskRecord] {
        Self.filter(state.tasks, matching: query)
    }

    private static func searchTerm(_ query: String) -> String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func filter(_ tasks: [TaskRecord], matching query: String) -> [TaskRecord] {
        let term = searchTerm(query)
        return term.isEmpty ? tasks : tasks.filter { $0.title.localizedCaseInsensitiveContains(term) }
    }

    var groups: [(String, [TaskRecord])] {
        let cal = Calendar.current
        var today: [TaskRecord] = [], yesterday: [TaskRecord] = [], earlier: [TaskRecord] = []
        for t in filtered {
            if cal.isDateInToday(t.started) { today.append(t) } else if cal.isDateInYesterday(t.started) { yesterday.append(t) } else { earlier.append(t) }
        }
        return [("Today", today), ("Yesterday", yesterday), ("Earlier", earlier)].filter { !$0.1.isEmpty }
    }

    static func detailTask(from tasks: [TaskRecord], matching query: String, selection: String?) -> TaskRecord? {
        let visible = filter(tasks, matching: query)
        return visible.first { $0.id == selection } ?? visible.first { $0.state != "active" } ?? visible.first
    }

    // MARK: - Layout

    var body: some View {
        NavigationSplitView {
            sidebar
                .navigationSplitViewColumnWidth(min: 220, ideal: 260, max: 320)
        } detail: {
            Group {
                switch tab {
                case .tasks: tasksDetail
                case .routines: routinesDetail
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(P.windowBackground)
        }
        .tint(P.accent)
        .frame(width: Self.size.width, height: Self.size.height)
        .background(NoInitialFieldFocus())
        .sheet(item: $receiptFor) { ReceiptView(task: $0) }
        .onChange(of: selection) { exportProblem = nil }  // it was about the task that was showing
        .announcing(exportProblem)
        .confirmationDialog(
            "Delete “\(deleteRoutine ?? "this routine")”?",
            isPresented: Binding(get: { deleteRoutine != nil }, set: { if !$0 { deleteRoutine = nil } }),
            titleVisibility: .visible
        ) {
            Button("Delete Routine", role: .destructive) {
                if let name = deleteRoutine { routines.delete(name: name) }
                deleteRoutine = nil
            }
            Button("Cancel", role: .cancel) { deleteRoutine = nil }
        } message: {
            Text("Its schedules are deleted too.")
        }
        // The last note ("Scheduled …") is about the routine it came from: drop
        // it when the user picks another row (not when a saved or deleted row
        // leaves the list and the selection clears).
        .onChange(of: routineSelection) { old, new in if old != nil, new != nil { routines.clearNote() } }
        .onAppear {
            if selection == nil { selection = Self.detailTask(from: state.tasks, matching: query, selection: nil)?.id }
            if routineSelection == nil { routineSelection = Routines.shown(routines, query, selection: nil) }
        }
    }

    var sidebar: some View {
        Group {
            switch tab {
            case .tasks:
                List(selection: $selection) {
                    ForEach(groups, id: \.0) { g in
                        Section(g.0) {
                            ForEach(g.1) { t in row(t).tag(t.id) }
                        }
                    }
                }
            case .routines:
                RoutinesList(model: routines, query: query, selection: $routineSelection) { deleteRoutine = $0 }
            }
        }
        .searchable(text: $query, placement: .sidebar, prompt: "Search")
        .modifier(SearchFocus(focused: $searchFocused))
        .background {
            // ⌘F: find, like every Mac list. Hidden: the search field is the visible control.
            Button("Find") { searchFocused = true }
                .keyboardShortcut("f")
                .frame(width: 0, height: 0).opacity(0)
                .accessibilityHidden(true)
        }
        .safeAreaInset(edge: .top, spacing: 0) {
            // Equal segments across the search field's width, so the two share edges.
            FillSegmented(label: "Show", items: Tab.allCases.map { ($0.rawValue, $0) }, selection: $tab)
                .axControl("Show", hint: "Tasks or Routines", value: tab.rawValue)
                .frame(maxWidth: .infinity)
                .padding(.horizontal, Self.sidebarInset)
            .padding(.bottom, Theme.Space.s)
        }
    }

    func row(_ t: TaskRecord) -> some View {
        HStack(spacing: Theme.Space.s) {
            StepGlyph(status: Self.rowStatus(t))
            VStack(alignment: .leading, spacing: 1) {
                // System colours: in a vibrant or inactive sidebar the title and
                // caption dim together, so the caption never out-ranks the title.
                Text(t.title).font(T.body).foregroundStyle(.primary).lineLimit(2)
                Text(Self.rowCaption(t)).font(T.caption).foregroundStyle(.secondary).lineLimit(1)
            }
        }
        .frame(minHeight: 32)
        .help(t.title)
        .accessibilityElement(children: .ignore)
        // The glyph's tick or cross is said in words: colour and shape alone say nothing to VoiceOver.
        .axText(t.title, value: "\(Self.rowStatus(t).words), \(Self.rowCaption(t))")
    }

    static func rowStatus(_ t: TaskRecord) -> Step.Status { t.state == "active" ? .active : t.landed ? .done : .failed }

    @ViewBuilder var tasksDetail: some View {
        if let t = Self.detailTask(from: state.tasks, matching: query, selection: selection) {
            detail(t)
        } else if Self.searchTerm(query).isEmpty {
            ContentUnavailableView {
                Label("No Tasks", systemImage: "clock")
            } description: {
                Text("Tasks you ask for show up here.")
            }
        } else {
            ContentUnavailableView.search(text: Self.searchTerm(query))
        }
    }

    func detail(_ t: TaskRecord) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Theme.Space.l) {
                header(t)
                if let why = exportProblem { NoticeRow(.critical, why, actions: [.dismiss { exportProblem = nil }]) }
                if let notice = Self.endingNotice(t) { notice }
                if !t.notes.isEmpty {
                    Text(t.notes.joined(separator: " ")).font(T.body).foregroundStyle(P.secondaryText)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                }
                steps(t)
                if t.steps.contains(where: { $0.totalMs > 0 }) { timing(t) }
            }
            .padding(.horizontal, Theme.Space.xl)
            .padding(.vertical, Theme.Space.l)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .id(t.id)
    }

    func header(_ t: TaskRecord) -> some View {
        HStack(alignment: .top, spacing: Theme.Space.m) {
            VStack(alignment: .leading, spacing: Theme.Space.xs) {
                Text(t.title).font(T.title).lineLimit(2).textSelection(.enabled)
                    .accessibilityAddTraits(.isHeader)
                Text(Self.meta(t)).font(T.caption).foregroundStyle(P.secondaryText)
            }
            Spacer(minLength: Theme.Space.m)
            HStack(spacing: Theme.Space.xs) {
                IconButton("arrow.counterclockwise", help: "Replay as Dry Run",
                           hint: "Asks for this task again in Dry Run: it plans and clicks nothing") {
                    // The brain runs a replay as a dry run for that task only:
                    // the mode you picked stays (it used to switch to Dry Run for good).
                    state.ask(t.title, replay: true)  // never remembered: the title may be model text
                }
                shareMenu(t)
            }
        }
    }

    /// Receipt and log: show, copy or save. Nothing is uploaded.
    func shareMenu(_ t: TaskRecord) -> some View {
        let finished = Self.finished(t)
        return Menu {
            Button("Show Receipt") { receiptFor = t }.disabled(!finished)
            ReceiptMenuItems(task: t) { exportProblem = $0 }.disabled(!finished)
            Divider()
            Button("Copy Log") { Self.copyLog(t) }.disabled(t.steps.isEmpty)
        } label: {
            Image(systemName: "square.and.arrow.up")
                .font(.system(size: Theme.Metric.icon, weight: .medium))
                .foregroundStyle(P.secondaryText)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .tint(P.secondaryText)
        .fixedSize()
        .frame(width: Theme.Metric.iconHit, height: Theme.Metric.iconHit)
        .help("Share")
        .axControl("Share", hint: "Show, copy or save the receipt, or copy the log")
    }

    /// The steps as text for the clipboard, masked like history.json
    /// (`TaskRecord.forDisk`): typed text never leaves through Copy Log.
    static func logText(_ t: TaskRecord) -> String {
        t.forDisk.steps.map { "\($0.line)\t\(String(format: "%.2f s", $0.totalMs / 1000))" }.joined(separator: "\n")
    }

    static func copyLog(_ t: TaskRecord) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(logText(t), forType: .string)
    }

    /// Each step in plain words, with how it went and how long it took. The
    /// command line is the row's tooltip (and in Timing).
    func steps(_ t: TaskRecord) -> some View {
        DetailSection("Steps") {
            if t.steps.isEmpty {
                Text("No steps recorded.").font(T.secondary).foregroundStyle(P.secondaryText)
                    .frame(minHeight: Theme.Metric.row)
            }
            ForEach(Array(t.steps.enumerated()), id: \.1.id) { i, s in
                stepRow(i + 1, s)
                if i < t.steps.count - 1 { Divider().padding(.leading, Self.rowTextInset) }
            }
        }
    }

    func stepRow(_ n: Int, _ s: Step) -> some View {
        HStack(spacing: Theme.Space.s) {
            Text("\(n)").font(T.caption.monospacedDigit()).foregroundStyle(P.tertiaryText)
                .frame(minWidth: 16, alignment: .trailing)
            Text(Self.words(s)).font(T.body).lineLimit(1).truncationMode(.tail)
            Spacer(minLength: Theme.Space.s)
            Self.outcome(s)
            Text(s.totalMs > 0 ? String(format: "%.1f s", s.totalMs / 1000) : "")
                .font(T.caption.monospacedDigit()).foregroundStyle(P.secondaryText)
                .frame(minWidth: 40, alignment: .trailing)
        }
        .frame(minHeight: Theme.Metric.row)
        .contentShape(Rectangle())
        .help(s.line)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Step \(n), \(Self.words(s)), \(Self.outcomeWords(s))"
                            + (s.totalMs > 0 ? String(format: ", %.1f seconds", s.totalMs / 1000) : ""))
    }

    /// Where a numbered row's text starts: dividers start there too.
    static let rowTextInset: CGFloat = 16 + Theme.Space.s

    static func words(_ s: Step) -> String { s.text.isEmpty ? s.line : s.text }

    static func outcomeWords(_ s: Step) -> String {
        switch s.status {
        case .done: return s.ok ? "done" : "failed"
        case .failed: return "failed"
        case .active: return "running"
        case .waiting: return "waiting"
        case .todo: return "not started"
        }
    }

    @ViewBuilder static func outcome(_ s: Step) -> some View {
        let size = Font.system(size: 10, weight: .bold)
        switch s.status {
        case .done where s.ok: Image(systemName: "checkmark").font(size).foregroundStyle(P.accent)
        case .done, .failed: Image(systemName: "xmark").font(size).foregroundStyle(P.danger)
        case .active: ProgressView().controlSize(.mini)
        case .waiting: Image(systemName: "hourglass").font(size).foregroundStyle(P.holdText)
        case .todo: Image(systemName: "circle").font(.system(size: 8)).foregroundStyle(P.tertiaryText)
        }
    }

    // MARK: - Timing

    func timing(_ t: TaskRecord) -> some View {
        let scale = max(1, t.steps.map(\.totalMs).max() ?? 1)
        return DisclosureGroup(isExpanded: $timingOpen) {
            VStack(alignment: .leading, spacing: Theme.Space.m) {
                legend
                ForEach(Array(t.steps.enumerated()), id: \.1.id) { i, s in timingRow(i + 1, s, scale: scale) }
            }
            .padding(.top, Theme.Space.s)
            .padding(.leading, Theme.Space.xs)
        } label: {
            Text("Timing").font(T.caption.weight(.semibold)).foregroundStyle(P.secondaryText)
        }
    }

    static let clockNames = ["See", "Send", "Think", "Act", "App", "Check"]
    static let clockColors: [Color] = [P.secondaryText, P.secondaryText.opacity(0.5), P.accent, P.accentBright.opacity(0.6), P.info, P.info.opacity(0.45)]

    var legend: some View {
        HStack(spacing: Theme.Space.m) {
            ForEach(0..<6) { i in
                HStack(spacing: Theme.Space.xs) {
                    RoundedRectangle(cornerRadius: 2).fill(Self.clockColors[i]).frame(width: 8, height: 8)
                    Text(Self.clockNames[i]).font(T.caption).foregroundStyle(P.secondaryText)
                }
            }
            HStack(spacing: Theme.Space.xs) {
                Hatch().frame(width: 8, height: 8).clipShape(RoundedRectangle(cornerRadius: 2))
                Text("Waiting on you").font(T.caption).foregroundStyle(P.secondaryText)
            }
        }
        .accessibilityHidden(true)
    }

    func timingRow(_ n: Int, _ s: Step, scale: Double) -> some View {
        let values = [s.see, s.send, s.think, s.act, s.app, s.check].map { $0 ?? 0 }
        return VStack(alignment: .leading, spacing: Theme.Space.xs) {
            HStack(spacing: Theme.Space.s) {
                Text("\(n)").font(T.caption.monospacedDigit()).foregroundStyle(P.tertiaryText)
                    .frame(minWidth: 16, alignment: .trailing)
                Text(s.line).font(T.mono).foregroundStyle(P.text).lineLimit(1).truncationMode(.middle)
                    .textSelection(.enabled)
                Spacer(minLength: Theme.Space.s)
                if let waited = s.waitedMs, waited > 0 {
                    Text(String(format: "you: %.1f s", waited / 1000)).font(T.caption.monospacedDigit()).foregroundStyle(P.secondaryText)
                }
            }
            TimingBar(values: values, waited: s.waitedMs ?? 0, scale: scale)
                .frame(height: 8)
                .padding(.leading, 16 + Theme.Space.s)
                .help(zip(Self.clockNames, values).map { "\($0) \(Int($1)) ms" }.joined(separator: "  "))
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Step \(n), \(s.line): " + zip(Self.clockNames, values).map { "\($0) \(Int($1)) milliseconds" }.joined(separator: ", "))
    }

    // MARK: - Routines

    @ViewBuilder var routinesDetail: some View {
        let shown = Routines.shown(routines, query, selection: routineSelection)
        ScrollView {
            VStack(alignment: .leading, spacing: Theme.Space.l) {
                if RoutinesNotices.shows(routines) { RoutinesNotices(model: routines) }
                switch shown {
                case .saved(let name)?:
                    if let r = routines.library.routine(named: name) { RoutineDetail(model: routines, routine: r).id(r.name) }
                case .suggested(let id)?:
                    if let c = routines.candidates.first(where: { $0.id == id }) { SuggestedRoutineDetail(model: routines, candidate: c).id(c.id) }
                case nil:
                    EmptyView()
                }
            }
            .padding(.horizontal, Theme.Space.xl)
            .padding(.vertical, Theme.Space.l)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if let note = routines.note, routines.problem == nil {
                Label(note, systemImage: "checkmark.circle")
                    .font(T.caption).foregroundStyle(P.secondaryText).lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Theme.Space.xl)
                    .padding(.vertical, Theme.Space.s)
            }
        }
        .overlay {
            if shown == nil {
                if Self.searchTerm(query).isEmpty {
                    ContentUnavailableView {
                        Label("No Routines", systemImage: "arrow.triangle.2.circlepath")
                    } description: {
                        Text("When a task goes well, SkyDive can suggest it as a routine.")
                    }
                } else {
                    ContentUnavailableView.search(text: Self.searchTerm(query))
                }
            }
        }
    }

    // MARK: - Words

    /// The start time, and how it ended when that was not plain done (T8.2).
    static func rowCaption(_ t: TaskRecord) -> String {
        let time = t.started.formatted(date: .omitted, time: .shortened)
        // No ending recorded (an older brain or history.json): the detail says "Stopped.", so the row does too.
        if t.ending == nil, t.state == "stopped" { return "\(time) · Stopped" }
        guard let e = t.ending, e.status != "done" else { return time }
        return "\(time) · \(e.headline)"
    }

    /// "Today 14:05 · Background · 6 steps · 12 s".
    static func meta(_ t: TaskRecord) -> String {
        let cal = Calendar.current
        let day = cal.isDateInToday(t.started) ? "Today" : cal.isDateInYesterday(t.started) ? "Yesterday"
            : t.started.formatted(.dateTime.day().month(.abbreviated))
        let mode = InputMode(rawValue: t.mode)?.title ?? t.mode.capitalized
        let steps = "\(t.steps.count) step\(t.steps.count == 1 ? "" : "s")"
        return [day + " " + t.started.formatted(date: .omitted, time: .shortened), mode, steps, formatDuration(t.duration)]
            .joined(separator: " · ")
    }

    /// How a task that did not simply finish ended, as one notice.
    static func endingNotice(_ t: TaskRecord) -> NoticeRow? {
        if let e = t.ending, e.status != "done" {
            let soft = ["asked", "unverified", "stopped"].contains(e.status)
            let reason = e.shownReason
            return NoticeRow(soft ? .warning : .critical, endingWords(e.headline, reason))
        }
        if t.ending == nil, t.state == "stopped" { return NoticeRow(.warning, "Stopped.") }
        return nil
    }

    /// "Stuck. No Attach button." Two sentences, not "Stuck: No…": the
    /// reason is a sentence and starts with a capital.
    static func endingWords(_ headline: String, _ reason: String) -> String {
        reason.isEmpty ? "\(headline)." : "\(headline). \(reason)"
    }

    /// A task with a receipt to show and export (P-15): not running or waiting.
    static func finished(_ t: TaskRecord) -> Bool { t.state != "active" && t.state != "queued" }
}

/// One step's six clocks as a stacked bar, scaled to the slowest step. The
/// confirmation wait inside Act is hatched amber.
struct TimingBar: View {
    let values: [Double]
    let waited: Double
    let scale: Double

    var body: some View {
        GeometryReader { geo in
            let width = geo.size.width
            HStack(spacing: 1) {
                ForEach(0..<values.count, id: \.self) { i in
                    let w = max(0, values[i] / scale * width)
                    if w > 0 {
                        if i == 3, waited > 0 {
                            let ww = min(w, waited / scale * width)
                            HStack(spacing: 0) {
                                RoundedRectangle(cornerRadius: 2).fill(HistoryView.clockColors[3]).frame(width: max(1, w - ww))
                                Hatch().frame(width: ww).clipShape(RoundedRectangle(cornerRadius: 2))
                            }
                        } else {
                            RoundedRectangle(cornerRadius: 2).fill(HistoryView.clockColors[i]).frame(width: max(1.5, w))
                        }
                    }
                }
            }
            .frame(width: width, alignment: .leading)
        }
    }
}

/// Amber diagonal stripes for time spent waiting on a confirmation.
struct Hatch: View {
    var body: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(origin: .zero, size: size)), with: .color(P.hold.opacity(0.25)))
            var x: CGFloat = -size.height
            while x < size.width {
                var p = Path()
                p.move(to: CGPoint(x: x, y: size.height))
                p.addLine(to: CGPoint(x: x + size.height, y: 0))
                ctx.stroke(p, with: .color(P.hold), lineWidth: 1.6)
                x += 4
            }
        }
    }
}

/// ⌘F focuses the search field where SwiftUI can (`searchFocused`, macOS 15).
private struct SearchFocus: ViewModifier {
    @Binding var focused: Bool
    @FocusState private var field: Bool

    func body(content: Content) -> some View {
        if #available(macOS 15.0, *) {
            content
                .searchFocused($field)
                .onChange(of: focused) { _, on in
                    if on { field = true; focused = false }
                }
        } else {
            content
        }
    }
}

/// A segmented control whose segments share the available width equally
/// (SwiftUI's segmented picker keeps its natural width on macOS).
struct FillSegmented<Value: Hashable>: NSViewRepresentable {
    let label: String
    let items: [(String, Value)]
    @Binding var selection: Value

    func makeNSView(context: Context) -> NSSegmentedControl {
        let c = NSSegmentedControl(labels: items.map(\.0), trackingMode: .selectOne,
                                   target: context.coordinator, action: #selector(Coordinator.changed(_:)))
        c.segmentDistribution = .fillEqually
        c.setContentHuggingPriority(.defaultLow, for: .horizontal)
        c.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        c.setAccessibilityLabel(label)
        return c
    }

    func updateNSView(_ c: NSSegmentedControl, context: Context) {
        context.coordinator.parent = self
        c.selectedSegment = items.firstIndex { $0.1 == selection } ?? -1
    }

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    final class Coordinator: NSObject {
        var parent: FillSegmented
        init(_ parent: FillSegmented) { self.parent = parent }
        @objc func changed(_ c: NSSegmentedControl) {
            guard parent.items.indices.contains(c.selectedSegment) else { return }
            parent.selection = parent.items[c.selectedSegment].1
        }
    }
}

/// AppKit makes a new window's first text field key, with its text selected
/// (a suggested routine's name in History). This hands that focus back to the
/// window once, when the view lands in it, so nothing opens mid-edit; a click
/// or Tab still focuses the field.
struct NoInitialFieldFocus: NSViewRepresentable {
    final class Probe: NSView {
        private var done = false
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            guard !done, let w = window else { return }
            done = true
            RunLoop.main.perform {
                guard let editor = w.firstResponder as? NSTextView, editor.isFieldEditor else { return }
                w.makeFirstResponder(nil)
            }
        }
    }

    func makeNSView(context: Context) -> Probe { Probe() }
    func updateNSView(_ nsView: Probe, context: Context) {}
}
