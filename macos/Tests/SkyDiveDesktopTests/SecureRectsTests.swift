import CoreGraphics
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// Password-field frames go to the brain with each frame's meta
/// (`secure_rects`, frame pixels, at most 32), so a click inside one then
/// typed text asks (engine/tests/policy/test_gate_secure_rects.py). Read
/// off the main thread after a frame that changed, at most once per gap;
/// unchanged frames reuse the last read. Offline: a fake lookup, no screen.
@MainActor @Suite struct SecureRectsTests {
    final class Box { var metas: [FrameMeta] = []; var lookups = 0; var lookupTimes: [Date] = [] }

    /// 640 x 400 points shown as 1280 x 800 pixels: 2 px per point.
    let display = DisplayGeometry(id: 1, x: 100, y: 50, widthPt: 640, heightPt: 400, scale: 2)

    func session(_ fields: @escaping () -> [CGRect]) -> (ClientSession, Box) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        cfg.inputTap = false
        // No real app is read: with none named, each frame's element table
        // walks the frontmost app on the same queue as the reads timed here,
        // and a hung frontmost app (seen: Chrome) held them past every wait.
        cfg.targetApp = "SkyDive Test App That Does Not Exist"
        let s = ClientSession(config: cfg)
        let dummy = URLSession(configuration: .ephemeral).webSocketTask(with: URL(string: "ws://127.0.0.1:1/v1/session")!)
        s.connection.task = dummy  // never resumed: nothing leaves the process
        s.connection.urlSession(URLSession.shared, webSocketTask: dummy, didOpenWithProtocol: nil)
        let box = Box()
        s.connection.sentTap = { env in
            if env.type == EventType.mediaFrameMeta, let m = try? env.payload(FrameMeta.self) { box.metas.append(m) }
        }
        s.secureFieldLookup = { _ in
            let at = Date()  // when the read ran, not when main got to it
            DispatchQueue.main.async { box.lookups += 1; box.lookupTimes.append(at) }
            return fields()
        }
        return (s, box)
    }

    func frame(_ seq: UInt32, changed: [Int]? = [0, 0, 1280, 800]) -> CapturedFrame {
        CapturedFrame(jpeg: Data([0xFF, 0xD8, 0xFF, 0xD9]), seq: seq, ts: Double(seq), width: 1280, height: 800,
                      display: display, changedRect: changed)
    }

    func settle(until done: () -> Bool) async throws {
        // Up to about 5 s (a loaded machine runs the 0.5 s-spaced reads late); returns as soon as done.
        for _ in 0..<1000 where !done() { try await Task.sleep(nanoseconds: 5_000_000) }
    }

    @Test func pixelRectsMapClipAndDropJunk() {
        let m = Mapping(shotW: 1280, shotH: 800, display: display)
        let rects = [
            CGRect(x: 200, y: 100, width: 110, height: 14),  // inside: (100, 50) pt in -> 2 px per point
            CGRect(x: 60, y: 30, width: 50, height: 30),  // off the top-left corner: clipped
            CGRect(x: 2000, y: 100, width: 10, height: 10),  // off the frame: dropped
            CGRect(x: 200, y: 100, width: 0, height: 10),  // no area: dropped
            CGRect(x: CGFloat.infinity, y: 0, width: 10, height: 10),
            CGRect(x: 1e300, y: 1e300, width: 1e300, height: 1e300),
        ]
        #expect(SecureFields.pixelRects(rects, mapping: m) == [[200, 100, 220, 28], [0, 0, 20, 20]])
        #expect(SecureFields.pixelRects([], mapping: m).isEmpty)
    }

    @Test func atMost32GoOut() {
        let m = Mapping(shotW: 1280, shotH: 800, display: display)
        let many = (0..<40).map { CGRect(x: 100 + Double($0) * 10, y: 60, width: 5, height: 5) }
        #expect(SecureFields.maxSent == 32)
        #expect(SecureFields.pixelRects(many, mapping: m).count == 32)
    }

    @Test func theMetaCarriesTheFieldsReadAfterAChangedFrame() async throws {
        let (s, box) = session { [CGRect(x: 200, y: 100, width: 110, height: 14)] }
        s.sendFrame(frame(1))
        #expect(box.metas.count == 1 && box.metas[0].secure_rects == nil)  // nothing read yet
        try await settle { box.metas.count >= 2 }
        // The read came back: the newest frame's meta again, with them.
        #expect(box.metas.count == 2 && box.metas[1].seq == 1 && box.metas[1].secure_rects == [[200, 100, 220, 28]])
        s.sendFrame(frame(2, changed: []))  // unchanged: no read, the last one is reused
        #expect(box.metas.last?.seq == 2 && box.metas.last?.secure_rects == [[200, 100, 220, 28]])
        try await Task.sleep(nanoseconds: 50_000_000)
        #expect(box.lookups == 1)
    }

    @Test func fieldsThatGoAwayAreClearedWithAnEmptyList() async throws {
        var fields = [CGRect(x: 200, y: 100, width: 110, height: 14)]
        let (s, box) = session { fields }
        s.sendFrame(frame(1))
        try await settle { box.metas.count >= 2 }
        fields = []
        s.secureReadAt = -.infinity  // past the gap
        s.sendFrame(frame(2))
        #expect(box.metas.last?.secure_rects == [[200, 100, 220, 28]])
        try await settle { box.metas.count >= 4 }
        #expect(box.metas.last?.seq == 2 && box.metas.last?.secure_rects == [])
        s.sendFrame(frame(3, changed: []))
        #expect(box.metas.last?.secure_rects == nil)
    }

    @Test func noFieldsSendNoKeyAndNoResend() async throws {
        let (s, box) = session { [] }
        s.sendFrame(frame(1))
        try await settle { box.lookups >= 1 }
        try await Task.sleep(nanoseconds: 30_000_000)
        #expect(box.metas.count == 1 && box.metas[0].secure_rects == nil)
        let json = try JSONEncoder().encode(box.metas[0])
        #expect(!(String(data: json, encoding: .utf8) ?? "").contains("secure_rects"))
    }

    @Test func readsAreSpacedOutWhileTheScreenKeepsChanging() async throws {
        let (s, box) = session { [] }
        for i: UInt32 in 1...6 { s.sendFrame(frame(i)) }
        try await settle { box.lookups >= 2 }
        // A busy runner may not have both reads within settle's wait: fail, never crash the suite.
        try #require(box.lookupTimes.count >= 2, "\(box.lookupTimes.count) read(s)")
        // Six changed frames at once: the second read waits out the 0.5 s gap
        // (timed from the reads themselves, so a slow runner cannot fake it).
        let gap = box.lookupTimes[1].timeIntervalSince(box.lookupTimes[0])
        #expect(gap >= 0.45, "reads \(Int(gap * 1000)) ms apart")
    }

    @Test func blankFramesNeitherReadNorCarryFields() async throws {
        let (s, box) = session { [CGRect(x: 200, y: 100, width: 110, height: 14)] }
        s.secureFields = [CGRect(x: 200, y: 100, width: 110, height: 14)]
        s.sendFrame(frame(1), blank: true)
        try await Task.sleep(nanoseconds: 50_000_000)
        #expect(box.lookups == 0 && box.metas.count == 1 && box.metas[0].secure_rects == nil)
    }

    /// The brain keeps a receipt picture only from a client that reports
    /// password fields for every frame (P-25): one that captures and can
    /// read them through Accessibility says so, others never do.
    @Test func theClientSaysItReportsPasswordFieldsOnlyWhenItCan() {
        var cfg = SessionConfig()
        cfg.captureEnabled = true
        let s = ClientSession(config: cfg)
        s.axTrusted = { true }
        s.readsSecureFields = { true }
        #expect(s.capabilities.contains("secure_rects"))
        s.readsSecureFields = { false }  // no field can be read
        #expect(!s.capabilities.contains("secure_rects"))
        s.readsSecureFields = { true }
        s.axTrusted = { false }  // no Accessibility: never claimed (AccessibilityTrustTests)
        #expect(!s.capabilities.contains("secure_rects"))
        cfg.captureEnabled = false
        let quiet = ClientSession(config: cfg)
        quiet.axTrusted = { true }
        quiet.readsSecureFields = { true }
        #expect(!quiet.capabilities.contains("secure_rects"))  // no frames, nothing to report
    }
}
