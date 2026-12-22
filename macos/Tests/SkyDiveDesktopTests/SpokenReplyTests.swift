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
        var speaking: Bool { !queued.isEmpty }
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

/// T9.8: the client hears when hands-free turns off and what it ignored
/// (never the words), and Esc tells the app.
@Suite struct HandsFreeClientTests {
    @MainActor @Test func handsFreeEventsReachTheApp() {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        #expect(s.capabilities.contains("hands_free") && s.capabilities.contains("voice_confirm"))
        var states: [HandsFreeState] = []
        var heard: [VoiceHeard] = []
        var escapes = 0
        s.events.handsFree = { states.append($0) }
        s.events.voiceHeard = { heard.append($0) }
        s.events.escape = { escapes += 1 }
        s.handle(Envelope(type: EventType.handsFreeState, ts: 0, data: ["on": false, "reason": "no speech for 10 minutes"]))
        s.handle(Envelope(type: EventType.voiceHeard, ts: 0, data: ["started": false, "reason": "not addressed to SkyDive"]))
        #expect(states == [HandsFreeState(on: false, reason: "no speech for 10 minutes")])
        #expect(heard == [VoiceHeard(started: false, reason: "not addressed to SkyDive")])
        s.escapePressed()
        #expect(escapes == 1)
    }
}
