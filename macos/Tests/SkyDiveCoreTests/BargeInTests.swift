import Testing
@testable import SkyDiveCore

/// T9.8: talking over a reply stops it; the reply's own echo does not.
@Suite struct BargeInTests {
    func run(_ levels: [Double], speaking: Bool = true, step: Double = 0.04) -> Int {
        var b = BargeIn()
        var stops = 0
        for (i, l) in levels.enumerated() where b.feed(level: l, speaking: speaking, now: Double(i) * step) {
            stops += 1
        }
        return stops
    }

    @Test func theUsersVoiceStopsAReply() {
        #expect(run(Array(repeating: 0.7, count: 10)) == 1)  // 0.4 s of a voice near the Mac
    }

    @Test func theRepliesOwnEchoNeverStopsIt() {
        // Built-in speakers at normal volume: about -30 to -25 dBFS at the mic.
        #expect(run(Array(repeating: 0.45, count: 100)) == 0)
    }

    @Test func aShortSpikeIsNotBargeIn() {
        #expect(run([0.2, 0.9, 0.2, 0.9, 0.2, 0.9, 0.2]) == 0)  // a cough, a click
    }

    @Test func withNothingPlayingThereIsNothingToStop() {
        #expect(run(Array(repeating: 0.9, count: 20), speaking: false) == 0)
    }
}
