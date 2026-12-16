import Foundation
import Testing
@testable import FreefallCore

/// The client half of session authentication (S-03); tests/test_session_auth.py covers the brain.
@Suite struct SessionAuthTests {
    let token = String(repeating: "a", count: 64)
    let nonce = String(repeating: "0123456789abcdef", count: 2)

    @Test func proofsMatchThePythonBrain() {
        // Pinned in tests/test_session_auth.py (KNOWN_CLIENT, KNOWN_BRAIN).
        #expect(SessionAuth.proof(token: token, role: .client, nonce: nonce)
            == "30f478ba52030a5efd9e3fe007b253c6b39f4cc0db1573bb3a879190e20377ec")
        #expect(SessionAuth.proof(token: token, role: .brain, nonce: nonce)
            == "0503fe022b441acf1b61f39d59f57d8db35b40d05f5342234ccb8ffbc6e83bdc")
    }

    @Test func verifyAcceptsOnlyTheRightProofForTheRightRole() {
        let good = SessionAuth.proof(token: token, role: .brain, nonce: nonce)
        #expect(SessionAuth.verify(token: token, role: .brain, nonce: nonce, proof: good))
        #expect(!SessionAuth.verify(token: token, role: .client, nonce: nonce, proof: good))  // a reflected client proof
        #expect(!SessionAuth.verify(token: String(repeating: "b", count: 64), role: .brain, nonce: nonce, proof: good))
        #expect(!SessionAuth.verify(token: token, role: .brain, nonce: nonce + "00", proof: good))
        #expect(!SessionAuth.verify(token: token, role: .brain, nonce: nonce, proof: good.uppercased()))
        #expect(!SessionAuth.verify(token: token, role: .brain, nonce: nonce, proof: String(good.dropLast(2))))
        #expect(!SessionAuth.verify(token: token, role: .brain, nonce: nonce, proof: ""))
    }

    @Test func tokensAndNoncesAreFreshHex() {
        let a = SessionAuth.newToken(), b = SessionAuth.newToken()
        #expect(SessionAuth.isValidToken(a) && SessionAuth.isValidToken(b) && a != b)
        let n = SessionAuth.newNonce()
        #expect(n.count == 32 && n.allSatisfy { $0.isHexDigit && !$0.isUppercase })
        #expect(!SessionAuth.isValidToken(String(repeating: "A", count: 64)))
        #expect(!SessionAuth.isValidToken("abc"))
    }

    @Test func publishedTokenIsReadOnlyWhenPrivate() throws {
        let home = FileManager.default.temporaryDirectory.appendingPathComponent("sessionauth-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: home) }
        let dir = home.appendingPathComponent(".freefall")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let file = SessionAuth.tokenURL(port: 8765, home: home)
        #expect(SessionAuth.readToken(port: 8765, home: home) == nil)  // missing
        try Data((token + "\n").utf8).write(to: file)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
        #expect(SessionAuth.readToken(port: 8765, home: home) == token)
        try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: file.path)
        #expect(SessionAuth.readToken(port: 8765, home: home) == nil)  // readable by others
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: dir.path)
        #expect(SessionAuth.readToken(port: 8765, home: home) == nil)  // folder others can reach
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path)
        try Data("not a token\n".utf8).write(to: file)
        #expect(SessionAuth.readToken(port: 8765, home: home) == nil)
        try FileManager.default.removeItem(at: file)
        let real = dir.appendingPathComponent("real.token")
        try Data((token + "\n").utf8).write(to: real)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: real.path)
        try FileManager.default.createSymbolicLink(at: file, withDestinationURL: real)
        #expect(SessionAuth.readToken(port: 8765, home: home) == nil)  // symlink
    }

    @Test func sessionTokenChoice() {
        let local = "ws://127.0.0.1:8765/v1/session"
        #expect(BrainLaunch.sessionToken(url: local, started: "s", published: { _ in "p" }) == .token("s"))
        #expect(BrainLaunch.sessionToken(url: local, started: nil, published: { $0 == 8765 ? "p" : nil }) == .token("p"))
        if case .unverifiable(let why) = BrainLaunch.sessionToken(url: local, started: nil, published: { _ in nil }) {
            #expect(why.contains("8765") && why.contains("freefall serve"))
        } else {
            Issue.record("a local brain without a token must be unverifiable")
        }
        #expect(BrainLaunch.sessionToken(url: "wss://brain.example.com/v1/session", started: nil, published: { _ in nil }) == .remote)
    }
}
