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
    /// The task whose dry-run offer was dismissed.
    @ViewState var dismissedOffer: String?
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
        // The popover keeps its view between showings, so onAppear runs once:
        // every showing puts the cursor back in the ask field.
        .onReceive(NotificationCenter.default.publisher(for: Self.shown)) { _ in
            DispatchQueue.main.async { askFocused = true }
        }
        // A new answer is read out when SkyDive is in front (the popover is open).
        .onChange(of: state.answer) { _, answer in
            guard !snapshot, NSApp.isActive, let answer, !answer.isEmpty else { return }
            AccessibilityNotification.Announcement(answer).post()
        }
    }

    /// Posted each time the popover or the floating command box is shown.
    static let shown = Notification.Name("ai.skydive.commandBoxShown")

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
            .axControl(state.listening ? L("Stop listening") : L("Talk"),
                       hint: "Or hold \(state.companion.talk.words) from any app")
            .help(state.listening ? L("Stop listening") : L("Talk"))
            TextField(DryRunOffer.placeholder(effective: state.effectiveMode), text: $state.draft)
                .textFieldStyle(.plain)
                .font(T.body)
                .focused($askFocused)
                .onSubmit { state.ask(state.draft) }
                .help("Instant, no model needed: " + SkyDive.instantExamples.joined(separator: ", "))
                .axControl(L("Ask SkyDive"), hint: state.effectiveMode == .dryRun
                    ? "Dry Run: plans only, nothing is done. Type a request and press Return"
                    : "Type a request and press Return")
            if state.draft.isEmpty {
                Keycap(text: state.companion.talk.display)
                    .help(L("Hold to talk from any app"))
                    .axText("Talk shortcut: hold \(state.companion.talk.words), from any app")
            }
        }
        .padding(.leading, Theme.Space.s)
        .padding(.trailing, Theme.Space.s)
        .frame(height: Theme.Metric.field)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.fill))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.field)
            .strokeBorder(askFocused ? P.accent.opacity(0.7) : P.separator, lineWidth: askFocused ? 1.5 : 0.5))
    }

    // MARK: - Notices

    /// Notices no other notice, and no "+N" cycling, can hide, and that
    /// have no dismiss: the background-control warning (S-07), and a missing
    /// permission that leaves the agent blind (a rebuilt, self-signed app
    /// loses Accessibility without a word). Each goes once its cause does.
    var pinnedNotices: [Notice] {
        var list: [Notice] = []
        if let note = state.takeoverNote, state.session != nil {
            list.append(Notice("takeover", priority: 0, NoticeRow(.warning, note, actions: [
                .button(L("Open Settings…")) { PermissionsModel.open("Privacy_ListenEvent") },
            ])))
        }
        if state.accessibilityOff {
            list.append(Notice("accessibility", priority: 0, NoticeRow(.critical, L("SkyDive can't read other apps. Turn on Accessibility for SkyDive"), actions: [
                .button(L("Open Settings…")) { PermissionsModel.open("Privacy_Accessibility") },
            ])))
        }
        if state.screenRecordingOff {
            list.append(Notice("screenRecording", priority: 0, NoticeRow(.critical, L("SkyDive can't see your screen. Turn on Screen Recording for SkyDive"), actions: [
                .button(L("Open Settings…")) { PermissionsModel.open("Privacy_ScreenCapture") },
            ])))
        }
        return list
    }

    /// What Copy on a problem puts on the pasteboard: the message with typed
    /// text masked, like Copy Log (clipboard managers keep what is copied).
    /// A failed instant `type 'hunter2'` names the request in its message.
    static func clipboardText(problem: String) -> String { TypedText.masked(problem) }

    /// Everything else, for the single slot, highest priority first:
    /// brain → model → dry run → problem, task stopped for a change → shortcut → update.
    var slotNotices: [Notice] {
        var list: [Notice] = []
        if let brain = brainNotice { list.append(brain) }
        if let offer = dryRunNotice { list.append(offer) }
        if let offer = state.modelOffer {
            var actions: [NoticeAction] = [.button(offer.title) { if !state.acceptModelOffer() { state.openSettings(tab: .agent) } }]
            if offer.provider != nil { actions.append(.button(L("Other…")) { state.openSettings(tab: .agent) }) }
            list.append(Notice("model", priority: 2, NoticeRow(.warning, offer.note, actions: actions)))
        }
        if let problem = state.lastProblem {
            list.append(Notice("problem", priority: 4, NoticeRow(.critical, problem, actions: [
                .icon("doc.on.doc", help: L("Copy")) {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(Self.clipboardText(problem: problem), forType: .string)
                },
                .dismiss { state.lastProblem = nil },
            ])))
        }
        if state.stoppedForSettings {  // never a silent stop
            list.append(Notice("settings", priority: 4, NoticeRow(.warning, L(AppState.stoppedForChange), actions: [
                .dismiss { state.stoppedForSettings = false },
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

    /// After a dry run that planned actions: one button that makes it act.
    var dryRunNotice: Notice? {
        guard let offer = state.dryRunOffer, offer.task != dismissedOffer else { return nil }
        return Notice("dryRun", priority: 3, NoticeRow(icon: InputMode.dryRun.symbol, tint: P.accent, text: offer.text, actions: [
            .button(offer.button) { state.take(offer) },
            .dismiss { dismissedOffer = offer.task },
        ], kind: "Note"))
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

    var hasNotice: Bool { !pinnedNotices.isEmpty || !slotNotices.isEmpty }

    var notices: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(pinnedNotices) { $0.row }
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
                HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s) {
                    // Two lines: a long request still says what is running.
                    Text(t.title).font(T.headline).lineLimit(2).truncationMode(.tail)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: Theme.Space.s)
                    Text(elapsed(t.duration)).font(T.body.monospacedDigit()).foregroundStyle(P.secondaryText)
                        .axText("Running for \(Self.spokenDuration(t.duration))")
                    Button(role: .destructive) { state.stop() } label: {
                        Label(L("Stop"), systemImage: "stop.fill")
                    }
                    .buttonStyle(.destructiveAction).controlSize(.small)
                    .help("Stop (Esc Esc)")
                    .axControl(L("Stop task"), hint: "Esc twice also stops it, from any app")
                }
                .accessibilityElement(children: .contain)
                ConfirmControls(model: state.overlay.model, time: ctx.date,
                                step: t.steps.last { $0.status == .waiting || $0.status == .active }?.text)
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
            // While Allow and Cancel show above, they carry the live countdown.
            if s.status == .waiting && state.overlay.model.confirm == nil {
                Text("\(state.countdown) s").font(T.body.monospacedDigit()).foregroundStyle(P.holdText)
                    .help("Asks before going on")
            }
        }
        .frame(height: Theme.Space.xl)
        .accessibilityElement(children: .ignore)
        .axText(s.text, value: s.status.words)
    }

    /// The latest answer in words: copy it, or type it into the field you were in.
    func answerCard(_ text: String) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            HStack(alignment: .top, spacing: Theme.Space.xs) {
                Text(text).font(T.body).lineLimit(6).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                IconButton("xmark", help: L("Dismiss Answer")) { state.answer = nil }
                    .padding(.top, -Theme.Space.xs).padding(.trailing, -Theme.Space.xs)
            }
            HStack(spacing: Theme.Space.s) {
                Button(L("Copy")) { state.copyAnswer() }.buttonStyle(.secondaryAction).controlSize(.small)
                    .axControl(L("Copy Answer"))
                Button(L("Insert")) { state.insertAnswer() }.buttonStyle(.secondaryAction).controlSize(.small)
                    .help(L("Type into the field you were in"))
                    .axControl(L("Insert Answer"), hint: L("Type into the field you were in"))
                Spacer(minLength: 0)
                if let note = state.answerNote {
                    Text(note).font(T.caption).foregroundStyle(P.secondaryText).lineLimit(1)
                }
            }
        }
        .padding(Theme.Space.m)
        // A hairline, not a fill: the bordered Copy and Insert keep their contrast.
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).strokeBorder(P.separator, lineWidth: 0.5))
        .accessibilityElement(children: .contain)
        .accessibilityLabel(L("Answer"))
    }

    /// Requests waiting behind the running task (T11.1), in order. A paused
    /// one (after a failed task, or kept over a restart, P-30) waits for the
    /// user to start it.
    var upNext: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            SectionHeader(text: L("Up Next"))
            ForEach(state.waiting) { t in
                HStack(spacing: Theme.Space.s) {
                    Image(systemName: t.paused ? "pause.circle" : "clock").font(.system(size: Theme.Metric.icon))
                        .foregroundStyle(.secondary).frame(width: 16).accessibilityHidden(true)
                    if t.paused {  // dimmed: it does not run until started
                        Text(t.title).font(T.body).foregroundStyle(P.secondaryText).lineLimit(1).truncationMode(.middle)
                            .help("Paused until you start it")
                            .axText(t.title, value: "paused: waits for you to start it")
                    } else {
                        Text(t.title).font(T.body).lineLimit(1).truncationMode(.middle)
                    }
                    Spacer(minLength: 0)
                    if t.paused {
                        // Outlined, as Routines' Run.
                        IconButton("play", help: "Start “\(t.title)” now") { state.startWaiting(t) }
                    }
                    IconButton("xmark", help: "Remove “\(t.title)” from Up Next") { state.dropWaiting(t) }.padding(.trailing, -Theme.Space.xs)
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
                    IconButton("xmark", help: "Stop watching for “\(w.condition)”") { state.session?.cancelWatch(w.watch_id) }
                        .padding(.trailing, -Theme.Space.xs)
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
                Button(L("Show All")) { openHistory(nil) }.buttonStyle(LinkButton(font: T.caption))
                    .axControl(L("Show All in History")).help("History (⌘Y)")))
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
                .accessibilityElement(children: .ignore)
                .axControl(t.title, hint: "Shows this task in History",
                           value: "\(t.landed ? "done" : "did not finish"), \(Self.spokenAgo(t.started))")
                .accessibilityAddTraits(.isButton)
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
            IconButton("stop.fill", help: stop) { if state.live { state.setLive(false) } else { state.setHandsFree(false) } }
        }
        .padding(.leading, Theme.Space.s)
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
            Button(L("History…")) { openHistory(nil) }.keyboardShortcut("y")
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
        .axControl(L("More"), hint: "Live, Hands-Free, History, Settings and Quit")
    }

    // MARK: - Formatting

    func elapsed(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }

    /// "1 minute 5 seconds", for VoiceOver (the screen shows 1:05).
    static func spokenDuration(_ s: Double) -> String {
        let m = Int(s) / 60, sec = Int(s) % 60
        let secs = "\(sec) second\(sec == 1 ? "" : "s")"
        return m == 0 ? secs : "\(m) minute\(m == 1 ? "" : "s") \(secs)"
    }

    /// "10 minutes ago", for VoiceOver (the screen shows "10 m").
    static func spokenAgo(_ d: Date, now: Date = Date()) -> String {
        let s = now.timeIntervalSince(d)
        if s < 3600 { let m = max(1, Int(s / 60)); return "\(m) minute\(m == 1 ? "" : "s") ago" }
        if s < 86400 { let h = Int(s / 3600); return "\(h) hour\(h == 1 ? "" : "s") ago" }
        return d.formatted(.dateTime.weekday(.wide))
    }

    func ago(_ d: Date) -> String {
        let s = Date().timeIntervalSince(d)
        if s < 3600 { return "\(max(1, Int(s / 60))) m" }
        if s < 86400 { return "\(Int(s / 3600)) h" }
        let f = DateFormatter()
        f.dateFormat = "EEE"
        return f.string(from: d)
    }
}


/// Allow and Cancel for a pending confirmation, under the running task. The
/// pill on screen asks too, but it never takes the keyboard from the app you
/// are in (Return there must never approve anything), so this is where the
/// keyboard and VoiceOver reach it. No Return or Esc shortcut: the ask field
/// owns Return and Esc closes the popover. Not answering in time is a no.
struct ConfirmControls: View {
    @ObservedObject var model: BuddyModel
    let time: Date
    /// The step waiting below, in the timeline. When it already says what is
    /// asked, the strip asks the question instead of repeating it.
    var step: String?

    static func words(summary: String, step: String?) -> String {
        let same = step.map { $0.trimmingCharacters(in: .whitespaces).caseInsensitiveCompare(summary.trimmingCharacters(in: .whitespaces)) == .orderedSame }
        return same == true ? "Allow this step?" : summary
    }

    var body: some View {
        if let c = model.confirm {
            let secs = Int(c.remaining(at: BuddyModel.now).rounded(.up))
            let words = Self.words(summary: c.summary, step: step)
            // One row when it fits; else the question gets the full width and
            // the buttons move under it, as in a notice: what is to be allowed
            // is never cut to its first words.
            ViewThatFits(in: .horizontal) {
                HStack(spacing: Theme.Space.s) {
                    hand
                    Text(words).font(T.body).lineLimit(1).fixedSize().help(c.summary)
                    Spacer(minLength: Theme.Space.xs)
                    answers(c, secs: secs)
                }
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s) {
                        hand
                        Text(words).font(T.body).lineLimit(3).truncationMode(.tail)
                            .fixedSize(horizontal: false, vertical: true).help(c.summary)
                        Spacer(minLength: 0)
                    }
                    HStack(spacing: Theme.Space.s) {
                        Spacer(minLength: 0)
                        answers(c, secs: secs)
                    }
                }
            }
            .padding(.horizontal, Theme.Space.s)
            .padding(.vertical, Theme.Space.xs)
            .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.hold.opacity(0.10)))
            .accessibilityElement(children: .contain)
            .axText("SkyDive asks to \(c.summary.lowercased())", value: "\(secs) seconds to decide")
        }
    }

    var hand: some View {
        Image(systemName: "hand.raised.fill").font(.system(size: Theme.Metric.icon)).foregroundStyle(P.holdText)
            .accessibilityHidden(true)
    }

    /// The countdown, Cancel and Allow.
    func answers(_ c: BuddyModel.Confirm, secs: Int) -> some View {
        HStack(spacing: Theme.Space.s) {
            Text("\(secs) s").font(T.caption.monospacedDigit()).foregroundStyle(P.secondaryText)
                .accessibilityHidden(true)
            Button(L("Cancel")) { model.answerConfirm(false) }
                .buttonStyle(.secondaryAction).controlSize(.small)
                .axControl(L("Cancel"), hint: "SkyDive does not \(c.summary.lowercased())")
            Button(L("Allow")) { model.answerConfirm(true) }
                .buttonStyle(.primaryAction).controlSize(.small)
                .axControl(L("Allow"), hint: "SkyDive goes on and does it")
        }
    }
}
