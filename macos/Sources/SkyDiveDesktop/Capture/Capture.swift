import CoreImage
import CoreMedia
import Foundation
import SkyDiveCore
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

/// One encoded screen frame, ready for the wire.
public struct CapturedFrame: Sendable {
    public var jpeg: Data
    public var seq: UInt32
    public var ts: Double
    public var width: Int
    public var height: Int
    /// The screen area this frame shows: the whole display, or (when cropped
    /// to the target app) the app's windows, as a display-like geometry so
    /// `Mapping` works unchanged.
    public var display: DisplayGeometry
    public var changedRect: [Int]?
    public var cropped = false
    /// Target-app capture: how many of the app's windows the frame shows.
    public var windows: Int?
    /// When ScreenCaptureKit captured the pixels (session clock, at most `ts`);
    /// nil when unknown, e.g. the gray placeholder frame.
    public var captured: Double?
    /// All displays in one frame (T7.5): where each display sits in it.
    public var displays: [FrameDisplay]?
    /// Password fields in the frame, `[x, y, w, h]` in its pixels
    /// (`SecureFields.pixelRects`); nil when none are known.
    public var secureRects: [[Int]]?
    /// A picture taken for the brain's media.frame.request (never on the
    /// wire): the all-displays composer sends it even when nothing changed.
    var fresh = false

    public var mapping: Mapping { Mapping(shotW: width, shotH: height, display: display) }
    public var meta: FrameMeta {
        FrameMeta(seq: seq, width: width, height: height, display: display.id, scale: display.scale, changedRect: changedRect,
                  region: cropped ? [display.x, display.y, display.widthPt, display.heightPt] : nil, windows: windows,
                  captured: captured.map { min($0, ts) }, displays: displays, secureRects: secureRects)
    }
}

public struct CaptureOptions: Sendable {
    public var maxFPS: Double = 4
    public var maxEdge: Int = 1280
    public var jpegQuality: Double = 0.7
    /// Send at least one frame this often even when nothing changed (s).
    public var heartbeat: Double = 1.0
    /// Let the model see SkyDive's own windows (overlay, popover).
    public var includeOwnWindows = false
    /// `screen`: the whole display, every window. `app` (Private mode): only
    /// `targetApp`'s windows, masked; nothing at all without a target app.
    public var mode: CaptureMode = .defaultMode
    /// The app input is aimed at (name, bundle id or pid). In `app` mode
    /// only its windows are captured, at their screen positions.
    public var targetApp: String?
    /// Private mode with a target app: mask, crop and bind to its process.
    public var guardsFrames: Bool { mode.guardsFrames(targetApp: targetApp) }
    /// How long a just-launched target app gets to appear on screen.
    public var targetWait: Double = 5
    /// With a target app, crop frames to the bounding box of its windows
    /// instead of sending the whole display with everything else black.
    /// Fewer pixels to encode and upload, fewer image tokens, and larger
    /// targets for the model to point at. The window mask still applies.
    public var cropToTarget = true
    public var displayID: CGDirectDisplayID = CGMainDisplayID()
    /// Apps the user marked never touch (T7.4): left out of the capture
    /// filter and their windows painted black in every whole-screen frame.
    public var neverTouch = NeverTouchList()
    /// Screen mode with two or more displays: every display in one frame,
    /// as they are arranged (T7.5). Off: the display the pointer is on.
    public var allDisplays = false
    /// The long-edge cap of an all-displays frame.
    public var allDisplaysMaxEdge = 2560
    public init() {}
}

/// Continuous ScreenCaptureKit capture of one display, change-gated by
/// SCFrameStatus plus a cheap luma diff, downscaled, JPEG, session-clock
/// timestamped, with strictly increasing sequence numbers.
public final class ScreenCapturer: NSObject, SCStreamOutput, SCStreamDelegate {
    public let options: CaptureOptions
    let clock: SessionClock
    let onFrame: (CapturedFrame) -> Void
    public var onError: ((String) -> Void)?
    /// Diagnostics (target window changes, region switches), logged only,
    /// never sent to the brain.
    public var onLog: ((String) -> Void)?
    /// Set by `start` (any thread), read on the capture queue, cleared by
    /// `stop` (main thread, or the capture queue when the app exits): behind
    /// `stopLock` (B-M4).
    var stream: SCStream? {
        get { stopLock.withLock { _stream } }
        set { stopLock.withLock { _stream = newValue } }
    }
    private var _stream: SCStream?
    let queue = DispatchQueue(label: "skydive.perception")
    var gate = FrameDeliveryGate()
    var seq: UInt32 = 0
    var lastSent: Double = -1
    let ci = CIContext(options: [.cacheIntermediates: false])
    var display: DisplayGeometry
    public private(set) var framesSeen = 0
    public private(set) var framesSent = 0

    public init(options: CaptureOptions, clock: SessionClock, onFrame: @escaping (CapturedFrame) -> Void) {
        self.options = options
        self.clock = clock
        self.onFrame = onFrame
        self.display = Displays.geometry(for: options.displayID)
        self.fullDisplay = display
    }

    public static var hasPermission: Bool { CGPreflightScreenCaptureAccess() }

    /// The running process for `targetApp`: a pid, or the same lookup the
    /// executor uses (bundle id, then name), so capture and input agree on
    /// one process even when a second instance of the app is running.
    static func targetProcess(_ target: String) -> NSRunningApplication? {
        if let pid = Int32(target) { return NSRunningApplication(processIdentifier: pid) }
        return Apps.find(target)
    }

    /// The target's SCRunningApplication, matched by pid, when that process
    /// has a normal window on screen (all of its windows are searched).
    static func capturableApp(pid: pid_t, in content: SCShareableContent) -> SCRunningApplication? {
        let wins = content.windows.compactMap { w in
            w.owningApplication.map { CaptureSource.Window(pid: $0.processID, onScreen: w.isOnScreen, layer: w.windowLayer) }
        }
        guard CaptureSource.capturable(pid: pid, windows: wins) else { return nil }
        return content.applications.first { $0.processID == pid }
    }

    /// All displays in one frame: a child capture per display (screen mode,
    /// whole display each, change-gated on its own), composed on `composeQueue`.
    var children: [ScreenCapturer] = []
    var parts: [UInt32: CapturedFrame] = [:]  // composeQueue only
    var composedOnce = false  // composeQueue only: the first frame waits for every display
    let composeQueue = DispatchQueue(label: "skydive.perception.compose")

    public func start() async throws {
        if options.allDisplays, options.mode == .screen {
            let displays = Displays.all()
            if displays.count > 1 { return try await startAllDisplays(displays) }
        }
        var content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        // A just-launched app can take a moment to appear in the shareable
        // content. Wait for it; never fall back to the whole display, or the
        // model would see everything else on screen.
        var targetApp: SCRunningApplication?
        var running: NSRunningApplication?
        if options.mode == .app, let target = options.targetApp {
            let deadline = Date().addingTimeInterval(options.targetWait)
            while true {
                running = Self.targetProcess(target)
                if let pid = running?.processIdentifier { targetApp = Self.capturableApp(pid: pid, in: content) }
                if targetApp != nil || Date() >= deadline { break }
                try await Task.sleep(nanoseconds: 250_000_000)
                content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
            }
        }
        if stopped { throw Self.stoppedError }  // stop() during the startup wait
        let plan = CaptureSource.choose(mode: options.mode, targetApp: options.targetApp, appCapturable: targetApp != nil)
        if plan == .refuse {
            let why = options.targetApp.map { "target app '\($0)' has no capturable window; not capturing anything else" }
                ?? "Private mode needs an app to share; not capturing anything"
            throw NSError(domain: "SkyDive", code: 2, userInfo: [NSLocalizedDescriptionKey: why])
        }
        // With a target app, capture the display that holds its first
        // on-screen window (it may live on a secondary display).
        var displayID = options.displayID
        if let app = targetApp, let w = content.windows.first(where: {
            $0.owningApplication?.processID == app.processID && $0.isOnScreen && $0.windowLayer == 0
        }), let d = content.displays.first(where: { $0.frame.contains(CGPoint(x: w.frame.midX, y: w.frame.midY)) }) {
            displayID = d.displayID
        }
        guard let scDisplay = content.displays.first(where: { $0.displayID == displayID }) ?? content.displays.first else {
            throw NSError(domain: "SkyDive", code: 1, userInfo: [NSLocalizedDescriptionKey: "no display to capture"])
        }
        fullDisplay = Displays.geometry(for: scDisplay.displayID)
        display = fullDisplay
        let me = ProcessInfo.processInfo.processIdentifier
        let filter: SCContentFilter
        switch plan {
        case .targetApp:
            // Bind to this process instance (pid + start time) for the whole
            // capture; a later owner of the same pid is never captured.
            guard let app = targetApp, let id = ProcessIdentity.of(app.processID) else { throw Self.stoppedError }
            filter = SCContentFilter(display: scDisplay, including: [app], exceptingWindows: [])
            bound = id
            // Crop only here, to the process matched and bound above.
            if options.cropToTarget {
                targetPID = id.pid
                if let r = Self.appRegion(pid: id.pid, in: fullDisplay) { display = r }
                onLog?("capture region \(Self.describe(display)); windows: \(Self.regionWindows(pid: id.pid))")
            }
        case .display:
            // Whole display: only in screen mode, never in Private mode.
            guard options.mode == .screen else { throw Self.stoppedError }
            filter = Self.displayFilter(scDisplay, content: content, includeOwn: options.includeOwnWindows, me: me,
                                        neverTouch: options.neverTouch)
            followDrawLayer(scDisplay)
        case .refuse:
            throw Self.stoppedError  // handled above; never capture on refuse
        }
        let s = SCStream(filter: filter, configuration: configuration(for: display), delegate: self)
        try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        if stopped { throw Self.stoppedError }
        try await s.startCapture()
        stream = s
        stopLock.withLock { _filter = filter }
        startQuietHeartbeat()
        // Frames may already be arriving: capture-queue state changes there.
        queue.sync { lastRegionCheck = clock.now() }
        if stopped { stop() }  // stop() raced the asynchronous start
    }

    static let stoppedError = NSError(domain: "SkyDive", code: 3, userInfo: [NSLocalizedDescriptionKey: "capture stopped"])

    func startAllDisplays(_ displays: [DisplayGeometry]) async throws {
        var made: [ScreenCapturer] = []
        for d in displays {
            var o = options
            o.allDisplays = false
            o.displayID = d.id
            let c = ScreenCapturer(options: o, clock: clock) { [weak self] f in self?.compose(f) }
            c.onError = onError
            c.onLog = onLog
            // One display's stream ending ends the composed capture.
            c.onStreamDied = { [weak self] why in self?.streamDied(why, logged: true) }  // the child logged it
            made.append(c)
        }
        stopLock.withLock { children = made }
        onLog?("capture: all \(displays.count) displays in one frame")
        do {
            for c in made {
                if stopped { throw Self.stoppedError }
                try await c.start()
            }
        } catch {
            made.forEach { $0.stop() }
            throw error
        }
        if stopped { made.forEach { $0.stop() } }
    }

    /// Hands a display's frame to `composeQueue`.
    func compose(_ f: CapturedFrame) {
        composeQueue.async { self.part(f) }
    }

    /// A display's frame arrived (composeQueue): once every display has one,
    /// send them as one frame. Unchanged heartbeats go out only as often as a
    /// single display's would.
    func part(_ f: CapturedFrame) {
        guard !stopped else { return }
        parts[f.display.id] = f
        let kids = stopLock.withLock { children }
        var all = kids.compactMap { parts[$0.options.displayID] }
        if !composedOnce {
            guard all.count == kids.count, !all.isEmpty else { return }
            composedOnce = true
        }
        // A display whose capture went quiet (unplugged, asleep) drops out
        // instead of freezing its last picture into every frame.
        let newest = all.map(\.ts).max() ?? 0
        all = all.filter { newest - $0.ts < 3 * max(options.heartbeat, 0.5) }
        guard !all.isEmpty else { return }
        if f.changedRect == [], !f.fresh, clock.now() - lastSent < options.heartbeat { return }
        let pointer = DisplayLayout.pointerDisplay(Displays.containing(Displays.pointer)?.id, shown: all.map(\.display))
        let pxPerPt = all.map { Double($0.width) / max(1, $0.display.widthPt) }.min() ?? 1
        guard let layout = DisplayLayout.of(all.map(\.display), pxPerPt: pxPerPt,
                                            maxEdge: min(options.allDisplaysMaxEdge, options.maxEdge * all.count),
                                            id: pointer ?? all[0].display.id),
              let jpeg = Self.compose(all.map { p in (p.jpeg, layout.rects.first { $0.id == p.display.id }?.rect ?? []) },
                                      width: layout.width, height: layout.height, quality: options.jpegQuality)
        else { return }
        let changed = layout.changed(f.changedRect, display: f.display.id, frameWidth: f.width, frameHeight: f.height)
        // Conservative: the oldest display's capture time (nil if any is unknown).
        let captured = all.allSatisfy { $0.captured != nil } ? all.compactMap(\.captured).min() : nil
        guard !stopped else { return }
        send(jpeg, width: layout.width, height: layout.height, changed: changed, area: layout.area, windows: nil,
             captured: captured, displays: layout.frameDisplays(pointer: pointer))
    }

    /// One frame from display JPEGs placed at their rects (frame pixels,
    /// top-left origin), black elsewhere.
    static func compose(_ parts: [(jpeg: Data, rect: [Int])], width: Int, height: Int, quality: Double) -> Data? {
        guard width > 0, height > 0,
              let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
        else { return nil }
        ctx.setFillColor(CGColor(red: 0, green: 0, blue: 0, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        ctx.interpolationQuality = .high
        for p in parts where p.rect.count == 4 {
            guard let src = CGImageSourceCreateWithData(p.jpeg as CFData, nil), let img = CGImageSourceCreateImageAtIndex(src, 0, nil)
            else { continue }
            let r = p.rect
            ctx.draw(img, in: CGRect(x: r[0], y: height - r[1] - r[3], width: r[2], height: r[3]))  // CG is bottom-left
        }
        guard let cg = ctx.makeImage() else { return nil }
        return jpeg(cg, quality: quality)
    }

    /// Set once by stop() (or when the bound process goes away); no frame is
    /// emitted afterwards.
    private let stopLock = NSLock()
    private var _stopped = false
    var stopped: Bool { stopLock.withLock { _stopped } }

    var fullDisplay: DisplayGeometry
    var targetPID: pid_t?
    var lastRegionCheck: Double = 0

    func configuration(for area: DisplayGeometry) -> SCStreamConfiguration {
        let cfg = SCStreamConfiguration()
        let (w, h) = Mapping.frameSize(widthPt: area.widthPt, heightPt: area.heightPt, scale: area.scale, maxEdge: options.maxEdge)
        cfg.width = w
        cfg.height = h
        if area != fullDisplay {
            cfg.sourceRect = CGRect(x: area.x - fullDisplay.x, y: area.y - fullDisplay.y, width: area.widthPt, height: area.heightPt)
        }
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: CMTimeScale(max(1, options.maxFPS.rounded())))
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.showsCursor = true
        cfg.queueDepth = 3
        return cfg
    }

    /// The crop for `pid`: the bounding box of exactly the windows the mask
    /// keeps (on-screen, layer 0; `windowBounds`), padded and clipped to the
    /// display. Nil when the app shows no such window there.
    ///
    /// It used to take every window of the process in any state and most
    /// layers, so a popup opened by typing, the capture indicator or a window
    /// on another Space could stretch the crop (872x776, 1280x439 seen live)
    /// while the mask still blacked those windows out.
    public static func appRegion(pid: pid_t, in display: DisplayGeometry, pad: Double = 8) -> DisplayGeometry? {
        CaptureSource.cropRegion(windows: windowBounds(pid: pid), display: display, pad: pad)
    }

    /// Follow the target app's windows (moved, resized, a dialog opened).
    /// Runs on the capture queue at most once a second.
    func refreshRegionIfDue() {
        guard let pid = targetPID, let s = stream, !regionPending, clock.now() - lastRegionCheck >= 1 else { return }
        lastRegionCheck = clock.now()
        if let onLog {
            // Diagnostics: every change in the process's windows (any layer,
            // on screen or not), even when the crop does not move.
            let wins = Self.regionWindows(pid: pid)
            if wins != lastWindowsLogged {
                lastWindowsLogged = wins
                onLog("capture windows: \(wins)")
            }
        }
        // No window to crop to (closed, minimised, screen locked): keep the
        // current crop instead of widening to the whole display. The mask
        // drops frames that show no window anyway.
        guard let next = Self.appRegion(pid: pid, in: fullDisplay), next != display else { return }
        onLog?("capture region \(Self.describe(display)) -> \(Self.describe(next))")
        // Until the new configuration is live, frames are dropped; afterwards
        // only frames captured after the switch (and of the new size) are
        // used, so no frame is masked or mapped with the other geometry.
        regionPending = true
        s.updateConfiguration(configuration(for: next)) { [weak self] error in
            guard let self else { return }
            let applied = mach_absolute_time()
            self.queue.async {
                if error == nil {
                    self.display = next
                    self.regionSince = applied
                    self.gate.reset()
                }
                self.regionPending = false
            }
        }
    }

    static func describe(_ g: DisplayGeometry) -> String {
        "\(Int(g.x)),\(Int(g.y)) \(Int(g.widthPt))x\(Int(g.heightPt))pt"
    }

    var lastWindowsLogged = ""

    /// Diagnostics: every window of `pid` (any layer, on screen or not), with
    /// the fields that decide whether the mask and crop (windowBounds) count it.
    static func regionWindows(pid: pid_t) -> String {
        guard let list = CGWindowListCopyWindowInfo([.optionAll, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        else { return "?" }
        return list.compactMap { w -> String? in
            guard (w[kCGWindowOwnerPID as String] as? Int).map(pid_t.init) == pid,
                  let b = w[kCGWindowBounds as String] as? NSDictionary,
                  let r = CGRect(dictionaryRepresentation: b as CFDictionary), r.width >= 8, r.height >= 8 else { return nil }
            let layer = w[kCGWindowLayer as String] as? Int ?? -1
            let on = w[kCGWindowIsOnscreen as String] as? Bool ?? false
            let alpha = w[kCGWindowAlpha as String] as? Double ?? 1
            return "[layer \(layer) onscreen \(on) alpha \(alpha) \(Int(r.minX)),\(Int(r.minY)) \(Int(r.width))x\(Int(r.height))]"
        }.joined(separator: " ")
    }

    /// Capture-queue state for region switches (see refreshRegionIfDue).
    var regionPending = false
    var regionSince: UInt64 = 0

    /// The geometry `pb` was captured with, or nil when the frame may belong
    /// to a configuration other than the current one.
    func geometry(of pb: CVPixelBuffer, displayTime: UInt64?) -> DisplayGeometry? {
        if regionPending { return nil }
        if let t = displayTime, t < regionSince { return nil }
        let (w, h) = Mapping.frameSize(widthPt: display.widthPt, heightPt: display.heightPt, scale: display.scale, maxEdge: options.maxEdge)
        guard CVPixelBufferGetWidth(pb) == w, CVPixelBufferGetHeight(pb) == h else { return nil }
        return display
    }

    /// The whole display, with SkyDive's own windows left out except the
    /// drawing layer while the model may see its drawings (OwnWindowFilter).
    static func displayFilter(_ d: SCDisplay, content: SCShareableContent, includeOwn: Bool, me: pid_t,
                              neverTouch: NeverTouchList = NeverTouchList()) -> SCContentFilter {
        let layer = OwnWindows.drawLayer()
        let choice = OwnWindowFilter.choose(includeOwn: includeOwn, drawVisible: layer.visible, drawWindows: layer.ids)
        // Never-touch apps are never rendered into a frame (and painted black
        // over in emit(), for one that opens after this filter was built).
        let barred = content.applications.filter { neverTouch.matches(name: $0.applicationName, bundleID: $0.bundleIdentifier) }
        switch choice {
        case .excludeApp(let except):
            let own = content.applications.filter { $0.processID == me }
            let keep = content.windows.filter { except.contains($0.windowID) }
            return SCContentFilter(display: d, excludingApplications: own + barred, exceptingWindows: keep)
        case .excludeWindows(let ids):
            if !barred.isEmpty {
                let pids = Set(barred.map(\.processID))
                let windows = content.windows.filter { ids.contains($0.windowID) || $0.owningApplication.map { pids.contains($0.processID) } == true }
                return SCContentFilter(display: d, excludingWindows: windows)
            }
            return SCContentFilter(display: d, excludingWindows: content.windows.filter { ids.contains($0.windowID) })
        }
    }

    /// Added by `start`, removed by `stop`, on different threads: behind `stopLock`.
    private var drawObserver: NSObjectProtocol?

    /// The drawing panels were rebuilt or the user hid or showed them to the
    /// model: rebuild the filter of a running full-display capture.
    func followDrawLayer(_ d: SCDisplay) {
        guard stopLock.withLock({ drawObserver == nil && !_stopped }) else { return }
        let includeOwn = options.includeOwnWindows
        let observer = NotificationCenter.default.addObserver(forName: DrawOverlayController.windowsChanged, object: nil,
                                                              queue: .main) { [weak self] _ in
            guard let self, let s = self.stream else { return }
            Task {
                guard let content = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
                else { return }
                let me = ProcessInfo.processInfo.processIdentifier
                let filter = Self.displayFilter(d, content: content, includeOwn: includeOwn, me: me, neverTouch: self.options.neverTouch)
                guard (try? await s.updateContentFilter(filter)) != nil else { return }
                self.stopLock.withLock { if !self._stopped { self._filter = filter } }  // a new picture uses the same filter
            }
        }
        // A stop that came meanwhile never sees this observer: take it back.
        let kept = stopLock.withLock {
            guard drawObserver == nil, !_stopped else { return false }
            drawObserver = observer
            return true
        }
        if !kept { NotificationCenter.default.removeObserver(observer) }
    }

    /// Main thread, or the capture queue when the bound app exits.
    public func stop() {
        let (observer, s, kids, quiet): (NSObjectProtocol?, SCStream?, [ScreenCapturer], DispatchSourceTimer?) = stopLock.withLock {
            _stopped = true
            defer {
                drawObserver = nil
                _stream = nil
                _filter = nil
                _quiet = nil
            }
            return (drawObserver, _stream, children, _quiet)
        }
        quiet?.cancel()
        if let observer { NotificationCenter.default.removeObserver(observer) }
        kids.forEach { $0.stop() }
        Task { try? await s?.stopCapture() }
    }

    /// The target process instance this capture is bound to (nil without a
    /// target app). Set by `start`, read on the main thread and the capture
    /// queue: behind `stopLock`.
    var bound: ProcessIdentity? {
        get { stopLock.withLock { _bound } }
        set { stopLock.withLock { _bound = newValue } }
    }
    private var _bound: ProcessIdentity?

    public func stream(_ stream: SCStream, didStopWithError error: Error) {
        streamDied("capture stopped: \(error.localizedDescription)")
    }

    /// ScreenCaptureKit ended the stream on its own (a display went away, the
    /// system revoked capture, the capture service restarted): no more frames
    /// come. Stop for good, so nothing of this capture runs on, and tell the
    /// session (`onStreamDied`), which marks itself not capturing and drops
    /// the frame mappings so no pointer line is aimed with a frozen frame.
    /// Only the first report counts; a stop asked for first reports nothing.
    /// Any thread (ScreenCaptureKit's delegate queue).
    func streamDied(_ why: String, logged: Bool = false) {
        let first = stopLock.withLock { () -> Bool in
            guard !_stopped, !_died else { return false }
            _died = true
            return true
        }
        guard first else { return }
        stop()
        if !logged { onError?(why) }
        onStreamDied?(why)
    }

    /// Called once, on any thread, when the stream ended on its own (`streamDied`).
    public var onStreamDied: ((String) -> Void)?
    private var _died = false  // behind stopLock

    public func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sb.isValid, let pb = sb.imageBuffer else { return }
        refreshRegionIfDue()
        let info = (CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]])?.first
        // This frame's own geometry: masking and mapping never use another config's.
        let displayTime = (info?[.displayTime] as? NSNumber)?.uint64Value
        guard let area = geometry(of: pb, displayTime: displayTime) else { return }
        // When these pixels were on screen (an idle frame: nothing changed
        // since), so the brain can place the frame after an input it saw
        // posted even when the frame beats that input's acknowledgement.
        let captured = displayTime.flatMap { clock.at(hostTicks: $0) }
        // Only complete frames carry new pixels; idle/blank/suspended do not.
        if let raw = info?[.status] as? Int, let status = SCFrameStatus(rawValue: raw) {
            noteStatus(status)
            if status != .complete {
                if status != .idle { return }
                heartbeatIfDue(pb, area: area, captured: captured)
                return
            }
        }
        framesSeen += 1
        let w = CVPixelBufferGetWidth(pb), h = CVPixelBufferGetHeight(pb)
        guard let grid = Self.grid(of: pb) else { return }
        // An empty rect marks a heartbeat: same picture, nothing to re-check.
        // A change whose JPEG never went out is retried (FrameDeliveryGate).
        gate.complete(grid, width: w, height: h, heartbeatDue: clock.now() - lastSent >= options.heartbeat) { rect in
            emit(pb, width: w, height: h, changed: rect, area: area, captured: captured)
        }
    }

    static func grid(of pb: CVPixelBuffer) -> [UInt8]? {
        let w = CVPixelBufferGetWidth(pb), h = CVPixelBufferGetHeight(pb)
        CVPixelBufferLockBaseAddress(pb, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pb, .readOnly) }
        return CVPixelBufferGetBaseAddress(pb).map {
            FrameGate.grid(bytes: $0, width: w, height: h, bytesPerRow: CVPixelBufferGetBytesPerRow(pb))
        }
    }

    // MARK: a still screen (quiet stream) and new pictures on request

    /// ScreenCaptureKit sends nothing for a window or screen that does not
    /// change, often not even idle frames, so the heartbeat cannot wait for
    /// a frame: the brain then took a healthy, still capture for a stopped
    /// one ("The screen stopped updating for 14 s"). While the stream runs,
    /// this timer repeats the last frame once `heartbeat` passes without one:
    /// the same JPEG, `changed_rect` [] and the old picture's `captured`,
    /// never a later one, so the brain knows how old the picture is and asks
    /// for a new one (`captureFresh`) before it plans on it. The timer ends
    /// with the stream (stop(), streamDied) and does nothing while
    /// ScreenCaptureKit reports no picture (blank, suspended, stopped), after
    /// a change that never went out, or (Private mode) while the bound app
    /// has no window or is gone: a capture that really stopped still looks
    /// stopped to the brain.
    func startQuietHeartbeat() {
        let tick = max(0.02, min(0.25, options.heartbeat / 4))
        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now() + tick, repeating: tick, leeway: .milliseconds(20))
        t.setEventHandler { [weak self] in self?.quietTick() }
        t.resume()
        let kept = stopLock.withLock { () -> Bool in
            guard !_stopped, _quiet == nil else { return false }
            _quiet = t
            return true
        }
        if !kept { t.cancel() }
    }

    /// The quiet-stream timer, and the stream's filter for new pictures:
    /// set by `start`, cleared by `stop`, behind `stopLock`.
    private var _quiet: DispatchSourceTimer?
    private var _filter: SCContentFilter?

    /// The last frame this capturer sent, repeated by the quiet heartbeat
    /// (capture queue).
    struct LastFrame {
        var jpeg: Data
        var width: Int, height: Int
        var area: DisplayGeometry
        var windows: Int?
        var captured: Double?
        var ts: Double
        var displays: [FrameDisplay]?
    }
    var lastOut: LastFrame?
    /// False while ScreenCaptureKit's newest frame status says it has no
    /// picture (capture queue).
    var hasPicture = true

    /// Capture queue: ScreenCaptureKit's status for the newest frame.
    func noteStatus(_ status: SCFrameStatus) {
        switch status {
        case .complete, .idle, .started: hasPicture = true
        case .blank, .suspended, .stopped: hasPicture = false
        @unknown default: break
        }
    }

    /// Capture queue, from the quiet-stream timer.
    func quietTick() {
        guard !stopped, hasPicture, !gate.hasMissedChange, let last = lastOut,
              clock.now() - lastSent >= options.heartbeat else { return }
        if options.guardsFrames {
            // As emit(): only while the bound process lives and shows a window.
            guard let id = bound, boundAlive(id), !Self.windowBounds(pid: id.pid).isEmpty else { return }
        }
        send(last.jpeg, width: last.width, height: last.height, changed: [], area: last.area, windows: last.windows,
             captured: last.captured ?? last.ts, displays: last.displays)
    }

    /// The brain's media.frame.request: the newest picture is too old to plan
    /// on. Take a new one now (SCScreenshotManager, with the stream's own
    /// filter and configuration) and send it, even when nothing changed, with
    /// `captured` set to when it was asked for. Never the old picture: when
    /// no new one can be taken nothing is sent, and the brain stops as for a
    /// stalled feed. Any thread.
    public func captureFresh() {
        let kids = stopLock.withLock { children }
        if !kids.isEmpty {
            kids.forEach { $0.captureFresh() }  // all displays: each display's own picture, composed in part()
            return
        }
        guard let filter = stopLock.withLock({ _stopped ? nil : _filter }) else { return }
        queue.async { [self] in
            guard !stopped, !regionPending else { return }  // the region's own first frame is new anyway
            let area = display, asked = clock.now()
            SCScreenshotManager.captureSampleBuffer(contentFilter: filter, configuration: configuration(for: area)) { [weak self] sb, error in
                guard let self else { return }
                let pb = sb?.imageBuffer
                self.queue.async {
                    guard let pb else {
                        self.onLog?("capture: no new picture (\((error as NSError?)?.code ?? 0))")
                        return
                    }
                    self.freshPicture(pb, area: area, asked: asked)
                }
            }
        }
    }

    /// Capture queue: send a picture taken for media.frame.request through the
    /// usual change gate and mask, whether or not it changed.
    func freshPicture(_ pb: CVPixelBuffer, area: DisplayGeometry, asked: Double) {
        // The capture region moved since it was asked for: this picture
        // belongs to the old one (the stream's next frame is new anyway).
        guard !stopped, geometry(of: pb, displayTime: nil) == area, let grid = Self.grid(of: pb) else { return }
        let w = CVPixelBufferGetWidth(pb), h = CVPixelBufferGetHeight(pb)
        gate.complete(grid, width: w, height: h, heartbeatDue: true) { rect in
            emit(pb, width: w, height: h, changed: rect, area: area, captured: asked, fresh: true)
        }
    }

    func heartbeatIfDue(_ pb: CVPixelBuffer, area: DisplayGeometry, captured: Double? = nil) {
        guard clock.now() - lastSent >= options.heartbeat else { return }
        let w = CVPixelBufferGetWidth(pb), h = CVPixelBufferGetHeight(pb)
        gate.idleHeartbeat(width: w, height: h) { rect in
            emit(pb, width: w, height: h, changed: rect, area: area, captured: captured)
        }
    }

    /// True when the frame went out.
    @discardableResult
    func emit(_ pb: CVPixelBuffer, width: Int, height: Int, changed: [Int]?, area: DisplayGeometry, captured: Double? = nil,
              fresh: Bool = false) -> Bool {
        guard !stopped else { return false }
        let jpeg: Data?
        var windows: Int?
        if options.guardsFrames {
            // Private mode: only while the bound process instance is
            // alive, and only the pixels inside its own window rectangles,
            // whatever the capture filter returned. No window here: send nothing.
            guard let id = bound, boundAlive(id) else { return false }
            guard let out = Self.maskedJPEG(CIImage(cvPixelBuffer: pb), windows: Self.windowBounds(pid: id.pid),
                                            width: width, height: height, area: area, quality: options.jpegQuality, context: ci)
            else { return false }
            windows = out.windows
            jpeg = out.jpeg
            // The process may have exited while encoding: drop the frame.
            guard boundAlive(id) else { return false }
        } else if !options.neverTouch.isEmpty {
            // Whole screen: never-touch apps' windows go out black (T7.4).
            let rects = CaptureSource.maskRects(windows: Self.neverTouchWindows(options.neverTouch),
                                                mapping: Mapping(shotW: width, shotH: height, display: area))
            jpeg = Self.jpeg(Self.blackedOut(CIImage(cvPixelBuffer: pb), rects: rects, height: height),
                             quality: options.jpegQuality, context: ci)
        } else {
            jpeg = Self.jpeg(pb, quality: options.jpegQuality, context: ci)
        }
        guard let jpeg, !stopped else { return false }
        send(jpeg, width: width, height: height, changed: changed, area: area, windows: windows, captured: captured, fresh: fresh)
        return true
    }

    /// True while the bound process still runs under its pid. Once it exits
    /// (or the pid now belongs to another process) capture stops for good:
    /// a relaunch needs an explicit new session.
    func boundAlive(_ id: ProcessIdentity) -> Bool {
        if ProcessIdentity.stillBound(id, current: ProcessIdentity.of(id.pid)) { return true }
        stop()
        onError?("capture stopped: the target app exited")
        return false
    }

    /// On-screen normal windows of one process, Quartz global points.
    static func windowBounds(pid: pid_t) -> [(x: Double, y: Double, w: Double, h: Double)] {
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return []
        }
        return info.compactMap { w in
            guard (w[kCGWindowOwnerPID as String] as? pid_t) == pid, (w[kCGWindowLayer as String] as? Int) == 0,
                  let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { return nil }
            return (Double(b["X"] ?? 0), Double(b["Y"] ?? 0), Double(b["Width"] ?? 0), Double(b["Height"] ?? 0))
        }
    }

    /// The pure part of emit() for target-app capture: black out everything
    /// outside the app's window rectangles (Quartz points) in a frame showing
    /// `area`, then encode. Nil when no window is in the frame (send nothing).
    static func maskedJPEG(_ img: CIImage, windows: [(x: Double, y: Double, w: Double, h: Double)], width: Int, height: Int,
                           area: DisplayGeometry, quality: Double, context: CIContext) -> (jpeg: Data, windows: Int)? {
        let rects = CaptureSource.maskRects(windows: windows, mapping: Mapping(shotW: width, shotH: height, display: area))
        guard !rects.isEmpty, let data = jpeg(masked(img, rects: rects, height: height), quality: quality, context: context) else {
            return nil
        }
        return (data, rects.count)
    }

    /// On-screen windows (Quartz global points, any layer) of apps on the
    /// never-touch list.
    static func neverTouchWindows(_ list: NeverTouchList) -> [(x: Double, y: Double, w: Double, h: Double)] {
        guard !list.isEmpty,
              let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        else { return [] }
        var barred: [pid_t: Bool] = [:]
        return info.compactMap { w in
            guard let pid = (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value,
                  let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { return nil }
            let hit = barred[pid] ?? {
                let app = NSRunningApplication(processIdentifier: pid)
                let v = list.matches(name: app?.localizedName ?? (w[kCGWindowOwnerName as String] as? String), bundleID: app?.bundleIdentifier)
                barred[pid] = v
                return v
            }()
            return hit ? (Double(b["X"] ?? 0), Double(b["Y"] ?? 0), Double(b["Width"] ?? 0), Double(b["Height"] ?? 0)) : nil
        }
    }

    /// `img` with `rects` (frame pixels, top-left origin) painted black, each
    /// grown by a pixel for scaling and JPEG bleed at the edge.
    static func blackedOut(_ img: CIImage, rects: [[Int]], height: Int) -> CIImage {
        var out = img
        for r in rects {
            let ci = CGRect(x: r[0] - 1, y: height - r[1] - r[3] - 1, width: r[2] + 2, height: r[3] + 2)  // CI is bottom-left
            out = CIImage(color: .black).cropped(to: ci.intersection(img.extent)).composited(over: out)
        }
        return out.cropped(to: img.extent)
    }

    /// Black frame with only `rects` (frame pixels, top-left origin) copied in.
    static func masked(_ img: CIImage, rects: [[Int]], height: Int) -> CIImage {
        var out = CIImage(color: .black).cropped(to: img.extent)
        for r in rects {
            let ci = CGRect(x: r[0], y: height - r[1] - r[3], width: r[2], height: r[3])  // CI is bottom-left
            out = img.cropped(to: ci).composited(over: out)
        }
        return out
    }

    func send(_ jpeg: Data, width: Int, height: Int, changed: [Int]?, area: DisplayGeometry, windows: Int?, captured: Double? = nil,
              displays: [FrameDisplay]? = nil, fresh: Bool = false) {
        seq &+= 1
        let ts = clock.now()
        lastSent = ts
        framesSent += 1
        lastOut = LastFrame(jpeg: jpeg, width: width, height: height, area: area, windows: windows, captured: captured, ts: ts,
                            displays: displays)
        var f = CapturedFrame(jpeg: jpeg, seq: seq, ts: ts, width: width, height: height, display: area, changedRect: changed,
                              cropped: area != fullDisplay, windows: windows, captured: captured)
        f.displays = displays
        f.fresh = fresh
        onFrame(f)
    }

    static func jpeg(_ pb: CVPixelBuffer, quality: Double, context: CIContext) -> Data? {
        jpeg(CIImage(cvPixelBuffer: pb), quality: quality, context: context)
    }

    static func jpeg(_ img: CIImage, quality: Double, context: CIContext) -> Data? {
        guard let cg = context.createCGImage(img, from: img.extent) else { return nil }
        return jpeg(cg, quality: quality)
    }

    static func jpeg(_ cg: CGImage, quality: Double) -> Data? {
        let data = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(dest, cg, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
        return CGImageDestinationFinalize(dest) ? data as Data : nil
    }
}
