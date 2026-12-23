import Foundation

/// Brain settings the app can set besides the model (P-16, P-12): ask when
/// unsure (`act_min_confidence`), compaction (`context_tokens`, `compact_at`)
/// and never-touch apps (`never_touch`). They reach only the brain the app
/// starts: the numbers as `serve` flags, the never-touch apps on the brain's
/// stdin (`settingsLine`, P-31), never as arguments, which every process of
/// this user can read (`ps`). A brain someone else runs keeps its own config.
///
/// A nil number is not passed, so the brain's config file (or its default)
/// decides. Never-touch apps are added to the config file's list by the
/// brain: the app cannot remove an entry there.
public struct BrainTuning: Equatable, Sendable {
    /// Ask before acting on "this" or "that" resolved with less confidence; 0 = off.
    public var actMinConfidence: Double?
    /// The planner's context window in tokens; 0 = from the model's catalog.
    public var contextTokens: Int?
    /// The share of the window past which the prompt sheds history.
    public var compactAt: Double?
    /// App names or bundle ids never captured or touched.
    public var neverTouch: [String]

    public init(actMinConfidence: Double? = nil, contextTokens: Int? = nil, compactAt: Double? = nil,
                neverTouch: [String] = []) {
        self.actMinConfidence = actMinConfidence
        self.contextTokens = contextTokens
        self.compactAt = compactAt
        self.neverTouch = neverTouch
    }

    // MARK: - The brain's ranges (engine/skydive/system/config.py load_config)

    /// The brain's defaults, shown when the app leaves a value to the brain.
    public static let defaultActMinConfidence = 0.6
    public static let defaultCompactAt = 0.7
    /// Slider steps in the app; every value the brain accepts in between is valid.
    public static let step = 0.05
    /// The lowest compact_at the app's slider offers (the brain takes any value above 0).
    public static let lowestCompactAt = 0.05

    public static func validActMinConfidence(_ v: Double) -> Bool { v.isFinite && v >= 0 && v <= 1 }
    public static func validCompactAt(_ v: Double) -> Bool { v.isFinite && v > 0 && v <= 1 }
    public static func validContextTokens(_ v: Int) -> Bool { v >= 0 }

    /// Rounded to the slider's step, so 0.6000000000000001 is passed as 0.6.
    public static func rounded(_ v: Double) -> Double { ((v / step).rounded() * step * 100).rounded() / 100 }

    /// "128000", "128k", "1m", "200 000" or "128,000" -> tokens; nil for anything else.
    public static func parseTokens(_ text: String) -> Int? {
        var t = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        t.removeAll { $0 == " " || $0 == "," || $0 == "_" }
        var scale = 1
        if t.hasSuffix("k") { scale = 1_000; t.removeLast() } else if t.hasSuffix("m") { scale = 1_000_000; t.removeLast() }
        guard !t.isEmpty, t.allSatisfy(\.isASCII), let n = Int(t), validContextTokens(n) else { return nil }
        let (value, overflow) = n.multipliedReportingOverflow(by: scale)
        return overflow ? nil : value
    }

    // MARK: - Never-touch list

    /// The most entries the app passes, and the longest name.
    public static let maxApps = 100
    public static let maxAppLength = 200

    /// One app name or bundle id as the list stores it, or nil when it is not
    /// one: blank, too long, or holding a control character (a new line could
    /// never match an app).
    /// Its length counts Unicode scalars, as the brain counts characters.
    public static func cleanApp(_ name: String) -> String? {
        let t = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, t.unicodeScalars.count <= maxAppLength,
              !t.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else { return nil }
        return t
    }

    /// The list with `name` added at the end; unchanged when it is not a valid
    /// name, already listed (any case) or the list is full.
    public static func adding(_ name: String, to list: [String]) -> [String] {
        guard let app = cleanApp(name), list.count < maxApps,
              !list.contains(where: { $0.caseInsensitiveCompare(app) == .orderedSame }) else { return list }
        return list + [app]
    }

    /// Valid, distinct entries (any case), at most `maxApps`, in order.
    public static func cleanedApps(_ list: [String]) -> [String] {
        list.reduce(into: [String]()) { out, name in out = adding(name, to: out) }
    }

    // MARK: - serve flags and the stdin settings line

    /// Extra `serve` flags. Only valid values pass, and each is one
    /// `--flag=value` argument. Never-touch apps are not among them: they go
    /// down stdin (`settingsLine`).
    public var serveArguments: [String] {
        var out: [String] = []
        if let v = actMinConfidence, Self.validActMinConfidence(v) {
            out.append("--act-min-confidence=\(Self.number(v))")
        }
        if let v = contextTokens, Self.validContextTokens(v) {
            out.append("--context-tokens=\(v)")
        }
        if let v = compactAt, Self.validCompactAt(v) {
            out.append("--compact-at=\(Self.number(v))")
        }
        return out
    }

    /// The stdin line after the keys (P-31): `{"never_touch":[...]}` with the
    /// valid, distinct apps, for engine/skydive/gateway/auth.py
    /// `read_settings_line`. One line: JSON escapes any control character.
    /// Sent even when the list is empty, since the brain waits for it.
    public var settingsLine: String {
        let body: [String: [String]] = ["never_touch": Self.cleanedApps(neverTouch)]
        guard let data = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys, .withoutEscapingSlashes]),
              let text = String(data: data, encoding: .utf8) else { return Self.emptySettingsLine }
        return text
    }

    /// Settings > Privacy "Keep before and after pictures with receipts"
    /// (P-25) for the brain the app starts: always passed, on or off, so the
    /// switch decides whatever the brain's config file or environment says.
    /// Not secret (the never-touch apps are), so a `serve` flag like the
    /// numbers. It is a session setting in the app (AppState.receiptPictures):
    /// a change reaches the brain when the next session starts, which
    /// restarts the brain because its arguments changed.
    public static func receiptPicturesArgument(_ on: Bool) -> String {
        "--receipt-pictures=" + (on ? "on" : "off")
    }

    /// The settings line of a brain started with no app settings.
    public static let emptySettingsLine = #"{"never_touch":[]}"#

    /// A number as Python's float() reads it, whatever the Mac's locale ("0.6", never "0,6").
    static func number(_ v: Double) -> String {
        let r = (v * 1000).rounded() / 1000
        return r == r.rounded() ? String(Int(r)) : String(r)
    }

    // MARK: - Storage

    enum Key {
        static let actMinConfidence = "brainActMinConfidence"
        static let contextTokens = "brainContextTokens"
        static let compactAt = "brainCompactAt"
        static let neverTouch = "brainNeverTouch"
    }

    /// Reads the saved values; a value out of the brain's range is dropped.
    public static func load(from d: UserDefaults) -> BrainTuning {
        var t = BrainTuning()
        if let v = d.object(forKey: Key.actMinConfidence) as? Double, validActMinConfidence(v) { t.actMinConfidence = v }
        if let v = d.object(forKey: Key.contextTokens) as? Int, validContextTokens(v) { t.contextTokens = v }
        if let v = d.object(forKey: Key.compactAt) as? Double, validCompactAt(v) { t.compactAt = v }
        t.neverTouch = cleanedApps((d.object(forKey: Key.neverTouch) as? [String]) ?? [])
        return t
    }

    public func save(to d: UserDefaults) {
        func put(_ value: Any?, _ key: String) {
            if let value { d.set(value, forKey: key) } else { d.removeObject(forKey: key) }
        }
        put(actMinConfidence, Key.actMinConfidence)
        put(contextTokens, Key.contextTokens)
        put(compactAt, Key.compactAt)
        put(neverTouch.isEmpty ? nil : neverTouch, Key.neverTouch)
    }
}
