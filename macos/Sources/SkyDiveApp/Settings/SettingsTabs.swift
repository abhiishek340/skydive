import AppKit
import Combine
import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// The Settings window's tabs: native toolbar tabs, like Mail and Safari.
enum SettingsTab: String, CaseIterable, Identifiable, Sendable {
    case general, agent, voice, privacy

    var id: String { rawValue }

    var title: String {
        switch self {
        case .general: return "General"
        case .agent: return "Agent"
        case .voice: return "Voice"
        case .privacy: return "Privacy"
        }
    }

    var symbol: String {
        switch self {
        case .general: return "gearshape"
        case .agent: return "sparkles"
        case .voice: return "waveform"
        case .privacy: return "hand.raised"
        }
    }
}

/// Settings > General > Companion: whether the companion shows, and whether
/// it follows the pointer while idle (`showBuddy`, `followCursor`).
enum CompanionPresence: String, CaseIterable, Identifiable, Sendable {
    case followsPointer, staysPut, hidden
    var id: String { rawValue }
    var title: String {
        switch self {
        case .followsPointer: return "Follows Pointer"
        case .staysPut: return "Stays Put"
        case .hidden: return "Hidden"
        }
    }
}

/// Settings > Privacy > Share: what each frame holds (`captureMode`, `shareAllDisplays`).
enum ShareScope: String, CaseIterable, Identifiable, Sendable {
    case thisDisplay, allDisplays, oneApp
    var id: String { rawValue }
    var title: String {
        switch self {
        case .thisDisplay: return "This Display"
        case .allDisplays: return "All Displays"
        case .oneApp: return "One App"
        }
    }
    /// How much is shared: one app < this display < all displays.
    var rank: Int {
        switch self {
        case .oneApp: return 0
        case .thisDisplay: return 1
        case .allDisplays: return 2
        }
    }
}

/// One tab's form. Every tab is a grouped `Form` 500 pt wide; the window
/// takes each tab's height.
struct SettingsView: View {
    @ObservedObject var state: AppState
    let tab: SettingsTab
    /// Snapshots open the collapsed groups so they can be reviewed.
    var expanded = false
    /// Snapshots show sample speech models (no brain is asked).
    var speechPreview: SpeechInstall?

    static let width: CGFloat = 500
    /// The grouped form's side inset: content outside a box lines up with the boxes.
    static let inset: CGFloat = 20
    /// The height an in-row control takes (a small button, an icon button):
    /// a line of text, so a row with one is as tall as a row of text. The
    /// control draws at its own size; only the space it takes shrinks.
    static let rowControl: CGFloat = 17
    /// Snapshots render every tab at its full height, so nothing is cut off.
    static var uncapped = false

    var body: some View {
        Group {
            switch tab {
            case .general: GeneralSettings(state: state, moreShortcuts: expanded)
            case .agent: AgentSettings(state: state, advanced: expanded)
            case .voice: VoiceSettings(state: state, speechPreview: speechPreview)
            case .privacy: PrivacySettings(state: state)
            }
        }
        .formStyle(.grouped)
        .toggleStyle(.switch)
        .tint(P.actionFill)
        .frame(width: Self.width)
        .modifier(FitHeight(cap: Self.maxHeight))
    }

    /// The tallest a tab gets before its form scrolls: short of a small
    /// screen's height, so the window always fits.
    static var maxHeight: CGFloat {
        if uncapped { return 4000 }
        let screen = NSScreen.main?.visibleFrame.height ?? 900
        return max(360, min(760, screen - 140))
    }

    /// Running apps for the One App picker, keeping the saved one listed.
    static func appChoices(_ saved: String) -> [String] {
        var apps = AppState.shareableApps()
        if !saved.isEmpty, !apps.contains(saved) { apps.insert(saved, at: 0) }
        return apps
    }
}

/// The form's own height (every row showing) up to `cap`; past it the form
/// gets `cap` and scrolls. The hosting controller reports this size, and
/// the window takes it.
struct FitHeight: ViewModifier {
    let cap: CGFloat
    func body(content: Content) -> some View { Fit(cap: cap) { content } }

    private struct Fit: Layout {
        let cap: CGFloat
        func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
            guard let form = subviews.first else { return .zero }
            let ideal = form.sizeThatFits(ProposedViewSize(width: proposal.width, height: nil))
            return CGSize(width: ideal.width, height: min(ideal.height, cap))
        }
        func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
            subviews.first?.place(at: bounds.origin, proposal: ProposedViewSize(bounds.size))
        }
    }
}

enum SettingsTabs {
    /// Every tab: title, SF Symbol and its form.
    static func all(state: AppState) -> [(title: String, symbol: String, view: AnyView)] {
        SettingsTab.allCases.map { ($0.title, $0.symbol, AnyView(SettingsView(state: state, tab: $0))) }
    }

    /// The Settings window: toolbar tabs, titled with the selected tab.
    static func window(state: AppState) -> NSWindow {
        let w = NSWindow(contentViewController: SettingsTabController(state: state))
        style(w)
        return w
    }

    /// The window chrome of a preferences window.
    static func style(_ w: NSWindow) {
        w.styleMask = [.titled, .closable, .miniaturizable]
        w.toolbarStyle = .preference
        w.titleVisibility = .visible
        w.titlebarAppearsTransparent = false
    }
}

/// Toolbar tabs over one hosting controller per tab. The selection follows
/// `state.settingsTab` both ways (`openSettings(tab:)` picks one), and the
/// window takes the selected tab's height, keeping its top edge.
final class SettingsTabController: NSTabViewController {
    let state: AppState
    private var follow: AnyCancellable?
    /// False until the window shows: adding the first tab selects it, and
    /// AppKit selects it again while it builds the toolbar; neither may
    /// overwrite the tab asked for.
    private var ready = false

    init(state: AppState, snapshot: Bool = false, expanded: Bool = false, speechPreview: SpeechInstall? = nil) {
        self.state = state
        super.init(nibName: nil, bundle: nil)
        tabStyle = .toolbar
        transitionOptions = snapshot ? [] : [.crossfade, .allowUserInteraction]
        for tab in SettingsTab.allCases {
            let root = SettingsView(state: state, tab: tab, expanded: expanded, speechPreview: speechPreview)
                .environment(\.uiSnapshot, snapshot)
            let host = NSHostingController(rootView: root)
            host.sizingOptions = [.preferredContentSize]
            host.title = tab.title
            let item = NSTabViewItem(viewController: host)
            item.label = tab.title
            item.identifier = tab.rawValue
            item.image = NSImage(systemSymbolName: tab.symbol, accessibilityDescription: tab.title)
            addTabViewItem(item)
        }
        selectedTabViewItemIndex = SettingsTab.allCases.firstIndex(of: state.settingsTab) ?? 0
        follow = state.$settingsTab.removeDuplicates().sink { [weak self] tab in
            guard let self, let i = SettingsTab.allCases.firstIndex(of: tab), self.selectedTabViewItemIndex != i else { return }
            self.selectedTabViewItemIndex = i
        }
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { nil }

    override func viewWillAppear() {
        super.viewWillAppear()
        let i = SettingsTab.allCases.firstIndex(of: state.settingsTab) ?? 0
        if selectedTabViewItemIndex != i { selectedTabViewItemIndex = i }
    }

    override func viewDidAppear() {
        super.viewDidAppear()
        ready = true
        fitWindow(animated: false)
    }

    override func tabView(_ tabView: NSTabView, didSelect item: NSTabViewItem?) {
        super.tabView(tabView, didSelect: item)
        guard ready else { return }
        if let id = item?.identifier as? String, let tab = SettingsTab(rawValue: id), state.settingsTab != tab {
            state.settingsTab = tab
        }
        fitWindow(animated: view.window?.isVisible == true && !transitionOptions.isEmpty)
    }

    override func preferredContentSizeDidChange(for viewController: NSViewController) {
        super.preferredContentSizeDidChange(for: viewController)
        if viewController === tabViewItems[safe: selectedTabViewItemIndex]?.viewController { fitWindow(animated: false) }
    }

    /// The window's content becomes the selected tab's size; the top edge stays put.
    func fitWindow(animated: Bool) {
        guard let w = view.window, let vc = tabViewItems[safe: selectedTabViewItemIndex]?.viewController else { return }
        var size = vc.preferredContentSize
        if size.width < 10 || size.height < 10 { size = vc.view.fittingSize }
        guard size.width >= 10, size.height >= 10 else { return }
        let content = w.frameRect(forContentRect: NSRect(origin: .zero, size: size))
        var frame = w.frame
        frame.origin.y += frame.height - content.height
        frame.size = content.size
        guard frame != w.frame else { return }
        w.setFrame(frame, display: true, animate: animated)
    }
}

private extension Array {
    subscript(safe i: Int) -> Element? { indices.contains(i) ? self[i] : nil }
}
