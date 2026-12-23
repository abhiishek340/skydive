import Foundation
import Testing
@testable import SkyDiveCore

/// P-16, P-12: the app's brain settings become `serve` flags only when the
/// brain would accept them (engine/skydive/system/config.py load_config).
@Suite struct BrainTuningTests {
    @Test func nothingSetPassesNothing() {
        #expect(BrainTuning().serveArguments.isEmpty)
    }

    @Test func eachSetValueBecomesOneFlagWithItsValue() {
        let t = BrainTuning(actMinConfidence: 0.75, contextTokens: 128_000, compactAt: 0.5, neverTouch: ["1Password", "com.example.bank"])
        #expect(t.serveArguments == ["--act-min-confidence=0.75", "--context-tokens=128000", "--compact-at=0.5"])
    }

    @Test func theEdgesTheBrainAcceptsPass() {
        let t = BrainTuning(actMinConfidence: 0, contextTokens: 0, compactAt: 1)
        #expect(t.serveArguments == ["--act-min-confidence=0", "--context-tokens=0", "--compact-at=1"])
        #expect(BrainTuning(actMinConfidence: 1).serveArguments == ["--act-min-confidence=1"])
    }

    @Test func valuesTheBrainWouldRefuseAreNeverPassed() {
        for v in [-0.01, 1.01, .nan, .infinity] {
            #expect(BrainTuning(actMinConfidence: v).serveArguments.isEmpty)
        }
        for v in [0, -0.5, 1.0001, .nan, -.infinity] {
            #expect(BrainTuning(compactAt: v).serveArguments.isEmpty)
        }
        #expect(BrainTuning(contextTokens: -1).serveArguments.isEmpty)
        #expect(!BrainTuning.validCompactAt(0) && BrainTuning.validCompactAt(0.05) && BrainTuning.validActMinConfidence(0))
    }

    @Test func slidersPassTidyNumbers() {
        #expect(BrainTuning.rounded(0.6000000000000001) == 0.6)
        #expect(BrainTuning.rounded(0.62) == 0.6)
        #expect(BrainTuning.rounded(0.63) == 0.65)
        #expect(BrainTuning(actMinConfidence: BrainTuning.rounded(0.1 + 0.2)).serveArguments == ["--act-min-confidence=0.3"])
    }

    @Test func numbersAreWrittenTheWayPythonReadsThemInAnyLocale() {
        #expect(BrainTuning.number(0.65) == "0.65")
        #expect(BrainTuning.number(0.7) == "0.7")
        #expect(BrainTuning.number(1) == "1")
        #expect(!BrainTuning.number(0.35).contains(","))
    }

    @Test func tokenCountsAreReadInCommonShapes() {
        #expect(BrainTuning.parseTokens("128000") == 128_000)
        #expect(BrainTuning.parseTokens(" 128k ") == 128_000)
        #expect(BrainTuning.parseTokens("1M") == 1_000_000)
        #expect(BrainTuning.parseTokens("200 000") == 200_000)
        #expect(BrainTuning.parseTokens("128,000") == 128_000)
        #expect(BrainTuning.parseTokens("0") == 0)
        for bad in ["", "k", "-5", "12.5k", "lots", "1e6", "١٢٣", "99999999999999999999", "9223372036854775807k"] {
            #expect(BrainTuning.parseTokens(bad) == nil, "\(bad)")
        }
    }

    /// P-31: never-touch apps go down the brain's stdin as one JSON line
    /// (engine/skydive/gateway/auth.py read_settings_line), never as
    /// arguments every process of this user can read with `ps`.
    @Test func neverTouchAppsGoInTheSettingsLineNotTheArguments() throws {
        let t = BrainTuning(neverTouch: ["1Password", "--allow-remote", "com.example/bank"])
        #expect(t.serveArguments.isEmpty)
        #expect(t.settingsLine == #"{"never_touch":["1Password","--allow-remote","com.example/bank"]}"#)
        #expect(BrainTuning().settingsLine == BrainTuning.emptySettingsLine)
        let tricky = BrainTuning(neverTouch: ["Quote \" and \\ back", "Банк"]).settingsLine
        #expect(!tricky.contains("\n"))  // one line
        let decoded = try JSONSerialization.jsonObject(with: Data(tricky.utf8)) as? [String: [String]]
        #expect(decoded == ["never_touch": ["Quote \" and \\ back", "Банк"]])
    }

    @Test func theNeverTouchListIsTrimmedDistinctAndBounded() {
        #expect(BrainTuning.cleanApp("  Mail  ") == "Mail")
        #expect(BrainTuning.cleanApp("   ") == nil)
        #expect(BrainTuning.cleanApp("Bad\nName") == nil)
        #expect(BrainTuning.cleanApp(String(repeating: "a", count: BrainTuning.maxAppLength + 1)) == nil)
        #expect(BrainTuning.adding("mail", to: ["Mail"]) == ["Mail"])
        #expect(BrainTuning.adding(" Notes ", to: ["Mail"]) == ["Mail", "Notes"])
        let full = (0..<BrainTuning.maxApps).map { "App \($0)" }
        #expect(BrainTuning.adding("One more", to: full) == full)
        #expect(BrainTuning.cleanedApps(["Mail", "", "MAIL", " Notes", "x\u{0}y"]) == ["Mail", "Notes"])
        #expect(BrainTuning(neverTouch: ["Mail", "mail", " "]).settingsLine == #"{"never_touch":["Mail"]}"#)
        // The brain counts Unicode scalars: a name of fewer characters but more scalars than the limit is refused.
        let flags = String(repeating: "🇫🇷", count: BrainTuning.maxAppLength / 2 + 1)
        #expect(flags.count <= BrainTuning.maxAppLength && BrainTuning.cleanApp(flags) == nil)
    }

    @Test func savedValuesComeBackAndOutOfRangeOnesAreDropped() throws {
        let suite = "ai.skydive.core.brain-tuning-tests"
        let d = try #require(UserDefaults(suiteName: suite))
        d.removePersistentDomain(forName: suite)
        defer { d.removePersistentDomain(forName: suite) }

        #expect(BrainTuning.load(from: d) == BrainTuning())
        let t = BrainTuning(actMinConfidence: 0.8, contextTokens: 64_000, compactAt: 0.9, neverTouch: ["1Password"])
        t.save(to: d)
        #expect(BrainTuning.load(from: d) == t)

        BrainTuning().save(to: d)  // turning a value off removes it
        #expect(d.object(forKey: "brainActMinConfidence") == nil && d.object(forKey: "brainNeverTouch") == nil)

        d.set(4.0, forKey: "brainActMinConfidence")
        d.set(-3, forKey: "brainContextTokens")
        d.set(0.0, forKey: "brainCompactAt")
        d.set(["Mail", "mail", ""], forKey: "brainNeverTouch")
        #expect(BrainTuning.load(from: d) == BrainTuning(neverTouch: ["Mail"]))
    }
}
