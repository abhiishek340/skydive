import CoreGraphics
import Foundation
import ImageIO
import SkyDiveDesktop
import Testing
import UniformTypeIdentifiers

// P-25, macOS half: the app reads a receipt's before and after pictures
// straight from the brain's data_dir/receipt-pictures (the bytes never cross
// the session), with the brain's own rules (engine/skydive/storage/pictures.py):
// only an id the brain writes, in its own slot, never through a link, from
// an owner-only folder. A file that is gone reads as missing, one that is
// not a whole JPEG as damaged.

private let stem = "20261223-140501-0123456789ab"
private let beforeID = "\(stem)-before.jpg"
private let afterID = "\(stem)-after.jpg"

func receiptTestJPEG(width: Int = 64, height: Int = 40) -> Data {
    let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                        space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
    ctx.setFillColor(CGColor(red: 0.2, green: 0.5, blue: 0.8, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
    let out = NSMutableData()
    let dest = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(dest, ctx.makeImage()!, nil)
    #expect(CGImageDestinationFinalize(dest))
    return out as Data
}

/// An owner-only pictures folder in the temporary folder, as the brain makes it.
private func folder() throws -> URL {
    let d = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-pictures-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    return d
}

private func put(_ data: Data, _ id: String, in d: URL) throws {
    let url = d.appendingPathComponent(id)
    try data.write(to: url)
    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
}

@Suite struct ReceiptPictureFileTests {
    @Test func aPictureTheBrainWroteReadsBack() throws {
        let d = try folder()
        defer { try? FileManager.default.removeItem(at: d) }
        let jpeg = receiptTestJPEG()
        try put(jpeg, beforeID, in: d)
        try put(jpeg, afterID, in: d)
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) == .picture(jpeg))
        #expect(ReceiptPictureFile.read(afterID, slot: .after, in: d) == .picture(jpeg))
    }

    @Test func aMissingFileOrNoIDReadsAsMissing() throws {
        let d = try folder()
        defer { try? FileManager.default.removeItem(at: d) }
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) == .missing)
        #expect(ReceiptPictureFile.read(nil, slot: .before, in: d) == .missing)
        // The folder itself gone (pictures never turned on, or another data_dir).
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d.appendingPathComponent("nope")) == .missing)
    }

    @Test func aFileThatIsNotAWholeJPEGReadsAsDamaged() throws {
        let d = try folder()
        defer { try? FileManager.default.removeItem(at: d) }
        try put(Data("not a jpeg at all".utf8), beforeID, in: d)
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) == .damaged)
        let jpeg = receiptTestJPEG(width: 320, height: 200)
        try put(jpeg.prefix(jpeg.count / 2), afterID, in: d)  // cut short
        #expect(ReceiptPictureFile.read(afterID, slot: .after, in: d) == .damaged)
        try put(Data(), afterID, in: d)
        #expect(ReceiptPictureFile.read(afterID, slot: .after, in: d) == .damaged)
        // A PNG is not what the brain writes.
        let png = NSMutableData()
        let dest = CGImageDestinationCreateWithData(png, UTType.png.identifier as CFString, 1, nil)!
        let src = CGImageSourceCreateWithData(receiptTestJPEG() as CFData, nil)!
        CGImageDestinationAddImage(dest, CGImageSourceCreateImageAtIndex(src, 0, nil)!, nil)
        _ = CGImageDestinationFinalize(dest)
        try put(png as Data, beforeID, in: d)
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) == .damaged)
    }

    @Test func onlyIDsTheBrainWritesAreRead() throws {
        let d = try folder()
        defer { try? FileManager.default.removeItem(at: d) }
        let jpeg = receiptTestJPEG()
        try put(jpeg, beforeID, in: d)
        try put(jpeg, "notes.jpg", in: d)
        let outside = d.deletingLastPathComponent().appendingPathComponent("skydive-secret-\(UUID().uuidString).jpg")
        try jpeg.write(to: outside)
        defer { try? FileManager.default.removeItem(at: outside) }
        for bad in ["../\(outside.lastPathComponent)", outside.path, "notes.jpg", "", "..", beforeID + "/x",
                    String(beforeID.dropLast(4)), " " + beforeID, beforeID.uppercased(), "\(stem)-during.jpg"] {
            #expect(ReceiptPictureFile.read(bad, slot: .before, in: d) == .missing, "\(bad)")
            #expect(!ReceiptPictureFile.isID(bad, slot: .before), "\(bad)")
        }
        // An after picture is never shown as the before one, nor the reverse.
        #expect(ReceiptPictureFile.read(beforeID, slot: .after, in: d) == .missing)
        #expect(ReceiptPictureFile.isID(beforeID, slot: .before) && ReceiptPictureFile.isID(afterID, slot: .after))
    }

    @Test func aLinkIsNeverFollowed() throws {
        let d = try folder()
        defer { try? FileManager.default.removeItem(at: d) }
        let real = d.appendingPathComponent("elsewhere.jpg")
        try receiptTestJPEG().write(to: real)
        try FileManager.default.createSymbolicLink(at: d.appendingPathComponent(beforeID), withDestinationURL: real)
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) == .missing)
        // Nor a linked folder.
        let linked = d.deletingLastPathComponent().appendingPathComponent("skydive-linked-\(UUID().uuidString)")
        try FileManager.default.createSymbolicLink(at: linked, withDestinationURL: d)
        defer { try? FileManager.default.removeItem(at: linked) }
        try put(receiptTestJPEG(), afterID, in: d)
        #expect(ReceiptPictureFile.read(afterID, slot: .after, in: d) != .missing)
        #expect(ReceiptPictureFile.read(afterID, slot: .after, in: linked) == .missing)
    }

    @Test func aFolderOthersCanReachOrAFolderInPlaceOfAFileIsRefused() throws {
        let d = try folder()
        defer { try? FileManager.default.removeItem(at: d) }
        try put(receiptTestJPEG(), beforeID, in: d)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: d.path)
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) == .missing)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: d.path)
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) != .missing)
        try FileManager.default.createDirectory(at: d.appendingPathComponent(afterID), withIntermediateDirectories: false)
        #expect(ReceiptPictureFile.read(afterID, slot: .after, in: d) == .missing)
    }

    @Test func aPipeInPlaceOfAPictureNeverBlocks() throws {
        let d = try folder()
        defer { try? FileManager.default.removeItem(at: d) }
        #expect(mkfifo(d.appendingPathComponent(beforeID).path, 0o600) == 0)
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) == .missing)
    }

    @Test func anOversizedFileIsNotReadIntoMemory() throws {
        let d = try folder()
        defer { try? FileManager.default.removeItem(at: d) }
        var big = receiptTestJPEG()
        big.append(Data(count: ReceiptPictureFile.maxBytes))
        try put(big, beforeID, in: d)
        #expect(ReceiptPictureFile.read(beforeID, slot: .before, in: d) == .damaged)
    }

    @Test func theDefaultFolderIsTheBrainsDefaultDataDir() {
        let home = FileManager.default.homeDirectoryForCurrentUser
        #expect(ReceiptPictureFile.defaultFolder.path == home.appendingPathComponent(".skydive/receipt-pictures").path)
    }
}
