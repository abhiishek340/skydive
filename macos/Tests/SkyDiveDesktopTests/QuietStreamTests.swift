import CoreImage
import CoreVideo
import Foundation
import ScreenCaptureKit
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// A still screen is not a stopped capture. ScreenCaptureKit sends no frame
/// for a window that does not change, so the heartbeat used to wait for a
/// frame that never came and the brain ended the next request "The screen
/// stopped updating for 14 s". The capturer here stands in for a running
/// stream without one: the stream's own entry points (start of the quiet
/// timer, frame statuses, `streamDied`, `stop`) are driven directly.
@Suite struct QuietStreamTests {
    /// Frames the capturer sent, from any thread.
    final class Sent: @unchecked Sendable {
        private let lock = NSLock()
        private var frames: [CapturedFrame] = []
        func add(_ f: CapturedFrame) { lock.withLock { frames.append(f) } }
        var all: [CapturedFrame] { lock.withLock { frames } }
        var count: Int { all.count }
    }

    static let area = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 320, heightPt: 200, scale: 1)
    static let jpeg = AllDisplaysTests.solid(32, 20, 180)

    /// A capturer whose stream "runs": its quiet timer is on and one frame
    /// went out (seq 1, captured `captured`).
    func running(heartbeat: Double = 0.05, captured: Double? = nil) -> (ScreenCapturer, Sent) {
        var o = CaptureOptions()
        o.heartbeat = heartbeat
        let sent = Sent()
        let c = ScreenCapturer(options: o, clock: SessionClock()) { sent.add($0) }
        c.display = Self.area
        c.fullDisplay = Self.area
        c.queue.sync {
            c.send(Self.jpeg, width: 32, height: 20, changed: [0, 0, 32, 20], area: Self.area, windows: nil,
                   captured: captured ?? c.clock.now())
        }
        c.startQuietHeartbeat()
        return (c, sent)
    }

    @Test func aQuietStreamStillHeartbeatsWithTheOldPictureAndItsOwnCaptureTime() async throws {
        let (c, sent) = running()
        defer { c.stop() }
        try await Task.sleep(nanoseconds: 400_000_000)
        let all = sent.all
        #expect(all.count >= 3, "the timer repeats the frame while the stream is quiet")
        let first = try #require(all.first)
        for (prev, f) in zip(all, all.dropFirst()) {
            #expect(f.jpeg == first.jpeg && f.changedRect == [])  // the same picture, unchanged
            #expect(f.captured == first.captured, "never a later capture time than the picture's own")
            #expect(f.seq > prev.seq && f.ts > prev.ts)  // but a new frame, so the brain sees the feed is alive
            #expect(f.ts - prev.ts >= 0.04 && f.ts - prev.ts < 0.5)  // about every heartbeat, not faster
        }
    }

    @Test func aStreamThatStoppedOnItsOwnSendsNoHeartbeat() async throws {
        let (c, sent) = running()
        var died: [String] = []
        c.onStreamDied = { died.append($0) }
        // Wait for the heartbeat to be running: a busy CI runner sent only one
        // frame in a fixed 150 ms (seen on CI), which tested the runner, not this.
        for _ in 0..<40 where sent.count < 2 { try await Task.sleep(nanoseconds: 50_000_000) }
        #expect(sent.count >= 2)
        c.streamDied("capture stopped: The user declined TCCs for application, window, display capture")
        let before = sent.count
        try await Task.sleep(nanoseconds: 300_000_000)
        #expect(sent.count == before, "a revoked or failed capture goes quiet, so the brain reports it")
        #expect(died.count == 1)
    }

    @Test func aStoppedCaptureSendsNoHeartbeat() async throws {
        let (c, sent) = running()
        c.stop()
        let before = sent.count
        try await Task.sleep(nanoseconds: 300_000_000)
        #expect(sent.count == before)
    }

    @Test func noHeartbeatWhileScreenCaptureKitReportsNoPicture() async throws {
        let (c, sent) = running()
        defer { c.stop() }
        for status in [SCFrameStatus.suspended, .blank, .stopped] {
            c.queue.sync { c.noteStatus(status) }
            let before = sent.count
            try await Task.sleep(nanoseconds: 200_000_000)
            #expect(sent.count == before, "\(status.rawValue): no picture, nothing repeated")
        }
        c.queue.sync { c.noteStatus(.idle) }  // a picture again, unchanged
        let before = sent.count
        try await Task.sleep(nanoseconds: 200_000_000)
        #expect(sent.count > before)
    }

    @Test func aChangeThatNeverWentOutIsNotCoveredByARepeat() async throws {
        let (c, sent) = running()
        defer { c.stop() }
        let grid = [UInt8](repeating: 90, count: FrameGate.cols * FrameGate.rows)
        c.queue.sync {
            c.gate.complete(grid, width: 32, height: 20, heartbeatDue: false) { _ in false }  // encoding failed
        }
        let before = sent.count
        try await Task.sleep(nanoseconds: 250_000_000)
        #expect(sent.count == before, "the screen changed since the last frame: repeating it would hide that")
    }

    @Test func aRepeatOfAFrameWithNoCaptureTimeSaysNoLaterThanWhenItWasSent() async throws {
        var o = CaptureOptions()
        o.heartbeat = 0.05
        let sent = Sent()
        let c = ScreenCapturer(options: o, clock: SessionClock()) { sent.add($0) }
        defer { c.stop() }
        c.queue.sync { c.send(Self.jpeg, width: 32, height: 20, changed: nil, area: Self.area, windows: nil, captured: nil) }
        c.startQuietHeartbeat()
        try await Task.sleep(nanoseconds: 250_000_000)
        let all = sent.all
        let first = try #require(all.first)
        #expect(all.count >= 2)
        #expect(all.dropFirst().allSatisfy { $0.captured == first.ts })
    }

    /// A BGRA pixel buffer the size the capturer expects for `area`, one gray level.
    static func buffer(_ area: DisplayGeometry, _ v: UInt8) throws -> CVPixelBuffer {
        let (w, h) = Mapping.frameSize(widthPt: area.widthPt, heightPt: area.heightPt, scale: area.scale)
        var pb: CVPixelBuffer?
        CVPixelBufferCreate(nil, w, h, kCVPixelFormatType_32BGRA, nil, &pb)
        let b = try #require(pb)
        CVPixelBufferLockBaseAddress(b, [])
        memset(CVPixelBufferGetBaseAddress(b), Int32(v), CVPixelBufferGetBytesPerRow(b) * h)
        CVPixelBufferUnlockBaseAddress(b, [])
        return b
    }

    @Test func aNewPictureOnRequestGoesOutUnchangedAndWithItsOwnCaptureTime() throws {
        var o = CaptureOptions()
        o.heartbeat = 60  // never due: only the request sends it
        let sent = Sent()
        let c = ScreenCapturer(options: o, clock: SessionClock()) { sent.add($0) }
        defer { c.stop() }
        c.display = Self.area
        c.fullDisplay = Self.area
        let pb = try Self.buffer(Self.area, 120)
        c.queue.sync { c.freshPicture(pb, area: Self.area, asked: 1.5) }
        c.queue.sync { c.freshPicture(pb, area: Self.area, asked: 2.5) }  // the same pixels again
        let all = sent.all
        #expect(all.count == 2)
        #expect(all.map(\.changedRect) == [[0, 0, 320, 200], []])
        #expect(all.map(\.captured) == [1.5, 2.5])  // when each was asked for
        #expect(all.allSatisfy { $0.fresh })
        // A picture of another capture region (it moved meanwhile) is not sent.
        let moved = DisplayGeometry(id: 1, x: 10, y: 0, widthPt: 320, heightPt: 200, scale: 1)
        c.queue.sync { c.freshPicture(pb, area: moved, asked: 3.5) }
        #expect(sent.count == 2)
        c.stop()
        c.queue.sync { c.freshPicture(pb, area: Self.area, asked: 4.5) }
        #expect(sent.count == 2, "nothing after a stop")
    }

    @Test func aStoppedCapturerTakesNoNewPicture() async throws {
        let sent = Sent()
        let c = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { sent.add($0) }
        c.stop()
        c.captureFresh()  // no stream, no filter: nothing, and no crash
        try await Task.sleep(nanoseconds: 100_000_000)
        #expect(sent.count == 0)
    }

    @Test func allDisplaysComposeANewUnchangedPictureAtOnce() throws {
        var o = CaptureOptions()
        o.allDisplays = true
        o.heartbeat = 60
        let clock = SessionClock()
        var out: [CapturedFrame] = []
        let parent = ScreenCapturer(options: o, clock: clock) { out.append($0) }
        defer { parent.stop() }
        var a = o, b = o
        a.allDisplays = false
        b.allDisplays = false
        a.displayID = 1
        b.displayID = 2
        parent.children = [ScreenCapturer(options: a, clock: clock) { _ in }, ScreenCapturer(options: b, clock: clock) { _ in }]
        let t = AllDisplaysTests()
        let now = clock.now()
        parent.part(t.frame(AllDisplaysTests.laptop, 200, ts: now, changed: [0, 0, 5, 5], captured: now))
        parent.part(t.frame(AllDisplaysTests.monitor, 90, ts: now, changed: [0, 0, 5, 5], captured: now))
        #expect(out.count == 1)
        // An unchanged heartbeat part waits for the heartbeat...
        parent.part(t.frame(AllDisplaysTests.laptop, 200, ts: now + 0.1, changed: [], captured: now))
        #expect(out.count == 1)
        // ...a new picture taken on request does not.
        var fresh = t.frame(AllDisplaysTests.laptop, 200, ts: now + 0.2, changed: [], captured: now + 0.15)
        fresh.fresh = true
        parent.part(fresh)
        #expect(out.count == 2 && out.last?.changedRect == [])
    }

    @MainActor @Test func theClientAsksForNewPicturesOnlyWhenItCaptures() {
        var cfg = SessionConfig()
        cfg.captureEnabled = true
        #expect(ClientSession(config: cfg).capabilities.contains("frame.request"))
        cfg.captureEnabled = false
        #expect(!ClientSession(config: cfg).capabilities.contains("frame.request"))
    }
}
