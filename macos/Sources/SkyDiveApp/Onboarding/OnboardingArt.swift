import AppKit
import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

// Decorative art for the onboarding sky band.
// All of it is hidden from VoiceOver; every fact it shows is also in text.

/// The tiles' white; a touch dimmer in Dark Mode so it doesn't glare on the night sky.
private let paper = Color(nsColor: NSColor(name: nil) { a in
    NSColor(hex: a.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? 0xF2F3F5 : 0xFFFFFF)
})
private let paperInk = Color(nsColor: NSColor(hex: 0x15171C))
private let paperInk2 = Color(nsColor: NSColor(hex: 0x50555F))
private let paperLine = Color(nsColor: NSColor(hex: 0xD5D8DE))
/// The app's action teal (`P.actionFill`): rings, checks and the caption pill.
private let teal = Color(nsColor: NSColor(hex: 0x0A7B87))

/// White chip on the sky, with an optional selected ring and check.
private struct SkyChip: View {
    let text: String
    var icon: String?
    var on = false
    var body: some View {
        HStack(spacing: 6) {
            if let icon { Image(systemName: icon).font(.system(size: 12, weight: .semibold)) }
            Text(text).font(.system(size: 13, weight: .semibold))
            if on { Image(systemName: "checkmark.circle.fill").font(.system(size: 12, weight: .bold)).foregroundStyle(teal) }
        }
        .foregroundStyle(paperInk)
        .padding(.horizontal, 12).frame(height: 28)
        .background(Capsule().fill(paper.opacity(on ? 1 : 0.88)))
        .overlay(Capsule().stroke(on ? teal : Color.clear, lineWidth: 2))
        .shadow(color: .black.opacity(0.12), radius: 6, y: 3)
        .fixedSize()
    }
}

/// A small app window on the sky.
private struct MiniWindow<Content: View>: View {
    var width: CGFloat
    var height: CGFloat
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 5) {
                ForEach([0xFF5F57, 0xFEBC2E, 0x28C840] as [UInt32], id: \.self) {
                    Circle().fill(Color(nsColor: NSColor(hex: $0))).frame(width: 8, height: 8)
                }
            }
            .padding(.leading, 10).padding(.top, 9)
            content.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .frame(width: width, height: height)
        .background(RoundedRectangle(cornerRadius: 10).fill(paper))
        .shadow(color: .black.opacity(0.16), radius: 14, y: 8)
    }
}

private func lines(_ widths: [CGFloat]) -> some View {
    VStack(alignment: .leading, spacing: 7) {
        ForEach(widths.indices, id: \.self) { i in Capsule().fill(Color.black.opacity(0.10)).frame(width: widths[i], height: 5) }
    }
}

struct ShareArt: View {
    let recipients: [String]
    let privateApp: String?
    var body: some View {
        HStack(spacing: 20) {
            ZStack {
                if privateApp != nil {
                    // Every other window is blacked out before anything is sent.
                    RoundedRectangle(cornerRadius: 9).fill(Color.black.opacity(0.82))
                        .frame(width: 120, height: 72).offset(x: -40, y: -12)
                    RoundedRectangle(cornerRadius: 9).fill(Color.black.opacity(0.82))
                        .frame(width: 96, height: 60).offset(x: 52, y: 18)
                }
                MiniWindow(width: 150, height: 84) {
                    HStack(alignment: .top, spacing: 7) {
                        RoundedRectangle(cornerRadius: 4).fill(Color.black.opacity(0.06)).frame(width: 40, height: 50)
                        lines([76, 62, 82, 46])
                    }
                    .padding(8)
                }
                Text(privateApp.map { "Only \($0)" } ?? "Your screen")
                    .font(.system(size: 11, weight: .bold)).foregroundStyle(paperInk)
                    .padding(.horizontal, 8).frame(height: 20)
                    .background(Capsule().fill(paper)).overlay(Capsule().stroke(paperLine))
                    .offset(y: 46)
            }
            HStack(spacing: 6) {
                ForEach(0..<5) { _ in Circle().fill(Color.white.opacity(0.9)).frame(width: 5, height: 5) }
                Image(systemName: "arrowtriangle.right.fill").font(.system(size: 12)).foregroundStyle(.white)
            }
            VStack(alignment: .leading, spacing: 6) {
                if recipients.isEmpty {
                    SkyChip(text: "This Mac only", icon: "desktopcomputer", on: true)
                } else {
                    ForEach(recipients.prefix(3), id: \.self) { SkyChip(text: $0, icon: "building.2.fill") }
                }
            }
        }
        .environment(\.colorScheme, .light)
    }
}

struct PermissionsArt: View {
    let granted: [Bool]
    var body: some View {
        HStack(spacing: 28) {
            tile("hand.tap.fill", "Act", granted[0])
            tile("rectangle.dashed.badge.record", "See", granted[1])
            tile("mic.fill", "Hear", granted[2])
        }
        .environment(\.colorScheme, .light)
    }

    func tile(_ icon: String, _ word: String, _ on: Bool) -> some View {
        VStack(spacing: 7) {
            Image(systemName: icon).font(.system(size: 26, weight: .semibold)).foregroundStyle(paperInk)
                .frame(width: 64, height: 64)
                .background(RoundedRectangle(cornerRadius: 16).fill(paper))
                .overlay(alignment: .topTrailing) {
                    Image(systemName: on ? "checkmark.circle.fill" : "circle.dashed")
                        .font(.system(size: 18, weight: .bold))
                        .foregroundStyle(on ? Color(nsColor: NSColor(hex: 0x137A50)) : paperInk2)
                        .background(Circle().fill(paper))
                        .offset(x: 7, y: -7)
                }
                .shadow(color: .black.opacity(0.14), radius: 10, y: 5)
            Text(word).font(.system(size: 12, weight: .bold)).foregroundStyle(paperInk)
                .padding(.horizontal, 8).frame(height: 20).background(Capsule().fill(paper.opacity(0.9)))
        }
    }
}

/// The practice directory with the companion doing the search (first try).
struct PracticeStage: View {
    let phase: GuidePhase

    // Stage coordinates (560 x 120): the card's search field and button
    // (top 12, header 16, gap 8, field 28 high).
    static let card = CGRect(x: 96, y: 10, width: 352, height: 100)
    static let field = CGPoint(x: 96 + 14 + 140, y: 10 + 12 + 16 + 8 + 14)
    /// Near the button's right edge, so the companion does not hide its label.
    static let search = CGPoint(x: 96 + 14 + 220 + 8 + 69, y: 10 + 12 + 16 + 8 + 20)
    static let rest = CGPoint(x: 486, y: 78)

    var query: String { phase.rawValue >= GuidePhase.typing.rawValue ? "Jev" : "" }
    var result: String { phase == .done ? "Results for Jev: Jev Lindqvist" : "No search yet" }

    var target: CGPoint {
        switch phase {
        case .idle, .asked: return Self.rest
        case .clickField, .typing: return Self.field
        case .pressSearch, .done: return Self.search
        }
    }

    var buddy: BuddyState {
        switch phase {
        case .idle: return .idle
        case .asked: return .thinking
        case .clickField, .typing, .pressSearch: return .working
        case .done: return .done
        }
    }

    var body: some View {
        ZStack(alignment: .topLeading) {
            Color.clear
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 5) {
                    ForEach([0xFF5F57, 0xFEBC2E, 0x28C840] as [UInt32], id: \.self) {
                        Circle().fill(Color(nsColor: NSColor(hex: $0))).frame(width: 9, height: 9)
                    }
                    Text("Practice: Directory").font(.system(size: 12, weight: .semibold)).foregroundStyle(paperInk).padding(.leading, 6)
                }
                .frame(height: 16)
                HStack(spacing: 8) {
                    HStack(spacing: 6) {
                        Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(paperInk2)
                        Text(query.isEmpty ? "Search people" : query).font(.system(size: 13))
                            .foregroundStyle(query.isEmpty ? paperInk2 : paperInk)
                        Spacer()
                    }
                    .padding(.horizontal, 9).frame(width: 220, height: 28)
                    .background(RoundedRectangle(cornerRadius: 7).fill(paper))
                    .overlay(RoundedRectangle(cornerRadius: 7).stroke(phase == .clickField || phase == .typing ? teal : paperLine,
                                                                      lineWidth: phase == .clickField || phase == .typing ? 2 : 1))
                    Text("Search").font(.system(size: 13, weight: .semibold)).foregroundStyle(paperInk)
                        .frame(width: 72, height: 28)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color(nsColor: NSColor(hex: 0xEEF0F3))))
                        .overlay(RoundedRectangle(cornerRadius: 7).stroke(phase == .pressSearch ? teal : paperLine,
                                                                          lineWidth: phase == .pressSearch ? 2 : 1))
                }
                HStack(spacing: 6) {
                    if phase == .done {
                        Image(systemName: "checkmark.circle.fill").foregroundStyle(Color(nsColor: NSColor(hex: 0x137A50)))
                    }
                    Text(result).font(.system(size: 12)).foregroundStyle(paperInk2)
                }
            }
            .padding(.horizontal, 14).padding(.top, 12)
            .frame(width: Self.card.width, height: Self.card.height, alignment: .topLeading)
            .background(RoundedRectangle(cornerRadius: 12).fill(paper))
            .shadow(color: .black.opacity(0.18), radius: 18, y: 10)
            .offset(x: Self.card.minX, y: Self.card.minY)

            if phase == .asked {
                Text("\u{201C}Search the directory for Jev\u{201D}")
                    .font(.system(size: 13, weight: .semibold)).foregroundStyle(paperInk)
                    .padding(.horizontal, 12).frame(height: 32)
                    .background(Capsule().fill(paper))
                    .shadow(color: .black.opacity(0.14), radius: 8, y: 4)
                    .fixedSize()
                    .offset(x: 330, y: 70)
            }
            // The companion's tip sits on the target.
            BuddyView(state: buddy).scaleEffect(1.4)
                .frame(width: 28, height: 28)
                .offset(x: target.x - 4, y: target.y - 4)
            if phase.running && phase != .asked {
                Text(phase.caption).font(.system(size: 12, weight: .semibold)).foregroundStyle(.white)
                    .padding(.horizontal, 10).frame(height: 26)
                    .background(Capsule().fill(teal))
                    .fixedSize()
                    .offset(x: target.x + 30, y: target.y + 22)
            }
        }
        .frame(width: OnboardingView.size.width, height: OnboardingView.heroHeight)
        .environment(\.colorScheme, .light)
    }
}
