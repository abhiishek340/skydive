import Foundation

/// skydive-agent's arguments after the command: `--key value`, `--key=value`,
/// bare flags and positional lines.
public struct AgentArgs: Sendable {
    public var positional: [String] = []
    public var options: [String: String] = [:]
    public var flags: Set<String> = []

    /// Options that never take a value.
    public static let flagNames: Set<String> = [
        "overlay", "drive-consent", "json", "no-capture", "help", "no-ax", "sheet", "in-app-frame", "full-display",
        "live", "speak", "rect", "queue-restore",
    ]

    public init(_ argv: [String]) {
        var i = 0
        while i < argv.count {
            let a = argv[i]
            if a.hasPrefix("--") {
                let key = String(a.dropFirst(2))
                if let eq = key.firstIndex(of: "=") {
                    options[String(key[..<eq])] = String(key[key.index(after: eq)...])
                } else if Self.flagNames.contains(key) {
                    flags.insert(key)
                } else if i + 1 < argv.count {
                    options[key] = argv[i + 1]
                    i += 1
                } else {
                    flags.insert(key)
                }
            } else {
                positional.append(a)
            }
            i += 1
        }
    }

    /// `--help` or `-h` after the command: print its usage and do nothing
    /// else. Before, every command ignored them: `connect --help` connected
    /// to the app's brain and streamed the whole screen to it. A value
    /// (`--text --help`) is not a request for help.
    public var wantsHelp: Bool { flags.contains("help") || options["help"] != nil || positional.contains("-h") }

    public var app: String? { options["app"] ?? options["target-app"] }
}
