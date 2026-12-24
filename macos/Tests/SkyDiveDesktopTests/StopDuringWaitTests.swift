import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// A stop that comes while the client runs a long `wait` with the mouse
/// button down: the brain's release queued behind the wait, the brain gave up
/// on it after 3 s, and the button stayed down until then. The brain now
/// sends `computer.commands.cancel` for the wait first; the client ends the
/// wait and runs the release at once. Offline: dry-run, nothing is posted.
extension MainThreadTimingTests {
@Suite struct StopDuringWaitTests {
    final class Box {
        var envelopes = [Envelope]()
        var results: [CommandResult] {
            envelopes.filter { $0.type == EventType.commandResults }
                .compactMap { try? $0.payload(CommandResults.self) }.flatMap(\.results)
        }
    }

    @MainActor
    func session(_ mode: InputMode = .dryRun, target: String? = nil) -> (ClientSession, Box) {
        var config = SessionConfig()
        config.mode = mode
        config.targetApp = target
        config.captureEnabled = false
        let s = ClientSession(config: config)
        let sent = Box()
        s.connection.sentTap = { sent.envelopes.append($0) }
        return (s, sent)
    }

    @MainActor
    func commands(_ s: ClientSession, _ lines: [(String, String)], mode: String = "dry-run") {
        let cmds: [JSONValue] = lines.map { .object(["cmd_id": .string($0.0), "line": .string($0.1), "mode": .string(mode)]) }
        s.handle(Envelope(type: EventType.commands, ts: 0, data: .object(["cmds": .array(cmds)])))
    }

    /// Lets the main queue and the input queue run until `done`, for at most `limit` seconds.
    @MainActor
    func until(_ limit: Double, _ done: () -> Bool) async {
        let end = Date().addingTimeInterval(limit)
        while !done(), Date() < end { try? await Task.sleep(nanoseconds: 2_000_000) }
    }

    @MainActor @Test func aCancelledWaitLetsTheReleaseRunAtOnce() async throws {
        let (s, sent) = session()
        commands(s, [("c_1", "hold mouse")])
        await until(2) { sent.results.count == 1 }
        #expect(s.simulation.held.button == .left)
        commands(s, [("c_2", "wait 5000")])
        #expect(s.inFlight?.cmd_id == "c_2")

        // The brain stops: it cancels the wait, then sends its release.
        let start = Date()
        s.handle(Envelope(type: EventType.commandsCancel, ts: 1, data: ["cmd_ids": ["c_2"]]))
        commands(s, [("c_3", "release mouse")])
        await until(2) { sent.results.count == 3 }
        let took = Date().timeIntervalSince(start)
        // Far below the 5 s wait it cancelled; a loaded CI runner took 203 ms
        // against an earlier 0.2 s limit.
        let limit = ProcessInfo.processInfo.environment["TSAN_OPTIONS"] == nil ? 1.0 : 2.0
        #expect(took < limit, "the release took \(Int(took * 1000)) ms")

        let r = sent.results
        #expect(r.map(\.cmd_id) == ["c_1", "c_2", "c_3"])
        #expect(r[1].ok == false && r[1].error?.hasPrefix("bad_command") == true)  // the wait did not run out
        #expect(r[2].ok)
        #expect(s.simulation.held.isEmpty)
        #expect(s.inFlight == nil && !s.busy)
    }

    @MainActor @Test func theCancelledWaitNeverAnswersAgain() async throws {
        let (s, sent) = session()
        commands(s, [("c_1", "wait 150")])
        s.handle(Envelope(type: EventType.commandsCancel, ts: 1, data: ["cmd_ids": ["c_1"]]))
        try await Task.sleep(nanoseconds: 300_000_000)  // past the wait's own end
        #expect(sent.results.map(\.cmd_id) == ["c_1"])
    }

    @MainActor @Test func aCancelNamingAnotherLineOrANonWaitChangesNothing() async throws {
        let (s, sent) = session()
        commands(s, [("c_1", "wait 100")])
        s.handle(Envelope(type: EventType.commandsCancel, ts: 1, data: ["cmd_ids": ["c_0"]]))
        #expect(s.inFlight?.cmd_id == "c_1" && sent.results.isEmpty)
        await until(2) { sent.results.count == 1 }
        #expect(sent.results.first?.ok == true)  // it ran out as usual
        // Not a wait: a cancel is ignored (a line that posts input is never cut short).
        s.waitingCmd = nil
        s.inFlight = WireCommand(cmdID: "c_2", line: "click 10 10", mode: "dry-run")
        s.handle(Envelope(type: EventType.commandsCancel, ts: 2, data: ["cmd_ids": ["c_2"]]))
        #expect(s.inFlight?.cmd_id == "c_2" && sent.results.count == 1)
    }

    /// The shared app quits during a `wait` in Background: the wait ends at
    /// once as no_target_app, so the brain ends the task then, not after the wait.
    @MainActor @Test func theSharedAppQuittingEndsARunningWait() async throws {
        let (s, sent) = session(.background, target: "FixtureApp")
        commands(s, [("c_1", "wait 5000")], mode: "background")
        #expect(s.inFlight?.cmd_id == "c_1")
        let start = Date()
        s.targetAppExited()
        await until(2) { sent.results.count == 1 }
        #expect(Date().timeIntervalSince(start) < 0.5)
        #expect(sent.results.map(\.cmd_id) == ["c_1"])
        #expect(sent.results.first?.ok == false && sent.results.first?.error == "no_target_app")
        #expect(s.inFlight == nil && !s.capturing)
        try await Task.sleep(nanoseconds: 100_000_000)
        #expect(sent.results.count == 1)  // never answered twice
    }

    /// Without a shared app, outside Background, or on a line that is not a
    /// wait, nothing is cut short.
    @MainActor @Test func aQuitLeavesOtherLinesAndModesAlone() async throws {
        let (dry, drySent) = session(.dryRun, target: "FixtureApp")
        commands(dry, [("c_1", "wait 100")])
        dry.targetAppExited()
        #expect(dry.inFlight?.cmd_id == "c_1" && drySent.results.isEmpty)
        await until(2) { drySent.results.count == 1 }
        #expect(drySent.results.first?.ok == true)

        let (bg, bgSent) = session(.background, target: "FixtureApp")
        bg.inFlight = WireCommand(cmdID: "c_2", line: "click 10 10", mode: "background")
        bg.targetAppExited()
        #expect(bg.inFlight?.cmd_id == "c_2" && bgSent.results.isEmpty)
    }
}
}
