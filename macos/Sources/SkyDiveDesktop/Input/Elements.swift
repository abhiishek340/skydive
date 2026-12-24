import AppKit
import SkyDiveCore

/// Reads the target app's element table (`ax.elements`) with the same walk
/// `ax.query` uses (`AXSearch`), and re-reads one element before acting.
///
/// Privacy: only the app the capture is bound to (pid plus start time) is
/// read, never another app; password fields and what is under them are never
/// listed; elements not visible on the frame (off the display, or scrolled
/// out of their scroll view or page) are skipped.
public enum ElementReader {
    /// Roles the model acts on directly (listed first).
    static let actionable: Set<String> = AXNode.textRoles.union(AXNode.pressRoles).union(["AXCell", "AXRow"])

    public static func snapshot(_ n: AXNode) -> ElementSnapshot? {
        let role = n.role
        guard !role.isEmpty, let f = n.frame else { return nil }  // gone, or not on screen
        let name = [n.title, n.label, n.string("AXPlaceholderValue") ?? "", n.identifier].joined(separator: "\u{1F}")
        return ElementSnapshot(role: role, name: name, frame: [Double(f.minX), Double(f.minY), Double(f.width), Double(f.height)],
                               enabled: n.enabled, pid: n.pid)
    }

    /// The numbered table for one frame: actionable and enabled first, at most `limit`.
    /// `occluders`: on the whole screen, the other apps' windows in front of
    /// a window of the app (given its frame; nil when unknown). An element
    /// whose visible centre one of them covers is not listed
    /// (ElementOcclusion).
    public static func table(of app: NSRunningApplication?, mapping: Mapping?, limit: Int = ElementOrdering.defaultLimit,
                             occluders: ((CGRect?) -> [CGRect])? = nil)
        -> (entries: [ElementEntry<AXNode>], truncated: Bool)
    {
        let (_, found) = AXSearch.collect(of: app, mapping: mapping, limit: limit * 3, maxNodes: 4000)
        let hidden = hiddenItems(found, mapping: mapping, occluders: occluders)
        let entries: [ElementEntry<AXNode>] = found.items.enumerated().compactMap { i, item in
            let (node, info) = item
            guard !hidden.contains(i), let snap = snapshot(node) else { return nil }
            return ElementEntry(info: info, actionable: actionable.contains(info.role), snapshot: snap, ref: node,
                                focused: i == found.focused)
        }
        let (numbered, cut) = ElementOrdering.numbered(entries, limit: limit)
        return (numbered, cut || found.items.count >= limit * 3)
    }

    /// The indexes of walked items another app's window hides.
    static func hiddenItems<N>(_ found: AXSearch.Walked<N>, mapping: Mapping?, occluders: ((CGRect?) -> [CGRect])?) -> Set<Int> {
        guard let occluders, let m = mapping else { return [] }
        var covers: [Int: [CGRect]] = [:]  // per window; -1: unknown window
        var out = Set<Int>()
        for (i, item) in found.items.enumerated() {
            let w = i < found.windowOf.count ? found.windowOf[i] : nil
            let key = w ?? -1
            if covers[key] == nil {
                let frame = w.flatMap { $0 < found.windowFrames.count ? found.windowFrames[$0] : nil }
                covers[key] = occluders(frame)
            }
            if ElementOcclusion.hidden(item.1, mapping: m, by: covers[key] ?? []) { out.insert(i) }
        }
        return out
    }
}

/// The on-screen windows, front to back, as the window server lists them
/// (owner, layer, bounds, alpha: no titles, no pictures).
public enum WindowStack {
    public static func current() -> [ScreenWindow] {
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return []
        }
        return info.compactMap { w in
            guard let pid = w[kCGWindowOwnerPID as String] as? pid_t, let layer = w[kCGWindowLayer as String] as? Int,
                  let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { return nil }
            let alpha = (w[kCGWindowAlpha as String] as? Double) ?? 1
            return ScreenWindow(pid: pid, layer: layer, bounds: CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0),
                                 alpha: alpha)
        }
    }

    /// `ElementReader.table`'s occluders for app `pid` from one read of the stack.
    public static func occluders(pid: pid_t) -> (CGRect?) -> [CGRect] {
        let stack = current()
        let own = ProcessInfo.processInfo.processIdentifier
        return { ElementOcclusion.occluders(stack, pid: pid, own: own, window: $0) }
    }
}
