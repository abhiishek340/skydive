import Foundation
import Testing
@testable import SkyDiveCore

/// The generated wire types (Protocol/Wire.swift, from tools/protocol/wire_types.py) against
/// spec/skydive-protocol.v1.json and the hand-written types in Protocol.swift (T12.2): every
/// brain example decodes into its generated type and encodes back to the same JSON, and every
/// field a hand-written type keeps holds the same value in the generated one.
@Suite struct WireTypesTests {
    /// Drops nulls and reads numbers (and integer strings, for task ids that Protocol.swift keeps
    /// as strings) as one comparable form.
    static func norm(_ value: Any) -> Any {
        switch value {
        case let o as [String: Any]:
            var out: [String: Any] = [:]
            for (k, v) in o where !(v is NSNull) { out[k] = norm(v) }
            return out
        case let a as [Any]:
            return a.map(norm)
        case let n as NSNumber where CFGetTypeID(n) == CFBooleanGetTypeID():
            return n.boolValue ? "true" : "false"
        case let n as NSNumber:
            return "\(n.doubleValue)"
        case let s as String:
            return Double(s).map { "\($0)" } ?? s
        default:
            return "\(value)"
        }
    }

    static func json<T: Encodable>(_ value: T) throws -> Any {
        try JSONSerialization.jsonObject(with: JSONEncoder().encode(value), options: .fragmentsAllowed)
    }

    /// Every leaf of `part` is in `whole` with the same value.
    static func contained(_ part: Any, _ whole: Any, _ path: String) -> String? {
        switch (part, whole) {
        case let (p as [String: Any], w as [String: Any]):
            for (k, v) in p {
                guard let sub = w[k] else { return "\(path).\(k): only the hand-written type has it" }
                if let problem = contained(v, sub, "\(path).\(k)") { return problem }
            }
            return nil
        case let (p as [Any], w as [Any]) where p.count == w.count:
            for (i, (a, b)) in zip(p, w).enumerated() {
                if let problem = contained(a, b, "\(path)[\(i)]") { return problem }
            }
            return nil
        case let (a as String, b as String) where a == b:
            return nil
        default:
            return "\(path): hand-written \(part) != generated \(whole)"
        }
    }

    static func generated(_ data: Wire.BrainData) throws -> Any {
        switch data {
        case .axQuery(let v): return try json(v)
        case .clockReport(let v): return try json(v)
        case .commandsCancel(let v): return try json(v)
        case .commandsEvent(let v): return try json(v)
        case .confirmClosed(let v): return try json(v)
        case .confirmRequest(let v): return try json(v)
        case .errorEvent(let v): return try json(v)
        case .frameRequest(let v): return try json(v)
        case .handsFreeState(let v): return try json(v)
        case .inkDraw(let v): return try json(v)
        case .labelUpdated(let v): return try json(v)
        case .liveActivity(let v): return try json(v)
        case .liveState(let v): return try json(v)
        case .liveTranscript(let v): return try json(v)
        case .safetyEvent(let v): return try json(v)
        case .sayEvent(let v): return try json(v)
        case .sessionCreated(let v): return try json(v)
        case .taskReceipt(let v): return try json(v)
        case .taskUpdated(let v): return try json(v)
        case .voiceHeard(let v): return try json(v)
        case .voiceTranscript(let v): return try json(v)
        case .watchUpdated(let v): return try json(v)
        }
    }

    static func rt<T: Codable>(_: T.Type) -> (Data) throws -> Any {
        { try json(JSONDecoder().decode(T.self, from: $0)) }
    }

    /// x-swift name -> the hand-written type, decoded and encoded again.
    static let handWritten: [String: (Data) throws -> Any] = [
        "AXQuery": rt(AXQuery.self), "ClockReport": rt(ClockReport.self), "CommandsEvent": rt(CommandsEvent.self),
        "CommandsCancel": rt(CommandsCancel.self), "FrameRequest": rt(FrameRequest.self),
        "ConfirmClosed": rt(ConfirmClosed.self), "ConfirmRequest": rt(ConfirmRequest.self),
        "ErrorEvent": rt(ErrorEvent.self), "HandsFreeState": rt(HandsFreeState.self), "InkDraw": rt(InkDraw.self),
        "LabelUpdated": rt(LabelUpdated.self), "LiveActivity": rt(LiveActivity.self),
        "LiveState": rt(LiveState.self), "LiveTranscript": rt(LiveTranscript.self),
        "SafetyEvent": rt(SafetyEvent.self), "SayEvent": rt(SayEvent.self),
        "SessionCreated": rt(SessionCreated.self), "TaskReceipt": rt(TaskReceipt.self),
        "TaskUpdated": rt(TaskUpdated.self), "VoiceHeard": rt(VoiceHeard.self),
        "VoiceTranscript": rt(VoiceTranscript.self), "WatchUpdated": rt(WatchUpdated.self),
    ]

    @Test func generatedTableNamesEveryBrainEvent() throws {
        let defs = try ProtocolSpecTests.defs()
        var spec: [String: String] = [:]
        for (_, def) in defs where def["x-direction"] as? String == "brain-to-client" {
            for ev in def["x-events"] as? [String] ?? [] { spec[ev] = def["x-swift"] as? String }
        }
        #expect(Wire.brainEvents == spec)
        #expect(try Wire.decode(event: "session.create", data: Data("{}".utf8)) == nil)
    }

    @Test func everyBrainExampleRoundTripsAndAgreesWithTheHandWrittenType() throws {
        let defs = try ProtocolSpecTests.defs()
        var checked = 0
        for (name, def) in defs where def["x-direction"] as? String == "brain-to-client" {
            for ev in def["x-events"] as? [String] ?? [] {
                let swift = try #require(Wire.brainEvents[ev])
                let hand = try #require(Self.handWritten[swift], "no hand-written type for \(swift)")
                for example in def["examples"] as? [Any] ?? [] {
                    let data = try JSONSerialization.data(withJSONObject: example)
                    let decoded = try #require(try Wire.decode(event: ev, data: data))
                    let back = Self.norm(try Self.generated(decoded))
                    let expected = Self.norm(example)
                    #expect(Self.contained(expected, back, "\(name) \(ev) spec") == nil)
                    #expect(Self.contained(back, expected, "\(name) \(ev) generated") == nil)
                    let problem = Self.contained(Self.norm(try hand(data)), back, "\(name) \(ev)")
                    #expect(problem == nil, "\(problem ?? "")")
                    checked += 1
                }
            }
        }
        #expect(checked >= 15)
    }

    @Test func generatedTypesRejectWhatTheSpecRejects() {
        #expect(throws: (any Error).self) {
            _ = try Wire.decode(event: "error", data: Data(#"{"code":"made_up","message":"x"}"#.utf8))
        }
        #expect(throws: (any Error).self) {
            _ = try Wire.decode(event: "confirm.request", data: Data(#"{"confirm_id":"c","summary":"s"}"#.utf8))
        }
    }
}
