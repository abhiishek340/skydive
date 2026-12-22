import CoreGraphics
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// B-M6: a pointer line written against a frame this session does not hold is
/// refused, not aimed with the newest frame's mapping. Offline (dry-run).
@Suite(.serialized) struct UnknownFrameTests {
    static let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 1)

    @MainActor func waitUntil(_ timeout: Double = 2, _ cond: () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while !cond() && Date() < end { try? await Task.sleep(nanoseconds: 5_000_000) }
    }

    @MainActor func run(_ line: String, frameSeq: UInt32?) async throws -> ExecOutcome {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg, overlay: OverlayController())
        let m = Mapping(shotW: 1512, shotH: 982, display: Self.display)
        s.frames[1] = m
        s.latest = m
        s.history.record(seq: 1, ts: s.clock.now(), changedRect: nil)
        var done: [ExecOutcome] = []
        s.events.commandDone = { _, out in done.append(out) }
        s.queue = [WireCommand(cmdID: "c1", line: line, frameSeq: frameSeq, mode: "dry-run")]
        s.pump()
        await waitUntil { !done.isEmpty }
        #expect(s.executor.postedCount == 0)
        return try #require(done.first)
    }

    @MainActor @Test func aClickOnAFrameNeverSentIsRefused() async throws {
        let out = try await run("click 900 500", frameSeq: 7)
        #expect(!out.ok && out.error == "no_frame_mapping")
        #expect(out.planned.isEmpty)
    }

    @MainActor @Test func aClickOnTheFrameSentStillRuns() async throws {
        let out = try await run("click 900 500", frameSeq: 1)
        #expect(out.ok && out.via == "dry-run")
    }

    @MainActor @Test func aKeyLineNeedsNoFrame() async throws {
        let out = try await run("press return", frameSeq: 7)
        #expect(out.ok)
    }
}
