import Testing
@testable import SkyDiveDesktop

/// An app that stops answering accessibility messages rests: its reads come
/// back empty at once instead of each waiting out the timeout on the one
/// shared queue (seen: Chrome hung in front held the element walk, the
/// focus report and the password-field reads behind it).
@Suite struct AXBusyTests {
    final class Clock { var t = 100.0 }

    func busy() -> (AXBusy, Clock) {
        let c = Clock()
        let b = AXBusy()
        b.now = { c.t }
        return (b, c)
    }

    @Test func aBusyAppRestsForASecondThenIsAskedAgain() {
        let (b, c) = busy()
        #expect(!b.resting(42))
        b.busy(42)
        #expect(b.resting(42) && !b.resting(7))
        c.t += 0.99
        #expect(b.resting(42))
        c.t += 0.02
        #expect(!b.resting(42))
    }

    @Test func staysBusyRestsLongerUpToThirtySeconds() {
        let (b, c) = busy()
        var rests: [Double] = []
        for _ in 0..<8 {
            b.busy(42)
            let start = c.t
            while b.resting(42) { c.t += 0.25 }
            rests.append(c.t - start)
        }
        #expect(rests.map { $0.rounded(.up) } == [1, 2, 4, 8, 16, 30, 30, 30])
    }

    @Test func anAnswerEndsTheRestAndStartsTheCountAgain() {
        let (b, c) = busy()
        b.busy(42); c.t += 1.1; b.busy(42)  // second rest: 2 s
        b.answered(42)
        #expect(!b.resting(42))
        b.busy(42)
        c.t += 1.01
        #expect(!b.resting(42))  // back to 1 s
    }

    @Test func busyWhileAlreadyRestingDoesNotStretchTheRest() {
        let (b, c) = busy()
        b.busy(42)
        c.t += 0.5
        b.busy(42)  // another read of the same walk failed: still the first rest
        c.t += 0.51
        #expect(!b.resting(42))
    }
}
