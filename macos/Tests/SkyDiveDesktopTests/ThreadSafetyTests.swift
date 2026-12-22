import AVFoundation
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// B-M4: state shared between threads. Each test drives the real threads
/// involved; under Thread Sanitizer (`make test-swift-tsan`) a race fails
/// the run, and the checks here fail without it where they can.
@Suite struct ThreadSafetyTests {
    func sine(amp: Float, seconds: Double = 0.05, rate: Double = 44_100) -> AVAudioPCMBuffer {
        let fmt = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)!
        let n = AVAudioFrameCount(rate * seconds)
        let buf = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: n)!
        buf.frameLength = n
        for i in 0..<Int(n) { buf.floatChannelData![0][i] = amp * sinf(Float(i) * 2 * .pi * 220 / Float(rate)) }
        return buf
    }

    /// Audio comes in on another thread; levels and chunks reach the app on
    /// the main thread, oldest first, and all of them before the end of the
    /// utterance is sent.
    @MainActor @Test func micOutputReachesTheMainThreadInOrderBeforeStopReturns() async {
        let mic = MicStreamer()
        var levels = [Double](), chunks = 0, offMain = 0
        mic.onLevel = { levels.append($0); if !Thread.isMainThread { offMain += 1 } }
        mic.onChunk = { _ in chunks += 1; if !Thread.isMainThread { offMain += 1 } }
        let amps: [Float] = (1...10).map { Float($0) * 0.02 }
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            DispatchQueue.global().async {
                for a in amps { mic.handle(self.sine(amp: a)) }
                done.resume()
            }
        }
        mic.finishChunks()  // what `stop` runs once the tap is gone
        let delivered = (levels: levels.count, chunks: chunks)
        #expect(offMain == 0)
        #expect(delivered.levels == amps.count)
        #expect(levels == levels.sorted() && Set(levels).count == levels.count)  // louder each time: in order
        #expect(delivered.chunks >= 12)  // 500 ms in 40 ms chunks, the last partial one included
        // Audio still in flight after the stop is dropped, never sent after the end.
        mic.handle(sine(amp: 0.5))
        try? await Task.sleep(nanoseconds: 50_000_000)
        #expect(levels.count == delivered.levels && chunks == delivered.chunks)
    }

    /// The command queue changes held input while the main thread and the
    /// input tap read it for the takeover check and the client state.
    @Test func heldInputIsReadSafelyWhileCommandsChangeIt() {
        let ex = Executor(mode: .dryRun, poster: RecordingPoster())
        let work = DispatchQueue(label: "test.exec")
        let group = DispatchGroup()
        work.async(group: group) {
            for _ in 0..<500 {
                _ = ex.execute(.hold(key: "shift"), mapping: nil)
                _ = ex.releaseAll()
            }
        }
        var seen = Set<[String]>()
        while group.wait(timeout: .now()) == .timedOut { seen.insert(ex.held.names) }
        #expect(seen.isSubset(of: [[], ["shift"]]))
        #expect(ex.held.isEmpty)
    }

    /// `start` sets the stream and the bound process on its own task, the
    /// capture queue reads them, and `stop` runs on the main thread or on
    /// the capture queue when the app exits.
    @Test func captureStateIsSafeFromEveryThread() {
        let c = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { _ in }
        let id = ProcessIdentity(pid: getpid(), startSec: 1, startUsec: 2)
        DispatchQueue.concurrentPerform(iterations: 200) { i in
            switch i % 4 {
            case 0: c.bound = id
            case 1: _ = c.bound
            case 2: _ = c.stream
            default: c.queue.sync { _ = c.stopped }
            }
        }
        let group = DispatchGroup()
        c.queue.async(group: group) { c.stop() }
        c.stop()
        group.wait()
        #expect(c.stopped && c.stream == nil && c.bound == id)
    }

    /// A cloud voice that fails falls back to the on-device voice on the main
    /// thread, and not at all when the user stopped it first.
    @MainActor @Test func theFallbackVoiceStartsOnTheMainThreadAndNotAfterAStop() async {
        final class MainCheckSpeech: SpeechEngine {
            let name = "fake"
            var spoken: [String] = []
            var offMain = 0
            func speak(_ text: String) { spoken.append(text); if !Thread.isMainThread { offMain += 1 } }
            func stop() {}
            var speaking: Bool { false }
        }
        func failing(_: URLRequest) -> AsyncThrowingStream<Data, Error> {
            AsyncThrowingStream { $0.finish(throwing: OpenAISpeech.FetchError.status(500)) }
        }
        let local = MainCheckSpeech()
        let tts = OpenAISpeech(key: "sk-test-123", voice: "nova", rate: 0.5, sink: FakeSink(), fallback: local, fetch: failing)
        tts.speak("Hello")
        for _ in 0..<200 where local.spoken.isEmpty { try? await Task.sleep(nanoseconds: 5_000_000) }
        #expect(local.spoken == ["Hello"] && local.offMain == 0)

        // A stop while the failed line is on its way to the main thread: never spoken.
        let slow = MainCheckSpeech()
        let gate = DispatchSemaphore(value: 0)
        let tts2 = OpenAISpeech(key: "sk-test-123", voice: "nova", rate: 0.5, sink: FakeSink(), fallback: slow) { _ in
            AsyncThrowingStream { c in
                DispatchQueue.global().async {
                    gate.wait()
                    c.finish(throwing: OpenAISpeech.FetchError.status(500))
                }
            }
        }
        tts2.speak("Late")
        tts2.stop()
        gate.signal()
        try? await Task.sleep(nanoseconds: 200_000_000)
        #expect(slow.spoken.isEmpty)
    }
}
