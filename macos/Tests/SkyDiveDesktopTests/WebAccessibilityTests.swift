import ApplicationServices
import Foundation
import Testing
@testable import SkyDiveCore
@testable import SkyDiveDesktop

/// An accessibility node made of plain values, so the element walk runs
/// without an app or the Accessibility permission.
final class FakeAX: AXReadable {
    var role: String
    var subrole = ""
    var title = ""
    var label = ""
    var identifier = ""
    var placeholder = ""
    var help = ""
    var value: String?
    var frame: CGRect?
    var children: [FakeAX] = []
    weak var parent: FakeAX?
    var titleElement: FakeAX?

    init(_ role: String, _ frame: CGRect? = nil, title: String = "", label: String = "", placeholder: String = "",
         value: String? = nil, subrole: String = "", _ children: [FakeAX] = []) {
        self.role = role
        self.frame = frame
        self.title = title
        self.label = label
        self.placeholder = placeholder
        self.value = value
        self.subrole = subrole
        self.children = children
        for c in children { c.parent = self }
    }

    func same(_ other: FakeAX) -> Bool { self === other }
}

@Suite struct WebAccessibilityTests {
    // MARK: asking Chromium for its web content

    /// A waker whose attribute sets are recorded, not sent to any app.
    final class Recorder: @unchecked Sendable {
        var answers: [String: AXError] = [:]
        var chromium = true
        var t: TimeInterval = 100
        var identities: [pid_t: ProcessIdentity] = [:]
        lazy var web = WebAccessibility(
            setTrue: { [unowned self] _, attr in self.answers[attr] ?? .success },
            embedsChromium: { [unowned self] _ in self.chromium },
            identity: { [unowned self] pid in self.identities[pid] ?? ProcessIdentity(pid: pid, startSec: 1, startUsec: 0) },
            now: { [unowned self] in self.t })
        var attrs: [String] { web.sets.map(\.attribute) }
    }

    @Test func asksEachProcessOnceThenWaitsOnlyTheRestOfTheSettle() {
        let r = Recorder()
        let none = NeverTouchList()
        #expect(r.web.wake(pid: 501, name: "Google Chrome", bundleID: "com.google.Chrome", neverTouch: none) == WebAccessibility.settle)
        #expect(r.attrs == ["AXManualAccessibility"])
        r.t += 0.2
        let rest = r.web.wake(pid: 501, name: "Google Chrome", bundleID: "com.google.Chrome", neverTouch: none)
        #expect(abs(rest - (WebAccessibility.settle - 0.2)) < 1e-9)
        r.t += 5
        #expect(r.web.wake(pid: 501, name: "Google Chrome", bundleID: "com.google.Chrome", neverTouch: none) == 0)
        #expect(r.web.sets.count == 1)  // once per process, however often it is read
        // Another process is asked on its own; a reused pid (new start time) is a new process.
        r.web.wake(pid: 502, name: "Slack", bundleID: "com.tinyspeck.slackmacgap", neverTouch: none)
        r.identities[501] = ProcessIdentity(pid: 501, startSec: 99, startUsec: 0)
        r.web.wake(pid: 501, name: "Google Chrome", bundleID: "com.google.Chrome", neverTouch: none)
        #expect(r.web.sets.map(\.pid) == [501, 502, 501])
    }

    @Test func neverAsksANeverTouchAppOrSkyDiveItself() {
        let r = Recorder()
        let list = NeverTouchList(["Google Chrome", "com.tinyspeck.slackmacgap"])
        #expect(r.web.wake(pid: 501, name: "Google Chrome", bundleID: "com.google.Chrome", neverTouch: list) == 0)
        #expect(r.web.wake(pid: 502, name: "Slack", bundleID: "com.tinyspeck.slackmacgap", neverTouch: list) == 0)
        #expect(r.web.wake(pid: ProcessInfo.processInfo.processIdentifier, name: "SkyDive", bundleID: nil, neverTouch: NeverTouchList()) == 0)
        #expect(r.web.sets.isEmpty && !r.web.wasAsked(501) && !r.web.wasAsked(502))
    }

    @Test func enhancedUserInterfaceOnlyForChromiumThatRefusesTheManualAttribute() {
        // Chrome takes AXManualAccessibility: nothing else is set.
        let chrome = Recorder()
        chrome.web.wake(pid: 501, name: "Google Chrome", bundleID: nil, neverTouch: NeverTouchList())
        #expect(chrome.attrs == ["AXManualAccessibility"])
        // A Chromium app that refuses it gets the fallback.
        let old = Recorder()
        old.answers["AXManualAccessibility"] = .attributeUnsupported
        #expect(old.web.wake(pid: 501, name: "OldElectron", bundleID: nil, neverTouch: NeverTouchList()) == WebAccessibility.settle)
        #expect(old.attrs == ["AXManualAccessibility", "AXEnhancedUserInterface"])
        // A native app never does (its side effects are not worth it there), and is not waited for.
        let native = Recorder()
        native.chromium = false
        native.answers["AXManualAccessibility"] = .attributeUnsupported
        #expect(native.web.wake(pid: 501, name: "TextEdit", bundleID: nil, neverTouch: NeverTouchList()) == 0)
        native.t += 60
        native.web.wake(pid: 501, name: "TextEdit", bundleID: nil, neverTouch: NeverTouchList())
        #expect(native.attrs == ["AXManualAccessibility"])
    }

    @Test func aBusyAppIsAskedAgainABoundedNumberOfTimes() {
        let r = Recorder()
        r.answers["AXManualAccessibility"] = .cannotComplete
        r.answers["AXEnhancedUserInterface"] = .cannotComplete
        r.chromium = false
        for _ in 0..<10 {
            r.web.wake(pid: 501, name: "Busy", bundleID: nil, neverTouch: NeverTouchList())
            r.t += 0.5  // too soon to ask again
        }
        #expect(r.web.sets.count == 3)  // at 100, 102 and 104
        r.t += 60
        r.web.wake(pid: 501, name: "Busy", bundleID: nil, neverTouch: NeverTouchList())
        #expect(r.web.sets.count == WebAccessibility.maxTries)
    }

    @Test func withAccessibilityOffNothingIsRecordedSoItAsksOnceItIsOn() {
        let r = Recorder()
        r.answers["AXManualAccessibility"] = .apiDisabled
        #expect(r.web.wake(pid: 501, name: "Google Chrome", bundleID: nil, neverTouch: NeverTouchList()) == 0)
        #expect(!r.web.wasAsked(501))
        r.answers["AXManualAccessibility"] = .success
        #expect(r.web.wake(pid: 501, name: "Google Chrome", bundleID: nil, neverTouch: NeverTouchList()) == WebAccessibility.settle)
    }

    @Test func chromiumIsRecognisedByItsFrameworkResources() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent("skydive-webax-\(UUID().uuidString)")
        defer { try? fm.removeItem(at: root) }
        func app(_ name: String, framework: String, pak: Bool) throws -> URL {
            let url = root.appendingPathComponent("\(name).app")
            let res = url.appendingPathComponent("Contents/Frameworks/\(framework).framework/Resources")
            try fm.createDirectory(at: res, withIntermediateDirectories: true)
            if pak { try Data().write(to: res.appendingPathComponent("chrome_100_percent.pak")) }
            return url
        }
        #expect(WebAccessibility.embedsChromium(bundle: try app("Chromey", framework: "Electron Framework", pak: true)))
        #expect(!WebAccessibility.embedsChromium(bundle: try app("Native", framework: "Sparkle", pak: false)))
        #expect(!WebAccessibility.embedsChromium(bundle: root.appendingPathComponent("Missing.app")))
    }

    // MARK: the element walk over web content

    let mapping = Mapping(shotW: 1512, shotH: 982, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2))

    func r(_ x: Double, _ y: Double, _ w: Double, _ h: Double) -> CGRect { CGRect(x: x, y: y, width: w, height: h) }

    /// A Chrome window: toolbar on top, the page's viewport below it.
    func chromeWindow(page: [FakeAX], toolbar: [FakeAX] = []) -> FakeAX {
        FakeAX("AXWindow", r(0, 0, 1512, 982), title: "Amazon.com", [
            FakeAX("AXToolbar", r(0, 0, 1512, 120), toolbar),
            FakeAX("AXGroup", r(0, 120, 1512, 862), [FakeAX("AXWebArea", r(0, 120, 1512, 862), title: "Amazon.com", page)]),
        ])
    }

    func walk(_ windows: [FakeAX], focused: FakeAX? = nil, limit: Int = 450, maxNodes: Int = 4000) -> AXSearch.Walked<FakeAX> {
        AXSearch.walk(windows: windows, focused: focused, mapping: mapping, limit: limit, maxNodes: maxNodes)
    }

    @Test func webFieldsAndControlsAreListedWithUsefulNames() throws {
        let search = FakeAX("AXTextField", r(400, 140, 600, 40), placeholder: "Search Amazon", subrole: "AXSearchField")
        let label = FakeAX("AXStaticText", r(100, 200, 80, 20), value: "Deliver to")
        let zip = FakeAX("AXComboBox", r(200, 200, 120, 30))
        zip.titleElement = label
        let go = FakeAX("AXButton", r(1010, 140, 40, 40), label: "Go")
        let link = FakeAX("AXLink", r(100, 300, 200, 20), [FakeAX("AXStaticText", r(100, 300, 200, 20), value: "Today's  Deals")])
        let page = FakeAX("AXGroup", r(0, 120, 1512, 862), [search, go, label, zip, link])
        let w = walk([chromeWindow(page: [page])])
        let rows = w.items.map(\.1)
        let field = try #require(rows.first { $0.role == "AXTextField" })
        #expect(field.placeholder == "Search Amazon" && field.x == 400 && field.y == 140 && field.w == 600)
        #expect(rows.first { $0.role == "AXComboBox" }?.title == "Deliver to")  // its <label>
        #expect(rows.first { $0.role == "AXButton" }?.label == "Go")
        #expect(rows.first { $0.role == "AXLink" }?.title == "Today's Deals")  // the text inside it
    }

    @Test func contentScrolledOutOfThePageOrOffTheDisplayIsNotListedNorWalked() {
        // Rows above the viewport (behind the toolbar) and far below the fold.
        let hidden = FakeAX("AXLink", r(100, 60, 200, 20), title: "Scrolled away")
        let belowFold = FakeAX("AXGroup", r(0, 3000, 1512, 20000), (0..<500).map { i in
            FakeAX("AXLink", r(100, 3000 + Double(i) * 30, 200, 20), title: "Result \(i)")
        })
        let visible = FakeAX("AXButton", r(100, 500, 120, 30), title: "Add to Cart")
        let halfShown = FakeAX("AXButton", r(100, 100, 120, 40), title: "Half")  // 20 pt behind the toolbar
        let back = FakeAX("AXButton", r(10, 40, 30, 30), label: "Back")
        let w = walk([chromeWindow(page: [hidden, belowFold, halfShown, visible], toolbar: [back])], maxNodes: 40)
        let names = w.items.map { $0.1.title ?? $0.1.label ?? "" }
        #expect(names.contains("Add to Cart") && names.contains("Back"))
        #expect(!names.contains("Scrolled away") && !names.contains { $0.hasPrefix("Result") })
        // A partly visible element is listed by its visible part, so its centre is on the page.
        let half = w.items.first { $0.1.title == "Half" }?.1
        #expect(half?.y == 120 && half?.h == 20)
    }

    @Test func theFocusedFieldIsListedEvenPastTheWalksBounds() {
        let filler = (0..<50).map { i in FakeAX("AXButton", r(10, 130 + Double(i) * 16, 80, 14), title: "b\(i)") }
        let field = FakeAX("AXTextField", r(400, 900, 300, 30), placeholder: "Email")
        let form = FakeAX("AXGroup", r(0, 880, 1512, 100), label: "Sign in", [field])
        let w = walk([chromeWindow(page: filler + [form])], focused: field, limit: 10)
        #expect(w.items.count == 11)
        let f = w.focused.map { w.items[$0].1 }
        #expect(f?.placeholder == "Email" && f?.dialog == nil)
        // Walked normally, it is marked where it is.
        let all = walk([chromeWindow(page: filler + [form])], focused: field)
        #expect(all.focused.map { all.items[$0].0 === field } == true)
        #expect(all.items.filter { $0.0 === field }.count == 1)
    }

    @Test func aFocusedPasswordFieldOrAnythingInsideOneIsNeverListed() {
        let pw = FakeAX("AXTextField", r(400, 300, 300, 30), placeholder: "Password", subrole: "AXSecureTextField")
        let inner = FakeAX("AXStaticText", r(400, 300, 300, 30), value: "hunter2")
        let secureBox = FakeAX("AXTextField", r(400, 400, 300, 30), subrole: "AXSecureTextField", [inner])
        let page = [pw, secureBox]
        #expect(walk([chromeWindow(page: page)], focused: pw).items.isEmpty)
        #expect(walk([chromeWindow(page: page)], focused: inner).items.isEmpty)
    }
}
