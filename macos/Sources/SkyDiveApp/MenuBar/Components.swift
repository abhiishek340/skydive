import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

// SkyDive's app components. Every screen builds on these and on native
// controls; there is no custom button or switch chrome.
//
// Tokens: `P` (colours), `T` (type), `Theme.Space` (4 pt grid),
// `Theme.Radius`, `Theme.Metric`. See Theme.swift.
//
// Buttons: native styles only.
//   .buttonStyle(.primaryAction)      filled, tinted `P.actionFill` (one per surface)
//   .buttonStyle(.secondaryAction)    `.bordered`
//   .buttonStyle(.destructiveAction)  `.bordered`, red label (Stop, Clear, Delete)
//   .buttonStyle(LinkButton())        `.borderless`, secondary text (quiet text actions)
//   IconButton(symbol:help:action:)   borderless 24 pt icon, always with a tooltip
// Toggles: `.toggleStyle(.switch)`. Section headers: `Section("Title")`.
// Notices: `NoticeRow` for one, `NoticeSlot` for the highest-priority one of many.

typealias P = Theme.Chrome.Palette
typealias T = Theme.Chrome.Typography

// MARK: - Buttons

/// The one filled button on a surface: `.borderedProminent` tinted `P.actionFill`.
struct PrimaryActionStyle: PrimitiveButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button(configuration).buttonStyle(.borderedProminent).tint(P.actionFill)
    }
}

/// A plain bordered button.
struct SecondaryActionStyle: PrimitiveButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button(configuration).buttonStyle(.bordered)
    }
}

/// A bordered button with a red label, for Stop, Delete and Clear.
struct DestructiveActionStyle: PrimitiveButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button(configuration).buttonStyle(.bordered).foregroundStyle(P.dangerText)
    }
}

extension PrimitiveButtonStyle where Self == PrimaryActionStyle {
    /// Filled, tinted `P.actionFill`. One per surface.
    static var primaryAction: PrimaryActionStyle { PrimaryActionStyle() }
}

extension PrimitiveButtonStyle where Self == SecondaryActionStyle {
    /// Native `.bordered`.
    static var secondaryAction: SecondaryActionStyle { SecondaryActionStyle() }
}

extension PrimitiveButtonStyle where Self == DestructiveActionStyle {
    /// `.bordered` with a red label.
    static var destructiveAction: DestructiveActionStyle { DestructiveActionStyle() }
}

/// A quiet text action: native `.borderless`, secondary text (or `color`),
/// in `T.secondary` (or `font`, to match a caption-sized header).
struct LinkButton: PrimitiveButtonStyle {
    var color: Color = P.secondaryText
    var font: Font = T.secondary
    func makeBody(configuration: Configuration) -> some View {
        Button(configuration).buttonStyle(.borderless).font(font).foregroundStyle(color)
    }
}

/// An icon-only button: borderless, 24×24 hit area, 12 pt symbol. The
/// `help` text is the tooltip and the VoiceOver label, so it is required.
struct IconButton: View {
    let symbol: String
    let help: String
    /// VoiceOver's label when it should differ from the tooltip (a disabled button's tooltip says why).
    var label: String?
    /// VoiceOver's hint: what pressing it does, when the label alone does not say.
    var hint: String?
    var tint: Color = P.secondaryText
    let action: () -> Void

    init(_ symbol: String, help: String, label: String? = nil, hint: String? = nil, tint: Color = P.secondaryText,
         action: @escaping () -> Void) {
        self.symbol = symbol
        self.help = help
        self.label = label
        self.hint = hint
        self.tint = tint
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: Theme.Metric.icon, weight: .medium))
                .foregroundStyle(tint)
                .frame(width: Theme.Metric.iconHit, height: Theme.Metric.iconHit)
                .contentShape(Rectangle())
        }
        .buttonStyle(.borderless)
        .help(help)
        .axControl(label ?? help, hint: hint)
    }
}

// MARK: - Notices

/// How urgent a notice is: picks its symbol and colour.
enum NoticeTone: Sendable {
    /// Something is broken and needs the user (brain down, missing key).
    case critical
    /// Needs attention soon (takeover permission, shortcut clash).
    case warning
    /// Good to know (update available, talk key moved).
    case info
    /// Working on it: a spinner instead of a symbol.
    case progress

    var symbol: String {
        switch self {
        case .critical: return "exclamationmark.triangle.fill"
        case .warning: return "exclamationmark.circle.fill"
        case .info, .progress: return "info.circle.fill"
        }
    }

    /// Said before the notice by VoiceOver: the symbol and colour say it on screen.
    var words: String {
        switch self {
        case .critical: return "Problem"
        case .warning: return "Warning"
        case .info: return "Note"
        case .progress: return "In progress"
        }
    }

    var tint: Color {
        switch self {
        case .critical: return P.danger
        case .warning: return P.hold
        case .info, .progress: return P.accent
        }
    }
}

/// A button at the end of a notice: a text action, or an icon with a tooltip.
struct NoticeAction: Identifiable {
    enum Look { case text(String), icon(symbol: String, help: String) }
    let look: Look
    let perform: () -> Void

    var id: String {
        switch look {
        case .text(let t): return "t:" + t
        case .icon(let s, let h): return "i:\(s):\(h)"
        }
    }

    /// A borderless text button ("Retry", "Add Key…").
    static func button(_ title: String, _ perform: @escaping () -> Void) -> NoticeAction {
        NoticeAction(look: .text(title), perform: perform)
    }

    /// An icon button with a tooltip ("doc.on.doc", "Copy").
    static func icon(_ symbol: String, help: String, _ perform: @escaping () -> Void) -> NoticeAction {
        NoticeAction(look: .icon(symbol: symbol, help: help), perform: perform)
    }

    /// The ✕ that dismisses the notice.
    static func dismiss(_ perform: @escaping () -> Void) -> NoticeAction {
        .icon("xmark", help: "Dismiss", perform)
    }
}

/// One notice: a 12 pt symbol in `tint`, one line of text (wraps to 3), and
/// borderless actions. No card, no border: it sits in the flow of the surface.
/// When the text and its actions do not fit on one line, the text actions
/// move under the text (icon actions stay at the trailing edge), so a long
/// note is never squeezed into a narrow column.
struct NoticeRow: View {
    let icon: String
    let tint: Color
    let text: String
    var actions: [NoticeAction] = []
    var busy = false
    /// What the symbol means ("Warning"), read by VoiceOver before the text.
    var kind: String?
    /// "+N" (more notices waiting) and what clicking it does; set by `NoticeSlot`.
    /// It sits before the icon actions, so a dismiss ✕ stays last.
    var more: (count: Int, next: () -> Void)?
    /// In a Settings form row: as tall as the other rows (see `inForm()`).
    var compact = false

    init(icon: String, tint: Color, text: String, actions: [NoticeAction] = [], kind: String? = nil) {
        self.icon = icon
        self.tint = tint
        self.text = text
        self.actions = actions
        self.kind = kind
    }

    init(_ tone: NoticeTone, _ text: String, actions: [NoticeAction] = []) {
        self.init(icon: tone.symbol, tint: tone.tint, text: text, actions: actions, kind: tone.words)
        busy = tone == .progress
    }

    /// The notice as VoiceOver reads it: "Warning: …".
    var spoken: String { kind.map { "\($0): \(text)" } ?? text }

    private var textActions: [NoticeAction] { actions.filter { if case .text = $0.look { return true } else { return false } } }
    private var iconActions: [NoticeAction] { actions.filter { if case .icon = $0.look { return true } else { return false } } }

    var body: some View {
        ViewThatFits(in: .horizontal) {
            // Everything on one line.
            HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s) {
                glyph
                message.lineLimit(1)
                buttons(textActions)
                moreButton
                buttons(iconActions)
            }
            // Text first (up to 3 lines), its text actions under it.
            HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s) {
                glyph
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    message.lineLimit(3).fixedSize(horizontal: false, vertical: true)
                    if !textActions.isEmpty {
                        HStack(spacing: Theme.Space.m) { buttons(textActions) }
                    }
                }
                moreButton
                buttons(iconActions)
            }
        }
        .padding(.vertical, compact ? 0 : Theme.Space.xs)
        .accessibilityElement(children: .contain)
    }

    private var glyph: some View {
        Group {
            if busy {
                ProgressView().controlSize(.mini)
            } else {
                Image(systemName: icon).font(.system(size: Theme.Metric.icon, weight: .semibold)).foregroundStyle(tint)
            }
        }
        .frame(width: Theme.Metric.icon + Theme.Space.xs)
        .accessibilityHidden(true)
    }

    private var message: some View {
        Text(text).font(T.secondary).foregroundStyle(P.text)
            .frame(maxWidth: .infinity, alignment: .leading)
            .help(text)
            .axText(spoken)
    }

    @ViewBuilder private var moreButton: some View {
        if let more, more.count > 0 {
            Button("+\(more.count)", action: more.next)
                .buttonStyle(.borderless).font(T.caption).foregroundStyle(P.secondaryText)
                .fixedSize()
                .help("Show the next notice")
                .axControl("\(more.count) more notice\(more.count == 1 ? "" : "s")", hint: "Shows the next notice")
        }
    }

    /// The same notice sized for a form row: no extra padding, and its
    /// buttons take only a line's height, like the row's other controls.
    func inForm() -> NoticeRow {
        var copy = self
        copy.compact = true
        return copy
    }

    /// The same notice with a "+N" counter that calls `next`.
    func withMore(_ count: Int, next: @escaping () -> Void) -> NoticeRow {
        var copy = self
        copy.more = (count, next)
        return copy
    }

    private func buttons(_ list: [NoticeAction]) -> some View {
        ForEach(list) { a in
            switch a.look {
            case .text(let title):
                Button(title, action: a.perform).buttonStyle(.borderless).font(T.secondary).foregroundStyle(P.accentText)
                    .fixedSize()
                    .frame(height: compact ? SettingsView.rowControl : nil)
                    .axControl(title.replacingOccurrences(of: "…", with: ""))
            case .icon(let symbol, let help):
                IconButton(symbol, help: help, action: a.perform)
                    .frame(height: compact ? SettingsView.rowControl : nil)
                    .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 4 }
            }
        }
    }
}

/// A notice waiting for the one notice slot. Lower `priority` wins (1 first).
struct Notice: Identifiable {
    let id: String
    let priority: Int
    let row: NoticeRow

    init(_ id: String, priority: Int, _ row: NoticeRow) {
        self.id = id
        self.priority = priority
        self.row = row
    }
}

/// Shows at most one notice: the highest priority. When more are pending, a
/// "+N" before the notice's icon actions shows how many; clicking it cycles
/// through them.
struct NoticeSlot: View {
    let notices: [Notice]
    @ViewState private var offset = 0

    var body: some View {
        let sorted = notices.sorted { $0.priority < $1.priority }
        if !sorted.isEmpty {
            let shown = sorted[offset % sorted.count]
            shown.row.withMore(sorted.count - 1) { offset += 1 }
                .id(shown.id)
                .onChange(of: sorted.map(\.id)) { offset = 0 }
        }
    }
}

// MARK: - Small views

/// A small status dot. With a label it is read by VoiceOver; without one it is decoration.
struct StatusDot: View {
    let color: Color
    var label: String?
    var size: CGFloat = Theme.Space.s

    var body: some View {
        Circle().fill(color).frame(width: size, height: size)
            .accessibilityHidden(label == nil)
            .accessibilityLabel(label ?? "")
    }
}

/// The companion as a brand mark.
struct DropMark: View {
    var size: CGFloat = 16
    var body: some View {
        MarkShape().fill(Theme.Gradient.body(for: .idle))
            .overlay(MarkShape().stroke(.white.opacity(0.9), lineWidth: 1))
            .frame(width: size, height: size)
            .accessibilityHidden(true)
    }
}

/// A key as a ghost keycap: system text (SF Mono draws ⌃ as a caret),
/// secondary, hairline outline.
struct Keycap: View {
    let text: String
    var body: some View {
        Text(text)
            .font(T.caption.monospacedDigit())
            .foregroundStyle(P.secondaryText)
            .padding(.horizontal, Theme.Space.xs)
            .frame(minWidth: 20, minHeight: 20)
            .overlay(RoundedRectangle(cornerRadius: 5).strokeBorder(P.separator, lineWidth: 0.5))
            .accessibilityLabel(text)
    }
}

/// A section header inside a custom stack (Recent, Up Next). In a `Form`
/// use `Section("Title")`.
struct SectionHeader: View {
    let text: String
    var trailing: AnyView? = nil
    var body: some View {
        HStack {
            Text(text).font(T.caption).foregroundStyle(P.secondaryText)
                .accessibilityAddTraits(.isHeader)
            Spacer()
            trailing
        }
    }
}

/// Legacy (WS1 shim): a plain `Text`, so a `Form` draws its native section
/// header. New code writes `Section("Title") { … }`.
struct FormHeader: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text) }
}

// MARK: - Mode

extension InputMode {
    var title: String {
        switch self {
        case .dryRun: return "Dry Run"
        case .background: return "Background"
        case .drive: return "Drive"
        case .guide: return "Guide"
        }
    }

    /// One line, shown as the mode's menu subtitle.
    var subtitle: String {
        switch self {
        case .dryRun: return "Shows what it would do"
        case .background: return "Works in your apps; your pointer stays put"
        case .drive: return "Uses your mouse and keyboard"
        case .guide: return "Points and explains; you click"
        }
    }

    var symbol: String {
        switch self {
        case .dryRun: return "eye"
        case .background: return "rectangle.on.rectangle"
        case .drive: return "cursorarrow.motionlines"
        case .guide: return "hand.point.up.left"
        }
    }
}

/// The mode as a compact menu: the current mode's symbol and title; each
/// item has a one-line subtitle. Choosing Drive without consent calls
/// `onDriveRequest` (show `.driveConsentDialog`) instead of switching.
struct ModeMenu: View {
    @Binding var mode: InputMode
    let driveAllowed: Bool
    /// What the label shows when it differs from the choice (the Demo model always runs as Dry Run).
    var shown: InputMode?
    let onDriveRequest: () -> Void

    init(mode: Binding<InputMode>, driveAllowed: Bool, shown: InputMode? = nil, onDriveRequest: @escaping () -> Void) {
        _mode = mode
        self.driveAllowed = driveAllowed
        self.shown = shown
        self.onDriveRequest = onDriveRequest
    }

    var body: some View {
        let current = shown ?? mode
        Menu {
            Picker("Mode", selection: Binding(get: { mode }, set: { choose($0) })) {
                ForEach(InputMode.allCases, id: \.self) { m in
                    Label {
                        Text(m.title)
                        Text(m.subtitle)
                    } icon: {
                        Image(systemName: m.symbol)
                    }
                    .tag(m)
                }
            }
            .pickerStyle(.inline)
            .labelsHidden()
        } label: {
            Label(current.title, systemImage: current.symbol).font(T.secondary).imageScale(.small)
        }
        .menuStyle(.borderlessButton)
        .controlSize(.small)
        .fixedSize()
        .help("Mode: \(current.subtitle)")
        .axControl("Mode", hint: current.subtitle, value: current.title)
    }

    private func choose(_ m: InputMode) {
        if m == .drive && !driveAllowed { onDriveRequest() } else { mode = m }
    }
}

extension View {
    /// Esc runs `action` (a sheet's Done), as in every Mac sheet. The button is
    /// invisible: the sheet's own Done is the control people see.
    func escapeCloses(_ action: @escaping () -> Void) -> some View {
        background {
            Button("Close", action: action)
                .keyboardShortcut(.cancelAction)
                .frame(width: 0, height: 0).opacity(0)
                .accessibilityHidden(true)
        }
    }

    /// Asks before SkyDive may use the real mouse and keyboard (Drive mode).
    func driveConsentDialog(isPresented: Binding<Bool>, onAllow: @escaping () -> Void) -> some View {
        confirmationDialog("Let SkyDive use your mouse and keyboard?", isPresented: isPresented, titleVisibility: .visible) {
            Button("Allow Drive", action: onAllow)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Press Esc twice to stop it.")
        }
    }
}

// MARK: - Steps

/// 16 pt status glyph for a step or task.
struct StepGlyph: View {
    let status: Step.Status
    var time: Double = 0
    var body: some View {
        ZStack {
            switch status {
            case .done:
                Circle().fill(P.accentSoft)
                Image(systemName: "checkmark").font(.system(size: 7.5, weight: .bold)).foregroundStyle(P.accent)
            case .active:
                Circle().fill(P.accentSoft)
                Circle().fill(P.accent).frame(width: 6, height: 6)
                    .opacity(Theme.Motion.reduce ? 1 : 0.5 + 0.5 * cos(time * 4))
            case .waiting:
                Circle().stroke(P.hold, lineWidth: 2).padding(2)
            case .todo:
                Circle().stroke(P.tertiaryText, lineWidth: 1).padding(1.5)
            case .failed:
                Circle().fill(P.danger.opacity(0.14))
                Image(systemName: "xmark").font(.system(size: 7, weight: .bold)).foregroundStyle(P.danger)
            }
        }
        .frame(width: 16, height: 16)
        .accessibilityHidden(true)
    }
}

extension Step.Status {
    /// The status in words, for VoiceOver: the glyph's shape and colour say it on screen.
    var words: String {
        switch self {
        case .done: return "done"
        case .active: return "in progress"
        case .waiting: return "waiting for you"
        case .todo: return "not started"
        case .failed: return "failed"
        }
    }
}

// MARK: - VoiceOver

/// What the app's views gave VoiceOver while rendering. SwiftUI builds its
/// AppKit accessibility tree only for a connected client, so tests turn this
/// on, render a screen and check the labels (AppAccessibilityTests). The
/// onboarding views keep their own log (`OBAccessibilityLog`).
@MainActor
enum AccessibilityLog {
    struct Entry: Equatable { let label: String; let hint: String?; let value: String?; let control: Bool }
    static var recording = false
    static var entries: [Entry] = []
}

extension View {
    /// A control's VoiceOver label (and hint and value), recorded for tests.
    @MainActor
    func axControl(_ label: String, hint: String? = nil, value: String? = nil) -> some View {
        if AccessibilityLog.recording { AccessibilityLog.entries.append(.init(label: label, hint: hint, value: value, control: true)) }
        return accessibilityLabel(label)
            .modifier(OptionalHint(hint: hint))
            .modifier(OptionalValue(value: value))
    }

    /// What VoiceOver reads for something that is not a control (a row, a status), recorded for tests.
    @MainActor
    func axText(_ label: String, value: String? = nil) -> some View {
        if AccessibilityLog.recording { AccessibilityLog.entries.append(.init(label: label, hint: nil, value: value, control: false)) }
        return accessibilityLabel(label).modifier(OptionalValue(value: value))
    }
}

private struct OptionalHint: ViewModifier {
    let hint: String?
    func body(content: Content) -> some View {
        if let hint { content.accessibilityHint(hint) } else { content }
    }
}

private struct OptionalValue: ViewModifier {
    let value: String?
    func body(content: Content) -> some View {
        if let value { content.accessibilityValue(value) } else { content }
    }
}

func formatDuration(_ s: Double) -> String {
    if s < 10 { return String(format: "%.1f s", s) }
    if s < 60 { return String(format: "%.0f s", s) }
    if s < 3600 { return String(format: "%.0f min", s / 60) }
    return String(format: "%.0f h", s / 3600)
}
