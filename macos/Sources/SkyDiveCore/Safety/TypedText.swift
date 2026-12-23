import Foundation

/// Typed text never goes to disk: it may be a password the user asked SkyDive to
/// enter. The live popover still shows it while the task runs; history.json and
/// any other file SkyDive writes keep only a placeholder. The engine's run logs
/// apply the same rule (engine/skydive/system/telemetry.py).
public enum TypedText {
    public static let placeholder = "[typed text]"

    // The verb as the parser reads it as `type`: `type`, its alias `write`,
    // `type:`, `type:x`, `type("x")`, `type"x"`, and an element number
    // (`type #3 "..."`).
    private static let verb = #"(\b(?:type|write)(?:[ \t]*:[ \t]*|[ \t]*\([ \t]*|[ \t]+|(?=["'#]))(?:#\d+[ \t]*)?)"#

    // In prose: the argument, quoted or not. A quoted argument counts only
    // when its closing quote ends it (`type 'it's me` is unquoted text to the
    // parser); anything else hides the rest of the line. Prose that says
    // "type" or "write" loses its tail too, which errs on the safe side.
    private static let pattern = try! NSRegularExpression(
        pattern: verb + #"(?:"(?:[^"\\\n]|\\.)*"(?=[ \t);,]|$)|'(?:[^'\\\n]|\\.)*'(?=[ \t);,]|$)|[^\n]+)"#,
        options: [.caseInsensitive, .anchorsMatchLines])

    // A line the parser runs as a type command: all of it after the verb.
    private static let wholeTail = try! NSRegularExpression(pattern: verb + #"[^\n]+"#, options: [.caseInsensitive])

    /// `text` with the argument of every `type` command replaced by the
    /// placeholder, and the key of every press, hold or release that types a
    /// character by `keyPlaceholder` (`maskedKeys`).
    public static func masked(_ text: String) -> String {
        guard text.range(of: "type|write", options: [.regularExpression, .caseInsensitive]) != nil else { return maskedKeys(text) }
        return maskedKeys(text.split(separator: "\n", omittingEmptySubsequences: false).map { maskedLine(String($0)) }
            .joined(separator: "\n"))
    }

    // MARK: - Keys (S-16)

    public static let keyPlaceholder = "[key]"

    // Every spelling the parser runs as press, hold or release, and the key or
    // combo after it, in a command line or prose: `press a`, `press shift+b`,
    // `press shift + b`, `key: a`, `press cmd++`.
    private static let keyed = try! NSRegularExpression(
        pattern: #"(\b(?:press|hold|release|key|hotkey|keypress)\b[ \t]*[:(]?[ \t]*)((?:[^\s+]+|\+)(?:[ \t]*\+[ \t]*[^\s+]*)*)"#,
        options: [.caseInsensitive])

    /// Keys that put a character into a field: one-character key names and Space.
    public static let charKeys: Set<String> = Set(Keys.codes.keys.filter { $0.count == 1 }).union(["space"])

    /// `text` with the key of every press, hold or release that types a
    /// character (a character key or Space without Cmd or Control; any
    /// character key for a release, which names a key a hold typed) replaced
    /// by `keyPlaceholder`: a password typed one key at a time is typed text
    /// too. Return, Tab, Escape, arrows, modifiers and shortcuts (Cmd+V) stay
    /// readable; prose that names a key loses it, which errs on the safe side.
    /// Mirrors engine/skydive/system/telemetry.py `mask_keys`.
    public static func maskedKeys(_ text: String) -> String {
        guard text.range(of: "press|hold|release|key", options: [.regularExpression, .caseInsensitive]) != nil else { return text }
        var out = text
        let ns = text as NSString
        for m in keyed.matches(in: text, range: NSRange(location: 0, length: ns.length)).reversed() {
            let verb = ns.substring(with: m.range(at: 1)).trimmingCharacters(in: CharacterSet(charactersIn: " \t:(")).lowercased()
            guard entersText(verb: verb, token: ns.substring(with: m.range(at: 2))),
                  let r = Range(m.range(at: 2), in: out) else { continue }
            out.replaceSubrange(r, with: keyPlaceholder)
        }
        return out
    }

    static func entersText(verb: String, token: String) -> Bool {
        let wrappers = CharacterSet(charactersIn: "\"'`()")
        var trimmed = token
        while let last = trimmed.last, ".,;:!?)\"'`".contains(last) { trimmed.removeLast() }
        for t in [token, token.trimmingCharacters(in: wrappers), trimmed.trimmingCharacters(in: wrappers)] where !t.isEmpty {
            guard let keys = Keys.parseCombo(t) else { continue }
            let down = Set(keys.map { $0.hasPrefix("right") && $0 != "right" ? String($0.dropFirst(5)) : $0 })
            let shortcut = down.contains("cmd") || down.contains("control")
            if !down.isDisjoint(with: charKeys), verb == "release" || !shortcut { return true }
        }
        return false
    }

    /// Key names as a log may keep them (keys let go after a stop): a
    /// character key, which a `hold` typed, is `keyPlaceholder`.
    public static func maskedKeyNames(_ names: [String]) -> [String] {
        names.map { charKeys.contains($0) ? keyPlaceholder : $0 }
    }

    /// The parser decides what is typed: a line it reads as a type command
    /// (also one it refuses, say for being too long) never keeps its text.
    /// Its argument as the pattern finds it is hidden; when the parser's
    /// argument is one quoted span (`type "a" then "b"` types `a" then "b`),
    /// or the pattern left the text in place, all of the line after the verb.
    static func maskedLine(_ line: String) -> String {
        let range = NSRange(line.startIndex..., in: line)
        let masked = pattern.stringByReplacingMatches(in: line, range: range, withTemplate: "$1\"\(placeholder)\"")
        guard let parsed = CommandParser.parse(line), isTyping(parsed) else { return masked }
        guard let verbMatch = wholeTail.firstMatch(in: line, range: range),
              let verbEnd = Range(verbMatch.range(at: 1), in: line)?.upperBound
        else { return "type \"\(placeholder)\"" }
        var arg = line[verbEnd...].trimmingCharacters(in: .whitespaces)
        while let last = arg.last, last == ")" || last == ";" || last == "`" { arg.removeLast() }
        let oneQuotedSpan = arg.count >= 2 && (arg.first == "\"" || arg.first == "'") && arg.last == arg.first
        let leftText: Bool = {
            guard case .command(let c) = parsed.result else { return false }
            switch c {
            // A text holding the placeholder was masked before: masking is idempotent.
            case .type(let t), .typeElement(_, let t): return masked.contains(t) && !t.contains(placeholder)
            default: return false
            }
        }()
        guard oneQuotedSpan || leftText else { return masked }
        return wholeTail.stringByReplacingMatches(in: line, range: range, withTemplate: "$1\"\(placeholder)\"")
    }

    static func isTyping(_ p: ParsedLine) -> Bool {
        switch p.result {
        case .command(let c): return c.verb == "type"
        case .rejected:
            let raw = p.raw.lowercased()
            return raw.hasPrefix("type") || raw.hasPrefix("write")
        }
    }

    // The brain's count-only form for text it will not show, with its
    // marker: `type 7 characters (into a password field)`, `type #3 1
    // character (into a password field)`. Without the marker the line may be
    // typed text that starts like a count (`type 12 characters left`).
    private static let countOnly = try! NSRegularExpression(
        pattern: #"^type(?: #\d+)? \d+ characters?(?= \(into a password field\)(?: |$))"#)

    /// A confirmation summary as a log may keep it: the brain's count-only
    /// form (`type 7 characters (into a password field)`) holds no typed text
    /// and stays readable; anything else is `masked`, a count without the
    /// marker included.
    public static func maskedSummary(_ summary: String) -> String {
        let range = NSRange(summary.startIndex..., in: summary)
        guard let m = countOnly.firstMatch(in: summary, range: range), let end = Range(m.range, in: summary)?.upperBound
        else { return masked(summary) }
        return String(summary[..<end]) + masked(String(summary[end...]))
    }

    /// Whether `line` carries typed text that `masked` hides.
    public static func hidesText(_ line: String) -> Bool { masked(line) != line }
}
