import CoreGraphics
import Testing

@testable import SkyDiveDesktop

/// The companion's pill takes clicks only when it holds still: one that
/// follows the pointer lags under the cursor and would swallow the user's
/// click on the app beneath (seen with hands-free "Listening").
@Suite struct PillClicksTests {
    let pill = CGRect(x: 100, y: 100, width: 120, height: 28)

    @Test func aListeningPillThatFollowsThePointerLetsClicksThrough() {
        let m = BuddyModel()
        m.set(state: .listening, text: "Listening")
        m.pillRect = pill
        #expect(m.isFollowingPointer(at: 10))
        #expect(m.clickablePill(at: 10) == nil)
    }

    @Test func aPillParkedByARunningTaskKeepsItsStopButton() {
        let m = BuddyModel()
        m.set(state: .working, text: "Working")
        m.pillRect = pill
        #expect(!m.isFollowingPointer(at: 10))
        #expect(m.clickablePill(at: 10) == pill)
    }

    @Test func aConfirmationAlwaysTakesClicks() {
        let m = BuddyModel()
        m.requestConfirm(id: "c1", summary: "Press Send", countdown: 10)
        m.pillRect = pill
        #expect(m.clickablePill(at: m.confirm!.start + 1) == pill)
    }

    @Test func noPillNoClicks() {
        let m = BuddyModel()
        m.set(state: .working, text: "Working")
        #expect(m.clickablePill(at: 10) == nil)
    }

    @Test func aPillThatDoesNotFollowThePointerKeepsItsButtons() {
        let m = BuddyModel()
        m.followPointer = false
        m.set(state: .listening, text: "Listening")
        m.pillRect = pill
        #expect(m.clickablePill(at: 10) == pill)
    }
}
