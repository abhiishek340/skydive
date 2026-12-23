import Darwin
import Foundation
import SkyDiveCore

/// Starts the local brain when nothing listens on the brain port, and stops it
/// when the app quits. Keys go down the child's stdin after the session token
/// (S-10: never its environment, arguments, files, logs or the WebSocket), then
/// the never-touch apps (P-31: never its arguments). Keys are read from the
/// Keychain only when this class starts or checks its own brain: a brain
/// someone else runs never gets them. Output goes to
/// ~/Library/Logs/SkyDive/brain.log. The child exits when the app goes away
/// (its stdin closes), so a crash never leaves a brain with stale keys behind.
public final class BrainProcess {
    public enum Outcome: Equatable {
        case alreadyRunning  // someone else's brain answered; we use it as is
        case started
        case failed(String)  // plain words for the UI
    }

    public private(set) var process: Process?
    public private(set) var spec: String?
    public private(set) var args: [String] = []
    /// The command of the brain this object started last (nil before the first start).
    public private(set) var lastCommand: BrainLaunch.Command?
    private(set) var keysPrint: Int?
    /// The stdin settings line (never-touch apps) our brain was started with.
    public private(set) var settings: String?
    private var stdinPipe: Pipe?
    private let tokenLock = NSLock()
    private var _token: String?
    /// The session token of the brain this object started and still runs
    /// (SessionAuth), or nil. Any thread.
    public var token: String? {
        tokenLock.lock()
        defer { tokenLock.unlock() }
        return _token
    }
    /// The process the token belongs to, under the same lock: a brain that
    /// exits on its own clears its own token, never a newer brain's.
    private var tokenPID: Int32 = 0
    private func setToken(_ t: String?, pid: Int32 = 0) {
        tokenLock.lock()
        _token = t
        tokenPID = t == nil ? 0 : pid
        tokenLock.unlock()
    }
    private func clearToken(ofPID pid: Int32) {
        tokenLock.lock()
        if tokenPID == pid { _token = nil; tokenPID = 0 }
        tokenLock.unlock()
    }
    public var startTimeout: TimeInterval = 25
    /// Overrides for tests; the app uses the defaults.
    public var install: BrainLaunch.Install? = BrainProcess.readInstall()
    public var bundlePath = Bundle.main.bundlePath
    public var logURL = BrainProcess.defaultLogURL
    public var baseEnvironment = ProcessInfo.processInfo.environment
    let queue = DispatchQueue(label: "ai.skydive.brain")

    public static var defaultLogURL: URL {
        let dir = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Logs/SkyDive")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("brain.log")
    }

    /// ~/Library/Application Support/SkyDive/brain.json, written by `make app`.
    public static var installURL: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("SkyDive/brain.json")
    }

    /// The recorded install, or nil when missing, unreadable, or writable by
    /// another user (it names the interpreter the app runs: S-08).
    public static func readInstall(at url: URL = installURL, safeItem: (String) -> Bool = { ChatGPTPlan.safeItem($0) })
        -> BrainLaunch.Install?
    {
        guard safeItem(url.path), safeItem(url.deletingLastPathComponent().path),
              let d = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(BrainLaunch.Install.self, from: d)
    }

    public static var uvCandidates: [String] {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return [home + "/.local/bin/uv", "/opt/homebrew/bin/uv", "/usr/local/bin/uv", home + "/.cargo/bin/uv"]
    }

    /// A `skydive` subcommand run with the installed brain's Python.
    public static func tool(_ arguments: [String]) throws -> BrainLaunch.Command {
        try BrainLaunch.tool(install: readInstall(), bundlePath: Bundle.main.bundlePath, uvCandidates: uvCandidates,
                             arguments: arguments, exists: { FileManager.default.fileExists(atPath: $0) })
    }

    public init() {}

    public var running: Bool { process?.isRunning == true }

    /// True when something accepts TCP connections on host:port.
    public static func listening(host: String, port: Int) -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        addr.sin_addr.s_addr = inet_addr(host == "::1" ? "127.0.0.1" : host)
        let r = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        return r == 0
    }

    /// Make sure a brain answers at `brainURL`. Starts one with `providerSpec`
    /// when the URL is local and nothing listens; restarts our own child when
    /// the spec or a key changed. `keys` (the Keychain read) is called only for
    /// a brain this object starts or already owns. Calls `done` on the main queue.
    /// `arguments`: extra `serve` flags (voice settings); `settingsLine`: the
    /// never-touch apps for stdin (`BrainTuning.settingsLine`). A change in
    /// either restarts our child too.
    public func ensure(brainURL: String, providerSpec: String, arguments: [String] = [],
                       settingsLine: String = BrainTuning.emptySettingsLine,
                       keys: @escaping () -> [String: String], done: @escaping (Outcome) -> Void) {
        guard let ep = BrainLaunch.localEndpoint(brainURL) else {
            DispatchQueue.main.async { done(.alreadyRunning) }  // remote brain: not ours to start
            return
        }
        queue.async { [self] in
            var current: [String: String]?
            if running {
                let k = keys()
                current = k
                if spec != providerSpec || args != arguments || settings != settingsLine
                    || keysPrint != BrainLaunch.fingerprint(k) { stopNow() }
            }
            if Self.listening(host: ep.host, port: ep.port) {
                let mine = running
                DispatchQueue.main.async { done(mine ? .started : .alreadyRunning) }
                return
            }
            let outcome = start(host: ep.host, port: ep.port, providerSpec: providerSpec, arguments: arguments,
                                settingsLine: settingsLine, keys: current ?? keys())
            DispatchQueue.main.async { done(outcome) }
        }
    }

    func start(host: String, port: Int, providerSpec: String, arguments: [String] = [],
               settingsLine: String = BrainTuning.emptySettingsLine, keys: [String: String]) -> Outcome {
        let cmd: BrainLaunch.Command
        do {
            cmd = try BrainLaunch.command(
                install: install ?? Self.readInstall(), bundlePath: bundlePath, uvCandidates: Self.uvCandidates,
                host: host, port: port, providerSpec: providerSpec, extraArguments: arguments,
                exists: { FileManager.default.fileExists(atPath: $0) })
        } catch {
            return .failed(BrainLaunch.notInstalledMessage)
        }
        lastCommand = cmd
        let p = Process()
        p.executableURL = URL(fileURLWithPath: cmd.executable)
        p.arguments = cmd.arguments
        var env = BrainLaunch.childEnvironment(base: baseEnvironment, keys: keys)
        // This run's session token goes down the stdin pipe as its first line,
        // never in arguments or the environment (engine/skydive/gateway/auth.py).
        env["SKYDIVE_SESSION_TOKEN_STDIN"] = "1"
        p.environment = env
        let token = SessionAuth.newToken()
        let log = logURL
        // Owner-only log (0600): it never holds keys, but it holds what the brain said.
        FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
        if let h = try? FileHandle(forWritingTo: log) {
            p.standardOutput = h
            p.standardError = h
        }
        let pipe = Pipe()  // we keep the write end; it closes when this app exits
        p.standardInput = pipe
        // Our brain may exit on its own: its token must not outlive it, or the
        // next session would send it to whatever answers on the port next.
        p.terminationHandler = { [weak self] ended in
            self?.clearToken(ofPID: ended.processIdentifier)
        }
        do {
            try p.run()
        } catch {
            return .failed("Couldn't start the brain (\(cmd.executable)): \(error.localizedDescription)")
        }
        // A brain that already exited (a bad interpreter, an import error) is
        // reported by the wait below; the write must not end this app.
        Self.sendToken(token, keysLine: BrainLaunch.keysLine(keys), settingsLine: settingsLine,
                       to: pipe.fileHandleForWriting)
        setToken(token, pid: p.processIdentifier)
        process = p
        spec = providerSpec
        args = arguments
        settings = settingsLine
        keysPrint = BrainLaunch.fingerprint(keys)
        stdinPipe = pipe
        let deadline = Date().addingTimeInterval(startTimeout)
        while Date() < deadline {
            if Self.listening(host: host, port: port) { return .started }
            if !p.isRunning { break }
            Thread.sleep(forTimeInterval: 0.2)
        }
        let tail = BrainLaunch.redact(logTail(), secrets: Array(keys.values))
        stopNow()
        return .failed(BrainLaunch.explain(logTail: tail, port: port, bundled: cmd.bundled))
    }

    /// Write the session token line to the brain's stdin. Returns false when
    /// the brain is gone already. Without F_SETNOSIGPIPE a write to a pipe
    /// nobody reads raises SIGPIPE, which ends this whole process (it ended
    /// the test runner when `/usr/bin/false` exited before the write).
    /// `keysLine`, when given, follows the token as the second line (S-10),
    /// and `settingsLine` follows the keys as the third (P-31; only with keys).
    @discardableResult
    static func sendToken(_ token: String, keysLine: String? = nil, settingsLine: String? = nil,
                          to handle: FileHandle) -> Bool {
        _ = fcntl(handle.fileDescriptor, F_SETNOSIGPIPE, 1)
        var text = token + "\n"
        if let keysLine {
            text += keysLine + "\n" + (settingsLine.map { $0 + "\n" } ?? "")
        }
        do {
            try handle.write(contentsOf: Data(text.utf8))
            return true
        } catch {
            return false
        }
    }

    /// The app went away without quitting cleanly (tests only): close the
    /// brain's stdin as a crash would, and forget the child.
    func simulateAppExit() {
        try? stdinPipe?.fileHandleForWriting.close()
        stdinPipe = nil
    }

    func logTail(bytes: Int = 4000) -> String {
        guard let d = try? Data(contentsOf: logURL) else { return "" }
        return String(decoding: d.suffix(bytes), as: UTF8.self)
    }

    func stopNow() {
        guard let p = process else { return }
        if p.isRunning {
            p.terminate()
            let deadline = Date().addingTimeInterval(3)
            while p.isRunning, Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
            if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        }
        try? stdinPipe?.fileHandleForWriting.close()
        stdinPipe = nil
        process = nil
        setToken(nil)
        spec = nil
        args = []
        settings = nil
        keysPrint = nil
    }

    /// Stop the brain we started (no-op for a brain someone else runs).
    public func stop() { queue.sync { stopNow() } }
}
