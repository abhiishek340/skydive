import AppKit
import SkyDiveDesktop

/// Save Diagnostics (T10.3): the installed brain writes a redacted zip where
/// the user picks. Nothing is uploaded, and no Keychain key reaches the child.
enum Diagnostics {
    static let contents = "versions, the doctor report, permissions, the last 200 lines of the brain log and the last "
        + "run's timings. Keys are redacted and typed text is masked. Nothing is uploaded."

    /// The brain's arguments for a bundle at `path`, including the app's brain log.
    static func arguments(path: String, brainLog: String) -> [String] {
        ["doctor", "--bundle", path, "--brain-log", brainLog]
    }

    /// The environment for the child: the app's, without any API key.
    static func environment(_ base: [String: String]) -> [String: String] {
        base.filter { !$0.key.hasSuffix("_API_KEY") && !$0.key.hasSuffix("_TOKEN") }
    }

    @MainActor static func save() {
        let panel = NSSavePanel()
        panel.title = "Save Diagnostics"
        panel.message = "A zip for a bug report with " + contents
        let stamp = ISO8601DateFormatter().string(from: Date()).prefix(10)
        panel.nameFieldStringValue = "SkyDive diagnostics \(stamp).zip"
        panel.allowedContentTypes = [.zip]
        guard panel.runModal() == .OK, let url = panel.url else { return }
        guard let cmd = try? BrainProcess.tool(arguments(path: url.path, brainLog: BrainProcess.defaultLogURL.path)) else {
            alert("SkyDive's brain is not installed, so it cannot write the diagnostics.")
            return
        }
        DispatchQueue.global().async {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: cmd.executable)
            p.arguments = cmd.arguments
            p.environment = environment(ProcessInfo.processInfo.environment)
            p.standardOutput = FileHandle.nullDevice
            p.standardError = FileHandle.nullDevice
            p.standardInput = FileHandle.nullDevice
            let ok = (try? p.run()) != nil && { p.waitUntilExit(); return p.terminationStatus == 0 }()
            DispatchQueue.main.async {
                if ok { NSWorkspace.shared.activateFileViewerSelecting([url]) } else { alert("The diagnostics could not be written.") }
            }
        }
    }

    @MainActor static func alert(_ text: String) {
        let a = NSAlert()
        a.messageText = "Save Diagnostics"
        a.informativeText = text
        a.runModal()
    }
}
