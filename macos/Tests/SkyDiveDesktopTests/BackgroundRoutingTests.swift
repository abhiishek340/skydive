import CoreGraphics
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// Fixes found by the FixtureApp end-to-end runs (macos/scripts/e2e_fixture.sh).
/// Offline: no events are posted and no app is needed.
@Suite struct BackgroundRoutingTests {
    /// Background pointer events carried only fields 91 and 92, which AppKit
    /// does not read: it saw windowNumber 0 and dropped double clicks, drags
    /// and scrolls posted to the process. The window number (field 51) and the
    /// point in the window must be set.
    @Test func routedEventCarriesWindowNumberAndPointInWindow() throws {
        guard CGEventPoster.setWindowLocation != nil else { return }  // this macOS lacks the call: nothing routed
        let ev = try #require(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
                                      mouseCursorPosition: CGPoint(x: 1110, y: 518), mouseButton: .left))
        ev.setIntegerValueField(CGEventPoster.windowNumberField, value: 4242)
        CGEventPoster.setWindowLocation?(ev, CGPoint(x: 100, y: 360))
        #expect(ev.getIntegerValueField(CGEventPoster.windowNumberField) == 4242)
        #expect(ev.getIntegerValueField(CGEventPoster.windowUnderPointer) == 0)  // set only by route, per window
    }

    @Test func routeLeavesAnEventAloneWhenTheProcessHasNoWindow() throws {
        let ev = try #require(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
                                      mouseCursorPosition: CGPoint(x: 10, y: 10), mouseButton: .left))
        CGEventPoster.route(ev, pid: -12345, at: CGPoint(x: 10, y: 10))  // no such process
        #expect(ev.getIntegerValueField(CGEventPoster.windowNumberField) == 0)
        #expect(ev.getIntegerValueField(CGEventPoster.windowUnderPointer) == 0)
    }

    /// `hold shift` then `click`: an AX press would drop the held modifier
    /// and act as a plain click, so Background posts events while keys are held.
    @Test func axFirstOnlyWithNoKeyHeld() {
        var held = HeldState()
        #expect(Executor.axFirst(preferAX: true, held: held))
        #expect(!Executor.axFirst(preferAX: false, held: held))
        held.keys = ["shift"]
        #expect(!Executor.axFirst(preferAX: true, held: held))
        held.keys = []
        held.button = .left  // a held button alone keeps AX (keys carry no modifier)
        #expect(Executor.axFirst(preferAX: true, held: held))
    }

    /// A brain that refuses a session (never touch, auth) closes with a
    /// reason; the client must report that, not "Socket is not connected".
    @Test func closeReportKeepsTheBrainsReason() {
        let reason = Data("never touch: the shared app is on the never-touch list".utf8)
        #expect(BrainConnection.closeReport(code: .policyViolation, reason: reason)
            == "closed (1008): never touch: the shared app is on the never-touch list")
        #expect(BrainConnection.closeReport(code: .normalClosure, reason: nil) == "closed (1000)")
        #expect(BrainConnection.closeReport(code: .invalid, reason: reason) == nil)
    }
}
