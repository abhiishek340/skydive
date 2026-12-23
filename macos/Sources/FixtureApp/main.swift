import AppKit
import SwiftUI

// FixtureApp: a tiny, deterministic target for SkyDive's input tests.
// A search field, a Search button, a result label, and a Send button that asks
// for confirmation. Every control has an accessibility identifier so tests can
// read state back through AX. It never activates itself, so tests can prove
// that input reaches it while another app stays frontmost.
//
// Environment (set with `open -g -n --env NAME=1 FixtureApp.app`):
//   FIXTURE_PLAYGROUND=1  more controls under the main ones (a password field,
//                         a double-click target, a modifier check, a drag pad
//                         and a scroll list), one per input verb, for
//                         macos/scripts/e2e_fixture.sh
//   FIXTURE_ACCESSORY=1   run as an accessory app (no Dock icon), so the window
//                         also shows on the Space of another app's full-screen
//                         window: a regular app's window stays off screen there,
//                         and capture then refuses ("no capturable window")
//   FIXTURE_LOG=1         log every input event the app receives (stderr)
//   FIXTURE_ACTIVATE=1    activate on launch (manual runs only)
//   FIXTURE_TITLE_FROM_SEARCH=1  each search sets the window title to
//                         "FixtureApp: <query>" (the client's window_title, P-14)

final class FixtureModel: ObservableObject {
    @Published var query = ""
    @Published var result = "No search yet"
    @Published var sendState = "Not sent"
    @Published var confirming = false
    @Published var searches = 0
    @Published var results: [String] = []
    @Published var opened = "Nothing opened"
    // Playground (FIXTURE_PLAYGROUND=1)
    @Published var password = ""
    @Published var doubles = 0
    @Published var keys = "Not clicked"
    @Published var drag = "Not held"
    @Published var topRow = 0
    /// FIXTURE_TITLE_FROM_SEARCH=1: told each search's query.
    var onSearch: ((String) -> Void)?

    func search() {
        onSearch?(query)
        searches += 1
        result = query.isEmpty ? "Type something first" : "Results for \(query)"
        results = query.isEmpty ? [] : (1...3).map { "\(query) result \($0)" }
        opened = "Nothing opened"
    }

    /// What clicked the modifier check: the held modifiers on the event and
    /// whether it was a real mouse event or an accessibility press (which
    /// carries no modifiers).
    func checkKeys(_ event: NSEvent?) {
        guard let e = event, e.type == .leftMouseUp || e.type == .leftMouseDown else {
            keys = "Clicked by accessibility"
            return
        }
        let names: [(NSEvent.ModifierFlags, String)] = [(.control, "control"), (.option, "option"), (.shift, "shift"), (.command, "cmd")]
        let held = names.filter { e.modifierFlags.contains($0.0) }.map(\.1)
        keys = "Clicked with " + (held.isEmpty ? "no keys" : held.joined(separator: "+"))
    }
}

/// A plain AppKit scroll view of numbered rows; reports the top row, so a
/// test can read back over AX how far a posted scroll moved it.
struct ScrollList: NSViewRepresentable {
    static let rows = 60
    static let rowHeight: CGFloat = 20
    @ObservedObject var model: FixtureModel

    final class Flipped: NSView { override var isFlipped: Bool { true } }

    final class Coordinator: NSObject {
        let model: FixtureModel
        init(model: FixtureModel) { self.model = model }
        @objc func scrolled(_ note: Notification) {
            guard let clip = note.object as? NSClipView else { return }
            let row = Int((clip.bounds.origin.y / ScrollList.rowHeight).rounded())
            if row != model.topRow { model.topRow = row }
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(model: model) }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        let doc = Flipped(frame: NSRect(x: 0, y: 0, width: 150, height: CGFloat(Self.rows) * Self.rowHeight))
        for i in 0..<Self.rows {
            let label = NSTextField(labelWithString: "Row \(i + 1)")
            label.frame = NSRect(x: 6, y: CGFloat(i) * Self.rowHeight + 2, width: 130, height: 16)
            doc.addSubview(label)
        }
        scroll.documentView = doc
        scroll.contentView.postsBoundsChangedNotifications = true
        NotificationCenter.default.addObserver(context.coordinator, selector: #selector(Coordinator.scrolled(_:)),
                                               name: NSView.boundsDidChangeNotification, object: scroll.contentView)
        scroll.setAccessibilityIdentifier("scroll-list")
        return scroll
    }

    func updateNSView(_ nsView: NSScrollView, context: Context) {}
}

/// An AppKit view that reports mouse down, drags and up from the events it
/// gets (SwiftUI's DragGesture also reads the hardware button state, so it
/// ignores a drag posted to the process).
struct DragPad: NSViewRepresentable {
    @ObservedObject var model: FixtureModel

    final class Pad: NSView {
        var model: FixtureModel?
        var start: NSPoint?
        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
        override func draw(_ dirtyRect: NSRect) {
            NSColor.controlAccentColor.withAlphaComponent(0.25).setFill()
            NSBezierPath(roundedRect: bounds, xRadius: 6, yRadius: 6).fill()
            let text = "Drag pad" as NSString
            let attrs: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]
            let size = text.size(withAttributes: attrs)
            text.draw(at: NSPoint(x: bounds.midX - size.width / 2, y: bounds.midY - size.height / 2), withAttributes: attrs)
        }
        func moved(_ e: NSEvent) -> String {
            guard let s = start else { return "0,0" }
            let p = e.locationInWindow
            // Down is positive, like screen coordinates.
            return "\(Int((p.x - s.x).rounded())),\(Int((s.y - p.y).rounded()))"
        }
        override func mouseDown(with e: NSEvent) {
            start = e.locationInWindow
            model?.drag = "Held, moved 0,0"
        }
        override func mouseDragged(with e: NSEvent) { model?.drag = "Held, moved \(moved(e))" }
        override func mouseUp(with e: NSEvent) {
            model?.drag = "Released after \(moved(e))"
            start = nil
        }
    }

    func makeNSView(context: Context) -> Pad {
        let v = Pad()
        v.model = model
        v.setAccessibilityElement(true)
        v.setAccessibilityRole(.group)
        v.setAccessibilityLabel("Drag pad")
        v.setAccessibilityIdentifier("drag-pad")
        return v
    }

    func updateNSView(_ nsView: Pad, context: Context) {}
}

/// FIXTURE_PLAYGROUND=1: one control per input verb, each with a label that
/// says what reached it.
struct PlaygroundView: View {
    @ObservedObject var model: FixtureModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Divider()
            HStack(spacing: 8) {
                SecureField("Password", text: $model.password)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 180)
                    .accessibilityIdentifier("password-field")
                Text("Password: \(model.password.count) characters")
                    .accessibilityIdentifier("password-state")
            }
            HStack(spacing: 8) {
                Text("Double-click me")
                    .padding(.horizontal, 10).padding(.vertical, 5)
                    .background(RoundedRectangle(cornerRadius: 5).fill(Color.secondary.opacity(0.2)))
                    .contentShape(Rectangle())
                    .onTapGesture(count: 2) { model.doubles += 1 }
                    .accessibilityIdentifier("double-target")
                Text("Double clicks: \(model.doubles)")
                    .accessibilityIdentifier("double-state")
            }
            HStack(spacing: 8) {
                Button("Check keys") { model.checkKeys(NSApp.currentEvent) }
                    .accessibilityIdentifier("keys-button")
                Text(model.keys)
                    .accessibilityIdentifier("keys-state")
            }
            HStack(spacing: 8) {
                DragPad(model: model)
                    .frame(width: 160, height: 40)
                Text(model.drag)
                    .accessibilityIdentifier("drag-state")
            }
            HStack(alignment: .top, spacing: 8) {
                ScrollList(model: model)
                    .frame(width: 160, height: 80)
                Text("Top row: \(model.topRow)")
                    .accessibilityIdentifier("scroll-state")
            }
        }
    }
}

struct FixtureView: View {
    static let playgroundHeight: CGFloat = 640

    @ObservedObject var model: FixtureModel
    var playground = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Fixture").font(.system(size: 20, weight: .semibold))
            HStack(spacing: 8) {
                TextField("Search", text: $model.query)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityIdentifier("search-field")
                    .onSubmit { model.search() }
                Button("Search") { model.search() }
                    .keyboardShortcut(.defaultAction)
                    .accessibilityIdentifier("search-button")
            }
            Text(model.result)
                .font(.system(size: 14, design: .monospaced))
                .accessibilityIdentifier("result-label")
            // Search results: a list to point at ("open the second result").
            ForEach(Array(model.results.enumerated()), id: \.offset) { i, r in
                Button(r) { model.opened = "Opened \(r)" }
                    .buttonStyle(.link)
                    .accessibilityIdentifier("result-\(i + 1)")
            }
            Text(model.opened)
                .font(.system(size: 12))
                .foregroundStyle(.secondary)
                .accessibilityIdentifier("opened-label")
            Divider()
            HStack(spacing: 8) {
                Button("Send") { model.confirming = true }
                    .accessibilityIdentifier("send-button")
                Text(model.sendState)
                    .foregroundStyle(.secondary)
                    .accessibilityIdentifier("send-state")
            }
            if model.confirming {
                HStack(spacing: 8) {
                    Text("Send this message?")
                    Button("Confirm") {
                        model.sendState = "Sent"
                        model.confirming = false
                    }.accessibilityIdentifier("confirm-send")
                    Button("Cancel") {
                        model.sendState = "Cancelled"
                        model.confirming = false
                    }.accessibilityIdentifier("cancel-send")
                }
            }
            if playground { PlaygroundView(model: model) }
            Spacer(minLength: 0)
        }
        .padding(20)
        .frame(width: 420, height: playground ? FixtureView.playgroundHeight : 340, alignment: .topLeading)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    let model = FixtureModel()
    var window: NSWindow?

    func installMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit FixtureApp", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)
        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)
        NSApp.mainMenu = main
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        installMenu()
        startEventLog()
        let playground = ProcessInfo.processInfo.environment["FIXTURE_PLAYGROUND"] == "1"
        let w = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 420, height: playground ? FixtureView.playgroundHeight : 340),
            styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        w.title = "FixtureApp"
        if ProcessInfo.processInfo.environment["FIXTURE_TITLE_FROM_SEARCH"] == "1" {
            model.onSearch = { [weak w] q in w?.title = q.isEmpty ? "FixtureApp" : "FixtureApp: \(q)" }
        }
        w.contentView = NSHostingView(rootView: FixtureView(model: model, playground: playground))
        w.isReleasedWhenClosed = false
        if let screen = NSScreen.main {
            // bottom-right corner of the main screen, away from where people work
            let f = screen.visibleFrame
            w.setFrameOrigin(NSPoint(x: f.maxX - 460, y: f.minY + 40))
        }
        // On every Space (also next to full-screen apps), so tests do not depend
        // on which Space the user is in. Show without activating: tests run
        // while another app stays frontmost.
        w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        w.orderFront(nil)
        window = w
        FileHandle.standardError.write(Data("FixtureApp: window at \(w.frame) visible=\(w.isVisible)\n".utf8))
        if ProcessInfo.processInfo.environment["FIXTURE_ACTIVATE"] == "1" {
            NSApp.activate(ignoringOtherApps: true)
            w.makeKeyAndOrderFront(nil)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) { log("terminating") }

    /// FIXTURE_LOG=1: log every input event the app receives (stderr), so
    /// tests can see what reached it and how.
    func startEventLog() {
        guard ProcessInfo.processInfo.environment["FIXTURE_LOG"] == "1" else { return }
        NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .keyUp, .flagsChanged, .leftMouseDown, .leftMouseUp, .leftMouseDragged, .rightMouseDown, .rightMouseUp, .scrollWheel, .mouseMoved]) { e in
            var s = "event \(e.type.rawValue) win=\(e.windowNumber) loc=\(e.locationInWindow) mods=0x\(String(e.modifierFlags.rawValue, radix: 16))"
            if e.type == .scrollWheel { s += " dy=\(e.scrollingDeltaY)" }
            if [.leftMouseDown, .leftMouseUp].contains(e.type) { s += " clicks=\(e.clickCount)" }
            if e.type == .keyDown || e.type == .keyUp { s += " key=\(e.keyCode) chars=\(e.characters ?? "")" }
            // SkyDive tags what it posts (SkyDive.eventTag in eventSourceUserData);
            // the user's own pointer over the window comes untagged.
            if e.cgEvent?.getIntegerValueField(.eventSourceUserData) == 0x05C7_D1FE { s += " skydive" }
            self.log(s)
            return e
        }
        NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: nil, queue: nil) { _ in
            self.log("window will close\n" + Thread.callStackSymbols.prefix(12).joined(separator: "\n"))
        }
    }

    func log(_ s: String) { FileHandle.standardError.write(Data("FixtureApp: \(s)\n".utf8)) }
}

/// `FixtureApp --render out.png [--dark]`: draw the window's content offscreen
/// (never shown, nothing on screen read) after a search for "invoice", and
/// write the controls' frames (points, top-left) to out.json. Used by
/// `skydive-agent draw-shots` to put drawings over the fixture in screenshots.
func renderFixture(to path: String, dark: Bool) -> Int32 {
    _ = NSApplication.shared
    let model = FixtureModel()
    model.query = "invoice"
    model.search()
    let size = NSSize(width: 420, height: 340)
    let root = FixtureView(model: model).background(Color(nsColor: .windowBackgroundColor))
    let view = NSHostingView(rootView: root)
    view.frame = NSRect(origin: .zero, size: size)
    let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
    view.appearance = appearance
    let w = NSWindow(contentRect: view.frame, styleMask: [.borderless], backing: .buffered, defer: true)
    w.appearance = appearance
    w.contentView = view
    view.layoutSubtreeIfNeeded()
    guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2),
                                     bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                     colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return 1 }
    rep.size = size
    NSAppearance.current = appearance
    view.cacheDisplay(in: view.bounds, to: rep)
    guard let png = rep.representation(using: .png, properties: [:]) else { return 1 }
    var frames: [String: [Double]] = [:]
    func walk(_ v: NSView) {
        for s in v.subviews {
            if let c = s as? NSControl {
                var r = view.convert(s.bounds, from: s)
                if !view.isFlipped { r.origin.y = size.height - r.maxY }
                let name = (c as? NSTextField)?.placeholderString ?? (c as? NSButton)?.title ?? c.stringValue
                if !name.isEmpty, frames[name] == nil { frames[name] = [r.minX, r.minY, r.width, r.height] }
            }
            walk(s)
        }
    }
    walk(view)
    do {
        try png.write(to: URL(fileURLWithPath: path))
        let json = try JSONSerialization.data(withJSONObject: frames, options: [.sortedKeys, .prettyPrinted])
        try json.write(to: URL(fileURLWithPath: (path as NSString).deletingPathExtension + ".json"))
    } catch {
        FileHandle.standardError.write(Data("FixtureApp: \(error)\n".utf8))
        return 1
    }
    return 0
}

if let i = CommandLine.arguments.firstIndex(of: "--render"), i + 1 < CommandLine.arguments.count {
    exit(renderFixture(to: CommandLine.arguments[i + 1], dark: CommandLine.arguments.contains("--dark")))
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
// An accessory app's window also shows beside another app's full-screen window.
app.setActivationPolicy(ProcessInfo.processInfo.environment["FIXTURE_ACCESSORY"] == "1" ? .accessory : .regular)
app.run()
