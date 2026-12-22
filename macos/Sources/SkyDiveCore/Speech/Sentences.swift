import Foundation

/// Spoken replies start with the first sentence (T9.7, upstream #149): a
/// `say` line is split into sentences and each is queued as soon as it is
/// known, so the cloud voice's first request is short and its audio starts
/// sooner. Stopping (the talk shortcut, Esc) drops every queued sentence.
public enum Sentences {
    /// Words that end with a dot without ending a sentence.
    static let abbreviations: Set<String> = [
        "mr", "mrs", "ms", "dr", "st", "vs", "etc", "e.g", "i.e", "no", "fig", "approx", "sr", "jr", "sra", "srta",
    ]

    /// `text` as sentences, in order, trimmed; a line break always ends one.
    /// A dot inside a number (3.14) or after an abbreviation (Dr.) does not.
    public static func split(_ text: String) -> [String] {
        var out: [String] = []
        for line in text.components(separatedBy: .newlines) {
            out += splitLine(line)
        }
        return out
    }

    static func splitLine(_ line: String) -> [String] {
        let chars = Array(line)
        var out: [String] = []
        var start = 0
        var i = 0
        while i < chars.count {
            let c = chars[i]
            guard ".!?…".contains(c) else { i += 1; continue }
            var end = i
            while end + 1 < chars.count, ".!?…\"”’)".contains(chars[end + 1]) { end += 1 }
            let atEnd = end + 1 >= chars.count
            let spaceAfter = !atEnd && chars[end + 1].isWhitespace
            if (atEnd || spaceAfter) && !(c == "." && isAbbreviation(chars, before: i)) {
                let s = String(chars[start...end]).trimmingCharacters(in: .whitespaces)
                if !s.isEmpty { out.append(s) }
                start = end + 1
            }
            i = end + 1
        }
        let rest = start < chars.count ? String(chars[start...]).trimmingCharacters(in: .whitespaces) : ""
        if !rest.isEmpty { out.append(rest) }
        return out
    }

    static func isAbbreviation(_ chars: [Character], before dot: Int) -> Bool {
        var j = dot - 1
        while j >= 0, chars[j].isLetter || chars[j] == "." { j -= 1 }
        let word = String(chars[(j + 1)..<dot]).lowercased()
        return abbreviations.contains(word) || (word.count == 1 && word.first?.isLetter == true)
    }
}
