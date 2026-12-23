import AppKit
import SkyDiveDesktop
import SwiftUI

/// Onboarding's own look: only the sky band and the hero text on it. Every
/// other colour, font and control is the app's (`P`, `T`, native controls).
/// ContrastTests checks the hero text on every stop of the sky.
enum OB {
    /// Hero text on the sky band.
    static let heroInkHex = Theme.HexPair(0x15171C, 0xFFFFFF)
    static let heroInk = heroInkHex.color

    /// The sky band: day in light mode, dusk in dark mode. Hero text sits on
    /// its lightest (light) or darkest (dark) stop; both are checked.
    static let skyLight: [UInt32] = [0xA9C6F2, 0xD3DCEF, 0xF8D9C2, 0xF6BE9E]
    static let skyDark: [UInt32] = [0x121A33, 0x1E2747, 0x3B2E4A, 0x5A3542]

    static func sky(_ scheme: ColorScheme) -> LinearGradient {
        LinearGradient(colors: (scheme == .dark ? skyDark : skyLight).map { Color(nsColor: NSColor(hex: $0)) },
                       startPoint: .top, endPoint: .bottom)
    }
}

extension NSColor {
    convenience init(hex: UInt32) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
    }
}

// MARK: - Layout

/// Rows in one rounded group, the look of a grouped `Form`: a quiet fill and
/// a hairline edge. Put a `RowDivider` between rows. Used where a `Form`
/// would bring its own scrolling and margins (the pages scroll as a whole).
struct GroupedRows<Content: View>: View {
    @ViewBuilder var content: Content

    var body: some View {
        VStack(spacing: 0) { content }
            .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.fill))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).strokeBorder(P.separator, lineWidth: 0.5))
    }
}

/// The inset divider between two `GroupedRows` rows.
struct RowDivider: View {
    var inset: CGFloat = Theme.Space.m
    var body: some View { Divider().padding(.leading, inset).accessibilityHidden(true) }
}

/// "Step 2 of 4" as four dots: the current page is a wider capsule (shape,
/// not colour alone), finished pages are filled, the rest are faint.
struct PageDots: View {
    let current: Int
    let count: Int
    let label: String

    var body: some View {
        HStack(spacing: Theme.Space.s) {
            ForEach(0..<count, id: \.self) { i in
                Capsule()
                    .fill(i == current ? P.accent : i < current ? P.secondaryText : P.tertiaryText.opacity(0.6))
                    .frame(width: i == current ? 18 : 6, height: 6)
            }
        }
        .accessibilityElement(children: .ignore)
        .obLabel(label)
    }
}

// MARK: - VoiceOver

/// What the onboarding views gave VoiceOver while rendering. Tests turn it on,
/// render each screen and check that every control has a label and a hint.
@MainActor
enum OBAccessibilityLog {
    struct Entry: Equatable { let label: String; let hint: String?; var value: String? = nil; let control: Bool }
    static var recording = false
    static var entries: [Entry] = []
}

extension View {
    /// A control: label and hint for VoiceOver (and the onboarding accessibility test).
    @MainActor
    func obControl(_ label: String, hint: String, value: String? = nil) -> some View {
        if OBAccessibilityLog.recording { OBAccessibilityLog.entries.append(.init(label: label, hint: hint, value: value, control: true)) }
        // No value given: the control keeps its own (an empty one would hide
        // whether the key field holds anything).
        return accessibilityLabel(label).accessibilityHint(hint).modifier(OBOptionalValue(value: value))
    }

    /// Something VoiceOver reads that is not a control (a heading, a status).
    @MainActor
    func obLabel(_ label: String) -> some View {
        if OBAccessibilityLog.recording { OBAccessibilityLog.entries.append(.init(label: label, hint: nil, control: false)) }
        return accessibilityLabel(label)
    }
}

private struct OBOptionalValue: ViewModifier {
    let value: String?
    func body(content: Content) -> some View {
        if let value { content.accessibilityValue(value) } else { content }
    }
}
