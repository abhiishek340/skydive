#!/usr/bin/env swift
// Generate SkyDive's macOS AppIcon.icns: the delta-wing mark on a teal-to-indigo sky.
// Usage: swift macos/scripts/make_icon.swift [output.icns]
import AppKit
import CoreGraphics
import Foundation

let outPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "macos/Resources/AppIcon.icns"

func color(_ hex: UInt32, alpha: CGFloat = 1.0) -> CGColor {
    CGColor(
        colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!,
        components: [
            CGFloat((hex >> 16) & 0xFF) / 255.0,
            CGFloat((hex >> 8) & 0xFF) / 255.0,
            CGFloat(hex & 0xFF) / 255.0,
            alpha,
        ]
    )!
}

func drawIcon(size px: Int) -> NSBitmapImageRep {
    let s = CGFloat(px)
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8, samplesPerPixel: 4,
        hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
    )!
    rep.size = NSSize(width: s, height: s)
    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!.cgContext
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!
    // Top-left origin, like SwiftUI, so the mark's coordinates match MarkShape.
    ctx.translateBy(x: 0, y: s)
    ctx.scaleBy(x: 1, y: -1)

    // macOS icon grid: ~9.8% margin, rounded square.
    let inset = s * (100.0 / 1024.0)
    let box = CGRect(x: inset, y: inset, width: s - 2 * inset, height: s - 2 * inset)
    let radius = box.width * 0.225
    let tile = CGPath(roundedRect: box, cornerWidth: radius, cornerHeight: radius, transform: nil)

    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.016), blur: s * 0.03, color: color(0x000000, alpha: 0.30))
    ctx.addPath(tile)
    ctx.setFillColor(color(0x0C1430))
    ctx.fillPath()
    ctx.restoreGState()

    ctx.saveGState()
    ctx.addPath(tile)
    ctx.clip()
    // Sky: teal at the top left into deep indigo at the bottom right.
    let sky = CGGradient(colorsSpace: cs, colors: [color(0x18B6C2), color(0x2F5FD0), color(0x1B1F6E)] as CFArray,
                         locations: [0.0, 0.55, 1.0])!
    ctx.drawLinearGradient(sky, start: CGPoint(x: box.minX, y: box.minY), end: CGPoint(x: box.maxX, y: box.maxY), options: [])
    // A low horizon glow the mark dives toward.
    let glowCenter = CGPoint(x: box.midX + box.width * 0.22, y: box.maxY - box.height * 0.08)
    let glow = CGGradient(colorsSpace: cs, colors: [color(0x9AF2F5, alpha: 0.45), color(0x9AF2F5, alpha: 0.0)] as CFArray,
                          locations: [0.0, 1.0])!
    ctx.drawRadialGradient(glow, startCenter: glowCenter, startRadius: 0, endCenter: glowCenter,
                           endRadius: box.width * 0.62, options: [])
    // Rim.
    ctx.addPath(tile)
    ctx.setStrokeColor(color(0xFFFFFF, alpha: 0.16))
    ctx.setLineWidth(max(1.0, s * 0.008))
    ctx.strokePath()

    // The mark (SkyDiveMark in SkyDiveCore: a 28-unit box, tip at (3, 3)).
    let outline: [(CGFloat, CGFloat)] = [(3, 3), (25, 12.5), (14.5, 14.5), (12.5, 25)]
    let markBox = box.width * 0.62
    let origin = CGPoint(x: box.midX - markBox * 0.52, y: box.midY - markBox * 0.52)
    let k = markBox / 28.0
    func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: origin.x + x * k, y: origin.y + y * k) }

    // Two motion streaks trailing behind the wings, along the line of flight.
    ctx.saveGState()
    ctx.setLineCap(.round)
    for (a, b, alpha, width) in [((17.5, 20.5), (23.0, 26.0), CGFloat(0.55), CGFloat(1.6)),
                                  ((20.5, 17.5), (26.0, 23.0), CGFloat(0.32), CGFloat(1.2))] {
        ctx.setStrokeColor(color(0xFFFFFF, alpha: alpha))
        ctx.setLineWidth(width * k)
        ctx.move(to: pt(CGFloat(a.0), CGFloat(a.1)))
        ctx.addLine(to: pt(CGFloat(b.0), CGFloat(b.1)))
        ctx.strokePath()
    }
    ctx.restoreGState()

    let mark = CGMutablePath()
    for (i, v) in outline.enumerated() {
        if i == 0 { mark.move(to: pt(v.0, v.1)) } else { mark.addLine(to: pt(v.0, v.1)) }
    }
    mark.closeSubpath()
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.012), blur: s * 0.03, color: color(0x0A1240, alpha: 0.45))
    ctx.addPath(mark)
    ctx.setFillColor(color(0xFFFFFF))
    ctx.fillPath()
    ctx.restoreGState()
    // Lit right wing for depth.
    let wing = CGMutablePath()
    wing.move(to: pt(3, 3)); wing.addLine(to: pt(25, 12.5)); wing.addLine(to: pt(14.5, 14.5)); wing.closeSubpath()
    ctx.addPath(wing)
    ctx.setFillColor(color(0xD6F6F8))
    ctx.fillPath()

    ctx.restoreGState()
    NSGraphicsContext.restoreGraphicsState()
    return rep
}

let fm = FileManager.default
let tmpDir = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("SkyDive-\(ProcessInfo.processInfo.processIdentifier).iconset")
try? fm.removeItem(at: tmpDir)
try fm.createDirectory(at: tmpDir, withIntermediateDirectories: true)

// iconset names: icon_<pt>x<pt>.png and the 2x variant with an "@2x" suffix.
let specs: [(String, Int)] = [16, 32, 128, 256, 512].flatMap { pt in
    [1, 2].map { scale in ("icon_\(pt)x\(pt)\(scale == 2 ? "@" + "2x" : "").png", pt * scale) }
}

for (name, px) in specs {
    let rep = drawIcon(size: px)
    let data = rep.representation(using: .png, properties: [:])!
    try data.write(to: tmpDir.appendingPathComponent(name))
}

let outURL = URL(fileURLWithPath: outPath)
try fm.createDirectory(at: outURL.deletingLastPathComponent(), withIntermediateDirectories: true)

let proc = Process()
proc.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
proc.arguments = ["-c", "icns", tmpDir.path, "-o", outURL.path]
try proc.run()
proc.waitUntilExit()
guard proc.terminationStatus == 0 else {
    fputs("iconutil failed with status \(proc.terminationStatus)\n", stderr)
    exit(1)
}

// Keep a 512px preview copy only if SKYDIVE_ICON_PREVIEW is set.
if let preview = ProcessInfo.processInfo.environment["SKYDIVE_ICON_PREVIEW"], !preview.isEmpty {
    try? fm.removeItem(atPath: preview)
    try fm.copyItem(at: tmpDir.appendingPathComponent("icon_512x512.png"), to: URL(fileURLWithPath: preview))
}

try? fm.removeItem(at: tmpDir)
print("wrote \(outURL.path)")
