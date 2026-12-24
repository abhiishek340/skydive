import CoreGraphics
import Foundation
import Testing
@testable import SkyDiveCore
@testable import SkyDiveDesktop

/// Without Accessibility no element, focus or password field can be read. A
/// rebuilt, self-signed SkyDive.app can lose it without anyone noticing: the
/// client then must not claim `ax.elements` (or send empty tables), so the
/// brain knows, and it must say when the permission comes or goes so the app
/// can reconnect. Offline: the trust check is replaced, nothing leaves the
/// process.
@MainActor @Suite struct AccessibilityTrustTests {
    final class Box { var sent: [Envelope] = [] }

    static let axCapabilities = ["ax.query", "ax.elements", "ax.elements.screen", "secure_rects"]
    let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2)

    func session(trusted: Bool, capture: Bool = true, target: String? = nil) -> (ClientSession, Box) {
        var cfg = SessionConfig()
        cfg.mode = .background
        cfg.captureEnabled = capture
        cfg.inputTap = false
        cfg.targetApp = target
        if target != nil { cfg.captureMode = .app }
        let s = ClientSession(config: cfg)
        s.axTrusted = { trusted }
        s.readsSecureFields = { true }
        let dummy = URLSession(configuration: .ephemeral).webSocketTask(with: URL(string: "ws://127.0.0.1:1/v1/session")!)
        s.connection.task = dummy  // never resumed
        s.connection.urlSession(URLSession.shared, webSocketTask: dummy, didOpenWithProtocol: nil)
        let box = Box()
        s.connection.sentTap = { box.sent.append($0) }
        return (s, box)
    }

    @Test func withAccessibilityTheClientClaimsEveryElementCapability() {
        let (s, _) = session(trusted: true)
        for c in Self.axCapabilities { #expect(s.capabilities.contains(c), "\(c)") }
    }

    @Test func withoutAccessibilityItClaimsNoneOfThemAndKeepsTheRest() {
        let (s, _) = session(trusted: false)
        let caps = s.capabilities
        for c in Self.axCapabilities { #expect(!caps.contains(c), "\(c)") }
        // The rest does not need Accessibility.
        for c in ["live", "voice.out", "never_touch", "receipts", "frame.request", "watchers"] {
            #expect(caps.contains(c), "\(c)")
        }
    }

    @Test func sessionCreateSaysWhatTheTrustAllows() throws {
        for trusted in [true, false] {
            let (s, box) = session(trusted: trusted)
            s.opened()
            let create = try #require(box.sent.first { $0.type == EventType.sessionCreate })
            let caps = try create.payload(SessionCreate.self).capabilities ?? []
            #expect(caps.contains("ax.elements") == trusted && caps.contains("secure_rects") == trusted)
            #expect(s.declaredAccessibility == trusted)
            s.close()
        }
    }

    @Test(arguments: [nil, "Google Chrome"] as [String?])
    func untrustedSendsNoElementTablesAtAll(target: String?) async throws {
        let (s, box) = session(trusted: false, target: target)
        let m = Mapping(shotW: 1512, shotH: 982, display: display)
        let chrome = ClientSession.TableApp(pid: 500, name: "Google Chrome", bundleID: "com.google.Chrome")
        s.lastTableApp = chrome
        _ = s.tables.add([])
        s.refreshElements(seq: 1, mapping: m)
        s.refreshElements(seq: 2, mapping: m, blank: true)
        s.refreshElements(seq: 3, mapping: m, unchanged: true)
        try await Task.sleep(nanoseconds: 50_000_000)
        #expect(!s.readingElements)  // no read of any app's tree
        #expect(!box.sent.contains { $0.type == EventType.axElements })  // not even an empty table
        #expect(s.lastTable == nil && s.lastTableApp == nil)  // no old #N resolves either
        s.close()
    }

    @Test func aSessionThatSaidItSendsNoTablesSendsNoneOnceTrusted() async throws {
        let (s, box) = session(trusted: false)
        s.opened()  // declared without ax.elements
        s.axTrusted = { true }  // granted mid-session: the app reconnects; until then, nothing
        s.refreshElements(seq: 1, mapping: Mapping(shotW: 1512, shotH: 982, display: display), blank: true)
        try await Task.sleep(nanoseconds: 50_000_000)
        #expect(!box.sent.contains { $0.type == EventType.axElements })
        s.close()
    }

    @Test func untrustedClientStateCarriesNoFocusEvenAnOldOne() throws {
        let (s, box) = session(trusted: false)
        s.lastFocus = ("AXTextField", "Search", "")  // read while it still had Accessibility
        s.publishState()
        let state = try #require(box.sent.last { $0.type == EventType.clientState })
        #expect(try state.payload(ClientState.self).ax_focus == nil)
        #expect(!s.readingFocus)
        s.close()
    }

    @Test func aTrustChangeIsReportedOnceEachWay() {
        let (s, _) = session(trusted: true)
        var heard: [Bool] = []
        s.events.accessibilityChanged = { heard.append($0) }
        s.checkAccessibility()  // before session.create: nothing was declared
        #expect(heard.isEmpty)
        s.opened()
        s.checkAccessibility()
        #expect(heard.isEmpty)  // unchanged
        s.axTrusted = { false }  // a rebuild dropped it
        s.checkAccessibility()
        s.checkAccessibility()
        #expect(heard == [false])
        s.axTrusted = { true }  // turned back on before the reconnect
        s.checkAccessibility()
        #expect(heard == [false, true])
        s.close()
        s.axTrusted = { false }
        s.checkAccessibility()  // a closed session reports nothing
        #expect(heard == [false, true])
    }
}
