import SkyDiveCore
import SkyDiveDesktop
import SwiftUI
import UniformTypeIdentifiers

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
                let shown = NeverTouchApp(app, snapshot: snapshot)
                HStack(spacing: Theme.Space.s) {
                    Image(nsImage: shown.icon).resizable().frame(width: 16, height: 16)
                        .accessibilityHidden(true)
                    Text(shown.name).font(T.body).foregroundStyle(shown.found ? P.text : P.secondaryText)
                        .lineLimit(1).truncationMode(.middle)
                    Spacer()
                    IconButton("minus.circle", help: "Remove \(shown.name)") { remove(app) }
                        .inRow()  // the hit area stays 24 pt
                }
                .help(shown.bundleID ?? app)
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

/// A Never Touch entry as the list shows it: the app's own name and icon
/// when it is on this Mac, else what was typed with a plain app icon. The
/// bundle ID is only in the tooltip.
struct NeverTouchApp {
    let name: String
    let icon: NSImage
    let bundleID: String?
    /// The app was found on this Mac.
    let found: Bool

    init(_ entry: String, snapshot: Bool = false) {
        let url = snapshot ? nil : Self.url(for: entry)
        let bundle = url.flatMap(Bundle.init(url:))
        let display = url.map { FileManager.default.displayName(atPath: $0.path) }
        name = display.map { $0.hasSuffix(".app") ? String($0.dropLast(4)) : $0 } ?? entry
        icon = url.map { NSWorkspace.shared.icon(forFile: $0.path) } ?? NSWorkspace.shared.icon(for: .applicationBundle)
        bundleID = bundle?.bundleIdentifier ?? (Self.looksLikeBundleID(entry) ? entry : nil)
        found = url != nil || (snapshot && !Self.looksLikeBundleID(entry))  // a snapshot finds names only
    }

    static func looksLikeBundleID(_ s: String) -> Bool { s.contains(".") && !s.contains(" ") }

    /// The app's bundle: by bundle ID, else a running app or one in the
    /// Applications folders with that name.
    static func url(for entry: String) -> URL? {
        let ws = NSWorkspace.shared
        if looksLikeBundleID(entry), let url = ws.urlForApplication(withBundleIdentifier: entry) { return url }
        if let app = ws.runningApplications.first(where: { $0.localizedName?.caseInsensitiveCompare(entry) == .orderedSame }),
           let url = app.bundleURL {
            return url
        }
        let folders = ["/Applications", "/System/Applications", "/System/Applications/Utilities",
                       NSHomeDirectory() + "/Applications"]
        return folders.map { URL(fileURLWithPath: $0).appendingPathComponent(entry + ".app") }
            .first { FileManager.default.fileExists(atPath: $0.path) }
    }
}
