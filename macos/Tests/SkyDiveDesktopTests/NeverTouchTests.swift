import CoreImage
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// T7.4: never-touch apps. The list matches like the brain's; input that
/// would land on a listed app is refused in every acting mode, a held button
/// can always be let go, and whole-screen frames black the apps' windows out.
/// No screen capture, AX reads or OS events.
@Suite struct NeverTouchTests {
    static let list = NeverTouchList(["1Password", "Outlook", "com.example.bank"])
    static let vault = RunningAppInfo(name: "1Password 8", bundleID: "com.1password.1password")
    static let notes = RunningAppInfo(name: "Notes", bundleID: "com.apple.Notes")
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    @Test func namesMatchAsWholeWordsAndBundleIDsExactly() {
        let l = Self.list
        #expect(l.matches(name: "1Password", bundleID: nil))
        #expect(l.matches(name: "1password 8.app", bundleID: nil))
        #expect(l.matches(name: "Microsoft Outlook", bundleID: nil))
        #expect(!l.matches(name: "Mailplane", bundleID: nil))
        #expect(l.matches(name: "Bank", bundleID: "com.example.bank"))
        #expect(!l.matches(name: nil, bundleID: "com.example.bank.helper"))
        #expect(l.matches(name: "com.example.bank", bundleID: nil))  // `open com.example.bank`
        #expect(!NeverTouchList().matches(name: "1Password", bundleID: nil))
        #expect(!NeverTouchList(["", "  "]).matches(name: "Notes", bundleID: nil))
    }

    /// Windows: left half 1Password, right half Notes; Notes is in front.
    func executor(_ mode: InputMode, front: RunningAppInfo = notes) -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: mode, poster: poster)
        e.neverTouch = Self.list
        e.appAt = { p in p.x < 500 ? Self.vault : Self.notes }
        e.appOf = { pid in pid == 1 ? Self.vault : Self.notes }
        e.frontmostPID = { front == Self.vault ? 1 : 2 }
        return (e, poster)
    }

    @Test(arguments: [InputMode.drive, .background])
    func pointerInputOnAListedAppIsRefused(mode: InputMode) {
        let (e, poster) = executor(mode)
        let click = e.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: Self.m)
        #expect(!click.ok && click.error == NeverTouchList.refusal)
        #expect(!e.execute(.scroll(x: 100, y: 100, dx: 0, dy: 300), mapping: Self.m).ok)
        #expect(!e.execute(.drag(x1: 700, y1: 100, x2: 100, y2: 100), mapping: Self.m).ok)  // dropped on it
        #expect(poster.log.isEmpty)
        #expect(!(click.error ?? "").contains("1Password"))  // never names the app to the brain
    }

    @Test func otherAppsAreUntouchedAndMovesOnlyHover() {
        let (e, poster) = executor(.drive)
        #expect(e.execute(.click(x: 700, y: 100, button: .left, count: 1), mapping: Self.m).ok)
        #expect(e.execute(.move(x: 100, y: 100), mapping: Self.m).ok)
        #expect(!poster.log.isEmpty)
    }

    @Test func keysWhereAListedAppHasFocusAreRefused() {
        let (e, poster) = executor(.drive, front: Self.vault)
        #expect(e.execute(.type(text: "hunter2"), mapping: nil).error == NeverTouchList.refusal)
        #expect(!e.execute(.press(keys: ["cmd", "c"]), mapping: nil).ok)
        #expect(poster.log.isEmpty)
        let (other, _) = executor(.drive, front: Self.notes)
        #expect(other.execute(.type(text: "hello"), mapping: nil).ok)
    }

    @Test func aHeldButtonCanAlwaysBeLetGo() {
        let (e, poster) = executor(.drive)
        #expect(e.execute(.holdMouse(button: .left), mapping: Self.m).ok)
        #expect(e.execute(.releaseMouse, mapping: Self.m).ok)  // no point: always runs
        #expect(e.held.button == nil && poster.log.last?.0.kind == .mouseUp)
    }

    @Test func dryRunPlansAndOpeningAListedAppIsRefused() {
        let (dry, _) = executor(.dryRun)
        #expect(dry.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: Self.m).ok)  // posts nothing anyway
        let (e, _) = executor(.background)
        #expect(e.execute(.open(target: "1Password"), mapping: nil).error == NeverTouchList.refusal)
    }

    /// `open` checks what it resolved, not only the name it was given: an
    /// app listed by bundle id that is not running, an app listed by its
    /// display name, and the app a link opens in (its handler: a mail link
    /// opens the mail app, a web link the default browser). None is opened.
    @Test(arguments: [InputMode.drive, .background, .dryRun])
    func openingAListedAppByAnotherNameOrThroughALinkIsRefused(mode: InputMode) {
        let (e, _) = executor(mode)
        var opened = 0
        e.performOpen = { _, _ in opened += 1; return nil }
        e.isOwnApp = { _ in false }
        let bank = "/Applications/My Bank.app", safari = "/Applications/Safari.app"
        e.bundleApps = { path in
            switch path {
            case bank: return [RunningAppInfo(name: "My Bank", bundleID: "com.example.bank")]
            case "/Applications/Microsoft Outlook.app": return [RunningAppInfo(name: "Microsoft Outlook", bundleID: "com.microsoft.Outlook")]
            default: return [RunningAppInfo(name: "Safari", bundleID: "com.apple.Safari")]
            }
        }
        // A name the list does not hold, resolved to a bundle whose id it does.
        e.resolveOpen = { _ in .app(path: bank) }
        #expect(e.execute(.open(target: "My Bank"), mapping: nil).error == NeverTouchList.refusal)
        // A link whose handler is a listed app: mail links open Outlook here.
        let outlook = "/Applications/Microsoft Outlook.app"
        e.defaultHandler = { url in URL(fileURLWithPath: url.scheme == "mailto" ? outlook : safari) }
        #expect(e.execute(.open(target: "mailto:bob@example.com"), mapping: nil).error == NeverTouchList.refusal)
        #expect(opened == 0)
        // Other apps and links still open.
        e.resolveOpen = { _ in .app(path: safari) }
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.execute(.open(target: "https://example.com"), mapping: nil).ok)
        #expect(opened == (mode == .dryRun ? 0 : 2))
    }

    /// The Settings list holds before session.created: a brain that sends
    /// commands first (or never sends it) still cannot reach a listed app.
    @MainActor @Test func theSettingsListHoldsBeforeSessionCreated() {
        var cfg = SessionConfig()
        cfg.mode = .background
        cfg.captureEnabled = false
        cfg.neverTouch = ["1Password"]
        let s = ClientSession(config: cfg)
        defer { s.close() }
        #expect(s.executor.neverTouch.matches(name: "1Password 8", bundleID: nil))
        #expect(s.neverTouch.matches(name: "1Password 8", bundleID: nil))
        s.executor.resolveOpen = { _ in .app(path: "/Applications/1Password 8.app") }
        s.executor.performOpen = { _, _ in Issue.record("opened"); return nil }
        #expect(s.executor.execute(.open(target: "1Password"), mapping: nil).error == NeverTouchList.refusal)
    }

    /// Dry Run answers as the real run would: a listed app is refused, never
    /// reported as openable. Its executor gets the Settings list at once and
    /// the brain's additions with session.created, like the real one.
    @MainActor @Test func dryRunRefusesTheSameAppsAsTheRealRun() {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        cfg.neverTouch = ["1Password"]
        let s = ClientSession(config: cfg)
        defer { s.close() }
        s.simulation.performOpen = { _, _ in Issue.record("opened"); return nil }
        s.simulation.resolveOpen = { name in .app(path: "/Applications/\(name).app") }
        s.simulation.bundleApps = { path in [RunningAppInfo(name: URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent, bundleID: nil)] }
        #expect(s.simulation.execute(.open(target: "1Password"), mapping: nil).error == NeverTouchList.refusal)
        s.opened()
        s.handle(Envelope(type: EventType.sessionCreated, ts: 0, data: ["session": "s_1", "brain": "x", "never_touch": ["Mail"]]))
        #expect(s.simulation.execute(.open(target: "Mail"), mapping: nil).error == NeverTouchList.refusal)
        #expect(s.simulation.execute(.open(target: "1Password"), mapping: nil).error == NeverTouchList.refusal)
        #expect(s.simulation.execute(.open(target: "Notes"), mapping: nil).ok)  // the control: unlisted
    }

    /// Nothing streams before session.created, which carries the list; the
    /// client says it can honour one.
    @MainActor @Test func theSessionStreamsOnlyOnceItHasTheList() {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        #expect(s.capabilities.contains("never_touch"))
        s.opened()
        #expect(s.stateTimer == nil)
        let data: JSONValue = ["session": "s_1", "brain": "skydive/0.1", "never_touch": ["1Password"]]
        s.handle(Envelope(type: EventType.sessionCreated, ts: 0, data: data))
        #expect(s.executor.neverTouch.matches(name: "1Password 8", bundleID: nil))
        #expect(s.configCapture().neverTouch == s.neverTouch)
        #expect(s.stateTimer != nil)
        s.handle(Envelope(type: EventType.sessionCreated, ts: 0, data: ["session": "s_2", "brain": "x"]))
        #expect(s.sessionID == "s_1" && !s.neverTouch.isEmpty)  // a second one changes nothing
        s.close()
    }

    /// The Settings list reaches only a brain the app starts. A brain started
    /// elsewhere sends its own list, or none: the client enforces both.
    @MainActor @Test func theSettingsListIsEnforcedWhateverTheBrainSends() {
        func session(brainSends list: [String]?) -> ClientSession {
            var cfg = SessionConfig()
            cfg.mode = .background
            cfg.captureEnabled = false
            cfg.neverTouch = ["1Password", "com.example.bank"]
            let s = ClientSession(config: cfg)
            s.opened()
            var data: [String: JSONValue] = ["session": "s_1", "brain": "elsewhere/1.0"]
            if let list { data["never_touch"] = .array(list.map { .string($0) }) }
            s.handle(Envelope(type: EventType.sessionCreated, ts: 0, data: .object(data)))
            return s
        }
        let none = session(brainSends: nil)
        defer { none.close() }
        #expect(none.executor.neverTouch.matches(name: "1Password 8", bundleID: nil))
        #expect(none.executor.neverTouch.matches(name: "Bank", bundleID: "com.example.bank"))
        #expect(none.configCapture().neverTouch == none.neverTouch)  // blacked out of frames too
        #expect(!none.executor.neverTouch.matches(name: "Notes", bundleID: "com.apple.Notes"))

        let both = session(brainSends: ["Mail", "1password"])
        defer { both.close() }
        #expect(both.neverTouch.entries == ["1Password", "com.example.bank", "Mail"])  // merged, no duplicate
        #expect(both.executor.neverTouch.matches(name: "Mail", bundleID: nil))
        #expect(both.executor.neverTouch.matches(name: "1Password", bundleID: nil))
    }

    @Test func wholeScreenFramesGoOutWithTheWindowsBlack() {
        let w = 200, h = 100
        let white = CIImage(color: .white).cropped(to: CGRect(x: 0, y: 0, width: w, height: h))
        let display = DisplayGeometry(id: 1, x: 100, y: 0, widthPt: 400, heightPt: 200, scale: 2)  // frame is half size
        let rects = CaptureSource.maskRects(windows: [(x: 140, y: 20, w: 80, h: 40)], mapping: Mapping(shotW: w, shotH: h, display: display))
        #expect(rects == [[20, 10, 40, 20]])
        let out = ScreenCapturer.blackedOut(white, rects: rects, height: h)
        let jpeg = ScreenCapturer.jpeg(out, quality: 0.9, context: CIContext())!
        let l = MaskTests.luma(jpeg)
        #expect(l.w == w && l.h == h)
        #expect(l.px[20 * w + 40] < 20)  // inside the window: black
        #expect(l.px[5 * w + 5] > 230 && l.px[60 * w + 120] > 230)  // elsewhere: untouched
    }
}
