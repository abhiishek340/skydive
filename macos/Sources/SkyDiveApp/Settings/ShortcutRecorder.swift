import AppKit
import SkyDiveCore
import SkyDiveDesktop
import SwiftUI

/// Shows a shortcut and records a new one: click it, then press the keys.
/// Esc cancels. A shortcut macOS already uses is refused with the reason
/// (in red, under it); a soft conflict (input source switching) is kept, with
/// a warning symbol and a one-line caption under it that says why.
struct ShortcutRecorder: View {
    var current: Shortcut?
    /// The other SkyDive shortcuts: a new one must differ from each.
    var others: [Shortcut?]
    var clearable: Bool
    /// False when the row already shows a more specific line for a warning.
    var warningCaption = true
    var onSet: (Shortcut?) -> Void

    @ViewState private var recording = false
    @ViewState private var monitor: Any?
    @ViewState private var problem: ShortcutRules.Conflict?

    /// The clear ✕'s width inside the recorder.
    static let clearWidth: CGFloat = 16

    private var conflict: ShortcutRules.Conflict? {
        problem ?? current.flatMap { ShortcutRules.conflict($0, others: others.compactMap { $0 }) }
    }

    var body: some View {
        VStack(alignment: .trailing, spacing: Theme.Space.xs) {
            HStack(spacing: Theme.Space.xs) {
                if let c = conflict, !c.blocking {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .font(.system(size: Theme.Metric.icon))
                        .foregroundStyle(P.hold)
                        .help(c.detail ?? c.message)
                        .accessibilityHidden(true)  // the caption below says it
                }
                Button { recording ? stop() : start() } label: {
                    Text(recording ? "Type Shortcut" : current?.display ?? "None")
                        .font(recording ? T.secondary : T.body.monospacedDigit())
                        .foregroundStyle(recording || current == nil ? P.secondaryText : P.text)
                        .frame(minWidth: 88)
                        .padding(.horizontal, Self.clearWidth)  // room for the clear ✕, kept even, so the keys stay centred
                }
                .help(recording ? "Press the new keys, or Esc to cancel." : "Click, then press the new keys.")
                .axControl(recording ? "Recording shortcut" : "Shortcut",
                           hint: recording ? "Press the new keys, or Escape to cancel" : "Press to record a new shortcut",
                           value: current?.words ?? "None")
                // The clear ✕ sits inside the recorder's trailing edge, as in System Settings > Keyboard,
                // so every recorder ends where the row's other controls do.
                .overlay(alignment: .trailing) {
                    if clearable, current != nil, !recording {
                        Button {
                            problem = nil
                            onSet(nil)
                        } label: {
                            Image(systemName: "xmark.circle.fill")
                                .font(.system(size: Theme.Metric.icon))
                                .foregroundStyle(P.secondaryText)
                                .frame(width: Self.clearWidth, height: SettingsView.rowControl)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.borderless)
                        .padding(.trailing, Theme.Space.xs)
                        .help("Remove Shortcut")
                        .axControl("Remove Shortcut")
                    }
                }
            }
            .inRow()
            if let c = conflict, c.blocking || warningCaption {
                Text(c.message).font(T.secondary).foregroundStyle(c.blocking ? P.dangerText : P.secondaryText)
                    .multilineTextAlignment(.trailing).frame(maxWidth: 280, alignment: .trailing)
                    .fixedSize(horizontal: false, vertical: true)
                    .help(c.detail ?? "")
            }
        }
        .onDisappear { stop() }
    }

    func start() {
        problem = nil
        recording = true
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { e in
            let s = Shortcut(keyCode: e.keyCode, modifiers: Shortcut.modifiers(fromFlags: UInt64(e.modifierFlags.rawValue)))
            if s.keyCode == Shortcut.escapeKeyCode && s.modifiers.isEmpty {
                stop()
                return nil
            }
            let c = ShortcutRules.conflict(s, others: others.compactMap { $0 })
            problem = c
            if !(c?.blocking ?? false) { onSet(s) }
            stop()
            return nil  // the recorded keys go nowhere else
        }
    }

    func stop() {
        recording = false
        if let m = monitor { NSEvent.removeMonitor(m) }
        monitor = nil
    }
}
