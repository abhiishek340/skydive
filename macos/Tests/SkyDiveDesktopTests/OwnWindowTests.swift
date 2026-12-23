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

    // MARK: Keys and `open` never reach SkyDive itself

    static let own: pid_t = 4242

    @Test func driveRefusesKeysWhileSkyDiveIsFrontmost() {
        let (e, poster) = executor(.drive)
        e.isOwnProcess = { $0 == Self.own }
        e.frontmostPID = { Self.own }  // the popover stayed key after Allow
        for cmd: Command in [.type(text: "hello"), .press(keys: ["return"]), .hold(key: "shift")] {
            let out = e.execute(cmd, mapping: nil)
            #expect(!out.ok && out.error == Executor.ownAppRefusal)
        }
        #expect(poster.log.isEmpty && e.held.isEmpty)
        // Another app in front: keys go as before.
        e.frontmostPID = { 7 }
        #expect(e.execute(.press(keys: ["a"]), mapping: nil).ok)
        #expect(!poster.log.isEmpty)
    }

    @Test func driveLetsAHeldKeyGoEvenOverSkyDive() {
        let (e, poster) = executor(.drive)
        e.isOwnProcess = { $0 == Self.own }
        e.frontmostPID = { 7 }
        #expect(e.execute(.hold(key: "shift"), mapping: nil).ok)
        e.frontmostPID = { Self.own }
        poster.clear()
        #expect(e.execute(.release(key: "shift"), mapping: nil).ok)
        #expect(poster.log.count == 1 && e.held.isEmpty)
    }

    /// Background keys follow the last open or click. When that is SkyDive's
    /// own process, they are refused, not posted to it.
    @Test func backgroundRefusesKeysAimedAtSkyDive() {
        let (e, poster) = executor(.background)
        e.preferAX = false
        e.resolveOpen = { _ in .app(path: "/tmp/FixtureApp.app") }
        e.performOpen = { _, _ in nil }
        e.runningPID = { _ in Self.own }
        #expect(e.execute(.open(target: "FixtureApp"), mapping: nil).ok)  // not yet known as ours
        #expect(e.lastPID == Self.own)
        e.isOwnProcess = { $0 == Self.own }
        for cmd: Command in [.type(text: "run payroll"), .press(keys: ["return"])] {
            let out = e.execute(cmd, mapping: nil)
            #expect(!out.ok && out.error == Executor.ownAppRefusal)
        }
        #expect(poster.log.isEmpty)
        e.isOwnProcess = { _ in false }  // the control: another app's pid gets the keys
        #expect(e.execute(.press(keys: ["a"]), mapping: nil).ok)
        #expect(!poster.log.isEmpty)
    }

    @Test(arguments: [InputMode.background, .drive, .dryRun])
    func openRefusesSkyDiveByPid(mode: InputMode) {
        let (e, _) = executor(mode)
        var opened = 0
        e.resolveOpen = { _ in .app(path: "/Applications/SkyDive.app") }
        e.performOpen = { _, _ in opened += 1; return nil }
        e.runningPID = { _ in Self.own }
        e.isOwnProcess = { $0 == Self.own }
        let out = e.execute(.open(target: "SkyDive"), mapping: nil)
        #expect(!out.ok && out.error == Executor.ownAppRefusal)
        #expect(opened == 0 && e.lastPID == nil)
    }

    @Test func openRefusesSkyDivesOwnBundleAndStillOpensOthers() {
        let (e, _) = executor(.background)
        var opened = 0
        e.performOpen = { _, _ in opened += 1; return nil }
        e.runningPID = { _ in nil }  // not running: the bundle decides
        e.resolveOpen = { _ in .app(path: Bundle.main.bundlePath) }
        #expect(e.execute(.open(target: "SkyDive"), mapping: nil).error == Executor.ownAppRefusal)
        e.resolveOpen = { _ in .app(path: "/tmp/FixtureApp.app") }
        #expect(e.execute(.open(target: "FixtureApp"), mapping: nil).ok)
        #expect(opened == 1)
        // A link SkyDive itself would handle is refused too.
        e.isOwnApp = { $0 == "/Applications/SkyDive.app" }
        e.defaultHandler = { _ in URL(fileURLWithPath: "/Applications/SkyDive.app") }
        #expect(e.execute(.open(target: "https://example.com"), mapping: nil).error == Executor.ownAppRefusal)
        #expect(opened == 1)
    }
}
