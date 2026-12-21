import Foundation
import SkyDiveCore

/// One WebSocket to the brain (`/v1/session`). Text frames are JSON
/// envelopes, binary frames are media. Callbacks arrive on the main queue.
public final class BrainConnection: NSObject, URLSessionWebSocketDelegate {
    public let url: URL
    public var onEvent: ((Envelope) -> Void)?
    public var onMedia: ((MediaFrame) -> Void)?
    public var onOpen: (() -> Void)?
    public var onClose: ((String) -> Void)?
    var task: URLSessionWebSocketTask?
    /// Made by `connect` and invalidated by `close`. A URLSession keeps its
    /// delegate (this connection) until it is invalidated, so without that
    /// every reconnect kept the old connection and its session (B-M3).
    private(set) var session: URLSession?
    public private(set) var isOpen = false
    public private(set) var sentFrames = 0
    public private(set) var sentEvents = 0
    /// While set, only these event types go out and media is dropped: the
    /// session handshake runs before anything else reaches an unverified
    /// brain (SessionAuth). Main queue only, like the send methods.
    public var onlyEventTypes: Set<String>?

    public init(url: URL) { self.url = url }

    public func connect() {
        let s = session ?? URLSession(configuration: .ephemeral, delegate: self, delegateQueue: nil)
        session = s
        let t = s.webSocketTask(with: url)
        t.maximumMessageSize = 16 << 20
        task = t
        t.resume()
        receive()
    }

    public func close() {
        task?.cancel(with: .normalClosure, reason: nil)
        isOpen = false
        // Lets the closing handshake finish, then lets go of this connection.
        session?.finishTasksAndInvalidate()
        session = nil
    }

    /// Tests read outgoing events here (no socket needed).
    var sentTap: ((Envelope) -> Void)?

    public func send(_ env: Envelope) {
        if let only = onlyEventTypes, !only.contains(env.type) { return }
        guard let text = try? env.encoded() else { return }
        sentEvents += 1
        sentTap?(env)
        task?.send(.string(text)) { [weak self] err in
            if let err { self?.closed("send failed: \(err.localizedDescription)") }
        }
    }

    public func send(media: MediaFrame) {
        if onlyEventTypes != nil { return }
        sentFrames += 1
        task?.send(.data(media.encoded())) { [weak self] err in
            if let err { self?.closed("send failed: \(err.localizedDescription)") }
        }
    }

    func receive() {
        task?.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .failure(let e):
                self.closed(e.localizedDescription)
            case .success(let msg):
                if case .string(let s) = msg, let env = try? Envelope.decode(s) {
                    DispatchQueue.main.async { self.onEvent?(env) }
                } else if case .data(let d) = msg, let m = try? MediaFrame.decode(d) {
                    DispatchQueue.main.async { self.onMedia?(m) }
                }
                self.receive()
            }
        }
    }

    func closed(_ why: String) {
        guard isOpen || task != nil else { return }
        isOpen = false
        task = nil
        DispatchQueue.main.async { self.onClose?(why) }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocol: String?) {
        isOpen = true
        DispatchQueue.main.async { self.onOpen?() }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                           didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?)
    {
        let r = reason.map { String(decoding: $0, as: UTF8.self) } ?? ""
        closed("closed (\(closeCode.rawValue))\(r.isEmpty ? "" : ": " + r)")
    }
}
