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
    /// The socket of the current connect. Main queue only, like `isOpen`:
    /// URLSession reports on its own queue, and those reports hop to main
    /// before they change either (`closed`, `opened`).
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
    /// And outgoing media frames here.
    var mediaTap: ((MediaFrame) -> Void)?

    public func send(_ env: Envelope) {
        if let only = onlyEventTypes, !only.contains(env.type) { return }
        guard let text = try? env.encoded() else { return }
        sentEvents += 1
        sentTap?(env)
        let t = task
        t?.send(.string(text)) { [weak self] err in
            if let err, let t { self?.closed("send failed: \(err.localizedDescription)", task: t) }
        }
    }

    public func send(media: MediaFrame) {
        if onlyEventTypes != nil { return }
        sentFrames += 1
        mediaTap?(media)
        let t = task
        t?.send(.data(media.encoded())) { [weak self] err in
            if let err, let t { self?.closed("send failed: \(err.localizedDescription)", task: t) }
        }
    }

    /// Main queue: `connect`. Keeps receiving on that one socket.
    func receive() {
        guard let t = task else { return }
        receive(on: t)
    }

    /// Any queue: the next message on `t`, then the one after.
    private func receive(on t: URLSessionWebSocketTask) {
        t.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .failure(let e):
                // A brain that closes with a reason (never touch, auth) often
                // fails this receive before didCloseWith arrives, and only the
                // first report counts: keep the brain's reason, not the
                // socket error ("Socket is not connected").
                self.closed(Self.closeReport(code: t.closeCode, reason: t.closeReason) ?? e.localizedDescription, task: t)
            case .success(let msg):
                if case .string(let s) = msg, let env = try? Envelope.decode(s) {
                    DispatchQueue.main.async { self.onEvent?(env) }
                } else if case .data(let d) = msg, let m = try? MediaFrame.decode(d) {
                    DispatchQueue.main.async { self.onMedia?(m) }
                }
                self.receive(on: t)
            }
        }
    }

    /// Socket `t` ended. Any queue: the state changes on main, and only if
    /// `t` is still the current socket (a late report from a socket a
    /// reconnect replaced must not close the new one).
    func closed(_ why: String, task t: URLSessionWebSocketTask) {
        Self.onMain {
            guard self.task === t else { return }
            self.isOpen = false
            self.task = nil
            self.onClose?(why)
        }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocol: String?) {
        Self.onMain {
            guard self.task === webSocketTask else { return }
            self.isOpen = true
            self.onOpen?()
        }
    }

    /// Runs `body` on the main thread: now when already there, else next.
    static func onMain(_ body: @escaping () -> Void) {
        if Thread.isMainThread { body() } else { DispatchQueue.main.async(execute: body) }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                           didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?)
    {
        closed(Self.closeReport(code: closeCode, reason: reason) ?? "closed (\(closeCode.rawValue))", task: webSocketTask)
    }

    /// "closed (1008): never touch: ..." once the brain closed the socket,
    /// nil while it has not (code `.invalid`).
    static func closeReport(code: URLSessionWebSocketTask.CloseCode, reason: Data?) -> String? {
        guard code != .invalid else { return nil }
        let r = reason.map { String(decoding: $0, as: UTF8.self) } ?? ""
        return "closed (\(code.rawValue))\(r.isEmpty ? "" : ": " + r)"
    }
}
