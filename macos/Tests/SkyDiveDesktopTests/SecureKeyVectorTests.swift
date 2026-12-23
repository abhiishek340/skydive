import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// spec/secure-key-vectors.json: which lines put text into the focused field
/// (S-16), so that the client checks for a password field right before it
/// types. engine/tests/policy/test_secure_key_vectors.py (the brain's gate)
/// and native/core/tests/secure_key_vectors.rs (the Windows and Linux
/// clients) read the same file.
@Suite struct SecureKeyVectorTests {
    static func cases() throws -> [[String: Any]] {
        var dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<6 {
            let candidate = dir.appendingPathComponent("spec/secure-key-vectors.json")
            if FileManager.default.fileExists(atPath: candidate.path) {
                let doc = try JSONSerialization.jsonObject(with: Data(contentsOf: candidate)) as? [String: Any]
                return doc?["cases"] as? [[String: Any]] ?? []
            }
            dir = dir.deletingLastPathComponent()
        }
        throw CocoaError(.fileNoSuchFile)
    }

    @Test func entersTextAgreesWithTheBrainAndTheRustClients() throws {
        let cases = try Self.cases()
        #expect(cases.count > 50)
        var failures: [String] = []
        for c in cases {
            let line = c["line"] as? String ?? ""
            var held = HeldState()
            held.keys = c["held"] as? [String] ?? []
            let want = c["enters"] as? Bool ?? false
            guard let cmd = CommandParser.parse(line)?.command else {
                failures.append("\(line.debugDescription): does not parse")
                continue
            }
            if Executor.entersText(cmd, held: held) != want {
                failures.append("\(line.debugDescription) held \(held.keys): want \(want)")
            }
        }
        #expect(failures.isEmpty, "\(failures.joined(separator: "\n"))")
    }
}
