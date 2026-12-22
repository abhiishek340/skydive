import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// B-M7: a command that had already started when the user stopped (held up,
/// say, in a slow accessibility call) posts nothing more once it resumes,
/// except releases, so held input still unwinds. No OS events: a recording
/// poster stands in.
@Suite struct StopMidCommandTests {
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    /// Records events and turns `stopped` on after the first one, as a stop
    /// that lands while the command is between two events.
    final class StopAfterFirst: EventPoster {
        var log: [OSEvent] = []
        var stopped = false
        func post(_ e: OSEvent, to target: PostTarget) throws {
            log.append(e)
            stopped = true
        }
    }

    func executor(_ poster: EventPoster) -> Executor {
        let e = Executor(mode: .drive, poster: poster)
        e.frontmostPID = { 2 }
        return e
    }

    @Test func aCommandResumedAfterAStopPostsNothing() {
        let poster = RecordingPoster()
        let e = executor(poster)
        e.isCurrent = { false }
        let click = e.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: Self.m)
        #expect(!click.ok && (click.error ?? "").hasPrefix("stopped"))
        #expect(!e.execute(.type(text: "hello"), mapping: nil).ok)
        #expect(poster.log.isEmpty)
    }

    @Test func aStopBetweenTwoEventsKeepsTheRestBack() {
        let poster = StopAfterFirst()
        let e = executor(poster)
        e.isCurrent = { !poster.stopped }
        let click = e.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: Self.m)
        #expect(!click.ok)
        #expect(poster.log.first?.kind == .mouseMove)
        #expect(!poster.log.contains { $0.kind == .mouseDown }, "\(poster.log.map(\.kind))")
    }

    @Test func heldInputIsStillLetGoAfterAStop() {
        let poster = RecordingPoster()
        let e = executor(poster)
        #expect(e.execute(.holdMouse(button: .left), mapping: Self.m).ok)
        e.isCurrent = { false }
        #expect(e.releaseAll() == ["mouse_left"])
        #expect(poster.log.last?.0.kind == .mouseUp)
    }

    @Test func withoutAStopCommandsRunAsBefore() {
        let poster = RecordingPoster()
        let e = executor(poster)
        #expect(e.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: Self.m).ok)
        #expect(poster.log.contains { $0.0.kind == .mouseDown })
    }
}
