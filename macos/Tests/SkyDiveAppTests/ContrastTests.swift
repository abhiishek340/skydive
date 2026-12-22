import AppKit
import SkyDiveDesktop
import SwiftUI
import Testing
@testable import SkyDiveApp

// WCAG 2.1 AA for the one design system (Theme.Chrome, `P`): text at
// 4.5:1, controls and fills at 3:1 (1.4.11), in light, dark and, where macOS
// lets a test build them, the Increase Contrast appearances. Colours are
// resolved the way AppKit draws them, so system colours are checked as
// drawn and custom ones as declared.

private struct RGBA { var r, g, b, a: Double }

private let appearances: [(String, NSAppearance)] = [
    NSAppearance.Name.aqua, .darkAqua, .accessibilityHighContrastAqua, .accessibilityHighContrastDarkAqua,
].compactMap { name in
    // macOS hands back plain Aqua for the Increase Contrast names outside a
    // real session; check only the appearances actually built.
    NSAppearance(named: name).flatMap { $0.name == name ? (name.rawValue, $0) : nil }
}

private func resolve(_ color: NSColor, in appearance: NSAppearance) -> RGBA {
    var out = RGBA(r: 0, g: 0, b: 0, a: 1)
    appearance.performAsCurrentDrawingAppearance {
        let c = color.usingColorSpace(.sRGB) ?? .black
        out = RGBA(r: Double(c.redComponent), g: Double(c.greenComponent), b: Double(c.blueComponent), a: Double(c.alphaComponent))
    }
    return out
}

/// `top` drawn over the opaque `bottom`.
private func over(_ top: RGBA, _ bottom: RGBA) -> RGBA {
    RGBA(r: top.r * top.a + bottom.r * (1 - top.a), g: top.g * top.a + bottom.g * (1 - top.a),
         b: top.b * top.a + bottom.b * (1 - top.a), a: 1)
}

private func luminance(_ c: RGBA) -> Double {
    func ch(_ v: Double) -> Double { v <= 0.03928 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4) }
    return 0.2126 * ch(c.r) + 0.7152 * ch(c.g) + 0.0722 * ch(c.b)
}

private func contrast(_ a: RGBA, _ b: RGBA) -> Double {
    let la = luminance(a), lb = luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
}

private func rgba(_ hex: UInt32) -> RGBA {
    RGBA(r: Double((hex >> 16) & 0xFF) / 255, g: Double((hex >> 8) & 0xFF) / 255, b: Double(hex & 0xFF) / 255, a: 1)
}

/// Contrast of `text` on `background`, as drawn in `appearance`.
private func ratio(_ text: Color, on background: NSColor, _ appearance: NSAppearance) -> Double {
    let bg = over(resolve(background, in: appearance), RGBA(r: 1, g: 1, b: 1, a: 1))
    return contrast(over(resolve(NSColor(text), in: appearance), bg), bg)
}

@Test func wcagMathIsRight() {
    #expect(abs(contrast(rgba(0x000000), rgba(0xFFFFFF)) - 21) < 0.01)
    #expect(appearances.count >= 2)
}

@Test func textColoursMeetAAOnEveryBackground() {
    let texts: [(String, Color)] = [
        ("text", P.text), ("secondary text", P.secondaryText), ("accent text", P.accentText),
        ("danger text", P.dangerText), ("success text", P.successText),
    ]
    // Plus every custom text colour in its Increase Contrast variant, on white and on near-black.
    for pair in [P.Hex.secondaryText, P.Hex.accentText, P.Hex.dangerText, P.Hex.successText] {
        #expect(contrast(rgba(pair.hcLight), rgba(0xFFFFFF)) >= 7)
        #expect(contrast(rgba(pair.hcDark), rgba(0x1E1E1E)) >= 7)
    }
    let backgrounds: [(String, NSColor)] = [("window", .windowBackgroundColor), ("control", .controlBackgroundColor)]
    for (aName, appearance) in appearances {
        for (tName, text) in texts {
            for (bName, bg) in backgrounds {
                let r = ratio(text, on: bg, appearance)
                #expect(r >= 4.5, "\(tName) on \(bName), \(aName): \(r)")
            }
        }
    }
}

@Test func filledButtonsReadAndStandOut() {
    for (aName, appearance) in appearances {
        // White label on the filled button: text, 4.5:1.
        let fill = resolve(NSColor(P.actionFill), in: appearance)
        #expect(contrast(rgba(0xFFFFFF), fill) >= 4.5, "button text, \(aName)")
        // The button against the window: a control, 3:1.
        let window = resolve(.windowBackgroundColor, in: appearance)
        #expect(contrast(fill, window) >= 3, "button on window, \(aName)")
    }
}

@Test func customColoursAreDrawnAsDeclared() {
    let pairs: [(String, Theme.HexPair, Color)] = [
        ("actionFill", P.Hex.actionFill, P.actionFill), ("accentText", P.Hex.accentText, P.accentText),
        ("secondaryText", P.Hex.secondaryText, P.secondaryText),
        ("dangerText", P.Hex.dangerText, P.dangerText), ("successText", P.Hex.successText, P.successText),
    ]
    for (name, pair, color) in pairs {
        for (aName, appearance) in appearances {
            let dark = aName.contains("Dark")
            let high = aName.contains("HighContrast")
            let want = rgba(pair.hex(dark: dark, highContrast: high))
            let got = resolve(NSColor(color), in: appearance)
            #expect(abs(got.r - want.r) < 0.01 && abs(got.g - want.g) < 0.01 && abs(got.b - want.b) < 0.01, "\(name), \(aName)")
        }
    }
}

@Test func heroTextOnTheSkyMeetsAA() {
    // The onboarding hero words sit on the sky; every stop of it passes AA.
    for stop in OB.skyLight { #expect(contrast(rgba(OB.heroInkHex.light), rgba(stop)) >= 4.5) }
    for stop in OB.skyDark { #expect(contrast(rgba(OB.heroInkHex.dark), rgba(stop)) >= 4.5) }
}

@Test func onboardingUsesTheAppTealNotItsOldOrange() {
    // One visual system: onboarding's filled controls are the app's action colour.
    for (_, appearance) in appearances {
        let a = resolve(NSColor(OB.action), in: appearance), b = resolve(NSColor(P.actionFill), in: appearance)
        #expect(abs(a.r - b.r) < 0.01 && abs(a.g - b.g) < 0.01 && abs(a.b - b.b) < 0.01)
    }
}
