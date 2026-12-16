import Foundation

/// SkyDive's mark: a delta-wing pointer diving toward its target, drawn in a
/// 28 x 28 box. The tip is at (3, 3), where a pointer's hot spot is, so the
/// companion lands exactly on the point it flies to. The menu-bar icon, the
/// on-screen companion and the app icon (macos/scripts/make_icon.swift) all
/// draw this outline.
public enum SkyDiveMark {
    public static let box: Double = 28
    /// Tip, right wing, the notch between the wings, left wing.
    public static let outline: [(x: Double, y: Double)] = [(3, 3), (25, 12.5), (14.5, 14.5), (12.5, 25)]
}
