import CoreGraphics
import Testing
@testable import SkyDiveDesktop

/// The speech bubble sits right of the companion and flips left before
/// the widest bubble would cross the screen edge.
struct BubblePlacementTests {
    @Test func rightOfTheBodyWithRoom() {
        let p = SpeechBubble.placement(center: CGPoint(x: 100, y: 50), width: 1000)
        #expect(!p.flipped)
        #expect(p.center.x - SpeechBubble.frame.width / 2 == 116)  // tail tip 16 pt from the body centre
        #expect(p.center.y == 50)
    }

    @Test func flipsLeftNearTheRightEdge() {
        let p = SpeechBubble.placement(center: CGPoint(x: 343, y: 50), width: 600)
        #expect(p.flipped)
        #expect(p.center.x + SpeechBubble.frame.width / 2 == 327)
        let roomy = SpeechBubble.placement(center: CGPoint(x: 600 - 16 - SpeechBubble.widest, y: 50), width: 600)
        #expect(!roomy.flipped)  // the widest bubble just fits
    }
}
