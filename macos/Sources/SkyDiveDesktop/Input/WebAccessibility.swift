import AppKit
import ApplicationServices
import SkyDiveCore

/// What the element walk (`AXSearch.walk`) reads from a node: the
/// Accessibility API in the app (`AXNode`), plain values in tests.
protocol AXReadable {
    var role: String { get }
    var subrole: String { get }
    var title: String { get }
    var label: String { get }
    var identifier: String { get }
    var placeholder: String { get }
    var help: String { get }
    var value: String? { get }
    var frame: CGRect? { get }
    var children: [Self] { get }
    var parent: Self? { get }
    var titleElement: Self? { get }
    func same(_ other: Self) -> Bool
}

extension AXNode: AXReadable {
    func same(_ other: AXNode) -> Bool { CFEqual(element, other.element) }
}

/// Chromium-based browsers (Chrome, Edge, Brave, Arc) and Electron apps
/// (Slack, VS Code, Cursor) build the accessibility tree of their web
/// content only when an assistive app asks for it. Until then a page is one
/// opaque AXWebArea: the element table has no "Search Amazon" field, the
/// model can only click pixels, and on a page that keeps changing those
/// clicks fail as `stale_target`.
///
/// SkyDive asks with `AXManualAccessibility = true` on the app element,
/// the attribute Chromium and Electron provide for this. Not with
/// `AXEnhancedUserInterface`, which VoiceOver sets and which Chromium also
/// honours: it has side effects in some apps (window moves and resizes
/// animate, window managers misplace windows), so it is only a fallback,
/// for an app that embeds Chromium and does not take AXManualAccessibility.
/// Other apps build their tree anyway and are never given it.
///
/// Once per process instance (pid plus start time); never for a
/// never-touch app. After asking, the caller waits `settle` before it reads
/// the tree, so Chromium has a moment to build it; that wait is the
/// caller's to schedule, off the main thread.
public final class WebAccessibility: @unchecked Sendable {
    public static let shared = WebAccessibility()

    public static let manualAttribute = "AXManualAccessibility"
    public static let enhancedAttribute = "AXEnhancedUserInterface"
    /// How long after the first ask a tree read waits (seconds): Chromium
    /// builds a page's tree in a few hundred milliseconds.
    public static let settle: TimeInterval = 0.5
    /// An app too busy to answer (`cannotComplete`) is asked again after
    /// this long, at most `maxTries` times in all.
    static let retryAfter: TimeInterval = 2
    static let maxTries = 3

    /// Sets a boolean attribute to true on the app element of `pid`.
    let setTrue: (_ pid: pid_t, _ attribute: String) -> AXError
    /// Whether the app embeds Chromium (the fallback's only users).
    let embedsChromium: (_ pid: pid_t) -> Bool
    /// The process instance under `pid`, so a reused pid is asked again.
    let identity: (_ pid: pid_t) -> ProcessIdentity?
    let now: () -> TimeInterval

    struct Asked {
        var identity: ProcessIdentity?
        var at: TimeInterval
        var tries: Int
        var done: Bool  // a definite answer: never asked again
        var woke: Bool  // an attribute was set: reads wait `settle`
    }
    private let lock = NSLock()
    private var asked: [pid_t: Asked] = [:]
    /// Every attribute set, in order, for tests and logs.
    public private(set) var sets: [(pid: pid_t, attribute: String, result: AXError)] = []

    init(setTrue: @escaping (pid_t, String) -> AXError = WebAccessibility.setTrueOnApp,
         embedsChromium: @escaping (pid_t) -> Bool = WebAccessibility.appEmbedsChromium,
         identity: @escaping (pid_t) -> ProcessIdentity? = ProcessIdentity.of,
         now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
        self.setTrue = setTrue
        self.embedsChromium = embedsChromium
        self.identity = identity
        self.now = now
    }

    /// Ask the app to build its web content's tree, once per process, and
    /// return how long the caller should still wait before reading it (0
    /// when nothing was set, or the settle time has passed). Thread-safe;
    /// may block on the app for up to the AX messaging timeout, so call it
    /// off the main thread.
    @discardableResult
    public func wake(pid: pid_t, name: String?, bundleID: String?, neverTouch: NeverTouchList) -> TimeInterval {
        guard pid > 0, pid != ProcessInfo.processInfo.processIdentifier,
              !neverTouch.matches(name: name, bundleID: bundleID) else { return 0 }
        let id = identity(pid)
        lock.lock()
        defer { lock.unlock() }
        let t = now()
        var a = Asked(identity: id, at: t, tries: 0, done: false, woke: false)
        if let before = asked[pid], before.identity == id {
            let again = !before.done && before.tries < Self.maxTries && t - before.at >= Self.retryAfter
            if !again { return before.woke ? max(0, before.at + Self.settle - t) : 0 }
            a.tries = before.tries
        }
        switch ask(pid) {
        case .woke: (a.done, a.woke) = (true, true)
        case .nothingToDo: a.done = true
        case .busy: break
        case .notAllowed:
            asked[pid] = nil  // Accessibility is off: ask again once it is on
            return 0
        }
        a.tries += 1
        asked[pid] = a
        return a.woke ? Self.settle : 0
    }

    /// Whether `pid` has been asked (tests, logs).
    public func wasAsked(_ pid: pid_t) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return asked[pid] != nil
    }

    enum Answer { case woke, nothingToDo, busy, notAllowed }

    /// Set the attribute (and, for an app that embeds Chromium and does not
    /// take it, the fallback). Called with `lock` held.
    private func ask(_ pid: pid_t) -> Answer {
        func answer(_ e: AXError) -> Answer? {
            switch e {
            case .success: return .woke
            case .cannotComplete: return .busy  // busy or hung: ask again later
            case .apiDisabled: return .notAllowed
            default: return nil
            }
        }
        let manual = setTrue(pid, Self.manualAttribute)
        sets.append((pid, Self.manualAttribute, manual))
        if let a = answer(manual) { return a }
        guard embedsChromium(pid) else { return .nothingToDo }  // not Chromium: its tree is there already
        let enhanced = setTrue(pid, Self.enhancedAttribute)
        sets.append((pid, Self.enhancedAttribute, enhanced))
        return answer(enhanced) ?? .nothingToDo
    }

    static func setTrueOnApp(_ pid: pid_t, _ attribute: String) -> AXError {
        AXUIElementSetAttributeValue(AXNode.application(pid: pid).element, attribute as CFString, kCFBooleanTrue)
    }

    static func appEmbedsChromium(_ pid: pid_t) -> Bool {
        guard let url = NSRunningApplication(processIdentifier: pid)?.bundleURL else { return false }
        return embedsChromium(bundle: url)
    }

    /// Whether an app bundle carries a Chromium framework: Chrome, Edge,
    /// Brave, Electron and CEF frameworks all ship chrome_100_percent.pak.
    /// Reads file names only.
    static func embedsChromium(bundle: URL, fileManager: FileManager = .default) -> Bool {
        let dir = bundle.appendingPathComponent("Contents/Frameworks")
        guard let names = try? fileManager.contentsOfDirectory(atPath: dir.path) else { return false }
        return names.prefix(200).contains { name in
            name.hasSuffix(".framework")
                && fileManager.fileExists(atPath: dir.appendingPathComponent(name).appendingPathComponent("Resources/chrome_100_percent.pak").path)
        }
    }
}
