import Foundation

/// `skydive://ask?text=...` links (T11.2, upstream #156): another app, a web
/// page or a Shortcut can fill SkyDive's request box. A link never runs
/// anything: the user reads the request and presses Return.
public enum AskLink {
    public static let scheme = "skydive"
    public static let maxCharacters = 500

    /// The request a link carries, or nil for anything else: another scheme
    /// or action, no text, more than 500 characters, a line break or other
    /// control characters.
    public static func request(from url: URL) -> String? {
        guard url.scheme?.lowercased() == scheme,
              (url.host ?? "").lowercased() == "ask",
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let raw = parts.queryItems?.first(where: { $0.name == "text" })?.value
        else { return nil }
        let text = raw.trimmingCharacters(in: .whitespaces)
        guard !text.isEmpty, text.count <= maxCharacters,
              !text.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) })
        else { return nil }
        return text
    }
}
