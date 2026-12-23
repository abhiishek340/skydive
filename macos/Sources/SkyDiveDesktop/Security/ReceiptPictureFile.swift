import Darwin
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// Reads a receipt's before or after picture (P-25) from the brain's
/// data_dir/receipt-pictures on this Mac. The brain names pictures by id in
/// `task.receipt`; their bytes never cross the session. The app reads them
/// with the brain's own rules (engine/skydive/storage/pictures.py `path_of`,
/// `load`, `status`):
///
/// - only an id the brain writes (`<date>-<time>-<12 hex>-before|after.jpg`),
///   in its own slot, so a hand-edited History cannot point at another file;
/// - never through a link: the folder is checked with lstat and the file is
///   opened with O_NOFOLLOW (and O_NONBLOCK, so a pipe never blocks);
/// - the folder must be this user's and owner-only (the brain makes it 0700),
///   the file this user's and a plain file;
/// - a file that is gone reads as `missing` (pruned after
///   receipt_pictures_keep_days, a brain with another data_dir, or a brain on
///   another machine), one that is not a whole JPEG as `damaged`.
public enum ReceiptPictureFile {
    public enum Slot: String, CaseIterable, Sendable { case before, after }

    public enum Status: Equatable, Sendable {
        case picture(Data)  // the JPEG's bytes, checked to decode
        case missing
        case damaged
    }

    /// The brain's default data_dir (`~/.skydive`, engine/skydive/system/config.py).
    public static var defaultFolder: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".skydive", isDirectory: true)
            .appendingPathComponent("receipt-pictures", isDirectory: true)
    }

    /// The brain writes at most 640 px wide JPEGs (a few tens of KB); a file
    /// above this is not one of them and is never read into memory.
    public static let maxBytes = 4 * 1024 * 1024
    /// The largest picture decoded, as the brain's MAX_PIXELS.
    public static let maxPixels = 16_000_000

    /// Is `id` one the brain writes for `slot`? Plain ASCII only.
    public static func isID(_ id: String, slot: Slot) -> Bool {
        let u = Array(id.utf8)
        let tail = Array("-\(slot.rawValue).jpg".utf8)
        guard u.count == 8 + 1 + 6 + 1 + 12 + tail.count, Array(u.suffix(tail.count)) == tail else { return false }
        func digits(_ r: Range<Int>) -> Bool { u[r].allSatisfy { $0 >= 0x30 && $0 <= 0x39 } }
        func hex(_ r: Range<Int>) -> Bool { u[r].allSatisfy { ($0 >= 0x30 && $0 <= 0x39) || ($0 >= 0x61 && $0 <= 0x66) } }
        return digits(0..<8) && u[8] == 0x2D && digits(9..<15) && u[15] == 0x2D && hex(16..<28)
    }

    /// The picture `id` names for `slot` in `folder`, or why it cannot be shown.
    public static func read(_ id: String?, slot: Slot, in folder: URL = defaultFolder) -> Status {
        guard let id, isID(id, slot: slot) else { return .missing }
        var dir = stat()
        guard lstat(folder.path, &dir) == 0, (dir.st_mode & S_IFMT) == S_IFDIR,
              dir.st_uid == getuid(), dir.st_mode & 0o077 == 0 else { return .missing }
        let fd = open(folder.appendingPathComponent(id).path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { return .missing }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        var file = stat()
        guard fstat(fd, &file) == 0, (file.st_mode & S_IFMT) == S_IFREG, file.st_uid == getuid() else { return .missing }
        guard file.st_size > 0, file.st_size <= off_t(maxBytes),
              let data = try? handle.read(upToCount: maxBytes + 1), data.count == Int(file.st_size) else { return .damaged }
        return wholeJPEG(data) ? .picture(data) : .damaged
    }

    /// A JPEG that decodes in full and is not too large.
    static func wholeJPEG(_ data: Data) -> Bool {
        guard let src = CGImageSourceCreateWithData(data as CFData, [kCGImageSourceShouldCache: false] as CFDictionary),
              (CGImageSourceGetType(src) as String?) == UTType.jpeg.identifier,
              CGImageSourceGetCount(src) == 1,
              let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
              let w = props[kCGImagePropertyPixelWidth] as? Int, let h = props[kCGImagePropertyPixelHeight] as? Int,
              w > 0, h > 0, w <= maxPixels / h,
              CGImageSourceGetStatusAtIndex(src, 0) == .statusComplete,
              CGImageSourceCreateImageAtIndex(src, 0, [kCGImageSourceShouldCache: false] as CFDictionary) != nil
        else { return false }
        return endsLikeAJPEG(data)
    }

    /// A JPEG cut short decodes with gray at the bottom and ImageIO may
    /// still call it complete; a whole one ends with its EOI marker.
    static func endsLikeAJPEG(_ data: Data) -> Bool {
        data.count >= 4 && data.prefix(2) == Data([0xFF, 0xD8]) && data.suffix(2) == Data([0xFF, 0xD9])
    }
}
