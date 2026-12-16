import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// The client streams nothing to, and acts on nothing from, a brain that has not
/// proved it knows the session token (S-03). Offline: no socket, no capture.
@Suite struct SessionHandshakeTests {
    let token = SessionAuth.newToken()

    func session(token: String?) -> (ClientSession, Box) {
        var cfg = SessionConfig()
        cfg.sessionToken = token
        cfg.captureEnabled = false
        cfg.mode = .dryRun
        let s = ClientSession(config: cfg)
        let box = Box()
        s.connection.sentTap = { box.sent.append($0) }
        s.events.connected = { _ in box.connected += 1 }
        s.events.disconnected = { box.disconnected.append($0) }
        s.events.label = { box.labels.append($0.label) }
        return (s, box)
    }

    final class Box {
        var sent: [Envelope] = []
        var connected = 0
        var disconnected: [String] = []
        var labels: [String] = []
    }

    func created(proof: String?) -> Envelope {
        var data: [String: JSONValue] = ["session": .string("s1"), "brain": .string("freefall/0.2")]
        if let proof { data["auth"] = .object(["proof": .string(proof)]) }
        return Envelope(type: EventType.sessionCreated, ts: 0, data: .object(data))
    }

    @Test func sessionCreateCarriesAValidClaimAndNothingElseGoesOut() throws {
        let (s, box) = session(token: token)
        s.opened()
        let create = try #require(box.sent.first)
        #expect(create.type == EventType.sessionCreate)
        let nonce = try #require(create.data["auth"]?["nonce"]?.string)
        let proof = try #require(create.data["auth"]?["proof"]?.string)
        #expect(proof == SessionAuth.proof(token: token, role: .client, nonce: nonce))
        s.sendText("summarize this page")  // typed before the brain proved itself
        #expect(box.sent.map(\.type) == [EventType.sessionCreate])
        #expect(s.stateTimer == nil)  // no client state either
    }

    @Test func commandsFromAnUnprovenBrainAreIgnored() {
        let (s, box) = session(token: token)
        s.opened()
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: .object(["label": .string("Working")])))
        #expect(box.labels.isEmpty)
        #expect(box.connected == 0)
    }

    @Test func theRightProofOpensTheSession() throws {
        let (s, box) = session(token: token)
        s.opened()
        let nonce = try #require(box.sent.first?.data["auth"]?["nonce"]?.string)
        s.handle(created(proof: SessionAuth.proof(token: token, role: .brain, nonce: nonce)))
        #expect(box.connected == 1 && box.disconnected.isEmpty && s.sessionID == "s1")
        s.sendText("summarize this page")
        #expect(box.sent.map(\.type) == [EventType.sessionCreate, EventType.inputTextAppend])
        s.close()
    }

    @Test(arguments: [nil, "00", String(repeating: "0", count: 64), "reflected"])
    func aWrongOrMissingProofClosesWithoutSendingAnything(_ proof: String?) throws {
        let (s, box) = session(token: token)
        s.opened()
        let nonce = try #require(box.sent.first?.data["auth"]?["nonce"]?.string)
        let given = proof == "reflected" ? SessionAuth.proof(token: token, role: .client, nonce: nonce) : proof
        s.handle(created(proof: given))
        #expect(box.connected == 0)
        #expect(box.disconnected == [ClientSession.unverifiedBrain])
        s.sendText("summarize this page")
        #expect(box.sent.map(\.type) == [EventType.sessionCreate])
    }

    @Test func withoutATokenTheSessionWorksAsBefore() {
        let (s, box) = session(token: nil)
        s.opened()
        #expect(box.sent.first?.data["auth"] == nil)
        s.handle(created(proof: nil))
        #expect(box.connected == 1 && box.disconnected.isEmpty)
        s.close()
    }
}
