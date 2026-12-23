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

    /// Every spelling the parser runs as `type` (its `write` alias, `type:`
    /// with or without a space, the call form, no space before the quote).
    @Test(arguments: [
        #"write "hunter2-Zq9Zq9""#,
        "write: hunter2-Zq9Zq9",
        #"WRITE "hunter2-Zq9Zq9""#,
        "type:hunter2-Zq9Zq9",
        #"type:"hunter2-Zq9Zq9""#,
        #"type("hunter2-Zq9Zq9")"#,
        #"type"hunter2-Zq9Zq9""#,
        #"write #3 "hunter2-Zq9Zq9""#,
        #"type#3 "hunter2-Zq9Zq9""#,
        "- write hunter2-Zq9Zq9",
        "`type hunter2-Zq9Zq9`",
        "type it's hunter2-Zq9Zq9",
        "type 'it's hunter2-Zq9Zq9'",
    ])
    func everyTypeSpellingIsMasked(_ line: String) {
        #expect(CommandParser.parse(line).map { if case .command(let c) = $0.result { c.verb == "type" } else { false } } == true,
                "the parser runs it as type")
        let out = TypedText.masked(line)
        #expect(!out.contains("hunter2") && !out.contains("Zq9Zq9") && out.contains(TypedText.placeholder), "\(out)")
    }

    /// history.json is rewritten only when masking changes something, so
    /// masking twice must change nothing more.
    @Test(arguments: [#"type #3 "x""#, "write it", #"type "x" failed"#, #"type "x" into Mail"#, #"type("x")"#, "instant: write: x (ok)"])
    func maskingIsIdempotent(_ line: String) {
        let once = TypedText.masked(line)
        #expect(TypedText.masked(once) == once && !TypedText.hidesText(once))
    }

    /// Words after the quoted text: the parser refuses the line, as the brain
    /// does, and the log still never shows what it would have typed.
    @Test(arguments: [#"type "hunter2" then "Zq9Zq9" "#, #"type #3 "hunter2" "Zq9Zq9""#])
    func aRefusedTypeLineWithWordsAfterTheQuoteIsMaskedToo(_ line: String) {
        #expect(CommandParser.parse(line)?.command == nil)
        let out = TypedText.masked(line)
        #expect(!out.contains("hunter2") && !out.contains("Zq9Zq9") && out.contains(TypedText.placeholder), "\(out)")
    }

    /// The engine's run log once kept the text after an apostrophe
    /// (`type 'don't tell: hunter2'`). The same vectors here: an apostrophe
    /// never ends the masked text, and nor do curly quotes, escapes, a
    /// second quoted span or an element number.
    @Test(arguments: [
        "type 'don't tell: hunter2-Zq9Zq9'",
        "Type 'Bob's pass: hunter2-Zq9Zq9'",
        "type 'a_'b hunter2-Zq9Zq9'",
        "type 'é'ñ hunter2-Zq9Zq9'",
        "type don't tell hunter2-Zq9Zq9",
        "click 1 2\ntype 'it's hunter2-Zq9Zq9'\npress return",
        #"type "say \"hi\" hunter2-Zq9Zq9""#,
        #"type 'it\'s hunter2-Zq9Zq9'"#,
        "type “hunter2-Zq9Zq9”",
        "type“hunter2-Zq9Zq9”",
        "type‘don’t hunter2-Zq9Zq9’",
        #"type:#3 "a" then "hunter2-Zq9Zq9""#,
        "type #3 'O''Brien hunter2-Zq9Zq9'",
        "type 'x' 'hunter2-Zq9Zq9'",
        #"type "日本 hunter2-Zq9Zq9""#,
        "1. write: 'don't hunter2-Zq9Zq9'",
    ])
    func apostrophesQuotesAndEscapesNeverEndTheMask(_ line: String) {
        let out = TypedText.masked(line)
        #expect(!out.contains("hunter2") && !out.contains("Zq9Zq9") && out.contains(TypedText.placeholder), "\(out)")
        #expect(TypedText.masked(out) == out)
    }

    @Test func aRefusedOverlongTypeLineIsMaskedToo() {
        let line = "write " + String(repeating: "s3cret", count: 400)
        #expect(CommandParser.parse(line)?.command == nil)
        #expect(!TypedText.masked(line).contains("s3cret"))
    }

    @Test(arguments: ["click 712 116", "press cmd+t", #"say "done""#, #"open "Safari""#, "typed nothing here", "rewrite the intro", "prototype 2", "writer's block"])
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

    /// A confirmation summary in the headless client's log: the brain's
    /// count-only form, with its password-field marker, stays readable; any
    /// other line is masked, even one that starts like a count.
    @Test func confirmSummaryKeepsOnlyTheCount() {
        #expect(TypedText.maskedSummary("type 7 characters (into a password field)") == "type 7 characters (into a password field)")
        #expect(TypedText.maskedSummary("type #3 1 character (into a password field) (held: shift)")
            == "type #3 1 character (into a password field) (held: shift)")
        // Typed text that only looks like the count: never logged.
        for typed in ["type 12 characters left", "type #3 2 characters to go", "type 5 characters", "type 1 character (the app labels it 'PIN')"] {
            #expect(TypedText.maskedSummary(typed) != typed, "\(typed)")
        }
        #expect(!TypedText.maskedSummary("type 12 characters left").contains("left"))
        #expect(TypedText.maskedSummary(#"type "hunter2-Zq9Zq9" (the app labels it 'Name')"#)
            == #"type "[typed text]" (the app labels it 'Name')"#)
        #expect(!TypedText.maskedSummary("type hunter2-Zq9Zq9").contains(secret))
        #expect(!TypedText.maskedSummary("type 7 charactersx hunter2-Zq9Zq9").contains(secret))
        #expect(TypedText.maskedSummary("click 10 20 (the app labels it 'OK')") == "click 10 20 (the app labels it 'OK')")
    }

    /// A password typed one key at a time is typed text too (S-16): the key of
    /// a press, hold or release that types a character never reaches disk.
    @Test(arguments: [
        ("press q", "press [key]"),
        ("press shift+b", "press [key]"),
        ("press shift + b", "press [key]"),
        ("press 1", "press [key]"),
        ("press space", "press [key]"),
        ("press option+p", "press [key]"),
        ("press plus", "press [key]"),
        ("hold q", "hold [key]"),
        ("release q", "release [key]"),
        ("key z", "key [key]"),
        ("Press Q", "Press [key]"),
        ("click 1 2\npress p\npress a\npress tab", "click 1 2\npress [key]\npress [key]\npress tab"),
        ("you declined press q", "you declined press [key]"),
        ("press q (ok); press tab (ok)", "press [key] (ok); press tab (ok)"),
    ])
    func typedKeysAreMasked(_ pair: (String, String)) {
        #expect(TypedText.masked(pair.0) == pair.1)
        #expect(TypedText.hidesText(pair.0))
        #expect(TypedText.masked(pair.1) == pair.1)  // idempotent
    }

    @Test(arguments: ["press return", "press tab", "press escape", "press left", "press cmd+a", "press cmd+v", "hold shift",
                      "release all", "hold mouse", "press #3", "release cmd"])
    func keysThatTypeNothingStayReadable(_ line: String) {
        #expect(TypedText.masked(line) == line)
    }

    @Test func heldKeyNamesHideCharacterKeys() {
        #expect(TypedText.maskedKeyNames(["shift", "q", "mouse_left", "space"]) == ["shift", "[key]", "mouse_left", "[key]"])
    }

    @Test func aPressSummaryKeepsItsCount() {
        #expect(TypedText.maskedSummary("type 1 character (into a password field) (held: shift)")
            == "type 1 character (into a password field) (held: shift)")
        #expect(TypedText.maskedSummary("paste the clipboard (into a password field)") == "paste the clipboard (into a password field)")
    }
}
