import SkyDiveCore
import SwiftUI

/// Settings > Models: ask when unsure and compaction (P-16). Each value is
/// off until turned on here; off leaves it to the brain's config file or
/// default. They reach only the brain SkyDive starts; a change restarts it.
struct BrainTuningSection: View {
    @ObservedObject var state: AppState
    @ViewState private var tokensDraft = ""
    @ViewState private var tokensInvalid = false

    var body: some View {
        Section(header: FormHeader("Brain tuning")) {
            Toggle(isOn: isSet(\.actMinConfidence, default: BrainTuning.defaultActMinConfidence)) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Ask when unsure")
                    Text("When SkyDive works out what “this” or “that” means with less confidence than this, it asks before the first action, even with confirmations off. Off here: the brain's own setting (60%).")
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            if let v = state.brainTuning.actMinConfidence {
                sliderRow("Ask below", value: value(\.actMinConfidence, default: BrainTuning.defaultActMinConfidence),
                          range: 0...1, low: "Never", high: "Always", shown: v == 0 ? "Off" : percent(v))
            }
            Toggle(isOn: Binding(get: { state.brainTuning.contextTokens != nil }, set: { on in
                var t = state.brainTuning
                t.contextTokens = on ? (t.contextTokens ?? 0) : nil
                tokensDraft = t.contextTokens.map(String.init) ?? ""
                tokensInvalid = false
                state.setBrainTuning(t)
            })) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Model's context window")
                    Text("How many tokens the model can read at once. 0: from the model's catalog. Off here: the brain's own setting.")
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            if state.brainTuning.contextTokens != nil {
                LabeledContent("Tokens") {
                    TextField("", text: $tokensDraft).font(T.mono).textFieldStyle(.roundedBorder).frame(width: 130)
                        .onSubmit(applyTokens)
                        .accessibilityLabel("Context window in tokens")
                }
                Text(tokensInvalid ? "Enter a whole number of tokens, 0 or more (for example 128000 or 128k), then press Return."
                                   : "Press Return to apply. Examples: 128000, 128k, 1m.")
                    .font(T.callout).foregroundStyle(tokensInvalid ? P.danger : P.ink2)
            }
            Toggle(isOn: isSet(\.compactAt, default: BrainTuning.defaultCompactAt)) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Shorten the prompt when it gets long")
                    Text("Past this share of the context window, older screenshots and screen rows are left out of the prompt. Off here: the brain's own setting (70%).")
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            if let v = state.brainTuning.compactAt {
                sliderRow("Shorten past", value: value(\.compactAt, default: BrainTuning.defaultCompactAt),
                          range: BrainTuning.lowestCompactAt...1, low: "Early", high: "Full", shown: percent(v))
            }
            Text("Applies to the brain SkyDive starts; a change restarts it. A brain you start yourself uses its own config file.")
                .font(T.callout).foregroundStyle(P.ink2)
        }
        .onAppear { tokensDraft = state.brainTuning.contextTokens.map(String.init) ?? "" }
    }

    private func applyTokens() {
        guard let n = BrainTuning.parseTokens(tokensDraft) else { tokensInvalid = true; return }
        tokensInvalid = false
        tokensDraft = String(n)
        var t = state.brainTuning
        t.contextTokens = n
        state.setBrainTuning(t)
    }

    private func sliderRow(_ title: String, value: Binding<Double>, range: ClosedRange<Double>, low: String, high: String,
                           shown: String) -> some View {
        HStack {
            Text(title).accessibilityHidden(true)
            Spacer()
            Text(low).font(T.caption).foregroundStyle(P.ink3)
            Slider(value: value, in: range, step: BrainTuning.step).frame(width: 150)
                .accessibilityLabel(title)
                .accessibilityValue(shown)
            Text(high).font(T.caption).foregroundStyle(P.ink3)
            Text(shown).font(T.mono.monospacedDigit()).foregroundStyle(P.ink2).frame(width: 40, alignment: .trailing)
        }
    }

    private func percent(_ v: Double) -> String { "\(Int((v * 100).rounded()))%" }

    private func isSet(_ key: WritableKeyPath<BrainTuning, Double?>, default d: Double) -> Binding<Bool> {
        Binding(get: { state.brainTuning[keyPath: key] != nil }, set: { on in
            var t = state.brainTuning
            t[keyPath: key] = on ? (t[keyPath: key] ?? d) : nil
            state.setBrainTuning(t)
        })
    }

    private func value(_ key: WritableKeyPath<BrainTuning, Double?>, default d: Double) -> Binding<Double> {
        Binding(get: { state.brainTuning[keyPath: key] ?? d }, set: { v in
            var t = state.brainTuning
            t[keyPath: key] = BrainTuning.rounded(v)
            state.setBrainTuning(t)
        })
    }
}

/// Settings > Privacy: apps SkyDive never captures or touches (P-12). The
/// list is added to the brain's config file list (it can never remove one
/// there) and reaches only the brain SkyDive starts; a change restarts it.
struct NeverTouchSection: View {
    @ObservedObject var state: AppState
    @ViewState private var draft = ""

    var body: some View {
        Section(header: FormHeader("Never touch")) {
            ForEach(state.brainTuning.neverTouch, id: \.self) { app in
                LabeledContent {
                    Button("Remove") { remove(app) }.accessibilityLabel("Remove \(app)")
                } label: {
                    Text(app).font(app.contains(".") && !app.contains(" ") ? T.mono : T.body)
                }
            }
            HStack {
                TextField("App name or bundle id", text: $draft).textFieldStyle(.roundedBorder)
                    .onSubmit { add(draft) }
                Menu("Running apps") {
                    ForEach(AppState.shareableApps().filter { !listed($0) }, id: \.self) { a in
                        Button(a) { add(a) }
                    }
                }
                .fixedSize()
                Button("Add") { add(draft) }
                    .disabled(BrainTuning.cleanApp(draft) == nil || listed(draft) || full)
            }
            if full {
                Text("The list is full (\(BrainTuning.maxApps) apps).").font(T.callout).foregroundStyle(P.danger)
            }
            Text("These apps are blacked out of every screenshot and never get a click or a key, in every mode. Use the app's name (1Password) or its bundle id (com.example.bank). Apps listed in the brain's config file stay on the list as well. Applies to the brain SkyDive starts; a change restarts it.")
                .font(T.callout).foregroundStyle(P.ink2)
        }
    }

    private var full: Bool { state.brainTuning.neverTouch.count >= BrainTuning.maxApps }

    private func listed(_ name: String) -> Bool {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        return state.brainTuning.neverTouch.contains { $0.caseInsensitiveCompare(n) == .orderedSame }
    }

    private func add(_ name: String) {
        var t = state.brainTuning
        t.neverTouch = BrainTuning.adding(name, to: t.neverTouch)
        guard t != state.brainTuning else { return }
        draft = ""
        state.setBrainTuning(t)
    }

    private func remove(_ app: String) {
        var t = state.brainTuning
        t.neverTouch.removeAll { $0 == app }
        state.setBrainTuning(t)
    }
}
