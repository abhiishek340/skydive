import Testing
@testable import SkyDiveCore

/// Typed text never reaches disk (S-12); the engine applies the same rule to its run logs.
@Suite struct TypedTextTests {
    let secret = "hunter2-Zq9Zq9"

    @Test(arguments: [
        #"type "hunter2-Zq9Zq9""#,
        #"type #4 "hunter2-Zq9Zq9""#,
        "type hunter2-Zq9Zq9",
        "click 1 2\ntype 'hunter2-Zq9Zq9'\npress return",
        #"Type: "hunter2-Zq9Zq9""#,
    ])
    func typedTextIsMasked(_ line: String) {
        let out = TypedText.masked(line)
        #expect(!out.contains(secret) && out.contains(TypedText.placeholder))
        #expect(TypedText.hidesText(line))
    }

    @Test(arguments: ["click 712 116", "press cmd+t", #"say "done""#, #"open "Safari""#, "typed nothing here"])
    func otherLinesAreUnchanged(_ line: String) {
        #expect(TypedText.masked(line) == line && !TypedText.hidesText(line))
    }

    @Test func logTailRedactionCoversTheEngineShapes() {
        let ghp = "ghp_" + String(repeating: "A", count: 36)
        let aws = "AKIA" + String(repeating: "B", count: 16)
        let t = BrainLaunch.redact(
            "bad \(ghp) and \(aws), Authorization: Bearer v1:\(String(repeating: "c", count: 20)), "
                + #"{"client_secret": "\#(String(repeating: "d", count: 20))"}, ?refresh_token=\#(String(repeating: "e", count: 20))"#,
            secrets: [])
        #expect(!t.contains(ghp) && !t.contains(aws))
        #expect(!t.contains(String(repeating: "c", count: 20)) && !t.contains(String(repeating: "d", count: 20)))
        #expect(!t.contains(String(repeating: "e", count: 20)))
        // Ordinary words stay readable, whatever their case.
        #expect(BrainLaunch.redact("asiaticmonsoonseason Basic usage: run", secrets: []) == "asiaticmonsoonseason Basic usage: run")
    }
}
