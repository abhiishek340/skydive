import Foundation
import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// The on-device speech models: asks the brain's `speech-model` command to
/// check, download or remove them, one at a time, and follows its output.
/// A model picked while the tool is busy is queued and downloads next.
/// The states live in `SpeechInstall` (SkyDiveCore), which is tested.
/// Used by Settings > Voice and by the Voice step of onboarding.
final class SpeechModels: ObservableObject {
    @Published private(set) var flow = SpeechInstall()
    @Published var available = true
    @Published var needsRuntime = false  // this brain has no local-stt extra: nothing to download into
    @Published private(set) var removing: String?  // the model being removed
    /// Remove asked for while a status check ran: it runs once the check ends.
    @Published private(set) var pendingRemoval: String?
    @Published private(set) var removalErrors: [String: String] = [:]  // why the last remove failed, by model
    /// Picked while another download, removal or check ran: it downloads next.
    @Published private(set) var queued: String?
    private var queuedDone: (() -> Void)?
    private var process: Process?
    /// The brain's command line for `speech-model ...`; a fake tool in tests.
    var tool: ([String]) throws -> (executable: String, arguments: [String]) = {
        let c = try BrainProcess.tool($0)
        return (c.executable, c.arguments)
    }

    init(preview: SpeechInstall? = nil, queued: String? = nil) {
        if let preview { flow = preview }
        self.queued = queued
    }

    func state(_ id: String) -> SpeechModelState { flow.state(id) }
    /// The model being downloaded or removed (or waiting to be removed).
    var working: String? { flow.working ?? removing ?? pendingRemoval }

    func refresh() {
        needsRuntime = false
        run(["status"]) { [weak self] line in
            if line == "unavailable" { self?.available = false }
            if line == "needs-runtime" { self?.needsRuntime = true }
            if LocalSpeechModel.status(line: line) != nil { self?.available = true; self?.flow.status(line: line) }
        } end: { _ in }
    }

    /// Downloads one model (only when the user picked it); `done` gets it
    /// once ready. While the tool is busy the model waits its turn; a later
    /// pick takes the queued one's place.
    func install(_ id: String, then done: @escaping () -> Void) {
        if process != nil || working != nil {
            guard id != working, state(id) != .ready else { return }
            queued = id
            queuedDone = done
            return
        }
        guard flow.begin(id) else { return }
        removalErrors[id] = nil
        run(["install", id]) { [weak self] line in
            self?.flow.install(line: line)
        } end: { [weak self] _ in
            if self?.flow.ended() == id { done() }
        }
    }

    /// Removes a downloaded model. During a status check it waits for the
    /// check (the picker has already left the model), never dropped.
    func remove(_ id: String) {
        guard working == nil else { return }
        if process != nil {
            pendingRemoval = id
            return
        }
        removing = id
        removalErrors[id] = nil
        var output: [String] = []
        run(["remove", id]) { output.append($0) } end: { [weak self] ok in
            self?.removing = nil
            if let why = SpeechModelState.removalError(succeeded: ok, output: output) {
                // Files may remain: show why, and re-read what is really on disk.
                self?.removalErrors[id] = why
                self?.refresh()
            } else {
                self?.flow.removed(id)
            }
        }
    }

    /// Forgets the queued download (the user picked Cloud or a ready model).
    func unqueue() {
        queued = nil
        queuedDone = nil
    }

    /// Stops the download or removal under way, and drops the queued one.
    func cancel() {
        unqueue()
        pendingRemoval = nil
        process?.terminate()
        process = nil
        removing = nil
        flow.cancel()
    }

    private func startQueued() {
        if process == nil, let id = pendingRemoval {  // before a queued download: it was asked for first
            pendingRemoval = nil
            return remove(id)
        }
        guard process == nil, let id = queued, let done = queuedDone else { return }
        unqueue()
        install(id, then: done)
    }

    /// Starts the tool and reads it off the main thread; `line` and `end`
    /// come on the main thread, and not at all once cancelled. The tool is
    /// launched before `process` is set, so Cancel never stops one that has
    /// not started (Process throws then).
    private func run(_ action: [String], line: @escaping (String) -> Void, end: @escaping (Bool) -> Void) {
        guard process == nil else { return }
        guard let cmd = try? tool(["speech-model"] + action) else {
            available = false
            return end(false)
        }
        let p = Process(), out = Pipe()
        p.executableURL = URL(fileURLWithPath: cmd.executable)
        p.arguments = cmd.arguments
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        p.standardInput = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return end(false) }
        process = p
        func onMain(_ f: @escaping () -> Void) {
            DispatchQueue.main.async { [weak self] in if self?.process === p { f() } }
        }
        DispatchQueue.global().async {
            var buffer = Data()
            while case let d = out.fileHandleForReading.availableData, !d.isEmpty {
                buffer.append(d)
                while let nl = buffer.firstIndex(of: 10) {
                    let text = String(decoding: buffer[..<nl], as: UTF8.self)
                    buffer.removeSubrange(...nl)
                    onMain { line(text) }
                }
            }
            p.waitUntilExit()
            let ok = p.terminationStatus == 0
            onMain { [weak self] in
                self?.process = nil
                end(ok)
                self?.startQueued()
            }
        }
    }
}

/// Settings > Voice > Speech to text: one picker row, Cloud then each
/// on-device model. Picking a model that is not downloaded downloads it
/// (one at a time; a pick made meanwhile waits its turn) and uses it once
/// ready; progress and Cancel show on a line under it meanwhile. Remove
/// Download is in the row's context menu. Embed it in a `Form` section.
struct SpeechModelPicker: View {
    @ObservedObject var state: AppState
    @ObservedObject var models: SpeechModels

    /// On-device models can run with this brain.
    var local: Bool { models.available && !models.needsRuntime }

    var body: some View {
        LabeledContent("Speech to text") {
            Picker("Speech to text", selection: selection) {
                Text("Cloud").tag("")
                if local {
                    Section("On This Mac") {
                        ForEach(LocalSpeechModel.all) { m in
                            Text(title(m)).tag(m.id).disabled(!choosable(m))
                        }
                    }
                }
            }
            .labelsHidden()
            .fixedSize()
            .frame(height: SettingsView.rowControl)  // as tall as the form's own picker rows
        }
        .help(LocalSpeechModel.named(selection.wrappedValue)?.note ?? "")
        .contextMenu {
            ForEach(LocalSpeechModel.all.filter { models.state($0.id) == .ready }) { m in
                Button("Remove \(m.name) Download") {
                    if state.speechModel == m.id { state.speechModel = "" }
                    models.remove(m.id)
                }
                .disabled(models.working != nil)
            }
        }
        if let d = downloading {
            // Its own line under the picker: the picker still shows the model in use.
            HStack(spacing: Theme.Space.s) {
                Text("Downloading \(d.model.name)… \(Int(d.progress * 100))%")
                    .font(T.secondary.monospacedDigit()).foregroundStyle(P.secondaryText)
                Spacer(minLength: Theme.Space.s)
                Button("Cancel") { models.cancel() }.inRow()
                    .accessibilityHint("Stops downloading \(d.model.name)")
            }
        }
        if let next = models.queued.flatMap(LocalSpeechModel.named) {
            footerLine("\(next.name) downloads next.")
        }
        ForEach(LocalSpeechModel.all) { m in
            if case .failed(let why) = models.state(m.id) { errorLine("\(m.name): \(why)") }
            if let why = models.removalErrors[m.id] { errorLine("\(m.name): \(why)") }
        }
    }

    /// The model being downloaded and how far along it is.
    var downloading: (model: LocalSpeechModel, progress: Double)? {
        for m in LocalSpeechModel.all { if case .downloading(let p) = models.state(m.id) { return (m, p) } }
        return nil
    }

    /// The menu item: the name, then what picking it does when it is not ready.
    func title(_ m: LocalSpeechModel) -> String {
        if models.queued == m.id { return "\(m.name) (Queued)" }
        switch models.state(m.id) {
        case .ready: return m.name
        case .missing, .failed: return "\(m.name) (Download \(m.size))"
        case .downloading: return "\(m.name) (Downloading…)"
        case .checking, .unavailable: return "\(m.name) (Checking…)"
        }
    }

    /// Ready, or downloadable (now, or after the download under way).
    func choosable(_ m: LocalSpeechModel) -> Bool {
        switch models.state(m.id) {
        case .ready, .missing, .failed: return true
        default: return false
        }
    }

    /// The model in use ("" is Cloud). Picking one that is not downloaded
    /// starts its download; the choice changes once it is ready.
    var selection: Binding<String> {
        Binding(get: {
            local && LocalSpeechModel.named(state.speechModel) != nil ? state.speechModel : ""
        }, set: { id in
            guard let m = LocalSpeechModel.named(id) else {
                models.unqueue()
                state.speechModel = ""
                return
            }
            switch models.state(m.id) {
            case .ready:
                models.unqueue()
                state.speechModel = m.id
            case .missing, .failed: models.install(m.id) { state.speechModel = m.id }
            default: break
            }
        })
    }
}
