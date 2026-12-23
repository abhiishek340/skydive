import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// Settings > Agent: one list of providers. The selected one shows its key
/// field (or that the key is saved) right under it; the model ID, fallbacks,
/// other keys and the brain address sit in a collapsed Advanced group.
struct AgentSettings: View {
    @ObservedObject var state: AppState
    @ViewState var advanced: Bool
    @ViewState private var showKeys = false
    /// The row with keyboard focus: ↑ and ↓ move it, Space picks it (like a radio group).
    @FocusState private var focusedRow: String?
    @Environment(\.uiSnapshot) private var snapshot

    init(state: AppState, advanced: Bool = false) {
        _state = ObservedObject(wrappedValue: state)
        _advanced = ViewState(initialValue: advanced)
    }

    /// The list, in order (provider names as stored).
    static let order = [ChatGPTPlan.providerName, "OpenAI", "Anthropic", "Gemini", "OpenRouter", "DeepSeek", "Local", "Demo"]

    var body: some View {
        Form {
            Section {
                ForEach(Self.order, id: \.self) { name in
                    AgentRadioRow(title: Self.title(name), subtitle: subtitle(name), badge: badge(name),
                             selected: state.provider == name, enabled: enabled(name)) {
                        state.chooseModel(name)
                    }
                    .focused($focusedRow, equals: name)
                    .onMoveCommand { focusedRow = Self.row(after: name, $0, enabled: enabled) ?? name }
                    if state.provider == name, let account = BrainLaunch.provider(named: name).keyAccount {
                        KeyField(state: state, account: account, hint: BrainLaunch.provider(named: name).keyHint)
                            .padding(.leading, AgentRadioRow.indent)
                    }
                }
            } footer: {
                footerLine(dataLine)
            }
            Section(isExpanded: $advanced) {
                    LabeledContent("Model ID") {
                        TextField("Model ID", text: $state.model)
                            .labelsHidden().font(T.mono).multilineTextAlignment(.trailing).frame(maxWidth: 220)
                            .onSubmit { state.brainSettingsChanged() }
                    }
                    .disabled(BrainLaunch.provider(named: state.provider).scripted)
                    .help("Press Return to apply. Changing the provider resets it.")
                    LabeledContent("If busy, try") { fallbackMenu }
                        .help("Tried in order, before any output. Each sends to its own company.")
                    LabeledContent("API Keys") {
                        Button("Manage…") { showKeys = true }.inRow()
                    }
                    LabeledContent("Brain address") {
                        TextField("Brain address", text: $state.brainURL)
                            .labelsHidden().font(T.mono).multilineTextAlignment(.trailing).frame(maxWidth: 220)
                            .onSubmit { state.brainAddressChanged() }
                    }
                    .help("Press Return to apply. SkyDive starts its own brain at a local address when nothing answers there.")
            } header: {
                Text("Advanced")
            }
        }
        .background(NoInitialFieldFocus())  // the tab opens with no field mid-edit (Model ID, the key)
        .sheet(isPresented: $showKeys) { APIKeysSheet(state: state) }
        .onAppear { if !snapshot { state.checkChatGPTPlan() } }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if !snapshot { state.checkChatGPTPlan() }  // back from Terminal after codex login
        }
    }

    /// The next row ↑ or ↓ lands on, skipping rows that cannot be picked;
    /// nil at either end. Moving does not pick: choosing restarts the brain.
    static func row(after name: String, _ direction: MoveCommandDirection, enabled: (String) -> Bool) -> String? {
        guard let i = order.firstIndex(of: name) else { return nil }
        let step: Int
        switch direction {
        case .down: step = 1
        case .up: step = -1
        default: return nil
        }
        var j = i + step
        while order.indices.contains(j) {
            if enabled(order[j]) { return order[j] }
            j += step
        }
        return nil
    }

    static func title(_ name: String) -> String {
        switch name {
        case "Local": return "Ollama"
        default: return name
        }
    }

    /// Signed in to ChatGPT in the Codex CLI (onboarding's check counts too).
    var chatgptReady: Bool { state.chatgptSignIn.usable || state.agentAccounts[.codex] == .signedIn }

    func subtitle(_ name: String) -> String? {
        switch name {
        case ChatGPTPlan.providerName: return chatgptReady ? "No API key needed" : state.chatgptSignIn.summary
        case "Local": return "On this Mac"
        case "Demo": return "Shows a plan, never acts"
        default: return nil
        }
    }

    func badge(_ name: String) -> String? {
        name == ChatGPTPlan.providerName && chatgptReady ? "Signed in" : nil
    }

    /// The ChatGPT plan needs a signed-in Codex CLI; everything else can be picked.
    func enabled(_ name: String) -> Bool {
        name != ChatGPTPlan.providerName || chatgptReady || state.provider == name
    }

    /// Who receives data now, from the same rule as the disclosure (fallbacks included).
    var dataLine: String {
        let r = state.shownRecipients
        return r.isEmpty ? "Data stays on this Mac." : "Data goes to \(Disclosure.list(r))."
    }

    var fallbackMenu: some View {
        let chosen = state.fallbackProviders.filter { $0 != state.provider }
        return Menu(chosen.isEmpty ? "None" : chosen.map(Self.title).joined(separator: ", ")) {
            ForEach(BrainLaunch.providers.filter { !$0.scripted && $0.name != state.provider }, id: \.name) { p in
                Toggle(Self.title(p.name), isOn: Binding(get: { state.fallbackProviders.contains(p.name) }, set: { on in
                    state.setFallback(p.name, on: on)
                }))
                .disabled(!state.fallbackProviders.contains(p.name) && state.fallbackProviders.count >= AppState.maxFallbacks)
            }
        }
        .fixedSize()
    }
}

/// One provider in the Agent list, in Settings and in onboarding: a radio
/// mark, the name with a short subtitle under it, and an optional badge at
/// the trailing edge. The whole row is the button.
struct AgentRadioRow: View {
    let title: String
    var subtitle: String?
    var badge: String?
    let selected: Bool
    var enabled = true
    /// Padding inside the button (onboarding's rows), so all of it is clickable.
    var insets = EdgeInsets()
    var minHeight: CGFloat?
    let action: () -> Void

    /// Where the row's text starts (the key field lines up with it).
    static let indent: CGFloat = 24

    var body: some View {
        Button(action: action) {
            HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .font(.system(size: 14))
                    .foregroundStyle(selected ? AnyShapeStyle(P.actionFill) : AnyShapeStyle(P.tertiaryText))
                    .frame(width: Self.indent - Theme.Space.s)
                    .accessibilityHidden(true)  // the value says it
                VStack(alignment: .leading, spacing: 1) {
                    Text(title).foregroundStyle(enabled ? P.text : P.tertiaryText)
                    if let subtitle {
                        Text(subtitle).font(T.secondary).foregroundStyle(P.secondaryText)
                            .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: Theme.Space.s)
                if let badge {
                    Text(badge).font(T.caption).foregroundStyle(P.successText)
                }
            }
            .padding(insets)
            .frame(minHeight: minHeight)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .accessibilityElement(children: .ignore)
        .axControl(title, hint: [subtitle, badge].compactMap { $0 }.joined(separator: ". "),
                   value: selected ? "Selected" : "Not selected")
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : [.isButton])
    }
}

/// A Keychain account's key: "Key saved ✓ · Replace", or a secure field and
/// Save (and Cancel, back to the saved key, while replacing one). The key goes to the Keychain only; saving restarts the brain SkyDive started.
struct KeyField: View {
    @ObservedObject var state: AppState
    let account: String
    var hint: String = ""
    /// In a labelled row: everything sits at the trailing edge.
    var trailing = false
    @ViewState private var draft: KeychainDraft

    /// `replacing` opens on the key field (snapshots of a key being replaced).
    init(state: AppState, account: String, hint: String = "", trailing: Bool = false, replacing: Bool = false) {
        _state = ObservedObject(wrappedValue: state)
        self.account = account
        self.hint = hint
        self.trailing = trailing
        var draft = KeychainDraft()
        if replacing { draft.beginReplacement() }
        _draft = ViewState(initialValue: draft)
    }

    static let keychainHelp = "Keys stay in your login Keychain. SkyDive hands a key only to the brain it starts on this Mac, "
        + "as that process's environment: never over the network, never to files or logs. Saving a key restarts that brain."

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            if state.keyIsSaved(account) && !draft.replacing {
                HStack(spacing: Theme.Space.s) {
                    if trailing { Spacer() }
                    okLabel("Key saved")
                    if !trailing { Spacer() }
                    Button("Replace") { draft.beginReplacement() }.inRow()
                }
            } else {
                HStack(spacing: Theme.Space.s) {
                    if trailing { Spacer(minLength: 0) }
                    SecureField("API key", text: $draft.value, prompt: Text("API key"))
                        .labelsHidden()
                        .textFieldStyle(.roundedBorder)
                        .multilineTextAlignment(.leading)
                        .frame(width: trailing ? 160 : nil)
                        .inRow()
                        .onSubmit(save)
                    Button("Save", action: save).disabled(!draft.canSave).inRow()
                    if draft.replacing && state.keyIsSaved(account) {
                        Button("Cancel") { draft.cancelReplacement() }.inRow()
                    }
                    if let url = Self.keyURL(hint) {
                        Link("Get a Key…", destination: url).font(T.secondary).foregroundStyle(P.accentText)
                    }
                }
                if draft.saveFailed { errorLine("Couldn't save to Keychain.") }
            }
        }
        .help(Self.keychainHelp)
    }

    private func save() {
        if draft.save(using: { KeychainStore.save($0, account: account) }) {
            state.keySaved(account: account)
        }
    }

    /// The web page a provider's key hint names ("platform.openai.com/api-keys"), if any.
    static func keyURL(_ hint: String) -> URL? {
        guard let token = hint.split(separator: " ").last.map(String.init), token.contains("."), token.contains("/") else { return nil }
        return URL(string: "https://" + token)
    }
}

/// Every Keychain account SkyDive can use: the fallbacks' keys, and the
/// OpenAI key for voice, besides the selected provider's.
struct APIKeysSheet: View {
    @ObservedObject var state: AppState
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 0) {
            Form {
                Section {
                    ForEach(Self.providers, id: \.name) { p in
                        LabeledContent(AgentSettings.title(p.name)) {
                            KeyField(state: state, account: p.keyAccount ?? "", trailing: true).frame(maxWidth: 260)
                        }
                    }
                } header: {
                    Text("API Keys")
                } footer: {
                    footerLine("Keys stay in your Keychain.").help(KeyField.keychainHelp)
                }
            }
            .formStyle(.grouped)
            sheetButtons { EmptyView() } done: { dismiss() }
        }
        .sheetFrame(width: 480)
    }

    /// The providers that take a key, in the Agent list's order.
    static var providers: [BrainLaunch.Provider] {
        func rank(_ p: BrainLaunch.Provider) -> Int { AgentSettings.order.firstIndex(of: p.name) ?? .max }
        return BrainLaunch.providers.filter { $0.keyAccount != nil }.sorted { rank($0) < rank($1) }
    }
}

extension AppState {
    /// "If busy, try": at most three fallback planners, in the order chosen.
    static let maxFallbacks = 3

    /// Adds or removes a fallback planner and restarts the brain we started.
    func setFallback(_ name: String, on: Bool) {
        var list = fallbackProviders.filter { $0 != name }
        if on { list.append(name) }
        let next = Array(list.prefix(Self.maxFallbacks))
        guard next != fallbackProviders else { return }
        fallbackProviders = next
        brainSettingsChanged()
    }
}
