import Testing
@testable import SkyDiveDesktop

/// S-09: an `ax.query` reads the session's target app, or the frontmost app
/// without one; the app named in the query is never read.
@Suite struct AXQueryTargetTests {
    @Test func theQuerysOwnAppIsIgnoredInWholeScreenMode() {
        #expect(ClientSession.axTarget(configured: nil, asked: "Passwords") == nil)
    }

    @Test func aTargetAppWinsOverTheQuery() {
        #expect(ClientSession.axTarget(configured: "FixtureApp", asked: "Passwords") == "FixtureApp")
        #expect(ClientSession.axTarget(configured: "FixtureApp", asked: nil) == "FixtureApp")
    }
}
