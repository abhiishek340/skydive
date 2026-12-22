import Foundation
import Testing
@testable import SkyDiveCore

/// T10.6: every shipped language has every string, and every string a covered
/// view shows is in the table.
@Suite struct StringsTests {
    @Test func everyLanguageHasEveryString() {
        for lang in Strings.languages {
            let table = Strings.table[lang] ?? [:]
            let missing = Strings.keys.filter { (table[$0] ?? "").isEmpty }
            #expect(missing.isEmpty, "\(lang) misses \(missing)")
            let extra = Set(table.keys).subtracting(Strings.keys)
            #expect(extra.isEmpty, "\(lang) has strings no view uses: \(extra)")
        }
    }

    @Test func theSystemLanguagePicksTheTableWithEnglishAsFallback() {
        #expect(Strings.language(preferred: ["es-MX", "en"]) == "es")
        #expect(Strings.language(preferred: ["fr_CA"]) == "fr")
        #expect(Strings.language(preferred: ["de-DE", "fr-FR"]) == "fr")  // the first language with a table
        #expect(Strings.language(preferred: ["en-GB", "es"]) == "en")
        #expect(Strings.language(preferred: ["ja"]) == "en")
        #expect(Strings.text("Stop", language: "es") == "Detener")
        #expect(Strings.text("Stop", language: "en") == "Stop")
        #expect(Strings.text("Not in the table", language: "fr") == "Not in the table")
    }

    @Test func everyStringThePopoverShowsIsTranslated() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let source = try String(contentsOf: root.appendingPathComponent("Sources/SkyDiveApp/MenuBar/PopoverView.swift"), encoding: .utf8)
        let regex = try NSRegularExpression(pattern: #"\bL\("((?:[^"\\]|\\.)*)"\)"#)
        let used = regex.matches(in: source, range: NSRange(source.startIndex..., in: source)).compactMap {
            Range($0.range(at: 1), in: source).map { String(source[$0]) }
        }
        #expect(!used.isEmpty)
        let missing = Set(used).subtracting(Strings.keys)
        #expect(missing.isEmpty, "add to Strings.keys and translate: \(missing)")
    }
}
