import Foundation

/// Every display in one frame (T7.5, opt-in): the displays as they are
/// arranged, scaled into one picture, black where no display is. The frame's
/// geometry is the displays' bounding box, so `Mapping` turns a pixel of it
/// into a global point unchanged.
public struct DisplayLayout: Equatable, Sendable {
    /// The bounding box of every display, as a display-like geometry.
    public var area: DisplayGeometry
    public var width: Int
    public var height: Int
    /// Display id -> its `[x, y, w, h]` in the frame's pixels.
    public var rects: [(id: UInt32, rect: [Int])]

    public static func == (a: DisplayLayout, b: DisplayLayout) -> Bool {
        a.area == b.area && a.width == b.width && a.height == b.height
            && a.rects.map(\.id) == b.rects.map(\.id) && a.rects.map(\.rect) == b.rects.map(\.rect)
    }

    /// The layout for `displays` (global points), at `pxPerPt` pixels per
    /// point (the sharpest each display's own frame allows) and at most
    /// `maxEdge` pixels on the long side. `id` names the frame's display (the
    /// pointer's).
    public static func of(_ displays: [DisplayGeometry], pxPerPt: Double, maxEdge: Int, id: UInt32) -> DisplayLayout? {
        guard !displays.isEmpty, pxPerPt > 0, maxEdge > 0 else { return nil }
        let x0 = displays.map(\.x).min()!, y0 = displays.map(\.y).min()!
        let x1 = displays.map { $0.x + $0.widthPt }.max()!, y1 = displays.map { $0.y + $0.heightPt }.max()!
        let w = x1 - x0, h = y1 - y0
        guard w > 0, h > 0 else { return nil }
        let s = min(pxPerPt, Double(maxEdge) / max(w, h))
        let fw = max(1, Int((w * s).rounded())), fh = max(1, Int((h * s).rounded()))
        let rects = displays.map { d -> (id: UInt32, rect: [Int]) in
            let px = Int(((d.x - x0) * s).rounded()), py = Int(((d.y - y0) * s).rounded())
            let pw = min(fw - px, Int((d.widthPt * s).rounded())), ph = min(fh - py, Int((d.heightPt * s).rounded()))
            return (d.id, [px, py, pw, ph])
        }
        return DisplayLayout(area: DisplayGeometry(id: id, x: x0, y: y0, widthPt: w, heightPt: h, scale: s),
                             width: fw, height: fh, rects: rects)
    }

    /// The display whose rectangle holds a frame pixel, or nil (a black gap).
    public func display(at x: Int, _ y: Int) -> UInt32? {
        rects.first { r in x >= r.rect[0] && x < r.rect[0] + r.rect[2] && y >= r.rect[1] && y < r.rect[1] + r.rect[3] }?.id
    }

    /// A display frame's changed rect (its own pixels, `[]` = unchanged, nil
    /// = unknown) in this frame's pixels.
    public func changed(_ rect: [Int]?, display id: UInt32, frameWidth: Int, frameHeight: Int) -> [Int]? {
        guard let rect else { return nil }
        if rect.isEmpty { return [] }
        guard rect.count == 4, let r = rects.first(where: { $0.id == id })?.rect, frameWidth > 0, frameHeight > 0 else { return nil }
        let sx = Double(r[2]) / Double(frameWidth), sy = Double(r[3]) / Double(frameHeight)
        let x = r[0] + Int((Double(rect[0]) * sx).rounded(.down)), y = r[1] + Int((Double(rect[1]) * sy).rounded(.down))
        return [x, y, max(1, Int((Double(rect[2]) * sx).rounded(.up))), max(1, Int((Double(rect[3]) * sy).rounded(.up)))]
    }

    /// The pointer's display when it is one of the frame's `shown` displays,
    /// else nil (the frame then names its first display). The brain refuses a
    /// frame whose pointer display is not in its list: one that went quiet
    /// drops out of the frame while the pointer may still be on it.
    public static func pointerDisplay(_ pointer: UInt32?, shown: [DisplayGeometry]) -> UInt32? {
        pointer.flatMap { p in shown.contains { $0.id == p } ? p : nil }
    }

    /// The frame metadata's display list, marking the pointer's display.
    public func frameDisplays(pointer: UInt32?) -> [FrameDisplay] {
        rects.map { FrameDisplay(id: $0.id, rect: $0.rect, pointer: $0.id == pointer) }
    }
}
