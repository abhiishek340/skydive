import AppKit
import AVFoundation
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// Fixes from the client review. Offline: dry-run executors, fake sinks and
/// fetches, no capture stream, no microphone, no posted OS events.
@Suite struct ReviewFixesTests {
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    final class Box: @unchecked Sendable {
        private let lock = NSLock()
        private var _envelopes = [Envelope]()
        var envelopes: [Envelope] {
            get { lock.withLock { _envelopes } }
            set { lock.withLock { _envelopes = newValue } }
        }
        var results: [CommandResult] {
            envelopes.filter { $0.type == EventType.commandResults }
                .compactMap { try? $0.payload(CommandResults.self) }.flatMap(\.results)
        }
    }

    final class Flag: @unchecked Sendable {
        private let lock = NSLock()
        private var _set = false
        var isSet: Bool { lock.withLock { _set } }
        func set() { lock.withLock { _set = true } }
    }

    func waitUntil(isolation: isolated (any Actor)? = #isolation, timeout: Double = 3, _ cond: () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while !cond() && Date() < end { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    // MARK: 1. Never-touch apps are never read through Accessibility

    @Test func axNeverReadsANeverTouchApp() throws {
        let finder = try #require(AXSearch.app(target: "Finder"), "Finder runs on every Mac")
        #expect(AXSearch.app(target: "Finder", neverTouch: NeverTouchList(["Finder"])) == nil)
        #expect(AXSearch.app(target: "Finder", neverTouch: NeverTouchList(["com.apple.finder"])) == nil)
        #expect(AXSearch.app(target: "Finder", neverTouch: NeverTouchList(["Notes"]))?.processIdentifier == finder.processIdentifier)
        // Without a target, the frontmost app is read only if it is not listed.
        if let front = AXSearch.app(target: nil) {
            let listed = NeverTouchList([front.bundleIdentifier ?? front.localizedName ?? ""])
            #expect(AXSearch.app(target: nil, neverTouch: listed) == nil)
        }
        // Nothing of it reaches the brain: no name, no elements, no windows.
        let none = AXSearch.app(target: "Finder", neverTouch: NeverTouchList(["Finder"]))
        let (name, els) = AXSearch.elements(of: none, mapping: Self.m)
        #expect(name == nil && els.isEmpty && AXSearch.windowRects(of: none, mapping: Self.m).isEmpty)
        #expect(AXSearch.focus(of: none) == nil)
    }

    @MainActor @Test func axQueryAboutANeverTouchTargetAnswersEmpty() async throws {
        _ = try #require(AXSearch.app(target: "Finder"))
        func answer(neverTouch: [String]) async -> AXResult? {
            var config = SessionConfig()
            config.mode = .dryRun
            config.captureEnabled = false
            config.targetApp = "Finder"
            let s = ClientSession(config: config)
            let box = Box()
            s.connection.sentTap = { box.envelopes.append($0) }
            s.applyNeverTouch(neverTouch)
            s.latest = Self.m
            s.answerAX(AXQuery(query_id: "q1", app: nil))
            await waitUntil { box.envelopes.contains { $0.type == EventType.axResult } }
            return box.envelopes.first { $0.type == EventType.axResult }.flatMap { try? $0.payload(AXResult.self) }
        }
        let open = try #require(await answer(neverTouch: []))
        #expect(open.app == "Finder")  // the control: an unlisted target is read
        let barred = try #require(await answer(neverTouch: ["Finder"]))
        #expect(barred.app == nil && barred.elements.isEmpty && barred.windows?.isEmpty != false)
    }

    @Test func backgroundInspectOverANeverTouchAppIsRefused() {
        let e = Executor(mode: .background, poster: RecordingPoster())
        e.neverTouch = NeverTouchList(["1Password"])
        e.appAt = { p in p.x < 500 ? RunningAppInfo(name: "1Password 8", bundleID: "com.1password.1password") : nil }
        let out = e.execute(.inspect(x: 100, y: 100, w: 10, h: 10), mapping: Self.m)
        #expect(!out.ok && out.error == NeverTouchList.refusal)
        #expect(out.observed.isEmpty && out.via == "none")
    }

    // MARK: 3. A capture stream that dies is noticed

    @Test func aDeadStreamStopsTheCapturerAndReportsOnce() {
        let c = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { _ in }
        var died: [String] = [], errors: [String] = []
        c.onStreamDied = { died.append($0) }
        c.onError = { errors.append($0) }
        c.streamDied("capture stopped: display gone")
        c.streamDied("capture stopped: again")
        #expect(c.stopped)
        #expect(died == ["capture stopped: display gone"] && errors == died)
        // A stop the session asked for is no death.
        let asked = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { _ in }
        var late = 0
        asked.onStreamDied = { _ in late += 1 }
        asked.stop()
        asked.streamDied("capture stopped")
        #expect(late == 0)
    }

    @MainActor @Test func afterTheStreamDiesPointerLinesGetNoFrameMapping() async throws {
        var config = SessionConfig()
        config.mode = .dryRun
        config.captureEnabled = false
        let s = ClientSession(config: config)
        let box = Box()
        s.connection.sentTap = { box.envelopes.append($0) }
        var errors: [ErrorEvent] = []
        s.events.error = { errors.append($0) }
        let source = ScreenCapturer(options: s.configCapture(), clock: s.clock) { _ in }
        s.capturer = source
        s.capturing = true
        s.latest = Self.m
        s.frames[7] = Self.m

        s.queue = [WireCommand(cmdID: "before", line: "click 10 10", mode: "dry-run")]
        s.pump()
        await waitUntil { box.results.count == 1 }
        #expect(box.results.first?.ok == true)  // the control: aimed with the live frame

        // An old capturer's report changes nothing.
        s.captureStreamDied(ScreenCapturer(options: s.configCapture(), clock: s.clock) { _ in })
        #expect(s.capturing && s.latest != nil)

        s.captureStreamDied(source)
        #expect(!s.capturing && s.latest == nil && s.frames.isEmpty)
        #expect(errors == [ErrorEvent(code: "capture_stopped", message: "Screen capture stopped. Trying again.")])

        s.queue = [WireCommand(cmdID: "after", line: "click 10 10", mode: "dry-run"),
                   WireCommand(cmdID: "after-seq", line: "click 10 10", frameSeq: 7, mode: "dry-run")]
        s.pump()
        await waitUntil { box.results.count == 3 }
        #expect(box.results.dropFirst().map(\.error) == ["no_frame_mapping", "no_frame_mapping"])
        s.close()
    }

    // MARK: 4. A terminated app releases held input on the input queue

    @MainActor @Test func exitReleaseRunsOnTheInputQueueAfterTheRunningCommand() {
        var config = SessionConfig()
        config.mode = .dryRun
        config.captureEnabled = false
        let s = ClientSession(config: config)
        let ranFirst = Flag()
        s.work.sync { #expect(s.executor.execute(.hold(key: "shift"), mapping: nil).ok) }
        s.work.async {
            usleep(50_000)  // a command still running when the signal comes
            ranFirst.set()
        }
        s.releaseForExit()
        #expect(ranFirst.isSet)  // the release waited for it
        #expect(s.work.sync { s.executor.held.isEmpty })
        // `exit` called on the input queue itself must not wait on itself.
        s.work.sync { _ = s.executor.execute(.hold(key: "shift"), mapping: nil) }
        s.work.sync { s.releaseForExit() }
        #expect(s.work.sync { s.executor.held.isEmpty })
    }

    // MARK: 5. Connection state changes only on the main thread

    @MainActor @Test func socketReportsChangeStateOnMainAndOnlyForTheCurrentSocket() async {
        let url = URL(string: "ws://127.0.0.1:9/v1/session")!
        let c = BrainConnection(url: url)
        let current = URLSession.shared.webSocketTask(with: url)  // never resumed: nothing is sent
        let replaced = URLSession.shared.webSocketTask(with: url)
        c.task = current
        var closes: [(String, Bool)] = []
        c.onClose = { closes.append(($0, Thread.isMainThread)) }
        // A late report from a socket a reconnect replaced closes nothing.
        DispatchQueue.global().async { c.closed("old", task: replaced) }
        DispatchQueue.global().async { c.closed("lost", task: current) }
        await waitUntil { !closes.isEmpty }
        try? await Task.sleep(nanoseconds: 50_000_000)
        #expect(closes.map(\.0) == ["lost"] && closes.allSatisfy(\.1))
        #expect(c.task == nil && !c.isOpen)
    }

    // MARK: 6. No microphone: an error, not an uncatchable exception

    @Test func anEmptyInputFormatIsRefused() {
        #expect(!MicStreamer.usableInput(sampleRate: 0, channels: 0))
        #expect(!MicStreamer.usableInput(sampleRate: 0, channels: 1))
        #expect(!MicStreamer.usableInput(sampleRate: 48_000, channels: 0))
        #expect(!MicStreamer.usableInput(sampleRate: .nan, channels: 1))
        #expect(MicStreamer.usableInput(sampleRate: 48_000, channels: 1))
        #expect(MicStreamer.MicError.noInput.localizedDescription.contains("microphone"))
    }

    // MARK: 7. No cloud speech after Esc

    /// The stream's chunk is on its way to the player when Esc comes: the
    /// line's fetch is done and its worker gone, the play not run yet (the
    /// main thread is busy). It must never play.
    @MainActor @Test func aChunkOnItsWayWhenEscComesNeverPlays() async {
        let sink = FakeSink()
        let tts = OpenAISpeech(key: "k", sink: sink, fetch: { _ in
            AsyncThrowingStream { c in
                c.yield(Data(repeating: 1, count: OpenAISpeech.chunkBytes))
                c.finish()
            }
        })
        tts.speak("hello")
        // Hold the main thread until the stream is fully handled.
        let end = Date().addingTimeInterval(3)
        while tts.speaking && Date() < end { usleep(1_000) }
        #expect(!tts.speaking)
        tts.stop()  // Esc, on the main thread
        try? await Task.sleep(nanoseconds: 100_000_000)  // the main queue runs what was queued
        #expect(sink.chunks.isEmpty)
        #expect(sink.flushes == 1)
    }

    @MainActor @Test func cloudSpeechStillPlaysWithoutAStop() async {
        let sink = FakeSink()
        let tts = OpenAISpeech(key: "k", sink: sink, fetch: { _ in
            AsyncThrowingStream { c in
                c.yield(Data(repeating: 1, count: OpenAISpeech.chunkBytes + 3))
                c.finish()
            }
        })
        tts.speak("hello")
        await waitUntil { sink.chunks.count == 2 }
        #expect(sink.chunks.map(\.count) == [OpenAISpeech.chunkBytes, 2])
    }

    // MARK: 8. Show lines on the main thread touch no executor state

    @Test func showLinesLeaveHeldInputAndThePendingSelectAllAlone() {
        let ex = Executor(mode: .background, poster: RecordingPoster())
        ex.resolveOpen = { _ in .app(path: "/tmp/FixtureApp.app") }
        ex.performOpen = { _, _ in nil }
        ex.runningPID = { _ in 42 }
        _ = ex.execute(.open(target: "FixtureApp"), mapping: nil)
        ex.axTypeSettleTimeout = 0
        let input = BackgroundSelectAllTests.Field()
        #expect(ex.selectAll(field: input.field(), pid: 42, planned: []) { _ in true }.ok)
        #expect(ex.selectedAll != nil)
        let point = ex.execute(.pointAt(x: 10, y: 10, label: "here"), mapping: Self.m)
        #expect(point.ok && point.via == "overlay" && point.cursor != nil)
        #expect(ex.execute(.clearInk, mapping: nil).ok)
        #expect(ex.selectedAll != nil)  // a show line neither uses nor drops it
        #expect(ex.execute(.pointElement(n: 1, label: ""), mapping: Self.m).error?.hasPrefix("bad_command") == true)
    }

    /// Under Thread Sanitizer: show lines on one thread while commands run
    /// on another, as after a stop that left a command running.
    @Test func showLinesRaceNoCommandOnTheInputQueue() {
        let ex = Executor(mode: .dryRun)
        let work = DispatchQueue(label: "test.exec")
        let group = DispatchGroup()
        work.async(group: group) {
            for _ in 0..<200 {
                _ = ex.execute(.hold(key: "shift"), mapping: nil)
                _ = ex.execute(.release(key: "shift"), mapping: nil)
            }
        }
        for _ in 0..<200 { _ = ex.execute(.pointAt(x: 5, y: 5, label: ""), mapping: Self.m) }
        group.wait()
        #expect(work.sync { ex.held.isEmpty })
    }
}
