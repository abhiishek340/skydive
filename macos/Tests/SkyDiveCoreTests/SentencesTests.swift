import Testing
@testable import SkyDiveCore

/// T9.7: replies are queued sentence by sentence.
@Suite struct SentencesTests {
    @Test func splitsOnSentenceEnds() {
        #expect(Sentences.split("Found it. Opening the first result! Is that right?")
                == ["Found it.", "Opening the first result!", "Is that right?"])
    }

    @Test func numbersAbbreviationsAndInitialsDoNotEndASentence() {
        #expect(Sentences.split("Pi is 3.14 today. Dr. Lee is in. J. R. Smith wrote it.")
                == ["Pi is 3.14 today.", "Dr. Lee is in.", "J. R. Smith wrote it."])
        #expect(Sentences.split("Use e.g. the second one.") == ["Use e.g. the second one."])
    }

    @Test func quotesEllipsesAndLineBreaks() {
        #expect(Sentences.split("He said \"done.\" Then left…  Next\nline two") == ["He said \"done.\"", "Then left…", "Next", "line two"])
    }

    @Test func emptyAndUnfinishedText() {
        #expect(Sentences.split("") == [])
        #expect(Sentences.split("   ") == [])
        #expect(Sentences.split("no ending here") == ["no ending here"])
    }
}
