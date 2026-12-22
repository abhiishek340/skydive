import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// S-07: Background mode without the takeover tap tells the user for the
/// whole session; the other modes post no input without it.
@Suite struct TakeoverOffTests {
    @Test func onlyBackgroundNeedsTheWarning() throws {
        let note = try #require(ClientSession.takeoverOffNote(mode: .background))
        #expect(note.contains("Esc twice") && note.contains("Stop"))
        #expect(ClientSession.takeoverOffNote(mode: .guide) == nil)
        #expect(ClientSession.takeoverOffNote(mode: .dryRun) == nil)
        #expect(ClientSession.takeoverOffNote(mode: .drive) == nil)  // Drive refuses to start instead
    }

    @Test func theAllowButtonIsTranslated() {
        #expect(Strings.keys.contains("Allow"))
    }
}
