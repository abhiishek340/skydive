import CoreGraphics
import Foundation
import ImageIO
import SkyDiveCore
import SkyDiveDesktop
import Testing
import UniformTypeIdentifiers
@testable import SkyDiveApp

// P-25, macOS half: the receipt sheet shows the before and after pictures
// the brain kept (read from this Mac's data_dir/receipt-pictures), says when
// one is missing, damaged or was not kept and why, and Export leaves them out
// unless the user picks "Save Receipt with Pictures…".

private let stem = "20261223-140501-0123456789ab"
private let beforeID = "\(stem)-before.jpg"
private let afterID = "\(stem)-after.jpg"
private let whyNot = "a password field may be on screen"

private func jpeg() -> Data {
    let ctx = CGContext(data: nil, width: 48, height: 30, bitsPerComponent: 8, bytesPerRow: 0,
                        space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
    ctx.setFillColor(CGColor(red: 0.9, green: 0.4, blue: 0.1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: 48, height: 30))
    let out = NSMutableData()
    let dest = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(dest, ctx.makeImage()!, nil)
    _ = CGImageDestinationFinalize(dest)
    return out as Data
}

/// An owner-only pictures folder holding the given pictures.
private func folder(_ files: [String: Data]) throws -> URL {
    let d = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-receipt-pictures-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    for (id, data) in files {
        try data.write(to: d.appendingPathComponent(id))
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: d.appendingPathComponent(id).path)
    }
    return d
}

/// A finished task whose receipt carries `pictures` (a JSON object), or none.
func receiptTask(pictures: String?) throws -> TaskRecord {
    let start = Date(timeIntervalSince1970: 2_000)
    var t = TaskRecord(id: "p1", run: "s_p/1", title: "Open my notes", state: "done", started: start,
                       ended: start.addingTimeInterval(4), mode: "background")
    t.steps = [Step(id: "c1", line: "click 10 10", text: "Clicked Notes", status: .done)]
    t.ending = TaskEnding(status: "done", reason: "Opened")
    let extra = pictures.map { #", "pictures": \#($0)"# } ?? ""
    let json = #"""
    {"request": "Open my notes", "mode": "background", "planner": "fake", "status": "done", "reason": "Opened",
     "turns": 1, "commands": 1, "lines": [{"turn": 1, "line": "click 10 10", "verdict": "allow", "result": "ok"}],
     "lines_left_out": 0, "confirmations": {"asked": 0, "approved": 0}, "done_check": null, "evidence": []\#(extra)}
    """#
    t.receipt = try JSONDecoder().decode(Receipt.self, from: Data(json.utf8))
    return t
}

private let both = #"{"before": "\#(beforeID)", "after": "\#(afterID)"}"#
private let onlyAfter = #"{"before": null, "after": "\#(afterID)", "not_kept": {"before": "\#(whyNot)"}}"#

@Suite struct ReceiptPicturesModelTests {
    @Test func theReceiptKeepsThePictureIDsInHistory() throws {
        let t = try receiptTask(pictures: onlyAfter)
        #expect(t.receipt?.pictures?.after == afterID && t.receipt?.pictures?.before == nil)
        #expect(t.receipt?.pictures?.not_kept?.before == whyNot)
        // history.json keeps the ids (file names), so the sheet can show them later.
        let disk = try JSONDecoder().decode(TaskRecord.self, from: JSONEncoder().encode(t.forDisk))
        #expect(disk.receipt?.pictures == t.receipt?.pictures)
    }

    @Test func bothPicturesAreShownWhenTheirFilesAreHere() throws {
        let data = jpeg()
        let d = try folder([beforeID: data, afterID: data])
        defer { try? FileManager.default.removeItem(at: d) }
        let shots = ReceiptShot.all(try receiptTask(pictures: both).receipt, folder: d)
        #expect(shots.map(\.slot) == [.before, .after])
        #expect(shots.map(\.look) == [.picture(data), .picture(data)])
        #expect(shots.allSatisfy { $0.reason == nil })
        #expect(shots.map(\.spokenLabel) == ["Screen before the first action", "Screen after the last action"])
        #expect(shots.allSatisfy { $0.spokenValue == nil })
    }

    @Test func aMissingOrDamagedPictureSaysSo() throws {
        let d = try folder([afterID: Data("broken".utf8)])
        defer { try? FileManager.default.removeItem(at: d) }
        let shots = ReceiptShot.all(try receiptTask(pictures: both).receipt, folder: d)
        #expect(shots.map(\.look) == [.missing, .damaged])
        #expect(shots.map(\.words) == ["Missing", "Damaged"])
        #expect(shots.map(\.spokenValue) == ["missing", "damaged"])
    }

    @Test func aPictureNotKeptShowsWhyInSmallText() throws {
        let d = try folder([afterID: jpeg()])
        defer { try? FileManager.default.removeItem(at: d) }
        let shots = ReceiptShot.all(try receiptTask(pictures: onlyAfter).receipt, folder: d)
        // The box says "Not kept"; the line under it gives only the reason, as a sentence.
        #expect(shots[0].look == .notKept && shots[0].words == "Not kept")
        #expect(shots[0].reason == whyNot.prefix(1).uppercased() + whyNot.dropFirst() + ".")
        #expect(shots[0].reason?.contains("Not kept") == false)
        #expect(shots[0].spokenValue == "not kept, \(whyNot)")
        if case .picture = shots[1].look {} else { Issue.record("the after picture should show") }
        // Not kept with no reason given: still says it was not kept.
        let bare = ReceiptShot.all(try receiptTask(pictures: #"{"before": null, "after": null}"#).receipt, folder: d)
        #expect(bare.map(\.look) == [.notKept, .notKept] && bare.allSatisfy { $0.reason == nil })
        #expect(bare.map(\.words) == ["Not kept", "Not kept"])
    }

    @Test func thePrivacyLineNeverSaysNoScreenshotsAboveAPicture() throws {
        let d = try folder([afterID: jpeg()])
        defer { try? FileManager.default.removeItem(at: d) }
        let shown = ReceiptView(task: try receiptTask(pictures: both), picturesFolder: d)
        #expect(shown.privacyLine == ReceiptExport.footerWithPictures)
        let none = ReceiptView(task: try receiptTask(pictures: #"{"before": null, "after": null}"#), picturesFolder: d)
        #expect(none.privacyLine == ReceiptExport.footer)
        let off = ReceiptView(task: try receiptTask(pictures: nil), picturesFolder: d)
        #expect(off.privacyLine == ReceiptExport.footer)
    }

    @Test func noPicturesSectionWithoutPictures() throws {
        let d = try folder([:])
        defer { try? FileManager.default.removeItem(at: d) }
        #expect(ReceiptShot.all(try receiptTask(pictures: nil).receipt, folder: d).isEmpty)
        #expect(ReceiptShot.all(nil, folder: d).isEmpty)
    }

    @Test func anIDThatIsAPathIsNeverRead() throws {
        let d = try folder([beforeID: jpeg()])
        defer { try? FileManager.default.removeItem(at: d) }
        // A hand-edited history.json: a path in place of an id, or the slots swapped.
        let edited = #"{"before": "../../.ssh/id_ed25519", "after": "\#(beforeID)"}"#
        let shots = ReceiptShot.all(try receiptTask(pictures: edited).receipt, folder: d)
        #expect(shots.map(\.look) == [.missing, .missing])
    }

    // MARK: Export

    @Test func exportLeavesThePicturesOutByDefault() throws {
        let data = jpeg()
        let d = try folder([beforeID: data, afterID: data])
        defer { try? FileManager.default.removeItem(at: d) }
        let t = try receiptTask(pictures: both)
        let e = ReceiptExport(t)
        let base64 = data.base64EncodedString()
        for out in [e.text, e.json, ReceiptFormat.text.render(e), ReceiptFormat.json.render(e)] {
            #expect(!out.contains(beforeID) && !out.contains(afterID) && !out.contains(String(base64.prefix(40))))
        }
        let obj = try #require(try JSONSerialization.jsonObject(with: Data(e.json.utf8)) as? [String: Any])
        #expect(obj["pictures"] == nil)
        #expect(e.text.hasSuffix(ReceiptExport.footer + "\n"))  // "No screenshots." stays true
    }

    @Test func savingWithPicturesEmbedsOnlyWhatLoads() throws {
        let data = jpeg()
        let d = try folder([beforeID: data])
        defer { try? FileManager.default.removeItem(at: d) }
        let t = try receiptTask(pictures: both)
        let e = try #require(ReceiptExport.withPictures(t, folder: d))
        let obj = try #require(try JSONSerialization.jsonObject(with: Data(e.json.utf8)) as? [String: Any])
        let shots = try #require(obj["pictures"] as? [String: String])
        #expect(shots == ["before": "data:image/jpeg;base64," + data.base64EncodedString()])
        #expect(!e.json.contains(beforeID) && !e.json.contains(d.path))
        // Nothing to embed: nothing to save, and the menu says so.
        let gone = try folder([:])
        defer { try? FileManager.default.removeItem(at: gone) }
        #expect(ReceiptExport.withPictures(t, folder: gone) == nil)
        #expect(ReceiptExport.withPictures(try receiptTask(pictures: nil), folder: d) == nil)
    }

    @Test func theExplicitChoiceIsOfferedOnlyForAReceiptWithPictures() throws {
        #expect(ReceiptMenuItems.offersPictures(try receiptTask(pictures: both)))
        #expect(ReceiptMenuItems.offersPictures(try receiptTask(pictures: onlyAfter)))
        #expect(!ReceiptMenuItems.offersPictures(try receiptTask(pictures: #"{"before": null, "after": null}"#)))
        #expect(!ReceiptMenuItems.offersPictures(try receiptTask(pictures: nil)))
        #expect(ReceiptFormat.json.fileName(started: Date(timeIntervalSince1970: 0), withPictures: true).hasSuffix(" with pictures.json"))
    }
}

/// The receipt sheet's section titles follow the app's Title Case
/// ("Recent Tasks", "On This Mac", "Up Next"), in a few words.
@Test func receiptSectionTitlesAreTitleCase() {
    let small: Set<String> = ["a", "an", "and", "or", "of", "the", "to", "in", "on"]
    for title in ReceiptView.sectionTitles {
        for word in title.split(separator: " ").map({ $0.trimmingCharacters(in: CharacterSet(charactersIn: "()")) })
        where !small.contains(word) {
            #expect(word.first?.isUppercase == true, "\(title): \(word)")
        }
        #expect(title.split(separator: " ").count <= 3, "\(title)")
    }
}
