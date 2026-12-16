import CryptoKit
import Foundation

/// Session authentication with the brain (S-03; the brain side is
/// src/freefall/server/auth.py). Each brain run has one random token. The app
/// makes it for a brain it starts and writes it as the first line of the
/// brain's stdin; any brain also writes it to ~/.freefall/session-<port>.token
/// (owner-only) for clients the user runs.
///
/// session.create carries `auth: {nonce, proof}` with
/// proof = hex(HMAC-SHA256(token, "freefall-client:" + nonce)); session.created
/// answers `auth: {proof}` with hex(HMAC-SHA256(token, "freefall-brain:" + nonce)).
/// The client streams nothing until the brain's proof checks out, so a process
/// that took the port first never sees the screen, the microphone or AX text.
public enum SessionAuth {
    public enum Role: String, Sendable {
        case client = "freefall-client:"
        case brain = "freefall-brain:"
    }

    /// 32 random bytes as 64 lowercase hex characters.
    public static func newToken() -> String { hex(SymmetricKey(size: .bits256)) }

    /// 16 random bytes as 32 lowercase hex characters.
    public static func newNonce() -> String { hex(SymmetricKey(size: .bits128)) }

    public static func isValidToken(_ token: String) -> Bool {
        token.utf8.count == 64 && token.utf8.allSatisfy { (0x30...0x39).contains($0) || (0x61...0x66).contains($0) }
    }

    public static func proof(token: String, role: Role, nonce: String) -> String {
        let mac = HMAC<SHA256>.authenticationCode(for: Data((role.rawValue + nonce).utf8), using: SymmetricKey(data: Data(token.utf8)))
        return mac.map { String(format: "%02x", $0) }.joined()
    }

    /// Constant-time check of a proof from the other side.
    public static func verify(token: String, role: Role, nonce: String, proof: String) -> Bool {
        guard let given = bytes(fromHex: proof), given.count == SHA256.byteCount else { return false }
        return HMAC<SHA256>.isValidAuthenticationCode(given, authenticating: Data((role.rawValue + nonce).utf8),
                                                      using: SymmetricKey(data: Data(token.utf8)))
    }

    /// The claim for session.create.
    public static func claim(token: String, nonce: String) -> SessionAuthClaim {
        SessionAuthClaim(nonce: nonce, proof: proof(token: token, role: .client, nonce: nonce))
    }

    public static func tokenURL(port: Int, home: URL = FileManager.default.homeDirectoryForCurrentUser) -> URL {
        home.appendingPathComponent(".freefall", isDirectory: true).appendingPathComponent("session-\(port).token")
    }

    /// The token a brain on `port` published, or nil when the file is missing,
    /// a symlink, not owned by this user, readable by others, in a folder
    /// others can reach, or not a token.
    public static func readToken(port: Int, home: URL = FileManager.default.homeDirectoryForCurrentUser) -> String? {
        let url = tokenURL(port: port, home: home)
        var dir = stat()
        var file = stat()
        guard lstat(url.deletingLastPathComponent().path, &dir) == 0, (dir.st_mode & S_IFMT) == S_IFDIR,
              dir.st_uid == getuid(), dir.st_mode & 0o077 == 0,
              lstat(url.path, &file) == 0, (file.st_mode & S_IFMT) == S_IFREG,
              file.st_uid == getuid(), file.st_mode & 0o077 == 0,
              let data = try? Data(contentsOf: url), data.count <= 200
        else { return nil }
        let token = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        return isValidToken(token) ? token : nil
    }

    static func hex(_ key: SymmetricKey) -> String {
        key.withUnsafeBytes { raw in raw.map { String(format: "%02x", $0) }.joined() }
    }

    static func bytes(fromHex s: String) -> Data? {
        let u = Array(s.utf8)
        guard u.count % 2 == 0 else { return nil }
        var out = Data(capacity: u.count / 2)
        func v(_ c: UInt8) -> UInt8? {
            switch c {
            case 0x30...0x39: return c - 0x30
            case 0x61...0x66: return c - 0x61 + 10
            default: return nil
            }
        }
        var i = 0
        while i < u.count {
            guard let hi = v(u[i]), let lo = v(u[i + 1]) else { return nil }
            out.append(hi << 4 | lo)
            i += 2
        }
        return out
    }
}
