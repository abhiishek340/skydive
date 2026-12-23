import Testing
@testable import SkyDiveApp

/// A step that did not run never reads as done ("Opened chorme" for an app
/// that does not exist).
@Suite struct StepWordsTests {
    @Test func failedStepsSayTheyDidNotHappen() {
        #expect(Step.failedWords(for: #"open "chorme""#) == "Could not open chorme")
        #expect(Step.failedWords(for: "click 10 20") == "Could not click")
        #expect(Step.failedWords(for: "press cmd+a") == "Could not press ⌘A")
        #expect(Step.words(for: #"open "Chrome""#) == "Opened Chrome")  // a step that ran is unchanged
    }

    @Test func wordsUseCurlyQuotesAndKeyGlyphs() {
        #expect(Step.words(for: #"type "Jev""#) == "Typed “Jev”")
        #expect(Step.words(for: #"say "hi""#) == "Said “hi”")
        #expect(Step.words(for: "press cmd+s") == "Pressed ⌘S")
        #expect(Step.words(for: "press return") == "Pressed Return")
    }

    @Test func aFailedTypeNeverShowsItsText() {
        let secret = "hunter2-secret"
        #expect(!Step.failedWords(for: #"type "\#(secret)""#).contains(secret))
        let step = Step(id: "c1", line: #"type "\#(secret)""#, text: Step.failedWords(for: #"type "\#(secret)""#),
                        status: .failed, ok: false)
        #expect(step.forDisk.text == "Could not type" && !step.forDisk.line.contains(secret))
    }
}
