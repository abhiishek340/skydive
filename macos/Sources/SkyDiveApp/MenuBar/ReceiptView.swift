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
    /// The before and after pictures as `data:image/jpeg;base64,…` (P-25):
    /// nil, and left out of the JSON, unless the user picked "Save Receipt
    /// with Pictures…" (`withPictures`). Never the ids or a path.
    var pictures: [String: String]?

    static let footer = "Typed text masked. Keys redacted. No screenshots."
    /// The sheet's privacy line when it shows a kept picture (P-25): the
    /// exports still carry none unless asked for by name, so `footer` stays
    /// true of them.
    static let footerWithPictures = "Typed text masked. Keys redacted. Pictures stay on this Mac."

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
        ending = t.ending.map { Ending(status: $0.status, headline: $0.headline, reason: clean($0.shownReason)) }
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

    /// The export with the pictures that load embedded, for the user's
    /// explicit "Save Receipt with Pictures…"; nil when none loads (none
    /// kept, or the files are gone or damaged).
    static func withPictures(_ task: TaskRecord, folder: URL = ReceiptView.picturesFolder) -> ReceiptExport? {
        var embedded: [String: String] = [:]
        for shot in ReceiptShot.all(task.receipt, folder: folder) {
            if case .picture(let data) = shot.look {
                embedded[shot.slot.rawValue] = "data:image/jpeg;base64," + data.base64EncodedString()
            }
        }
        guard !embedded.isEmpty else { return nil }
        var e = ReceiptExport(task)
        e.pictures = embedded
        return e
    }

    private static func rounded(_ x: Double) -> Double { (x * 100).rounded() / 100 }

    // MARK: Formats

    /// Plain text for a note, a bug report or the pasteboard.
    var text: String {
        var out = ["SkyDive receipt", "Task: \(title)", "Started: \(started)"]
        if let e = ended { out.append("Ended: \(e)" + (seconds.map { String(format: " (%.1f s)", $0) } ?? "")) }
        out.append("Mode: \(mode)")
        if let e = ending {
            out.append("Ending: \(e.headline) (\(e.status))." + (e.reason.isEmpty ? "" : " \(e.reason)"))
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

    /// The policy lines worth showing beside the steps: asks and denials.
    /// Plain allowed lines repeat the steps, so only the export lists them.
    static func notable(_ lines: [PolicyLine]) -> [PolicyLine] {
        lines.filter { $0.asked == true || $0.policy == "confirm" || $0.policy == "deny" }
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

    /// Every shape the app's log redaction knows (BrainLaunch.redact: Groq,
    /// Hugging Face, GitLab, Google OAuth, Bearer tokens...) as well as these:
    /// the task's title and the app's own errors never went through the brain.
    static func redacted(_ s: String) -> String {
        let shaped = keyPatterns.reduce(s) { text, re in
            let template = re.numberOfCaptureGroups > 0 ? "$1\(keyMark)" : keyMark
            return re.stringByReplacingMatches(in: text, range: NSRange(text.startIndex..., in: text), withTemplate: template)
        }
        return BrainLaunch.redact(shaped, secrets: [])
    }
}

enum ReceiptFormat: String, CaseIterable {
    case text, json
    var label: String { self == .text ? "Text" : "JSON" }
    var fileExtension: String { self == .text ? "txt" : "json" }
    var contentType: UTType { self == .text ? .plainText : .json }

    func render(_ e: ReceiptExport) -> String { self == .text ? e.text : e.json }

    /// "SkyDive receipt 2026-12-22 1405.txt": no title, which may be private.
    func fileName(started: Date, withPictures: Bool = false) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd HHmm"
        return "SkyDive receipt \(f.string(from: started))\(withPictures ? " with pictures" : "").\(fileExtension)"
    }
}


/// Receipt exports for a menu: copy as text, or save as a file where the
/// user picks. Nothing is uploaded. Used by History's Share menu and the
/// receipt sheet's Export menu; a save or copy that fails goes to `failed`.
struct ReceiptMenuItems: View {
    let task: TaskRecord
    var failed: (String) -> Void = { _ in }

    var body: some View {
        Button("Copy Receipt") { if let why = Self.copy(task, as: .text) { failed(why) } }
        Button("Save Receipt as Text…") { if let why = Self.save(task, as: .text) { failed(why) } }
        Button("Save Receipt as JSON…") { if let why = Self.save(task, as: .json) { failed(why) } }
        if Self.offersPictures(task) {
            // The only export with screen pictures in it: the user asks for it by name (P-25).
            Divider()
            Button("Save Receipt with Pictures…") { if let why = Self.saveWithPictures(task) { failed(why) } }
        }
    }

    /// The receipt names at least one kept picture. Whether its file still
    /// loads is checked on save, not on every redraw of a menu.
    static func offersPictures(_ t: TaskRecord) -> Bool {
        guard let p = t.receipt?.pictures else { return false }
        return p.before != nil || p.after != nil
    }

    static let picturesGone = "The pictures are no longer on this Mac."

    /// Asks where, then writes; nil when saved or cancelled, else what went wrong.
    @MainActor static func save(_ t: TaskRecord, as f: ReceiptFormat) -> String? {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = f.fileName(started: t.started)
        panel.allowedContentTypes = [f.contentType]
        guard panel.runModal() == .OK, let url = panel.url else { return nil }
        return write(f.render(ReceiptExport(t)), to: url)
    }

    /// JSON with the pictures that load embedded; says so when none does.
    @MainActor static func saveWithPictures(_ t: TaskRecord) -> String? {
        guard let e = ReceiptExport.withPictures(t) else { return picturesGone }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = ReceiptFormat.json.fileName(started: t.started, withPictures: true)
        panel.allowedContentTypes = [ReceiptFormat.json.contentType]
        guard panel.runModal() == .OK, let url = panel.url else { return nil }
        return write(e.json, to: url)
    }

    /// nil when written, else a short line for a notice.
    static func write(_ text: String, to url: URL) -> String? {
        do {
            try text.write(to: url, atomically: true, encoding: .utf8)
            return nil
        } catch {
            return failure(error)
        }
    }

    /// One line that fits beside Export: the common causes in a few words.
    /// macOS's own sentence repeats "couldn't be saved" and both file and
    /// folder names, so it is kept only for causes without a short form.
    static func failure(_ error: Error) -> String {
        let e = error as NSError
        if e.domain == NSCocoaErrorDomain {
            switch e.code {
            case NSFileWriteNoPermissionError: return "Couldn't save there: no permission."
            case NSFileNoSuchFileError, NSFileWriteInvalidFileNameError: return "Couldn't save: the folder is gone."
            case NSFileWriteOutOfSpaceError: return "Couldn't save: the disk is full."
            case NSFileWriteVolumeReadOnlyError: return "Couldn't save: the disk is read-only."
            default: break
            }
        }
        return "Couldn't save the receipt. \(error.localizedDescription)"
    }

    @MainActor static func copy(_ t: TaskRecord, as f: ReceiptFormat, to pasteboard: PasteboardWriting = SystemPasteboard()) -> String? {
        pasteboard.write(f.render(ReceiptExport(t))) ? nil : "Couldn't copy the receipt."
    }
}

/// The receipt of one finished task, shown as a sheet from History. It shows
/// what Export writes: the masked record, not the live one.
struct ReceiptView: View {
    let task: TaskRecord
    /// The receipt's before and after pictures (P-25); empty when it has none.
    let shots: [ReceiptShot]
    /// A failed save or copy from Export, until dismissed.
    @ViewState var problem: String?
    @Environment(\.dismiss) private var dismiss

    /// Where the brain the app starts keeps receipt pictures (its default data_dir).
    static var picturesFolder = ReceiptPictureFile.defaultFolder
    static let shotHeight: CGFloat = 132
    /// Section titles in Title Case, as History, Routines and Settings write theirs.
    static let askedTitle = "Asked or Blocked"
    /// The evidence is text the app showed: SkyDive did not check it (the tooltip says so).
    static let evidenceTitle = "Evidence (Unverified)"
    static let sectionTitles = ["Screen", "Steps", askedTitle, evidenceTitle]

    /// The privacy line beside Export: it never says "No screenshots." above a picture.
    var privacyLine: String {
        shots.contains(where: \.isPicture) ? ReceiptExport.footerWithPictures : ReceiptExport.footer
    }

    init(task: TaskRecord, problem: String? = nil, picturesFolder: URL = ReceiptView.picturesFolder) {
        self.task = task
        shots = ReceiptShot.all(task.receipt, folder: picturesFolder)
        _problem = ViewState(initialValue: problem)
    }

    var body: some View {
        let r = ReceiptExport(task)
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: Theme.Space.l) {
                    header(r)
                    if !shots.isEmpty {
                        DetailSection(Self.sectionTitles[0]) {
                            HStack(alignment: .top, spacing: Theme.Space.m) {
                                ForEach(shots, id: \.slot) { shotTile($0) }
                            }
                        }
                    }
                    DetailSection(Self.sectionTitles[1]) {
                        if r.steps.isEmpty {
                            Text("No steps recorded.").font(T.secondary).foregroundStyle(P.secondaryText)
                                .frame(minHeight: Theme.Metric.row)
                        }
                        ForEach(Array(r.steps.enumerated()), id: \.1.n) { i, s in
                            // The Policy section lists the command lines; without it, the step shows its own.
                            stepRow(s, showLine: r.policy.isEmpty)
                            if i < r.steps.count - 1 { Divider().padding(.leading, HistoryView.rowTextInset) }
                        }
                    }
                    // Only asks and denials: allowed lines repeat the steps above (the export has them all).
                    let asked = ReceiptExport.notable(r.policy)
                    if let m = r.summary, !asked.isEmpty {
                        DetailSection(Self.askedTitle) {
                            ForEach(Array(asked.enumerated()), id: \.offset) { i, l in
                                policyRow(l)
                                if i < asked.count - 1 { Divider().padding(.leading, HistoryView.rowTextInset) }
                            }
                            if m.lines_left_out > 0 {
                                Text("+\(m.lines_left_out) lines in the brain log").font(T.caption).foregroundStyle(P.secondaryText)
                                    .padding(.top, Theme.Space.xs)
                            }
                        }
                    }
                    if !r.evidence.isEmpty {
                        DetailSection(Self.evidenceTitle) {
                            ForEach(Array(r.evidence.enumerated()), id: \.offset) { _, e in
                                Text(e).font(T.secondary).foregroundStyle(P.text).textSelection(.enabled)
                                    .frame(minHeight: Theme.Metric.row, alignment: .leading)
                                    .help("Text read from the app. SkyDive did not check it.")
                            }
                        }
                    }
                }
                .padding(Theme.Space.xl)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            Divider()
            HStack(spacing: Theme.Space.s) {
                Menu("Export") { ReceiptMenuItems(task: task) { problem = $0 } }
                    .menuStyle(.button)
                    .buttonStyle(.secondaryAction)
                    .fixedSize()
                    .axControl("Export", hint: "Copy the receipt, or save it as text or JSON. Typed text masked, keys redacted.")
                if let why = problem {  // in place of the privacy line, where Export was clicked
                    NoticeRow(.critical, why, actions: [.dismiss { problem = nil }])
                } else {
                    // The privacy line stays in view, next to what it is about.
                    Label(privacyLine, systemImage: "lock")
                        .font(T.caption).foregroundStyle(P.secondaryText).lineLimit(1)
                }
                Spacer(minLength: Theme.Space.s)
                Button("Done") { dismiss() }.buttonStyle(.primaryAction).keyboardShortcut(.defaultAction)
            }
            .padding(Theme.Space.l)
        }
        .frame(width: 560, height: 460)
        .background(P.windowBackground)
        .escapeCloses { dismiss() }
        .announcing(problem)
    }

    func header(_ r: ReceiptExport) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            Text(r.title).font(T.title).foregroundStyle(P.text).lineLimit(2).textSelection(.enabled)
                .accessibilityAddTraits(.isHeader)
            if let e = r.ending, e.status != "done" {
                NoticeRow(Self.tone(e.status), HistoryView.endingWords(e.headline, e.reason))
            } else if let e = r.ending {
                Label {
                    Text(e.reason.isEmpty ? e.headline : HistoryView.endingWords(e.headline, e.reason)).foregroundStyle(P.text)
                } icon: {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(P.accent)  // the teal of every done tick
                }
                .font(T.secondary)
            } else {
                Text("Ended (\(r.state)).").font(T.secondary).foregroundStyle(P.secondaryText)
            }
        }
        .accessibilityElement(children: .contain)
    }

    /// One picture, or a gray box saying why there is none, with the reason
    /// the brain did not keep it in small text. VoiceOver reads it as one
    /// element: "Screen before the first action", and how it is.
    func shotTile(_ s: ReceiptShot) -> some View {
        let shape = RoundedRectangle(cornerRadius: 6, style: .continuous)
        return VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Text(s.title).font(T.caption).foregroundStyle(P.secondaryText)
            if case .picture(let data) = s.look, let image = NSImage(data: data) {
                Image(nsImage: image).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                    .clipShape(shape)
                    .overlay(shape.strokeBorder(P.separator))  // around the picture, not the space beside it
                    .frame(maxWidth: .infinity, maxHeight: Self.shotHeight, alignment: .leading)  // under its label
            } else {
                shape.fill(P.fill)
                    .overlay(Label(s.words ?? "Damaged", systemImage: s.look == .notKept ? "eye.slash" : "photo")
                        .font(T.secondary).foregroundStyle(P.secondaryText))
                    .frame(maxWidth: .infinity).frame(height: Self.shotHeight)
            }
            if let why = s.reason {
                Text(why).font(T.caption).foregroundStyle(P.secondaryText).fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .accessibilityElement(children: .ignore)
        .accessibilityAddTraits(s.isPicture ? .isImage : [])
        .axText(s.spokenLabel, value: s.spokenValue)
    }

    static func tone(_ status: String) -> NoticeTone {
        ["asked", "unverified", "stopped"].contains(status) ? .warning : .critical
    }

    func stepRow(_ s: ReceiptExport.StepLine, showLine: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s) {
            Text("\(s.n)").font(T.caption.monospacedDigit()).foregroundStyle(P.tertiaryText)
                .frame(minWidth: 16, alignment: .trailing)
            VStack(alignment: .leading, spacing: 1) {
                Text(s.words.isEmpty ? s.line : s.words).font(T.body).lineLimit(1)
                if showLine && !s.words.isEmpty && s.words != s.line {
                    Text(s.line).font(T.mono).foregroundStyle(P.secondaryText).lineLimit(1).truncationMode(.middle)
                }
            }
            Spacer(minLength: Theme.Space.s)
            if s.outcome != "ok" && s.outcome != "failed" {
                Text(s.outcome).font(T.caption).foregroundStyle(P.secondaryText)
            }
            Image(systemName: s.outcome == "ok" ? "checkmark" : s.outcome == "failed" ? "xmark" : "circle")
                .font(.system(size: 10, weight: .bold))
                .foregroundStyle(s.outcome == "ok" ? P.accent : s.outcome == "failed" ? P.danger : P.tertiaryText)
            Text(String(format: "%.1f s", s.seconds)).font(T.caption.monospacedDigit()).foregroundStyle(P.secondaryText)
                .frame(minWidth: 40, alignment: .trailing)
        }
        .padding(.vertical, Theme.Space.xs)
        .frame(minHeight: Theme.Metric.row)
        .help(s.line)
        .accessibilityElement(children: .ignore)
        .axText("Step \(s.n), \(s.words.isEmpty ? s.line : s.words)", value: Self.spokenOutcome(s))
    }

    /// "done, 1.2 seconds": the tick or cross in words.
    static func spokenOutcome(_ s: ReceiptExport.StepLine) -> String {
        let outcome = s.outcome == "ok" ? "done" : s.outcome == "failed" ? "failed" : (Step.Status(rawValue: s.outcome)?.words ?? s.outcome)
        return outcome + String(format: ", %.1f seconds", s.seconds)
    }

    func policyRow(_ l: ReceiptExport.PolicyLine) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s) {
            Text("\(l.turn)").font(T.caption.monospacedDigit()).foregroundStyle(P.tertiaryText)
                .frame(minWidth: 16, alignment: .trailing)
            Text(l.line).font(T.mono).foregroundStyle(P.text).lineLimit(1).truncationMode(.middle)
            Spacer(minLength: Theme.Space.s)
            Text("\(l.policy) · \(ReceiptExport.resultWords(l))").font(T.caption)
                .foregroundStyle(l.result == "ok" ? P.secondaryText : P.dangerText).lineLimit(1)
        }
        .frame(minHeight: Theme.Metric.row)
        .accessibilityElement(children: .ignore)
        .axText("Turn \(l.turn), \(l.line)", value: "\(l.policy), \(ReceiptExport.resultWords(l))")
    }
}

/// One of a receipt's two pictures as the sheet shows it (P-25): the
/// picture, or why there is none (missing, damaged, not kept), with the
/// brain's reason for not keeping it.
struct ReceiptShot: Equatable {
    typealias Slot = ReceiptPictureFile.Slot
    enum Look: Equatable {
        case picture(Data)
        case missing  // the file is gone: pruned, another data_dir, or a brain on another Mac
        case damaged
        case notKept
    }

    let slot: Slot
    let look: Look
    /// "A password field may be on screen.", or nil: the box above already says "Not kept".
    let reason: String?
    /// The brain's words, for VoiceOver.
    private let rawReason: String?

    init(slot: Slot, look: Look, reason: String?) {
        self.slot = slot
        self.look = look
        let why = reason?.trimmingCharacters(in: .whitespacesAndNewlines).prefix(300)
        rawReason = why.flatMap { $0.isEmpty ? nil : String($0) }
        self.reason = rawReason.map { why in
            let sentence = why.prefix(1).uppercased() + why.dropFirst()
            return sentence.hasSuffix(".") ? sentence : sentence + "."
        }
    }

    var title: String { slot == .before ? "Before" : "After" }
    var spokenLabel: String { slot == .before ? "Screen before the first action" : "Screen after the last action" }
    var isPicture: Bool { if case .picture = look { return true } else { return false } }

    /// What the box says in place of a picture.
    var words: String? {
        switch look {
        case .picture: return nil
        case .missing: return "Missing"
        case .damaged: return "Damaged"
        case .notKept: return "Not kept"
        }
    }

    var spokenValue: String? {
        switch look {
        case .picture: return nil
        case .missing: return "missing"
        case .damaged: return "damaged"
        case .notKept: return "not kept" + (rawReason.map { ", " + ($0.hasSuffix(".") ? String($0.dropLast()) : $0) } ?? "")
        }
    }

    /// Both pictures of `receipt`, read from `folder`; empty when the
    /// receipt has none (receipt pictures were off).
    static func all(_ receipt: Receipt?, folder: URL) -> [ReceiptShot] {
        guard let p = receipt?.pictures else { return [] }
        return Slot.allCases.map { slot in
            let id = slot == .before ? p.before : p.after
            let why = slot == .before ? p.not_kept?.before : p.not_kept?.after
            guard id != nil else { return ReceiptShot(slot: slot, look: .notKept, reason: why) }
            let look: Look
            switch ReceiptPictureFile.read(id, slot: slot, in: folder) {
            case .picture(let data): look = .picture(data)
            case .missing: look = .missing
            case .damaged: look = .damaged
            }
            return ReceiptShot(slot: slot, look: look, reason: why)
        }
    }
}
