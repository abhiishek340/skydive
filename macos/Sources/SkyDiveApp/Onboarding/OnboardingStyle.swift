import AppKit
import SkyDiveDesktop
import SwiftUI

/// Onboarding look. Colours come from the app's one design system
/// (`Theme.Chrome`, `P`); only the sky band and the hero text on it are
/// onboarding's own. ContrastTests checks every pair drawn.
enum OB {
    // Legacy names (WS1 shims) for the app tokens; new code uses `P` directly.
    static let ink = P.text
    static let ink2 = P.secondaryText
    static let surface = P.controlBackground
    static let card = P.fill
    static let cardOn = P.accentSoft
    static let action = P.actionFill
    static let actionText = Color.white
    static let accentText = P.accentText
    static let ok = P.successText
    static let line = P.separator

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

// MARK: - VoiceOver

/// What the onboarding views gave VoiceOver while rendering. Tests turn it on,
/// render each screen and check that every control has a label and a hint.
@MainActor
enum OBAccessibilityLog {
    struct Entry: Equatable { let label: String; let hint: String?; let control: Bool }
    static var recording = false
    static var entries: [Entry] = []
}

extension View {
    /// A control: label and hint for VoiceOver (and the onboarding accessibility test).
    @MainActor
    func obControl(_ label: String, hint: String, value: String? = nil) -> some View {
        if OBAccessibilityLog.recording { OBAccessibilityLog.entries.append(.init(label: label, hint: hint, control: true)) }
        return accessibilityLabel(label).accessibilityHint(hint).accessibilityValue(value ?? "")
    }

    /// Something VoiceOver reads that is not a control (a heading, a status).
    @MainActor
    func obLabel(_ label: String) -> some View {
        if OBAccessibilityLog.recording { OBAccessibilityLog.entries.append(.init(label: label, hint: nil, control: false)) }
        return accessibilityLabel(label)
    }
}

// MARK: - Legacy controls (WS1 shims over native controls)
//
// The onboarding's custom buttons, switch, segments and keycap are gone;
// these names now draw native controls in the app's style. New code uses
// `.buttonStyle(.primaryAction)` / `.secondaryAction` / `LinkButton()`,
// `Toggle` with `.toggleStyle(.switch)`, `Picker(.segmented)` and `Keycap`.

/// Legacy: `.buttonStyle(.primaryAction)` at `.large` size.
struct OBPrimaryButton: PrimitiveButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button(configuration).buttonStyle(.borderedProminent).tint(P.actionFill).controlSize(.large)
    }
}

/// Legacy: `.buttonStyle(.secondaryAction)` at `.large` size.
struct OBSecondaryButton: PrimitiveButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button(configuration).buttonStyle(.bordered).controlSize(.large)
    }
}

/// Legacy: a borderless text button (Back, Skip, links).
struct OBTextButton: PrimitiveButtonStyle {
    var accent = false
    func makeBody(configuration: Configuration) -> some View {
        Button(configuration).buttonStyle(.borderless).foregroundStyle(accent ? P.accentText : P.secondaryText)
    }
}

/// A selectable card: icon, title, one line, and who gets the data. The
/// selected card has a thick border and a "Selected" tag, not colour alone.
struct OBChoiceCard: View {
    let icon: String
    let title: String
    let line: String
    var footnote: String?
    let selected: Bool
    var enabled = true
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 10) {
                    Image(systemName: icon).font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(selected ? OB.actionText : OB.ink)
                        .frame(width: 30, height: 30)
                        .background(RoundedRectangle(cornerRadius: 8).fill(selected ? OB.action : OB.surface))
                        .accessibilityHidden(true)
                    Text(title).font(.system(.title3, weight: .semibold)).foregroundStyle(OB.ink)
                    Spacer(minLength: 4)
                    if selected {
                        Label("Selected", systemImage: "checkmark.circle.fill")
                            .font(.system(.callout, weight: .semibold)).foregroundStyle(OB.accentText)
                            .labelStyle(.titleAndIcon)
                    }
                }
                Text(line).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
                if let footnote {
                    Text(footnote).font(.system(.callout, weight: .semibold)).foregroundStyle(OB.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(12)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(RoundedRectangle(cornerRadius: 14).fill(selected ? OB.cardOn : OB.card))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(selected ? OB.action : OB.line, lineWidth: selected ? 2.5 : 1))
            .contentShape(RoundedRectangle(cornerRadius: 14))
            .opacity(enabled ? 1 : 0.6)
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .ignore)
        .obControl(title, hint: [line, footnote].compactMap { $0 }.joined(separator: ". "),
                   value: selected ? "Selected" : "Not selected")
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
    }
}

/// Legacy: a native segmented picker. Each option is still labelled
/// "Label: Option" for VoiceOver.
struct OBSegments<V: Hashable>: View {
    let label: String
    let options: [(value: V, title: String)]
    @Binding var selection: V
    var enabled = true

    var body: some View {
        Picker(label, selection: $selection) {
            ForEach(options.indices, id: \.self) { i in
                let o = options[i]
                Text(o.title).tag(o.value)
                    .obControl("\(label): \(o.title)", hint: "Choose \(o.title) for \(label.lowercased())",
                               value: o.value == selection ? "Selected" : "Not selected")
            }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .fixedSize()
        .disabled(!enabled)
        .accessibilityLabel(label)
    }
}

/// Legacy: a native switch with its title (and an optional detail line).
struct OBSwitch: View {
    let title: String
    var detail: String?
    @Binding var isOn: Bool
    var hint: String

    var body: some View {
        HStack(spacing: Theme.Space.m) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(T.body)
                if let detail {
                    Text(detail).font(T.secondary).foregroundStyle(P.secondaryText).fixedSize(horizontal: false, vertical: true)
                }
            }
            .accessibilityHidden(true)
            Spacer(minLength: Theme.Space.s)
            Toggle(title, isOn: $isOn)
                .toggleStyle(.switch)
                .labelsHidden()
                .tint(P.actionFill)
                .obControl(title, hint: hint, value: isOn ? "On" : "Off")
        }
    }
}

/// A status: a green check and the word when on; an empty circle when off.
struct OBStatusTag: View {
    let on: Bool
    var onText = "On"
    var offText = "Off"
    var body: some View {
        Label {
            Text(on ? onText : offText).foregroundStyle(on ? P.text : P.secondaryText)
        } icon: {
            Image(systemName: on ? "checkmark.circle.fill" : "circle").foregroundStyle(on ? P.success : P.tertiaryText)
        }
        .font(T.secondary)
    }
}

/// Legacy: `Keycap`.
struct OBKeycap: View {
    let text: String
    var small = false
    var body: some View { Keycap(text: text) }
}
