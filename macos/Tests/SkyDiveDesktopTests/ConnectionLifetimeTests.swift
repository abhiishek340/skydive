import Foundation
import Testing
@testable import SkyDiveDesktop

/// B-M3: a closed connection lets go of its URLSession, and the session of
/// the connection. Offline: the port refuses, nothing is sent anywhere.
// Serialized, the ClientSession test first: right after a hundred refused
// sockets, the next one's session waited ~10 s for its handshake to time out.
@Suite(.serialized) struct ConnectionLifetimeTests {
    /// Nothing listens on the discard port on a test machine: the socket
    /// fails at once, which is the usual reconnect after a lost brain.
    static let nowhere = URL(string: "ws://127.0.0.1:9/v1/session")!

    final class Weak {
        weak var connection: BrainConnection?
        weak var session: URLSession?
    }

    /// How many are still alive once all are gone, or after 15 s. A closed
    /// session can wait a few seconds for its closing handshake first.
    func released(_ refs: [Weak]) async throws -> Int {
        for _ in 0..<1500 {
            let left = refs.filter { $0.connection != nil || $0.session != nil }.count
            if left == 0 { return 0 }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        return refs.filter { $0.connection != nil || $0.session != nil }.count
    }

    @Test func aClosedClientSessionLetsGoOfItsConnection() async throws {
        let ref = Weak()
        autoreleasepool {
            var config = SessionConfig()
            config.brainURL = Self.nowhere
            config.captureEnabled = false
            let s = ClientSession(config: config)
            s.connection.connect()
            ref.connection = s.connection
            ref.session = s.connection.session
            s.close()
        }
        #expect(try await released([ref]) == 0)
    }

    @Test func noConnectionOrSessionOutlivesAHundredReconnects() async throws {
        var refs = [Weak]()
        for _ in 0..<100 {
            let ref = Weak()
            autoreleasepool {
                let c = BrainConnection(url: Self.nowhere)
                c.connect()
                ref.connection = c
                ref.session = c.session
                #expect(c.session != nil)
                c.close()
                #expect(c.session == nil)
            }
            refs.append(ref)
        }
        #expect(try await released(refs) == 0)
    }

    @Test func aConnectionThatNeverConnectedMakesNoSession() {
        let c = BrainConnection(url: Self.nowhere)
        c.close()
        #expect(c.session == nil)
    }
}
