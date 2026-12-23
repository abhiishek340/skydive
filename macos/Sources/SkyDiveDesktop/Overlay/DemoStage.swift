import AppKit
import SwiftUI

/// A self-contained backdrop for overlay demos and screenshots: an Altitude
/// sky with a small search card, so captures never include the user's own
/// windows. Used by `skydive-agent overlay-demo` and the app's onboarding preview.
public struct DemoStageView: View {
    @ObservedObject var card: DemoCard
    public init(card: DemoCard) { self.card = card }

    public var body: some View {
        ZStack {
            Theme.Gradient.horizon
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 6) {
                    Circle().fill(Color(nsColor: NSColor(hex: 0xFF5F57))).frame(width: 11, height: 11)
                    Circle().fill(Color(nsColor: NSColor(hex: 0xFEBC2E))).frame(width: 11, height: 11)
                    Circle().fill(Color(nsColor: NSColor(hex: 0x28C840))).frame(width: 11, height: 11)
                    Spacer()
                }
                Text("Directory").font(Theme.Typography.title).foregroundStyle(Color(nsColor: NSColor(hex: 0x15171C)))
                HStack(spacing: 8) {
                    HStack(spacing: 6) {
                        Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(.gray)
                        Text(card.query.isEmpty ? "Search" : card.query)
                            .font(Theme.Typography.body)
                            .foregroundStyle(card.query.isEmpty ? Color.gray : Color(nsColor: NSColor(hex: 0x15171C)))
                        Spacer()
                    }
                    .padding(.horizontal, 8)
                    .frame(width: 220, height: 26)
                    .background(RoundedRectangle(cornerRadius: 7).fill(.white))
                    .overlay(RoundedRectangle(cornerRadius: 7).stroke(card.query.isEmpty ? Color.black.opacity(0.12) : Color.black.opacity(0.35), lineWidth: card.query.isEmpty ? 0.5 : 1.5))
                    Text("Search").font(Theme.Typography.headline).foregroundStyle(Color(nsColor: NSColor(hex: 0x15171C)))
                        .padding(.horizontal, 10).frame(height: 26)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color(nsColor: NSColor(hex: 0xF2F3F5))))
                        .overlay(RoundedRectangle(cornerRadius: 7).stroke(Color.black.opacity(0.12), lineWidth: 0.5))
                }
                Text(card.result).font(.system(size: 12)).foregroundStyle(Color(nsColor: NSColor(hex: 0x5A606C)))
                Spacer()
            }
            .padding(16)
            .frame(width: 360, height: 190)
            .background(
                RoundedRectangle(cornerRadius: 12).fill(.white)
                    .shadow(color: Color(white: 0, opacity: 0.18), radius: 20, y: 12)
            )
            .environment(\.colorScheme, .light)
            .offset(x: -60, y: -20)
        }
    }
}

public final class DemoCard: ObservableObject {
    @Published public var query = ""
    @Published public var result = "No search yet"
    public init() {}
}

/// Every buddy state side by side, with its pill, like the design strip.
public struct BuddySheetView: View {
    public init() {}
    let states: [(BuddyState, String, String)] = [
        (.idle, "Idle", "Follows your cursor"),
        (.listening, "Listening", "Rings follow your voice"),
        (.thinking, "Thinking", "A light shimmer"),
        (.working, "Working", "Flies, leaves a trail"),
        (.paused, "Paused", "Amber and still"),
        (.error, "Can't find Search", "One shake, plain words"),
        (.done, "Done", "Landed, verified"),
    ]

    public var body: some View {
        TimelineView(.animation) { ctx in
            let t = ctx.date.timeIntervalSinceReferenceDate
            HStack(spacing: 12) {
                ForEach(states, id: \.0) { s in
                    VStack(spacing: 0) {
                        ZStack {
                            Theme.Palette.surfaceSunken
                            VStack(spacing: 14) {
                                BuddyView(state: s.0, micLevel: 0.45 + 0.35 * sin(t * 5), time: t, breath: 0)
                                    .scaleEffect(1.6)
                                    .frame(width: 48, height: 48)
                                if s.0 != .idle {
                                    LabelPill(state: s.0, text: s.1, time: t, onStop: {})
                                } else {
                                    Color.clear.frame(height: 26)
                                }
                            }
                        }
                        .frame(height: 120)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(s.0 == .error ? "Error" : s.1).font(Theme.Typography.headline).foregroundStyle(Theme.Palette.ink)
                            Text(s.2).font(Theme.Typography.callout).foregroundStyle(Theme.Palette.ink2)
                        }
                        .frame(maxWidth: .infinity, minHeight: 40, maxHeight: 40, alignment: .topLeading)
                        .padding(10)
                    }
                    .frame(width: 184)
                    .background(Theme.Palette.surface)
                    .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.card))
                    .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(Theme.Palette.hairline, lineWidth: 0.5))
                }
            }
            .padding(16)
            .background(Theme.Palette.surfaceSunken)
        }
    }
}

/// The overlay's cards and pills over three backgrounds (a light window, a
/// dark one, a bright photo-like gradient), for design review: contrast,
/// the "SkyDive" header that keeps a note from passing for a system alert,
/// and long text that must cut with "…" instead of stretching a pill.
public struct CardSheetView: View {
    public init() {}

    static let answer = """
        ## Next meeting
        **Design review** at 3 pm with Sam and Jev, in the Kitehouse room.
        - Bring the onboarding screens
        - 30 minutes
        """

    public var body: some View {
        HStack(alignment: .top, spacing: 0) {
            column(Color(white: 0.97)) {
                NoteCard(text: "Click Send when the draft looks right.", icon: "hand.point.up.left.fill", accent: Theme.Palette.accent)
                    .frame(width: DrawMetrics.cardWidth)
                ConfirmPill(summary: "Press Search", remaining: 2.2, total: 3, onApprove: {}, onCancel: {})
                LabelPill(state: .working, text: "Typing in Search", time: 0, onStop: {})
            }
            column(Color(red: 0.11, green: 0.12, blue: 0.15)) {
                ConfirmPill(summary: "Send the weekly report to everyone on the Design team list", remaining: 4.6, total: 5,
                            onApprove: {}, onCancel: {})
                LabelPill(state: .error, text: "Blocked by Notification Center and another app", time: 0, onStop: {})
                LabelPill(state: .waiting, text: "Waiting for you", time: 0, onStop: {})
            }
            column(LinearGradient(colors: [Color(red: 0.98, green: 0.55, blue: 0.25), Color(red: 0.20, green: 0.45, blue: 0.85)],
                                  startPoint: .topLeading, endPoint: .bottomTrailing)) {
                AnswerCard(text: Self.answer, icon: nil, accent: Theme.Palette.accent)
                    .fixedSize(horizontal: false, vertical: true)  // as DrawLayerContent places it
            }
        }
    }

    func column<B: View, C: View>(_ background: B, @ViewBuilder _ content: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 20) { content() }
            .padding(28)
            // Wide enough for a two-line confirm pill (text cap + Cancel + Allow);
            // at 460 its Allow ran under the next column.
            .frame(width: 540, height: 320, alignment: .topLeading)
            .background(background)
    }
}
