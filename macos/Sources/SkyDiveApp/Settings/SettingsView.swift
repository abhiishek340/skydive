import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

// Settings > General and Settings > Privacy. Rules for every tab: native
// controls, no explanatory paragraphs (one footer line at most; longer text
// goes in `.help`), errors in red right under the control that caused them.

// MARK: - General

struct GeneralSettings: View {
    @ObservedObject var state: AppState
    @ViewState var moreShortcuts: Bool
    @ViewState private var launchAtLogin = false
    @ViewState private var launchNote: String?

    init(state: AppState, moreShortcuts: Bool = false) {
        _state = ObservedObject(wrappedValue: state)
        _moreShortcuts = ViewState(initialValue: moreShortcuts)
    }

    var body: some View {
        Form {
            Section {
                Toggle("Open at login", isOn: Binding(get: { launchAtLogin }, set: { on in
                    state.loginItem.set(on)
                    launchAtLogin = state.loginItem.isOn
                    launchNote = state.loginItem.note
                }))
                if let launchNote { Text(launchNote).font(T.secondary).foregroundStyle(P.secondaryText) }
                Toggle("Check for updates automatically", isOn: $state.updateDaily)
                    .help("Asks GitHub once a day for a newer signed release and only tells you. Nothing downloads without your OK.")
                Picker("Companion", selection: Binding(get: { state.companionPresence }, set: { state.companionPresence = $0 })) {
                    ForEach(CompanionPresence.allCases) { Text($0.title).tag($0) }
                }
            }
            Section {
                LabeledContent("Talk (hold)") {
                    HStack(spacing: Theme.Space.s) {
                        if state.companion.talk != state.defaultTalk {
                            Button("Use Default") { state.useDefaultTalk() }.buttonStyle(LinkButton())
                        }
                        ShortcutRecorder(current: state.companion.talk,
                                         others: [state.companion.stop, state.companion.open, state.companion.dictate],
                                         clearable: false,
                                         warningCaption: state.shortcutNote == nil) { s in
                            if let s { state.companion.talk = s }
                        }
                    }
                }
                if let note = state.shortcutNote { errorLine(note) }
                LabeledContent("Open SkyDive") {
                    ShortcutRecorder(current: state.companion.open,
                                     others: [state.companion.talk, state.companion.stop, state.companion.dictate],
                                     clearable: true) { s in
                        state.companion.open = s
                    }
                }
                if let note = state.openShortcutNote { errorLine(note) }
            } header: {
                Text("Keyboard")
            } footer: {
                footerLine("Press Esc twice to stop anything.")
            }
            Section(isExpanded: $moreShortcuts) {
                    LabeledContent("Dictate (hold)") {
                        ShortcutRecorder(current: state.companion.dictate,
                                         others: [state.companion.talk, state.companion.stop, state.companion.open],
                                         clearable: true) { s in
                            state.companion.dictate = s
                        }
                    }
                    .help("Types what you say into the field you are in. It never starts a task or types into a password field; a line break asks first.")
                    LabeledContent("Also stop with") {
                        ShortcutRecorder(current: state.companion.stop,
                                         others: [state.companion.talk, state.companion.open, state.companion.dictate],
                                         clearable: true) { s in
                            state.companion.stop = s
                        }
                    }
                    .help("Esc twice always stops everything too.")
            } header: {
                Text("More Shortcuts")
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            HStack {
                Spacer()
                Button("Set Up Again…") { state.runOnboarding() }
                    .help("Opens the first-run setup again. Your settings and consent stay.")
            }
            .padding(.horizontal, SettingsView.inset)  // lines up with the grouped boxes
            .padding(.bottom, Theme.Space.xl)
        }
        .onAppear {
            launchAtLogin = state.loginItem.isOn
            launchNote = state.loginItem.note
        }
    }
}

/// A Settings section's single footer line.
func footerLine(_ text: String) -> some View {
    Text(text).font(T.secondary).foregroundStyle(P.secondaryText).fixedSize(horizontal: false, vertical: true)
}

/// A state that is fine ("Allowed", "Key saved"): the same check and green
/// on every screen.
func okLabel(_ text: String) -> some View {
    Label(text, systemImage: "checkmark.circle.fill")
        .labelStyle(.titleAndIcon)
        .font(T.secondary).foregroundStyle(P.successText)
}

extension View {
    /// A control inside a form row (a button, an icon button): small, and
    /// taking no more height than the row's text, so every row is as tall.
    func inRow() -> some View { controlSize(.small).frame(height: SettingsView.rowControl) }
}

/// An inline error, right under the control that caused it.
func errorLine(_ text: String) -> some View {
    Text(text).font(T.secondary).foregroundStyle(P.dangerText).fixedSize(horizontal: false, vertical: true)
}

// MARK: - Privacy

struct PrivacySettings: View {
    @ObservedObject var state: AppState

    /// A change made during a task: it waits for the task, or (sharing less,
    /// asking more) it stopped the task.
    var waitingNotice: NoticeRow? {
        if state.stoppedForSettings {
            return NoticeRow(.warning, AppState.stoppedForChange, actions: [.dismiss { state.stoppedForSettings = false }])
        }
        guard state.settingsWaitForTask else { return nil }
        return NoticeRow(.info, "Applies after this task.", actions: [.button("Stop Task") { state.stop() }])
    }
    @StateObject private var mic = MicrophonePermission()
    @StateObject private var permissions = PermissionsModel()
    @StateObject private var appNotes = AppNotesModel()
    @ViewState private var askDrive = false
    @ViewState private var showMemory = false
    @ViewState private var showNotes = false
    @ViewState private var apps: [String] = []
    @Environment(\.uiSnapshot) private var snapshot

    var body: some View {
        Form {
            if let waitingNotice { Section { waitingNotice.inForm() } }
            Section {
                Picker("Share", selection: Binding(get: { state.shareScope }, set: { state.shareScope = $0 })) {
                    ForEach(ShareScope.allCases) { Text($0.title).tag($0) }
                }
                if state.shareScope == .oneApp {
                    Picker("App", selection: $state.privateApp) {
                        Text("Choose…").tag("")
                        ForEach(apps, id: \.self) { Text($0).tag($0) }
                    }
                }
            } header: {
                Text("Sharing")
            } footer: {
                footerLine(sharingLine + ".")
            }
            Section {
                Toggle("Ask before sending, deleting or paying", isOn: $state.confirmRisky)
                    .help("And before entering a password. Everything else runs without asking.")
                Picker("Time to decide", selection: $state.countdown) {
                    ForEach(AppState.countdownChoices(current: state.countdown), id: \.self) { Text("\($0) s").tag($0) }
                }
                .disabled(!state.confirmRisky)
                .help("How long a confirmation waits. Not allowed in time: SkyDive doesn't do it.")
                Toggle("Drive mode", isOn: Binding(get: { state.driveConsent }, set: { on in
                    if on { askDrive = true } else { state.driveConsent = false }
                }))
                .help("Lets SkyDive use your real mouse and keyboard.")
                .driveConsentDialog(isPresented: $askDrive) { state.driveConsent = true }
                Picker("Pointer", selection: $state.pointerTolerance) {
                    ForEach(PointerTolerance.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                .help(state.pointerTolerance.note + " Used in Drive and Dry Run.")
            } header: {
                Text("Safety")
            } footer: {
                footerLine("Press Esc twice to stop anything.")
            }
            NeverTouchSection(state: state)
            Section {
                LabeledContent("Remember recent tasks") {
                    HStack(spacing: Theme.Space.m) {
                        Button("Show…") { showMemory = true }.inRow()
                        Toggle("Remember recent tasks", isOn: $state.companion.memoryEnabled).labelsHidden()
                    }
                }
                LabeledContent("Notes for apps") {
                    Button("Edit…") { showNotes = true }.inRow()
                }
            } header: {
                Text("Memory")
            } footer: {
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    if let memoryLine { footerLine(memoryLine) }
                    if appNotes.answer.enabled, !appNotes.answer.apps.isEmpty {
                        footerLine(notesLine(state)).help(notesHelp)
                    }
                }
            }
            Section {
                Toggle("Keep before and after pictures with receipts", isOn: $state.receiptPictures)
                    .help("History shows them on the task's receipt. Export leaves them out unless you choose Save Receipt with Pictures.")
            } header: {
                Text("Receipts")
            } footer: {
                footerLine(Self.receiptPicturesNote)
            }
            Section("Permissions") {
                // Onboarding's order: act, see, hear.
                permissionRow("Accessibility", permissions.accessibility) { PermissionsModel.open("Privacy_Accessibility") }
                permissionRow("Screen Recording", permissions.screen) { PermissionsModel.open("Privacy_ScreenCapture") }
                permissionRow("Microphone", mic.status == .authorized, button: mic.status == .notDetermined ? "Allow…" : "Open Settings…") {
                    Task { await mic.resolve { PermissionsModel.open("Privacy_Microphone") } }
                }
                .disabled(mic.requesting)
            }
        }
        .sheet(isPresented: $showMemory) { MemorySheet(state: state) }
        .sheet(isPresented: $showNotes) { AppNotesSheet(state: state, notes: appNotes) }
        .onAppear {
            mic.refresh()
            permissions.refresh()
            apps = snapshot ? [state.privateApp].filter { !$0.isEmpty } : SettingsView.appChoices(state.privateApp)
            guard !snapshot else { return }  // no brain process in a snapshot
            appNotes.refresh()
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            mic.refresh()
            permissions.refresh()
        }
    }

    /// Under the receipt pictures switch (P-25): the brain's rules in one
    /// sentence (engine/skydive/storage/pictures.py; 30 days is
    /// receipt_pictures_keep_days' default).
    static let receiptPicturesNote =
        "Pictures stay on this Mac, only for one-app sessions, never with a password field on screen, and are deleted after 30 days."

    /// The live disclosure in its idle form: what goes where while SkyDive
    /// works. "Sending…" is for the indicators that show it happening.
    var sharingLine: String {
        Disclosure.indicator(capture: state.captureMode, targetApp: state.sharedApp,
                             recipients: state.recipients(includeLive: state.live), active: false,
                             voiceLocal: state.voiceStaysLocal)
    }

    /// Memory is kept here and goes into the planner's prompt, so it reaches
    /// the planner's company (and any fallback's), the same as app notes.
    /// Nothing while memory is off.
    var memoryLine: String? {
        guard state.companion.memoryEnabled else { return nil }
        let r = state.notesRecipients
        return r.isEmpty ? "Saved on this Mac." : "Saved on this Mac and sent with each request to \(Disclosure.list(r))."
    }

    func permissionRow(_ name: String, _ ok: Bool, button: String = "Open Settings…", action: @escaping () -> Void) -> some View {
        LabeledContent(name) {
            if ok {
                okLabel("Allowed")
                    .axText("\(name): allowed")
            } else {
                // Three buttons with one title: each names its permission, as in onboarding.
                let ask = button == "Allow…"
                Button(button, action: action).inRow()
                    .axControl(ask ? "Allow \(name)" : "Open System Settings for \(name)",
                               hint: ask ? "macOS asks you once" : "Opens Privacy & Security > \(name). Turn on SkyDive there.")
            }
        }
    }
}

/// When an app's notes are sent, in full (the footer line says "in use").
let notesHelp = "An app's notes are sent with requests while it is the app SkyDive works in or the app in front."

/// Who gets per-app notes, for the App Notes footer: the planner and any
/// fallback planner, or nobody when the model runs on this Mac.
func notesLine(_ state: AppState) -> String {
    let r = state.notesRecipients
    return Disclosure.appNotesLine(recipient: r.isEmpty ? nil : Disclosure.list(r))
}

// MARK: - Memory sheet

/// What memory holds, and Clear Memory (asks first).
struct MemorySheet: View {
    @ObservedObject var state: AppState
    @Environment(\.dismiss) private var dismiss
    @ViewState private var contents = MemoryStore.Contents()
    @ViewState private var confirmClear = false

    /// Under "No Memories": what will appear here, as History's empty state says.
    static let emptyHint = "Your recent tasks and preferences show up here."

    var body: some View {
        VStack(spacing: 0) {
            if contents.isEmpty {
                ContentUnavailableView {
                    Label("No Memories", systemImage: "brain")
                } description: {
                    Text(Self.emptyHint)
                }
                .frame(height: 240)
            } else {
                memories
            }
            sheetButtons {
                if !contents.isEmpty {
                    Button("Clear Memory…", role: .destructive) { confirmClear = true }
                }
            } done: {
                dismiss()
            }
        }
        .sheetFrame(width: 440)
        .onAppear { contents = state.memory.load() }
        .confirmationDialog("Clear memory?", isPresented: $confirmClear, titleVisibility: .visible) {
            Button("Clear Memory", role: .destructive) {
                state.clearMemory()
                contents = state.memory.load()
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Your recent tasks and preferences are deleted from this Mac.")
        }
    }

    /// The preferences and recent tasks memory holds.
    var memories: some View {
        Form {
            if !contents.preferences.isEmpty {
                Section("Preferences") {
                    ForEach(contents.preferences) { e in
                        Text(e.text).lineLimit(2).textSelection(.enabled)
                    }
                }
            }
            if !contents.tasks.isEmpty {
                Section("Recent Tasks") {
                    ForEach(contents.tasks) { e in
                        Text(e.text).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                    }
                }
            }
        }
        .formStyle(.grouped)
    }
}

extension View {
    /// A Settings sheet: `width` wide, as tall as its form (scrolling past
    /// 480 pt), on the window background.
    func sheetFrame(width: CGFloat) -> some View {
        frame(width: width).modifier(FitHeight(cap: 480)).background(P.windowBackground)
    }
}

/// A sheet's bottom bar: an optional action on the left, Done on the right.
func sheetButtons<Leading: View>(@ViewBuilder _ leading: () -> Leading, done: @escaping () -> Void) -> some View {
    HStack {
        leading()
        Spacer()
        Button("Done", action: done).keyboardShortcut(.defaultAction).buttonStyle(.primaryAction)
    }
    .escapeCloses(done)
    .padding(.horizontal, SettingsView.inset)  // lines up with the grouped boxes
    .padding(.top, Theme.Space.s)
    .padding(.bottom, SettingsView.inset)
}

// MARK: - App notes sheet

/// Per-app notes: the brain keeps them and sends an app's notes only while
/// that app is the one SkyDive works in or the one in front.
struct AppNotesSheet: View {
    @ObservedObject var state: AppState
    @ObservedObject var notes: AppNotesModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.uiSnapshot) private var snapshot
    @ViewState private var app = ""
    @ViewState private var text = ""
    /// The app whose notes Remove is about to delete (asks first).
    @ViewState private var removeApp: String?

    var body: some View {
        VStack(spacing: 0) {
            Form {
                if !notes.answer.appNames.isEmpty {
                    Section {
                        ForEach(notes.answer.appNames, id: \.self) { name in
                            LabeledContent {
                                IconButton("minus.circle", help: "Remove notes for \(name)") { removeApp = name }
                                    .disabled(notes.working)
                            } label: {
                                Text(name)
                                // Keyed by position, never by the text: two equal notes
                                // would make SwiftUI log a fault that quotes them.
                                ForEach(Array((notes.answer.apps[name] ?? []).enumerated()), id: \.offset) { _, line in
                                    Text(line).lineLimit(2).textSelection(.enabled)
                                }
                            }
                        }
                    }
                }
                Section {
                    Picker("App", selection: $app) {
                        Text("Choose…").tag("")
                        ForEach(notes.choices, id: \.self) { Text($0).tag($0) }
                    }
                    LabeledContent("Note") {
                        HStack(spacing: Theme.Space.s) {
                            // A bordered field, as in API Keys: unbordered, the prompt read as a label.
                            TextField("Note", text: $text, prompt: Text("Up to 200 characters"))
                                .labelsHidden()
                                .textFieldStyle(.roundedBorder)
                                .multilineTextAlignment(.leading)
                                .inRow()
                                .onSubmit(add)
                            Button("Add", action: add).inRow().disabled(!canAdd)
                        }
                    }
                    if let why = notes.error { errorLine(why) }
                } header: {
                    Text("Add a Note")
                } footer: {
                    footerLine(notes.answer.enabled ? notesLine(state) : "Notes are off in the brain config.").help(notesHelp)
                }
            }
            .formStyle(.grouped)
            sheetButtons {
                EmptyView()
            } done: {
                dismiss()
            }
        }
        .sheetFrame(width: 460)
        .onAppear {
            guard !snapshot else { return }
            notes.refreshChoices()
            notes.refresh()
        }
        .confirmationDialog("Remove all notes for \(removeApp ?? "this app")?",
                            isPresented: Binding(get: { removeApp != nil }, set: { if !$0 { removeApp = nil } }),
                            titleVisibility: .visible) {
            Button("Remove Notes", role: .destructive) {
                if let name = removeApp { notes.remove(app: name) }
                removeApp = nil
            }
            Button("Cancel", role: .cancel) { removeApp = nil }
        } message: {
            Text("This can't be undone.")
        }
    }

    private var canAdd: Bool {
        !notes.working && !app.isEmpty && !text.trimmingCharacters(in: .whitespaces).isEmpty
    }

    private func add() {
        guard canAdd else { return }
        notes.add(app: app, note: text) { ok in if ok { text = "" } }
    }
}
