import AppKit
import Carbon
import Combine
import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

// SkyDive: menu-bar app. The companion lives on screen; this shell is the quiet
// utility around it (popover, onboarding, settings, history).
//
//   SkyDive.app                      normal launch
//   SkyDiveApp --shot popover|popover-idle|popover-demo|onboarding|settings|history [--theme light|dark] [--frame-file PATH]
//                                     render one window with sample data for screenshots
//                                     (no brain connection, no microphone, no prompts)
//   SkyDive --self-test DIR          onboarding to the Demo model and a dry run with the
//                                     app's own brain, settings isolated (see SelfTest.swift)
//   SkyDiveApp --render-onboarding DIR
//                                     every onboarding screen to PNG (ImageRenderer, light
//                                     and dark); needs no visible screen

final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    let state = AppState.shared
    var statusItem: NSStatusItem?
    let popover = NSPopover()
    var windows: [String: NSWindow] = [:]
    var hotkey: Hotkey?
    var dictateHotkey: Hotkey?
    var stopHotkey: Hotkey?
    var openHotkey: Hotkey?
    /// The command box as a floating window, when the menu-bar icon cannot hold the popover.
    var commandPanel: NSPanel?
    private var indicatorObserver: AnyCancellable?
    /// Built-in updates (design: engine/skydive/system/updates.py): nothing is asked until the user clicks
    /// "Check for Updates…" or turns on the daily check.
    var updates: UpdateController?
    let updateItem = NSMenuItem(title: "Check for Updates…", action: nil, keyEquivalent: "")

    /// An accessory app shows no menu bar, but AppKit still finds the editing shortcuts
    /// (Cmd+V, Cmd+C, Cmd+A, Cmd+Z) through the main menu's key equivalents. Without one,
    /// nothing sends them to the focused field, so a key could not be pasted.
    func installMenu() {
        updateItem.target = updates
        updateItem.action = #selector(UpdateController.menuAction)
        NSApp.mainMenu = Self.mainMenu(target: self, updateItem: updateItem)
    }

    /// The hidden main menu: its key equivalents work in the popover and every
    /// SkyDive window (⌘, Settings, ⌘Y History, ⌘W close, ⌘M minimize, editing).
    static func mainMenu(target: AppDelegate?, updateItem: NSMenuItem) -> NSMenu {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        func item(_ title: String, _ action: Selector, _ key: String) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
            i.target = target
            return i
        }
        appMenu.addItem(item("About SkyDive", #selector(showAbout), ""))
        appMenu.addItem(.separator())
        appMenu.addItem(item("Settings…", #selector(openSettingsWindow), ","))
        appMenu.addItem(item("History…", #selector(openHistoryWindow), "y"))
        appMenu.addItem(updateItem)
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit SkyDive", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)
        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)
        // Close and Minimize go to the key window through the responder chain.
        let windowItem = NSMenuItem()
        let window = NSMenu(title: "Window")
        window.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        window.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowItem.submenu = window
        main.addItem(windowItem)
        return main
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        state.observeScreenLock()  // scheduled runs are refused while the screen is locked (T11.3)
        state.watchPermissions()  // the popover says when Accessibility or Screen Recording is off
        state.routines.startSchedules()  // Settings > Routines: the app's own schedules
        let u = UpdateController(state: state)
        u.changed = { [weak self] in self?.refreshUpdateItem() }
        state.openUpdate = { [weak self, weak u] in
            self?.popover.performClose(nil)
            u?.menuAction()
        }
        updates = u
        installMenu()
        u.start()
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = StatusIcon.image(running: false)
        item.button?.target = self
        item.button?.action = #selector(togglePopover)
        item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        item.button?.setAccessibilityLabel("SkyDive")
        statusItem = item

        popover.behavior = .transient
        popover.delegate = self
        popover.contentViewController = NSHostingController(rootView: commandBox())

        state.overlay.model.visible = state.showBuddy
        state.overlay.model.followPointer = state.followCursor
        state.overlay.show()
        indicatorObserver = state.$status.combineLatest(state.$live, state.$captureMode, state.$privateApp)
            .combineLatest(state.$label, state.$listening, state.$handsFree)
            .sink { [weak self] _ in
                // Published emits before the properties are set.
                DispatchQueue.main.async { self?.refreshIndicator() }
            }
        state.showDisclosure = { [weak self] in
            guard let self, self.windows["onboarding"]?.isVisible != true else { return }
            self.show("disclosure")
        }

        state.runOnboarding = { [weak self] in self?.rerunOnboarding() }
        state.showSettings = { [weak self] in self?.show("settings") }
        state.shortcutsChanged = { [weak self] in self?.registerShortcuts() }
        registerShortcuts()
        // Look for a signed-in Codex CLI up front, so a user on the Demo model
        // or without a key is offered the ChatGPT plan without opening Settings.
        if state.modelOffer != nil { state.checkChatGPTPlan() }
        if !state.onboarded { show("onboarding") } else { state.connect() }
    }

    /// Settings > General > Run onboarding again: a fresh flow from the welcome.
    /// The consent already given stays; the disclosure page asks again only for a new company.
    func rerunOnboarding() {
        windows["settings"]?.close()
        windows["onboarding"]?.close()
        windows["onboarding"] = nil
        show("onboarding")
    }

    /// Opening SkyDive again (Dock, Finder, Spotlight) opens the command box,
    /// so it is reachable even when the menu-bar icon hides behind the notch.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !state.onboarded { show("onboarding") } else { openCommandBox() }
        return false
    }

    /// skydive://ask?text=... (T11.2): fill the request box and open it. Nothing runs
    /// until the user presses Return.
    func application(_ application: NSApplication, open urls: [URL]) {
        guard let url = urls.first else { return }
        if let text = AskLink.request(from: url) {
            state.draft = text
            openCommandBox()
        } else {
            state.lastProblem = "That skydive:// link was not understood: use skydive://ask?text=your%20request"
        }
    }

    /// The command box: the popover under the menu-bar icon when the icon is
    /// on screen and clear of the notch, else a floating window (CommandBox).
    func openCommandBox() {
        NSApp.activate(ignoringOtherApps: true)
        if commandBoxPresentation == .popover, let b = statusItem?.button {
            commandPanel?.close()
            if !popover.isShown { popover.show(relativeTo: b.bounds, of: b, preferredEdge: .minY) }
            return
        }
        showCommandPanel()
    }

    /// The cursor goes to the ask field each time the command box shows.
    func popoverDidShow(_ notification: Notification) {
        NotificationCenter.default.post(name: PopoverView.shown, object: nil)
        state.refreshPermissions()  // a permission just granted in System Settings: its notice goes
    }

    /// macOS acts on this shortcut itself: an input-source shortcut
    /// (symbolic hotkeys 60 and 61) with more than one keyboard input source.
    func systemHolds(_ s: Shortcut) -> Bool {
        SystemShortcuts.holds(s, symbolicHotKeys: AppState.symbolicHotKeys, keyboardSources: AppState.keyboardSources)
    }

    var commandBoxPresentation: CommandBox.Presentation {
        guard let b = statusItem?.button, let w = b.window else { return .floating }
        let frame = w.convertToScreen(b.convert(b.bounds, to: nil))
        let screen = w.screen
        let notch = screen.flatMap { CommandBox.notch(leftArea: $0.auxiliaryTopLeftArea, rightArea: $0.auxiliaryTopRightArea) }
        return CommandBox.presentation(button: frame, visible: w.occlusionState.contains(.visible),
                                       screen: screen?.frame, notch: notch)
    }

    func showCommandPanel() {
        popover.performClose(nil)
        if let p = commandPanel {
            p.makeKeyAndOrderFront(nil)
            NotificationCenter.default.post(name: PopoverView.shown, object: nil)
            return
        }
        let host = NSHostingController(rootView: commandBox().background(P.windowBackground))
        let p = NSPanel(contentViewController: host)
        p.styleMask = [.titled, .closable, .fullSizeContentView]
        p.title = "SkyDive"
        p.titleVisibility = .hidden
        p.titlebarAppearsTransparent = true
        p.level = .floating
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        p.setAccessibilityLabel("SkyDive command box")
        if let screen = NSScreen.main {
            p.setFrameOrigin(CommandBox.floatingOrigin(size: p.frame.size, visibleFrame: screen.visibleFrame))
        }
        commandPanel = p
        p.makeKeyAndOrderFront(nil)
    }

    /// Talk (hold), open the command box, and the optional extra stop
    /// shortcut, from Settings. Esc twice is separate (the input tap) and always on.
    func registerShortcuts() {
        hotkey = nil
        stopHotkey = nil
        openHotkey = nil
        dictateHotkey = nil
        var taken: [String] = []
        let talk = state.companion.talk
        refreshIndicator()  // the tooltip names the chosen talk shortcut
        let h = Hotkey(id: 1, keyCode: UInt32(talk.keyCode), modifiers: talk.carbonModifiers,
                       down: { [weak self] in self?.state.startListening() },
                       up: { [weak self] in self?.state.stopListening() })
        if h.registered { hotkey = h } else { taken.append(talk.display) }
        if let dictate = state.companion.dictate {
            // Dictation (T9.6): hold to type what you say into the focused field.
            let d = Hotkey(id: 4, keyCode: UInt32(dictate.keyCode), modifiers: dictate.carbonModifiers,
                           down: { [weak self] in self?.state.startDictating() },
                           up: { [weak self] in self?.state.stopListening() })
            if d.registered { dictateHotkey = d } else { taken.append(dictate.display) }
        }
        if let stop = state.companion.stop {
            let s = Hotkey(id: 2, keyCode: UInt32(stop.keyCode), modifiers: stop.carbonModifiers,
                           down: { [weak self] in self?.state.stop() }, up: {})
            if s.registered { stopHotkey = s } else { taken.append(stop.display) }
        }
        // The open shortcut: refused when it is the talk or stop shortcut, or
        // one macOS holds itself; said so in Settings and onboarding.
        let c = state.companion
        var openProblem = CommandBox.openShortcutProblem(open: c.open, talk: c.talk, stop: c.stop,
                                                         systemHeld: c.open.map(systemHolds) ?? false)
        if let open = c.open, openProblem == nil {
            let o = Hotkey(id: 3, keyCode: UInt32(open.keyCode), modifiers: open.carbonModifiers,
                           down: { [weak self] in self?.openCommandBox() }, up: {})
            if o.registered {
                openHotkey = o
            } else {
                openProblem = CommandBox.openShortcutProblem(open: open, talk: c.talk, stop: c.stop,
                                                             systemHeld: false, registered: false)
            }
        }
        state.openShortcutNote = openProblem
        let held = systemHolds(talk)
        state.shortcutNote = !taken.isEmpty
            ? "\(taken.joined(separator: " and ")) is already used by another app. Pick another shortcut."
            : (held ? SystemShortcuts.note(talk) : nil)
    }

    func applicationWillTerminate(_ n: Notification) {
        state.history.flush()  // a running task's last progress
        state.session?.close()
        state.brain.stop()  // only stops a brain this app started
    }

    /// "Screen → OpenAI" next to the icon only while SkyDive is active (a
    /// task, push to talk, Live, hands-free: anything with the mic open), so
    /// the hands-free indicator stays the whole time (D-024). Idle shows the
    /// bare icon; the full sentence is always the tooltip and accessibility label.
    func refreshIndicator() {
        guard let item = statusItem, let b = item.button else { return }
        let activity = state.menuBarActivity
        b.image = StatusIcon.image(running: activity.isActive)
        let label = activity.displayLabel
        let word = label == .idle ? "" : ", \(label.word)"
        if state.status == .connected {
            let title = MenuBarTitle.text(connected: true, active: activity.isActive, title: state.menuBarTitle)
            item.length = title.isEmpty ? NSStatusItem.squareLength : NSStatusItem.variableLength
            b.imagePosition = title.isEmpty ? .imageOnly : .imageLeading
            b.title = title
            b.toolTip = "\(state.sendingText). Hold \(state.companion.talk.display) to talk."
            b.setAccessibilityLabel("SkyDive\(word). \(state.sendingText)")
        } else {
            item.length = NSStatusItem.squareLength
            b.title = ""
            b.imagePosition = .imageOnly
            b.toolTip = "SkyDive: hold \(state.companion.talk.display) to talk. Not sending anything."
            b.setAccessibilityLabel("SkyDive\(word)")
        }
    }

    @objc func saveDiagnostics() { MainActor.assumeIsolated { Diagnostics.save() } }

    @objc func togglePopover() {
        guard let b = statusItem?.button else { return }
        if let e = NSApp.currentEvent, e.type == .rightMouseUp || e.modifierFlags.contains(.control) {
            popover.performClose(nil)
            statusMenu().popUp(positioning: nil, at: NSPoint(x: 0, y: b.bounds.height + 4), in: b)
            return
        }
        if popover.isShown { popover.performClose(nil) } else { popover.show(relativeTo: b.bounds, of: b, preferredEdge: .minY) }
    }

    /// Right-click (or Control-click) on the menu-bar icon.
    func statusMenu() -> NSMenu {
        let m = NSMenu()
        m.autoenablesItems = false
        let about = NSMenuItem(title: "About SkyDive", action: #selector(showAbout), keyEquivalent: "")
        about.target = self
        m.addItem(about)
        m.addItem(.separator())
        if let u = updates {
            let check = NSMenuItem(title: u.menuTitle, action: #selector(UpdateController.menuAction), keyEquivalent: "")
            check.target = u
            check.isEnabled = u.menuEnabled
            m.addItem(check)
            if let old = u.installer.rollbackVersion {
                let back = NSMenuItem(title: "Go back to SkyDive \(old)…", action: #selector(UpdateController.rollbackAction),
                                      keyEquivalent: "")
                back.target = u
                m.addItem(back)
            }
            m.addItem(.separator())
        }
        let settings = NSMenuItem(title: "Settings…", action: #selector(openSettingsWindow), keyEquivalent: ",")
        settings.target = self
        m.addItem(settings)
        let history = NSMenuItem(title: "History…", action: #selector(openHistoryWindow), keyEquivalent: "y")
        history.target = self
        m.addItem(history)
        let diagnostics = NSMenuItem(title: "Save Diagnostics…", action: #selector(saveDiagnostics), keyEquivalent: "")
        diagnostics.target = self
        m.addItem(diagnostics)
        m.addItem(withTitle: "Quit SkyDive", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        return m
    }

    @objc func openSettingsWindow() { show("settings") }

    @objc func openHistoryWindow() { showHistory(selecting: nil) }

    /// The standard About panel (name, version, copyright from Info.plist).
    @objc func showAbout() {
        popover.performClose(nil)
        NSApp.activate(ignoringOtherApps: true)
        NSApp.orderFrontStandardAboutPanel(nil)
    }

    /// The popover's content (also the floating command box).
    func commandBox() -> PopoverView {
        PopoverView(state: state, openSettings: { [weak self] in self?.show("settings") },
                    openHistory: { [weak self] id in self?.showHistory(selecting: id) })
    }

    /// History, with `id` selected when given. The selection is the
    /// window's starting state, so an open History window is rebuilt in place.
    func showHistory(selecting id: String?) {
        guard let id, let old = windows["history"] else {
            if let id { windows["history"] = historyWindow(selecting: id) }
            show("history")
            return
        }
        let w = historyWindow(selecting: id)
        w.setFrame(old.frame, display: false)
        old.close()
        windows["history"] = w
        show("history")
    }

    private func historyWindow(selecting id: String) -> NSWindow {
        let w = AppWindows.make("history", state: state, historySelection: id)
        w.isReleasedWhenClosed = false
        w.center()
        return w
    }

    /// The app menu's update item follows the update phase (title, progress, enabled).
    func refreshUpdateItem() {
        guard let u = updates else { return }
        updateItem.title = u.menuTitle
        updateItem.isEnabled = u.menuEnabled
    }

    func show(_ name: String) {
        popover.performClose(nil)
        if let w = windows[name] {
            w.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        let w = AppWindows.make(name, state: state) { [weak self] in
            self?.windows[name]?.close()
            if name != "disclosure" { self?.state.connect() }  // accepting connects by itself
        }
        w.isReleasedWhenClosed = false
        w.center()
        windows[name] = w
        w.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
}

enum AppWindows {
    static func make(_ name: String, state: AppState, historySelection: String? = nil,
                     onboardingDone: @escaping () -> Void = {}) -> NSWindow {
        if name == "settings" { return SettingsTabs.window(state: state) }  // toolbar tabs
        let view: AnyView
        var style: NSWindow.StyleMask = [.titled, .closable, .miniaturizable]
        var title = "SkyDive"
        switch name {
        case "onboarding":
            // A first run picks up where it left off (a relaunch for Screen
            // Recording); Run onboarding again starts from the agent page.
            let flow = state.onboarded ? OnboardingFlow()
                : OnboardingFlow.resume(saved: state.onboardingResumeStep,
                                        .init(consentCovered: state.disclosureAccepted,
                                              permissionsGranted: PermissionsModel.allGranted))
            view = AnyView(OnboardingView(state: state, flow: flow, finish: onboardingDone))
            style.insert(.fullSizeContentView)
        case "history":
            view = AnyView(HistoryView(state: state, selection: historySelection))
            title = "History"
            style.insert(.fullSizeContentView)
        case "disclosure":
            view = AnyView(DisclosureView(state: state, done: onboardingDone))
            title = "SkyDive"  // the page's own heading says what it is
        default:
            view = AnyView(PopoverView(state: state).background(P.windowBackground))
        }
        let host = NSHostingController(rootView: view)
        let w = NSWindow(contentViewController: host)
        w.styleMask = style
        w.title = title
        if name == "onboarding" {
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
        }
        if name == "history" {
            // Quiet chrome like the mock: no visible title, content runs under the bar.
            w.titleVisibility = .hidden
            w.titlebarAppearsTransparent = true
        }
        return w
    }
}

/// The text next to the menu-bar icon: the short recipient line only while
/// SkyDive is active; nothing while idle or not connected.
enum MenuBarTitle {
    static func text(connected: Bool, active: Bool, title: String) -> String {
        connected && active && !title.isEmpty ? " " + title : ""
    }
}

/// Menu-bar icon: template outline, with an orange dot during tasks or microphone capture.
enum StatusIcon {
    static func image(running: Bool) -> NSImage {
        let size = NSSize(width: 18, height: 18)
        let img = NSImage(size: size, flipped: true) { _ in
            let k: CGFloat = 14 / CGFloat(SkyDiveMark.box)
            let p = NSBezierPath()
            for (i, v) in SkyDiveMark.outline.enumerated() {
                let pt = NSPoint(x: 2 + CGFloat(v.x) * k, y: 2 + CGFloat(v.y) * k)
                if i == 0 { p.move(to: pt) } else { p.line(to: pt) }
            }
            p.close()
            p.lineJoinStyle = .round
            p.lineWidth = 1.4
            NSColor.black.setStroke()
            p.stroke()
            if running {
                NSColor(srgbRed: 0.055, green: 0.624, blue: 0.682, alpha: 1).setFill()  // accent teal
                NSBezierPath(ovalIn: NSRect(x: 13, y: 13, width: 4, height: 4)).fill()
            }
            return true
        }
        img.isTemplate = !running
        return img
    }
}

/// Global hotkey with press and release (push to talk), via Carbon.
final class Hotkey {
    var ref: EventHotKeyRef?
    var handler: EventHandlerRef?
    let id: UInt32
    let down: () -> Void
    let up: () -> Void
    /// False when another app already registered the same shortcut.
    private(set) var registered = false

    init(id: UInt32, keyCode: UInt32, modifiers: UInt32, down: @escaping () -> Void, up: @escaping () -> Void) {
        self.id = id
        self.down = down
        self.up = up
        var types = [EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed)),
                     EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased))]
        let me = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(GetApplicationEventTarget(), { _, event, data in
            guard let data, let event else { return OSStatus(eventNotHandledErr) }
            let hk = Unmanaged<Hotkey>.fromOpaque(data).takeUnretainedValue()
            var hid = EventHotKeyID()
            GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil,
                              MemoryLayout<EventHotKeyID>.size, nil, &hid)
            // Each shortcut has its own handler: pass the others' events on.
            guard hid.id == hk.id else { return OSStatus(eventNotHandledErr) }
            if GetEventKind(event) == UInt32(kEventHotKeyPressed) { hk.down() } else { hk.up() }
            return noErr
        }, 2, &types, me, &handler)
        let status = RegisterEventHotKey(keyCode, modifiers, EventHotKeyID(signature: OSType(0x4646_4C4C), id: id),
                                         GetApplicationEventTarget(), 0, &ref)
        registered = status == noErr
    }

    deinit {
        if let ref { UnregisterEventHotKey(ref) }
        if let handler { RemoveEventHandler(handler) }
    }
}

// MARK: - Entry

let argv = CommandLine.arguments
let app = NSApplication.shared
if let i = argv.firstIndex(of: "--render-onboarding"), i + 1 < argv.count {
    exit(MainActor.assumeIsolated { OnboardingRender.run(to: argv[i + 1]) } ? 0 : 1)
} else if let i = argv.firstIndex(of: "--shot"), i + 1 < argv.count {
    Shots.run(name: argv[i + 1], argv: argv)
} else if let i = argv.firstIndex(of: "--self-test"), i + 1 < argv.count {
    SelfTest.run(outDir: argv[i + 1])
} else {
    let delegate = AppDelegate()
    app.delegate = delegate
    app.setActivationPolicy(.accessory)
    withExtendedLifetime(delegate) { app.run() }
}
