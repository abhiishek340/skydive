import Foundation

/// Typed text never goes to disk: it may be a password the user asked SkyDive to
/// enter. The live popover still shows it while the task runs; history.json and
/// any other file SkyDive writes keep only a placeholder. The engine's run logs
/// apply the same rule (engine/skydive/system/telemetry.py).
public enum TypedText {
    public static let placeholder = "[typed text]"

    // The argument of a `type` command, quoted or not, also with an element
    // number (`type #3 "..."`). Prose that says "type" loses its tail too,
    // which errs on the safe side.
    private static let pattern = try! NSRegularExpression(
        pattern: #"(\btype\s*:?[ \t]+(?:#\d+[ \t]+)?)(?:"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?|[^\n"']+)"#,
        options: [.caseInsensitive])

    /// `text` with the argument of every `type` command replaced by the placeholder.
    public static func masked(_ text: String) -> String {
        let range = NSRange(text.startIndex..., in: text)
        return pattern.stringByReplacingMatches(in: text, range: range, withTemplate: "$1\"\(placeholder)\"")
    }

    /// Whether `line` carries typed text that `masked` hides.
    public static func hidesText(_ line: String) -> Bool { masked(line) != line }
}
