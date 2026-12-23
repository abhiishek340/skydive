import SkyDiveCore
import SwiftUI

/// The companion's outline: SkyDive's delta-wing mark (SkyDiveMark) in a 28 pt box,
/// tip at (3, 3), which is the hotspot.
public struct MarkShape: Shape {
    public init() {}
    public func path(in rect: CGRect) -> Path {
        let k = rect.width / SkyDiveMark.box
        var path = Path()
        for (i, v) in SkyDiveMark.outline.enumerated() {
            let pt = CGPoint(x: rect.minX + v.x * k, y: rect.minY + v.y * k)
            if i == 0 { path.move(to: pt) } else { path.addLine(to: pt) }
        }
        path.closeSubpath()
        return path
    }
}

/// Inner glyph: pause bars, check or "!".
struct BuddyGlyph: View {
    let state: BuddyState
    var body: some View {
        Group {
            switch state {
            case .paused, .waiting:
                HStack(spacing: 2.2) {
                    RoundedRectangle(cornerRadius: 0.8).frame(width: 2.2, height: 7)
                    RoundedRectangle(cornerRadius: 0.8).frame(width: 2.2, height: 7)
                }
            case .error:
                Text("!").font(.system(size: 10, weight: .heavy))
            case .done:
                Image(systemName: "checkmark").font(.system(size: 7.5, weight: .heavy))
            default:
                EmptyView()
            }
        }
        .foregroundStyle(.white)
        .position(x: 16, y: 16)
        .transition(.scale.combined(with: .opacity))
    }
}

/// The companion body with its state effects. 28 x 28, tip at (3, 3).
public struct BuddyView: View {
    public let state: BuddyState
    public var micLevel: Double = 0
    public var time: Double = 0
    public var breath: Double = 0
    public var burst: Double? = nil  // seconds since a done burst started

    public init(state: BuddyState, micLevel: Double = 0, time: Double = 0, breath: Double = 0, burst: Double? = nil) {
        self.state = state
        self.micLevel = micLevel
        self.time = time
        self.breath = breath
        self.burst = burst
    }

    var glow: (Color, CGFloat, CGFloat) {
        switch state {
        case .waiting, .paused: return (Theme.Palette.hold.opacity(0.45), 7, 4)
        case .error: return (Theme.Palette.danger.opacity(0.4), 6, 4)
        case .working: return (Theme.Palette.accent.opacity(0.55), 10, 6)
        default: return (Theme.Palette.accent.opacity(0.40), 6, 4)
        }
    }

    public var body: some View {
        let reduce = Theme.Motion.reduce
        ZStack {
            if state == .listening {
                let lv = micLevel
                Circle().stroke(Theme.Palette.accent, lineWidth: 1.6)
                    .frame(width: 22, height: 22)
                    .scaleEffect(reduce ? 1.3 : 1 + lv * 0.9)
                    .opacity(reduce ? 0.2 + lv * 0.5 : 0.55)
                    .position(x: 16, y: 16)
                if !reduce {
                    Circle().stroke(Theme.Palette.accent, lineWidth: 1.2)
                        .frame(width: 22, height: 22)
                        .scaleEffect(1.3 + lv * 1.3)
                        .opacity(0.22)
                        .position(x: 16, y: 16)
                }
            }
            if let b = burst, b < 0.6 {
                Circle().stroke(Theme.Palette.success, lineWidth: 2)
                    .frame(width: 22, height: 22)
                    .scaleEffect(0.6 + 1.6 * (b / 0.6))
                    .opacity(0.5 * (1 - b / 0.6))
                    .position(x: 16, y: 16)
            }
            // Two stacked fills so state colour crossfades instead of interpolating gradients.
            MarkShape().fill(Theme.Gradient.body(for: .idle)).opacity(state.usesCanopy ? 1 : 0)
            MarkShape().fill(Theme.Gradient.body(for: state)).opacity(state.usesCanopy ? 0 : 1)
            if state == .thinking && !reduce {
                ShimmerBand(time: time).frame(width: 28, height: 28).clipped().mask(MarkShape())
            }
            Ellipse().fill(.white.opacity(0.35)).frame(width: 9, height: 6)
                .rotationEffect(.degrees(-45)).position(x: 12.5, y: 12.5)
            if Theme.Accessibility.increaseContrast {
                MarkShape().stroke(Theme.Palette.ink.opacity(0.6), lineWidth: 2.6)
            }
            MarkShape().stroke(.white.opacity(0.95), lineWidth: 1.6)
            BuddyGlyph(state: state)
        }
        .frame(width: 28, height: 28)
        .compositingGroup()
        .shadow(color: glow.0, radius: glow.1, y: glow.2)
        .scaleEffect(1 + 0.035 * breath, anchor: UnitPoint(x: 16 / 28, y: 16 / 28))
        .offset(y: -1.5 * breath)
        .animation(.easeInOut(duration: Theme.Duration.fast), value: state)
        .accessibilityHidden(true)
    }
}

extension BuddyState {
    var usesCanopy: Bool { !(self == .waiting || self == .paused || self == .error) }
}

/// A light band sweeping across at 115 degrees every 1.1 s.
struct ShimmerBand: View {
    let time: Double
    var body: some View {
        let phase: Double = time.truncatingRemainder(dividingBy: 1.1) / 1.1
        let colors: [Color] = [Color.clear, Color.white.opacity(0.8), Theme.Palette.info.opacity(0.5), Color.clear]
        let x: CGFloat = -24 + 48 * CGFloat(phase)
        return LinearGradient(colors: colors, startPoint: .leading, endPoint: .trailing)
            .frame(width: 14, height: 48)
            .rotationEffect(.degrees(25))
            .offset(x: x)
            .frame(width: 28, height: 28)
    }
}

/// Capsule under the buddy: state dot, word, and a trailing button: Stop
/// while a task is under way, a dismiss ✕ on an error, nothing once done.
public struct LabelPill: View {
    public let state: BuddyState
    public let text: String
    public var time: Double = 0
    public var onStop: () -> Void
    public var onDismiss: () -> Void

    public init(state: BuddyState, text: String, time: Double = 0, onStop: @escaping () -> Void,
                onDismiss: @escaping () -> Void = {}) {
        self.state = state
        self.text = text
        self.time = time
        self.onStop = onStop
        self.onDismiss = onDismiss
    }

    /// The states where there is something running to stop.
    static func stoppable(_ s: BuddyState) -> Bool {
        [.listening, .thinking, .working, .waiting, .paused].contains(s)
    }

    public var body: some View {
        HStack(spacing: 8) {
            Circle().fill(state.dot).frame(width: 6, height: 6)
                .opacity(state == .listening && !Theme.Motion.reduce ? 0.7 + 0.3 * cos(2 * .pi * time / 1.2) : 1)
                .accessibilityHidden(true)  // the word says the state
            CappedWidth(max: PillMetrics.textMax) { labelText }.help(text)
            if Self.stoppable(state) {
                pillButton(action: onStop, help: "Stop (Esc Esc)", label: "Stop task") {
                    RoundedRectangle(cornerRadius: 1.5).fill(Theme.Palette.ink).frame(width: 7, height: 7)
                }
            } else if state == .error {
                pillButton(action: onDismiss, help: "Dismiss", label: "Dismiss") {
                    Image(systemName: "xmark").font(.system(size: 8, weight: .bold)).foregroundStyle(Theme.Palette.ink)
                }
            }
        }
        .padding(.leading, 12)
        .padding(.trailing, Self.stoppable(state) || state == .error ? 4 : 12)
        .padding(.vertical, 4)
        .frame(minHeight: 26)
        .floatingSurface(Capsule(), material: .ultraThinMaterial)
        .fixedSize()
        // Contain, not combine: Stop stays its own button for VoiceOver.
        .accessibilityElement(children: .contain)
        .accessibilityLabel("SkyDive, \(text)")
    }

    private func pillButton<G: View>(action: @escaping () -> Void, help: String, label: String,
                                     @ViewBuilder glyph: () -> G) -> some View {
        Button(action: action) {
            ZStack {
                Circle().fill(Theme.Palette.ink.opacity(0.10))
                glyph()
            }
            .frame(width: 18, height: 18)
            .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .help(help)
        .accessibilityLabel(label)
    }

    @ViewBuilder var labelText: some View {
        // An error is read, not glanced at: it may wrap to a second line.
        let t = Text(text).font(PillMetrics.text).foregroundStyle(Theme.Palette.ink)
            .lineLimit(state == .error ? 2 : 1).fixedSize(horizontal: false, vertical: true)
        if state == .thinking && !Theme.Motion.reduce {
            let phase = time.truncatingRemainder(dividingBy: 1.1) / 1.1
            t.overlay(
                LinearGradient(stops: [.init(color: .clear, location: max(0, phase - 0.25)),
                                       .init(color: Theme.Palette.info, location: phase),
                                       .init(color: .clear, location: min(1, phase + 0.25))],
                               startPoint: .leading, endPoint: .trailing)
                    .mask(t)
            )
        } else {
            t.contentTransition(.interpolate)
        }
    }
}

/// Type and widths shared by the two pills.
enum PillMetrics {
    /// The state word, the summary and the pill buttons.
    static let text = Theme.Typography.headline
    /// The countdown number inside the ring.
    static let ring = Theme.Typography.caption.weight(.semibold).monospacedDigit()
    /// A long word or summary wraps (confirm, error) or is cut with "…" here
    /// instead of stretching the pill.
    static let textMax: CGFloat = 280
}

/// Countdown ring + summary + Cancel / Allow. Replaces the label pill.
///
/// Nothing happens when the ring runs out: the time-out answers no. So the
/// button says "Allow", never "Now" (which reads as "it goes ahead anyway"),
/// and the seconds appear once, in the ring.
public struct ConfirmPill: View {
    public let summary: String
    public let remaining: Double
    public let total: Double
    public var hovering = false
    public var onApprove: () -> Void
    public var onCancel: () -> Void

    public init(summary: String, remaining: Double, total: Double, hovering: Bool = false,
                onApprove: @escaping () -> Void, onCancel: @escaping () -> Void)
    {
        self.summary = summary
        self.remaining = remaining
        self.total = total
        self.hovering = hovering
        self.onApprove = onApprove
        self.onCancel = onCancel
    }

    public var body: some View {
        let secs = Int(remaining.rounded(.up))
        HStack(spacing: 8) {
            ZStack {
                Circle().stroke(hovering ? Theme.Palette.hold.opacity(0.2) : Theme.Palette.ink.opacity(0.12), lineWidth: 2.2)
                Circle().trim(from: 0, to: total > 0 ? remaining / total : 0)
                    .stroke(Theme.Palette.hold, style: StrokeStyle(lineWidth: 2.2, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                Text("\(secs)").font(PillMetrics.ring).foregroundStyle(Theme.Palette.ink)
            }
            .frame(width: 22, height: 22)
            .accessibilityHidden(true)  // the pill's label says the seconds
            CappedWidth(max: PillMetrics.textMax) {
                // Two lines: this is the action being approved, so it must be readable.
                Text(summary).font(PillMetrics.text).foregroundStyle(Theme.Palette.ink)
                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
            }
            .help(summary)
            .padding(.trailing, 4)
            Button("Cancel", action: onCancel)
                .buttonStyle(PillTextButton(color: Theme.Palette.ink, fill: Theme.Palette.ink.opacity(0.07)))
                .keyboardShortcut(.cancelAction)
                .help("Cancel (Esc)")
            Button("Allow", action: onApprove)
                .buttonStyle(PillTextButton(color: Theme.Chrome.Palette.accentText, fill: Theme.Palette.accentSoft))
                .keyboardShortcut(.defaultAction)
                .help("Allow (Return)")
        }
        .padding(.horizontal, 6)
        .padding(.vertical, 6)
        .frame(minHeight: 34)
        .floatingSurface(Capsule(), material: .ultraThinMaterial)
        .fixedSize()
        .accessibilityElement(children: .contain)
        .accessibilityLabel("SkyDive asks to \(summary.lowercased()). \(secs) seconds to decide")
        .accessibilityAction(named: "Cancel", onCancel)
        .accessibilityAction(named: "Allow", onApprove)
    }
}

struct PillTextButton: ButtonStyle {
    let color: Color
    let fill: Color
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(PillMetrics.text)
            .foregroundStyle(color)
            .padding(.horizontal, 10)
            .frame(height: 22)
            .background(Capsule().fill(fill).opacity(configuration.isPressed ? 0.6 : 1))
            .contentShape(Capsule())
    }
}

/// Shows its one child at its natural width up to `max`, then proposes `max`
/// so a Text wraps up to its line limit, then truncates with "…" (a plain `.frame(maxWidth:)` inside
/// a `.fixedSize()` pill would let the text overflow instead).
struct CappedWidth: Layout {
    let max: CGFloat
    init(max: CGFloat) { self.max = max }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard let child = subviews.first else { return .zero }
        let natural = child.sizeThatFits(.unspecified)
        let w = Swift.min(natural.width, max, proposal.width ?? .infinity)
        return child.sizeThatFits(ProposedViewSize(width: w, height: proposal.height))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        subviews.first?.place(at: bounds.origin, proposal: ProposedViewSize(width: bounds.width, height: bounds.height))
    }
}

/// Rounded bubble with a tail toward the buddy.
public struct BubbleShape: Shape {
    public var tailOnLeft: Bool
    public func path(in r: CGRect) -> Path {
        let tail: CGFloat = 8
        let rect = CGRect(x: tailOnLeft ? r.minX + tail : r.minX, y: r.minY, width: r.width - tail, height: r.height)
        var p = Path(roundedRect: rect, cornerRadius: min(Theme.Radius.bubble, rect.height / 2), style: .continuous)
        let cy = r.midY
        if tailOnLeft {
            p.move(to: CGPoint(x: rect.minX + 1, y: cy - 5))
            p.addQuadCurve(to: CGPoint(x: r.minX, y: cy), control: CGPoint(x: rect.minX - 2, y: cy - 1))
            p.addQuadCurve(to: CGPoint(x: rect.minX + 1, y: cy + 5), control: CGPoint(x: rect.minX - 2, y: cy + 1))
        } else {
            p.move(to: CGPoint(x: rect.maxX - 1, y: cy - 5))
            p.addQuadCurve(to: CGPoint(x: r.maxX, y: cy), control: CGPoint(x: rect.maxX + 2, y: cy - 1))
            p.addQuadCurve(to: CGPoint(x: rect.maxX - 1, y: cy + 5), control: CGPoint(x: rect.maxX + 2, y: cy + 1))
        }
        return p
    }
}

public struct SpeechBubble: View {
    public let bubble: BuddyModel.Bubble
    public let time: Double
    public let tailOnLeft: Bool

    /// The frame the bubble is laid out in (it hugs its leading or trailing edge).
    public static let frame = CGSize(width: 264, height: 140)
    /// The widest the bubble itself gets: text, padding and tail.
    static let widest: CGFloat = 240 - 24 + 12 + 12 + 8

    /// Where the bubble goes beside the body centre `c` on a canvas `width`
    /// wide: to the right, or to the left when the widest bubble would cross
    /// the edge. The frame's centre, and whether it flipped (tail on the right).
    public static func placement(center c: CGPoint, width: CGFloat) -> (center: CGPoint, flipped: Bool) {
        // The tail tip sits 16 pt from the body centre (bubble edge 24 pt).
        let flip = c.x + 16 + widest > width
        let x = flip ? c.x - 16 - frame.width / 2 : c.x + 16 + frame.width / 2
        return (CGPoint(x: x, y: c.y), flip)
    }

    public init(bubble: BuddyModel.Bubble, time: Double, tailOnLeft: Bool) {
        self.bubble = bubble
        self.time = time
        self.tailOnLeft = tailOnLeft
    }

    public var body: some View {
        let reduce = Theme.Motion.reduce
        // Reduce Motion: the whole line at once, no typing, no blinking caret, no drift.
        let shown = reduce ? bubble.text : String(bubble.text.prefix(bubble.visible(at: time)))
        HStack(spacing: 1) {
            Text(shown)
                .font(Theme.Typography.bubble)
                .foregroundStyle(bubble.style == .transcript ? Theme.Palette.ink2 : Theme.Palette.ink)
            if bubble.style == .transcript {
                Rectangle().fill(Theme.Palette.accent).frame(width: 1.5, height: 15)
                    .opacity(reduce || time.truncatingRemainder(dividingBy: 1) < 0.5 ? 1 : 0)
            }
        }
        .lineLimit(4)
        .frame(maxWidth: 240 - 24, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.vertical, 9)
        .padding(.leading, 12 + (tailOnLeft ? 8 : 0))
        .padding(.trailing, 12 + (tailOnLeft ? 0 : 8))
        .floatingSurface(BubbleShape(tailOnLeft: tailOnLeft), material: .regularMaterial)
        .opacity(bubble.opacity(at: time))
        .offset(y: reduce ? 0 : -4 * (1 - bubble.opacity(at: time)))
        .accessibilityHidden(true)
    }
}
