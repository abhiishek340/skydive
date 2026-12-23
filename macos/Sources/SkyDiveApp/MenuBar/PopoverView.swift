import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// The menu-bar popover (also the floating command box). One primary action,
/// the ask field; under it at most one notice; then what SkyDive is doing
/// (the running task, the answer, the queue, watches), the last few tasks,
/// and a bottom bar with the mode, where data goes, and a More menu.
///
/// Idle with nothing pending it is only the field and the bottom bar.
struct PopoverView: View {
    @ObservedObject var state: AppState
    var openSettings: () -> Void = {}
    /// Opens History, with that task selected when an id is given.
    var openHistory: (String?) -> Void = { _ in }
    @FocusState var askFocused: Bool
    /// Drive was chosen without consent: ask first.
    @ViewState var askDrive = false
    @Environment(\.uiSnapshot) private var snapshot

    var body: some View {
        VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: Theme.Space.s) {
                askField
                if hasNotice { notices }
            }
            .padding([.horizontal, .top], Theme.Space.l)
            // A notice row carries its own 4 pt; keep the gap under it at 16.
            .padding(.bottom, hasNotice ? Theme.Space.m : Theme.Space.l)
            if hasActivity {
                Divider()
                activity.padding(Theme.Space.l)
            }
            if !state.recent.isEmpty {
                Divider()
                recent.padding(.horizontal, Theme.Space.l).padding(.top, Theme.Space.m).padding(.bottom, Theme.Space.s)
            }
            Divider()
            bottomBar
        }
        .frame(width: Theme.Metric.popoverWidth)
        .background(P.windowBackground.opacity(Theme.Accessibility.reduceTransparency ? 1 : 0))
        .onAppear {
            guard !snapshot else { return }
            // A signed-in Codex CLI makes the model notice offer the ChatGPT plan.
            if state.modelOffer != nil && state.chatgptSignIn == .unchecked { state.checkChatGPTPlan() }
            DispatchQueue.main.async { askFocused = true }
        }
    }

    // MARK: - Ask

    var askField: some View {
        HStack(spacing: Theme.Space.xs) {
            Button { state.listening ? state.stopListening() : state.startListening() } label: {
                Image(systemName: "mic.fill")
                    .font(.system(size: Theme.Metric.icon, weight: .semibold))
                    .foregroundStyle(state.listening ? Color.white : P.secondaryText)
                    .frame(width: Theme.Metric.iconHit, height: Theme.Metric.iconHit)
                    .background(Circle().fill(state.listening ? P.accent : Color.clear))
                    .contentShape(Circle())
            }
            .buttonStyle(.borderless)
            .accessibilityLabel(state.listening ? L("Stop listening") : L("Talk"))
            .help(state.listening ? L("Stop listening") : L("Talk"))
            TextField(L("Ask SkyDive…"), text: $state.draft)
                .textFieldStyle(.plain)
                .font(T.body)
                .focused($askFocused)
                .onSubmit { state.ask(state.draft) }
                .help("Instant, no model needed: " + SkyDive.instantExamples.joined(separator: ", "))
            if state.draft.isEmpty {
                Keycap(text: state.companion.talk.display)
                    .help(L("Hold to talk from any app"))
                    .accessibilityLabel("Talk shortcut: hold \(state.companion.talk.words), from any app")
            }
        }
        .padding(.leading, Theme.Space.s - 2)
        .padding(.trailing, Theme.Space.s)
        .frame(height: Theme.Metric.field)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.fill))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.field)
            .strokeBorder(askFocused ? P.accent.opacity(0.7) : P.separator, lineWidth: askFocused ? 1.5 : 0.5))
    }

    // MARK: - Notices

    /// The background-control warning (S-07). It is a safety notice, so it is
    /// pinned: no other notice, and no "+N" cycling, can hide it.
    var pinnedNotice: Notice? {
        guard let note = state.takeoverNote, state.session != nil else { return nil }
        return Notice("takeover", priority: 0, NoticeRow(.warning, note, actions: [
            .button(L("Open Settings…")) { PermissionsModel.open("Privacy_ListenEvent") },
        ]))
    }

    /// Everything else, for the single slot, highest priority first:
    /// brain → model → problem → shortcut → update.
    var slotNotices: [Notice] {
        var list: [Notice] = []
        if let brain = brainNotice { list.append(brain) }
        if let offer = state.modelOffer {
            var actions: [NoticeAction] = [.button(offer.title) { if !state.acceptModelOffer() { state.openSettings(tab: .agent) } }]
            if offer.provider != nil { actions.append(.button(L("Other…")) { state.openSettings(tab: .agent) }) }
            list.append(Notice("model", priority: 2, NoticeRow(.warning, offer.note, actions: actions)))
        }
        if let problem = state.lastProblem {
            list.append(Notice("problem", priority: 4, NoticeRow(.critical, problem, actions: [
                .icon("doc.on.doc", help: L("Copy")) {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(problem, forType: .string)
                },
                .dismiss { state.lastProblem = nil },
            ])))
        }
        if let moved = state.talkMovedNote {
            list.append(Notice("shortcut", priority: 5, NoticeRow(.info, moved, actions: [
                .button(L("OK")) { state.talkMovedNote = nil },
            ])))
        } else if let clash = state.shortcutNote {
            list.append(Notice("shortcut", priority: 5, NoticeRow(.warning, clash, actions: [
                .button(L("Change…")) { state.openSettings(tab: .general) },
            ])))
        }
        if let update = state.updateNote {
            list.append(Notice("update", priority: 6, NoticeRow(.info, update, actions: [
                .button(L("Download…")) { state.openUpdate() },
                .button(L("Later")) { state.updateNote = nil },
            ])))
        }
        return list
    }

    /// The brain is not there: connecting (a spinner) or unreachable (Retry).
    /// Nothing while connected: "Ready" is noise.
    var brainNotice: Notice? {
        switch state.status {
        case .connected, .off:
            return nil
        case .connecting:
            return Notice("brain", priority: 1, NoticeRow(.progress, state.brainNote ?? L("Connecting…")))
        case .unreachable(let why):
            return Notice("brain", priority: 1, NoticeRow(.critical, state.brainNote ?? why, actions: [
                .button(L("Retry")) { state.connect() },
            ]))
        }
    }

    var hasNotice: Bool { pinnedNotice != nil || !slotNotices.isEmpty }

    var notices: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let pinned = pinnedNotice { pinned.row }
            NoticeSlot(notices: slotNotices)
        }
    }

    // MARK: - Activity

    var hasActivity: Bool {
        state.current != nil || state.answer != nil || !state.waiting.isEmpty || !state.watches.isEmpty
    }

    var activity: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            if let t = state.current { now(t) }
            if let a = state.answer { answerCard(a) }
            if !state.waiting.isEmpty { upNext }
            if !state.watches.isEmpty { watching }
        }
    }

    /// The running task: title, elapsed time, Stop, and its last steps.
    func now(_ t: TaskRecord) -> some View {
        TimelineView(.periodic(from: .now, by: 0.25)) { ctx in
            VStack(alignment: .leading, spacing: Theme.Space.s) {
                HStack(spacing: Theme.Space.s) {
                    Text(t.title).font(T.headline).lineLimit(1).truncationMode(.tail)
                    Spacer(minLength: Theme.Space.s)
                    Text(elapsed(t.duration)).font(T.body.monospacedDigit()).foregroundStyle(P.secondaryText)
                        .accessibilityLabel("Running for \(Int(t.duration)) seconds")
                    Button(role: .destructive) { state.stop() } label: {
                        Label(L("Stop"), systemImage: "stop.fill")
                    }
                    .buttonStyle(.destructiveAction).controlSize(.small)
                    .help("Stop (Esc Esc)")
                    .accessibilityLabel(L("Stop task"))
                }
                ZStack(alignment: .topLeading) {
                    Rectangle().fill(P.separator).frame(width: 1).padding(.leading, 7.5).padding(.vertical, Theme.Space.s)
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(t.steps.suffix(5)) { s in
                            stepRow(s, time: ctx.date.timeIntervalSinceReferenceDate)
                                .transition(.move(edge: .top).combined(with: .opacity))
                        }
                    }
                }
                .animation(Theme.Motion.soft, value: t.steps)
            }
        }
    }

    func stepRow(_ s: Step, time: Double) -> some View {
        let current = s.status == .active || s.status == .waiting
        return HStack(spacing: Theme.Space.s) {
            StepGlyph(status: s.status, time: time).background(Circle().fill(P.windowBackground))
            Text(s.text).font(current ? T.headline : T.body)
                .foregroundStyle(s.status == .todo ? P.tertiaryText : P.text).lineLimit(1)
            Spacer(minLength: 0)
            if s.status == .waiting {
                Text("\(state.countdown) s").font(T.body.monospacedDigit()).foregroundStyle(P.hold)
                    .help("Asks before going on")
            }
        }
        .frame(height: Theme.Space.xl)
        .accessibilityElement(children: .combine)
        .accessibilityValue(s.status == .waiting ? "waiting, \(state.countdown) seconds to decide" : s.status.rawValue)
    }

    /// The latest answer in words: copy it, or type it into the field you were in.
    func answerCard(_ text: String) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            HStack(alignment: .top, spacing: Theme.Space.xs) {
                Text(text).font(T.body).lineLimit(6).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                IconButton("xmark", help: L("Dismiss")) { state.answer = nil }
                    .padding(.top, -Theme.Space.xs).padding(.trailing, -Theme.Space.xs)
            }
            HStack(spacing: Theme.Space.s) {
                Button(L("Copy")) { state.copyAnswer() }.buttonStyle(.secondaryAction).controlSize(.small)
                Button(L("Insert")) { state.insertAnswer() }.buttonStyle(.secondaryAction).controlSize(.small)
                    .help(L("Type into the field you were in"))
                Spacer(minLength: 0)
                if let note = state.answerNote {
                    Text(note).font(T.caption).foregroundStyle(P.secondaryText).lineLimit(1)
                }
            }
        }
        .padding(Theme.Space.m)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.fill))
    }

    /// Requests waiting behind the running task (T11.1), in order.
    var upNext: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            SectionHeader(text: L("Up Next"))
            ForEach(state.waiting) { t in
                HStack(spacing: Theme.Space.s) {
                    Text(t.title).font(T.body).lineLimit(1).truncationMode(.middle)
                    Spacer(minLength: 0)
                    IconButton("xmark", help: L("Remove")) { state.dropWaiting(t) }.padding(.trailing, -6)
                }
                .frame(height: Theme.Space.xl)
                .accessibilityElement(children: .contain)
            }
        }
    }

    /// Running watches (T11.4): they tell, never act.
    var watching: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            SectionHeader(text: L("Watching"))
            ForEach(state.watches) { w in
                HStack(spacing: Theme.Space.s) {
                    Image(systemName: "eye").font(.system(size: Theme.Metric.icon)).foregroundStyle(.secondary)
                        .frame(width: 16).accessibilityHidden(true)
                    Text(w.condition).font(T.body).lineLimit(1).truncationMode(.middle)
                    Spacer(minLength: 0)
                    IconButton("xmark", help: L("Stop watching")) { state.session?.cancelWatch(w.watch_id) }
                        .padding(.trailing, -6)
                }
                .frame(height: Theme.Space.xl)
                .accessibilityElement(children: .contain)
            }
        }
    }

    // MARK: - Recent

    /// The last three tasks. A row opens it in History.
    var recent: some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionHeader(text: L("Recent"), trailing: AnyView(
                Button(L("Show All")) { openHistory(nil) }.buttonStyle(LinkButton()).font(T.caption)))
                .padding(.bottom, Theme.Space.xs)
            ForEach(state.recent) { t in
                Button { openHistory(t.id) } label: {
                    HStack(spacing: Theme.Space.s) {
                        StepGlyph(status: t.landed ? .done : .failed)
                        Text(t.title).font(T.body).foregroundStyle(P.text).lineLimit(1).truncationMode(.tail)
                        Spacer(minLength: Theme.Space.s)
                        Text(ago(t.started)).font(T.caption.monospacedDigit()).foregroundStyle(P.secondaryText)
                    }
                    .frame(height: Theme.Metric.row)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Show in History")
                .accessibilityElement(children: .combine)
                .accessibilityHint("Shows this task in History")
            }
        }
    }

    // MARK: - Bottom bar

    /// Where frames go, in a few words ("Screen → OpenAI", "Stays on this
    /// Mac"); the full sentence is the tooltip. Shown while connected.
    var dataCaption: String {
        Disclosure.menuBarTitle(capture: state.captureMode, targetApp: state.sharedApp,
                                recipients: state.recipients(includeLive: state.live), active: true)
    }

    var bottomBar: some View {
        HStack(spacing: Theme.Space.s) {
            ModeMenu(mode: $state.mode, driveAllowed: state.driveConsent, shown: state.effectiveMode) { askDrive = true }
                .driveConsentDialog(isPresented: $askDrive) {
                    state.driveConsent = true
                    state.mode = .drive
                }
            Spacer(minLength: Theme.Space.s)
            if state.live || state.handsFree {
                listeningPill
            } else if state.status == .connected {
                Text(dataCaption).font(T.caption).foregroundStyle(P.secondaryText)
                    .lineLimit(1).truncationMode(.middle)
                    .help(state.sendingText)
                    .accessibilityLabel(state.sendingText)
            }
            moreMenu
        }
        .padding(.leading, Theme.Space.m)
        .padding(.trailing, Theme.Space.s)
        .frame(height: Theme.Metric.bar + Theme.Space.xs)
    }

    /// While Live or hands-free listens: what it is doing, and a stop.
    var listeningPill: some View {
        let word = state.live ? L("Live") : L("Hands-free")
        let detail = state.live ? (state.liveDetail ?? L("Listening")) : (state.handsFreeNote ?? L("Listening"))
        return HStack(spacing: Theme.Space.xs) {
            StatusDot(color: P.accent, size: 6)
            Text("\(word) · \(detail)").font(T.caption).foregroundStyle(P.text).lineLimit(1).truncationMode(.tail)
            let stop = state.live ? L("Turn off Live") : L("Turn off Hands-Free")
            Button { if state.live { state.setLive(false) } else { state.setHandsFree(false) } } label: {
                Image(systemName: "stop.fill").font(.system(size: 8, weight: .bold)).foregroundStyle(P.secondaryText)
                    .frame(width: 20, height: 20).contentShape(Rectangle())
            }
            .buttonStyle(.borderless)
            .help(stop)
            .accessibilityLabel(stop)
        }
        .padding(.leading, Theme.Space.s)
        .padding(.trailing, Theme.Space.xs - 2)
        .background(Capsule().fill(P.fill))
        .help(state.sendingText)
        .accessibilityElement(children: .contain)
    }

    var moreMenu: some View {
        Menu {
            Toggle(isOn: Binding(get: { state.live }, set: { state.setLive($0) })) {
                Text(L("Live"))
                Text(L("Talk while it watches and acts"))
            }
            Toggle(isOn: Binding(get: { state.handsFree }, set: { state.setHandsFree($0) })) {
                Text(L("Hands-Free"))
                if !state.handsFree, let why = state.handsFreeNote {
                    Text(why)
                } else {
                    Text(L("Talk without a key"))
                }
            }
            Divider()
            Button(L("History…")) { openHistory(nil) }
            Button(L("Settings…"), action: openSettings).keyboardShortcut(",")
            Divider()
            Button(L("Quit SkyDive")) { NSApp.terminate(nil) }.keyboardShortcut("q")
        } label: {
            Image(systemName: "ellipsis.circle").font(.system(size: 14)).foregroundStyle(P.secondaryText)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .frame(width: Theme.Metric.iconHit + Theme.Space.xs, height: Theme.Metric.iconHit)
        .help(L("More"))
        .accessibilityLabel(L("More"))
    }

    // MARK: - Formatting

    func elapsed(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }

    func ago(_ d: Date) -> String {
        let s = Date().timeIntervalSince(d)
        if s < 3600 { return "\(max(1, Int(s / 60))) m" }
        if s < 86400 { return "\(Int(s / 3600)) h" }
        let f = DateFormatter()
        f.dateFormat = "EEE"
        return f.string(from: d)
    }
}
