import ApplicationServices
import Foundation
import Testing
@testable import SkyDiveCore
@testable import SkyDiveDesktop

/// Element tables on the whole screen (no target app): the frontmost app's,
/// on one display or all of them, without what other windows hide, and
/// dropped when another app comes to the front.
@Suite struct WholeScreenTableTests {
    func r(_ x: Double, _ y: Double, _ w: Double, _ h: Double) -> CGRect { CGRect(x: x, y: y, width: w, height: h) }

    // MARK: coordinates

    @Test func allDisplaysFrameMapsEveryDisplaysElements() throws {
        // Main display 1512 x 982 at 0,0; a second one to its left at -1920,-100.
        let main = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2)
        let left = DisplayGeometry(id: 2, x: -1920, y: -100, widthPt: 1920, heightPt: 1080, scale: 1)
        let layout = try #require(DisplayLayout.of([main, left], pxPerPt: 1, maxEdge: 2560, id: 1))
        let m = Mapping(shotW: layout.width, shotH: layout.height, display: layout.area)
        let onLeft = FakeAX("AXButton", r(-1800, 0, 100, 40), title: "Left")
        let onMain = FakeAX("AXButton", r(700, 140, 100, 40), title: "Main")
        let win = FakeAX("AXWindow", r(-1920, -100, 3432, 1080), [onLeft, onMain])
        let rows = AXSearch.walk(windows: [win], focused: nil, mapping: m, limit: 450, maxNodes: 4000).items.map(\.1)
        for row in rows {
            // Each row's centre in frame pixels maps back to its element's centre in global points.
            let g = m.toGlobal(Double(row.x) + Double(row.w) / 2, Double(row.y) + Double(row.h) / 2)
            let want = row.title == "Left" ? (-1750.0, 20.0) : (750.0, 160.0)
            #expect(abs(g.x - want.0) < 3 && abs(g.y - want.1) < 3, "\(row.title ?? "") at \(g)")
        }
        #expect(Set(rows.compactMap(\.title)) == ["Left", "Main"])
    }

    @Test func oneDisplayFrameListsOnlyThatDisplaysElements() {
        let left = DisplayGeometry(id: 2, x: -1920, y: -100, widthPt: 1920, heightPt: 1080, scale: 1)
        let m = Mapping(shotW: 1280, shotH: 720, display: left)
        let win = FakeAX("AXWindow", r(-1920, -100, 3432, 1080), [
            FakeAX("AXButton", r(-1800, 0, 100, 40), title: "Left"), FakeAX("AXButton", r(700, 140, 100, 40), title: "Main"),
        ])
        let rows = AXSearch.walk(windows: [win], focused: nil, mapping: m, limit: 450, maxNodes: 4000).items.map(\.1)
        #expect(rows.compactMap(\.title) == ["Left"])
        #expect(rows.first?.x == 80 && rows.first?.y == 66)  // (-1800+1920) * 2/3, (0+100) * 2/3
    }

    // MARK: what other windows hide

    @Test func occludersAreOtherAppsWindowsInFrontOfTheElementsWindow() {
        let chrome: Int32 = 500, own: Int32 = 42
        let stack = [
            ScreenWindow(pid: 77, layer: 25, bounds: r(0, 0, 1512, 24)),  // menu bar layer: ignored
            ScreenWindow(pid: own, layer: 3, bounds: r(0, 0, 1512, 982)),  // SkyDive's overlay: ignored
            ScreenWindow(pid: 88, layer: 3, bounds: r(1200, 100, 300, 300)),  // a floating panel
            ScreenWindow(pid: 99, layer: 0, bounds: r(0, 0, 50, 50), alpha: 0),  // invisible: ignored
            ScreenWindow(pid: chrome, layer: 0, bounds: r(0, 30, 1200, 900)),  // Chrome's front window
            ScreenWindow(pid: 66, layer: 0, bounds: r(600, 400, 500, 400)),  // Terminal
            ScreenWindow(pid: chrome, layer: 0, bounds: r(400, 300, 900, 600)),  // Chrome's second window, behind Terminal
        ]
        #expect(ElementOcclusion.occluders(stack, pid: chrome, own: own, window: r(0, 30, 1200, 900)) == [r(1200, 100, 300, 300)])
        #expect(ElementOcclusion.occluders(stack, pid: chrome, own: own, window: r(400, 300, 900, 600))
            == [r(1200, 100, 300, 300), r(600, 400, 500, 400)])
        // Unknown window: as the app's topmost; no window of the app on screen: everything in front.
        #expect(ElementOcclusion.occluders(stack, pid: chrome, own: own, window: nil) == [r(1200, 100, 300, 300)])
        #expect(ElementOcclusion.occluders(stack, pid: 1234, own: own, window: nil).count == 4)
    }

    @Test func hiddenRowsAreNotListed() {
        let m = Mapping(shotW: 1512, shotH: 982, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2))
        let shown = FakeAX("AXButton", r(100, 100, 100, 40), title: "Shown")
        let underPanel = FakeAX("AXButton", r(1210, 200, 100, 40), title: "Under panel")
        let back = FakeAX("AXButton", r(700, 500, 100, 40), title: "Behind Terminal")
        let front = FakeAX("AXWindow", r(0, 30, 1300, 900), [shown, underPanel])
        let second = FakeAX("AXWindow", r(400, 300, 900, 600), [back])
        let walked = AXSearch.walk(windows: [front, second], focused: nil, mapping: m, limit: 450, maxNodes: 4000)
        #expect(walked.windowOf == [1, 0, 0])  // the last window is walked first
        let hidden = ElementReader.hiddenItems(walked, mapping: m) { frame in
            frame == r(400, 300, 900, 600) ? [r(1200, 100, 300, 300), r(600, 400, 500, 400)] : [r(1200, 100, 300, 300)]
        }
        let names = walked.items.enumerated().filter { !hidden.contains($0.offset) }.map { $0.element.1.title }
        #expect(names == ["Shown"])
        #expect(ElementReader.hiddenItems(walked, mapping: m, occluders: nil).isEmpty)  // a target app's table: no check
    }

    // MARK: an app switch

    @MainActor func waitUntil(_ timeout: Double = 2, _ cond: () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while !cond(), Date() < end { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    func entry(pid: Int32, n: Int) -> ElementEntry<AXNode> {
        var info = AXElementInfo(role: "AXButton", title: "Send", x: 10, y: 10, w: 40, h: 20)
        info.n = n
        let snap = ElementSnapshot(role: "AXButton", name: "Send", frame: [10, 10, 40, 20], enabled: true, pid: pid)
        return ElementEntry(info: info, actionable: true, snapshot: snap, ref: AXNode.application(pid: pid))
    }

    @MainActor @Test func anotherAppInFrontDropsTheOldAppsTables() {
        var cfg = SessionConfig()
        cfg.mode = .background
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        let m = Mapping(shotW: 1512, shotH: 982, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2))
        let chrome = ClientSession.TableApp(pid: 500, name: "Google Chrome", bundleID: "com.google.Chrome")
        s.publishTable(seq: 1, mapping: m, entries: [entry(pid: 500, n: 1)], truncated: false, app: chrome)
        let old = s.tables.add([entry(pid: 500, n: 1)])  // what the brain holds (offline here, so stored by hand)
        #expect(s.tables.lookup(table: old, n: 1) != nil)
        s.publishTable(seq: 2, mapping: m, entries: [entry(pid: 500, n: 1)], truncated: false, app: chrome)
        #expect(s.tables.lookup(table: old, n: 1) != nil)  // same app: kept
        let mail = ClientSession.TableApp(pid: 600, name: "Mail", bundleID: "com.apple.mail")
        s.publishTable(seq: 3, mapping: m, entries: [entry(pid: 600, n: 1)], truncated: false, app: mail)
        #expect(s.tables.lookup(table: old, n: 1) == nil)  // press #1 of Chrome's table: stale_target
        let again = s.tables.add([entry(pid: 600, n: 1)])
        s.publishTable(seq: 4, mapping: m, entries: [], truncated: false, app: nil)  // nothing readable in front
        #expect(s.tables.lookup(table: again, n: 1) == nil && s.lastTableApp == nil)
    }

    @MainActor @Test func aBlankFrameListsNoAppAndAnAppCaptureWithoutTargetReadsNothing() {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        let m = Mapping(shotW: 1512, shotH: 982, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2))
        let chrome = ClientSession.TableApp(pid: 500, name: "Google Chrome", bundleID: nil)
        s.publishTable(seq: 1, mapping: m, entries: [entry(pid: 500, n: 1)], truncated: false, app: chrome)
        let old = s.tables.add([entry(pid: 500, n: 1)])
        s.refreshElements(seq: 2, mapping: m, blank: true)
        #expect(s.tables.lookup(table: old, n: 1) == nil && s.lastTableApp == nil && !s.readingElements)
        cfg.captureMode = .app  // no target: captures nothing, so reads nothing
        let none = ClientSession(config: cfg)
        none.refreshElements(seq: 1, mapping: m)
        #expect(!none.readingElements && none.lastTable == nil)
    }

    @MainActor @Test func anElementLineFromTheOldAppsTableFailsCleanly() async {
        var cfg = SessionConfig()
        cfg.mode = .background
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        var results: [ExecOutcome] = []
        s.events.commandDone = { _, out in results.append(out) }
        s.queue = [WireCommand(cmdID: "c1", line: "press #1", frameSeq: 1, mode: "background", element: .init(table: "e1", n: 1))]
        s.pump()
        await waitUntil { !results.isEmpty }
        #expect(results.first?.error == "stale_target" && s.executor.postedCount == 0)
    }

    @Test func theExecutorActsOnlyOnTheAppStillInFront() {
        let node = AXNode.application(pid: 1)  // launchd: only its pid is read
        let snap = ElementSnapshot(role: "AXButton", name: "Send", frame: [0, 0, 10, 10], enabled: true, pid: 1)
        let ex = Executor(mode: .background)
        ex.frontmostPID = { 2 }  // another app came to the front
        var out = ex.executeElement(.pressElement(n: 1), node: node, expected: snap, mapping: nil)
        #expect(out.error == "stale_target" && out.observed["detail"] == "another app is in front")
        ex.frontmostPID = { nil }
        out = ex.executeElement(.pressElement(n: 1), node: node, expected: snap, mapping: nil)
        #expect(out.error == "stale_target")
        ex.frontmostPID = { ProcessInfo.processInfo.processIdentifier }  // SkyDive in front
        out = ex.executeElement(.pressElement(n: 1), node: node, expected: snap, mapping: nil)
        #expect(out.error == "stale_target")
        // The app in front is on the never-touch list: refused before any AX read.
        ex.frontmostPID = { 1 }
        ex.appOf = { _ in RunningAppInfo(name: "Bank", bundleID: "com.example.bank") }
        ex.neverTouch = NeverTouchList(["Bank"])
        out = ex.executeElement(.pressElement(n: 1), node: node, expected: snap, mapping: nil)
        #expect(out.error == NeverTouchList.refusal && ex.postedCount == 0)
    }

    @MainActor @Test func theClientSaysItSendsWholeScreenTables() {
        var cfg = SessionConfig()
        cfg.captureEnabled = true
        let s = ClientSession(config: cfg)
        s.axTrusted = { true }
        #expect(s.capabilities.contains("ax.elements.screen"))
        s.axTrusted = { false }  // no Accessibility: no table to send
        #expect(!s.capabilities.contains("ax.elements.screen"))
        cfg.captureEnabled = false
        let quiet = ClientSession(config: cfg)
        quiet.axTrusted = { true }
        #expect(!quiet.capabilities.contains("ax.elements.screen"))
    }

    @Test func theTableNamesItsAppOnTheWire() throws {
        let t = AXElements(table: "e1", frameSeq: 3, frame: [1512, 982], elements: [], app: "Google Chrome",
                           bundleID: "com.google.Chrome", pid: 500)
        let json = try #require(String(data: try JSONEncoder().encode(t), encoding: .utf8))
        #expect(json.contains(#""app":"Google Chrome""#) && json.contains(#""pid":500"#) && json.contains(#""bundle_id":"com.google.Chrome""#))
        let plain = try #require(String(data: try JSONEncoder().encode(AXElements(table: "e1", frameSeq: 3, frame: [1, 1], elements: [])), encoding: .utf8))
        #expect(!plain.contains("app") && !plain.contains("pid"))
    }
}
