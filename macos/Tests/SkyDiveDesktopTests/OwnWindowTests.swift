import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// The agent never presses SkyDive's own controls (the popover's Allow, the
/// overlay pill, Settings): in Drive a pointer press, release or scroll that
/// would land on one of SkyDive's windows is refused and nothing is posted.
/// No OS events: the poster records, and the window lookup is stubbed.
@Suite struct OwnWindowTests {
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    /// SkyDive's popover covers x ≥ 800.
    func executor(_ mode: InputMode) -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: mode, poster: poster)
        e.ownWindowAt = { p in p.x >= 800 }
        return (e, poster)
    }

    @Test func driveRefusesPressesOnSkyDivesOwnWindows() {
        let (e, poster) = executor(.drive)
        let click = e.execute(.click(x: 900, y: 100, button: .left, count: 1), mapping: Self.m)
        #expect(!click.ok && click.error == Executor.ownWindowRefusal)
        #expect(!e.execute(.scroll(x: 900, y: 100, dx: 0, dy: 300), mapping: Self.m).ok)
        #expect(!e.execute(.drag(x1: 100, y1: 100, x2: 900, y2: 100), mapping: Self.m).ok)  // dropped on it
        #expect(poster.log.isEmpty)
    }

    @Test func driveStillActsEverywhereElse() {
        let (e, poster) = executor(.drive)
        #expect(e.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: Self.m).ok)
        #expect(e.execute(.move(x: 900, y: 100), mapping: Self.m).ok)  // a move only hovers
        #expect(!poster.log.isEmpty)
    }

    @Test(arguments: [InputMode.background, .dryRun])
    func otherModesCannotReachSkyDivesWindowsAndAreUnchanged(mode: InputMode) {
        let (e, _) = executor(mode)
        let out = e.execute(.click(x: 900, y: 100, button: .left, count: 1), mapping: Self.m)
        #expect(out.error != Executor.ownWindowRefusal)
    }
}
