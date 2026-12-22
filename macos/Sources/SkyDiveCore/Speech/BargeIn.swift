import Foundation

/// Talking over a spoken reply stops it (T9.7/T9.8, upstream #149), only with
/// a microphone the user already opened (hands-free). Echo guard: while the
/// reply plays, the built-in speakers reach the microphone too, so only a
/// level well above that echo, held for a moment, counts as the user. When
/// nothing is playing there is nothing to stop.
public struct BargeIn: Equatable, Sendable {
    /// Microphone level (AudioLevel.level: 0...1 over -50...0 dBFS) the user's
    /// own voice must reach while a reply plays: about -20 dBFS, above the
    /// echo of the Mac's own speakers at normal volume.
    public var level: Double = 0.6
    /// How long it must stay there: a cough or a click is not barge-in.
    public var holdSeconds: Double = 0.25
    private var since: Double?

    public init(level: Double = 0.6, holdSeconds: Double = 0.25) {
        self.level = level
        self.holdSeconds = holdSeconds
    }

    /// One microphone level reading. True once: stop the reply now.
    public mutating func feed(level l: Double, speaking: Bool, now: Double) -> Bool {
        guard speaking, l >= level else {
            since = nil
            return false
        }
        guard let start = since else {
            since = now
            return holdSeconds <= 0
        }
        if now - start >= holdSeconds {
            since = nil
            return true
        }
        return false
    }
}
