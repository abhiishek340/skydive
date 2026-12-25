import AppKit
import ApplicationServices
import Carbon
import Foundation
import SkyDiveCore

/// What happened when one command ran.
public struct ExecOutcome: Sendable {
    public var ok: Bool
    public var error: String?
    /// How it was done: "ax-press", "ax-focus", "ax-insert", "ax-value", "ax-confirm", "pid-events",
    /// "hid-events", "dry-run", "virtual", "noop".
    public var via: String
    /// Session-clock time when the OS event (or AX call) was issued.
    public var postedAt: Double?
    /// AX read-back and other facts for `computer.command.results.observed`.
    public var observed: [String: String]
    /// The OS events this command maps to (always filled, also in dry-run).
    public var planned: [OSEvent]
    /// Global point the companion should fly to, if any.
    public var cursor: CGPoint?
    /// For the user only (client log, pill), never sent to the brain: may
    /// name other apps, e.g. "Blocked by Slack".
    public var localNote: String?
    /// `point #N`: the element's frame now (global points), for the overlay.
    /// Local only, never sent.
    public var area: CGRect?

    public init(ok: Bool, error: String? = nil, via: String, postedAt: Double? = nil, observed: [String: String] = [:],
                planned: [OSEvent] = [], cursor: CGPoint? = nil)
    {
        self.ok = ok
        self.error = error
        self.via = via
        self.postedAt = postedAt
        self.observed = observed
        self.planned = planned
        self.cursor = cursor
    }

    public var observedJSON: JSONValue {
        var o: [String: JSONValue] = ["via": .string(via)]
        for (k, v) in observed { o[k] = .string(v) }
        return .object(o)
    }
}

/// Runs parsed commands in one of three modes.
///
/// * dry-run: plans OS events, posts nothing.
/// * background: AX first (press, focus, insert text, confirm), else
///   `CGEventPostToPid` to the target app; the real pointer never moves.
/// * drive: real `CGEventPost` to the HID stream (moves the pointer).
///
/// Tracks held keys and buttons and releases them on stop, NACK or crash.
/// Every posted event carries `SkyDive.eventTag`.
public final class Executor {
    public var mode: InputMode
    /// App name or bundle id to aim background input at; nil = the app under the point.
    public var targetApp: String?
    public let poster: EventPoster
    public let clock: SessionClock
    /// Changed only on the queue that runs commands. The main thread (and the
    /// input tap) read it too, for the takeover check and client state, so
    /// every read and write goes through a lock: a reader never waits for a
    /// running command, and never sees a half-written value (B-M4).
    public private(set) var held: HeldState {
        get { heldLock.withLock { _held } }
        set { heldLock.withLock { _held = newValue } }
    }
    private var _held = HeldState()
    private let heldLock = NSLock()
    /// Where the last posted pointer event went, and where the held mouse
    /// button went down (global points). A stop lets go there, not over
    /// whatever the pointer was dragged onto.
    var lastPoint: CGPoint?
    public private(set) var pressedAt: CGPoint?
    /// Our own pid, never targeted.
    let ownPID = ProcessInfo.processInfo.processIdentifier
    /// Where the last pid-targeted command went (keyboard follows the last click).
    public private(set) var lastPID: pid_t?
    /// Background mode tries AX before events. Off = always CGEventPostToPid.
    public var preferAX = true
    /// OS events actually posted (not planned), for proofs and tests.
    public private(set) var postedCount = 0
    /// Element focused by the last background click, used by `type`.
    var lastFocused: AXNode?
    /// Only the next command can use a verified background Cmd+A.
    private(set) var selectedAll: SelectedAll?
    /// Apps the user marked never touch (session.created, T7.4): input that
    /// would land on one is refused with `never_touch`, in every acting mode.
    public var neverTouch = NeverTouchList()
    /// Asks Chromium-based apps for their web content's tree (shared with
    /// the session's table reads, so each process is asked once).
    public var webAccessibility = WebAccessibility.shared
    /// Whether to ask at all: only with Accessibility on. Tests replace it.
    public var wakesWebContent: () -> Bool = { AXPermission.trusted }
    /// The app that takes a pointer event at a global point: the owner of the
    /// topmost visible window there (any layer: a floating panel counts).
    /// Replaceable in tests.
    public lazy var appAt: (CGPoint) -> RunningAppInfo? = { [unowned self] p in
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return nil
        }
        let own = OwnWindows.snapshot()
        for w in info {
            guard let b = w[kCGWindowBounds as String] as? [String: CGFloat],
                  let pid = (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value else { continue }
            if let a = (w[kCGWindowAlpha as String] as? NSNumber)?.doubleValue, a <= 0 { continue }
            if pid == self.ownPID, let n = (w[kCGWindowNumber as String] as? NSNumber)?.intValue, own.clickThrough.contains(n) { continue }
            let r = CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0)
            if r.contains(p) { return self.appOf(pid) }
        }
        return nil
    }
    /// Name and bundle id of a running process. Replaceable in tests.
    public var appOf: (pid_t) -> RunningAppInfo? = { pid in
        NSRunningApplication(processIdentifier: pid).map { RunningAppInfo(name: $0.localizedName, bundleID: $0.bundleIdentifier) }
    }

    /// Whether a HID pointer event at a global point would land on one of
    /// SkyDive's own windows (the popover, Settings, the overlay pill or
    /// drawings where they take clicks). The agent must never press its own
    /// controls, Allow above all. Replaceable in tests.
    public lazy var ownWindowAt: (CGPoint) -> Bool = { [unowned self] p in
        let own = OwnWindows.snapshot()
        if own.takingClicks.contains(where: { $0.contains(p) }) { return true }
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return false
        }
        for w in info {
            guard let b = w[kCGWindowBounds as String] as? [String: CGFloat],
                  let pid = (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value else { continue }
            if let a = (w[kCGWindowAlpha as String] as? NSNumber)?.doubleValue, a <= 0 { continue }
            if pid == self.ownPID, let n = (w[kCGWindowNumber as String] as? NSNumber)?.intValue, own.clickThrough.contains(n) { continue }
            let r = CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0)
            if r.contains(p) { return pid == self.ownPID }  // the topmost window there decides
        }
        return false
    }

    /// The client error when a Drive pointer press, release or scroll would
    /// land on SkyDive's own window. Background posts to the target app's
    /// process (see `ownProcessRefusal` for when that is SkyDive); dry run
    /// and Guide post nothing.
    static let ownWindowRefusal = "own_window: that point is on SkyDive's own window, not the app"
    /// The same code when keys, a Background action or `open` would reach
    /// SkyDive itself: its popover or ask field could take text that looks
    /// typed by the user.
    static let ownAppRefusal = "own_window: that would reach SkyDive itself, not the app"

    /// Whether a process is SkyDive itself. Replaceable in tests.
    public lazy var isOwnProcess: (pid_t) -> Bool = { [unowned self] pid in pid == self.ownPID }

    /// Whether an app bundle path is SkyDive itself: this bundle, the same
    /// bundle id, or a running copy whose process is ours. Replaceable in tests.
    public lazy var isOwnApp: (String) -> Bool = { [unowned self] path in
        let url = URL(fileURLWithPath: path).standardizedFileURL
        if url == Bundle.main.bundleURL.standardizedFileURL { return true }
        if let mine = Bundle.main.bundleIdentifier, Bundle(url: url)?.bundleIdentifier == mine { return true }
        return self.runningPID(path).map(self.isOwnProcess) ?? false
    }

    /// Why `planned` may not run because it would reach SkyDive's own
    /// process, or nil. Drive: keys while SkyDive is frontmost (the popover
    /// can stay key after the user clicks Allow). Background: keys, a press
    /// or a scroll aimed at SkyDive's process. Key releases always go, so a
    /// held key can be let go.
    func ownProcessRefusal(_ planned: [OSEvent], cursor: CGPoint?) -> String? {
        switch mode {
        case .drive:
            guard planned.contains(where: { $0.kind == .keyDown || $0.kind == .unicode }) else { return nil }
            if let pid = frontmostPID(), isOwnProcess(pid) { return Self.ownAppRefusal }
        case .background:
            let acts: Set<OSEvent.Kind> = [.keyDown, .unicode, .mouseDown, .scroll]
            guard planned.contains(where: { acts.contains($0.kind) }) else { return nil }
            if let pid = targetPID(at: cursor), isOwnProcess(pid) { return Self.ownAppRefusal }
        case .dryRun, .guide:
            break
        }
        return nil
    }

    func ownWindowRefusal(_ planned: [OSEvent]) -> String? {
        guard mode == .drive else { return nil }
        for e in planned where e.kind == .mouseDown || e.kind == .mouseUp || e.kind == .scroll {
            guard let x = e.x, let y = e.y else { continue }
            if ownWindowAt(CGPoint(x: x, y: y)) { return Self.ownWindowRefusal }
        }
        return nil
    }

    /// Whether `app` is on the user's never-touch list.
    func isNeverTouch(_ app: RunningAppInfo?) -> Bool {
        guard !neverTouch.isEmpty, let app else { return false }
        return neverTouch.matches(app)
    }

    /// Why `planned` may not run because it would reach a never-touch app, or
    /// nil: a press, release or scroll at a point over one of its windows
    /// (Background also checks the process the events are aimed at), or keys
    /// while one is where keys land. A release without a point always runs,
    /// so a held button can be let go; a plain move only hovers.
    func neverTouchRefusal(_ planned: [OSEvent]) -> String? {
        guard !neverTouch.isEmpty, mode == .drive || mode == .background else { return nil }
        let barred = isNeverTouch
        for e in planned where e.kind == .mouseDown || e.kind == .scroll || e.kind == .mouseUp {
            guard let x = e.x, let y = e.y else { continue }
            let p = CGPoint(x: x, y: y)
            if barred(appAt(p)) { return NeverTouchList.refusal }
            if mode == .background, let pid = targetPID(at: p), barred(appOf(pid)) { return NeverTouchList.refusal }
        }
        if planned.contains(where: { $0.isKeyboard }) {
            let pid = mode == .drive ? frontmostPID() : targetPID(at: lastPoint)
            if let pid, barred(appOf(pid)) { return NeverTouchList.refusal }
        }
        return nil
    }

    /// Drive mode with a target app refuses clicks that would land on another
    /// app's window. Sessions set this from the capture mode: on in Private
    /// mode, off when the whole screen is shared (the agent may act on any window).
    public var restrictClicksToTarget = true
    /// Drive mode with a target app: every on-screen window that can take the
    /// click now, front to back, marked when the target owns it; nil when the
    /// target is not running. Replaceable in tests.
    public lazy var windowStack: () -> [StackedWindow]? = { [unowned self] in
        guard let name = self.targetApp, let pid = Apps.find(name)?.processIdentifier else { return nil }
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return []
        }
        let own = OwnWindows.snapshot()
        return Self.clickStack(info, target: pid, own: self.ownPID, ownClickThrough: own.clickThrough, ownTakingClicks: own.takingClicks)
    }

    /// The windows a HID click can land on, front to back, from
    /// CGWindowListCopyWindowInfo rows (already front to back, all layers):
    /// floating panels, banners, the Dock, menus and popovers count like any
    /// window, so another app's on top of the target blocks the point. Rows
    /// with alpha 0 are dropped. SkyDive's own windows are dropped only when
    /// they ignore mouse events (`ownClickThrough`, by window number), and
    /// the parts of those that still take clicks (`ownTakingClicks`, Quartz
    /// global points) go on top as blocking.
    static func clickStack(_ info: [[String: Any]], target pid: pid_t, own: pid_t,
                           ownClickThrough: Set<Int>, ownTakingClicks: [CGRect]) -> [StackedWindow] {
        var out = ownTakingClicks.map {
            StackedWindow(x: Double($0.minX), y: Double($0.minY), w: Double($0.width), h: Double($0.height), isTarget: false, owner: "SkyDive")
        }
        for w in info {
            guard let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { continue }
            if let a = (w[kCGWindowAlpha as String] as? NSNumber)?.doubleValue, a <= 0 { continue }
            let owner = (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value
            if owner == own, let n = (w[kCGWindowNumber as String] as? NSNumber)?.intValue, ownClickThrough.contains(n) { continue }
            out.append(StackedWindow(x: Double(b["X"] ?? 0), y: Double(b["Y"] ?? 0), w: Double(b["Width"] ?? 0), h: Double(b["Height"] ?? 0),
                                     isTarget: owner == pid && owner != own, owner: w[kCGWindowOwnerName as String] as? String))
        }
        return out
    }
    /// The `off_target_window` error line for the brain, plus a note for the
    /// user only. Another app's name never goes to the brain or a model: the
    /// error says just "blocked by another app's window", and the owner's name
    /// (kCGWindowOwnerName; "Window Server" for the menu bar) goes into the
    /// local note for the client log and the pill.
    static func offTarget(app: String, blocker: StackedWindow?) -> (error: String, localNote: String?) {
        guard let blocker else {
            return ("off_target_window: that point is not on a visible part of \(app)'s windows (a gap or the border "
                + "around them); aim inside a visible part of the app", nil)
        }
        let name = blocker.owner.flatMap { $0.isEmpty ? nil : $0 }
        return ("off_target_window: blocked by another app's window", name.map { "Blocked by \($0)" } ?? "Blocked by another window")
    }

    /// The real pointer (Quartz points), where a press without a point lands.
    public var pointerLocation: () -> (x: Double, y: Double) = {
        let p = CGEvent(source: nil)?.location ?? .zero
        return (Double(p.x), Double(p.y))
    }

    /// The frontmost app's pid: where drive-mode key events land.
    public var frontmostPID: () -> pid_t? = { Apps.frontmost?.processIdentifier }
    /// A missing Private capture is different from sharing the whole screen.
    enum DriveKeyboardTarget: Equatable {
        case unrestricted
        case captured(ProcessIdentity?)
    }
    var driveKeyboardTarget: DriveKeyboardTarget = .unrestricted
    /// The process Private Drive sent its last keys to: releases go there too.
    private(set) var keyboardPID: pid_t?
    var processIdentity: (pid_t) -> ProcessIdentity? = ProcessIdentity.of

    /// How long drive mode waits for the target to come forward after a click.
    public var frontmostWait: Double = 0.5
    /// How long `axType` polls `AXValue` after an AX write returns success, so
    /// asynchronous AX trees (Chromium/Electron `contenteditable`) settle before
    /// falling back to key events (which would otherwise insert a duplicate copy).
    public var axTypeSettleTimeout: Double = 0.2
    var axTypeSleep: (useconds_t) -> Void = { usleep($0) }

    // MARK: - Password fields (S-16)

    /// The role and subrole of an element typed text could reach.
    public struct FocusedRole: Equatable, Sendable {
        public var role: String
        public var subrole: String
        public init(role: String, subrole: String) {
            self.role = role
            self.subrole = subrole
        }
        public var isSecure: Bool { AXSearch.isSecure(role: role, subrole: subrole) }
    }

    /// The elements a `type` line could reach, read right before typing: in
    /// app `pid` its focused element and the field the last Background click
    /// focused (`axType` falls back to it); with no pid (Drive, whose keys go
    /// to the app in front) the system-wide focused element. Read only by an
    /// executor whose poster reaches the OS: with a test poster nothing has
    /// focus, so no test depends on the machine it runs on. Replaceable in tests.
    public lazy var focusedForTyping: (pid_t?) -> [FocusedRole] = { [unowned self] pid in
        guard self.poster is CGEventPoster else { return [] }
        let nodes: [AXNode]
        if let pid {
            nodes = [AXNode.application(pid: pid).focused, self.lastFocused].compactMap { $0 }.filter { $0.pid == pid }
        } else {
            nodes = [AXNode.systemWide.focused].compactMap { $0 }
        }
        return nodes.map { FocusedRole(role: $0.role, subrole: $0.subrole) }
    }

    /// Whether some app turned on secure keyboard input: a password field
    /// has focus in the app in front (web views included, which the AX read
    /// can miss), or Terminal's Secure Keyboard Entry is on. Drive only: its
    /// keys go to the app in front. Like `focusedForTyping`, read only with
    /// a poster that reaches the OS. Replaceable in tests.
    public lazy var secureEventInput: () -> Bool = { [unowned self] in
        self.poster is CGEventPoster && IsSecureEventInputEnabled()
    }

    /// The refusal of a `type` line into a password field the brain did not
    /// mark `secure_ok`. It never carries the text.
    static let secureFieldRefusal = "secure_field: the focused field is a password field; nothing was typed"

    /// Whether `cmd` puts text into the focused field (S-16): typed text, or
    /// a `press` or key `hold` of a character key or Space without Cmd or
    /// Control (Shift and Option still type), or a paste (Cmd+V, Control+V),
    /// counting the keys already `held`. Return, Tab, Escape, arrows, a lone
    /// modifier and other shortcuts do not. Mirrors gate.py `types_into_field`.
    static func entersText(_ cmd: Command, held: HeldState) -> Bool {
        let own: [String]
        switch cmd {
        case .type: return true
        case .press(let keys): own = keys
        case .hold(let key): own = [key]
        default: return false
        }
        let unsided = { (k: String) -> String in k.hasPrefix("right") && k != "right" ? String(k.dropFirst(5)) : k }
        let mine = Set(own.map(unsided))
        let down = mine.union(held.keys.map(unsided))
        let shortcut = down.contains("cmd") || down.contains("control")
        if shortcut { return down.contains("v") }  // a paste: the clipboard may hold a password
        return !mine.isDisjoint(with: TypedText.charKeys)  // gate.py `CHAR_KEYS`
    }

    /// Why typed text may not go to the focused element now, or nil: it is
    /// a password field (or, in Drive, secure keyboard input is on) and the
    /// brain did not say the user confirmed typing into one (`secureOK`).
    /// `pid`: the app Background types into; nil for Drive.
    func secureTypingRefusal(pid: pid_t?, secureOK: Bool) -> String? {
        if secureOK { return nil }
        if pid == nil, secureEventInput() { return Self.secureFieldRefusal }
        return focusedForTyping(pid).contains(where: \.isSecure) ? Self.secureFieldRefusal : nil
    }

    public init(mode: InputMode, targetApp: String? = nil, poster: EventPoster? = nil, clock: SessionClock = SessionClock()) {
        self.mode = mode
        self.targetApp = targetApp
        // Dry-run and Guide never get a poster that can reach the OS.
        self.poster = poster ?? (mode == .dryRun || mode == .guide ? RecordingPoster() : CGEventPoster())
        self.clock = clock
    }

    public var inputBackend: String {
        switch mode {
        case .dryRun, .guide: return "none"
        case .background: return "ax+pid"
        case .drive: return "cgevent"
        }
    }

    /// Guide mode's refusal, for every command that is not guide-safe.
    public static let guideRefusal = "guide_mode: Guide never acts; point, circle or say instead"

    // MARK: - Target resolution

    public func targetPID(at point: CGPoint?) -> pid_t? {
        if let name = targetApp {
            return Apps.find(name)?.processIdentifier
        }
        if let p = point, let pid = Apps.pidAt(p, excluding: [ownPID]) { return pid }
        if let last = lastPID { return last }
        if let f = Apps.frontmost?.processIdentifier, f != ownPID { return f }
        return nil
    }

    // MARK: - Execute

    /// `front`: the brain marked this `open` as one the user asked for
    /// directly; it comes forward in Background too (see `open`).
    /// `secureOK`: the brain's gate let this `type` line, or this press or
    /// hold of a key that types or pastes, into a password field
    /// (`secure_ok`); without it typing into one is refused (S-16).
    /// `sameTab`: an `open` of a web link after the task already opened one;
    /// it goes to that link's tab when the client can tell which it is (`open`).
    public func execute(_ cmd: Command, mapping: Mapping?, front: Bool = false, secureOK: Bool = false,
                        sameTab: Bool = false) -> ExecOutcome {
        // Points and ink: the overlay draws them, in every mode. The session
        // runs these on the main thread, so they read and write no executor
        // state (held input, the pending Cmd+A) that a command still running
        // on the input queue may be changing; they plan no input either.
        if cmd.isShow {
            if cmd.element != nil {  // only executeElement acts on table ids
                return ExecOutcome(ok: false, error: "bad_command: element commands need an element table", via: "none")
            }
            let cursor: CGPoint? = cmd.point.flatMap { p in
                mapping.map { m in let g = m.toGlobal(Double(p.x), Double(p.y)); return CGPoint(x: g.x, y: g.y) }
            }
            return ExecOutcome(ok: true, via: "overlay", postedAt: clock.now(), cursor: cursor)
        }
        let selection = selectedAll
        selectedAll = nil
        // Guide never acts: refused before planning, so nothing is posted or held.
        if mode == .guide && !cmd.isGuideSafe {
            return ExecOutcome(ok: false, error: Self.guideRefusal, via: "none")
        }
        if cmd.element != nil {  // only executeElement acts on table ids
            return ExecOutcome(ok: false, error: "bad_command: element commands need an element table", via: "none")
        }
        if case .open(let name) = cmd { return open(name, front: front, sameTab: sameTab) }
        // The picture travels with the wire command; the session calls copyPicture.
        if case .copyRegion = cmd { return copyPicture(nil) }
        var planHeld = held
        let planned: [OSEvent]
        do {
            planned = try EventPlanner.plan(cmd, mapping: mapping, held: &planHeld)
        } catch {
            return ExecOutcome(ok: false, error: "no_frame_mapping", via: "none")
        }
        let cursor: CGPoint? = cmd.point.flatMap { p in
            mapping.map { m in let g = m.toGlobal(Double(p.x), Double(p.y)); return CGPoint(x: g.x, y: g.y) }
        }
        if let why = neverTouchRefusal(planned) ?? ownWindowRefusal(planned) ?? ownProcessRefusal(planned, cursor: cursor) {
            return ExecOutcome(ok: false, error: why, via: "none", planned: planned, cursor: cursor)
        }
        switch mode {
        case .guide:
            // Only guide-safe commands get here, and they plan no input
            // (a wait plans a sleep, which the session runs off this queue).
            return ExecOutcome(ok: true, via: "noop", postedAt: clock.now(), cursor: cursor)
        case .dryRun:
            held = planHeld
            for e in planned { try? poster.post(e, to: .system) }
            return ExecOutcome(ok: true, via: cmd.isMutating || cursor != nil ? "dry-run" : "noop", postedAt: clock.now(),
                               planned: planned, cursor: cursor)
        case .drive:
            // Checked last, right before the keys go out (S-16): typed text,
            // and keys that type a character or paste.
            if Self.entersText(cmd, held: held), let why = secureTypingRefusal(pid: nil, secureOK: secureOK) {
                return ExecOutcome(ok: false, error: why, via: "none")
            }
            // A release without a point (`release_mouse`) always goes through.
            if targetApp != nil, restrictClicksToTarget, planned.contains(where: { $0.kind == .mouseDown || $0.kind == .scroll || ($0.kind == .mouseUp && $0.x != nil) }) {
                // HID events land on the frontmost window under the point:
                // refuse any where that is not the target app's.
                guard let stack = windowStack() else {
                    return ExecOutcome(ok: false, error: "no_target_app", via: "none", planned: planned, cursor: cursor)
                }
                if let off = CaptureSource.offTarget(planned, stack: stack, pointer: pointerLocation()) {
                    let msg = Self.offTarget(app: targetApp ?? "the target app", blocker: off.blocker)
                    var out = ExecOutcome(ok: false, error: msg.error, via: "none", planned: planned, cursor: cursor)
                    out.localNote = msg.localNote
                    return out
                }
            }
            let t = clock.now()
            do {
                try postAll(planned, to: .system)
            } catch {
                return ExecOutcome(ok: false, error: "\(error)", via: "hid-events", planned: planned, cursor: cursor)
            }
            return ExecOutcome(ok: true, via: planned.isEmpty ? "noop" : "hid-events", postedAt: t, planned: planned, cursor: cursor)
        case .background:
            return background(cmd, planned: planned, planHeld: planHeld, cursor: cursor, selection: selection, secureOK: secureOK)
        }
    }

    func postAll(_ evs: [OSEvent], to target: PostTarget) throws {
        do {
            for e in evs {
                var to = target
                // A HID shortcut can lose focus between its modifier and key,
                // and long text is several events. Never block releases: the
                // catch below must also be able to unwind a partial chord.
                if target == .system, mode == .drive, e.isKeyboard, case .captured(let bound) = driveKeyboardTarget {
                    if e.kind == .keyDown || e.kind == .unicode {
                        guard let bound, bound.pid != ownPID, frontmostPID() == bound.pid,
                              ProcessIdentity.stillBound(bound, current: processIdentity(bound.pid))
                        else { throw PostError.offTargetApp }
                    }
                    // The check above and the post cannot be atomic: the user
                    // can switch apps in between. So in Private Drive, keys go
                    // to the shared app's process, never to whichever app is in
                    // front, and a focus change can only make the check fail
                    // next time, not misdeliver this key. Flags travel on each
                    // event (CGEventPoster.tag), so chords work the same.
                    if let bound {
                        to = .process(bound.pid)
                        keyboardPID = bound.pid
                    }
                } else if mode == .drive, e.isKeyboard, to == .system {
                    keyboardPID = nil  // these keys are the system's: so are their releases
                }
                // B-M7: the user stopped while this command was held up (a
                // slow accessibility call): post nothing more but releases.
                if e.kind != .keyUp, e.kind != .mouseUp, !isCurrent() { throw PostError.stopped }
                try poster.post(e, to: to)
                if e.kind != .sleep { postedCount += 1 }
                let at = e.x.flatMap { x in e.y.map { CGPoint(x: x, y: $0) } }
                // Track only events actually posted, including partial chords and drags.
                switch e.kind {
                case .keyDown:
                    if let key = e.key, !held.keys.contains(key) { held.keys.append(key) }
                case .keyUp: held.keys.removeAll { $0 == e.key }
                case .mouseDown:
                    held.button = e.button
                    pressedAt = at ?? lastPoint  // `hold mouse` goes down where the last move left the pointer
                case .mouseUp:
                    held.button = nil
                    pressedAt = nil
                default: break
                }
                if let at { lastPoint = at }
            }
        } catch {
            releaseAll()
            throw error
        }
    }

    func background(_ cmd: Command, planned: [OSEvent], planHeld: HeldState, cursor: CGPoint?, selection: SelectedAll?,
                    secureOK: Bool = false) -> ExecOutcome {
        func fail(_ why: String) -> ExecOutcome { ExecOutcome(ok: false, error: why, via: "none", planned: planned, cursor: cursor) }

        switch cmd {
        case .say, .done, .note, .taskAdd, .taskActivate, .taskDone:
            return ExecOutcome(ok: true, via: "noop", postedAt: clock.now(), planned: planned)
        case .wait(let ms):
            usleep(useconds_t(max(0, ms)) * 1000)
            return ExecOutcome(ok: true, via: "noop", postedAt: clock.now(), planned: planned)
        case .inspect:
            // A read is no input, but what it returns (labels, values) would
            // leave a never-touch app all the same: refused like input.
            if let p = cursor, isNeverTouch(appAt(p)) { return fail(NeverTouchList.refusal) }
            guard let p = cursor, let pid = targetPID(at: p) else { return fail("no_target_app") }
            if isNeverTouch(appOf(pid)) { return fail(NeverTouchList.refusal) }
            let node = AXNode.application(pid: pid).element(at: p)
            return ExecOutcome(ok: true, via: "ax-read", postedAt: clock.now(), observed: node?.summary ?? [:], planned: planned, cursor: cursor)
        default:
            break
        }

        guard let pid = targetPID(at: cursor) else { return fail("no_target_app") }
        if !held.isEmpty && lastPID != pid {
            releaseAll()
            return fail("target_changed")
        }
        lastPID = pid
        // Chromium and Electron expose a page's fields to AX only once asked
        // (WebAccessibility): ask once per process, so hit tests find the
        // page's search field, not one opaque web area. Never a never-touch app.
        if preferAX, wakesWebContent() {
            let a = appOf(pid)
            webAccessibility.wake(pid: pid, name: a?.name, bundleID: a?.bundleID, neverTouch: neverTouch)
        }
        // Before AX or keys: both reach the target's focused field (S-16).
        if Self.entersText(cmd, held: held), let why = secureTypingRefusal(pid: pid, secureOK: secureOK) {
            return ExecOutcome(ok: false, error: why, via: "none")
        }
        if let selection, case .type(let text) = cmd {
            return replaceSelection(selection, text: text, pid: pid, requested: nil, planned: planned)
        }
        let app = AXNode.application(pid: pid)

        // AX first.
        switch Self.axFirst(preferAX: preferAX, held: held) ? cmd : .wait(ms: 0) {
        case .click(_, _, let button, let count) where button == .left && count == 1:
            if let p = cursor, let hit = app.elementOrDeepest(at: p) {
                if let out = axClick(hit, planned: planned, cursor: p) { return out }
            }
        case .type(let text):
            if let out = axType(text, app: app, planned: planned) { return out }
        case .press(let keys) where Self.isSelectAll(keys, held: planHeld):
            if let node = app.focused, node.pid == pid, node.isText, !node.isSecure {
                guard let process = ProcessIdentity.of(pid) else { return fail("stale_target") }
                return selectAll(field: AXTextField(node), pid: pid, planned: planned) { requested in
                    guard ProcessIdentity.stillBound(process, current: ProcessIdentity.of(pid)),
                          let focused = app.focused, focused.pid == pid, CFEqual(focused.element, node.element),
                          focused.isText, !focused.isSecure, focused.enabled else { return false }
                    return requested.map { CFEqual($0.element, focused.element) } ?? true
                }
            }
        case .press(let keys) where keys.count == 1:
            if let out = axPress(keys[0], app: app, planned: planned) { return out }
        default:
            break
        }

        // Fallback: events to the process; the real pointer stays put.
        let t = clock.now()
        do {
            try postAll(planned, to: .process(pid))
        } catch {
            return fail("\(error)")
        }
        if planned.contains(where: { $0.kind == .keyDown || $0.kind == .unicode }) { lastProcessKeysAt = uptime() }
        var observed: [String: String] = ["pid": String(pid)]
        if let f = app.focused { observed.merge(f.summary.mapValues { $0 }, uniquingKeysWith: { a, _ in a }) }
        return ExecOutcome(ok: true, via: planned.isEmpty ? "noop" : "pid-events", postedAt: t, observed: observed, planned: planned, cursor: cursor)
    }

    /// Whether background mode tries AX before events. Never while a key is
    /// held (`hold shift`): the held modifier makes a click a shift- or
    /// cmd-click and typing a chord, and only events carry it; an AX press or
    /// insert would drop it and act as a plain click or plain text.
    static func axFirst(preferAX: Bool, held: HeldState) -> Bool { preferAX && held.keys.isEmpty }

    /// Press a button-like element, or focus a text element.
    func axClick(_ hit: AXNode, planned: [OSEvent], cursor: CGPoint) -> ExecOutcome? {
        var node: AXNode? = hit
        for _ in 0..<4 {
            guard let n = node else { break }
            if n.isText {
                let t = clock.now()
                guard axSet(n, kAXFocusedAttribute, kCFBooleanTrue) else { return nil }
                lastFocused = n
                var obs = n.summary
                obs["focused"] = String(AXNode.application(pid: n.pid).focused.map { CFEqual($0.element, n.element) } ?? false)
                return ExecOutcome(ok: true, via: "ax-focus", postedAt: t, observed: obs, planned: planned, cursor: cursor)
            }
            if AXNode.pressRoles.contains(n.role), n.actions.contains(kAXPressAction) {
                let t = clock.now()
                guard axPerform(n, kAXPressAction) else { return nil }
                return ExecOutcome(ok: true, via: "ax-press", postedAt: t, observed: n.summary, planned: planned, cursor: cursor)
            }
            node = n.parent
        }
        return nil
    }

    /// Testable seam for `axType`: wraps the AX attributes of one focused text field.
    struct AXTextField {
        var isSecure: Bool
        var readValue: () -> String?
        var isSettable: (String) -> Bool
        var set: (String, String) -> Bool
        var summary: () -> [String: String]
        var readRange: () -> NSRange? = { nil }
        var setRange: (NSRange) -> Bool = { _ in false }
        /// The field holds more than plain text (headings, paragraphs, lists,
        /// links): a rich-text editor. Setting its whole value would flatten it.
        var holdsStructure: () -> Bool = { false }
        /// The field is part of a web page (Chromium or WebKit). Text events
        /// posted to the process do not reach the page's editor; plain key
        /// events (Escape, Shift) do.
        var inWebContent = false
        /// The process that owns the field: where the key-up after typing in
        /// a web page goes. 0 (tests) sends none.
        var pid: pid_t = 0

        init(_ node: AXNode) {
            pid = node.pid
            isSecure = node.isSecure
            holdsStructure = { node.children.contains { $0.role != (kAXStaticTextRole as String) } }
            inWebContent = node.attr("AXEditableAncestor") != nil
            readValue = { node.value }
            isSettable = { node.isSettable($0) }
            set = { node.set($0, $1 as CFString) }
            summary = { node.summary }
            readRange = {
                guard let raw = node.attr(kAXSelectedTextRangeAttribute), CFGetTypeID(raw) == AXValueGetTypeID() else { return nil }
                var r = CFRange()
                guard AXValueGetValue(raw as! AXValue, .cfRange, &r) else { return nil }
                return NSRange(location: r.location, length: r.length)
            }
            setRange = { range in
                var r = CFRange(location: range.location, length: range.length)
                guard let value = AXValueCreate(.cfRange, &r) else { return false }
                return node.set(kAXSelectedTextRangeAttribute, value)
            }
        }

        init(isSecure: Bool = false, readValue: @escaping () -> String?, isSettable: @escaping (String) -> Bool,
             set: @escaping (String, String) -> Bool, summary: @escaping () -> [String: String] = { ["role": "AXTextArea"] })
        {
            self.isSecure = isSecure
            self.readValue = readValue
            self.isSettable = isSettable
            self.set = set
            self.summary = summary
        }
    }

    struct SelectedAll {
        let pid: pid_t
        let field: AXTextField
        let matchesFocus: (AXNode?) -> Bool
        let range: NSRange
        let valueHash: Int  // detect edits without retaining the field's text
    }

    static func isSelectAll(_ keys: [String], held: HeldState) -> Bool {
        held.isEmpty && keys.count == 2 && keys.contains("a") && (keys.contains("cmd") || keys.contains("rightcmd"))
    }

    /// A background app can ignore posted shortcuts. Verify the selection
    /// in the field before acknowledging Cmd+A.
    func selectAll(field: AXTextField, pid: pid_t, planned: [OSEvent], matchesFocus: @escaping (AXNode?) -> Bool) -> ExecOutcome {
        selectedAll = nil
        let t = clock.now()
        guard !field.isSecure, matchesFocus(nil), let value = field.readValue() else {
            return ExecOutcome(ok: false, error: "stale_target", via: "none")
        }
        let range = NSRange(location: 0, length: value.utf16.count)
        // Chromium applies the selection a moment after accepting it: one
        // read straight after the set still showed the caret (seen live).
        guard field.isSettable(kAXSelectedTextRangeAttribute), isCurrent(), field.setRange(range),
              waitForAXRange(field, range) else {
            return ExecOutcome(ok: false, error: "selection_unverified", via: "none")
        }
        selectedAll = SelectedAll(pid: pid, field: field, matchesFocus: matchesFocus, range: range, valueHash: value.hashValue)
        return ExecOutcome(ok: true, via: "ax-select-all", postedAt: t, planned: planned)
    }

    /// Refocusing can collapse the selection. Replace in place and check the
    /// whole result, even when the original text already matched.
    func replaceSelection(_ selection: SelectedAll, text: String, pid: pid_t, requested: AXNode?, planned: [OSEvent]) -> ExecOutcome {
        let field = selection.field
        guard mode == .background, preferAX, held.isEmpty, selection.pid == pid, selection.matchesFocus(requested),
              let value = field.readValue(), value.utf16.count == selection.range.length,
              value.hashValue == selection.valueHash, field.readRange() == selection.range else {
            return ExecOutcome(ok: false, error: "stale_target", via: "none")
        }
        let t = clock.now()
        let expected = Self.normalizeAXText(text)
        guard let attribute = [kAXSelectedTextAttribute, kAXValueAttribute].first(where: field.isSettable),
              isCurrent(), field.set(attribute, text), waitForAXValue(field, matching: { Self.normalizeAXText($0) == expected }) != nil else {
            // An ambiguous write must never be retried as an append.
            return ExecOutcome(ok: false, error: "replacement_unverified", via: "none")
        }
        return ExecOutcome(ok: true, via: attribute == kAXSelectedTextAttribute ? "ax-insert" : "ax-value",
                           postedAt: t, observed: field.summary(), planned: planned)
    }

    static func normalizeAXText(_ s: String) -> String {
        s.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .replacingOccurrences(of: "\u{00A0}", with: " ")
    }

    static func occurrenceCount(of needle: String, in haystack: String) -> Int {
        guard !needle.isEmpty else { return 0 }
        var count = 0
        var start = haystack.startIndex
        while let range = haystack.range(of: needle, range: start..<haystack.endIndex) {
            count += 1
            start = range.upperBound
        }
        return count
    }

    /// True when `after` reflects inserting `text` into `before`, allowing
    /// editor normalization (e.g. Electron/Chromium `contenteditable` reporting
    /// `"\n"` when empty and `text + "\n"` after insert, or NBSP spaces).
    static func didAXInsert(_ text: String, before: String, after: String, requireCountIncrease: Bool) -> Bool {
        let normText = normalizeAXText(text)
        guard !normText.isEmpty else { return false }
        let normBefore = normalizeAXText(before)
        let normAfter = normalizeAXText(after)
        guard normAfter != normBefore, normAfter.contains(normText) else { return false }
        if requireCountIncrease && normBefore.contains(normText) {
            return occurrenceCount(of: normText, in: normAfter) > occurrenceCount(of: normText, in: normBefore)
        }
        return true
    }

    func waitForAXInsert(_ text: String, before: String, field: AXTextField, requireCountIncrease: Bool) -> String? {
        waitForAXValue(field) { Self.didAXInsert(text, before: before, after: $0, requireCountIncrease: requireCountIncrease) }
    }

    func waitForAXRange(_ field: AXTextField, _ range: NSRange) -> Bool {
        let maxPolls = max(0, Int((axTypeSettleTimeout * 1000 / 10).rounded()))
        for attempt in 0...maxPolls {
            if field.readRange() == range { return true }
            if attempt < maxPolls { axTypeSleep(10_000) }
        }
        return false
    }

    func waitForAXValue(_ field: AXTextField, matching accept: (String) -> Bool) -> String? {
        let stepUs: useconds_t = 10_000  // 10 ms
        let maxPolls = max(0, Int((axTypeSettleTimeout * 1000 / 10).rounded()))
        for attempt in 0...maxPolls {
            if let after = field.readValue(), accept(after) { return after }
            if attempt < maxPolls { axTypeSleep(stepUs) }
        }
        return nil
    }

    /// When the last key events to a process went out (system uptime), or 0.
    var lastProcessKeysAt: TimeInterval = 0
    var uptime: () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }
    /// How long after keys to a process its fields' values are not trusted yet.
    static let keysSettle: TimeInterval = 0.5

    /// The field's value to type after. Keys posted to a process are handled
    /// later, on its own queue, so right after a Return the field may still
    /// show the text that Return submits: typing the next line on top of that
    /// read made one to-do item of two ("call the bankwater plants", seen
    /// live, the text sent 10 ms after the Return). Soon after keys, the value
    /// counts once two reads 50 ms apart agree, within about 300 ms.
    func settledValue(_ field: AXTextField) -> String {
        var value = field.readValue() ?? ""
        guard uptime() - lastProcessKeysAt < Self.keysSettle else { return value }
        for _ in 0..<6 {
            axTypeSleep(50_000)
            let next = field.readValue() ?? ""
            if next == value { break }
            value = next
        }
        return value
    }

    /// How long `type #N` waits for the field it focused to report focus.
    static let focusLandTimeout: TimeInterval = 0.3

    func waitUntilFocused(_ node: AXNode, in app: AXNode) {
        let steps = Int(Self.focusLandTimeout / 0.03)
        for _ in 0..<steps {
            if let f = app.focused, CFEqual(f.element, node.element) { return }
            axTypeSleep(30_000)
        }
    }

    /// `type #N`'s insert: into the listed field itself when it is a text
    /// field, never into whichever field the app reports focused (which can
    /// still be the one before); else as `axType(_:app:)`.
    func axType(_ text: String, into node: AXNode, app: AXNode) -> ExecOutcome? {
        guard node.isText, node.pid == app.pid else { return axType(text, app: app, planned: []) }
        return axType(text, field: AXTextField(node), planned: [])
    }

    /// Insert text into the focused text element of the app.
    func axType(_ text: String, app: AXNode, planned: [OSEvent]) -> ExecOutcome? {
        let candidates = [app.focused, lastFocused].compactMap { $0 }.filter { $0.isText && $0.pid == app.pid }
        guard let node = candidates.first else { return nil }
        return axType(text, field: AXTextField(node), planned: planned)
    }

    func axType(_ text: String, field: AXTextField, planned: [OSEvent]) -> ExecOutcome? {
        guard !text.isEmpty else { return nil }
        let before = field.isSecure ? "" : settledValue(field)
        let t = clock.now()
        // 1) Replace the selection (inserts at the caret, like typing).
        if field.isSettable(kAXSelectedTextAttribute), isCurrent(), field.set(kAXSelectedTextAttribute, text) {
            if field.isSecure {
                announceTyping(in: field)
                return ExecOutcome(ok: true, via: "ax-insert", postedAt: t, observed: field.summary(), planned: planned)
            }
            if let after = waitForAXInsert(text, before: before, field: field, requireCountIncrease: false) {
                announceTyping(in: field)
                var obs = field.summary()
                obs["value"] = field.inWebContent && field.pid > 0 ? settledValue(field) : after
                return ExecOutcome(ok: true, via: "ax-insert", postedAt: t, observed: obs, planned: planned)
            }
        }
        // 2) Set the whole value. Never over a rich-text editor that already
        // holds text: the value is its plain text, so setting it flattened a
        // page's headings and lists into lines and put the text at the end,
        // not at the caret (seen live). There, a web page's editor refuses
        // (key events do not reach it either), and an app's gets key events.
        let empty = before.isEmpty || before == "\n" || before == "\r\n"
        if !empty, field.holdsStructure() {
            return field.inWebContent ? ExecOutcome(ok: false, error: "rich_text_unreachable", via: "none") : nil
        }
        // Empty Chromium/Electron `contenteditable`
        // fields report `"\n"` as their empty-block sentinel; drop it so we do
        // not prepend a stray leading newline/space before the dictated text.
        let nextValue = (before == "\n" || before == "\r\n") && !text.hasPrefix("\n") ? text : before + text
        if field.isSettable(kAXValueAttribute), isCurrent(), field.set(kAXValueAttribute, nextValue) {
            if field.isSecure {
                announceTyping(in: field)
                return ExecOutcome(ok: true, via: "ax-value", postedAt: clock.now(), observed: field.summary(), planned: planned)
            }
            if let after = waitForAXInsert(text, before: before, field: field, requireCountIncrease: true) {
                announceTyping(in: field)
                var obs = field.summary()
                obs["value"] = field.inWebContent && field.pid > 0 ? settledValue(field) : after
                return ExecOutcome(ok: true, via: "ax-value", postedAt: clock.now(), observed: obs, planned: planned)
            }
        }
        return nil
    }

    /// After text went into a web page's field through accessibility, one
    /// Shift press (down and up) to the page's process. The page saw `input`
    /// and `change` but no key, and some widgets read typed text only on a key
    /// up: a date picker kept no date and wiped the field when its calendar
    /// closed (seen live: the field read right until the next click, so the
    /// model typed the date again and again). Shift never edits the text or
    /// moves the caret, unlike End or an arrow. Best effort: a failed post
    /// leaves the text as typed.
    func announceTyping(in field: AXTextField) {
        guard field.inWebContent, field.pid > 0, isCurrent() else { return }
        var none = HeldState()
        guard let keys = try? EventPlanner.plan(.press(keys: ["shift"]), mapping: nil, held: &none) else { return }
        try? postAll(keys, to: .process(field.pid))
        lastProcessKeysAt = uptime()  // the page may reformat the text on that key: read it settled
    }

    /// Return confirms and Escape cancels the focused element when it supports it.
    func axPress(_ key: String, app: AXNode, planned: [OSEvent]) -> ExecOutcome? {
        guard let f = app.focused else { return nil }
        let action: String
        switch key {
        case "return": action = kAXConfirmAction
        case "escape": action = kAXCancelAction
        default: return nil
        }
        guard f.actions.contains(action) else { return nil }
        let t = clock.now()
        guard axPerform(f, action) else { return nil }
        return ExecOutcome(ok: true, via: "ax-confirm", postedAt: t, observed: f.summary, planned: planned)
    }

    // MARK: - open "name"

    /// Name -> app or folder on this Mac (OpenTarget: an app before a
    /// same-named folder), else any running app by name or bundle id.
    /// Replaceable in tests.
    public var resolveOpen: (String) -> OpenTarget? = { name in
        let fm = FileManager.default
        let isFolder: (String) -> Bool = { p in
            var dir: ObjCBool = false
            return fm.fileExists(atPath: p, isDirectory: &dir) && dir.boolValue && !NSWorkspace.shared.isFilePackage(atPath: p)
        }
        // Only apps with a Dock icon: helpers ("Google Chrome Helper") would make "chrome" ambiguous.
        let running = NSWorkspace.shared.runningApplications.compactMap { app -> OpenTarget.RunningApp? in
            guard app.activationPolicy == .regular, let url = app.bundleURL else { return nil }
            let names = [app.bundleIdentifier, app.localizedName, app.executableURL?.lastPathComponent]
            return OpenTarget.RunningApp(path: url.path, names: names.compactMap { $0 })
        }
        let bundleNames: (String) -> [String] = { path in
            let info = Bundle(path: path)?.infoDictionary ?? [:]
            return ["CFBundleDisplayName", "CFBundleName"].compactMap { info[$0] as? String }
        }
        if let t = OpenTarget.resolve(name, home: fm.homeDirectoryForCurrentUser.path, isFolder: isFolder,
                                      list: { (try? fm.contentsOfDirectory(atPath: $0)) ?? [] },
                                      running: running, bundleNames: bundleNames) {
            return t
        }
        if !name.hasPrefix("/"), !name.hasPrefix("~"), let url = Apps.find(name)?.bundleURL { return .app(path: url.path) }
        return nil
    }

    /// Opens the app (NSWorkspace) or the folder (in Finder). `activate`:
    /// bring it forward (drive); background opens without taking focus.
    /// Returns an error string or nil. Replaceable in tests.
    public var performOpen: (OpenTarget, Bool) -> String? = { target, activate in
        let ws = NSWorkspace.shared
        let cfg = NSWorkspace.OpenConfiguration()
        cfg.activates = activate
        let done = DispatchSemaphore(value: 0)
        var failed = false
        switch target {
        case .link(let url, let browser):
            if let browser {
                ws.open([url], withApplicationAt: browser, configuration: cfg) { _, e in
                    failed = e != nil
                    done.signal()
                }
            } else {
                ws.open(url, configuration: cfg) { _, e in
                    failed = e != nil
                    done.signal()
                }
            }
        case .app(let path):
            ws.openApplication(at: URL(fileURLWithPath: path), configuration: cfg) { _, e in
                failed = e != nil
                done.signal()
            }
        case .folder(let path):
            // Finder, never the folder's default handler: a folder only ever shows in Finder.
            guard let finder = ws.urlForApplication(withBundleIdentifier: "com.apple.finder") else { return "open_failed" }
            ws.open([URL(fileURLWithPath: path, isDirectory: true)], withApplicationAt: finder, configuration: cfg) { _, e in
                failed = e != nil
                done.signal()
            }
        }
        if done.wait(timeout: .now() + 5) == .timedOut { return "open_timeout" }
        return failed ? "open_failed" : nil
    }

    /// The browser process the last web link opened in, or nil: a later
    /// `same_tab` link to that same process goes to its tab in front.
    public internal(set) var linkTabPID: pid_t?

    static func isWebLink(_ url: URL) -> Bool { ["http", "https"].contains(url.scheme?.lowercased() ?? "") }

    /// The process a `same_tab` link may go to in place, or nil to open a new
    /// tab as usual: a web link, no key held (a held Shift would change the
    /// keys below), and the browser it opens in is the very process the
    /// task's earlier link went to.
    func sameTabPID(_ url: URL, browser: URL?) -> pid_t? {
        guard Self.isWebLink(url), held.isEmpty, let last = linkTabPID,
              let handler = browser ?? defaultHandler(url), let pid = runningPID(handler.path), pid == last
        else { return nil }
        return pid
    }

    /// Goes to `url` in the browser's tab in front, all to the process so the
    /// real pointer and the user's front app stay put: Cmd+L, then the
    /// address bar's value set through accessibility, then Forward Delete,
    /// then Return. Typed text did not work: the address bar autocompletes
    /// between the 20-character chunks a `type` is sent in, and the page
    /// loaded was a search for a mangled address (seen live). Setting the
    /// value still lets Chrome append a selected suggestion ("/wiki/Boulder"
    /// read back as "/wiki/Boulder,_Colorado"): Forward Delete drops it, and
    /// the value is read back before Return. `activate`: bring the browser
    /// forward first, as an open would. Error string or nil; on an error
    /// `open` opens a new tab instead. Replaceable in tests.
    public lazy var performSameTab: (pid_t, URL, Bool) -> String? = { [unowned self] pid, url, activate in
        if activate { NSRunningApplication(processIdentifier: pid)?.activate() }
        let address = url.absoluteString
        var keys = HeldState()
        func press(_ k: [String]) throws {
            try self.postAll(EventPlanner.plan(.press(keys: k), mapping: nil, held: &keys), to: .process(pid))
        }
        do {
            try press(["cmd", "l"])
            // The address bar takes focus: a text field, never a password field.
            var field: AXNode?
            for _ in 0..<10 {
                usleep(50_000)
                if let f = AXNode.application(pid: pid).focused, f.pid == pid, f.isText, !f.isSecure {
                    field = f
                    break
                }
            }
            guard let field else { return "no address bar took focus" }
            guard field.set(kAXValueAttribute, address as CFString) else { return "the address was not set" }
            usleep(100_000)
            try press(["forwarddelete"])
            usleep(100_000)
            guard field.value == address else {
                try press(["escape"])  // the address bar shows the page's own address again
                return "the address was not set"
            }
            try press(["return"])
        } catch {
            return "open_failed"
        }
        return nil
    }

    /// Set by the session. Missing capture identity must never select a default browser.
    public var targetBrowser: () -> URL? = { nil }
    public var defaultHandler: (URL) -> URL? = { NSWorkspace.shared.urlForApplication(toOpen: $0) }

    /// With a target app, `open` may only bring that app forward.
    func isTargetApp(_ path: String) -> Bool {
        guard let t = targetApp?.lowercased() else { return true }
        let url = URL(fileURLWithPath: path).standardizedFileURL
        if let running = Apps.find(t)?.bundleURL?.standardizedFileURL, running == url { return true }
        if url.deletingPathExtension().lastPathComponent.lowercased() == t { return true }
        return Bundle(url: url)?.bundleIdentifier?.lowercased() == t
    }

    /// `open "name"`: no input events. Dry-run resolves and reports only.
    /// Background opens without bringing anything forward; drive brings it
    /// forward. `front` (an open the user asked for directly, "open Chrome")
    /// brings it forward in Background too: opened behind the user's window it
    /// looked like nothing happened. Every refusal below still runs first. A
    /// session with a target app opens only that app. What the brain gets back
    /// is the kind (app or folder), never another app's name.
    func open(_ name: String, front: Bool = false, sameTab: Bool = false) -> ExecOutcome {
        func fail(_ why: String) -> ExecOutcome { ExecOutcome(ok: false, error: why, via: "none") }
        // execute() refuses this first in Guide; kept here too so no path opens an app.
        if mode == .guide { return fail(Self.guideRefusal) }
        if neverTouch.matches(name: name, bundleID: nil)
            || Apps.find(name).map({ neverTouch.matches(name: $0.localizedName, bundleID: $0.bundleIdentifier) }) == true
        {
            return fail(NeverTouchList.refusal)
        }
        let target: OpenTarget
        do {
            if let url = try OpenTarget.linkURL(name) {
                var browser: URL?
                if targetApp != nil {
                    guard url.scheme?.lowercased() != "mailto", let app = targetBrowser() else {
                        return fail("off_target_app")
                    }
                    browser = app
                }
                target = .link(url: url, browser: browser)
            } else {
                guard let resolved = resolveOpen(name) else { return fail("open_not_found") }
                target = resolved
            }
        } catch let error as OpenTarget.LinkError {
            return fail(error.rawValue)
        } catch {
            return fail("open_invalid_url")
        }
        let kind: String
        switch target {
        case .link(let url, let browser):
            kind = url.scheme?.lowercased() == "mailto" ? "draft" : "url"
            if let handler = browser ?? defaultHandler(url) {
                // A link opens its handler: `open "onepassword://..."` is an open of 1Password.
                if isNeverTouchBundle(handler.path) { return fail(NeverTouchList.refusal) }
                if isOwnApp(handler.path) { return fail(Self.ownAppRefusal) }
            }
        case .app(let path):
            kind = "app"
            // The name matched above; the bundle may still be listed by its id or display name.
            if isNeverTouchBundle(path) { return fail(NeverTouchList.refusal) }
            // Never SkyDive itself: in Background its pid would become where keys go.
            if isOwnApp(path) { return fail(Self.ownAppRefusal) }
            if !isTargetApp(path) { return fail("off_target_app") }
        case .folder:
            kind = "folder"
            if targetApp != nil { return fail("off_target_app") }
        }
        if mode == .dryRun {
            return ExecOutcome(ok: true, via: "dry-run", postedAt: clock.now(), observed: ["open": kind])
        }
        let t = clock.now()
        // Guide and dry-run returned above: only Background and Drive get here.
        if sameTab, case .link(let url, let browser) = target, let pid = sameTabPID(url, browser: browser) {
            // The task's earlier link went to this browser process: show this
            // page in that tab (the one in front there) instead of a new tab.
            if performSameTab(pid, url, mode == .drive || front) == nil {
                if mode == .background { lastPID = pid }
                return ExecOutcome(ok: true, via: "same-tab", postedAt: t, observed: ["open": kind, "tab": "same"])
            }
            // Not sure the page is going there: a new tab, as without the flag.
        }
        if let err = performOpen(target, mode == .drive || front) { return fail(err) }
        if case .link(let url, let browser) = target, Self.isWebLink(url) {
            // Where the next `same_tab` link of the task may go.
            linkTabPID = (browser ?? defaultHandler(url)).flatMap { runningPID($0.path) }
        }
        // Background opens without bringing the app forward, so nothing says
        // where the next keys go: a `press cmd+l` straight after `open
        // "Safari"` came back as no_target_app, or went to the app used before.
        // The app just opened is now the one that receives pointless commands
        // (keys, typing) until a click names another.
        if mode == .background, held.isEmpty {
            switch target {
            case .app(let path):
                if let pid = runningPID(path) { lastPID = pid }
            case .link(let url, let browser):
                // A following key must not go to the app used before the link.
                lastPID = (browser ?? defaultHandler(url)).flatMap { runningPID($0.path) }
            case .folder: break
            }
        }
        return ExecOutcome(ok: true, via: "workspace", postedAt: t, observed: ["open": kind])
    }

    // MARK: - copy X Y W H

    /// Largest picture accepted for the clipboard (a full 1280 px frame as PNG is well under this).
    public static let maxClipboardPNG = 12 * 1024 * 1024

    /// Puts PNG data on the general pasteboard. Replaceable in tests.
    public var writeClipboard: (Data) -> Bool = { png in
        guard NSImage(data: png) != nil else { return false }
        let pb = NSPasteboard.general
        pb.clearContents()
        return pb.setData(png, forType: .png)
    }

    /// `copy X Y W H`: the picture the brain sent with the command goes to the
    /// clipboard. No input events. Dry-run reports only; Guide refuses.
    public func copyPicture(_ png: Data?) -> ExecOutcome {
        func fail(_ why: String) -> ExecOutcome { ExecOutcome(ok: false, error: why, via: "none") }
        if mode == .guide { return fail(Self.guideRefusal) }
        guard let png, !png.isEmpty, png.count <= Self.maxClipboardPNG,
              png.starts(with: [0x89, 0x50, 0x4E, 0x47]) else { return fail("bad_command: copy came without a picture") }
        if mode == .dryRun {
            return ExecOutcome(ok: true, via: "dry-run", postedAt: clock.now(), observed: ["copied": "picture"])
        }
        let t = clock.now()
        guard writeClipboard(png) else { return fail("copy_failed") }
        return ExecOutcome(ok: true, via: "clipboard", postedAt: t, observed: ["copied": "picture"])
    }

    /// Name and bundle id of the app bundle at a path, as never-touch matches
    /// it: the bundle's file name, its display name and its id. Replaceable in tests.
    public var bundleApps: (String) -> [RunningAppInfo] = { path in
        let url = URL(fileURLWithPath: path)
        let file = url.deletingPathExtension().lastPathComponent
        let bundle = Bundle(url: url)
        let id = bundle?.bundleIdentifier
        var out = [RunningAppInfo(name: file, bundleID: id)]
        for key in ["CFBundleDisplayName", "CFBundleName"] {
            if let n = bundle?.object(forInfoDictionaryKey: key) as? String, !n.isEmpty { out.append(RunningAppInfo(name: n, bundleID: id)) }
        }
        return out
    }

    /// Whether the app bundle at `path` is on the never-touch list: what
    /// `open` resolved a name to (an app that is not running, or a bundle id
    /// listed for a name), or the app a link opens in.
    func isNeverTouchBundle(_ path: String) -> Bool {
        guard !neverTouch.isEmpty else { return false }
        return bundleApps(path).contains(where: neverTouch.matches)
    }

    /// The running process for an app bundle path. Replaceable in tests.
    public var runningPID: (String) -> pid_t? = { path in
        let url = URL(fileURLWithPath: path).standardizedFileURL
        return NSWorkspace.shared.runningApplications.first { $0.bundleURL?.standardizedFileURL == url }?.processIdentifier
    }

    // MARK: element commands (press #N, type #N "...", focus #N)

    /// Act on an element of an `ax.elements` table. Refuses an element that
    /// is not in the target app (`off_target_element`) and one whose role,
    /// name or frame changed since the table was sent (`stale_target`).
    /// Dry-run only re-reads it. Otherwise the AX action comes first; when the
    /// element has none, the command falls back to a click or typed keys at
    /// the element (the same path, and checks, as pixel commands).
    /// `axOnly` (the brain's fast safety path): never fall back to a click or
    /// typed keys at the element's centre when AX focus or press fails;
    /// refuse with `ax_focus_failed` instead, so the brain checks the line
    /// the normal way before it is sent again.
    /// `secureOK`: as for `execute`, for `type #N` (S-16).
    public func executeElement(_ cmd: Command, node: AXNode, expected: ElementSnapshot, mapping: Mapping?,
                               axOnly: Bool = false, secureOK: Bool = false) -> ExecOutcome {
        let selection = selectedAll
        selectedAll = nil
        func fail(_ why: String, _ detail: String? = nil) -> ExecOutcome {
            ExecOutcome(ok: false, error: why, via: "none", observed: detail.map { ["detail": $0] } ?? [:])
        }
        if mode == .guide && !cmd.isGuideSafe { return fail(Self.guideRefusal) }
        let pid: pid_t
        if let name = targetApp {
            guard let p = Apps.find(name)?.processIdentifier else { return fail("no_target_app") }
            guard expected.pid == p, node.pid == p else { return fail("off_target_element") }
            pid = p
        } else {
            // The whole screen: the table was the frontmost app's. With
            // another app in front now (or none, or SkyDive), it no longer
            // holds: nothing is acted on, not the old app behind, not the new.
            guard let p = frontmostPID(), !isOwnProcess(p) else { return fail("stale_target", "no app in front") }
            guard expected.pid == p, node.pid == p else { return fail("stale_target", "another app is in front") }
            pid = p
        }
        if mode != .dryRun, !cmd.isShow, let app = appOf(pid), neverTouch.matches(name: app.name, bundleID: app.bundleID) {
            return fail(NeverTouchList.refusal)
        }
        if mode != .dryRun, !cmd.isShow, isOwnProcess(pid) { return fail(Self.ownAppRefusal) }
        let now = ElementReader.snapshot(node)
        if let why = ElementCheck.changed(expected, now) { return fail("stale_target", why) }
        guard let now else { return fail("stale_target", "element gone") }
        let center = now.center.map { CGPoint(x: $0.x, y: $0.y) }
        if cmd.isShow {
            // Re-read and checked like any element line; then only shown.
            var out = ExecOutcome(ok: true, via: "overlay", postedAt: clock.now(), observed: node.summary, cursor: center)
            if now.frame.count == 4 { out.area = CGRect(x: now.frame[0], y: now.frame[1], width: now.frame[2], height: now.frame[3]) }
            return out
        }
        if case .focusElement = cmd {} else if !now.enabled { return fail("element_disabled") }
        if mode == .dryRun {
            return ExecOutcome(ok: true, via: "dry-run", postedAt: clock.now(), observed: node.summary, cursor: center)
        }
        if !held.isEmpty && lastPID != pid {
            releaseAll()
            return fail("target_changed")
        }
        lastPID = pid
        let app = AXNode.application(pid: pid)
        let t = clock.now()

        func focus() -> Bool {
            guard axSet(node, kAXFocusedAttribute, kCFBooleanTrue) else { return false }
            lastFocused = node
            // Chromium accepts the focus at once and moves it a moment later:
            // keys or an insert sent before then reach the field focused
            // before (seen live: a form's textarea text typed onto the end of
            // its text input). Wait, briefly, until the app reports it.
            waitUntilFocused(node, in: app)
            return true
        }
        // The pixel path at the element's centre, for elements without the AX action.
        func atCenter(_ c: Command) -> ExecOutcome {
            if axOnly { return Self.axFocusFailed }
            guard let p = center, let m = mapping, let shot = m.toShot(Double(p.x), Double(p.y)) else {
                return fail("no_frame_mapping")
            }
            switch c {
            case .click: return execute(.click(x: shot.x, y: shot.y, button: .left, count: 1), mapping: m)
            default: return execute(c, mapping: m)
            }
        }

        switch cmd {
        case .pressElement:
            if node.isText {
                if focus() { return ExecOutcome(ok: true, via: "ax-focus", postedAt: t, observed: node.summary, cursor: center) }
            } else if node.actions.contains(kAXPressAction), axPerform(node, kAXPressAction) {
                return ExecOutcome(ok: true, via: "ax-press", postedAt: t, observed: node.summary, cursor: center)
            }
            return atCenter(.click(x: 0, y: 0, button: .left, count: 1))
        case .focusElement:
            if focus() { return ExecOutcome(ok: true, via: "ax-focus", postedAt: t, observed: node.summary, cursor: center) }
            return atCenter(.click(x: 0, y: 0, button: .left, count: 1))
        case .typeElement(_, let text):
            if let selection {
                var out = replaceSelection(selection, text: text, pid: pid, requested: node, planned: [])
                if out.ok { out.cursor = center }
                return out
            }
            var out = typeIntoElement(text, pid: pid, mapping: mapping, focus: focus, axOnly: axOnly, secureOK: secureOK,
                                      axInsert: { self.axType(text, into: node, app: app) },
                                      clickCenter: { atCenter(.click(x: 0, y: 0, button: .left, count: 1)) })
            if out.ok { out.cursor = center }
            return out
        default:
            return fail("bad_command: not an element command")
        }
    }

    /// `type #N`: focus the field (or click it), insert the text through AX,
    /// else fall back to key events. In drive mode key events go to the
    /// system, that is to the frontmost app, and AX focus does not bring the
    /// target forward, so the fallback runs only while the target is
    /// frontmost: if it is not, the element's centre is clicked (the pixel
    /// path, with its window checks) and the target must then be frontmost,
    /// otherwise nothing is typed (`off_target_element`). Background mode
    /// posts keys to the target's pid, so it needs no such check.
    /// `axOnly`: no click at the centre; a field that refuses AX focus, or a
    /// drive-mode target that is not frontmost, refuses with `ax_focus_failed`.
    static let axFocusFailed = ExecOutcome(ok: false, error: "ax_focus_failed", via: "none",
                                           observed: ["detail": "the field refused AX focus; nothing was clicked or typed"])

    /// `secureOK`: once the field has focus, a password field there refuses
    /// the text unless the brain marked the line `secure_ok` (S-16).
    func typeIntoElement(_ text: String, pid: pid_t, mapping: Mapping?, focus: () -> Bool, axOnly: Bool = false,
                         secureOK: Bool = false, axInsert: () -> ExecOutcome?, clickCenter: () -> ExecOutcome) -> ExecOutcome {
        var clicked = false
        if !focus() {
            if axOnly { return Self.axFocusFailed }
            let c = clickCenter()
            guard c.ok else { return c }
            clicked = true
        }
        if let why = secureTypingRefusal(pid: pid, secureOK: secureOK) {
            return ExecOutcome(ok: false, error: why, via: "none")
        }
        if let out = axInsert() { return out }
        if mode == .drive && frontmostPID() != pid {
            if !clicked {
                if axOnly { return Self.axFocusFailed }
                let c = clickCenter()
                guard c.ok else { return c }
            }
            guard waitFrontmost(pid) else {
                return ExecOutcome(ok: false, error: "off_target_element", via: "none",
                                   observed: ["detail": "target app is not frontmost; keys would reach another app"])
            }
        }
        let prevPreferAX = preferAX
        preferAX = false
        defer { preferAX = prevPreferAX }
        return execute(.type(text: text), mapping: mapping, secureOK: secureOK)  // keys to the focused field
    }

    func waitFrontmost(_ pid: pid_t) -> Bool {
        let deadline = Date().addingTimeInterval(frontmostWait)
        while true {
            if frontmostPID() == pid { return true }
            if Date() >= deadline { return false }
            usleep(20_000)
        }
    }

    // MARK: - Stop

    /// The session's stop check for the command running now (B-M7): false
    /// once the user stopped after it started. Checked right before each
    /// accessibility action and each posted event other than a release, so a
    /// command held up in a slow accessibility call acts on nothing after the
    /// stop. Releases always go, so held input still unwinds.
    public var isCurrent: () -> Bool = { true }

    func axSet(_ node: AXNode, _ name: String, _ value: CFTypeRef) -> Bool {
        isCurrent() && node.set(name, value)
    }

    func axPerform(_ node: AXNode, _ action: String) -> Bool {
        isCurrent() && node.perform(action)
    }

    /// Release every held key and button. Returns the names released
    /// (for `computer.input.nack.released`).
    @discardableResult
    public func releaseAll() -> [String] {
        selectedAll = nil
        let names = held.names
        guard !names.isEmpty else { return [] }
        // Esc twice, a takeover, a closed connection or a crash: the button
        // goes back to where it went down before it is let go.
        let evs = EventPlanner.releaseAll(&held, at: pressedAt.map { (x: Double($0.x), y: Double($0.y)) })
        pressedAt = nil
        switch mode {
        case .dryRun, .guide: break
        case .drive:
            // Keys a Private Drive session sent to the shared app's process are
            // let go there (see postAll); the mouse is always the system's.
            for e in evs {
                let to: PostTarget = e.isKeyboard ? keyboardPID.map { .process($0) } ?? .system : .system
                try? poster.post(e, to: to)
            }
            keyboardPID = nil
        case .background:
            if let pid = lastPID { for e in evs { try? poster.post(e, to: .process(pid)) } }
        }
        return names
    }
}
