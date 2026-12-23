import AppKit
import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// First run: four pages (Agent, What gets shared, Allow access, Try it).
/// SkyDiveCore `OnboardingFlow` holds the order and the gates. 560 x 600,
/// hidden title bar, four page dots. The agent page lives in
/// OnboardingAgentStep.swift.
///
/// Gates: nothing is captured or sent before the disclosure is accepted for
/// everyone who would receive data (`AppState.connect()` also refuses on its
/// own), Skip never passes the disclosure or the permissions page, and the
/// only thing that can send (a dry run on your own screen) needs the consent
/// at that moment. A first run that is closed or relaunched resumes on the
/// page it left (`OnboardingFlow.resume`).
///
/// Voice has no page: speech goes to the cloud and spoken replies stay off
/// (Settings > Voice changes both).
struct OnboardingView: View {
    @ObservedObject var state: AppState
    @StateObject var perms = PermissionsModel()
    @StateObject var mic = MicrophonePermission()
    @ViewState var flow: OnboardingFlow
    @ViewState var keyDraft = KeychainDraft()
    @ViewState var keyCheck: KeyCheckPhase = .idle
    /// The selected agent's key field: nil until the user picks a row (see `keyOpen`).
    @ViewState var keyFieldOpen: Bool?
    /// The signed-in accounts last found, kept while a re-check runs (no flicker).
    @ViewState var accountsSeen: [AgentCLI]?
    @ViewState var apps: [String] = []
    @ViewState var guide: GuidePhase
    @ViewState var guideTask: Task<Void, Never>?
    @ViewState var launchAtLogin = false
    @ViewState var launchNote: String?
    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.colorScheme) var scheme
    @Environment(\.onboardingStatic) var isStatic
    /// Screenshots only: Accessibility, Screen Recording, Microphone as shown.
    var previewGrants: [Bool]?
    var finish: () -> Void

    static let size = CGSize(width: 560, height: 600)
    /// The sky band's height (PracticeStage coordinates).
    static let heroHeight: CGFloat = 120
    /// Side margin of every page.
    static let margin = Theme.Space.xxl

    init(state: AppState, flow: OnboardingFlow = OnboardingFlow(), guide: GuidePhase = .idle,
         previewGrants: [Bool]? = nil, keyCheck: KeyCheckPhase = .idle, keyFieldOpen: Bool? = nil,
         mic: MicrophonePermission? = nil, finish: @escaping () -> Void = {}) {
        self.state = state
        if let mic { _mic = StateObject(wrappedValue: mic) }  // tests: a given microphone state
        _flow = State(initialValue: flow)
        _guide = State(initialValue: guide)
        _keyCheck = State(initialValue: keyCheck)
        _keyFieldOpen = State(initialValue: keyFieldOpen)
        self.previewGrants = previewGrants
        self.finish = finish
    }

    var facts: OnboardingFlow.Facts {
        OnboardingFlow.Facts(consentCovered: state.disclosureAccepted, permissionsGranted: grantedCount == 3)
    }

    var body: some View {
        ZStack {
            P.windowBackground
            stepPage
                .id(flow.step)
                .transition(pageTransition)
        }
        .frame(width: Self.size.width, height: Self.size.height)
        .ignoresSafeArea()
        .onAppear {
            perms.poll()
            mic.refresh()
            apps = isStatic ? [state.privateApp].filter { !$0.isEmpty } : SettingsView.appChoices(state.privateApp)
            launchAtLogin = state.loginItem.isOn
            launchNote = state.loginItem.note
            noteAccounts()
            if !isStatic { remember(flow.step) }
        }
        .onDisappear {
            perms.stopPolling()
            guideTask?.cancel()
            state.testVoice?.stop()
        }
        .onChange(of: flow.step) { _, step in if !isStatic { remember(step) } }
        // The dry run's result appears beside its link: VoiceOver says it too.
        .onChange(of: state.demo) { _, demo in
            if demo != .running, let line = demoLine { AccessibilityNotification.Announcement(line).post() }
        }
        .onChange(of: state.agentAccounts) { noteAccounts() }
        // Back from System Settings or Terminal: pick up a switch turned on
        // there, or an agent signed in meanwhile.
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            mic.refresh()
            perms.refresh()
            if flow.step == .agent && !isStatic && !checkingAccounts { state.checkAgentAccounts() }
        }
    }

    /// A first run resumes here after a relaunch (Set Up Again starts over).
    func remember(_ step: OnboardingStep) {
        if !state.onboarded { state.onboardingResumeStep = step.key }
    }

    var pageTransition: AnyTransition {
        reduceMotion ? .opacity
            : .asymmetric(insertion: .move(edge: .trailing).combined(with: .opacity),
                          removal: .move(edge: .leading).combined(with: .opacity))
    }

    var pageAnimation: Animation {
        reduceMotion ? .easeOut(duration: 0.15) : .spring(response: 0.5, dampingFraction: 0.88)
    }

    // MARK: - Moves

    func move(_ change: (inout OnboardingFlow) -> Bool) {
        var f = flow
        guard change(&f) else { return }
        if f.finished { complete(); return }
        withAnimation(pageAnimation) { flow = f }
    }

    func primary() {
        if flow.step == .share { state.acceptDisclosure() }
        move { $0.next(facts) }
    }

    func complete() {
        guideTask?.cancel()
        state.testVoice?.stop()
        state.onboarded = true
        state.onboardingResumeStep = nil
        finish()
    }

    var primaryTitle: String {
        switch flow.step {
        case .share: return "I Agree"
        case .practice: return "Start Using SkyDive"
        default: return "Continue"
        }
    }

    var primaryEnabled: Bool {
        switch flow.step {
        case .share: return !(state.captureMode == .app && state.sharedApp == nil)
        case .practice: return flow.canFinish(facts)
        default: return true
        }
    }

    /// One filled button per page. While a permission is missing, its own
    /// button is the filled one and Continue steps back to bordered.
    var primaryIsQuiet: Bool { flow.step == .permissions && grantedCount < 3 }

    var primaryHint: String {
        switch flow.step {
        case .share: return "Agrees to what is sent and to whom, then goes on. Nothing is sent before this."
        case .practice: return "Finishes setup. You can change all of this in Settings."
        default:
            var f = flow
            return f.next(facts) ? "Goes to \(f.step.name)" : "Goes to the next step"
        }
    }

    // MARK: - Layout

    var hasHero: Bool { flow.step != .agent }

    var stepPage: some View {
        VStack(spacing: 0) {
            // The title bar's strip: the dots sit level with the window buttons.
            PageDots(current: flow.step.rawValue, count: OnboardingFlow.pageCount,
                     label: "\(flow.position): \(flow.step.name)")
                .frame(maxWidth: .infinity).frame(height: 28)
            if hasHero {
                hero.frame(height: Self.heroHeight).frame(maxWidth: .infinity).clipped().accessibilityHidden(true)
            }
            scrolling {
                VStack(alignment: .leading, spacing: Theme.Space.l) {
                    header
                    stepBody
                }
                .padding(.horizontal, Self.margin)
                .padding(.top, hasHero ? Theme.Space.l : Theme.Space.s)
                .padding(.bottom, Theme.Space.l)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            Divider()
            footer.padding(.horizontal, Self.margin).padding(.vertical, Theme.Space.l)
        }
    }

    /// A ScrollView in the app (large text never clips); plain in previews,
    /// where ImageRenderer cannot draw a scroll view's content.
    @ViewBuilder func scrolling<C: View>(@ViewBuilder _ content: () -> C) -> some View {
        if isStatic {
            content().frame(minHeight: 0, maxHeight: .infinity, alignment: .top).clipped()
        } else {
            ScrollView { content() }.scrollBounceBehavior(.basedOnSize).frame(maxHeight: .infinity)
        }
    }

    var header: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Text(copy.title)
                .font(.largeTitle.weight(.bold))
                .foregroundStyle(P.text)
                .fixedSize(horizontal: false, vertical: true)
                .obLabel(copy.title)
                .accessibilityAddTraits(.isHeader)
            if let subtitle = copy.subtitle {
                Text(subtitle)
                    .font(.title3)
                    .foregroundStyle(P.secondaryText)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    var footer: some View {
        HStack(spacing: Theme.Space.m) {
            if flow.canGoBack {
                Button { move { $0.back() } } label: {
                    Label("Back", systemImage: "chevron.left").labelStyle(.titleAndIcon)
                }
                .buttonStyle(.borderless)
                .foregroundStyle(P.secondaryText)
                .keyboardShortcut(.cancelAction)
                .obControl("Back", hint: "Goes to the previous step. Esc also goes back.")
            }
            Spacer()
            if let note = footerNote {
                Text(note).font(T.secondary).foregroundStyle(P.secondaryText)
            }
            if flow.canSkip {
                Button("Skip") { move { $0.skip(facts) } }
                    .buttonStyle(.borderless)
                    .foregroundStyle(P.secondaryText)
                    .obControl("Skip", hint: skipHint)
            }
            primaryButton
        }
        .controlSize(.large)
    }

    @ViewBuilder var primaryButton: some View {
        let button = Button(primaryTitle) { primary() }
        Group {
            if primaryIsQuiet { button.buttonStyle(.secondaryAction) } else { button.buttonStyle(.primaryAction) }
        }
        .keyboardShortcut(.defaultAction)
        .disabled(!primaryEnabled)
        .obControl(primaryTitle, hint: primaryHint + ". Return also does this.")
    }

    var skipHint: String {
        if let target = flow.skipTarget(facts) { return "Keeps the defaults and goes to \(target.name)" }
        return "Keeps the defaults and finishes setup"
    }

    var footerNote: String? {
        switch flow.step {
        case .permissions where (1...2).contains(grantedCount): return "\(grantedCount) of 3 allowed"
        case .practice where !flow.canFinish(facts): return "Agree to sharing first"
        default: return nil
        }
    }

    // MARK: - Copy

    struct Copy { let title: String; var subtitle: String? }

    var copy: Copy {
        switch flow.step {
        case .agent: return Copy(title: "Choose an agent", subtitle: "It plans each step.")
        case .share: return Copy(title: "What gets shared", subtitle: "Nothing leaves your Mac until you agree.")
        case .permissions:
            return grantedCount == 3 ? Copy(title: "All set")
                : Copy(title: "Allow access", subtitle: "So SkyDive can see, hear and act.")
        case .practice: return Copy(title: "Try it", subtitle: "A practice app. Nothing on your Mac is touched.")
        }
    }

    @ViewBuilder var stepBody: some View {
        switch flow.step {
        case .agent: agentStep
        case .share: shareStep
        case .permissions: permissionsStep
        case .practice: practiceStep
        }
    }

    // MARK: - What gets shared

    static let oneAppHint = "One App sends only that app's windows."

    @ViewBuilder var shareStep: some View {
        VStack(alignment: .leading, spacing: Theme.Space.l) {
            // The disclosure itself, word for word (Disclosure.firstRun).
            Text(state.disclosureText)
                .font(.title3).foregroundStyle(P.text)
                .lineSpacing(2)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
                .obLabel(state.disclosureText)
            if let new = state.disclosureNewLine {
                Label(new, systemImage: "exclamationmark.circle.fill")
                    .font(T.body.weight(.semibold)).foregroundStyle(P.text)
                    .fixedSize(horizontal: false, vertical: true)
            }
            VStack(alignment: .leading, spacing: Theme.Space.s) {
                Picker("Share", selection: $state.captureMode) {
                    Text("Whole Screen").tag(CaptureMode.screen)
                    Text("One App").tag(CaptureMode.app)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .fixedSize()
                .obControl("Share", hint: "Whole Screen, or One App: only that app's windows are sent",
                           value: state.captureMode == .app ? "One App" : "Whole Screen")
                if state.captureMode == .app {
                    privateAppRow
                    Text(state.sendingText + ".").font(T.secondary).foregroundStyle(P.secondaryText)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Text(Self.oneAppHint).font(T.secondary).foregroundStyle(P.secondaryText)
                }
            }
        }
    }

    var privateAppRow: some View {
        Picker("App", selection: $state.privateApp) {
            Text("Choose…").tag("")
            ForEach(apps, id: \.self) { Text($0).tag($0) }
        }
        .fixedSize()
        .obControl("App to share", hint: "Only this app's windows are sent. The rest is blacked out.",
                   value: state.privateApp.isEmpty ? "None" : state.privateApp)
    }

    // MARK: - Allow access

    var axGranted: Bool { previewGrants?[0] ?? perms.accessibility }
    var screenGranted: Bool { previewGrants?[1] ?? perms.screen }
    var micGranted: Bool { previewGrants?[2] ?? (mic.status == .authorized) }
    var grants: [Bool] { [axGranted, screenGranted, micGranted] }
    var grantedCount: Int { grants.filter { $0 }.count }

    struct PermissionInfo {
        let icon, name, why, pane: String
    }

    static let permissionInfo = [
        PermissionInfo(icon: "hand.tap", name: "Accessibility", why: "Clicks and types for you.", pane: "Privacy_Accessibility"),
        PermissionInfo(icon: "rectangle.dashed.badge.record", name: "Screen Recording", why: "Sees where to click.",
                       pane: "Privacy_ScreenCapture"),
        PermissionInfo(icon: "mic", name: "Microphone", why: "Hears you while you hold the talk key.", pane: "Privacy_Microphone"),
    ]

    @ViewBuilder var permissionsStep: some View {
        let focus = PermissionFocus.rows(grants)
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            GroupedRows {
                ForEach(0..<3, id: \.self) { i in
                    if i > 0 { RowDivider(inset: 48) }
                    permissionRow(i, focus: focus[i])
                }
            }
            if grantedCount < 3 {
                Text("You can allow these later in Settings.").font(T.secondary).foregroundStyle(P.secondaryText)
            }
        }
    }

    /// An allowed permission folds to one line with a check; a missing one
    /// says why it is needed, with the button that opens the right pane.
    func permissionRow(_ i: Int, focus: PermissionFocus) -> some View {
        let p = Self.permissionInfo[i]
        let done = focus == .done
        let isMic = i == 2
        let ask = isMic && mic.status == .notDetermined
        let title = ask ? "Allow…" : "Open Settings…"
        return HStack(spacing: Theme.Space.m) {
            Image(systemName: p.icon)
                .font(.system(size: 16, weight: .regular))
                .foregroundStyle(done ? P.secondaryText : P.accentText)
                .frame(width: 24)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(p.name).font(T.body).foregroundStyle(P.text)  // as in Settings > Privacy
                if !done {
                    Text(p.why).font(T.secondary).foregroundStyle(P.secondaryText)
                        .fixedSize(horizontal: false, vertical: true)
                    if isMic, let note = micNote {
                        Text(note).font(T.secondary).foregroundStyle(P.text).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .accessibilityElement(children: .ignore)
            .obLabel(done ? "\(p.name): allowed" : "\(p.name): not allowed yet. \(p.why)" + (isMic ? micNote.map { " " + $0 } ?? "" : ""))
            Spacer(minLength: Theme.Space.s)
            if done {
                okLabel("Allowed")
                    .accessibilityHidden(true)
            } else {
                let button = Button(title) {
                    if isMic {
                        Task { await mic.resolve { PermissionsModel.open(p.pane) } }
                    } else {
                        PermissionsModel.open(p.pane)
                    }
                }
                Group {
                    if focus == .current { button.buttonStyle(.primaryAction) } else { button.buttonStyle(.secondaryAction) }
                }
                .disabled(isMic && mic.requesting)
                .obControl(ask ? "Allow \(p.name)" : "Open System Settings for \(p.name)",
                           hint: ask ? "macOS asks you once" : "Opens Privacy & Security > \(p.name). Turn on SkyDive there.")
            }
        }
        .padding(.horizontal, Theme.Space.m)
        .padding(.vertical, done ? Theme.Space.s + 2 : Theme.Space.m)
    }

    var micNote: String? {
        switch mic.status {
        case .denied: return "Turn on SkyDive in Privacy & Security > Microphone."
        case .restricted: return "Your Mac restricts microphone access."
        default: return nil
        }
    }

    // MARK: - Try it (optional)

    @ViewBuilder var practiceStep: some View {
        VStack(alignment: .leading, spacing: Theme.Space.l) {
            VStack(alignment: .leading, spacing: Theme.Space.s) {
                HStack(spacing: Theme.Space.m) {
                    Button { runGuide() } label: {
                        Label(guide == .done ? "Again" : "Show Me", systemImage: guide == .done ? "arrow.counterclockwise" : "play.fill")
                            .labelStyle(.titleAndIcon)
                    }
                    .buttonStyle(.secondaryAction)
                    .controlSize(.large)
                    .disabled(guide.running)
                    .obControl(guide == .done ? "Again" : "Show Me",
                               hint: "SkyDive searches a practice directory in the picture above. Nothing on your Mac is touched.")
                    // The page's subtitle already says what Show Me does, and while it
                    // runs the picture says what it is doing: only the result shows here.
                    Text(guide == .done ? guide.caption : " ").font(T.body).foregroundStyle(P.secondaryText)
                        .obLabel("Practice: \(guide.caption)")
                }
                HStack(spacing: Theme.Space.s) {
                    Button("Try on My Screen") { hasKey ? state.runDemo() : state.runInstantDemo() }
                        .buttonStyle(LinkButton(color: P.accentText))
                        .disabled(!flow.maySend(facts) || state.demo == .running)
                        .help("A dry run on your real screen: it looks and plans, and clicks nothing.")
                        .obControl("Try on My Screen", hint: hasKey
                                   ? "Dry run: SkyDive looks and plans on your real screen, and clicks nothing. Uses the model you picked."
                                   : "Dry run of \u{201C}\(AppState.instantDemoText)\u{201D} on your real screen. Nothing moves.")
                    if let line = demoLine {
                        Text(line).font(T.secondary).foregroundStyle(P.secondaryText).lineLimit(2)
                            .obLabel("Dry run: \(line)")
                    }
                }
            }
            GroupedRows {
                safetyRow
                RowDivider()
                shortcutRow
                RowDivider()
                loginRow
            }
        }
    }

    /// Esc Esc, and the confirmations when they are on, in one line.
    var safetyRow: some View {
        let text = state.confirmRisky ? "Stops anything. It asks before sending, deleting or paying." : "Stops anything."
        return HStack(spacing: Theme.Space.s) {
            HStack(spacing: Theme.Space.xs) { Keycap(text: "esc"); Keycap(text: "esc") }
                .accessibilityHidden(true)
            Text(text).font(T.body).foregroundStyle(P.text).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, Theme.Space.m).padding(.vertical, Theme.Space.s + 2)
        .accessibilityElement(children: .ignore)
        .obLabel("Press Escape twice: " + text)
    }

    /// Talk and open, from any app. Only an open shortcut that works on this
    /// Mac is offered; a clash is said plainly.
    var shortcutRow: some View {
        let talk = state.companion.talk
        let open = state.workingOpenShortcut
        return VStack(alignment: .leading, spacing: Theme.Space.xs) {
            HStack(spacing: Theme.Space.s) {
                Keycap(text: talk.display)
                Text("to talk").font(T.body).foregroundStyle(P.text)
                if let open {
                    Text("·").foregroundStyle(P.tertiaryText)
                    Keycap(text: open.display)
                    Text("to open SkyDive").font(T.body).foregroundStyle(P.text)
                }
                Spacer(minLength: 0)
            }
            if let note = state.openShortcutNote {
                Label(note, systemImage: "exclamationmark.triangle.fill")
                    .font(T.secondary).foregroundStyle(P.text)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, Theme.Space.m).padding(.vertical, Theme.Space.s + 2)
        .accessibilityElement(children: .ignore)
        .obLabel("Hold \(talk.words) to talk" + (open.map { ". Press \($0.words) to open SkyDive from any app" } ?? "")
                 + (state.openShortcutNote.map { ". " + $0 } ?? ""))
    }

    var loginRow: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            HStack(spacing: Theme.Space.s) {
                Text("Open SkyDive at login").font(T.body).foregroundStyle(P.text).accessibilityHidden(true)
                Spacer(minLength: Theme.Space.s)
                Toggle("Open SkyDive at login", isOn: Binding(get: { launchAtLogin }, set: { on in
                    state.loginItem.set(on)
                    launchAtLogin = state.loginItem.isOn
                    launchNote = state.loginItem.note
                }))
                .toggleStyle(.switch)
                .labelsHidden()
                .controlSize(.small)
                .tint(P.actionFill)
                .obControl("Open SkyDive at login", hint: "Starts SkyDive when you log in", value: launchAtLogin ? "On" : "Off")
            }
            if let launchNote {
                Text(launchNote).font(T.secondary).foregroundStyle(P.secondaryText).fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, Theme.Space.m).padding(.vertical, Theme.Space.s)
    }

    var demoLine: String? {
        switch state.demo {
        case .idle: return nil
        case .running: return state.brainNote ?? "Planning on your screen…"
        case .done(let n, _): return state.demoInstant ? "Done. Nothing moved." : "Planned \(n) step\(n == 1 ? "" : "s"). Nothing clicked."
        case .failed(let why): return why
        }
    }

    func runGuide() {
        guideTask?.cancel()
        guideTask = Task { @MainActor in
            for phase in GuidePhase.script {
                withAnimation(reduceMotion ? nil : .spring(response: 0.6, dampingFraction: 0.8)) { guide = phase }
                AccessibilityNotification.Announcement(phase.caption).post()
                do { try await Task.sleep(for: .milliseconds(reduceMotion ? 700 : 1100)) } catch { return }
            }
            if state.voiceOn { state.playTestReply("Found one result: Jev Lindqvist.") }
        }
    }

    // MARK: - Hero art

    @ViewBuilder var hero: some View {
        ZStack {
            OB.sky(scheme)
            switch flow.step {
            case .agent: EmptyView()
            case .share: ShareArt(recipients: state.shownRecipients, privateApp: state.captureMode == .app ? (state.sharedApp ?? "One app") : nil)
            case .permissions: PermissionsArt(granted: grants)
            case .practice: PracticeStage(phase: guide)
            }
        }
    }
}

// MARK: - The practice run

/// The scripted first try: Background mode on a practice directory drawn in
/// the window. No model, no capture, no event is posted.
enum GuidePhase: Int, CaseIterable {
    case idle, asked, clickField, typing, pressSearch, done

    static let script: [GuidePhase] = [.asked, .clickField, .typing, .pressSearch, .done]

    var running: Bool { self != .idle && self != .done }

    var caption: String {
        switch self {
        case .idle: return "Watch it search a practice app."
        case .asked: return "You said: search the directory for Jev."
        case .clickField: return "Clicking the search field"
        case .typing: return "Typing Jev"
        case .pressSearch: return "Pressing Search"
        case .done: return "Done. Your pointer never moved."
        }
    }
}

// MARK: - Environment

private struct OnboardingStaticKey: EnvironmentKey { static let defaultValue = false }

extension EnvironmentValues {
    /// True in previews (screenshots, tests): no side effects (no CLI is run,
    /// nothing is remembered, no app list is read) and no scroll view.
    var onboardingStatic: Bool {
        get { self[OnboardingStaticKey.self] }
        set { self[OnboardingStaticKey.self] = newValue }
    }
}
