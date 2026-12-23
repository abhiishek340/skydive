import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// Where a pasted key is: not checked yet, being checked, or the answer.
enum KeyCheckPhase: Equatable {
    case idle, checking
    case done(KeyCheck.Verdict)
}

/// One row of the agent list: a choice of provider.
struct AgentRow: Identifiable, Equatable {
    let id: String
    let title: String
    /// What choosing the row picks (`AppState.provider`).
    let provider: String
    /// "Signed in" for an account SkyDive can use as it is (ChatGPT).
    var badge: String?
    /// The line under the title while the row is not selected.
    var detail: String?
    /// Before the data line while the row is selected.
    var selectedDetail: String?
    /// Tooltip and VoiceOver hint.
    var help: String
    var enabled = true
}

/// Page 1, Agent: one radio list. Accounts already signed in on this Mac come
/// first, then the providers that take a key (checked, then saved in the
/// login Keychain) or run on this Mac, then the Demo model. Choosing a row
/// that needs a key opens its key field in place.
extension OnboardingView {
    /// The providers after the signed-in accounts: Settings' list and order,
    /// without the ChatGPT plan (an account) and the Demo model (always last).
    static let manualProviders: [(value: String, title: String)] = AgentSettings.order
        .filter { $0 != ChatGPTPlan.providerName && $0 != "Demo" }
        .map { ($0, AgentSettings.title($0)) }

    static let accountsHelp = "SkyDive only asks each tool whether it is signed in. It never opens their sign-in files."

    var chosen: BrainLaunch.Provider { BrainLaunch.provider(named: state.provider) }
    var hasKey: Bool { chosen.keyAccount.map { state.keyIsSaved($0) } ?? true }

    var checkingAccounts: Bool { state.agentAccounts.isEmpty || state.agentAccounts.values.contains(.checking) }
    /// The signed-in accounts: the last ones found while a re-check runs.
    var shownAccounts: [AgentCLI] {
        checkingAccounts ? (accountsSeen ?? []) : AgentAccounts.signedIn(state.agentAccounts)
    }

    /// Keeps the accounts found, so a re-check (on coming back to SkyDive)
    /// does not empty the list while it runs.
    func noteAccounts() {
        if !checkingAccounts { accountsSeen = AgentAccounts.signedIn(state.agentAccounts) }
    }

    /// The selected row's key field: open once the user picks a row, and
    /// from the start when nothing is signed in or a key is already saved. A
    /// first run on the default provider with a signed-in account keeps it
    /// closed: the account comes first.
    var keyOpen: Bool {
        keyFieldOpen ?? ((shownAccounts.isEmpty && !checkingAccounts) || hasKey)
    }

    /// The list, in order. An account replaces the provider it leads to (a
    /// Claude sign-in leads to the Anthropic key), so no provider is listed twice.
    static func agentRows(accounts: [AgentCLI], provider: String, chatgpt: ChatGPTPlan.SignIn) -> [AgentRow] {
        var rows: [AgentRow] = []
        for cli in accounts {
            let name: String
            switch cli.route {
            case .provider(let p), .manual(let p): name = p
            }
            // "Signed in" only where the sign-in itself works (ChatGPT); the
            // others need a key, and the line under them says so.
            rows.append(AgentRow(id: "account-\(cli.rawValue)", title: cli.accountName, provider: name,
                                 badge: cli == .codex ? "Signed in" : nil,
                                 detail: accountDetail(cli), selectedDetail: cli == .codex ? "No API key needed" : nil,
                                 help: cli.cardLine))
        }
        let listed = { (p: String) in rows.contains { $0.provider == p } }
        // Codex is there but cannot be used yet: say what to do, without a choice.
        if !listed(ChatGPTPlan.providerName), !chatgpt.usable, chatgpt != .unchecked, chatgpt != .missing {
            rows.append(AgentRow(id: "chatgpt-plan", title: "ChatGPT", provider: ChatGPTPlan.providerName,
                                 detail: chatgpt.summary, help: chatgpt.summary, enabled: provider == ChatGPTPlan.providerName))
        }
        for m in manualProviders where !listed(m.value) {
            let local = m.value == "Local"
            rows.append(AgentRow(id: m.value, title: m.title, provider: m.value,
                                 detail: local ? "On this Mac · install Ollama first" : nil,
                                 selectedDetail: local ? "Install Ollama first" : nil,
                                 help: BrainLaunch.provider(named: m.value).keyHint))
        }
        // A provider picked in Settings that the list does not offer (Set Up Again).
        if !listed(provider), provider != "Demo" {
            rows.append(AgentRow(id: provider, title: provider, provider: provider,
                                 help: BrainLaunch.provider(named: provider).keyHint))
        }
        rows.append(AgentRow(id: "Demo", title: "Just looking (Demo)", provider: "Demo", detail: demoLine,
                             selectedDetail: demoLine, help: "A scripted model with no key and no network, for a first look"))
        return rows
    }

    static func accountDetail(_ cli: AgentCLI) -> String {
        switch cli {
        case .codex: return "No API key needed"
        // Anthropic's terms let only its own apps use a Claude plan.
        case .claude: return "Needs an Anthropic API key. Claude plans work only in Anthropic's apps."
        case .antigravity: return "Needs a Gemini API key"
        }
    }

    /// Under the Demo model. Not "nothing leaves this Mac": with a saved key,
    /// speech to text and the safety check still go to that company (the
    /// data line says so when the row is selected).
    static let demoLine = "Shows a plan, never acts"

    var agentRows: [AgentRow] {
        Self.agentRows(accounts: shownAccounts, provider: state.provider, chatgpt: state.chatgptSignIn)
    }

    /// Who receives data with this provider, from the same rule as the
    /// disclosure (Live off, as it is during setup).
    func dataLine(_ provider: String) -> String {
        let model = provider == state.provider ? state.model : BrainLaunch.provider(named: provider).defaultModel
        let r = Disclosure.recipients(provider: provider, model: model, liveProvider: nil,
                                      openAIKey: state.keyIsSaved("OPENAI_API_KEY"),
                                      localBaseURL: state.localBaseURL, voiceLocal: state.voiceStaysLocal)
        return r.isEmpty ? "Data stays on this Mac" : "Data goes to \(Disclosure.list(r))"
    }

    func pick(_ name: String) {
        let before = state.provider
        state.chooseModel(name)  // restarts a running brain (Set Up Again)
        if state.provider != before {
            keyDraft = KeychainDraft()
            keyCheck = .idle
        }
    }

    func choose(_ row: AgentRow) {
        pick(row.provider)
        withAnimation(pageAnimation) { keyFieldOpen = true }
    }

    @ViewBuilder var agentStep: some View {
        GroupedRows {
            if checkingAccounts && accountsSeen == nil {
                HStack(spacing: Theme.Space.s) {
                    ProgressView().controlSize(.small)
                    Text("Looking for signed-in apps…").font(T.secondary).foregroundStyle(P.secondaryText)
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, Theme.Space.m).frame(minHeight: 40)
                .obLabel("Looking for signed-in apps")
                RowDivider()
            }
            let rows = agentRows
            ForEach(Array(rows.enumerated()), id: \.element.id) { i, row in
                if i > 0 { RowDivider(inset: Self.rowTextInset) }
                agentRowView(row)
            }
        }
        .help(Self.accountsHelp)
        // Ask each agent CLI whether it is signed in, once, when this page shows.
        .onAppear { if state.agentAccounts.isEmpty && !isStatic { state.checkAgentAccounts() } }
    }

    func subtitle(_ row: AgentRow, selected: Bool) -> String? {
        guard selected else { return row.detail }
        return [row.selectedDetail, dataLine(row.provider)].compactMap { $0 }.joined(separator: " · ")
    }

    func agentRowView(_ row: AgentRow) -> some View {
        let selected = row.provider == state.provider
        let sub = subtitle(row, selected: selected)
        return VStack(alignment: .leading, spacing: 0) {
            AgentRadioRow(title: row.title, subtitle: sub, badge: row.badge, selected: selected, enabled: row.enabled,
                          insets: EdgeInsets(top: Theme.Space.s, leading: Theme.Space.m, bottom: Theme.Space.s, trailing: Theme.Space.m),
                          minHeight: 40) { choose(row) }
                .help(row.help)
                // The row is one element already (AgentRadioRow); onboarding's hint adds the tooltip.
                .obControl(row.title, hint: ([row.badge, sub, row.help].compactMap { $0 }).joined(separator: ". "),
                           value: selected ? "Selected" : "Not selected")
            if selected && keyOpen && chosen.keyAccount != nil {
                keyRow
                    .padding(.leading, Self.rowTextInset)
                    .padding(.trailing, Theme.Space.m)
                    .padding(.bottom, Theme.Space.m)
            }
        }
    }

    /// Where a row's text starts: the key field and the dividers line up with it.
    static let rowTextInset = Theme.Space.m + AgentRadioRow.indent

    // MARK: Key

    /// "platform.openai.com/api-keys" (the last word of the provider's hint) as a link.
    var keyURL: URL? {
        guard let word = chosen.keyHint.split(separator: " ").last, word.contains("."), !word.contains("@") else { return nil }
        return URL(string: "https://" + word)
    }

    /// A short line for the check's answer; nil when "Key saved" says it all.
    func verdictLine(_ v: KeyCheck.Verdict) -> String? {
        switch v {
        case .valid, .notVerified: return nil
        case .limited: return "Saved, but it is over its limit or out of credit."
        case .refused: return "\(chosen.name) refused this key. Check it and paste it again."
        case .unreachable: return "Couldn't check the key."
        }
    }

    @ViewBuilder var keyRow: some View {
        if let account = chosen.keyAccount {
            VStack(alignment: .leading, spacing: Theme.Space.s) {
                if hasKey && !keyDraft.replacing {
                    HStack(spacing: Theme.Space.s) {
                        okLabel(keyCheck == .done(.notVerified) ? "Saved (not verified)" : "Key saved")
                            .obLabel(keyCheck == .done(.notVerified) ? "Key saved, not verified" : "Key saved")
                        Button("Replace") { keyDraft.beginReplacement(); keyCheck = .idle }
                            .buttonStyle(LinkButton(color: P.accentText))
                            .obControl("Replace key", hint: "Paste a new \(chosen.name) key")
                    }
                } else {
                    HStack(spacing: Theme.Space.s) {
                        SecureField("\(chosen.name) API key", text: $keyDraft.value)
                            .textFieldStyle(.roundedBorder)
                            .onSubmit(checkAndSaveKey)
                            .obControl("\(chosen.name) API key",
                                       hint: "Checked with \(chosen.name), then saved to the login Keychain, never to a file. Return does this.")
                        Button(keyCheck == .checking ? "Checking…" : "Save", action: checkAndSaveKey)
                            .buttonStyle(.secondaryAction)
                            .disabled(!keyDraft.canSave || keyCheck == .checking)
                            .obControl("Save key", hint: "Asks \(chosen.name) whether the key works (a free request, no screenshot), then saves it to the login Keychain",
                                       value: keyCheck == .checking ? "Checking" : nil)
                    }
                    if let url = keyURL {
                        Link("Get a Key…", destination: url)
                            .font(T.secondary)
                            .foregroundStyle(P.accentText)
                            .help("Stored in your Keychain as \(account)")
                            .obControl("Get a key from \(chosen.name)", hint: "Opens \(url.host ?? "the provider's site") in your browser")
                    }
                }
                if case .done(let verdict) = keyCheck, let line = verdictLine(verdict) {
                    HStack(spacing: Theme.Space.s) {
                        Label(line, systemImage: "exclamationmark.triangle.fill")
                            .font(T.secondary).foregroundStyle(verdict == .limited ? P.text : P.dangerText)
                            .fixedSize(horizontal: false, vertical: true)
                            .obLabel(line)
                        if (verdict == .unreachable || verdict == .refused) && keyDraft.canSave {
                            Button("Save Anyway") {
                                saveKey()
                                if hasKey { keyCheck = .done(.notVerified) }
                            }
                            .buttonStyle(LinkButton(color: P.accentText))
                            .obControl("Save Anyway", hint: "Saves the key to the login Keychain without asking \(chosen.name)")
                        }
                    }
                }
                if keyDraft.saveFailed {
                    Label("Couldn't save to Keychain.", systemImage: "exclamationmark.triangle.fill")
                        .font(T.secondary).foregroundStyle(P.dangerText)
                }
            }
        }
    }

    /// Asks the provider whether the key works (one free request, no
    /// screenshot), then saves it. A refused key is not saved; with no answer
    /// the user may save it anyway.
    func checkAndSaveKey() {
        guard chosen.keyAccount != nil, keyDraft.canSave, keyCheck != .checking else { return }
        let provider = chosen.name, key = keyDraft.value
        keyCheck = .checking
        Task { @MainActor in
            // Where the brain will send this key: a custom base URL (a gateway) when one is set.
            let base = KeyCheck.vendor(provider: provider).flatMap { state.brainBaseURL(vendor: $0) }
            let cleartext = ProcessInfo.processInfo.environment["SKYDIVE_ALLOW_CLEARTEXT_BASE_URL"] == "1"
            let verdict = await KeyCheck.check(provider: provider, key: key, baseURL: base, allowCleartext: cleartext,
                                               send: Self.send)
            guard state.provider == provider, keyDraft.value == key else { return }  // changed meanwhile
            keyCheck = .done(verdict)
            if verdict.saves { saveKey() }
        }
    }

    func saveKey() {
        guard let account = chosen.keyAccount else { return }
        if keyDraft.save(using: { KeychainStore.save($0, account: account) }) {
            state.keySaved(account: account)
        }
    }

    /// The key check's network: an ephemeral session (no cookies, no cache).
    static func send(_ request: URLRequest) async -> Int? {
        let session = URLSession(configuration: .ephemeral)
        defer { session.finishTasksAndInvalidate() }
        guard let (_, response) = try? await session.data(for: request) else { return nil }
        return (response as? HTTPURLResponse)?.statusCode
    }
}
