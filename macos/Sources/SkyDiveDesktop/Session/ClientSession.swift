import AppKit
import Foundation
import SkyDiveCore

public struct SessionConfig {
    public var brainURL = URL(string: SkyDive.defaultBrainURL)!
    /// This brain run's session token (SessionAuth). Set: session.create
    /// carries a proof and nothing streams until the brain proves it back.
    /// nil: an older or remote brain without a known token (no handshake).
    public var sessionToken: String?
    /// Background (acting, pointer untouched) by default; Dry-run on request.
    public var mode: InputMode = .background
    public var driveConsent = false
    public var targetApp: String?
    /// `screen` (default): stream the whole display. `app`: Private mode.
    public var captureMode: CaptureMode = .defaultMode
    /// Ask before sending, deleting, paying or entering credentials. Off: never ask.
    public var confirmations = true
    /// How long the confirmation pill waits before answering no. The brain's
    /// countdown is a backstop (it keeps the request open longer); Settings
    /// picks this shorter one. 10 matches the old hard cap.
    public var confirmCountdown: Double = 10
    public var capture = CaptureOptions()
    /// Private mode with a target app: frames, element tables, AX answers and
    /// the reported frontmost app stay limited to that app.
    public var isPrivate: Bool { captureMode.guardsFrames(targetApp: targetApp) }
    public var captureEnabled = true
    /// Without an overlay (skydive-agent), confirmations are answered by this policy.
    public var autoConfirm: Bool? = nil
    public var staleMs: Double = 1500
    /// The companion flies to each pointer or element action. It flies
    /// alongside the action: the action never waits for it to land.
    public var flyToTargets = true
    /// Stop a running command when the user touches the mouse or keyboard.
    /// nil = by mode: on for drive and dry-run, off for background (the user
    /// keeps working while SkyDive acts inside another app; Esc twice still
    /// stops everything).
    public var interruptOnUserInput: Bool? = nil
    /// Guide never acts, so the user's own clicks (following the pointer)
    /// never stop it.
    public var interruptsOnInput: Bool { interruptOnUserInput ?? (mode != .background && mode != .guide) }
    /// How much pointer motion counts as a takeover (Settings > Safety).
    /// Applies in Drive and Dry-run; Background keeps Standard.
    public var pointerTolerance: PointerTolerance = .standard
    public var takeoverTolerance: PointerTolerance { pointerTolerance.effective(for: mode) }
    /// Live mode: play the agent's voice (brain -> client PCM). Off for skydive-agent.
    public var speakLive = false
    /// Spoken `say` lines (Settings > Voice). nil = silent (skydive-agent default).
    public var speech: SpeechSettings?
    /// The OpenAI key for the optional cloud voice, read only when it is picked.
    public var speechKey: () -> String? = { nil }
    /// Install the listen-only takeover tap. Drive always installs it; only
    /// the app's `--self-test` (a dry run) turns it off, so the test never
    /// asks for Input Monitoring.
    public var inputTap = true
    /// With capture off: send a plain gray frame twice a second instead of
    /// the screen. Only the app's `--self-test` uses it, with the scripted
    /// Demo model (which never looks at the frame), so the test proves the
    /// brain and the session without recording anything.
    public var blankFrames = false
    /// The app lists paused waiting requests and can start them, so the brain
    /// gives it the requests that waited before a restart (queue_restore,
    /// P-30). Off for skydive-agent and the app's `--self-test`.
    public var restoresQueue = false
    /// The model sees its own drawings in the frames (Settings > Drawings,
    /// on by default). Full-screen capture only: Private mode frames never
    /// hold the drawing layer.
    public var drawingsVisible = true
    /// The user's never-touch apps (Settings). The client enforces them
    /// itself, added to the brain's list in session.created: a brain this
    /// app did not start never got them.
    public var neverTouch: [String] = []
    public init() {}
}

/// Where Guide showed something, in global points (for logs and tests).
public struct GuideMark: Equatable, Sendable {
    public var kind: String  // point | clear | a draw shape (box, circle, arrow, step, answer...)
    public var point: CGPoint?
    public var rect: CGRect?
    public var label: String?
    public init(kind: String, point: CGPoint? = nil, rect: CGRect? = nil, label: String? = nil) {
        self.kind = kind
        self.point = point
        self.rect = rect
        self.label = label
    }
}

/// What the UI (or skydive-agent) hears about. All callbacks run on the main queue.
public struct SessionEvents {
    public var log: (String) -> Void = { _ in }
    public var connected: (SessionCreated) -> Void = { _ in }
    public var disconnected: (String) -> Void = { _ in }
    public var label: (LabelUpdated) -> Void = { _ in }
    public var task: (TaskUpdated) -> Void = { _ in }
    public var clock: (ClockReport) -> Void = { _ in }
    public var say: (String) -> Void = { _ in }
    public var error: (ErrorEvent) -> Void = { _ in }
    public var commandDone: (WireCommand, ExecOutcome) -> Void = { _, _ in }
    public var safety: (SafetyEvent, Bool) -> Void = { _, _ in }  // (event, finished)
    public var frame: (CapturedFrame) -> Void = { _ in }
    public var liveState: (LiveState) -> Void = { _ in }
    public var liveTranscript: (LiveTranscript) -> Void = { _ in }
    public var liveActivity: (LiveActivity) -> Void = { _ in }
    public var handsFree: (HandsFreeState) -> Void = { _ in }
    public var receipt: (TaskReceipt) -> Void = { _ in }
    public var watch: (WatchUpdated) -> Void = { _ in }
    /// A client.state went to the brain (only when it changed). For the
    /// headless client's log; the app does not use it.
    public var stateSent: (ClientState) -> Void = { _ in }
    /// Esc was pressed (once or twice): hands-free turns off (T9.8).
    public var escape: () -> Void = {}
    public var voiceHeard: (VoiceHeard) -> Void = { _ in }
    public var axQuery: (AXQuery, Int, Double) -> Void = { _, _, _ in }  // (query, elements, ms)
    /// Background mode runs without the takeover tap (no Input Monitoring):
    /// the words to keep on screen for the whole session (S-07).
    public var takeoverOff: (String) -> Void = { _ in }
    /// Accessibility came or went after session.create said otherwise
    /// (true: it is on now). The capabilities the brain plans with no longer
    /// match: the app opens a new session. Once per change.
    public var accessibilityChanged: (Bool) -> Void = { _ in }
    /// A point or ink line was shown on the overlay.
    public var guide: (GuideMark) -> Void = { _ in }
    public init() {}
}

/// The client half of PROTOCOL.md: streams frames up, runs commands down,
/// acknowledges every line, NACKs on user input, releases held input on stop.
public final class ClientSession {
    public let config: SessionConfig
    /// Pill timeout, copied from `config` so Settings can change it on the
    /// session that is already open.
    public var confirmCountdown: Double
    /// Live voice playback, copied from `config` so turning spoken replies off
    /// in Settings silences the session that is already open.
    public var speakLive: Bool { didSet { if oldValue, !speakLive { voice.flush() } } }
    public var events = SessionEvents()
    public let clock = SessionClock()
    public let executor: Executor
    public let connection: BrainConnection
    public let overlay: OverlayController?
    public private(set) var sessionID: String?
    /// The nonce sent in session.create while the brain's proof is awaited.
    private(set) var authNonce: String?
    public static let unverifiedBrain = "Another brain is on this port and couldn't prove it's SkyDive's, so nothing was sent. Quit it, or restart it with `skydive serve`."
    public private(set) var busy = false
    public private(set) var stopped = false
    private var planning = false
    private var takeoverPending = false
    var acceptsTakeover: Bool {
        config.interruptsOnInput && !takeoverPending && !stopped &&
            (planning || busy || !executor.held.isEmpty)
    }
    var capturer: ScreenCapturer?
    var tap: UserInputTap?
    var history: FrameHistory
    var frames: [UInt32: Mapping] = [:]
    var latest: Mapping?
    /// Runs dry-run commands. Internal so tests can read what it recorded.
    let simulation = Executor(mode: .dryRun)
    /// Changes on every stop. A command checks it on the executor queue right
    /// before it runs, and `halt` changes it before it queues the release on
    /// that queue, so a command still queued when the user stops never posts
    /// input.
    private var generation: UUID {
        get { generationLock.withLock { _generation } }
        set { generationLock.withLock { _generation = newValue } }
    }
    private var _generation = UUID()
    private let generationLock = NSLock()

    func backend(for command: WireCommand) -> Executor? {
        guard !stopped else { return nil }
        if command.mode == InputMode.dryRun.rawValue { return simulation }
        guard command.mode == config.mode.rawValue,
              config.mode != .drive || config.driveConsent else { return nil }
        return executor
    }

    var queue: [WireCommand] = []
    var inFlight: WireCommand?
    /// cmd_id of the `wait` running off the input queue, which a
    /// `computer.commands.cancel` may end early.
    var waitingCmd: String?
    let work = DispatchQueue(label: "skydive.exec")
    let axWork = DispatchQueue(label: "skydive.ax")
    public private(set) var live: LiveState?
    lazy var voice = VoicePlayer()
    var lastState: ClientState?
    var lastFocus: (role: String, title: String, context: String)?
    var lastFocusAfter: String?  // the last command run when `lastFocus` was read
    /// The newest read of the focused window's title (P-14), read with the
    /// focus, and what decides the title `client.state` carries.
    var lastTitleRead: WindowTitleRead?
    var titleReporter = WindowTitleReporter()
    var lastRanCmd: String?  // cmd_id of the last command this client finished
    var readingFocus = false
    var stateTimer: Timer?

    /// Speaks `say` lines; nil = silent. Replaceable (tests use a fake).
    public var speaker: SpeechEngine?

    /// For a drawing at a point: the window under it (the drawing follows it)
    /// and the password fields of the app to check (frames only). Tests
    /// replace it so they never read the real screen.
    public var drawLookup: (_ at: CGPoint, _ pid: pid_t?, _ window: Bool) -> (window: (id: UInt32, origin: CGPoint, pid: pid_t)?, fields: [CGRect]) = { p, pid, window in
        let win = window ? DrawOverlayController.window(at: p) : nil
        let owner = pid ?? win?.pid
        return (win, owner.map { SecureFields.rects(pid: $0) } ?? [])
    }

    public init(config: SessionConfig, overlay: OverlayController? = nil) {
        self.config = config
        confirmCountdown = config.confirmCountdown
        speakLive = config.speakLive
        self.overlay = overlay
        executor = Executor(mode: config.mode, targetApp: config.targetApp, clock: clock)
        executor.restrictClicksToTarget = config.captureMode.restrictsClicks(targetApp: config.targetApp)
        // The Settings list holds from the start: a brain that sends commands
        // before session.created (or never sends it) cannot get past it.
        neverTouch = NeverTouchList(config.neverTouch)
        executor.neverTouch = neverTouch
        simulation.neverTouch = neverTouch  // Dry Run refuses the same apps the real run would
        simulation.targetApp = config.targetApp  // element commands check the target even in dry-run
        connection = BrainConnection(url: config.brainURL)
        history = FrameHistory(staleMs: config.staleMs)
        let browser: () -> URL? = { [weak self] in
            guard let self, let target = self.config.targetApp else { return nil }
            let bound = self.capturer?.bound
            guard !self.config.isPrivate || bound != nil,
                  let bundle = AXSearch.app(target: target, bound: bound)?.bundleURL?.standardizedFileURL else { return nil }
            // Only an app registered for both web schemes, never an arbitrary URL handler.
            for scheme in ["https", "http"] {
                guard let sample = URL(string: "\(scheme)://example.com"),
                      NSWorkspace.shared.urlsForApplications(toOpen: sample).contains(where: { $0.standardizedFileURL == bundle })
                else { return nil }
            }
            return bundle
        }
        executor.targetBrowser = browser
        simulation.targetBrowser = browser
        if let s = config.speech { setSpeech(s, key: config.speechKey) }
        work.setSpecific(key: Self.workKey, value: ObjectIdentifier(self))
    }

    /// Swap the voice (Settings > Voice changed): stops the old one first.
    public func setSpeech(_ settings: SpeechSettings?, key: () -> String?) {
        speaker?.stop()
        speaker = settings.flatMap { Speech.make($0, openAIKey: key) }
        if let cloud = speaker as? OpenAISpeech {
            cloud.onError = { [weak self] m in DispatchQueue.main.async { self?.events.log(m) } }
        }
    }

    /// Silence now (talk shortcut, Esc). Queued lines are dropped too.
    public func stopSpeaking() { speaker?.stop() }
    /// A spoken reply is playing (barge-in, T9.8).
    public var speaking: Bool { speaker?.speaking ?? false }
    /// The screen is locked or the session inactive (T11.3): reported in client.state.
    public var screenLocked = false

    /// One Esc: stop talking and wipe the drawings (the brain hears it).
    /// Esc twice still stops everything.
    func escapePressed() {
        stopSpeaking()
        events.escape()
        overlay?.model.clearInk()
        overlay?.drawing.store.clear(byUser: true)
    }

    /// Whether this process has Accessibility (macOS Privacy & Security).
    /// Without it no element, focus or password field can be read, so the
    /// client claims none of that (`accessibilityCapabilities`) and sends no
    /// element tables. Tests replace it.
    public var axTrusted: () -> Bool = { AXPermission.trusted }
    /// What session.create said: whether the client had Accessibility (nil
    /// before it went). Element tables go only to a session told it gets them.
    public private(set) var declaredAccessibility: Bool?
    /// The last Accessibility state `accessibilityChanged` reported.
    private var reportedAccessibility: Bool?
    /// Capabilities that read other apps through Accessibility.
    public static let accessibilityCapabilities: Set<String> = [EventType.axQuery, EventType.axElements, "ax.elements.screen", "secure_rects"]

    /// What this client tells the brain it can do.
    var capabilities: [String] { capabilities(accessibility: axTrusted()) }

    func capabilities(accessibility: Bool) -> [String] {
        let c = allCapabilities
        return accessibility ? c : c.filter { !Self.accessibilityCapabilities.contains($0) }
    }

    private var allCapabilities: [String] {
        // never_touch: this client blacks out and refuses the apps the brain
        // lists in session.created, and streams nothing before it.
        // routines: this client sends its saved routines (routines.set) and
        // offers the brain's routine candidates for the user to save.
        var c = SkyDive.capabilities + ["never_touch", "voice_confirm", "hands_free", "voice_transcript", "receipts", "watchers", "routines"]
        if config.restoresQueue { c.append("queue_restore") }
        // frame.request: this client takes a new picture when the brain asks
        // (media.frame.request), since a still screen sends only heartbeats
        // that repeat the last one (ScreenCapturer.quietTick).
        if config.captureEnabled { c.append("frame.request") }
        // ax.elements.screen: on the whole screen (no target app) this client
        // sends the frontmost app's element table, naming the app.
        if config.captureEnabled { c.append("ax.elements.screen") }
        // secure_rects: each frame's meta lists the password fields read for
        // it (Accessibility), so the brain may keep a frame that shows none
        // as a receipt picture, on this Mac only (P-25).
        if config.captureEnabled && readsSecureFields() { c.append("secure_rects") }  // dropped without Accessibility
        if overlay != nil {
            c.append("draw")
            if config.drawingsVisible && config.captureMode == .screen && !config.isPrivate { c.append("draw.visible") }
        }
        return c
    }

    // MARK: - Lifecycle

    public func start() {
        KeyboardLayout.shared.warmUp()
        connection.onOpen = { [weak self] in self?.opened() }
        connection.onEvent = { [weak self] in self?.handle($0) }
        connection.onMedia = { [weak self] m in
            guard let self, m.kind == .voice, self.speakLive, !self.stopped, self.authNonce == nil else { return }
            self.voice.play(m.payload)
        }
        connection.onClose = { [weak self] why in
            self?.events.disconnected(why)
            self?.close()
        }
        // Connect only after the takeover tap is installed in drive mode.
        if config.inputTap || config.mode == .drive {
            let t = UserInputTap(clock: clock)
            t.tolerance = config.takeoverTolerance
            t.agentBusy = { [weak self] in self?.acceptsTakeover ?? false }
            t.onDecision = { [weak self] d, _ in
                DispatchQueue.main.async { self?.userInput(d) }
            }
            t.onEscape = { [weak self] in
                DispatchQueue.main.async { self?.escapePressed() }
            }
            if !t.start() {
                if config.mode == .drive {
                    events.disconnected("Drive needs Input Monitoring")
                    return
                }
                events.log("input tap unavailable; user takeover detection is off")
                if let note = Self.takeoverOffNote(mode: config.mode) { events.takeoverOff(note) }
            }
            tap = t
        } else {
            events.log("input tap off for this session")
        }
        connection.connect()
        overlay?.model.onStop = { [weak self] in self?.userStop() }
        overlay?.model.onConfirm = { [weak self] id, ok in
            self?.send(EventType.confirmReply, ConfirmReply(confirmID: id, approved: ok))
        }
        overlay?.model.onConfirmTimedOut = { [weak self] id in
            self?.send(EventType.confirmReply, ConfirmReply(confirmID: id, approved: false, timedOut: true))
        }
        overlay?.drawing.store.onEvent = { [weak self] e in
            guard let self, !self.stopped else { return }
            self.send(EventType.drawEvent, e)
        }
        installCrashRelease()
    }

    public func close() {
        stopped = true
        connection.onEvent = nil
        connection.onOpen = nil
        connection.onClose = nil
        halt(nack: nil)
        appObservers.forEach { NSWorkspace.shared.notificationCenter.removeObserver($0) }
        appObservers.removeAll()
        capturing = true  // no more retries
        capturer?.stop()
        tap?.stop()
        stateTimer?.invalidate()
        blankTimer?.invalidate()
        connection.close()
    }

    func opened() {
        let displays = Displays.all().map(Displays.info)
        var claim: SessionAuthClaim?
        if let token = config.sessionToken {
            let nonce = SessionAuth.newNonce()
            authNonce = nonce
            claim = SessionAuth.claim(token: token, nonce: nonce)
            connection.onlyEventTypes = [EventType.sessionCreate]
        }
        let trusted = axTrusted()
        declaredAccessibility = trusted
        reportedAccessibility = trusted
        if !trusted { events.log("Accessibility is off: no element tables, focus or password fields for the brain") }
        let create = SessionCreate(displays: displays, mode: config.mode, inputBackend: executor.inputBackend, targetApp: config.targetApp,
                                   capture: config.captureMode, confirmations: config.confirmations,
                                   capabilities: capabilities(accessibility: trusted), auth: claim)
        var data = (try? JSONValue.from(create)) ?? [:]
        if case .object(var o) = data {
            o["drive_consent"] = .bool(config.driveConsent)
            data = .object(o)
        }
        connection.send(Envelope(type: EventType.sessionCreate, ts: clock.now(), data: data))
        events.log("connected to brain, mode \(config.mode.rawValue)")
        // Frames, audio and client state wait for session.created: it carries
        // the never-touch list (and, with a token, the brain's proof).
    }

    /// Apps the user marked never touch, from session.created plus the
    /// Settings list (`config.neverTouch`): blacked out of every frame and
    /// never given input (NeverTouchList). The brain's list can add apps,
    /// never remove one of the user's.
    private(set) var neverTouch = NeverTouchList()

    func applyNeverTouch(_ entries: [String]?) {
        var merged: [String] = []
        for e in config.neverTouch + (entries ?? []) where !merged.contains(where: { $0.caseInsensitiveCompare(e) == .orderedSame }) {
            merged.append(e)
        }
        neverTouch = NeverTouchList(merged)
        executor.neverTouch = neverTouch
        simulation.neverTouch = neverTouch
        if !neverTouch.isEmpty { events.log("never touch: \(neverTouch.entries.count) app(s) blacked out and refused") }
    }

    /// Frames (or blank frames) and the client-state timer: only to a brain
    /// that proved it knows the session token, when there is one.
    func beginStreaming() {
        if config.captureEnabled {
            startCapture()
        } else if config.blankFrames {
            startBlankFrames()
        }
        stateTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            self?.checkAccessibility()
            self?.publishState()
        }
    }

    /// Reports Accessibility coming or going after session.create, once per
    /// change (`events.accessibilityChanged`): the brain learns only from a
    /// new session.create, so the app reconnects.
    func checkAccessibility() {
        guard !stopped, let declared = declaredAccessibility else { return }
        let now = axTrusted()
        guard now != (reportedAccessibility ?? declared) else { return }
        reportedAccessibility = now
        events.log("Accessibility turned \(now ? "on" : "off") during the session")
        events.accessibilityChanged(now)
    }

    func startCapture() {
        let c = ScreenCapturer(options: configCapture(), clock: clock) { [weak self] f in
            DispatchQueue.main.async { self?.sendFrame(f) }
        }
        c.onLog = { [weak self] m in DispatchQueue.main.async { self?.events.log(m) } }
        c.onError = { [weak self] e in
            DispatchQueue.main.async {
                self?.events.log(e)
                if e.contains("target app exited") { self?.targetAppExited() }
            }
        }
        c.onStreamDied = { [weak self, weak c] _ in
            DispatchQueue.main.async { if let c { self?.captureStreamDied(c) } }
        }
        capturer = c
        capturing = true
        Task {
            do { try await c.start() } catch {
                await MainActor.run {
                    self.captureStartFailed(c, error: error, permitted: ScreenCapturer.hasPermission)
                }
            }
        }
        watchTargetApp()
    }

    private var lastCaptureFailure: String?

    /// The socket can be healthy even when capture never produced a frame.
    /// Keep system error text and private app names out of the overlay.
    func captureStartFailed(_ source: ScreenCapturer, error: Error, permitted: Bool) {
        guard capturer === source, !source.stopped else { return }
        capturing = false
        let cause = error as NSError
        let message: String
        if !permitted {
            message = "Allow Screen Recording"
        } else if cause.domain == "SkyDive", cause.code == 2 {
            message = source.options.targetApp == nil ? "Choose an app to share" : "Show the shared app's window"
        } else {
            message = "Screen capture failed. Try reconnecting"
        }
        events.log("capture failed: \(cause.domain) (\(cause.code))")
        // Launching any app can trigger a retry in Private mode.
        guard lastCaptureFailure != message else { return }
        lastCaptureFailure = message
        overlay?.model.showError(message)
        events.error(ErrorEvent(code: "capture_start", message: message))
    }

    /// The capture stream ended on its own (ScreenCaptureKit stopped it):
    /// no frame comes any more, so this session is no longer capturing and
    /// holds no frame mapping. A pointer line then gets `no_frame_mapping`
    /// instead of being aimed with the last frame, which may no longer match
    /// the screen. The user sees why; capture starts again shortly (and, in
    /// Private mode, also when an app launches or the Space changes).
    func captureStreamDied(_ source: ScreenCapturer) {
        guard capturer === source, !stopped else { return }
        capturing = false
        latest = nil
        frames.removeAll()
        let message = "Screen capture stopped. Retrying"
        events.log("capture stream ended; pointer lines wait for a new frame")
        lastCaptureFailure = nil
        overlay?.model.showError(message)
        events.error(ErrorEvent(code: "capture_stopped", message: message))
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.captureRetryDelay) { [weak self] in
            guard let self, !self.stopped, self.connection.isOpen, !self.capturing, self.capturer === source else { return }
            self.events.log("capture: restarting after the stream ended")
            self.startCapture()
        }
    }

    static let captureRetryDelay = 1.0

    /// The brain wants a new picture before it plans (media.frame.request).
    /// Without a running capture nothing is sent: the brain then stops the
    /// task as for a stalled feed, instead of planning on the old picture.
    func freshFrame(_ r: FrameRequest) {
        guard capturing, let capturer, !capturer.stopped else {
            events.log("frame request \(r.request_id.prefix(32)): not capturing")
            return
        }
        events.log("frame request \(r.request_id.prefix(32)): taking a new picture")
        capturer.captureFresh()
    }

    /// False when target-app capture refused (app not on screen yet), the
    /// bound process exited, or the stream ended on its own.
    var capturing = false
    var appObservers: [NSObjectProtocol] = []

    /// Private mode: when the target app launches (or relaunches) after the
    /// session started, or the user switches Space, try capture again. Each
    /// start() binds to the new process instance (pid + start time) from scratch.
    func watchTargetApp() {
        guard config.isPrivate, appObservers.isEmpty else { return }
        let ws = NSWorkspace.shared.notificationCenter
        let retry: (Notification) -> Void = { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                guard let self, self.connection.isOpen, !self.capturing else { return }
                self.capturer?.stop()
                self.events.log("capture: retrying target app")
                self.startCapture()
            }
        }
        appObservers = [
            ws.addObserver(forName: NSWorkspace.didLaunchApplicationNotification, object: nil, queue: .main, using: retry),
            ws.addObserver(forName: NSWorkspace.activeSpaceDidChangeNotification, object: nil, queue: .main, using: retry),
        ]
    }

    func configCapture() -> CaptureOptions {
        var o = config.capture
        o.neverTouch = neverTouch
        if o.targetApp == nil { o.targetApp = config.targetApp }
        o.mode = config.captureMode
        // Screen mode: the display the user is working on (the pointer's).
        if o.mode == .screen, let d = Displays.containing(Displays.pointer) { o.displayID = d.id }
        return o
    }

    // MARK: - Outgoing

    func send<T: Encodable>(_ type: String, _ payload: T) {
        guard let data = try? JSONValue.from(payload) else { return }
        connection.send(Envelope(type: type, session: sessionID, ts: clock.now(), data: data))
    }

    public func resumeInput() {
        stopped = false
        tap?.resetKillSwitch()
    }

    /// `replay: true` (History's replay) asks the brain to start it as a
    /// model task: the title may be model text, so it is never remembered.
    public func sendText(_ text: String, replay: Bool = false) {
        resumeInput()
        send(EventType.inputTextAppend, InputTextAppend(text: text, replay: replay ? true : nil))
    }

    public func sendAudio(_ chunk: Data, seq: UInt32) {
        connection.send(media: MediaFrame(kind: .pcm16, ts: clock.now(), seq: seq, payload: chunk))
    }

    /// Push to talk released. Carries the pointer at that moment, so a spoken
    /// "click" (an instant command) lands where the user points. Typed text
    /// carries none: the pointer is then on the popover, not on the app.
    /// `dictation`: the dictation keys were held (T9.6): the brain types the words, never plans them.
    /// Hands-free on or off (T9.8). The caller streams the microphone with
    /// sendAudio while it is on, and stops when handsfree.state says off.
    public func setHandsFree(_ on: Bool, wakeWord: Bool = false, cloudOK: Bool = false) {
        if on {
            resumeInput()
            send(EventType.handsFreeStart, HandsFreeStart(wakeWord: wakeWord, cloudOK: cloudOK))
        } else {
            send(EventType.handsFreeStop, [String: String]())
        }
    }

    /// `pointer`: where it was when the key went up, for a release sent later
    /// (the press waited for the session); nil: now.
    public func endAudio(dictation: Bool = false, pointer: CGPoint? = nil) {
        let p = pointer ?? Displays.pointer
        let point = ClientState.Point(x: Double(p.x).rounded(), y: Double(p.y).rounded())
        send(EventType.inputAudioEnd, InputAudioEnd(pointer: point, dictation: dictation ? true : nil))
    }

    public func taskAction(_ type: String, id: String) { send(type, ["task_id": id]) }

    /// Cancel a watch (T11.4).
    public func cancelWatch(_ id: String) { send(EventType.watchCancel, WatchCancel(watchID: id)) }

    /// Planner context from the local memory ("" clears it on the brain).
    public func setMemory(_ text: String) {
        send(EventType.memorySet, ["text": text.prefixScalars(WireLimits.memoryChars)])  // the brain refuses longer
    }

    /// The user's saved routines for this session (replaces the brain's list;
    /// empty clears it). Only after session.created said `routines: true`.
    public func setRoutines(_ routines: [NamedRoutine]) {
        send(EventType.routinesSet, RoutinesSet(routines: routines))
    }

    /// Run a saved routine by name (input.text.append with routine_only).
    /// `scheduled`: started by the app's schedule; the brain applies T11.3.
    public func runRoutine(_ name: String, scheduled: Bool = false) {
        resumeInput()
        send(EventType.inputTextAppend, InputTextAppend.routineRun(name, scheduled: scheduled))
    }

    /// Ask the brain to type `text` into the focused field. It runs as a
    /// `type` command through the safety gate in the session's mode, and
    /// comes back down as a normal command. False when there is nothing to type.
    @discardableResult
    public func insertAnswer(_ text: String) -> Bool {
        guard let t = AnswerText.forInsert(text) else { return false }
        resumeInput()
        insertPending = true
        send(EventType.answerInsert, ["text": t])
        return true
    }

    /// Set while an Insert waits for its `type` line (the brain refuses an
    /// Insert while anything else runs, so the next `type` is the Insert's).
    var insertPending = false

    /// Tests replace this; the app asks macOS which app is frontmost.
    var targetFrontmostCheck: (() -> Bool)?

    func targetFrontmost() -> Bool {
        if let check = targetFrontmostCheck { return check() }
        guard let t = config.targetApp, let pid = Apps.find(t)?.processIdentifier else { return false }
        return Apps.frontmost?.processIdentifier == pid
    }

    /// Private mode: Insert types only into the shared app. Background mode
    /// already types into that app's process alone; Drive types into the
    /// frontmost app, so there the shared app must be frontmost. Nil = allowed.
    static func insertRefusal(mode: InputMode, targetApp: String?, targetFrontmost: Bool) -> String? {
        guard let app = targetApp, !app.isEmpty, mode == .drive, !targetFrontmost else { return nil }
        return "off_target_app: Private mode inserts only into \(app); switch to it and try again"
    }

    /// Start the always-on live session (voice + screen). Audio then goes to
    /// the live model continuously via `sendAudio`; no `endAudio` needed.
    public func startLive(provider: String? = nil) {
        stopped = false
        tap?.resetKillSwitch()
        send(EventType.liveStart, LiveStart(provider: provider, speak: speakLive))
    }

    public func stopLive() {
        send(EventType.liveStop, [String: String]())
        voice.flush()
    }

    /// The app an `ax.query` may read: the session's target app, or with none
    /// the frontmost app (`AXSearch.app`). The query's own `app` is never
    /// honoured (S-09): the brain does not send one, and it must not be able
    /// to read an app the user did not put on screen or choose.
    static func axTarget(configured: String?, asked: String?) -> String? {
        configured
    }

    /// What the user must know when the takeover tap could not start: only
    /// Background posts input without it (Drive refuses to start, Guide and
    /// Dry-run post nothing).
    public static func takeoverOffNote(mode: InputMode) -> String? {
        guard mode == .background else { return nil }
        // Two lines in the popover; its Open Settings… button allows Input Monitoring.
        return "Input Monitoring is off: Esc twice won't stop Background tasks. Use Stop."
    }

    func answerAX(_ q: AXQuery) {
        // A session with a target app answers about that target only (in
        // Private mode, the process the capture is bound to).
        let target = Self.axTarget(configured: config.targetApp, asked: q.app)
        let bound = config.isPrivate ? capturer?.bound : nil
        let mapping = latest
        let neverTouch = neverTouch
        let t0 = Date()
        let web = webAccessibility
        let queue = axWork
        axWork.async { [weak self] in
            // With no target this is the frontmost app: wake its web content
            // too (WebAccessibility), and read once it is built.
            let settle = Self.wakeWebContent(AXSearch.app(target: target, bound: bound, neverTouch: neverTouch), web, neverTouch)
            let read = {
                let app = AXSearch.app(target: target, bound: bound, neverTouch: neverTouch)
                let (name, els) = AXSearch.elements(of: app, mapping: mapping)
                let wins = AXSearch.windowRects(of: app, mapping: mapping)
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.send(EventType.axResult, AXResult(queryID: q.query_id, app: name, elements: els, windows: wins,
                                                              frame: mapping.map { [$0.shotW, $0.shotH] }))
                    self.events.axQuery(q, els.count, Date().timeIntervalSince(t0) * 1000)
                }
            }
            if settle > 0 { queue.asyncAfter(deadline: .now() + settle, execute: read) } else { read() }
        }
    }

    var blankTimer: Timer?

    /// Gray frames shaped like the main display (no pixels from the screen).
    /// With no active display (screen locked and asleep, or a headless
    /// machine) they take a fixed 1440 x 900 point shape instead.
    func startBlankFrames() {
        let display = Displays.all().first
            ?? DisplayGeometry(id: CGMainDisplayID(), x: 0, y: 0, widthPt: 1440, heightPt: 900, scale: 2)
        let map = Displays.mapping(for: display)
        guard let jpeg = Self.grayJPEG(width: map.shotW, height: map.shotH) else { return }
        var seq: UInt32 = 0
        let tick = { [weak self] in
            guard let self, !self.stopped else { return }
            seq &+= 1
            self.sendFrame(CapturedFrame(jpeg: jpeg, seq: seq, ts: self.clock.now(), width: map.shotW, height: map.shotH,
                                         display: display), blank: true)
        }
        tick()
        blankTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { _ in tick() }
    }

    static func grayJPEG(width: Int, height: Int) -> Data? {
        guard width > 0, height > 0,
              let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
        ctx.setFillColor(CGColor(gray: 0.85, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        guard let img = ctx.makeImage() else { return nil }
        return NSBitmapImageRep(cgImage: img).representation(using: .jpeg, properties: [.compressionFactor: 0.7])
    }

    /// The last frame number sent this session.
    var lastFrameSeq: UInt32 = 0

    /// `blank`: a gray placeholder frame (no pixels from the screen): it
    /// carries no password fields and starts no read of them.
    func sendFrame(_ captured: CapturedFrame, blank: Bool = false) {
        guard connection.isOpen else { return }
        // A capturer restarted after the target app relaunches counts from 1
        // again, and the brain rejects any seq that does not increase.
        var f = captured
        if f.seq <= lastFrameSeq { f.seq = lastFrameSeq &+ 1 }
        lastFrameSeq = f.seq
        lastCaptureFailure = nil
        connection.send(media: MediaFrame(kind: .jpeg, ts: f.ts, seq: f.seq, payload: f.jpeg))
        // The password fields as last read, in this frame's pixels (nil: none).
        let secure = blank ? [] : SecureFields.pixelRects(secureFields, mapping: f.mapping)
        f.secureRects = secure.isEmpty ? nil : secure
        send(EventType.mediaFrameMeta, f.meta)
        lastSentMeta = blank ? nil : (f.meta, f.mapping)
        if !blank, f.changedRect.map({ !$0.isEmpty }) ?? true { refreshSecureFields() }
        history.record(seq: f.seq, ts: f.ts, changedRect: f.changedRect)
        frames[f.seq] = f.mapping
        if frames.count > 64, let oldest = frames.keys.min() { frames[oldest] = nil }
        latest = f.mapping
        events.frame(f)
        refreshElements(seq: f.seq, mapping: f.mapping, blank: blank, unchanged: f.changedRect == [])
    }

    // MARK: password fields (media.frame.meta secure_rects)

    /// Password-field frames (global points) of the shared app, else the
    /// frontmost app, as last read. Each frame's meta carries them in its
    /// pixels, so the brain asks before typing after a click inside one.
    /// Frames only, never values.
    var secureFields: [CGRect] = []
    var readingSecure = false
    var secureAgain = false  // the screen changed while a read ran
    var secureScheduled = false  // a read waits out the gap
    var secureReadAt = -Double.infinity  // session clock, when the last read started
    /// The shortest time between two reads: a playing video changes every
    /// frame, and each read walks the app's accessibility tree.
    static let secureReadGap = 0.5
    /// The last frame's meta and mapping: sent again when a read changes the list.
    var lastSentMeta: (meta: FrameMeta, mapping: Mapping)?

    /// The password fields of an app (frames only). Tests replace it so they
    /// never read the real screen.
    public var secureFieldLookup: (_ pid: pid_t?) -> [CGRect] = { pid in
        guard let pid, AXPermission.trusted else { return [] }
        return SecureFields.rects(pid: pid)
    }
    /// Whether password fields can be read at all (Accessibility is on):
    /// only then does the client say it reports them (capability
    /// `secure_rects`). Tests replace it.
    public var readsSecureFields: () -> Bool = { AXPermission.trusted }

    /// After a frame that changed, read the password fields again: off the
    /// main thread, one read at a time, at most one per `secureReadGap`
    /// (unchanged frames reuse the last read). When the list changed, the
    /// newest frame's meta goes again with it (`[]`: they are gone).
    func refreshSecureFields() {
        guard !stopped else { return }
        if readingSecure {
            secureAgain = true
            return
        }
        let wait = secureReadAt + Self.secureReadGap - clock.now()
        if wait > 0 {
            guard !secureScheduled else { return }
            secureScheduled = true
            DispatchQueue.main.asyncAfter(deadline: .now() + wait) { [weak self] in
                self?.secureScheduled = false
                self?.refreshSecureFields()
            }
            return
        }
        readingSecure = true
        secureReadAt = clock.now()
        // The app AX may read: the shared app (in Private mode only the bound
        // process), else the frontmost app; never a never-touch app.
        let bound = capturer?.bound
        let app = config.isPrivate && bound == nil ? nil
            : AXSearch.app(target: config.targetApp, bound: bound, neverTouch: neverTouch)
        let pid = app?.processIdentifier
        let lookup = secureFieldLookup
        axWork.async { [weak self] in
            let found = lookup(pid)
            DispatchQueue.main.async {
                guard let self else { return }
                self.readingSecure = false
                if found != self.secureFields {
                    self.secureFields = found
                    self.resendSecureRects()
                }
                if self.secureAgain {
                    self.secureAgain = false
                    self.refreshSecureFields()
                }
            }
        }
    }

    /// The newest frame's meta again, with the password fields just read.
    func resendSecureRects() {
        guard connection.isOpen, !stopped, var last = lastSentMeta else { return }
        let rects = SecureFields.pixelRects(secureFields, mapping: last.mapping)
        guard rects != (last.meta.secure_rects ?? []) else { return }
        last.meta.secure_rects = rects
        lastSentMeta = last
        send(EventType.mediaFrameMeta, last.meta)
    }

    // MARK: element tables (ax.elements)

    var tables = ElementTableStore<AXNode>()
    var lastTable: (id: String, entries: [ElementEntry<AXNode>], size: [Int])?
    var readingElements = false
    var pendingElements: (seq: UInt32, mapping: Mapping)?
    public private(set) var elementReads: [Double] = []  // ms per table read, for logs and benches

    /// The app a whole-screen table was read from.
    struct TableApp: Equatable {
        var pid: pid_t
        var name: String?
        var bundleID: String?
    }
    /// The app the last whole-screen table came from (nil: none, or a table
    /// with no app). A table from another app drops every earlier table, so
    /// a `#N` written against the old app fails as `stale_target`.
    var lastTableApp: TableApp?

    /// After each frame, read the element table for it and send it when it
    /// changed (else a short `unchanged` note, so the brain knows the table
    /// it has still holds for this frame). With a target app, the table
    /// holds that app's elements and nothing else (in Private mode, of the
    /// process instance the capture is bound to). On the whole screen, the
    /// frontmost app's (never SkyDive's, never a never-touch app's:
    /// `AXSearch.app`), without what another app's window hides, and named
    /// in the table. One read at a time; the newest frame waiting goes next.
    /// `blank`: a gray frame with nothing of the screen on it. `unchanged`:
    /// the frame repeats the last picture.
    func refreshElements(seq: UInt32, mapping: Mapping, blank: Bool = false, unchanged: Bool = false) {
        guard !stopped else { return }
        guard axTrusted(), declaredAccessibility != false else {
            // Nothing can be read (or the brain was told so): no table, not
            // even an empty one, and no older table resolves a #N any more.
            tables.removeAll()
            lastTable = nil
            lastTableApp = nil
            pendingElements = nil
            return
        }
        let wholeScreen = config.targetApp == nil
        if wholeScreen && config.captureMode != .screen { return }  // "app" with no target captures nothing
        if wholeScreen && blank {
            // Nothing of the screen is on the frame: no app's elements either.
            publishTable(seq: seq, mapping: mapping, entries: [], truncated: false, app: nil)
            return
        }
        if wholeScreen, unchanged, !readingElements, let last = lastTable, let app = lastTableApp,
           last.size == [mapping.shotW, mapping.shotH], Apps.frontmost?.processIdentifier == app.pid
        {
            // The same picture with the same app in front: the table holds
            // (no walk of the app's tree for every heartbeat).
            if connection.isOpen {
                send(EventType.axElements, AXElements(table: last.id, frameSeq: seq, frame: last.size, elements: nil, unchanged: true))
            }
            return
        }
        let bound = capturer?.bound
        if config.isPrivate && bound == nil { return }
        if readingElements {
            pendingElements = (seq, mapping)
            return
        }
        readingElements = true
        let target = config.targetApp
        let neverTouch = neverTouch
        let web = webAccessibility
        let queue = axWork
        axWork.async { [weak self] in
            // First read of this app: ask Chromium and Electron apps for
            // their web content's tree, and read once they have built it
            // (WebAccessibility). The wait is scheduled, never slept, so
            // other reads on this queue go on meanwhile.
            let settle = Self.wakeWebContent(AXSearch.app(target: target, bound: bound, neverTouch: neverTouch), web, neverTouch)
            let read = {
                let t0 = Date()
                let app = AXSearch.app(target: target, bound: bound, neverTouch: neverTouch)
                let occluders = wholeScreen ? app.map { WindowStack.occluders(pid: $0.processIdentifier) } : nil
                let (entries, truncated) = ElementReader.table(of: app, mapping: mapping, occluders: occluders)
                let owner = wholeScreen ? app.map { TableApp(pid: $0.processIdentifier, name: $0.localizedName, bundleID: $0.bundleIdentifier) } : nil
                let ms = Date().timeIntervalSince(t0) * 1000
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.readingElements = false
                    self.elementReads.append(ms)
                    if self.elementReads.count > 200 { self.elementReads.removeFirst(100) }
                    self.publishTable(seq: seq, mapping: mapping, entries: owner == nil && wholeScreen ? [] : entries,
                                      truncated: truncated, app: owner)
                    if let next = self.pendingElements {
                        self.pendingElements = nil
                        self.refreshElements(seq: next.seq, mapping: next.mapping)
                    }
                }
            }
            if settle > 0 { queue.asyncAfter(deadline: .now() + settle, execute: read) } else { read() }
        }
    }

    /// Asks Chromium-based apps to expose their web content (shared with the
    /// executor, so each process is asked once). Tests replace it.
    var webAccessibility = WebAccessibility.shared

    /// Wake `app`'s web content (never a never-touch app's) and return how
    /// long to wait before reading its tree. Call it on `axWork`.
    static func wakeWebContent(_ app: NSRunningApplication?, _ web: WebAccessibility, _ neverTouch: NeverTouchList) -> TimeInterval {
        guard let app, AXPermission.trusted else { return 0 }
        return web.wake(pid: app.processIdentifier, name: app.localizedName, bundleID: app.bundleIdentifier, neverTouch: neverTouch)
    }

    /// `app`: on the whole screen, the app the entries were read from (nil
    /// with no readable app in front: then no entries).
    func publishTable(seq: UInt32, mapping: Mapping, entries: [ElementEntry<AXNode>], truncated: Bool, app: TableApp? = nil) {
        let wholeScreen = config.targetApp == nil
        if wholeScreen, app != lastTableApp {
            // Another app in front: no table of the old one resolves any more.
            tables.removeAll()
            lastTable = nil
            lastTableApp = app
        }
        guard connection.isOpen else { return }
        let size = [mapping.shotW, mapping.shotH]
        if let last = lastTable, last.size == size, ElementOrdering.sameTable(last.entries, entries) {
            send(EventType.axElements, AXElements(table: last.id, frameSeq: seq, frame: size, elements: nil, unchanged: true))
            return
        }
        let id = tables.add(entries)
        lastTable = (id, entries, size)
        send(EventType.axElements, AXElements(table: id, frameSeq: seq, frame: size, elements: entries.map(\.info),
                                              truncated: truncated ? true : nil,
                                              app: wholeScreen ? app.map { $0.name ?? $0.bundleID ?? "pid \($0.pid)" } : nil, bundleID: wholeScreen ? app?.bundleID : nil,
                                              pid: wholeScreen ? app?.pid : nil))
    }

    /// The frontmost app name the brain may see (it goes into the planner's
    /// context): in Private mode only the target's own name, never another
    /// app's; on the whole screen, whichever app is in front.
    static func reportedFrontmost(name: String?, pid: pid_t?, hasTarget: Bool, targetPID: pid_t?) -> String? {
        guard hasTarget else { return name }
        guard let pid, let targetPID, pid == targetPID else { return nil }
        return name
    }

    func publishState() {
        let front = Apps.frontmost
        let p = Displays.pointer
        guard !busy else { return }
        let targetPID = config.targetApp.flatMap { t in capturer?.bound?.pid ?? ScreenCapturer.targetProcess(t)?.processIdentifier }
        let frontName = Self.reportedFrontmost(name: front?.localizedName, pid: front?.processIdentifier,
                                               hasTarget: config.isPrivate, targetPID: targetPID)
        // What Space or Return would press, for the brain's safety gate: read
        // only from the app AX may read (the target, else the frontmost app),
        // off the main thread so an app that hangs cannot stall the client;
        // the next report carries it.
        // Each read carries the last command that had run when it started
        // (`after_cmd`): the brain discards a read that a later focus-moving
        // command may have made stale, however late the read arrives.
        // The focused window's title (P-14) is read with it, from the same app
        // (never a never-touch app's: AXSearch.app skips those).
        let trusted = axTrusted()
        let app = trusted ? AXSearch.app(target: config.targetApp, bound: capturer?.bound, neverTouch: neverTouch) : nil
        if trusted, !readingFocus {
            readingFocus = true
            let after = lastRanCmd
            DispatchQueue.global(qos: .utility).async { [weak self] in
                let f = AXSearch.focus(of: app)
                let t = AXSearch.windowTitle(of: app)
                DispatchQueue.main.async {
                    self?.lastFocus = f
                    self?.lastFocusAfter = after
                    self?.lastTitleRead = t
                    self?.readingFocus = false
                }
            }
        }
        let focus = trusted ? lastFocus : nil  // never a read from before Accessibility went
        var s = ClientState(held: executor.held.names, frontmostApp: frontName, pointerX: p.x.rounded(), pointerY: p.y.rounded(),
                            axFocus: focus.map { ($0.role, $0.title) }, focusContext: focus?.context,
                            focusAfterCmd: lastFocusAfter)
        s.screen_locked = screenLocked ? true : nil
        // Only a read of the app that may be read now, never a listed app's,
        // and in Private mode only the target's; changes at most once a second.
        s.window_title = titleReporter.report(lastTitleRead, current: app?.processIdentifier,
                                              target: config.isPrivate ? .some(targetPID) : nil,
                                              neverTouch: neverTouch, now: ProcessInfo.processInfo.systemUptime)
        // Only on change, and the pointer only coarsely, to keep traffic low.
        var coarse = s
        coarse.pointer = .init(x: (p.x / 50).rounded() * 50, y: (p.y / 50).rounded() * 50)
        guard coarse != lastState else { return }
        lastState = coarse
        var data = (try? JSONValue.from(s)) ?? [:]
        if case .object(var o) = data {
            o["drive_consent"] = .bool(config.driveConsent)
            data = .object(o)
        }
        connection.send(Envelope(type: EventType.clientState, session: sessionID, ts: clock.now(), data: data))
        events.stateSent(s)
    }

    // MARK: - Incoming

    func handle(_ env: Envelope) {
        // Until the brain proves it knows the token, nothing it says is acted on.
        if authNonce != nil, env.type != EventType.sessionCreated { return }
        switch env.type {
        case EventType.sessionCreated:
            guard let c = try? env.payload(SessionCreated.self) else { return }
            if let nonce = authNonce {
                guard let token = config.sessionToken, let p = c.auth?.proof,
                      SessionAuth.verify(token: token, role: .brain, nonce: nonce, proof: p)
                else {
                    events.log("brain failed the session handshake; closing without sending anything")
                    events.disconnected(Self.unverifiedBrain)
                    close()
                    return
                }
                authNonce = nil
                connection.onlyEventTypes = nil
                sessionID = c.session
                applyNeverTouch(c.never_touch)
                events.connected(c)
                beginStreaming()
                return
            }
            guard sessionID == nil else { return }  // one session.created per connection
            sessionID = c.session
            applyNeverTouch(c.never_touch)
            events.connected(c)
            beginStreaming()
        case EventType.labelUpdated:
            if let l = try? env.payload(LabelUpdated.self) {
                // The first response can take seconds. A confirmation
                // is waiting for the user to click or type.
                planning = l.label == "Thinking" || l.label == "Working"
                if l.label == "Paused" || l.label == "Listening" {
                    takeoverPending = false
                    halt(nack: nil)
                }
                overlay?.model.setLabel(l.label, detail: l.detail)
                events.label(l)
            }
        case EventType.commands:
            guard !takeoverPending else { return }  // old commands may still be in flight
            if let c = try? env.payload(CommandsEvent.self) {
                queue += c.cmds.map { var w = $0; if w.frame_seq == nil { w.frame_seq = c.frame_seq }; return w }
                pump()
            }
        case EventType.commandsCancel:
            if let c = try? env.payload(CommandsCancel.self) { cancelWait(c.cmd_ids) }
        case EventType.frameRequest:
            if let r = try? env.payload(FrameRequest.self) { freshFrame(r) }
        case EventType.safetyStarted, EventType.safetyFinished:
            if let s = try? env.payload(SafetyEvent.self) {
                if env.type == EventType.safetyStarted { preview(s) }
                events.safety(s, env.type == EventType.safetyFinished)
                // Blocked, or allowed and then not sent after all (stale target,
                // repeat guard): no click comes, so the companion goes back now.
                if s.outcome == "block" || s.withdrawn == true { overlay?.model.cancelPreview() }
                if s.outcome == "block" { overlay?.model.showError(s.reason.map { String($0.prefix(40)) } ?? "Blocked for safety") }
            }
        case EventType.confirmRequest:
            guard !takeoverPending else { return }
            if let r = try? env.payload(ConfirmRequest.self) { confirm(r) }
        case EventType.confirmClosed:
            // Answered by voice (T9.5): close the prompt; the brain already has the answer.
            if let c = try? env.payload(ConfirmClosed.self) {
                overlay?.model.closeConfirm(id: c.confirm_id, approved: c.approved)
                events.log("confirmation \(c.approved ? "approved" : "declined") by voice")
            }
        case EventType.inkDraw:
            if let i = try? env.payload(InkDraw.self) { ink(i) }
        case EventType.say:
            if let s = try? env.payload(SayEvent.self) { say(s.text) }
        case EventType.taskUpdated:
            if let t = try? env.payload(TaskUpdated.self) {
                if t.state == "done", overlay?.model.state != .error { overlay?.model.set(state: .done) }
                events.task(t)
            }
        case EventType.axQuery:
            if let q = try? env.payload(AXQuery.self) { answerAX(q) }
        case EventType.liveState:
            if let l = try? env.payload(LiveState.self) {
                live = l.on ? l : nil
                if !l.on { voice.flush() }
                overlay?.model.set(state: l.on ? .listening : .idle)
                if let e = l.error { overlay?.model.showError(e) }
                events.liveState(l)
            }
        case EventType.handsFreeState:
            if let h = try? env.payload(HandsFreeState.self) {
                if !h.on, let r = h.reason { events.log("hands-free off: \(r)") }
                events.handsFree(h)
            }
        case EventType.voiceHeard:
            // Only whether something started, and why not: never the words (T9.8).
            if let v = try? env.payload(VoiceHeard.self) {
                if !v.started { events.log("hands-free ignored speech: \(v.reason ?? "unknown")") }
                events.voiceHeard(v)
            }
        case EventType.watchUpdated:
            if let w = try? env.payload(WatchUpdated.self) { events.watch(w) }
        case EventType.taskReceipt:
            if let r = try? env.payload(TaskReceipt.self) { events.receipt(r) }
        case EventType.voiceTranscript:
            // The words of this press as they stream in (T9.9): shown, never sent anywhere.
            if let t = try? env.payload(VoiceTranscript.self) { overlay?.model.transcript(t.text) }
        case EventType.liveTranscript:
            if let t = try? env.payload(LiveTranscript.self) {
                if t.role == "user" { overlay?.model.transcript(t.text) } else { overlay?.model.say(t.text) }
                events.liveTranscript(t)
            }
        case EventType.liveActivity:
            if let a = try? env.payload(LiveActivity.self) {
                if a.interrupted == true { voice.flush() }
                if a.who == "user", a.active, !busy { overlay?.model.set(state: .listening) }
                events.liveActivity(a)
            }
        case EventType.clockReport:
            if let c = try? env.payload(ClockReport.self) { events.clock(c) }
        case EventType.error:
            if let e = try? env.payload(ErrorEvent.self) {
                if e.code == "insert" || e.code == "bad_event" { insertPending = false }  // that Insert will not come down
                overlay?.model.showError(e.message)
                events.error(e)
            }
        default:
            events.log("unhandled event \(env.type)")
        }
    }

    /// The gate is deciding a line that acts at a point: fly the companion there
    /// now, so the user sees where it will act before the decision lands.
    /// Feedback only: nothing is posted until the line itself arrives, and
    /// the preview lands with no click ripple. A block, a declined or timed
    /// out confirmation, a withdrawn line or Stop takes it back
    /// (`BuddyModel.cancelPreview`).
    func preview(_ s: SafetyEvent) {
        guard !takeoverPending, !stopped, config.flyToTargets, let o = overlay,
              let p = Self.previewPoint(s, mapping: s.frame_seq.flatMap { frames[$0] } ?? latest) else { return }
        o.model.preview(to: p)
    }

    /// The global point a `computer.safety.started` target names, or nil.
    static func previewPoint(_ s: SafetyEvent, mapping: Mapping?) -> CGPoint? {
        guard let t = s.target, let m = mapping, t.x.isFinite, t.y.isFinite else { return nil }
        let g = m.toGlobal(t.x, t.y)
        return CGPoint(x: g.x, y: g.y)
    }

    /// The pill waits the shorter of the brain's countdown and Settings.
    /// A missing or nonsense value falls back to the 10 s cap.
    static func confirmWait(requested: Double, limit: Double) -> Double {
        let cap = limit.isFinite && limit > 0 ? limit : 10
        let asked = requested.isFinite && requested > 0 ? requested : cap
        return min(asked, cap)
    }

    func confirm(_ r: ConfirmRequest) {
        if let o = overlay {
            o.model.requestConfirm(id: r.confirm_id, summary: r.summary,
                                   countdown: Self.confirmWait(requested: r.countdown_s, limit: confirmCountdown))
        } else {
            let ok = config.autoConfirm ?? false
            events.log("confirmation \(ok ? "approved" : "denied") by --confirm policy: \(TypedText.maskedSummary(r.summary))")
            send(EventType.confirmReply, ConfirmReply(confirmID: r.confirm_id, approved: ok))
        }
    }

    func ink(_ i: InkDraw) {
        guard let o = overlay, let m = latest else { return }
        let x = i.params["x"]?.double ?? 0, y = i.params["y"]?.double ?? 0
        let w = i.params["w"]?.double ?? i.params["r"].map { ($0.double ?? 10) * 2 } ?? 40
        let h = i.params["h"]?.double ?? w
        let a = m.toGlobal(x, y), b = m.toGlobal(x + w, y + h)
        let color = Theme.Palette.accent
        o.model.draw(.init(shape: i.shape, rect: CGRect(x: a.x, y: a.y, width: b.x - a.x, height: b.y - a.y), color: color,
                           until: BuddyModel.now + Double(i.ttl_ms ?? 1200) / 1000, text: i.params["text"]?.string,
                           clip: inkClip(m)))
    }

    /// A `say` line: the bubble, and the voice unless Live is talking itself.
    func say(_ text: String) {
        overlay?.model.say(text)
        if live == nil, !stopped {
            // Sentence by sentence (T9.7): the first one starts at once; stop drops the rest.
            for sentence in Sentences.split(text) { speaker?.speak(sentence) }
        }
        events.say(text)
    }

    /// Where ink may land: the target app's windows (the process the capture
    /// is bound to), else the frame's area. Global points.
    func inkClip(_ m: Mapping?) -> [CGRect]? {
        if config.targetApp != nil {
            guard let pid = capturer?.bound?.pid else { return m.map { [Self.area($0)] } ?? [] }
            return ScreenCapturer.windowBounds(pid: pid).map { CGRect(x: $0.x, y: $0.y, width: $0.w, height: $0.h) }
        }
        return m.map { [Self.area($0)] }
    }

    static func area(_ m: Mapping) -> CGRect {
        CGRect(x: m.display.x, y: m.display.y, width: m.display.widthPt, height: m.display.heightPt)
    }

    /// Point and draw lines: what they show, in global points (pure, testable).
    /// `area`: the element's frame for `#N` lines; `bounds`: its display.
    static func mark(for c: Command, mapping m: Mapping?, area: CGRect? = nil, at center: CGPoint? = nil,
                     bounds: CGRect? = nil) -> GuideMark? {
        func g(_ x: Int, _ y: Int) -> CGPoint? { m.map { let p = $0.toGlobal(Double(x), Double(y)); return CGPoint(x: p.x, y: p.y) } }
        switch c {
        case .pointAt(let x, let y, let label):
            guard let p = g(x, y) else { return nil }
            return GuideMark(kind: "point", point: p, rect: CGRect(origin: p, size: .zero), label: label)
        case .pointElement(_, let label):
            guard let p = center else { return nil }
            return GuideMark(kind: "point", point: p, rect: area ?? CGRect(origin: p, size: .zero), label: label)
        case .draw(let d):
            guard let place = DrawGeometry.place(d, mapping: m, element: d.element != nil ? area : nil, bounds: bounds) else {
                return d.shape == .answer || d.shape == .erase ? GuideMark(kind: d.shape.rawValue, label: d.text ?? d.id) : nil
            }
            let point = d.shape == .arrow || d.shape == .line ? place.points.last : place.anchor
            return GuideMark(kind: d.shape.rawValue, point: point, rect: place.rect, label: d.text)
        case .clearInk:
            return GuideMark(kind: "clear")
        default:
            return nil
        }
    }

    /// Show a point or `clear`. The overlay flies, the real pointer never moves.
    /// Draw lines go through `runDraw`, which can refuse them.
    func show(_ c: Command, mapping: Mapping?, outcome out: ExecOutcome) {
        guard let mark = Self.mark(for: c, mapping: mapping, area: out.area, at: out.cursor) else { return }
        events.guide(mark)
        guard let o = overlay else { return }
        let store = o.drawing.store
        let now = BuddyModel.now
        switch mark.kind {
        case "clear":
            o.model.clearInk()
            store.clear(byUser: false)
        case "point":
            guard let p = mark.point else { return }
            o.model.point(to: p)
            var below = p.y + 34  // under the companion, which lands on the point
            if let r = mark.rect, r.width > 2, r.height > 2 {  // an element: outline it too
                try? store.add(DrawItem(spec: DrawSpec(shape: .box), place: DrawPlacement(rect: r.insetBy(dx: -4, dy: -4)), start: now))
                below = max(below, r.maxY + 8)
            }
            if let label = mark.label, !label.isEmpty {
                try? store.add(DrawItem(spec: DrawSpec(shape: .label, text: label),
                                        place: DrawPlacement(rect: CGRect(origin: p, size: .zero), anchor: CGPoint(x: p.x, y: below)),
                                        start: now))
            }
        default:
            break
        }
    }

    /// A draw line: place it, check it (drawing paused, password fields,
    /// limits), show it, then acknowledge. A refusal is an ordinary error
    /// (draw_secure_field, draw_limit, draw_paused); the brain only tells the
    /// model, the run goes on.
    func runDraw(_ cmd: WireCommand, _ spec: DrawSpec, mapping: Mapping?, element: (node: AXNode, frame: CGRect)?, ticket: UUID) {
        func done(_ out: ExecOutcome) { if generation == ticket { finish(cmd, out) } }
        guard let o = overlay else {
            done(ExecOutcome(ok: true, via: "overlay", postedAt: clock.now()))
            return
        }
        let store = o.drawing.store
        if spec.shape == .erase {
            if let name = spec.id {
                store.erase(name: name)
            } else if let place = DrawGeometry.place(spec, mapping: mapping) {
                store.erase(touching: place.rect)
            }
            events.guide(GuideMark(kind: "erase", label: spec.id))
            done(ExecOutcome(ok: true, via: "overlay", postedAt: clock.now()))
            return
        }
        let pointer = Displays.pointer
        let displays = Displays.all()
        var guess = pointer
        if let e = element {
            guess = CGPoint(x: e.frame.midX, y: e.frame.midY)
        } else if let m = mapping, spec.nums.count >= 2 {
            let g = m.toGlobal(Double(spec.nums[0]), Double(spec.nums[1]))
            guess = CGPoint(x: g.x, y: g.y)
        }
        let bounds = OverlayGeometry.display(for: guess, in: displays).map(OverlayGeometry.frame(of:))
        let placed = DrawGeometry.place(spec, mapping: mapping, element: element?.frame, bounds: bounds)
            ?? (spec.shape == .answer ? DrawPlacement(rect: CGRect(origin: pointer, size: .zero), anchor: pointer) : nil)
        guard let place = placed else {
            done(ExecOutcome(ok: false, error: "no_frame_mapping", via: "none"))
            return
        }
        if store.paused {
            done(ExecOutcome(ok: false, error: "draw_paused: the user turned drawing off", via: "none"))
            return
        }
        let target = config.targetApp
        let free = spec.shape == .answer && spec.nums.isEmpty && element == nil
        let center = CGPoint(x: place.rect.midX, y: place.rect.midY)
        axWork.async { [weak self] in
            // The window it sits on (it follows that window), and that app's
            // password fields: frames only, never values.
            guard let self else { return }
            let pid = target.flatMap { Apps.find($0)?.processIdentifier } ?? element?.node.pid
            let found = free ? (window: nil, fields: []) : self.drawLookup(center, pid, element == nil)
            let win = found.window
            let covers = SecureFields.covers(place, shape: spec.shape, fields: found.fields)
            DispatchQueue.main.async {
                guard self.generation == ticket else { return }
                if covers {
                    done(ExecOutcome(ok: false, error: "draw_secure_field: never drawn over a password field", via: "none"))
                    return
                }
                var start = BuddyModel.now
                var drawTime = 0.45
                if spec.shape.isInk || spec.shape == .stroke {
                    let speed = Double(spec.speed ?? (spec.shape == .marker ? 900 : spec.shape == .stroke ? 1400 : 700))
                    drawTime = Polyline.duration(place.points, speed: speed)
                    if spec.shape.isInk { start += o.model.trace(place.points, duration: drawTime) }
                }
                let item = DrawItem(spec: spec, place: place, start: start, drawTime: drawTime, window: win?.id,
                                    onElement: element != nil)
                do {
                    try store.add(item, element: element?.node)
                } catch DrawError.limit(let why) {
                    done(ExecOutcome(ok: false, error: why, via: "none"))
                    return
                } catch {
                    done(ExecOutcome(ok: false, error: "draw_limit", via: "none"))
                    return
                }
                if let w = win { o.drawing.anchor(window: w.id, origin: w.origin) }
                self.events.guide(GuideMark(kind: spec.shape.rawValue,
                                            point: spec.shape == .arrow || spec.shape == .line ? place.points.last : place.anchor,
                                            rect: place.rect, label: spec.text))
                done(ExecOutcome(ok: true, via: "overlay", postedAt: self.clock.now(), cursor: place.anchor))
            }
        }
    }

    // MARK: - Commands

    /// Snapshot the same process instance used to mask Private frames before
    /// leaving the main queue. A name lookup might find a relaunched copy.
    var driveKeyboardTarget: Executor.DriveKeyboardTarget {
        guard config.captureMode == .app else { return .unrestricted }
        guard config.isPrivate, capturing, let capturer, !capturer.stopped else { return .captured(nil) }
        return .captured(capturer.bound)
    }

    /// Run queued commands one at a time; acknowledge each.
    func pump() {
        guard inFlight == nil, !queue.isEmpty else { return }
        let cmd = queue.removeFirst()
        inFlight = cmd
        busy = true
        // An Insert's `type` line, checked before any backend is picked.
        if insertPending, case .type? = CommandParser.parse(cmd.line)?.command {
            insertPending = false
            let mode = cmd.mode.flatMap(InputMode.init(rawValue:)) ?? config.mode
            if let refusal = Self.insertRefusal(mode: mode, targetApp: config.targetApp, targetFrontmost: targetFrontmost()) {
                finish(cmd, ExecOutcome(ok: false, error: refusal, via: "none"))
                return
            }
        }
        guard let backend = backend(for: cmd) else {
            finish(cmd, ExecOutcome(ok: false, error: "mode_unavailable", via: "none"))
            return
        }
        let ticket = generation
        let mapping = cmd.frame_seq.flatMap { frames[$0] } ?? latest
        let parsed = CommandParser.parse(cmd.line, width: mapping?.shotW, height: mapping?.shotH)
        guard let p = parsed, let command = p.command else {
            var reason = "unparsed"
            if case .rejected(let r)? = parsed?.result { reason = r }
            finish(cmd, ExecOutcome(ok: false, error: "bad_command: \(reason)", via: "none"))
            return
        }
        if command.element != nil {
            runElement(cmd, command, backend: backend, ticket: ticket)
            return
        }
        if case .copyRegion = command {
            // No screen point to act on, so no stale check: the picture is the
            // frame region the model chose, cut by the brain.
            finish(cmd, backend.copyPicture(cmd.image.flatMap { Data(base64Encoded: $0.png) }))
            return
        }
        // A pointer line written against a frame this session does not hold
        // (never sent, or evicted) has no mapping: refuse it, as the Windows and
        // Linux clients do, instead of aiming it with the newest frame (B-M6).
        if command.point != nil, let seq = cmd.frame_seq, frames[seq] == nil {
            finish(cmd, ExecOutcome(ok: false, error: "no_frame_mapping", via: "none"))
            return
        }
        if let pt = command.point, history.isStale(seq: cmd.frame_seq, now: clock.now(), point: pt) {
            finish(cmd, ExecOutcome(ok: false, error: "stale_target", via: "none"))
            return
        }
        // Never block the serial input queue (and therefore Stop) on a wait.
        if case .wait(let ms) = command {
            waitingCmd = cmd.cmd_id
            DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(ms)) { [weak self] in
                guard let self, self.generation == ticket else { return }
                self.finish(cmd, ExecOutcome(ok: true, via: "noop", postedAt: self.clock.now()))
            }
            return
        }
        if command.isShow {
            // Point and ink: the executor checks the mode (and posts nothing),
            // then the overlay shows it; the ack does not wait for the flight.
            let out = backend.execute(command, mapping: mapping)
            if out.ok, case .draw(let d) = command {
                runDraw(cmd, d, mapping: mapping, element: nil, ticket: ticket)
                return
            }
            if out.ok { show(command, mapping: mapping, outcome: out) }
            finish(cmd, out)
            return
        }
        // The action runs now; the companion flies to the target alongside it.
        if let pt = command.point, let m = mapping, let o = overlay, config.flyToTargets {
            let g = m.toGlobal(Double(pt.x), Double(pt.y))
            o.model.fly(to: CGPoint(x: g.x, y: g.y))
        }
        work.async { [weak self, driveKeyboardTarget] in
            // Stopped while this waited on the queue: post nothing.
            guard let self, self.generation == ticket else { return }
            backend.driveKeyboardTarget = driveKeyboardTarget
            backend.isCurrent = { [weak self] in self?.generation == ticket }  // B-M7
            // `front`: an open the user asked for comes forward, in Background too.
            // `secure_ok`: the brain asked before this line types into a password field (S-16).
            let out = backend.execute(command, mapping: mapping, front: cmd.front == true, secureOK: cmd.secure_ok == true,
                                      sameTab: cmd.same_tab == true)
            DispatchQueue.main.async {
                guard self.generation == ticket else { return }
                self.finish(cmd, out)
            }
        }
    }

    /// What the brain gets for one command: `error` and `observed` only,
    /// never `localNote`.
    /// `press #N` and friends: resolve N in the table the brain named, then
    /// re-read and act on the executor's queue (never on the main thread).
    func runElement(_ cmd: WireCommand, _ command: Command, backend: Executor, ticket: UUID) {
        guard let ref = cmd.element, ref.n == command.element, let entry = tables.lookup(table: ref.table, n: ref.n) else {
            // An unknown or dropped table: the brain replans on a newer one.
            finish(cmd, ExecOutcome(ok: false, error: "stale_target", via: "none"))
            return
        }
        let mapping = latest
        if let o = overlay, let c = entry.snapshot.center, config.flyToTargets, !command.isShow {
            o.model.fly(to: CGPoint(x: c.x, y: c.y))
        }
        work.async { [weak self, driveKeyboardTarget] in
            // Stopped while this waited on the queue: post nothing.
            guard let self, self.generation == ticket else { return }
            backend.driveKeyboardTarget = driveKeyboardTarget
            backend.isCurrent = { [weak self] in self?.generation == ticket }  // B-M7
            let out = backend.executeElement(command, node: entry.ref, expected: entry.snapshot, mapping: mapping,
                                             axOnly: cmd.ax_only == true, secureOK: cmd.secure_ok == true)
            DispatchQueue.main.async {
                guard self.generation == ticket else { return }
                if out.ok, case .draw(let d) = command, let area = out.area {
                    self.runDraw(cmd, d, mapping: mapping, element: (entry.ref, area), ticket: ticket)
                    return
                }
                if out.ok, command.isShow { self.show(command, mapping: mapping, outcome: out) }
                self.finish(cmd, out)
            }
        }
    }

    func commandResult(_ cmd: WireCommand, _ out: ExecOutcome) -> CommandResult {
        var obs = out.observedJSON
        if case .object(var o) = obs, !out.planned.isEmpty, config.mode == .dryRun {
            o["planned"] = .array(out.planned.prefix(12).map { .string($0.describe) })
            obs = .object(o)
        }
        return CommandResult(cmdID: cmd.cmd_id, ok: out.ok, at: out.postedAt ?? clock.now(), error: out.error, observed: obs)
    }

    func finish(_ cmd: WireCommand, _ out: ExecOutcome) {
        guard inFlight?.cmd_id == cmd.cmd_id else { return }  // NACKed or cancelled meanwhile
        inFlight = nil
        waitingCmd = nil
        busy = !queue.isEmpty
        lastRanCmd = cmd.cmd_id
        send(EventType.commandResults, CommandResults(results: [commandResult(cmd, out)]))
        // The local note may name another app: log and show it, never send it.
        // While the model may see SkyDive the pill can land in a frame, so
        // it then shows the error without the name.
        if let note = out.localNote {
            events.log("cmd \(cmd.cmd_id): \(note)")
            if let o = overlay { o.model.showError(o.visibleToCapture ? "Blocked by another app" : note) }
        }
        events.commandDone(cmd, out)
        if !queue.isEmpty {
            DispatchQueue.main.async { [weak self] in self?.pump() }
        }
    }

    /// `computer.commands.cancel`: the brain stopped the run (Stop, Esc
    /// twice, a takeover, a timeout) while this client runs one of its
    /// `wait` lines. The wait ends now and the next line runs at once: that
    /// is the brain moving a held button back to where it went down and
    /// letting go there, which used to queue behind the wait until the brain
    /// gave up on it. A line that posts input is never cut short.
    func cancelWait(_ ids: [String]) {
        guard let cmd = inFlight, let waiting = waitingCmd, cmd.cmd_id == waiting, ids.contains(waiting) else { return }
        events.log("cmd \(waiting): wait cancelled by the brain")
        finish(cmd, ExecOutcome(ok: false, error: "bad_command: wait cancelled by the brain", via: "none"))
    }

    /// The shared app quit (its capture stopped for good). In Background a
    /// `wait` line still running ends now, refused as no_target_app like the
    /// next line would be, so the brain ends the task at once ("The app you
    /// shared quit") instead of after the wait. Other lines are never cut short.
    func targetAppExited() {
        capturing = false
        guard config.mode == .background, config.targetApp != nil,
              let cmd = inFlight, let waiting = waitingCmd, cmd.cmd_id == waiting else { return }
        events.log("cmd \(waiting): wait ended, the shared app quit")
        finish(cmd, ExecOutcome(ok: false, error: "no_target_app", via: "none"))
    }

    // MARK: - Stop paths

    func userInput(_ d: InputArbiter.Decision) {
        switch d {
        case .ignore: return
        case .interrupt: halt(nack: .userInput)
        case .killAll:
            halt(nack: .escape)
            stopped = true
            overlay?.model.set(state: .paused, text: "Stopped")
        }
    }

    /// Stop (the pill, the menu, the stop shortcut): like Esc twice. A
    /// confirmation still showing closes now, answered no, instead of
    /// waiting for the brain's next label.
    public func userStop() {
        stopped = true
        halt(nack: .escape)
        overlay?.model.set(state: .paused, text: "Stopped")
    }

    /// Cancel pending work, release held input, tell the brain.
    func halt(nack scope: NackScope?) {
        let interruptPlan = scope == .userInput && config.interruptsOnInput && planning && !takeoverPending
        planning = false
        overlay?.model.cancelPreview()  // nothing previewed runs after a stop
        let ids = ([inFlight] + queue.map { Optional($0) }).compactMap { $0?.cmd_id }
        queue.removeAll()
        insertPending = false
        if scope == .escape {
            voice.flush()
            escapePressed()
        }
        inFlight = nil
        waitingCmd = nil
        busy = false
        generation = UUID()
        let released = releaseHeld()
        guard let scope else { return }
        // Not released yet (a command is still running): tell the brain now.
        if interruptPlan || !ids.isEmpty || scope == .escape || released != [] {
            if scope == .userInput { takeoverPending = true }
            send(EventType.inputNack, InputNack(scope: scope, cmdIDs: ids, released: released ?? []))
            // A held character key typed one (`hold a`): never logged (S-16).
            let names = released.map { "\(TypedText.maskedKeyNames($0))" } ?? "after the running command"
            events.log("nack \(scope.rawValue) cmds=\(ids) released=\(names)")
        }
    }

    /// How long a stop waits for held input to be let go before it goes on
    /// without it. A command stuck in a slow accessibility call holds the
    /// input queue; waiting for it there froze the app, and Esc with it (B-M1).
    static let releaseWait = DispatchTimeInterval.milliseconds(20)

    /// Lets go of held keys and buttons on the input queue, after the command
    /// running there, so nothing that command posts lands after the release.
    /// Returns what was let go, or nil when that command has not returned
    /// within `releaseWait`: the release then still happens when it returns,
    /// and is logged, but the stop does not wait for it.
    private func releaseHeld() -> [String]? {
        let handoff = ReleaseHandoff()
        let done = DispatchSemaphore(value: 0)
        work.async { [weak self, simulation, executor] in
            _ = simulation.releaseAll()
            let names = executor.releaseAll()
            if !handoff.put(names), !names.isEmpty {
                DispatchQueue.main.async { self?.events.log("released after stop: \(TypedText.maskedKeyNames(names))") }
            }
            done.signal()
        }
        _ = done.wait(timeout: .now() + Self.releaseWait)
        return handoff.takeOrAbandon()
    }

    /// Release held keys and buttons if the process dies with them down.
    /// Main thread. A signal handler may not take locks, allocate or make
    /// events, and must not race the input queue: SIGINT, SIGTERM and SIGHUP
    /// are caught as dispatch sources on the main queue instead, which
    /// release on the input queue (`releaseForExit`) and then let the signal
    /// end the process as before. `exit` releases the same way.
    func installCrashRelease() {
        ClientSession.current = self
        Self.installExitRelease()
    }

    /// Installed once per process, however many sessions start.
    static func installExitRelease() {
        guard signalSources.isEmpty else { return }
        atexit { ClientSession.current?.releaseForExit() }
        signalSources = [SIGINT, SIGTERM, SIGHUP].map { sig in
            signal(sig, SIG_IGN)  // the source gets it; the default action would end the process first
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler {
                ClientSession.current?.releaseForExit()
                signal(sig, SIG_DFL)
                raise(sig)  // ends the process the way the signal would have (no atexit)
            }
            source.resume()
            return source
        }
    }

    nonisolated(unsafe) static var signalSources: [DispatchSourceSignal] = []  // main thread only

    /// How long the process waits, when it ends, for a command stuck on the
    /// input queue (a hung app's accessibility call) before it ends anyway.
    static let exitReleaseWait = DispatchTimeInterval.seconds(2)

    /// Lets go of held keys and buttons on the input queue, after the command
    /// running there, so the release never races it. Called while the process
    /// ends, from any thread; on the input queue itself it releases right away.
    func releaseForExit() {
        if DispatchQueue.getSpecific(key: Self.workKey) == ObjectIdentifier(self) {
            _ = executor.releaseAll()
            return
        }
        let done = DispatchSemaphore(value: 0)
        work.async { [executor] in
            _ = executor.releaseAll()
            done.signal()
        }
        _ = done.wait(timeout: .now() + Self.exitReleaseWait)
    }

    /// Marks `work` as this session's input queue (`releaseForExit`).
    static let workKey = DispatchSpecificKey<ObjectIdentifier>()

    nonisolated(unsafe) static weak var current: ClientSession?
}

/// Hands what a stop let go of from the input queue to the main thread, or
/// tells the input queue the stop went on without it.
private final class ReleaseHandoff: @unchecked Sendable {
    private let lock = NSLock()
    private var names: [String]?
    private var abandoned = false

    /// On the input queue. False when the stop no longer waits for it.
    func put(_ released: [String]) -> Bool {
        lock.withLock {
            guard !abandoned else { return false }
            names = released
            return true
        }
    }

    /// On the main thread: what was let go, or nil (and stop waiting) if
    /// the input queue has not got to it yet.
    func takeOrAbandon() -> [String]? {
        lock.withLock {
            if let names { return names }
            abandoned = true
            return nil
        }
    }
}
