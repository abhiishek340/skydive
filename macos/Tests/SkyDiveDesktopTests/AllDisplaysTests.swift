import CoreImage
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// T7.5: every display in one frame, as the displays are arranged. Pure
/// layout maths, composition of display JPEGs, and the capturer's merge of
/// per-display frames. No screen capture.
@Suite struct AllDisplaysTests {
    // A laptop (1512x982 pt) with a 1920x1080 monitor to its right, 100 pt higher.
    static let laptop = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2)
    static let monitor = DisplayGeometry(id: 2, x: 1512, y: -100, widthPt: 1920, heightPt: 1080, scale: 1)

    @Test func layoutPlacesDisplaysAsArrangedAndMapsBackToGlobalPoints() throws {
        let l = try #require(DisplayLayout.of([Self.laptop, Self.monitor], pxPerPt: 0.8466, maxEdge: 2560, id: 1))
        #expect(l.area.x == 0 && l.area.y == -100 && l.area.widthPt == 3432 && l.area.heightPt == 1082)
        #expect(l.width <= 2560 && l.width == Int((3432 * l.area.scale).rounded()))
        let laptop = try #require(l.rects.first { $0.id == 1 }?.rect)
        let monitor = try #require(l.rects.first { $0.id == 2 }?.rect)
        #expect(laptop[0] == 0 && laptop[1] > 0)  // lower than the monitor's top
        #expect(monitor[0] == laptop[2] && monitor[1] == 0)
        // A pixel in the monitor's rect is a global point on the monitor.
        let m = Mapping(shotW: l.width, shotH: l.height, display: l.area)
        let g = m.toGlobal(Double(monitor[0] + monitor[2] / 2), Double(monitor[1] + monitor[3] / 2))
        #expect(Self.monitor.contains(g.x, g.y))
        #expect(l.display(at: monitor[0] + 5, monitor[1] + 5) == 2)
        #expect(l.display(at: 5, 2) == nil)  // above the laptop: a black gap
    }

    @Test func aDisplaysChangedRectMovesIntoTheFrame() throws {
        let l = try #require(DisplayLayout.of([Self.laptop, Self.monitor], pxPerPt: 0.5, maxEdge: 4000, id: 1))
        let r = try #require(l.rects.first { $0.id == 2 }?.rect)
        // The monitor's own frame is 1280x720; its top-left quarter changed.
        let c = try #require(l.changed([0, 0, 640, 360], display: 2, frameWidth: 1280, frameHeight: 720))
        #expect(c[0] == r[0] && c[1] == r[1] && abs(c[2] - r[2] / 2) <= 1 && abs(c[3] - r[3] / 2) <= 1)
        #expect(l.changed([], display: 2, frameWidth: 1280, frameHeight: 720) == [])
        #expect(l.changed(nil, display: 2, frameWidth: 1280, frameHeight: 720) == nil)
        #expect(l.frameDisplays(pointer: 2).map(\.pointer) == [false, true])
    }

    @Test func thePointersDisplayIsOneOfTheFramesOrNone() {
        #expect(DisplayLayout.pointerDisplay(2, shown: [Self.laptop, Self.monitor]) == 2)
        #expect(DisplayLayout.pointerDisplay(2, shown: [Self.laptop]) == nil)  // the monitor went quiet
        #expect(DisplayLayout.pointerDisplay(nil, shown: [Self.laptop]) == nil)  // the pointer is in a gap
    }

    static func solid(_ w: Int, _ h: Int, _ v: UInt8) -> Data {
        let img = MaskTests.image(w, h) { _, _ in v }
        return ScreenCapturer.jpeg(img, quality: 0.9, context: CIContext())!
    }

    @Test func composeDrawsEachDisplayInItsRectAndLeavesGapsBlack() {
        let jpeg = ScreenCapturer.compose([(Self.solid(40, 20, 200), [0, 10, 40, 20]), (Self.solid(60, 30, 90), [40, 0, 60, 30])],
                                          width: 100, height: 30, quality: 0.9)!
        let l = MaskTests.luma(jpeg)
        #expect(l.w == 100 && l.h == 30)
        #expect(abs(Int(l.px[20 * 100 + 20]) - 200) < 12)  // laptop
        #expect(abs(Int(l.px[15 * 100 + 70]) - 90) < 12)  // monitor
        #expect(l.px[2 * 100 + 10] < 15)  // the gap above the laptop
    }

    func frame(_ d: DisplayGeometry, _ v: UInt8, ts: Double, changed: [Int]? = nil, captured: Double? = nil) -> CapturedFrame {
        let (w, h) = (Int(d.widthPt / 10), Int(d.heightPt / 10))
        return CapturedFrame(jpeg: Self.solid(w, h, v), seq: 1, ts: ts, width: w, height: h, display: d, changedRect: changed,
                             captured: captured)
    }

    @Test func theCapturerSendsOneFrameOnceEveryDisplayHasOne() throws {
        var o = CaptureOptions()
        o.allDisplays = true
        let clock = SessionClock()
        var sent: [CapturedFrame] = []
        let parent = ScreenCapturer(options: o, clock: clock) { sent.append($0) }
        var a = o, b = o
        a.allDisplays = false
        b.allDisplays = false
        a.displayID = 1
        b.displayID = 2
        parent.children = [ScreenCapturer(options: a, clock: clock) { _ in }, ScreenCapturer(options: b, clock: clock) { _ in }]
        let now = clock.now()
        parent.part(frame(Self.laptop, 200, ts: now, captured: now - 0.05))
        #expect(sent.isEmpty)  // the monitor has not sent one yet
        parent.part(frame(Self.monitor, 90, ts: now, changed: [0, 0, 10, 10], captured: now - 0.02))
        let f = try #require(sent.first)
        #expect(f.displays?.map(\.id) == [1, 2] && f.cropped)
        #expect(f.meta.region == [0, -100, 3432, 1082] && f.meta.displays?.count == 2)
        #expect(f.captured == now - 0.05)  // the older of the two
        let monitor = try #require(f.displays?.first { $0.id == 2 }?.rect)
        #expect(f.changedRect?[0] == monitor[0] && f.changedRect?[1] == monitor[1])
        // A display that went quiet drops out instead of freezing in every frame.
        parent.part(frame(Self.laptop, 200, ts: now + 10, changed: [0, 0, 5, 5]))
        #expect(sent.last?.displays?.map(\.id) == [1])
        #expect(sent.allSatisfy { f in f.displays?.contains { $0.id == f.meta.display } == true })
        parent.stop()
    }
}
