import AVFoundation
import AppKit
import SkyDiveCore

/// Answers `ax.query`: the actionable elements of the target app (or, only
/// in a session without a target, the frontmost app) with their frames in
/// screenshot pixels. The brain matches spoken targets ("the search field",
/// "the second result") against these before it pays for a grounding model.
public enum AXSearch {
    static let roles: Set<String> = AXNode.textRoles.union(AXNode.pressRoles).union([
        "AXStaticText", "AXCell", "AXRow", "AXImage", "AXLink", "AXDisclosureTriangle",
    ])

    /// The app AX may read. With a target set, only that target: the process
    /// instance the capture is bound to (pid plus start time) when there is
    /// one, else the target by name, bundle id or pid; nil when it is not
    /// running. Never another app then, not even the frontmost one. Only a
    /// session without a target falls back to the frontmost app. An app on
    /// the user's never-touch list is never read, whichever way it was found
    /// (the frontmost app may be one): nil then, so nothing of it leaves.
    public static func app(target: String?, bound: ProcessIdentity? = nil,
                           neverTouch: NeverTouchList = NeverTouchList()) -> NSRunningApplication? {
        guard let a = resolve(target: target, bound: bound) else { return nil }
        return neverTouch.matches(name: a.localizedName, bundleID: a.bundleIdentifier) ? nil : a
    }

    private static func resolve(target: String?, bound: ProcessIdentity?) -> NSRunningApplication? {
        if let t = target {
            if let b = bound {
                guard ProcessIdentity.stillBound(b, current: ProcessIdentity.of(b.pid)) else { return nil }
                return NSRunningApplication(processIdentifier: b.pid)
            }
            return ScreenCapturer.targetProcess(t)
        }
        let own = ProcessInfo.processInfo.processIdentifier
        if let f = Apps.frontmost, f.processIdentifier != own { return f }
        return nil
    }

    /// Password fields (NSSecureTextField reports role AXTextField with
    /// subrole AXSecureTextField) are never listed, so their values never leave.
    public static func isSecure(role: String, subrole: String) -> Bool {
        role == "AXSecureTextField" || subrole == "AXSecureTextField"
    }

    public static func elements(of a: NSRunningApplication?, mapping: Mapping?, limit: Int = 300, maxNodes: Int = 4000) -> (String?, [AXElementInfo]) {
        let (name, found) = collect(of: a, mapping: mapping, limit: limit, maxNodes: maxNodes)
        return (name, found.items.map(\.1))
    }

    /// The walk behind `elements` and the element table (`ElementReader`):
    /// each listed element with its AX handle, and which of them has the
    /// keyboard focus.
    static func collect(of a: NSRunningApplication?, mapping: Mapping?, limit: Int, maxNodes: Int) -> (String?, Walked<AXNode>) {
        guard let a, let m = mapping else { return (nil, Walked(items: [], focused: nil)) }
        let root = AXNode.application(pid: a.processIdentifier)
        return (a.localizedName, walk(windows: root.allWindows, focused: root.focused, mapping: m, limit: limit, maxNodes: maxNodes))
    }

    /// What a walk listed, in reading order, and the index of the focused
    /// element among them (nil when it is not listed). `windowOf`: for each
    /// item, the index of the window it was found under (nil: reached some
    /// other way); `windowFrames`: those windows' frames.
    struct Walked<N> {
        var items: [(N, AXElementInfo)]
        var focused: Int?
        var windowOf: [Int?] = []
        var windowFrames: [CGRect?] = []
    }

    /// Roles whose frame bounds what of their content can be seen: a scroll
    /// view, a web page's viewport. Content scrolled out of one is not on
    /// the screenshot, wherever on the display its frame lies.
    static let clipRoles: Set<String> = ["AXScrollArea", "AXWebArea"]

    /// The walk itself, over any tree (`AXReadable`: the app's AX tree, or
    /// fakes in tests). Depth first in reading order, bounded by `maxNodes`
    /// visited and `limit` listed. A subtree whose frame lies off the display,
    /// or outside the scroll view or page viewport around it, is skipped
    /// whole: a long web page holds thousands of elements below the fold,
    /// and they would use up the walk before it reached the visible ones.
    /// The focused element is listed even when the walk ended before it.
    static func walk<N: AXReadable>(windows: [N], focused: N?, mapping m: Mapping, limit: Int, maxNodes: Int) -> Walked<N> {
        let screen = CGRect(x: m.display.x, y: m.display.y, width: m.display.widthPt, height: m.display.heightPt)
        var out: [(N, AXElementInfo)] = []
        var windowOf: [Int?] = []
        var focusedAt: Int?
        // Each node with the nearest named ancestor and the dialog text it
        // inherits (ElementContext), for the brain's safety gate, the
        // visible area around it and the window it is in.
        var stack = windows.enumerated().map { ($1, "", "", screen, $0) }
        var seen = 0
        while let (n, ancestor, dialog, clip, window) = stack.popLast(), seen < maxNodes, out.count < limit {
            seen += 1
            let role = n.role, subrole = n.subrole
            if isSecure(role: role, subrole: subrole) { continue }  // and nothing under it
            let f = n.frame
            if let f, Self.sized(f), !f.intersects(clip) { continue }  // not visible, and neither is what it holds
            let title = n.title, label = n.label
            if roles.contains(role),
               let info = info(n, role: role, title: title, label: label, frame: f, clip: clip, ancestor: ancestor, dialog: dialog, mapping: m)
            {
                if focusedAt == nil, let fo = focused, n.same(fo) { focusedAt = out.count }
                out.append((n, info))
                windowOf.append(window)
            }
            // Text fields and buttons rarely hold more actionable children.
            if !AXNode.textRoles.contains(role) {
                let own = title.isEmpty ? label : title
                let childAncestor = ElementContext.ancestor(role: role, ownName: own, inherited: ancestor)
                let childDialog = ElementContext.isDialog(role: role, subrole: subrole, title: own) ? dialogText(n, title: own) : dialog
                let childClip = clipRoles.contains(role) ? f.flatMap { Self.sized($0) ? clip.intersection($0) : nil } ?? clip : clip
                stack.append(contentsOf: n.children.reversed().map { ($0, childAncestor, childDialog, childClip, window) })
            }
        }
        // The field being typed into is listed even when the walk ended (or
        // its cap was reached) before it, with the same checks as the walk.
        if focusedAt == nil, let fo = focused, roles.contains(fo.role), !isSecure(role: fo.role, subrole: fo.subrole),
           let ctx = context(of: fo, screen: screen),
           let info = info(fo, role: fo.role, title: fo.title, label: fo.label, frame: fo.frame, clip: ctx.clip,
                           ancestor: ctx.ancestor, dialog: ctx.dialog, mapping: m)
        {
            focusedAt = out.count
            out.append((fo, info))
            windowOf.append(nil)
        }
        return Walked(items: out, focused: focusedAt, windowOf: windowOf, windowFrames: windows.map(\.frame))
    }

    /// A frame with an area: some containers report none (0 x 0), and those
    /// bound nothing.
    static func sized(_ f: CGRect) -> Bool { f.width > 1 && f.height > 1 }

    /// One node's table row, or nil when it is not listed: too small, not
    /// visible (`clip`), its top-left off the frame, or without a name and
    /// without anything the safety gate could name it by. The rect is the
    /// visible part of the element, so its centre is on the screenshot.
    static func info<N: AXReadable>(_ n: N, role: String, title: String, label: String, frame f: CGRect?, clip: CGRect,
                                    ancestor: String, dialog: String, mapping m: Mapping) -> AXElementInfo? {
        guard let f, sized(f) else { return nil }
        let vis = f.intersection(clip)
        guard !vis.isNull, vis.width > 0, vis.height > 0,
              let p0 = m.toShot(vis.minX, vis.minY),
              let p1 = m.toShot(min(vis.maxX, m.display.x + m.display.widthPt - 0.5), min(vis.maxY, m.display.y + m.display.heightPt - 0.5))
        else { return nil }
        let id = n.identifier
        let placeholder = n.placeholder
        let help = String(n.help.prefix(ElementContext.nameLimit))
        let value = String((n.value ?? "").prefix(120))
        // Web content often names a control only through its label element
        // or the text inside it (Chromium leaves AXTitle and AXDescription
        // empty then): borrow that, so the row reads "Email" or "Sign in".
        let title = title.isEmpty && label.isEmpty ? borrowedName(n, role: role) : title
        let named = !(title.isEmpty && label.isEmpty && id.isEmpty && placeholder.isEmpty && value.isEmpty)
        guard named || ElementContext.listsUnnamed(pressable: AXNode.pressRoles.contains(role), help: help, ancestor: ancestor) else {
            return nil
        }
        let unnamed = title.isEmpty && label.isEmpty && placeholder.isEmpty && help.isEmpty && id.isEmpty
        return AXElementInfo(role: role, title: title.nilIfEmpty, label: label.nilIfEmpty, placeholder: placeholder.nilIfEmpty,
                             id: id.nilIfEmpty, value: value.nilIfEmpty,
                             x: p0.x, y: p0.y, w: max(1, p1.x - p0.x), h: max(1, p1.y - p0.y),
                             help: help.nilIfEmpty, ancestor: unnamed ? ancestor.nilIfEmpty : nil,
                             dialog: dialog.nilIfEmpty)
    }

    /// The name of an element without a title or description: its label
    /// element's text (AXTitleUIElement), else, for a button or link, the
    /// static text inside it (a bounded walk, never under a password field).
    static func borrowedName<N: AXReadable>(_ n: N, role: String, maxNodes: Int = 16) -> String {
        func clean(_ s: String) -> String {
            String(s.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(ElementContext.nameLimit))
        }
        if let t = n.titleElement, !isSecure(role: t.role, subrole: t.subrole) {
            let s = clean(t.title.isEmpty ? (t.value ?? "") : t.title)
            if !s.isEmpty { return s }
        }
        guard AXNode.pressRoles.contains(role) else { return "" }
        var texts: [String] = []
        var stack = n.children.reversed() as [N]
        var seen = 0
        while let c = stack.popLast(), seen < maxNodes {
            seen += 1
            let r = c.role
            if isSecure(role: r, subrole: c.subrole) { continue }
            if r == "AXStaticText", let v = c.value, !v.isEmpty { texts.append(v) }
            stack.append(contentsOf: c.children.reversed())
        }
        return clean(texts.joined(separator: " "))
    }

    /// What the walk would have handed a node it did not reach: its nearest
    /// named ancestor, the dialog around it and its visible area. nil when a
    /// password field holds it (never listed), or it sits under no window.
    static func context<N: AXReadable>(of n: N, screen: CGRect, maxDepth: Int = 40) -> (ancestor: String, dialog: String, clip: CGRect)? {
        var ancestor: String?
        var dialog: String?
        var clip = screen
        var p = n.parent
        var depth = 0
        while let a = p, depth < maxDepth {
            depth += 1
            let role = a.role
            if role == "AXApplication" { return nil }
            if isSecure(role: role, subrole: a.subrole) { return nil }
            if role == "AXWindow" { return (ancestor ?? "", dialog ?? "", clip) }  // windows name nothing below them
            let own = a.title.isEmpty ? a.label : a.title
            if ancestor == nil, !own.isEmpty { ancestor = String(own.prefix(ElementContext.nameLimit)) }
            if dialog == nil, ElementContext.isDialog(role: role, subrole: a.subrole, title: own) { dialog = dialogText(a, title: own) }
            if clipRoles.contains(role), let f = a.frame, sized(f) { clip = clip.intersection(f) }
            p = a.parent
        }
        return nil
    }

    /// A dialog's title and the text in it (static texts, a bounded walk,
    /// never under a password field), for the gate: "Delete “Report 12”?
    /// This cannot be undone."
    static func dialogText<N: AXReadable>(_ d: N, title: String, maxNodes: Int = 80) -> String {
        var texts: [String] = []
        var stack = d.children.reversed() as [N]
        var seen = 0
        while let n = stack.popLast(), seen < maxNodes {
            seen += 1
            let role = n.role
            if isSecure(role: role, subrole: n.subrole) { continue }
            if role == "AXStaticText", let v = n.value, !v.isEmpty { texts.append(v) }
            stack.append(contentsOf: n.children.reversed())
        }
        return ElementContext.dialogText(title: title, texts: texts)
    }

    /// The focused element of the app AX may read (`app(target:bound:)`):
    /// its role, name (title, description, placeholder, help, else its
    /// nearest named ancestor) and the dialog around it. Never a value.
    /// Call it off the main thread: an app that hangs answers late.
    public static func focus(of a: NSRunningApplication?) -> (role: String, title: String, context: String)? {
        guard let a else { return nil }
        let root = AXNode.application(pid: a.processIdentifier)
        AXUIElementSetMessagingTimeout(root.element, 0.1)
        guard let f = root.focused else { return nil }
        let role = isSecure(role: f.role, subrole: f.subrole) ? "AXSecureTextField" : f.role
        var title = ElementContext.name(title: f.title, label: f.label, placeholder: f.string("AXPlaceholderValue") ?? "",
                                        help: f.string(kAXHelpAttribute) ?? "")
        var context = ""
        var p = f.parent
        var depth = 0
        while let n = p, depth < 12, n.role != "AXApplication" {
            depth += 1
            let own = n.title.isEmpty ? n.label : n.title
            if title.isEmpty, n.role != "AXWindow", !own.isEmpty { title = String(own.prefix(ElementContext.nameLimit)) }
            if context.isEmpty, ElementContext.isDialog(role: n.role, subrole: n.subrole, title: own) {
                context = dialogText(n, title: own)
            }
            if !title.isEmpty && !context.isEmpty { break }
            p = n.parent
        }
        return (role, title, context)
    }

    /// The title (AXTitle) of the app's focused window, with the app it came
    /// from (P-14). The caller cleans it and decides whether it may be sent
    /// (`WindowTitleReporter`). nil without an app.
    public static func windowTitle(of a: NSRunningApplication?) -> WindowTitleRead? {
        guard let a else { return nil }
        let root = AXNode.application(pid: a.processIdentifier)
        AXUIElementSetMessagingTimeout(root.element, 0.1)
        let title = root.node(kAXFocusedWindowAttribute)?.string(kAXTitleAttribute)
        return WindowTitleRead(pid: a.processIdentifier, name: a.localizedName, bundleID: a.bundleIdentifier, title: title)
    }

    /// The app's on-screen window rectangles in frame pixels (the same
    /// rectangles the capture mask keeps), so the brain can check that a
    /// frame shows nothing outside them.
    public static func windowRects(of a: NSRunningApplication?, mapping: Mapping?) -> [[Int]] {
        guard let a, let m = mapping else { return [] }
        return CaptureSource.maskRects(windows: ScreenCapturer.windowBounds(pid: a.processIdentifier), mapping: m)
    }
}

extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}

/// Plays the live agent's voice (PCM16 24 kHz mono chunks) as it streams in.
public final class VoicePlayer {
    let engine = AVAudioEngine()
    let node = AVAudioPlayerNode()
    let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24_000, channels: 1, interleaved: false)!
    var started = false
    public var onLevel: ((Double) -> Void)?

    public init() {}

    public func play(_ pcm: Data) {
        let n = pcm.count / 2
        guard n > 0, let buf = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(n)) else { return }
        buf.frameLength = AVAudioFrameCount(n)
        var samples = [Int16](repeating: 0, count: n)
        _ = samples.withUnsafeMutableBytes { pcm.copyBytes(to: $0) }
        let dst = buf.floatChannelData![0]
        for i in 0..<n { dst[i] = Float(Int16(littleEndian: samples[i])) / 32768 }
        onLevel?(AudioLevel.level(samples))
        if !started {
            engine.attach(node)
            engine.connect(node, to: engine.mainMixerNode, format: format)
            do { try engine.start() } catch { return }
            node.play()
            started = true
        }
        node.scheduleBuffer(buf)
    }

    /// Barge-in: drop whatever is still queued.
    public func flush() {
        guard started else { return }
        node.stop()
        node.play()
    }

    public func stop() {
        guard started else { return }
        node.stop()
        engine.stop()
        started = false
    }
}
