import Testing
@testable import SkyDiveCore
@testable import SkyDiveDesktop

/// T9.7: a `say` line is queued sentence by sentence, and stopping drops
/// every queued sentence. A recording engine stands in for the voice.
@Suite struct SpokenReplyTests {
    final class Recorder: SpeechEngine {
        let name = "recorder"
        var queued: [String] = []
        func speak(_ text: String) { queued.append(text) }
        func stop() { queued.removeAll() }
    }

    @MainActor func session() -> (ClientSession, Recorder) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        let r = Recorder()
        s.speaker = r
        return (s, r)
    }

    @MainActor @Test func aReplyIsQueuedSentenceBySentence() {
        let (s, r) = session()
        s.say("Found it. Opening the first result! Is that right?")
        #expect(r.queued == ["Found it.", "Opening the first result!", "Is that right?"])
    }

    @MainActor @Test func theTalkShortcutDropsEveryQueuedSentence() {
        let (s, r) = session()
        s.say("One. Two. Three.")
        s.stopSpeaking()
        #expect(r.queued.isEmpty)
    }
}
