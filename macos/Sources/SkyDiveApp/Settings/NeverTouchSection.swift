import SkyDiveCore
import SkyDiveDesktop
import SwiftUI

/// Settings > Privacy > Never Touch: apps SkyDive never captures or touches
/// (P-12). The list is added to the brain's config file list (it can never
/// remove one there) and reaches only the brain SkyDive starts; a change
/// restarts it. The app also enforces the list itself (SessionConfig
/// .neverTouch), so a brain it did not start cannot skip it.
struct NeverTouchSection: View {
    @ObservedObject var state: AppState
    @ViewState private var draft = ""
    @ViewState private var typing = false
    @FocusState private var fieldFocused: Bool
    @Environment(\.uiSnapshot) private var snapshot

    var body: some View {
        Section {
            ForEach(state.brainTuning.neverTouch, id: \.self) { app in
                HStack {
                    Text(app).font(app.contains(".") && !app.contains(" ") ? .body.monospaced() : T.body)
                    Spacer()
                    IconButton("minus.circle", help: "Remove \(app)") { remove(app) }
                        .inRow()  // the hit area stays 24 pt
                }
            }
            if typing {
                HStack(spacing: Theme.Space.s) {
                    TextField("App", text: $draft, prompt: Text("App name or bundle ID"))
                        .labelsHidden()
                        .focused($fieldFocused)
                        .axControl("App to never touch", hint: "App name or bundle ID. Return adds it, Escape cancels.")
                        .onSubmit { add(draft) }
                    Button("Cancel") { typing = false; draft = "" }.keyboardShortcut(.cancelAction)
                    Button("Add") { add(draft) }
                        .disabled(BrainTuning.cleanApp(draft) == nil || listed(draft) || full)
                }
                .inRow()
            }
            if full { errorLine("Up to \(BrainTuning.maxApps) apps.") }
            Menu {
                ForEach(running.filter { !listed($0) }, id: \.self) { a in
                    Button(a) { add(a) }
                }
                Divider()
                Button("Other…") {
                    typing = true
                    fieldFocused = true
                }
            } label: {
                Label("Add App", systemImage: "plus")
            }
            .menuStyle(.borderlessButton)
            .tint(P.accentText)  // text, not a fill: readable on the dark grouped row
            .fixedSize()
            .disabled(full)
        } header: {
            Text("Never Touch")
        } footer: {
            footerLine("Hidden from screenshots. Never clicked or typed in.")
                .help("In every mode. Use the app's name (1Password) or its bundle ID (com.example.bank). "
                      + "Apps in the brain's config file stay on the list as well.")
        }
    }

    /// Running apps for the + menu (none in a snapshot).
    private var running: [String] { snapshot ? [] : AppState.shareableApps() }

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
        typing = false
        state.setBrainTuning(t)
    }

    private func remove(_ app: String) {
        var t = state.brainTuning
        t.neverTouch.removeAll { $0 == app }
        state.setBrainTuning(t)
    }
}
