import AppKit
import SkyDiveCore
import SkyDiveDesktop
import SwiftUI
import UniformTypeIdentifiers

/// A finished task's receipt as it may leave the app (P-15): its steps with
/// outcomes, how it ended and why, the policy lines and evidence from the
/// brain's receipt. Built from the record as history.json keeps it
/// (`TaskRecord.forDisk`), so typed text is masked exactly as on disk; the
/// title is masked too, and key-shaped tokens are redacted on top. Only the
/// fields below exist, so no key, screenshot or other field can slip in.
struct ReceiptExport: Codable, Equatable {
    struct Ending: Codable, Equatable {
        var status: String
        var headline: String
        var reason: String
    }
    struct StepLine: Codable, Equatable {
        var n: Int
        var line: String
        var words: String
        var outcome: String  // ok | failed | <step status> for a step that never finished
        var seconds: Double
    }
    struct PolicyLine: Codable, Equatable {
        var turn: Int
        var line: String
        var policy: String
        var result: String
        var asked: Bool?
        var approved: Bool?
    }
    struct Summary: Codable, Equatable {
        var planner: String
        var turns: Int
        var commands: Int
        var asked: Int
        var approved: Int
        var done_check_p: Double?
        var done_check_threshold: Double?
        var lines_left_out: Int
    }

    var title: String
    var started: String
    var ended: String?
    var seconds: Double?
    var mode: String
    var state: String
    var ending: Ending?
    var steps: [StepLine]
    var summary: Summary?
    var policy: [PolicyLine]
    var evidence: [String]

    static let footer = "Typed text is masked and keys are redacted. No screenshots are included."

    init(_ task: TaskRecord) {
        let t = task.forDisk
        let clean = { (s: String) in ReceiptExport.redacted(TypedText.masked(s)) }
        let iso = ISO8601DateFormatter()
        title = clean(t.title)
        started = iso.string(from: t.started)
        ended = t.ended.map { iso.string(from: $0) }
        seconds = t.ended.map { Self.rounded($0.timeIntervalSince(t.started)) }
        mode = t.mode
        state = t.state
        ending = t.ending.map { Ending(status: $0.status, headline: $0.headline, reason: clean($0.reason)) }
        steps = t.steps.enumerated().map { i, s in
            let outcome = s.status == .done || s.status == .failed ? (s.ok && s.status != .failed ? "ok" : "failed") : s.status.rawValue
            return StepLine(n: i + 1, line: clean(s.line), words: clean(s.text), outcome: outcome, seconds: Self.rounded(s.totalMs / 1000))
        }
        let r = t.receipt
        summary = r.map {
            Summary(planner: clean($0.planner), turns: $0.turns, commands: $0.commands,
                    asked: $0.confirmations.asked, approved: $0.confirmations.approved,
                    done_check_p: $0.done_check?.p, done_check_threshold: $0.done_check?.threshold,
                    lines_left_out: $0.lines_left_out)
        }
        policy = (r?.lines ?? []).map {
            PolicyLine(turn: $0.turn, line: clean($0.line), policy: $0.verdict, result: clean($0.result),
                       asked: $0.asked, approved: $0.asked == true ? $0.approved : nil)
        }
        evidence = (r?.evidence ?? []).map(clean)
    }

    private static func rounded(_ x: Double) -> Double { (x * 100).rounded() / 100 }

    // MARK: Formats

    /// Plain text for a note, a bug report or the pasteboard.
    var text: String {
        var out = ["SkyDive receipt", "Task: \(title)", "Started: \(started)"]
        if let e = ended { out.append("Ended: \(e)" + (seconds.map { String(format: " (%.1f s)", $0) } ?? "")) }
        out.append("Mode: \(mode)")
        if let e = ending {
            out.append("Ending: \(e.headline) (\(e.status)). \(e.reason)")
        } else {
            out.append("Ending: \(state), no reason recorded")
        }
        out += ["", "Steps"]
        if steps.isEmpty { out.append("  (none)") }
        for s in steps {
            out.append("  \(s.n). \(s.outcome.padding(toLength: 7, withPad: " ", startingAt: 0)) \(s.line)"
                       + (s.words.isEmpty || s.words == s.line ? "" : " (\(s.words))")
                       + String(format: ", %.2f s", s.seconds))
        }
        if let m = summary {
            var head = "Policy: \(m.turns) turns, \(m.commands) commands, \(m.asked) asked, \(m.approved) approved"
            if let p = m.done_check_p {
                head += String(format: ", done check p=%.2f", p) + (m.done_check_threshold.map { String(format: " (threshold %.2f)", $0) } ?? "")
            }
            out += ["", head]
            for l in policy { out.append("  turn \(l.turn)  \(l.line)  \(l.policy) -> \(Self.resultWords(l))") }
            if m.lines_left_out > 0 { out.append("  \(m.lines_left_out) more lines are in the brain's run log.") }
        }
        if !evidence.isEmpty {
            out += ["", "Evidence (app text is untrusted)"]
            out += evidence.map { "  - \($0)" }
        }
        out += ["", Self.footer]
        return out.joined(separator: "\n") + "\n"
    }

    /// Pretty JSON with stable key order.
    var json: String {
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        guard let d = try? enc.encode(self) else { return "{}\n" }
        return String(decoding: d, as: UTF8.self) + "\n"
    }

    static func resultWords(_ l: PolicyLine) -> String {
        guard l.asked == true else { return l.result }
        return l.result + (l.approved == true ? ", you approved" : ", you declined")
    }

    // MARK: Keys

    /// Key-shaped tokens, after engine/skydive/policy/redaction.py. The brain
    /// already scrubs what it sends; this is a second guard on the way out.
    private static let keyPatterns: [NSRegularExpression] = [
        #"\bsk-[A-Za-z0-9_\-]{8,}"#,
        #"\bvck_[A-Za-z0-9_\-]{16,}"#,
        #"\bAIza[0-9A-Za-z_\-]{30,}"#,
        #"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})"#,
        #"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"#,
        #"\bxox[baprs]-[A-Za-z0-9-]{10,}"#,
        #"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"#,
        #"(?i)((?:x-api-key|api[_-]?key|(?:access|refresh|auth)[_-]?token|(?:client|api)[_-]?secret|password|passwd)["']?\s*[:=]\s*["']?)[^\s"',;&}]{4,}"#,
    ].map { try! NSRegularExpression(pattern: $0) }
    static let keyMark = "[redacted]"

    static func redacted(_ s: String) -> String {
        keyPatterns.reduce(s) { text, re in
            let template = re.numberOfCaptureGroups > 0 ? "$1\(keyMark)" : keyMark
            return re.stringByReplacingMatches(in: text, range: NSRange(text.startIndex..., in: text), withTemplate: template)
        }
    }
}

enum ReceiptFormat: String, CaseIterable {
    case text, json
    var label: String { self == .text ? "Text" : "JSON" }
    var fileExtension: String { self == .text ? "txt" : "json" }
    var contentType: UTType { self == .text ? .plainText : .json }

    func render(_ e: ReceiptExport) -> String { self == .text ? e.text : e.json }

    /// "SkyDive receipt 2026-12-22 1405.txt": no title, which may be private.
    func fileName(started: Date) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd HHmm"
        return "SkyDive receipt \(f.string(from: started)).\(fileExtension)"
    }
}

/// Export: save as a file where the user picks, or copy. Nothing is uploaded.
struct ReceiptExportMenu: View {
    let task: TaskRecord

    var body: some View {
        Menu("Export receipt") {
            ForEach(ReceiptFormat.allCases, id: \.self) { f in
                Button("Save as \(f.label)…") { Self.save(task, as: f) }
            }
            Divider()
            ForEach(ReceiptFormat.allCases, id: \.self) { f in
                Button("Copy as \(f.label)") { Self.copy(task, as: f) }
            }
        }
        .menuStyle(.button)
        .fixedSize()
        .help("Steps, ending and evidence, with typed text masked and no screenshots")
    }

    @MainActor static func save(_ t: TaskRecord, as f: ReceiptFormat) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = f.fileName(started: t.started)
        panel.allowedContentTypes = [f.contentType]
        guard panel.runModal() == .OK, let url = panel.url else { return }
        try? f.render(ReceiptExport(t)).write(to: url, atomically: true, encoding: .utf8)
    }

    @MainActor static func copy(_ t: TaskRecord, as f: ReceiptFormat) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(f.render(ReceiptExport(t)), forType: .string)
    }
}

/// The receipt of one finished task, shown as a sheet from History. It shows
/// what Export writes: the masked record, not the live one.
struct ReceiptView: View {
    let task: TaskRecord
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        let r = ReceiptExport(task)
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    header(r)
                    section("Steps") {
                        if r.steps.isEmpty {
                            Text("No actions were recorded.").font(T.caption).foregroundStyle(P.ink3)
                        }
                        ForEach(r.steps, id: \.n) { s in stepRow(s) }
                    }
                    if let m = r.summary {
                        section("Policy") {
                            Text(Self.summaryWords(m)).font(T.caption).foregroundStyle(P.ink2)
                            ForEach(Array(r.policy.enumerated()), id: \.offset) { _, l in policyRow(l) }
                            if m.lines_left_out > 0 {
                                Text("\(m.lines_left_out) more lines in the brain's run log").font(T.caption).foregroundStyle(P.ink3)
                            }
                        }
                    }
                    if !r.evidence.isEmpty {
                        section("Evidence (app text is untrusted)") {
                            ForEach(Array(r.evidence.enumerated()), id: \.offset) { _, e in
                                Text(e).font(T.caption).foregroundStyle(P.ink2).textSelection(.enabled)
                            }
                        }
                    }
                    Text(ReceiptExport.footer).font(T.caption).foregroundStyle(P.ink3)
                }
                .padding(20)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            Divider().overlay(P.hairline)
            HStack(spacing: 8) {
                ReceiptExportMenu(task: task)
                Spacer()
                Button("Done") { dismiss() }.buttonStyle(.primaryAction).keyboardShortcut(.defaultAction)
            }
            .padding(12)
        }
        .frame(width: 600, height: 460)
        .background(P.surface)
    }

    func header(_ r: ReceiptExport) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Receipt").font(T.caption).foregroundStyle(P.ink3)
            Text(r.title).font(T.title).foregroundStyle(P.ink).lineLimit(2)
            if let e = r.ending {
                HStack(spacing: 6) {
                    StepGlyph(status: e.status == "done" ? .done : .failed)
                    Text(e.headline).font(T.headline).foregroundStyle(e.status == "done" ? P.ink : P.danger)
                }
                Text(e.reason).font(T.callout).foregroundStyle(P.ink2).textSelection(.enabled)
            } else {
                Text("Ended \(r.state); no reason was recorded.").font(T.callout).foregroundStyle(P.ink2)
            }
        }
        .accessibilityElement(children: .combine)
    }

    func section<C: View>(_ title: String, @ViewBuilder _ content: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(T.headline).foregroundStyle(P.ink)
            content()
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
    }

    func stepRow(_ s: ReceiptExport.StepLine) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text("\(s.n)").font(T.mono).foregroundStyle(P.ink3).frame(width: 18, alignment: .trailing)
            StepGlyph(status: s.outcome == "ok" ? .done : s.outcome == "failed" ? .failed : .todo)
            VStack(alignment: .leading, spacing: 1) {
                Text(s.line).font(T.mono).foregroundStyle(P.ink).lineLimit(1).truncationMode(.middle)
                if s.words != s.line { Text(s.words).font(T.caption).foregroundStyle(P.ink3).lineLimit(1) }
            }
            Spacer()
            Text(s.outcome).font(T.caption).foregroundStyle(s.outcome == "ok" ? P.ink2 : P.danger)
            Text(String(format: "%.2f s", s.seconds)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink3)
        }
        .accessibilityElement(children: .combine)
    }

    func policyRow(_ l: ReceiptExport.PolicyLine) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text("\(l.turn)").font(T.mono).foregroundStyle(P.ink3).frame(width: 18, alignment: .trailing)
            Text(l.line).font(T.mono).foregroundStyle(P.ink).lineLimit(1).truncationMode(.middle)
            Spacer()
            Text("\(l.policy) · \(ReceiptExport.resultWords(l))").font(T.caption)
                .foregroundStyle(l.result == "ok" ? P.ink2 : P.danger).lineLimit(1)
        }
        .accessibilityElement(children: .combine)
    }

    static func summaryWords(_ m: ReceiptExport.Summary) -> String {
        var s = "\(m.turns) turns, \(m.commands) commands · \(m.asked) asked, \(m.approved) approved"
        if let p = m.done_check_p { s += String(format: " · done check p=%.2f", p) }
        return s
    }
}
