import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// B-M1: a stop never waits on the main thread for the command running on
/// the input queue. Offline: dry-run executors, no posted events.
extension MainThreadTimingTests {
@Suite struct StopWhileBusyTests {
    /// A dry-run session holding shift, with `open` lines that block on the
    /// input queue until `gate` is signalled: the stand-in for an
    /// accessibility call into an app that does not answer.
    @MainActor
    func session(gate: DispatchSemaphore, entered: DispatchSemaphore) -> (ClientSession, Box) {
        var config = SessionConfig()
        config.mode = .dryRun
        config.captureEnabled = false
        let s = ClientSession(config: config)
        let sent = Box()
        s.connection.sentTap = { sent.envelopes.append($0) }
        s.events.log = { sent.logs.append($0) }
        #expect(s.executor.execute(.hold(key: "shift"), mapping: nil).ok)
        s.simulation.resolveOpen = { _ in
            entered.signal()
            gate.wait()
            return nil
        }
        return (s, sent)
    }

    /// Waits until the command is inside the hang, without blocking the main
    /// thread: other suites' timing tests share it.
    func started(_ entered: DispatchSemaphore) async -> Bool {
        for _ in 0..<400 {
            if entered.wait(timeout: .now()) == .success { return true }
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
        return false
    }

    final class Box {
        var envelopes = [Envelope]()
        var logs = [String]()
        var nacks: [InputNack] { envelopes.filter { $0.type == EventType.inputNack }.compactMap { try? $0.payload(InputNack.self) } }
    }

    @MainActor @Test func escTwiceAnswersAtOnceWhileACommandHangs() async throws {
        let gate = DispatchSemaphore(value: 0), entered = DispatchSemaphore(value: 0)
        let (s, sent) = session(gate: gate, entered: entered)
        // The old stop waited for the command; let it go eventually so a
        // regression fails on the time limit instead of hanging the run.
        DispatchQueue.global().asyncAfter(deadline: .now() + .milliseconds(2000)) { gate.signal() }
        s.queue = [WireCommand(cmdID: "hung", line: "open Notes", frameSeq: nil, mode: "dry-run")]
        s.pump()
        #expect(await started(entered))

        let start = Date()
        s.userInput(.killAll)
        let took = Date().timeIntervalSince(start)
        // The hang lasts 2 s, so a regression (waiting for the command) takes
        // 2 s; the limits leave room for CI's slow runner and Thread Sanitizer.
        let limit = ProcessInfo.processInfo.environment["TSAN_OPTIONS"] == nil ? 0.5 : 0.8
        #expect(took < limit, "Esc twice took \(Int(took * 1000)) ms")
        #expect(s.stopped && !s.busy && s.inFlight == nil)
        // The brain hears about the stop now, with the command it cancelled.
        // Shift is let go only after the command returns, so it is not
        // reported as released yet.
        let nack = try #require(sent.nacks.first)
        #expect(nack.scope == .escape && nack.cmd_ids == ["hung"] && nack.released.isEmpty)

        // When the command returns: shift is let go, logged, and the
        // cancelled command sends no result.
        for _ in 0..<300 where !s.executor.held.isEmpty || !sent.logs.contains(where: { $0.hasPrefix("released after stop") }) {
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        #expect(s.executor.held.isEmpty)
        #expect(sent.logs.contains("released after stop: [\"shift\"]"))
        #expect(!sent.envelopes.contains { $0.type == EventType.commandResults })
        #expect(sent.nacks.count == 1)
    }

    @MainActor @Test func aTakeoverWhileACommandHangsAlsoAnswersAtOnce() async throws {
        let gate = DispatchSemaphore(value: 0), entered = DispatchSemaphore(value: 0)
        let (s, sent) = session(gate: gate, entered: entered)
        DispatchQueue.global().asyncAfter(deadline: .now() + .milliseconds(2000)) { gate.signal() }
        s.queue = [WireCommand(cmdID: "hung", line: "open Notes", frameSeq: nil, mode: "dry-run")]
        s.pump()
        #expect(await started(entered))
        let start = Date()
        s.userInput(.interrupt)
        #expect(Date().timeIntervalSince(start) < (ProcessInfo.processInfo.environment["TSAN_OPTIONS"] == nil ? 0.5 : 0.8))
        let nack = try #require(sent.nacks.first)
        #expect(nack.scope == .userInput && nack.cmd_ids == ["hung"])
        for _ in 0..<300 where !s.executor.held.isEmpty { try await Task.sleep(nanoseconds: 10_000_000) }
        #expect(s.executor.held.isEmpty)
    }

    @MainActor @Test func anIdleStopStillReportsWhatItLetGo() {
        let gate = DispatchSemaphore(value: 0), entered = DispatchSemaphore(value: 0)
        let (s, sent) = session(gate: gate, entered: entered)
        s.userStop()
        #expect(sent.nacks.map(\.released) == [["shift"]])
        #expect(s.executor.held.isEmpty)
        #expect(!sent.logs.contains { $0.hasPrefix("released after stop") })
    }

    @Test func accessibilityMessagesHaveAShortTimeout() {
        #expect(AXNode.messagingTimeout > 0 && AXNode.messagingTimeout <= 1)
        _ = AXNode.application(pid: getpid())
        #expect(AXNode.messagingLimited)
    }
}
}
