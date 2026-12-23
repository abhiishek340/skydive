import AppKit
import SwiftUI

/// SkyDive design tokens: the one design system for the app and the overlay.
///
/// Two surfaces, one system:
/// - **App chrome** (popover, Settings, History, onboarding) uses `Theme.Chrome`
///   (`P` and `T` in SkyDiveApp): semantic system colours and fonts, so it
///   matches Finder, Mail and System Settings and follows light/dark,
///   Increase Contrast and Dynamic Type for free. Native controls
///   (`.borderedProminent` tinted `P.actionFill`, `.bordered`, `.borderless`,
///   the `.switch` toggle) take their look from it.
/// - **Overlay** (companion, pills, on-screen cards) uses `Theme.Palette` and
///   `Theme.Typography`: fixed values, because it floats over any app.
///
/// Shared by both: the brand teal, the status colours, `Space` (4 pt grid),
/// `Radius`, `Metric`, `Motion`.
public enum Theme {
    /// Light/dark colour from two hex values (alpha optional). Increase
    /// Contrast uses `hcLight` / `hcDark` when given.
    static func dynamic(_ light: UInt32, _ dark: UInt32, la: CGFloat = 1, da: CGFloat = 1,
                        hcLight: UInt32? = nil, hcDark: UInt32? = nil) -> Color {
        Color(nsColor: nsDynamic(HexPair(light, dark, hcLight: hcLight, hcDark: hcDark), la: la, da: da))
    }

    static func nsDynamic(_ p: HexPair, la: CGFloat = 1, da: CGFloat = 1) -> NSColor {
        NSColor(name: nil) { app in
            let name = app.bestMatch(from: [.aqua, .darkAqua, .vibrantLight, .vibrantDark,
                                            .accessibilityHighContrastAqua, .accessibilityHighContrastDarkAqua,
                                            .accessibilityHighContrastVibrantLight, .accessibilityHighContrastVibrantDark])
            let dark = name == .darkAqua || name == .vibrantDark || name == .accessibilityHighContrastDarkAqua
                || name == .accessibilityHighContrastVibrantDark
            let high = name == .accessibilityHighContrastAqua || name == .accessibilityHighContrastDarkAqua
                || name == .accessibilityHighContrastVibrantLight || name == .accessibilityHighContrastVibrantDark
            return NSColor(hex: p.hex(dark: dark, highContrast: high), alpha: dark ? da : la)
        }
    }

    /// A colour as hex values per appearance. Custom colours that draw text,
    /// or sit behind text, are declared this way so ContrastTests can check
    /// the exact values drawn (WCAG AA).
    public struct HexPair: Equatable, Sendable {
        public let light: UInt32, dark: UInt32
        public let hcLight: UInt32, hcDark: UInt32
        public init(_ light: UInt32, _ dark: UInt32, hcLight: UInt32? = nil, hcDark: UInt32? = nil) {
            self.light = light; self.dark = dark
            self.hcLight = hcLight ?? light; self.hcDark = hcDark ?? dark
        }
        public func hex(dark isDark: Bool, highContrast: Bool) -> UInt32 {
            switch (isDark, highContrast) {
            case (false, false): return light
            case (true, false): return dark
            case (false, true): return hcLight
            case (true, true): return hcDark
            }
        }
        public var color: Color { Color(nsColor: Theme.nsDynamic(self)) }
    }

    /// Overlay palette (companion, pills, on-screen cards) and the brand and
    /// status colours shared with the app. App chrome uses `Chrome.Palette`.
    public enum Palette {
        // Accent: SkyDive teal. Info: indigo.
        public static let accent = dynamic(0x0E9FAE, 0x2CC4D2)
        public static let accentBright = dynamic(0x35BCC8, 0x5BD6E0)
        public static let accentDeep = dynamic(0x0A7B87, 0x169DAA)
        public static let accentSoft = dynamic(0x0E9FAE, 0x2CC4D2, la: 0.12, da: 0.16)
        public static let info = dynamic(0x5866F2, 0x7D89FF)
        public static let hold = dynamic(0xF2A600, 0xFFBB2E)
        public static let holdDeep = dynamic(0xD48A00, 0xE8A010)
        public static let danger = dynamic(0xE3365A, 0xFF5577)
        public static let success = dynamic(0x1FA971, 0x38C98B)
        // Overlay only: fixed ink and surfaces for cards that float over any app.
        public static let ink = dynamic(0x15171C, 0xF3F4F7)
        public static let ink2 = dynamic(0x5A606C, 0xA4A9B5)
        public static let ink3 = dynamic(0x8C919C, 0x6D7380)
        public static let hairline = dynamic(0x15171C, 0xFFFFFF, la: 0.10, da: 0.09)
        public static let hairlineStrong = dynamic(0x15171C, 0xFFFFFF, la: 0.16, da: 0.16)
        public static let surface = dynamic(0xFFFFFF, 0x1D1F26)
        public static let surfaceSunken = dynamic(0xF2F3F5, 0x15171C)
        public static let materialTint = dynamic(0xFFFFFF, 0x1E2028, la: 0.72, da: 0.78)
        public static let night = Color(nsColor: NSColor(hex: 0x0C1430))
    }

    public enum Gradient {
        public static func colors(for s: BuddyState) -> [Color] {
            switch s {
            case .waiting, .paused: return [Palette.hold.opacity(0.85), Palette.hold, Palette.holdDeep]
            case .error: return [Palette.danger.opacity(0.85), Palette.danger, Palette.danger]
            default: return [Palette.accentBright, Palette.accent, Palette.accentDeep]
            }
        }
        public static func body(for s: BuddyState) -> LinearGradient {
            LinearGradient(colors: colors(for: s), startPoint: .topLeading, endPoint: .bottomTrailing)
        }
        /// Horizon: teal sky into indigo, for onboarding art.
        public static let horizon = LinearGradient(
            colors: [Color(nsColor: NSColor(hex: 0x7ED3DC)), Color(nsColor: NSColor(hex: 0xA9C4EE)), Color(nsColor: NSColor(hex: 0xC2B8F2)), Color(nsColor: NSColor(hex: 0x8E9AF0))],
            startPoint: .top, endPoint: .bottom)
    }

    /// Overlay type: fixed sizes (pills and cards over any app). App chrome
    /// uses `Chrome.Typography`.
    public enum Typography {
        public static let title = Font.system(size: 15, weight: .semibold)
        public static let headline = Font.system(size: 13, weight: .semibold)
        public static let body = Font.system(size: 13)
        public static let bubble = Font.system(size: 13.5, weight: .medium)
        public static let callout = Font.system(size: 12)
        public static let caption = Font.system(size: 11, weight: .medium)
        public static let mono = Font.system(size: 11, design: .monospaced)
    }

    /// App chrome: the popover, Settings, History, receipts, onboarding.
    /// In SkyDiveApp, `P` is `Chrome.Palette` and `T` is `Chrome.Typography`.
    public enum Chrome {
        /// Colours for app windows. Text, separators and backgrounds are
        /// system colours; only the brand accent and status colours are custom.
        public enum Palette {
            /// Hex values of the custom colours that draw text or sit behind it.
            public enum Hex {
                /// Filled buttons, selected rows. White text on it: 5.0:1 (AA), 7:1 with Increase Contrast.
                public static let actionFill = HexPair(0x0A7B87, 0x0A7B87, hcLight: 0x075F69, hcDark: 0x075F69)
                /// Teal text and links on window and control backgrounds (AA in every appearance).
                public static let accentText = HexPair(0x0A7B87, 0x5BD6E0, hcLight: 0x075F69, hcDark: 0x8EE6EE)
                /// Red text: errors, refusals.
                public static let dangerText = HexPair(0xC8213F, 0xFF6B88, hcLight: 0x9E1030, hcDark: 0xFF9DB1)
                /// Secondary text. macOS's own secondary label is 3.9:1 on a light
                /// window, below AA for 11-12 pt text; this keeps the same look at 5:1+.
                public static let secondaryText = HexPair(0x5F636B, 0xA1A5AE, hcLight: 0x3C4048, hcDark: 0xC8CCD4)
                /// Green text: granted, saved.
                public static let successText = HexPair(0x137A50, 0x4FD39A, hcLight: 0x0B5E3C, hcDark: 0x86E6BC)
                /// Amber text: a waiting step's countdown. `hold` itself is about 2:1 on white,
                /// so it is for rings and glyphs only.
                public static let holdText = HexPair(0x8A5A00, 0xFFBB2E, hcLight: 0x6B4500, hcDark: 0xFFD27A)
            }

            // Brand
            /// The SkyDive teal: glyphs, dots, the companion. Not for body text (use `accentText`).
            public static let accent = Theme.Palette.accent
            /// Tinted background for a selected row or a done step.
            public static let accentSoft = Theme.Palette.accentSoft
            /// `.tint` for `.borderedProminent` buttons and switches.
            public static let actionFill = Hex.actionFill.color
            /// Teal text and links.
            public static let accentText = Hex.accentText.color

            // Status: dots, icons, fills. For status text use the `…Text` colours.
            public static let info = Theme.Palette.info
            public static let hold = Theme.Palette.hold
            public static let danger = Theme.dynamic(0xE3365A, 0xFF5577, hcLight: 0xB0103A, hcDark: 0xFF8FA6)
            public static let success = Theme.dynamic(0x1FA971, 0x38C98B, hcLight: 0x0E7A4E, hcDark: 0x7EE0B4)
            public static let dangerText = Hex.dangerText.color
            public static let successText = Hex.successText.color
            public static let holdText = Hex.holdText.color

            // System
            public static let text = Color.primary
            /// Secondary text (AA). For icons and glyphs the system `.secondary` is fine.
            public static let secondaryText = Hex.secondaryText.color
            public static let tertiaryText = Color(nsColor: .tertiaryLabelColor)
            public static let separator = Color(nsColor: .separatorColor)
            public static let windowBackground = Color(nsColor: .windowBackgroundColor)
            /// Fields, cards and list backgrounds inside a window.
            public static let controlBackground = Color(nsColor: .controlBackgroundColor)
            /// A faint fill for a grouped block or a track (system quinary label).
            public static let fill = Color(nsColor: .quinaryLabel)

            // Legacy names (WS1 shims). They map the old custom chrome onto the
            // system colours above; replace them as each screen is reworked.
            /// Legacy: use `text`.
            public static let ink = text
            /// Legacy: use `secondaryText`.
            public static let ink2 = secondaryText
            /// Legacy: use `tertiaryText`.
            public static let ink3 = tertiaryText
            /// Legacy: use `separator` (or `Divider()`).
            public static let hairline = separator
            /// Legacy: use `separator`.
            public static let hairlineStrong = separator
            /// Legacy: use `controlBackground`, or no fill at all.
            public static let surface = controlBackground
            /// Legacy: use `fill`.
            public static let surfaceSunken = fill
            /// Legacy: overlay teal, kept for the History timing chart.
            public static let accentBright = Theme.Palette.accentBright
        }

        /// Semantic text styles: they scale with the system text size and
        /// match the rest of macOS. Colour is separate: pair `secondary` and
        /// `caption` with `.foregroundStyle(P.secondaryText)`.
        public enum Typography {
            /// Window or detail titles (15 semibold).
            public static let title = Font.title3.weight(.semibold)
            /// The running task title, list row emphasis (13 semibold).
            public static let headline = Font.headline
            /// Fields and rows (13).
            public static let body = Font.body
            /// The single footer line, notices (12). Use with `P.secondaryText`.
            public static let secondary = Font.callout
            /// Section headers, timestamps (11). Use with `P.secondaryText`.
            public static let caption = Font.subheadline
            /// Model ids and receipt command lines only. Not shortcuts: SF Mono
            /// draws ⌃ as a caret.
            public static let mono = Font.system(.subheadline, design: .monospaced)
            /// Legacy (WS1 shim): use `secondary`.
            public static let callout = secondary
        }
    }

    /// The 4 pt spacing grid. No other paddings in app chrome.
    public enum Space {
        public static let xs: CGFloat = 4, s: CGFloat = 8, m: CGFloat = 12
        public static let l: CGFloat = 16, xl: CGFloat = 24, xxl: CGFloat = 32
    }

    public enum Radius {
        /// App chrome: text fields and the ask field.
        public static let field: CGFloat = 8
        /// App chrome: cards (answer, notices with a background); overlay cards.
        public static let card: CGFloat = 10
        /// The popover and windows.
        public static let popover: CGFloat = 14, window: CGFloat = 12
        /// Overlay only: the speech bubble.
        public static let bubble: CGFloat = 14
    }

    /// Fixed heights and hit areas in app chrome.
    public enum Metric {
        /// A list row (Recent, Up Next, History).
        public static let row: CGFloat = 28
        /// The ask field.
        public static let field: CGFloat = 36
        /// The popover's bottom bar.
        public static let bar: CGFloat = 32
        /// Hit area of an icon-only button.
        public static let iconHit: CGFloat = 24
        /// Symbol size in icon buttons and notices.
        public static let icon: CGFloat = 12
        /// The popover's width.
        public static let popoverWidth: CGFloat = 340
    }

    public enum Motion {
        public static var reduce: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }
        static func spring(_ r: Double, _ d: Double) -> Animation {
            reduce ? .easeOut(duration: 0.2) : .spring(response: r, dampingFraction: d)
        }
        public static var snappy: Animation { spring(0.28, 0.82) }
        public static var buddy: Animation { spring(0.42, 0.72) }
        public static var soft: Animation { spring(0.55, 0.90) }
        public static var pop: Animation { spring(0.32, 0.60) }
    }

    public enum Duration {
        public static let micro = 0.12, fast = 0.18, base = 0.24, slow = 0.40
    }

    public enum Buddy {
        public static let size: CGFloat = 28
        public static let tip = CGPoint(x: 3, y: 3)
        public static let tipToCenter = CGSize(width: 13, height: 13)
        public static let restOffset = CGSize(width: 24, height: 20)
        public static let breathPeriod: Double = 3.6
        public static func flightDuration(_ d: CGFloat) -> Double { min(max(Double(d) / 900, 0.55), 1.2) / speed.factor }

        /// How fast the companion glides to a target (Settings > Drawings).
        public enum Speed: String, CaseIterable, Sendable {
            case slow, normal, fast
            public var factor: Double { self == .slow ? 0.65 : self == .fast ? 1.6 : 1 }
        }
        nonisolated(unsafe) public static var speed: Speed = .normal
        public static func arcLift(_ d: CGFloat) -> CGFloat { min(d * 0.22, 110) }
        public static let trailSamples = 12
        public static let trailStep: Double = 0.022
        public static let maxTilt: Double = 40
        public static let pillGap: CGFloat = 22
    }

    public enum Accessibility {
        public static var increaseContrast: Bool { NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast }
        public static var reduceTransparency: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency }
    }
}

/// What the companion shows. One mapping from protocol labels, in one place.
public enum BuddyState: String, CaseIterable, Sendable {
    case idle, listening, thinking, working, waiting, paused, error, done

    public init(label: String) {
        switch label {
        case "Listening": self = .listening
        case "Thinking": self = .thinking
        case "Working": self = .working
        case "Paused": self = .paused
        case "Waiting for you": self = .waiting
        default: self = .idle
        }
    }

    public var word: String {
        switch self {
        case .idle: return ""
        case .listening: return "Listening"
        case .thinking: return "Thinking"
        case .working: return "Working"
        case .waiting: return "Waiting for you"
        case .paused: return "Paused"
        case .error: return "Error"
        case .done: return "Done"
        }
    }

    public var dot: Color {
        switch self {
        case .waiting, .paused: return Theme.Palette.hold
        case .error: return Theme.Palette.danger
        case .done: return Theme.Palette.success
        default: return Theme.Palette.accent
        }
    }
}

extension NSColor {
    convenience init(hex: UInt32, alpha: CGFloat = 1) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
    }
}

/// Material that honours Reduce Transparency and Increase Contrast.
public struct FloatingSurface<S: Shape>: ViewModifier {
    let shape: S
    let material: Material
    public func body(content: Content) -> some View {
        let solid = Theme.Accessibility.reduceTransparency || Theme.Accessibility.increaseContrast
            || ProcessInfo.processInfo.environment["SKYDIVE_SOLID"] == "1"
        content
            .background {
                if solid {
                    shape.fill(Theme.Palette.surface)
                } else {
                    shape.fill(material).overlay(shape.fill(Theme.Palette.materialTint))
                }
            }
            .overlay(shape.stroke(Theme.Accessibility.increaseContrast ? Theme.Palette.ink.opacity(0.35) : Theme.Palette.hairline,
                                  lineWidth: Theme.Accessibility.increaseContrast ? 1 : 0.5))
            .shadow(color: .black.opacity(0.16), radius: 9, y: 6)
            .shadow(color: .black.opacity(0.10), radius: 1, y: 1)
    }
}

extension View {
    public func floatingSurface<S: Shape>(_ shape: S, material: Material = .ultraThinMaterial) -> some View {
        modifier(FloatingSurface(shape: shape, material: material))
    }
}
