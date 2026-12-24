import CoreGraphics
import Foundation

/// One on-screen window as the window server lists it (front to back).
public struct ScreenWindow: Equatable, Sendable {
    public var pid: Int32
    public var layer: Int
    /// Quartz global points.
    public var bounds: CGRect
    public var alpha: Double

    public init(pid: Int32, layer: Int, bounds: CGRect, alpha: Double = 1) {
        self.pid = pid
        self.layer = layer
        self.bounds = bounds
        self.alpha = alpha
    }
}

/// On the whole screen the element table holds the frontmost app's
/// elements, but another app's window can sit in front of part of it (a
/// floating panel, a window of an app that stays on top, or a second window
/// of the frontmost app left behind another app's). An element hidden that
/// way is not on the screenshot, and `#N` or a click snapped to it would act
/// on something the model never saw: it is not listed. Pure rules, so they
/// are testable without the window server.
public enum ElementOcclusion {
    /// Layers whose windows can hide an app's: normal windows (0) up to, not
    /// including, the Dock (20): floating, modal and utility panels. Higher
    /// layers (the menu bar, status items, screen-wide overlays) are left
    /// out: some are transparent and span the screen.
    public static let coveringLayers = 0..<20

    /// The other apps' windows in front of `window` (an AX window frame of
    /// app `pid`; matched to the stack by its bounds). With no match, those
    /// in front of the app's topmost window; with no window of the app on
    /// screen at all, every covering window. Never SkyDive's own (`own`):
    /// its overlay is click-through and transparent.
    public static func occluders(_ stack: [ScreenWindow], pid: Int32, own: Int32, window: CGRect?) -> [CGRect] {
        let mine = stack.indices.filter { stack[$0].pid == pid }
        let at = window.flatMap { w in mine.first { same(stack[$0].bounds, w) } } ?? mine.first ?? stack.count
        return stack[..<at].filter { w in
            w.pid != pid && w.pid != own && coveringLayers.contains(w.layer) && w.alpha > 0 && w.bounds.width > 1 && w.bounds.height > 1
        }.map(\.bounds)
    }

    /// The centre of a row's rect (frame pixels), in global points.
    public static func center(_ info: AXElementInfo, mapping m: Mapping) -> CGPoint {
        let g = m.toGlobal(Double(info.x) + Double(info.w) / 2, Double(info.y) + Double(info.h) / 2)
        return CGPoint(x: g.x, y: g.y)
    }

    /// Whether a row is hidden: its visible centre lies under a covering window.
    public static func hidden(_ info: AXElementInfo, mapping: Mapping, by covers: [CGRect]) -> Bool {
        let c = center(info, mapping: mapping)
        return covers.contains { $0.contains(c) }
    }

    static func same(_ a: CGRect, _ b: CGRect, tolerance: CGFloat = 2) -> Bool {
        abs(a.minX - b.minX) <= tolerance && abs(a.minY - b.minY) <= tolerance
            && abs(a.width - b.width) <= tolerance && abs(a.height - b.height) <= tolerance
    }
}
