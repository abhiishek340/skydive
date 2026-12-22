import Foundation

/// Apps the user marked never touch (`session.created.never_touch`, T7.4):
/// names or bundle ids. Their windows are blacked out of every frame and any
/// input that would land on one is refused (`never_touch`). Matching is the
/// brain's (engine/skydive/policy/never_touch.py): a name matches an app name
/// that holds it as whole words ("Outlook" matches "Microsoft Outlook",
/// "Mail" does not match "Mailplane"); a bundle id matches only itself.
public struct NeverTouchList: Equatable, Sendable {
    public private(set) var entries: [String]
    private var ids: Set<String>
    private var names: [[String]]

    public init(_ entries: [String] = []) {
        self.entries = entries.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        ids = Set(self.entries.filter(Self.isBundleID).map { $0.lowercased() })
        names = self.entries.filter { !Self.isBundleID($0) }.map(Self.words).filter { !$0.isEmpty }
    }

    public var isEmpty: Bool { entries.isEmpty }

    /// The client error for the brain. It never names the app.
    public static let refusal = "never_touch: that would reach an app the user marked never touch"

    static func isBundleID(_ s: String) -> Bool {
        let t = s.trimmingCharacters(in: .whitespaces)
        return t.contains(".") && !t.contains(" ") && !t.lowercased().hasSuffix(".app")
    }

    /// Lowercased words, ".app" dropped: "1Password 8.app" -> ["1password", "8"].
    static func words(_ s: String) -> [String] {
        var t = s.lowercased().trimmingCharacters(in: .whitespaces)
        if t.hasSuffix(".app") { t.removeLast(4) }
        return t.split(whereSeparator: { !($0.isLetter || $0.isNumber || $0 == "_") }).map(String.init)
    }

    public func matches(name: String?, bundleID: String?) -> Bool {
        if isEmpty { return false }
        if let b = bundleID?.lowercased(), ids.contains(b) { return true }
        // A bundle id given where a name goes ("open com.example.bank").
        if let n = name?.trimmingCharacters(in: .whitespaces).lowercased(), ids.contains(n) { return true }
        guard let name else { return false }
        let have = Self.words(name)
        return names.contains { want in
            guard want.count <= have.count else { return false }
            return (0...(have.count - want.count)).contains { Array(have[$0..<$0 + want.count]) == want }
        }
    }
}

/// A running app as never-touch matching sees it.
public struct RunningAppInfo: Equatable, Sendable {
    public var name: String?
    public var bundleID: String?
    public init(name: String?, bundleID: String?) {
        self.name = name
        self.bundleID = bundleID
    }
}

extension NeverTouchList {
    public func matches(_ app: RunningAppInfo) -> Bool { matches(name: app.name, bundleID: app.bundleID) }
}
