import AppKit
import SkyDiveDesktop
import SkyDiveCore
import SwiftUI

/// `SkyDiveApp --render-onboarding DIR`: every onboarding screen to PNG,
/// light and dark, at 2x. Each screen is hosted in a real window far off
/// every screen and captured as the window server draws it (the way
/// `scripts/snapshots.sh` does), so native controls look as on screen. No
/// brain, no microphone, no CLI. A throwaway Keychain service is used so no
/// real key is read, and settings live in a throwaway suite.
@MainActor
enum OnboardingRender {
    struct Shot {
        let name: String
        let step: OnboardingStep
        var guide: GuidePhase = .idle
        /// Accessibility, Screen Recording, Microphone; nil = this Mac's real state.
        var grants: [Bool]? = [true, false, false]
        var keyCheck: KeyCheckPhase = .idle
        var keyFieldOpen: Bool?
        var setup: (AppState) -> Void = { _ in }
    }

    /// `--shot onboarding-<name>`; older page names still work ("voice" is
    /// the page that was dropped: it shows the page after the permissions).
    nonisolated static func step(named n: String) -> OnboardingStep {
        switch n {
        case "share": return .share
        case "permissions": return .permissions
        case "voice", "modes", "try", "practice": return .practice
        default: return .agent  // "", "agent", "model"
        }
    }

    /// Fake accounts for the agent page: no CLI runs while rendering.
    static func accounts(_ signedIn: [AgentCLI]) -> [AgentCLI: AgentAccount] {
        Dictionary(uniqueKeysWithValues: AgentCLI.allCases.map { ($0, signedIn.contains($0) ? .signedIn : .missing) })
    }

    static let shots: [Shot] = [
        Shot(name: "1-agent", step: .agent) { s in
            s.agentAccounts = accounts([.codex, .claude, .antigravity])
            s.chatgptSignIn = .chatgpt
        },
        Shot(name: "1-agent-chatgpt", step: .agent) { s in
            s.agentAccounts = accounts([.codex, .claude])
            s.chatgptSignIn = .chatgpt
            s.provider = ChatGPTPlan.providerName
            s.model = "default"
        },
        Shot(name: "1-agent-key", step: .agent, keyCheck: .done(.refused)) { s in
            s.agentAccounts = accounts([])
            s.provider = "Anthropic"
            s.model = BrainLaunch.provider(named: "Anthropic").defaultModel
        },
        Shot(name: "1-agent-checking", step: .agent) { s in
            s.agentAccounts = Dictionary(uniqueKeysWithValues: AgentCLI.allCases.map { ($0, AgentAccount.checking) })
        },
        Shot(name: "2-share", step: .share),
        Shot(name: "2-share-one-app", step: .share) { s in s.captureMode = .app; s.privateApp = "Safari" },
        Shot(name: "3-permissions", step: .permissions),
        Shot(name: "3-permissions-none", step: .permissions, grants: [false, false, false]),
        Shot(name: "3-permissions-all", step: .permissions, grants: [true, true, true]),
        Shot(name: "4-try", step: .practice),
        Shot(name: "4-try-typing", step: .practice, guide: .typing),
        Shot(name: "4-try-done", step: .practice, guide: .done),
    ]

    /// A fresh state shaped like a first launch: OpenAI picked, no key, Live
    /// off, consent given (so the later steps show their normal state).
    static func reset(_ s: AppState) {
        s.keyIsSaved = { _ in false }  // a first launch: no key saved, no Keychain read
        s.provider = "OpenAI"
        s.model = "gpt-6-luna"
        s.chatgptSignIn = .missing
        s.agentAccounts = accounts([])
        s.speechModel = ""
        s.captureMode = .screen
        s.privateApp = ""
        s.mode = .background
        s.voiceOn = false
        s.voiceEngine = .system
        s.voiceLocal = false
        s.confirmRisky = true
        s.demo = .idle
        s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    }

    /// The screen for `shot` on `state` (already reset and set up), as a preview.
    static func view(_ shot: Shot, _ state: AppState) -> some View {
        OnboardingView(state: state, flow: .walked(to: shot.step), guide: shot.guide,
                       previewGrants: shot.grants ?? [true, false, false], keyCheck: shot.keyCheck, keyFieldOpen: shot.keyFieldOpen)
            .environment(\.onboardingStatic, true)
    }

    static func run(to dir: String) -> Bool {
        KeychainStore.service = "ai.skydive.onboarding-render"
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)  // may own windows; no Dock icon
        app.finishLaunching()
        let out = URL(fileURLWithPath: dir)
        try? FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
        // Settings in a throwaway suite, removed afterwards: the user's own are never read or written.
        guard let store = UserDefaults(suiteName: suite) else { return false }
        store.removePersistentDomain(forName: suite)
        AppState.store = store
        HistoryStore.enabled = false
        defer { store.removePersistentDomain(forName: suite) }
        let state = AppState.shared
        var ok = true
        for shot in shots {
            for dark in [false, true] {
                reset(state)
                shot.setup(state)
                let file = out.appendingPathComponent("\(shot.name)-\(dark ? "dark" : "light").png")
                guard let image = capture(view(shot, state), dark: dark),
                      let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]),
                      (try? png.write(to: file)) != nil else {
                    print("failed \(file.path)")
                    ok = false
                    continue
                }
                print(file.path)
            }
        }
        return ok
    }

    static let suite = "ai.skydive.app.onboarding-render"

    // MARK: - Window capture

    /// Hosts `view` in a titled window with a hidden title bar (as the app
    /// shows onboarding), far off every screen, and captures it.
    static func capture<V: View>(_ view: V, dark: Bool) -> CGImage? {
        let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        NSApplication.shared.appearance = appearance
        // The style first, then the content: the window then fits the view exactly.
        let w = OffscreenRenderWindow(contentRect: .zero, styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView],
                                      backing: .buffered, defer: false)
        let host = NSHostingController(rootView: view)
        host.sizingOptions = []  // the window is the view's size (below), as in the app
        w.contentViewController = host
        w.setContentSize(OnboardingView.size)
        w.isReleasedWhenClosed = false
        w.appearance = appearance
        w.titlebarAppearsTransparent = true
        w.titleVisibility = .hidden
        w.setFrameOrigin(OffscreenRenderWindow.origin)
        w.orderFrontRegardless()
        defer {
            w.orderOut(nil)
            w.contentViewController = nil
            w.close()
        }
        for _ in 0..<5 {
            w.contentView?.layoutSubtreeIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.06))
        }
        return windowImage(w) ?? cachedImage(w)
    }

    /// The window as the window server composites it (this process's own
    /// window only). CGWindowListCreateImage is looked up at run time: the
    /// SDK marks it obsolete from macOS 15, and it still captures a
    /// process's own windows.
    static func windowImage(_ w: NSWindow) -> CGImage? {
        typealias Create = @convention(c) (CGRect, UInt32, UInt32, UInt32) -> Unmanaged<CGImage>?
        guard let sym = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGWindowListCreateImage") else { return nil }  // RTLD_DEFAULT
        let create = unsafeBitCast(sym, to: Create.self)
        let options = CGWindowImageOption([.boundsIgnoreFraming, .bestResolution]).rawValue
        return create(.null, CGWindowListOption.optionIncludingWindow.rawValue, CGWindowID(w.windowNumber), options)?.takeRetainedValue()
    }

    /// Fallback: AppKit's own drawing of the window at 2x (no materials).
    static func cachedImage(_ w: NSWindow) -> CGImage? {
        guard let view = w.contentView?.superview ?? w.contentView else { return nil }
        let b = view.bounds
        guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(b.width * 2), pixelsHigh: Int(b.height * 2),
                                         bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                         colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
        rep.size = b.size
        w.appearance?.performAsCurrentDrawingAppearance { view.cacheDisplay(in: b, to: rep) }
        return rep.cgImage
    }
}

/// A window AppKit never moves back onto a screen, so a render never shows
/// up on the display (titled windows are otherwise pulled on screen).
final class OffscreenRenderWindow: NSWindow {
    static let origin = NSPoint(x: -40_000, y: -40_000)
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}
