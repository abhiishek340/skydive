import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// A simulated Private Drive session. No screen capture, AX reads or OS events.
@Suite struct DriveKeyboardTests {
    let target = ProcessIdentity(pid: 42, startSec: 10, startUsec: 5)

    func privateDrive(_ poster: RecordingPoster) -> Executor {
        let e = Executor(mode: .drive, targetApp: "FixtureApp", poster: poster)
        e.driveKeyboardTarget = .captured(target)
        e.processIdentity = { _ in target }
        e.frontmostPID = { target.pid }
        return e
    }

    @Test func onlyAppCaptureRequiresABoundProcess() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureMode = .app
        #expect(ClientSession(config: cfg).driveKeyboardTarget == .captured(nil))
        cfg.targetApp = "FixtureApp"
        let session = ClientSession(config: cfg)
        #expect(session.driveKeyboardTarget == .captured(nil))
        let capture = ScreenCapturer(options: cfg.capture, clock: session.clock) { _ in }
        session.capturer = capture
        session.capturing = true
        capture.bound = target
        #expect(session.driveKeyboardTarget == .captured(target))
        session.capturing = false
        #expect(session.driveKeyboardTarget == .captured(nil))
        cfg.captureMode = .screen  // a target name alone is not a Private session
        #expect(ClientSession(config: cfg).driveKeyboardTarget == .unrestricted)
    }

    @Test func refusesMissingCaptureExitedAppAndReusedPID() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        e.driveKeyboardTarget = .captured(nil)
        #expect(!e.execute(.press(keys: ["return"]), mapping: nil).ok)
        e.driveKeyboardTarget = .captured(target)
        e.processIdentity = { _ in nil }
        #expect(!e.execute(.type(text: "hello"), mapping: nil).ok)
        e.processIdentity = { ProcessIdentity(pid: $0, startSec: target.startSec, startUsec: target.startUsec + 1) }
        #expect(!e.execute(.type(text: "hello"), mapping: nil).ok)
        #expect(poster.log.isEmpty)
    }

    @Test func allowsFocusedKeysAndReleasesAfterFocusLoss() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        #expect(e.execute(.type(text: "hello"), mapping: nil).ok)
        #expect(e.execute(.press(keys: ["return"]), mapping: nil).ok)
        #expect(e.execute(.hold(key: "shift"), mapping: nil).ok)
        e.frontmostPID = { 99 }
        #expect(e.execute(.release(key: "shift"), mapping: nil).ok)
        #expect(e.held.isEmpty && poster.log.last?.0.kind == .keyUp)
        #expect(poster.log.allSatisfy { $0.1 == .process(target.pid) })  // SkyDive: keys go to the shared app's process
        poster.clear()
        e.driveKeyboardTarget = .unrestricted
        #expect(e.execute(.type(text: "whole screen"), mapping: nil).ok)
        #expect(poster.log.allSatisfy { $0.1 == .system })
    }

    @Test func refusesTypingReturnAndHoldInAnotherApp() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        e.frontmostPID = { 99 }
        for cmd in [Command.type(text: "hello"), .press(keys: ["return"]), .hold(key: "shift")] {
            let result = e.execute(cmd, mapping: nil)
            #expect(!result.ok && result.error?.hasPrefix("off_target_app") == true)
        }
        #expect(poster.log.isEmpty && e.held.isEmpty)
    }

    @Test func releasesModifierIfFocusMovesDuringShortcut() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        e.frontmostPID = { poster.log.isEmpty ? target.pid : 99 }
        #expect(!e.execute(.press(keys: ["cmd", "l"]), mapping: nil).ok)
        #expect(poster.log.map { $0.0.kind } == [.keyDown, .keyUp])
        #expect(poster.log.map { $0.0.key } == ["cmd", "cmd"])
        #expect(e.held.isEmpty)
    }

    @Test func stopsBetweenTextChunks() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        e.frontmostPID = { poster.log.isEmpty ? target.pid : nil }
        let first = String(repeating: "a", count: EventPlanner.typeChunk)
        let result = e.execute(.type(text: first + "b"), mapping: nil)
        #expect(!result.ok)
        #expect(poster.log.map { $0.0.text } == [first])
    }

    // MARK: SkyDive follow-up: no window between the focus check and the post

    /// Flips "frontmost" to another app right after each event it records, as a
    /// user switching apps at the worst possible moment would.
    final class SwitchingPoster: EventPoster {
        var log: [(OSEvent, PostTarget)] = []
        var frontmost: pid_t
        init(frontmost: pid_t) { self.frontmost = frontmost }
        func post(_ e: OSEvent, to target: PostTarget) throws {
            log.append((e, target))
            frontmost = 99
        }
    }

    @Test func privateKeysGoToTheSharedProcessNeverTheFrontApp() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        #expect(e.execute(.type(text: "hello"), mapping: nil).ok)
        #expect(e.execute(.press(keys: ["cmd", "l"]), mapping: nil).ok)
        #expect(!poster.log.isEmpty)
        #expect(poster.log.allSatisfy { $0.1 == .process(target.pid) })
        // The chord carries its modifier on the key itself (CGEventPoster.tag uses e.flags).
        let l = poster.log.first { $0.0.kind == .keyDown && $0.0.key == "l" }
        #expect(l != nil)
    }

    @Test func aFocusChangeRightAfterTheCheckCannotMisdeliverAKey() {
        let poster = SwitchingPoster(frontmost: target.pid)
        let e = Executor(mode: .drive, targetApp: "FixtureApp", poster: poster)
        e.driveKeyboardTarget = .captured(target)
        e.processIdentity = { _ in target }
        e.frontmostPID = { poster.frontmost }
        let first = String(repeating: "a", count: EventPlanner.typeChunk)
        let out = e.execute(.type(text: first + "b"), mapping: nil)
        // The first chunk passed the check and went to the shared app's process,
        // not to app 99 that took focus; the next chunk is refused.
        #expect(!out.ok && out.error?.hasPrefix("off_target_app") == true)
        #expect(poster.log.map { $0.0.text } == [first])
        #expect(poster.log.allSatisfy { $0.1 == .process(target.pid) })
    }

    @Test func heldKeysAreReleasedWhereTheyWentDown() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        #expect(e.execute(.hold(key: "shift"), mapping: nil).ok)
        e.frontmostPID = { 99 }  // the user switched apps, then took over
        poster.clear()
        #expect(e.releaseAll() == ["shift"])
        #expect(poster.log.count == 1 && poster.log[0].0.kind == .keyUp && poster.log[0].1 == .process(target.pid))
    }

    @Test func wholeScreenKeysAreNeverReleasedToAnOldPrivateApp() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        #expect(e.execute(.type(text: "x"), mapping: nil).ok)  // remembers the shared app
        e.driveKeyboardTarget = .unrestricted
        #expect(e.execute(.hold(key: "shift"), mapping: nil).ok)
        poster.clear()
        #expect(e.releaseAll() == ["shift"])
        #expect(poster.log.count == 1 && poster.log[0].1 == .system)
    }

    @Test func theAppItselfInFrontIsAnotherApp() {
        let poster = RecordingPoster()
        let e = privateDrive(poster)
        e.frontmostPID = { getpid() }  // SkyDive's own popover took focus
        #expect(!e.execute(.type(text: "hello"), mapping: nil).ok)
        #expect(poster.log.isEmpty)
    }
}

