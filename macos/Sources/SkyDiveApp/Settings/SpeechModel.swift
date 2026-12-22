import Foundation
import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// The on-device speech models: asks the brain's `speech-model` command to
/// check, download or remove them, one at a time, and follows its output.
/// The states live in `SpeechInstall` (SkyDiveCore), which is tested.
/// Used by Settings > Voice and by the Voice step of onboarding.
final class SpeechModels: ObservableObject {
    @Published private(set) var flow = SpeechInstall()
    @Published var available = true
    @Published var needsRuntime = false  // this brain has no local-stt extra: nothing to download into
    @Published private(set) var removing: String?  // the model being removed
    @Published private(set) var removalErrors: [String: String] = [:]  // why the last remove failed, by model
    private var process: Process?
    /// The brain's command line for `speech-model ...`; a fake tool in tests.
    var tool: ([String]) throws -> (executable: String, arguments: [String]) = {
        let c = try BrainProcess.tool($0)
        return (c.executable, c.arguments)
    }

    init(preview: SpeechInstall? = nil) {
        if let preview { flow = preview }
    }

    func state(_ id: String) -> SpeechModelState { flow.state(id) }
    /// The model being downloaded or removed.
    var working: String? { flow.working ?? removing }

    func refresh() {
        needsRuntime = false
        run(["status"]) { [weak self] line in
            if line == "unavailable" { self?.available = false }
            if line == "needs-runtime" { self?.needsRuntime = true }
            if LocalSpeechModel.status(line: line) != nil { self?.available = true; self?.flow.status(line: line) }
        } end: { _ in }
    }

    /// Downloads one model (only when the user picked it); `done` gets it once ready.
    func install(_ id: String, then done: @escaping () -> Void) {
        guard process == nil, flow.begin(id) else { return }
        removalErrors[id] = nil
        run(["install", id]) { [weak self] line in
            self?.flow.install(line: line)
        } end: { [weak self] _ in
            if self?.flow.ended() == id { done() }
        }
    }

    func remove(_ id: String) {
        guard process == nil, working == nil else { return }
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

    func cancel() {
        process?.terminate()
        process = nil
        removing = nil
        flow.cancel()
    }

    /// Runs the tool off the main thread; `line` and `end` come on it, and
    /// not at all once cancelled.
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
        process = p
        func onMain(_ f: @escaping () -> Void) {
            DispatchQueue.main.async { [weak self] in if self?.process === p { f() } }
        }
        DispatchQueue.global().async {
            var ok = false
            if (try? p.run()) != nil {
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
                ok = p.terminationStatus == 0
            }
            onMain { [weak self] in
                self?.process = nil
                end(ok)
            }
        }
    }
}

/// Settings > Voice > Speech to Text: Cloud, then each on-device model, as
/// rows (embed them in a `Form` section or a stack). Each row's trailing
/// control: In use, Use, Download, or progress with Cancel. Remove is in a
/// downloaded model's context menu. Onboarding can use the same list.
struct SpeechModelList: View {
    @ObservedObject var state: AppState
    @ObservedObject var models: SpeechModels

    var body: some View {
        row(name: "Cloud", detail: nil, inUse: state.speechModel.isEmpty) {
            Button("Use") { state.speechModel = "" }
        }
        if models.available && !models.needsRuntime {
            ForEach(LocalSpeechModel.all) { m in modelRow(m) }
        } else {
            Text("On-device speech needs the SkyDive app build.")
                .font(T.secondary).foregroundStyle(P.secondaryText)
                .help(models.needsRuntime
                      ? "This brain has no on-device speech. SkyDive.dmg includes it; from source (Python 3.12 or 3.13), run make app in the SkyDive folder."
                      : "Needs Python 3.12 or 3.13: install Python 3.13, delete the .venv folder in the SkyDive folder, then run make app.")
        }
    }

    func row<Trailing: View>(name: String, detail: String?, inUse: Bool, @ViewBuilder trailing: () -> Trailing) -> some View {
        HStack(spacing: Theme.Space.s) {
            Text(name)
            if let detail { Text(detail).font(T.secondary).foregroundStyle(P.secondaryText) }
            Spacer(minLength: Theme.Space.s)
            if inUse {
                Label("In Use", systemImage: "checkmark").font(T.secondary).foregroundStyle(P.successText)
            } else {
                trailing()
            }
        }
    }

    @ViewBuilder func modelRow(_ m: LocalSpeechModel) -> some View {
        let s = models.state(m.id)
        row(name: m.name, detail: m.size, inUse: s == .ready && state.speechModel == m.id) {
            switch s {
            case .checking, .unavailable:
                ProgressView().controlSize(.small)
            case .missing, .failed:
                Button("Download") { models.install(m.id) { state.speechModel = m.id } }
                    .disabled(models.working != nil)
            case .downloading(let p):
                ProgressView(value: p).frame(width: 80).accessibilityLabel("Downloading \(m.name)")
                Text("\(Int(p * 100))%").font(T.mono.monospacedDigit()).foregroundStyle(P.secondaryText)
                Button("Cancel") { models.cancel() }
            case .ready:
                Button("Use") { state.speechModel = m.id }
            }
        }
        .help(m.note)
        .contextMenu {
            if s == .ready {
                Button("Remove Download") {
                    if state.speechModel == m.id { state.speechModel = "" }
                    models.remove(m.id)
                }
                .disabled(models.working != nil)
            }
        }
        if case .failed(let why) = s { errorLine(why) }
        if let why = models.removalErrors[m.id] { errorLine(why) }
    }
}
