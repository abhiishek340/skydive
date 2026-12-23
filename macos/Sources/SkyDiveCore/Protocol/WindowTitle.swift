import Foundation

/// `client.state.window_title` (P-14): the focused window's title of the
/// shared app, or of the frontmost app on the whole screen. The brain checks
/// a send's recipient against it, as untrusted screen text.
public enum WindowTitle {
    /// The most characters (Unicode scalars) sent; the brain keeps no more.
    public static let limit = 200

    /// Bidirectional controls: they can make a title read as something it is not.
    static func isBidiControl(_ s: Unicode.Scalar) -> Bool {
        switch s.value {
        case 0x200E, 0x200F, 0x202A...0x202E, 0x2066...0x2069: return true
        default: return false
        }
    }

    /// Control characters and line or paragraph separators become spaces,
    /// bidirectional controls go, runs of white space become one space, then
    /// at most `limit` scalars. nil when nothing is left.
    public static func clean(_ raw: String?) -> String? {
        guard let raw else { return nil }
        var scalars = String.UnicodeScalarView()
        var space = false
        var count = 0
        for s in raw.unicodeScalars where !isBidiControl(s) {
            let blank: Bool
            switch s.properties.generalCategory {
            case .control, .lineSeparator, .paragraphSeparator: blank = true
            default: blank = s.properties.isWhitespace
            }
            if blank {
                space = !scalars.isEmpty
                continue
            }
            if space {
                if count + 1 >= limit { break }  // the cap falls on a space: end with the word before it
                scalars.append(" ")
                count += 1
            }
            space = false
            scalars.append(s)
            count += 1
            if count >= limit { break }
        }
        return scalars.isEmpty ? nil : String(scalars)
    }
}

/// One read of the focused window's title, with the app it came from.
public struct WindowTitleRead: Equatable, Sendable {
    public var pid: Int32
    public var name: String?
    public var bundleID: String?
    public var title: String?
    public init(pid: Int32, name: String?, bundleID: String?, title: String?) {
        self.pid = pid
        self.name = name
        self.bundleID = bundleID
        self.title = title
    }
}

/// Decides the title `client.state` carries. The client sends a report only
/// when it changed; this also holds a title that keeps changing within one
/// app (an editor's, a terminal's) to one change per `interval`. A title of
/// another app, or none, goes at once: an old title never stands for an app
/// it does not belong to.
public struct WindowTitleReporter: Sendable {
    public var interval: TimeInterval
    private var last: (pid: Int32, title: String, at: TimeInterval)?

    public init(interval: TimeInterval = 1.0) {
        self.interval = interval
    }

    /// - read: the newest read (nil: none, or no Accessibility access).
    /// - current: the app whose title may be read now (the target in Private
    ///   mode, else the frontmost app); a read of any other app is stale.
    /// - target: nil on the whole screen; in Private mode the target's pid,
    ///   or `.some(nil)` while it is not found. Another app's title never goes.
    /// - neverTouch: a listed app's title never goes.
    public mutating func report(_ read: WindowTitleRead?, current: Int32?, target: Int32?? = nil,
                                neverTouch: NeverTouchList = NeverTouchList(), now: TimeInterval) -> String? {
        guard let read, let title = WindowTitle.clean(read.title), read.pid == current,
              !neverTouch.matches(name: read.name, bundleID: read.bundleID)
        else {
            last = nil
            return nil
        }
        if case .some(let pid) = target, pid != read.pid {
            last = nil
            return nil
        }
        if let l = last, l.pid == read.pid {
            if l.title == title { return title }
            if now - l.at < interval { return l.title }
        }
        last = (read.pid, title, now)
        return title
    }
}
