import Darwin
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// Starting the local brain the way SkyDive.app does. The live tests need the
/// repo's .venv (`make app` or `tools/install/source-install.sh --brain`) and are skipped
/// without it. They bind 127.0.0.1 only and use the scripted demo model or a
/// synthetic key with no network call.
@Suite(.serialized) struct BrainProcessTests {
    static let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent().path
    static let venvPython = root + "/.venv/bin/python"
    static var hasVenv: Bool { FileManager.default.isExecutableFile(atPath: venvPython) }
    static let syntheticKey = "sk-or-v1-synthetic-\(UUID().uuidString)"

    func scratchLog(_ name: String) -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent("skydive-test-\(name)-\(UUID().uuidString).log")
    }

    /// A fresh data folder for one test brain: its audit log, cost ledger and
    /// session token never land in the user's ~/.skydive.
    static func scratchDataDir() -> String {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-test-data-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.path
    }

    func freePort() -> Int {
        for _ in 0..<20 {
            let p = Int.random(in: 20000...40000)
            if !BrainProcess.listening(host: "127.0.0.1", port: p) { return p }
        }
        return 28765
    }

    /// A brain like the app's, with no key in its inherited environment, so
    /// the only way a key can reach the child is the `keys` we hand it.
    func repoBrain(_ name: String) -> BrainProcess {
        let b = BrainProcess()
        b.install = BrainLaunch.Install(python: Self.venvPython, root: Self.root)
        b.logURL = scratchLog(name)
        b.baseEnvironment = ProcessInfo.processInfo.environment.filter { !$0.key.hasSuffix("_API_KEY") }
        b.baseEnvironment["SKYDIVE_DATA_DIR"] = Self.scratchDataDir()
        // The engine of this checkout, not the one the venv was installed
        // from (a git worktree shares the main checkout's .venv).
        b.baseEnvironment["PYTHONPATH"] = Self.root + "/engine"
        return b
    }

    /// `ensure` calls back on the main queue; wait for it from any thread.
    func ensure(_ b: BrainProcess, url: String, spec: String, keys: @escaping () -> [String: String]) -> BrainProcess.Outcome {
        let lock = NSLock()
        var out: BrainProcess.Outcome?
        b.ensure(brainURL: url, providerSpec: spec, keys: keys) { o in lock.withLock { out = o } }
        let deadline = Date().addingTimeInterval(30)
        while lock.withLock({ out }) == nil, Date() < deadline {
            if Thread.isMainThread { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) } else { Thread.sleep(forTimeInterval: 0.02) }
        }
        return lock.withLock { out } ?? .failed("timeout")
    }

    func ensure(_ b: BrainProcess, port: Int, spec: String, keys: @escaping () -> [String: String]) -> BrainProcess.Outcome {
        ensure(b, url: "ws://127.0.0.1:\(port)/v1/session", spec: spec, keys: keys)
    }

    /// argv of a running process (KERN_PROCARGS2), what `ps` shows.
    func arguments(of pid: pid_t) -> [String] {
        var mib = [CTL_KERN, KERN_PROCARGS2, pid]
        var size = 0
        guard sysctl(&mib, 3, nil, &size, nil, 0) == 0 else { return [] }
        var buf = [UInt8](repeating: 0, count: size)
        guard sysctl(&mib, 3, &buf, &size, nil, 0) == 0, size > 4 else { return [] }
        let argc = Int(buf.withUnsafeBytes { $0.load(as: Int32.self) })
        let parts = buf[4..<size].split(separator: 0, omittingEmptySubsequences: true).map { String(decoding: $0, as: UTF8.self) }
        return Array(parts.dropFirst().prefix(argc))  // drop the exec path
    }

    /// A TCP listener standing in for a brain someone else started.
    func foreignListener(port: Int) -> Int32 {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        _ = withUnsafePointer(to: &addr) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } }
        listen(fd, 4)
        return fd
    }

    @Test func notInstalledSaysWhatToRun() {
        let b = BrainProcess()
        b.install = BrainLaunch.Install(python: "/nonexistent/python", root: "/nonexistent")
        b.bundlePath = "/nonexistent/app/build/SkyDive.app"
        b.logURL = scratchLog("missing")
        #expect(b.start(host: "127.0.0.1", port: freePort(), providerSpec: "fake:demo", keys: [:])
            == .failed(BrainLaunch.notInstalledMessage))
        #expect(!b.running)
    }

    @Test func brainThatExitsIsExplained() {
        let b = BrainProcess()
        b.install = BrainLaunch.Install(python: "/usr/bin/false")
        b.bundlePath = "/nonexistent/app/build/SkyDive.app"
        b.logURL = scratchLog("exits")
        b.startTimeout = 5
        guard case .failed(let why) = b.start(host: "127.0.0.1", port: freePort(), providerSpec: "fake:demo", keys: [:]) else {
            Issue.record("expected a failure")
            return
        }
        #expect(why.contains("brain.log") || why.hasPrefix("The brain stopped"))
        #expect(!b.running)
    }

    @Test func aTokenForABrainThatAlreadyExitedDoesNotEndTheApp() throws {
        // The reader is gone, as when the brain exits before reading stdin.
        // Before the fix this write raised SIGPIPE and killed the test runner.
        let pipe = Pipe()
        try pipe.fileHandleForReading.close()
        #expect(!BrainProcess.sendToken("t0k3n", to: pipe.fileHandleForWriting))
        let open = Pipe()
        #expect(BrainProcess.sendToken("t0k3n", to: open.fileHandleForWriting))
        #expect(open.fileHandleForReading.availableData == Data("t0k3n\n".utf8))
    }

    /// The order the brain reads (engine/skydive/interfaces/commands/serve.py):
    /// the token, the keys, then the settings (never-touch apps, P-31).
    @Test func theSettingsLineFollowsTheKeys() {
        let p = Pipe()
        let settings = BrainTuning(neverTouch: ["1Password"]).settingsLine
        #expect(BrainProcess.sendToken("t0k3n", keysLine: "{}", settingsLine: settings, to: p.fileHandleForWriting))
        #expect(p.fileHandleForReading.availableData == Data("t0k3n\n{}\n{\"never_touch\":[\"1Password\"]}\n".utf8))
        let noKeys = Pipe()  // no keys line, no settings line: the brain would read them as keys
        #expect(BrainProcess.sendToken("t0k3n", settingsLine: settings, to: noKeys.fileHandleForWriting))
        #expect(noKeys.fileHandleForReading.availableData == Data("t0k3n\n".utf8))
    }

    /// A stand-in brain: `python -m skydive.interfaces.cli serve --port N`
    /// answers one connection on N, then exits on its own.
    static let python3 = "/usr/bin/python3"
    static var hasPython3: Bool { FileManager.default.isExecutableFile(atPath: python3) }

    @Test(.enabled(if: BrainProcessTests.hasPython3)) func theTokenEndsWithABrainThatExitsOnItsOwn() throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent("skydive-fake-brain-\(UUID().uuidString)")
        defer { try? fm.removeItem(at: dir) }
        try fm.createDirectory(at: dir.appendingPathComponent("skydive/interfaces"), withIntermediateDirectories: true)
        for f in ["skydive/__init__.py", "skydive/interfaces/__init__.py"] {
            try "".write(to: dir.appendingPathComponent(f), atomically: true, encoding: .utf8)
        }
        try """
        import socket, sys
        port = int(sys.argv[sys.argv.index("--port") + 1])
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen(1)
        s.settimeout(20)
        conn, _ = s.accept()
        conn.close()
        """.write(to: dir.appendingPathComponent("skydive/interfaces/cli.py"), atomically: true, encoding: .utf8)
        let b = BrainProcess()
        b.install = BrainLaunch.Install(python: Self.python3)
        b.bundlePath = "/nonexistent/app/build/SkyDive.app"
        b.logURL = scratchLog("exits-later")
        b.baseEnvironment = ProcessInfo.processInfo.environment.filter { !$0.key.hasSuffix("_API_KEY") }
        b.baseEnvironment["PYTHONPATH"] = dir.path
        b.startTimeout = 15
        guard b.start(host: "127.0.0.1", port: freePort(), providerSpec: "fake:demo", keys: [:]) == .started else {
            Issue.record("the stand-in brain did not start: \(b.logTail())")
            return
        }
        // Our readiness probe was its one connection: it exits now, by itself.
        let deadline = Date().addingTimeInterval(10)
        while (b.running || b.token != nil), Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        #expect(!b.running)
        #expect(b.token == nil)
        b.stop()
    }

    @Test func userRunBrainGetsNoKeys() {
        let b = BrainProcess()
        b.logURL = scratchLog("foreign")
        let port = freePort()
        let fd = foreignListener(port: port)
        defer { close(fd) }
        var asked = false
        #expect(ensure(b, port: port, spec: "openrouter:x/y", keys: { asked = true; return ["OPENROUTER_API_KEY": Self.syntheticKey] })
            == .alreadyRunning)
        #expect(!asked, "the Keychain must not even be read for a brain we did not start")
        #expect(!b.running && b.process == nil)
        // A remote brain: same.
        #expect(ensure(b, url: "wss://brain.example.com/v1/session", spec: "openrouter:x/y",
                       keys: { asked = true; return [:] }) == .alreadyRunning)
        #expect(!asked && b.process == nil)
    }

    @Test(.enabled(if: BrainProcessTests.hasVenv)) func startsTheRepoBrainAndStopsIt() {
        let b = repoBrain("live")
        let port = freePort()
        let out = b.start(host: "127.0.0.1", port: port, providerSpec: "fake:demo", keys: ["OPENAI_API_KEY": ""])
        #expect(out == .started, "log: \(b.logTail())")
        #expect(b.running && b.spec == "fake:demo")
        #expect(BrainProcess.listening(host: "127.0.0.1", port: port))
        #expect(b.logTail().contains("provider=fake:demo"))
        b.stop()
        #expect(!b.running)
        Thread.sleep(forTimeInterval: 0.3)
        #expect(!BrainProcess.listening(host: "127.0.0.1", port: port))
    }

    @Test(.enabled(if: BrainProcessTests.hasVenv)) func keychainKeyReachesTheChildOnly() throws {
        let b = repoBrain("key")
        let port = freePort()
        // The injected reader stands in for the Keychain.
        let reader: (String) -> String? = { $0 == "OPENROUTER_API_KEY" ? Self.syntheticKey : nil }
        let accounts = BrainLaunch.brainKeyAccounts(provider: "OpenRouter", liveProvider: LiveProviders.appDefault)
        let out = ensure(b, port: port, spec: "openrouter:google/gemini-3.1-flash-lite",
                         keys: { KeychainStore.keys(for: accounts, read: reader) })
        #expect(out == .started, "log: \(b.logTail())")
        let pid = try #require(b.process?.processIdentifier)
        // The brain got the key on stdin and says so by name.
        let log = b.logTail()
        #expect(log.contains("uses OPENROUTER_API_KEY, from SkyDive.app (Keychain)"), "log: \(log)")
        // Never in the log, never in ps-visible arguments.
        #expect(!log.contains(Self.syntheticKey))
        let argv = arguments(of: pid)
        #expect(argv.contains("serve") && !argv.joined(separator: " ").contains(Self.syntheticKey), "argv: \(argv)")
        // S-10: nor in the environment the OS shows other processes (ps eww).
        let ps = Process()
        ps.executableURL = URL(fileURLWithPath: "/bin/ps")
        ps.arguments = ["eww", "-p", String(pid)]
        let psOut = Pipe()
        ps.standardOutput = psOut
        try ps.run()
        ps.waitUntilExit()
        let shown = String(decoding: psOut.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        #expect(shown.contains("SKYDIVE_KEYS_STDIN=1"), "ps shows the environment: \(shown.prefix(200))")
        #expect(!shown.contains(Self.syntheticKey))
        let attrs = try FileManager.default.attributesOfItem(atPath: b.logURL.path)
        #expect((attrs[.posixPermissions] as? Int) == 0o600)
        b.stop()
    }

    /// P-31: the never-touch apps reach our brain on stdin, never in the
    /// arguments every process of this user can read (`ps`); a change
    /// restarts it.
    @Test(.enabled(if: BrainProcessTests.hasVenv)) func neverTouchAppsReachTheBrainButNotItsArguments() throws {
        let b = repoBrain("never-touch")
        let port = freePort()
        let url = "ws://127.0.0.1:\(port)/v1/session"
        let secret = "Private Bank \(UUID().uuidString.prefix(8))"
        func go(_ t: BrainTuning) -> BrainProcess.Outcome {
            let lock = NSLock()
            var out: BrainProcess.Outcome?
            b.ensure(brainURL: url, providerSpec: "fake:demo", arguments: t.serveArguments, settingsLine: t.settingsLine,
                     keys: { [:] }) { o in lock.withLock { out = o } }
            let deadline = Date().addingTimeInterval(30)
            while lock.withLock({ out }) == nil, Date() < deadline {
                if Thread.isMainThread { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) } else { Thread.sleep(forTimeInterval: 0.02) }
            }
            return lock.withLock { out } ?? .failed("timeout")
        }
        #expect(go(BrainTuning(neverTouch: [secret, "1Password"])) == .started, "log: \(b.logTail())")
        let first = try #require(b.process?.processIdentifier)
        let argv = arguments(of: first).joined(separator: " ")
        #expect(argv.contains("serve") && !argv.contains("--never-touch") && !argv.contains(secret), "argv: \(argv)")
        let log = b.logTail()
        #expect(log.contains("(2 from SkyDive.app)") && !log.contains(secret), "log: \(log)")
        #expect(go(BrainTuning(neverTouch: [secret, "1Password"])) == .started)
        #expect(b.process?.processIdentifier == first, "same list, same brain")
        #expect(go(BrainTuning(neverTouch: [secret])) == .started)
        #expect(b.process?.processIdentifier != first, "a never-touch change restarts the brain")
        b.stop()
    }

    @Test(.enabled(if: BrainProcessTests.hasVenv)) func changedKeyRestartsOurBrain() throws {
        let b = repoBrain("restart")
        let port = freePort()
        var key = "sk-or-v1-first-\(UUID().uuidString)"
        #expect(ensure(b, port: port, spec: "fake:demo", keys: { ["OPENROUTER_API_KEY": key] }) == .started)
        let first = try #require(b.process?.processIdentifier)
        #expect(ensure(b, port: port, spec: "fake:demo", keys: { ["OPENROUTER_API_KEY": key] }) == .started)
        #expect(b.process?.processIdentifier == first, "same key, same brain")
        key = "sk-or-v1-second-\(UUID().uuidString)"
        #expect(ensure(b, port: port, spec: "fake:demo", keys: { ["OPENROUTER_API_KEY": key] }) == .started)
        #expect(b.process?.processIdentifier != first, "a new key restarts the brain")
        b.stop()
    }

    @Test(.enabled(if: BrainProcessTests.hasVenv)) func voiceSettingsReachTheBrainAndRestartIt() throws {
        let b = repoBrain("voice")
        let port = freePort()
        let url = "ws://127.0.0.1:\(port)/v1/session"
        func go(_ v: BrainLaunch.Voice) -> BrainProcess.Outcome {
            let lock = NSLock()
            var out: BrainProcess.Outcome?
            b.ensure(brainURL: url, providerSpec: "fake:demo", arguments: v.serveArguments, keys: { [:] }) { o in
                lock.withLock { out = o }
            }
            let deadline = Date().addingTimeInterval(30)
            while lock.withLock({ out }) == nil, Date() < deadline {
                if Thread.isMainThread { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) } else { Thread.sleep(forTimeInterval: 0.02) }
            }
            return lock.withLock { out } ?? .failed("timeout")
        }
        #expect(go(BrainLaunch.Voice(local: true, language: "es")) == .started, "log: \(b.logTail())")
        let first = try #require(b.process?.processIdentifier)
        let argv = arguments(of: first)
        #expect(Array(argv.suffix(4)) == ["--stt", "whisper-local", "--stt-language", "es"], "argv: \(argv)")
        let log = b.logTail()
        #expect(log.contains("audio stays on this Mac") && log.contains("Spanish"), "log: \(log)")
        #expect(go(BrainLaunch.Voice(local: true, language: "es")) == .started)
        #expect(b.process?.processIdentifier == first, "same settings, same brain")
        #expect(go(BrainLaunch.Voice(local: false, language: "es")) == .started)
        #expect(b.process?.processIdentifier != first, "a voice change restarts the brain")
        #expect(b.args == ["--stt-language", "es"])
        b.stop()
    }

    /// P-25: Settings > Privacy "Keep before and after pictures with
    /// receipts" reaches our brain as a serve flag, and a change restarts it.
    @Test(.enabled(if: BrainProcessTests.hasVenv)) func receiptPicturesReachTheBrainAndRestartIt() throws {
        let b = repoBrain("receipt-pictures")
        let port = freePort()
        let url = "ws://127.0.0.1:\(port)/v1/session"
        func go(_ on: Bool) -> BrainProcess.Outcome {
            let lock = NSLock()
            var out: BrainProcess.Outcome?
            b.ensure(brainURL: url, providerSpec: "fake:demo", arguments: [BrainTuning.receiptPicturesArgument(on)],
                     keys: { [:] }) { o in lock.withLock { out = o } }
            let deadline = Date().addingTimeInterval(30)
            while lock.withLock({ out }) == nil, Date() < deadline {
                if Thread.isMainThread { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) } else { Thread.sleep(forTimeInterval: 0.02) }
            }
            return lock.withLock { out } ?? .failed("timeout")
        }
        #expect(go(false) == .started, "log: \(b.logTail())")
        let first = try #require(b.process?.processIdentifier)
        #expect(arguments(of: first).last == "--receipt-pictures=off")
        #expect(!b.logTail().contains("receipt pictures: on"), "log: \(b.logTail())")
        #expect(go(false) == .started)
        #expect(b.process?.processIdentifier == first, "same setting, same brain")
        #expect(go(true) == .started)
        let second = try #require(b.process?.processIdentifier)
        #expect(second != first, "turning pictures on restarts the brain")
        #expect(arguments(of: second).last == "--receipt-pictures=on")
        let deadline = Date().addingTimeInterval(10)
        while !b.logTail().contains("receipt pictures: on"), Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        #expect(b.logTail().contains("receipt pictures: on"), "log: \(b.logTail())")
        b.stop()
    }

    @Test(.enabled(if: BrainProcessTests.hasVenv)) func brainExitsWhenTheAppGoesAway() throws {
        let b = repoBrain("orphan")
        let port = freePort()
        #expect(b.start(host: "127.0.0.1", port: port, providerSpec: "fake:demo", keys: [:]) == .started)
        let p = try #require(b.process)
        b.simulateAppExit()  // what a crash or force quit does to the pipe
        let deadline = Date().addingTimeInterval(5)
        while p.isRunning, Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        #expect(!p.isRunning, "an orphaned brain would keep stale keys and block the port")
        b.stop()
    }
}

/// Real Keychain round trip on a throwaway service. Opt in with
/// SKYDIVE_KEYCHAIN_TESTS=1 (it writes to the login Keychain, then deletes).
@Suite(.serialized) struct KeychainStoreTests {
    static var enabled: Bool { ProcessInfo.processInfo.environment["SKYDIVE_KEYCHAIN_TESTS"] == "1" }

    @Test(.enabled(if: KeychainStoreTests.enabled)) func roundTripOnATestService() {
        let saved = KeychainStore.service
        KeychainStore.service = "ai.skydive.test.\(UUID().uuidString)"
        defer { KeychainStore.service = saved }
        let account = "OPENROUTER_API_KEY"
        #expect(!KeychainStore.has(account: account))
        #expect(KeychainStore.save("sk-or-v1-synthetic-roundtrip", account: account))
        #expect(KeychainStore.has(account: account))
        #expect(KeychainStore.keys(for: [account, "OPENAI_API_KEY"]) == [account: "sk-or-v1-synthetic-roundtrip"])
        #expect(KeychainStore.delete(account: account))
        #expect(!KeychainStore.has(account: account))
    }

    @Test func keysSkipsMissingAndEmpty() {
        let read: (String) -> String? = { ["A": "x", "B": ""][$0] }
        #expect(KeychainStore.keys(for: ["A", "B", "C"], read: read) == ["A": "x"])
    }
}
