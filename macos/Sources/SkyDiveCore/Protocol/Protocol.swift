import Foundation

/// Client <-> brain wire contract (protocol v1).
public enum EventType {
    // client -> brain
    public static let sessionCreate = "session.create"
    public static let inputTextAppend = "input.text.append"
    public static let inputAudioEnd = "input.audio.end"
    public static let commandResults = "computer.command.results"
    public static let inputNack = "computer.input.nack"
    public static let taskActivate = "task.activate"
    public static let taskDismiss = "task.dismiss"
    public static let taskFinish = "task.finish"
    public static let confirmReply = "confirm.reply"
    public static let clientState = "client.state"
    public static let mediaFrameMeta = "media.frame.meta"
    public static let liveStart = "live.start"
    public static let liveStop = "live.stop"
    public static let handsFreeStart = "handsfree.start"
    public static let handsFreeStop = "handsfree.stop"
    public static let watchCancel = "watch.cancel"
    public static let axResult = "ax.result"
    public static let axElements = "ax.elements"
    /// The user's local memory as short planner context ("" = none).
    public static let memorySet = "memory.set"
    public static let routinesSet = "routines.set"
    /// Type an answer into the focused field (safety gate and mode apply).
    public static let answerInsert = "answer.insert"
    /// The user cleared, dismissed or paused drawings, or one moved (docs/draw.md).
    public static let drawEvent = "draw.event"
    // brain -> client
    public static let liveState = "live.state"
    public static let liveTranscript = "live.transcript"
    public static let liveActivity = "live.activity"
    public static let axQuery = "ax.query"
    public static let handsFreeState = "handsfree.state"
    public static let voiceHeard = "voice.heard"
    public static let voiceTranscript = "voice.transcript"
    public static let taskReceipt = "task.receipt"
    public static let watchUpdated = "watch.updated"
    public static let sessionCreated = "session.created"
    public static let labelUpdated = "computer.label.updated"
    public static let commands = "computer.commands"
    /// The brain stopped the run: a `wait` it names that is running ends now.
    public static let commandsCancel = "computer.commands.cancel"
    /// Take a new picture now and send it as a frame (capability `frame.request`).
    public static let frameRequest = "media.frame.request"
    public static let safetyStarted = "computer.safety.started"
    public static let safetyFinished = "computer.safety.finished"
    public static let confirmRequest = "confirm.request"
    public static let confirmClosed = "confirm.closed"
    public static let inkDraw = "ink.draw"
    public static let say = "say"
    public static let taskUpdated = "task.updated"
    public static let clockReport = "clock.report"
    public static let error = "error"
}

/// `{"type", "id", "session", "ts", "data"}`.
public struct Envelope: Codable, Equatable, Sendable {
    public var type: String
    public var id: String
    public var session: String?
    public var ts: Double
    public var data: JSONValue

    public init(type: String, id: String = Envelope.newID(), session: String? = nil, ts: Double, data: JSONValue = [:]) {
        self.type = type
        self.id = id
        self.session = session
        self.ts = ts
        self.data = data
    }

    public static func newID() -> String {
        "evt_" + UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(20).lowercased()
    }

    public func encoded() throws -> String {
        let enc = JSONEncoder()
        enc.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return String(decoding: try enc.encode(self), as: UTF8.self)
    }

    public static func decode(_ text: String) throws -> Envelope {
        try JSONDecoder().decode(Envelope.self, from: Data(text.utf8))
    }

    /// Decode `data` into a typed payload.
    public func payload<T: Decodable>(_ type: T.Type) throws -> T { try data.decode(type) }
}

// MARK: - Typed payloads (client -> brain)

public struct DisplayInfo: Codable, Equatable, Sendable {
    public var id: UInt32
    public var width_pt: Double
    public var height_pt: Double
    public var scale: Double
    public var origin: [Double]  // [x, y] in Quartz global points (top-left origin)

    public init(id: UInt32, widthPt: Double, heightPt: Double, scale: Double, originX: Double, originY: Double) {
        self.id = id
        self.width_pt = widthPt
        self.height_pt = heightPt
        self.scale = scale
        self.origin = [originX, originY]
    }
}

public enum InputMode: String, Codable, CaseIterable, Sendable {
    case dryRun = "dry-run"
    case background
    case drive
    /// Explain, point and draw; never act. The executor refuses every acting
    /// command in this mode (Command.isGuideSafe) and posts no OS event.
    case guide
}

public struct SessionCreate: Codable, Equatable, Sendable {
    public var client: String
    public var displays: [DisplayInfo]
    public var modes: [String]
    public var mode: String
    public var input_backend: String
    public var target_app: String?
    /// "screen" (whole display) or "app" (Private mode: only target_app's windows).
    public var capture: String?
    /// false: the user turned confirmations off; the brain never asks.
    public var confirmations: Bool?
    /// Optional features this client implements: "ax.query", "live", "voice.out",
    /// "draw" (shapes, ink and the answer card), "draw.visible" (drawings are in the frames).
    public var capabilities: [String]?
    /// The client's half of the session handshake (SessionAuth); nil for a
    /// brain without a known token (a remote brain the user configured).
    public var auth: SessionAuthClaim?

    public init(client: String = SkyDive.clientName, displays: [DisplayInfo], mode: InputMode, inputBackend: String, targetApp: String? = nil,
                capture: CaptureMode = .defaultMode, confirmations: Bool = true,
                capabilities: [String]? = SkyDive.capabilities, auth: SessionAuthClaim? = nil) {
        self.client = client
        self.displays = displays
        self.modes = mode == .dryRun ? ["dry-run"] : ["dry-run", mode.rawValue]
        self.mode = mode.rawValue
        self.input_backend = inputBackend
        self.target_app = targetApp
        self.capture = capture.rawValue
        self.confirmations = confirmations ? nil : false
        self.capabilities = capabilities
        self.auth = auth
    }
}

/// session.create `auth` (SessionAuth).
public struct SessionAuthClaim: Codable, Equatable, Sendable {
    public var nonce: String
    public var proof: String
    public init(nonce: String, proof: String) {
        self.nonce = nonce
        self.proof = proof
    }
}

/// session.created `auth`: the brain proves it knows the token (SessionAuth).
public struct BrainAuthProof: Codable, Equatable, Sendable {
    public var proof: String
    public init(proof: String) { self.proof = proof }
}

// MARK: - Live mode (README: Live mode)

/// Live backends the app may start. Untested ones (the Qwen Omni stub) and
/// the offline fake stay reachable from `skydive-agent` for development only.
public enum LiveProviders {
    public static let appDefault = "gemini-live:gemini-4-live"
    public static let appVendors: Set<String> = ["gemini-live", "gemini", "openai-realtime", "realtime", "openai"]

    /// `spec` when the app may use it, else the default.
    public static func forApp(_ spec: String?) -> String {
        guard let s = spec, let vendor = s.split(separator: ":").first.map(String.init),
              appVendors.contains(vendor.lowercased()) else { return appDefault }
        return s
    }
}

/// A speech model the brain can run on this Mac (engine/skydive/voice/local_speech.py).
public struct LocalSpeechModel: Equatable, Sendable, Identifiable {
    public let id: String  // the brain's --stt spec
    public let name: String
    public let size: String
    public let note: String

    public static let all: [LocalSpeechModel] = [
        .init(id: "parakeet:v3", name: "Parakeet v3", size: "670 MB",
              note: "Recommended. Accurate and quick. 25 European languages."),
        .init(id: "canary:180m-flash", name: "Canary 180M Flash", size: "580 MB",
              note: "Fastest; misses more words. English, French, German, Spanish."),
        .init(id: "whisper:small", name: "Whisper Small", size: "250 MB",
              note: "Smallest. 99 languages. Weak on single words."),
        .init(id: "whisper:turbo", name: "Whisper Turbo", size: "1.1 GB",
              note: "Accurate. 99 languages. Slow on Intel Macs; up to 4 GB of memory."),
    ]

    /// The saved choice, or nil (cloud) when it names no model here.
    public static func named(_ id: String?) -> LocalSpeechModel? { all.first { $0.id == id } }

    /// `speech-model status` lines: "<spec> ready" or "<spec> missing".
    public static func status(line: String) -> (id: String, state: SpeechModelState)? {
        let parts = line.split(separator: " ").map(String.init)
        guard parts.count == 2, named(parts[0]) != nil, let s = SpeechModelState(line: parts[1]) else { return nil }
        return (parts[0], s)
    }
}

/// One line of `skydive speech-model install` output.
public enum SpeechModelState: Equatable, Sendable {
    case checking, unavailable, missing, ready
    case downloading(Double)
    case failed(String)

    public init?(line: String) {
        let parts = line.split(separator: " ", maxSplits: 1).map(String.init)
        switch parts.first {
        case "unavailable": self = .unavailable
        case "missing": self = .missing
        case "ready": self = .ready
        case "progress":
            guard parts.count == 2, let p = Double(parts[1]) else { return nil }
            self = .downloading(min(1, max(0, p)))
        case "error": self = .failed(parts.count == 2 ? parts[1] : "Couldn't install the speech model.")
        default: return nil
        }
    }

    /// Why `skydive speech-model remove` failed, or nil when it removed the
    /// model (exit status 0). The tool prints `error <reason>` and exits 1
    /// when files stay behind; without such a line the reason is a general one.
    public static func removalError(succeeded: Bool, output: [String]) -> String? {
        if succeeded { return nil }
        for line in output.reversed() where line.hasPrefix("error ") {
            if case .failed(let why)? = SpeechModelState(line: line), !why.isEmpty { return why }
        }
        return "Couldn't remove the speech model."
    }
}

public struct LiveStart: Codable, Equatable, Sendable {
    public var provider: String?
    /// Play the live model's voice. Spoken replies are opt-in: the brain sends
    /// no voice unless this is true.
    public var speak: Bool?
    public init(provider: String? = nil, speak: Bool? = nil) {
        self.provider = provider
        self.speak = speak
    }
}

public struct LiveState: Codable, Equatable, Sendable {
    public var on: Bool
    public var provider: String?
    public var fps: Double?
    public var error: String?
}

public struct LiveTranscript: Codable, Equatable, Sendable {
    public var role: String  // user | agent
    public var text: String
    public var final: Bool?
}

public struct LiveActivity: Codable, Equatable, Sendable {
    public var who: String  // user | agent
    public var active: Bool
    public var interrupted: Bool?
}

public struct AXQuery: Codable, Equatable, Sendable {
    public var query_id: String
    public var app: String?
}

/// One actionable element, frame in screenshot pixels of the latest frame.
public struct AXElementInfo: Codable, Equatable, Sendable {
    public var role: String
    public var title: String?
    public var label: String?
    public var placeholder: String?
    public var id: String?
    public var value: String?
    public var x: Int
    public var y: Int
    public var w: Int
    public var h: Int
    /// Element-table id (`ax.elements` only).
    public var n: Int?
    /// false when the element is disabled (`ax.elements` only; omitted when enabled).
    public var enabled: Bool?
    /// AX help text (tooltip): the name of many icon buttons.
    public var help: String?
    /// For an element with no name: its nearest named ancestor (not a window).
    public var ancestor: String?
    /// The title and text of the sheet, dialog or alert it sits in.
    public var dialog: String?
    public init(role: String, title: String? = nil, label: String? = nil, placeholder: String? = nil, id: String? = nil, value: String? = nil,
                x: Int, y: Int, w: Int, h: Int, n: Int? = nil, enabled: Bool? = nil,
                help: String? = nil, ancestor: String? = nil, dialog: String? = nil) {
        self.n = n
        self.enabled = enabled
        self.help = help
        self.ancestor = ancestor
        self.dialog = dialog
        self.role = role
        self.title = title
        self.label = label
        self.placeholder = placeholder
        self.id = id
        self.value = value
        self.x = x
        self.y = y
        self.w = w
        self.h = h
    }
}

public struct AXResult: Codable, Equatable, Sendable {
    public var query_id: String
    public var app: String?
    public var elements: [AXElementInfo]
    /// The app's window rectangles [x, y, w, h] in frame pixels.
    public var windows: [[Int]]?
    /// [width, height] of the frame these pixel coordinates belong to.
    public var frame: [Int]?
    public init(queryID: String, app: String?, elements: [AXElementInfo], windows: [[Int]]? = nil, frame: [Int]? = nil) {
        query_id = queryID
        self.app = app
        self.elements = elements
        self.windows = windows
        self.frame = frame
    }
}

/// `ax.elements`: the target app's numbered element table, pushed after the
/// frame it was read for. `unchanged: true` (no `elements`) says table
/// `table` still holds for frame `frame_seq`.
public struct AXElements: Codable, Equatable, Sendable {
    public var table: String
    public var frame_seq: UInt32
    public var frame: [Int]  // [w, h] of the frame the rects are in
    public var elements: [AXElementInfo]?
    public var truncated: Bool?
    public var unchanged: Bool?
    /// On the whole screen (no target app), the app the table was read from:
    /// the frontmost app. Absent for a table with no app (nothing readable
    /// in front) and in a session with a target app.
    public var app: String?
    public var bundle_id: String?
    public var pid: Int?
    public init(table: String, frameSeq: UInt32, frame: [Int], elements: [AXElementInfo]?, truncated: Bool? = nil, unchanged: Bool? = nil,
                app: String? = nil, bundleID: String? = nil, pid: Int32? = nil) {
        self.table = table
        frame_seq = frameSeq
        self.frame = frame
        self.elements = elements
        self.truncated = truncated
        self.unchanged = unchanged
        self.app = app
        bundle_id = bundleID
        self.pid = pid.map(Int.init)
    }
}

public struct CommandResult: Codable, Equatable, Sendable {
    public var cmd_id: String
    public var ok: Bool
    public var at: Double
    public var error: String?
    public var observed: JSONValue?

    public init(cmdID: String, ok: Bool, at: Double, error: String? = nil, observed: JSONValue? = nil) {
        self.cmd_id = cmdID
        self.ok = ok
        self.at = at
        self.error = error
        self.observed = observed
    }
}

public struct CommandResults: Codable, Equatable, Sendable {
    public var results: [CommandResult]
    public init(results: [CommandResult]) { self.results = results }
}

public enum NackScope: String, Codable, Sendable {
    case userInput = "user-input"
    case escape
    case permission
}

public struct InputNack: Codable, Equatable, Sendable {
    public var scope: NackScope
    public var cmd_ids: [String]
    public var released: [String]
    public init(scope: NackScope, cmdIDs: [String], released: [String]) {
        self.scope = scope
        self.cmd_ids = cmdIDs
        self.released = released
    }
}

/// A typed request. `replay: true` (History's "Replay in Dry-run") starts it
/// as a model task (origin "model"): a replayed title may be model text, so
/// it never becomes a remembered task or preference. Absent = typed by the user.
public struct InputTextAppend: Codable, Equatable, Sendable {
    public var text: String
    public var replay: Bool?
    public var routine_only: Bool? = nil
    /// A run started on a schedule (T11.3); only with routine_only.
    public var scheduled: Bool? = nil
    public init(text: String, replay: Bool? = nil) {
        self.text = text
        self.replay = replay
    }

    /// A Run button for a saved routine: "run <name>" with routine_only, so
    /// the brain refuses it when the session has no routine of that name and
    /// never plans the name as a new request. `scheduled`: the client started
    /// it on a schedule (T11.3); the brain then decides whether it may run and
    /// makes the first scheduled run of each routine a dry run.
    public static func routineRun(_ name: String, scheduled: Bool = false) -> InputTextAppend {
        var t = InputTextAppend(text: "run " + name)
        t.routine_only = true
        t.scheduled = scheduled ? true : nil
        return t
    }
}

/// The user (or the client) changed the model's drawings: cleared, dismissed,
/// moved with a window, paused or resumed. One feedback line for the planner.
public struct DrawEvent: Codable, Equatable, Sendable {
    public enum Kind: String, Codable, Sendable { case cleared, dismissed, moved, paused, resumed }
    public var kind: String
    public var ids: [String]?
    public var by: String?
    public init(kind: Kind, ids: [String] = [], byUser: Bool = true) {
        self.kind = kind.rawValue
        self.ids = ids.isEmpty ? nil : Array(ids.prefix(32))
        self.by = byUser ? "user" : "client"
    }
}

public struct ConfirmReply: Codable, Equatable, Sendable {
    public var confirm_id: String
    public var approved: Bool
    /// The prompt's countdown ran out with no answer (`approved` is false).
    public var timed_out: Bool?
    public init(confirmID: String, approved: Bool, timedOut: Bool? = nil) {
        self.confirm_id = confirmID
        self.approved = approved
        self.timed_out = timedOut
    }
}

public struct ClientState: Codable, Equatable, Sendable {
    public struct Point: Codable, Equatable, Sendable {
        public var x: Double
        public var y: Double
        public init(x: Double, y: Double) { self.x = x; self.y = y }
    }
    /// The element with keyboard focus in the target app (the frontmost app
    /// without a target): what Space or Return would press. `context` is the
    /// title and text of the dialog around it. Never a field's value.
    public struct Focus: Codable, Equatable, Sendable {
        public var role: String
        public var title: String
        public var context: String?
        /// cmd_id of the last command the client had run when it read this focus.
        public var after_cmd: String?
    }
    public var held: [String]
    public var frontmost_app: String?
    public var pointer: Point
    public var ax_focus: Focus?
    /// The screen is locked or the session inactive: scheduled runs are refused (T11.3).
    public var screen_locked: Bool?
    /// The focused window's title of the target app (the frontmost app
    /// without one), cleaned and capped (`WindowTitle`, P-14). Never a
    /// never-touch app's, nor in Private mode another app's.
    public var window_title: String?
    public init(held: [String], frontmostApp: String?, pointerX: Double, pointerY: Double, axFocus: (role: String, title: String)? = nil,
                focusContext: String? = nil, focusAfterCmd: String? = nil) {
        self.held = held
        self.frontmost_app = frontmostApp
        self.pointer = Point(x: pointerX, y: pointerY)
        let context = focusContext.flatMap { $0.trimmingCharacters(in: .whitespaces).isEmpty ? nil : $0 }
        self.ax_focus = axFocus.map { Focus(role: $0.role, title: $0.title, context: context, after_cmd: focusAfterCmd) }
    }

    private enum CodingKeys: String, CodingKey {
        case held, frontmost_app, pointer, ax_focus, screen_locked, window_title
    }

    /// Each report replaces the one before (spec ClientState): `frontmost_app`
    /// always goes, as null when no app is named (in Private mode: the target
    /// is not in front), so the brain never keeps an earlier name. The other
    /// optional fields are left out when there is nothing to say.
    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(held, forKey: .held)
        try c.encode(frontmost_app, forKey: .frontmost_app)
        try c.encode(pointer, forKey: .pointer)
        try c.encodeIfPresent(ax_focus, forKey: .ax_focus)
        try c.encodeIfPresent(screen_locked, forKey: .screen_locked)
        try c.encodeIfPresent(window_title, forKey: .window_title)
    }
}

public struct FrameMeta: Codable, Equatable, Sendable {
    public var seq: UInt32
    public var width: Int
    public var height: Int
    public var display: UInt32
    public var scale: Double
    public var changed_rect: [Int]?  // [x, y, w, h] in frame pixels; [] = unchanged (heartbeat)
    /// Screen area the frame shows, `[x, y, w, h]` in global points, when it is
    /// a crop (the target app's windows) rather than the whole display.
    public var region: [Double]?
    /// Target-app capture: the number of the app's windows in the frame. A
    /// change (a dialog or sheet opened) always matters, however small.
    public var windows: Int?
    /// When the pixels were captured (session clock, never after the frame's
    /// ts). The brain counts a frame captured after a command's `at` as
    /// showing it, even when the frame arrives before the acknowledgement.
    public var captured: Double?
    /// All displays in one frame (T7.5): where each display sits in it, in
    /// frame pixels, and which one holds the pointer.
    public var displays: [FrameDisplay]?
    /// Password fields in this frame, each `[x, y, w, h]` in frame pixels,
    /// clipped to the frame, at most 32 (frames only, never values). The
    /// brain asks before typed text that follows a click inside one. Nil:
    /// none known; `[]` (in a re-sent meta): they are gone.
    public var secure_rects: [[Int]]?
    public init(seq: UInt32, width: Int, height: Int, display: UInt32, scale: Double, changedRect: [Int]?, region: [Double]? = nil,
                windows: Int? = nil, captured: Double? = nil, displays: [FrameDisplay]? = nil, secureRects: [[Int]]? = nil) {
        self.seq = seq
        self.width = width
        self.height = height
        self.display = display
        self.scale = scale
        self.changed_rect = changedRect
        self.region = region
        self.windows = windows
        self.captured = captured
        self.displays = displays
        self.secure_rects = secureRects
    }
}

/// One display inside an all-displays frame: its id, its `[x, y, w, h]` in
/// the frame's pixels, and whether the pointer is on it.
public struct FrameDisplay: Codable, Equatable, Sendable {
    public var id: UInt32
    public var rect: [Int]
    public var pointer: Bool?
    public init(id: UInt32, rect: [Int], pointer: Bool? = nil) {
        self.id = id
        self.rect = rect
        self.pointer = pointer
    }
}

// MARK: - Typed payloads (brain -> client)

public struct SessionCreated: Codable, Equatable, Sendable {
    public var routines: Bool? = nil
    public var session: String
    public var brain: String?
    public var provider: String?
    public var decider: String?
    /// The brain's speech-to-text runs on this Mac (whisper-local). Absent from older brains.
    public var voice_local: Bool?
    /// Present when session.create carried auth (SessionAuth).
    public var auth: BrainAuthProof?
    /// Apps the user marked never touch (NeverTouchList), for a client that
    /// declared the `never_touch` capability.
    public var never_touch: [String]?
}

public enum AgentLabel: String, Codable, CaseIterable, Sendable {
    case listening = "Listening"
    case thinking = "Thinking"
    case working = "Working"
    case paused = "Paused"
    case waiting = "Waiting for you"
    case idle = "Idle"
}

public struct LabelUpdated: Codable, Equatable, Sendable {
    public var label: String
    public var detail: String?
    public init(label: String, detail: String? = nil) {
        self.label = label
        self.detail = detail
    }
    public var known: AgentLabel { AgentLabel(rawValue: label) ?? .working }
}

public struct WireCommand: Codable, Equatable, Sendable {
    public struct Target: Codable, Equatable, Sendable {
        public var x: Double
        public var y: Double
        public var display: UInt32?
    }
    /// Element commands: the table the id was taken from.
    public struct ElementRef: Codable, Equatable, Sendable {
        public var table: String
        public var n: Int
        public init(table: String, n: Int) {
            self.table = table
            self.n = n
        }
    }
    /// `copy X Y W H`: the picture the brain cut from the frame, as a base64 PNG.
    public struct Picture: Codable, Equatable, Sendable {
        public var png: String
        public var width: Int?
        public var height: Int?
        public init(png: String, width: Int? = nil, height: Int? = nil) {
            self.png = png
            self.width = width
            self.height = height
        }
    }
    public var cmd_id: String
    public var line: String
    public var target: Target?
    public var mode: String?
    public var image: Picture?
    /// Newest frame seq the model had seen when it wrote this line.
    public var frame_seq: UInt32?
    public var element: ElementRef?
    /// The line took the brain's fast safety path: act through AX only, and
    /// refuse with `ax_focus_failed` rather than click or type at the
    /// element's centre when AX focus fails.
    public var ax_only: Bool?
    /// An `open` line the user asked for directly ("open Chrome", typed or
    /// spoken): bring the app forward in Background too. Opens the model plans
    /// mid-task never carry it, so Background still never takes focus then.
    public var front: Bool?
    /// Only with an `open` of a web link after the task already opened one:
    /// show it in that link's tab when this client can tell which tab that is.
    public var same_tab: Bool?
    /// Only with a `type` line, or a press or key hold that types a character
    /// or pastes: the brain's gate let it into a password field (the user said
    /// yes, or turned confirmations off). Without it the client refuses to type
    /// into a focused password field with `secure_field` (S-16).
    public var secure_ok: Bool?
    /// What the brain's gate decided about the line (T12.3). Descriptive only:
    /// the client parses and checks the line itself and goes by the line.
    public var action: CommandAction?
    public init(cmdID: String, line: String, frameSeq: UInt32? = nil, mode: String? = nil, element: ElementRef? = nil,
                axOnly: Bool? = nil, front: Bool? = nil, sameTab: Bool? = nil, secureOK: Bool? = nil,
                action: CommandAction? = nil) {
        self.cmd_id = cmdID
        self.line = line
        self.frame_seq = frameSeq
        self.mode = mode
        self.element = element
        self.ax_only = axOnly
        self.front = front
        self.same_tab = sameTab
        self.secure_ok = secureOK
        self.action = action
    }
}

/// A line's action and the gate's reading of it (T12.3): the brain's verb, the
/// kind of action (pointer, keys, text, element, app, clipboard, show, draw,
/// other), the gate's categories, and whether the user approved it when asked.
public struct CommandAction: Codable, Equatable, Sendable {
    public var verb: String
    public var kind: String
    public var categories: [String]
    public var asked: Bool
    public var fast: Bool?
    public var risk: Double?
    public init(verb: String, kind: String, categories: [String], asked: Bool, fast: Bool? = nil, risk: Double? = nil) {
        self.verb = verb
        self.kind = kind
        self.categories = categories
        self.asked = asked
        self.fast = fast
        self.risk = risk
    }
}

public struct CommandsEvent: Codable, Equatable, Sendable {
    public var cmds: [WireCommand]
    public var turn: String?
    public var frame_seq: UInt32?
    public init(cmds: [WireCommand], turn: String? = nil, frameSeq: UInt32? = nil) {
        self.cmds = cmds
        self.turn = turn
        self.frame_seq = frameSeq
    }
}

/// The brain stopped the run these lines belong to (Stop, Esc twice, a
/// takeover, a timeout): a `wait` among them that is running ends now, so the
/// brain's release of a held button does not queue behind it.
public struct CommandsCancel: Codable, Equatable, Sendable {
    public var cmd_ids: [String]
    public init(cmdIDs: [String]) {
        self.cmd_ids = cmdIDs
    }
}

/// The newest picture is too old to plan on (a still screen sends only
/// heartbeats that repeat it): capture a new one now and send it as a frame,
/// even when nothing changed. Only to clients with `frame.request`.
public struct FrameRequest: Codable, Equatable, Sendable {
    public var request_id: String
    public init(requestID: String) {
        self.request_id = requestID
    }
}

public struct SafetyEvent: Codable, Equatable, Sendable {
    public var cmd_id: String
    public var risk: Double?
    public var outcome: String?
    public var reason: String?
    /// `computer.safety.started` for a line that acts at a point: where, in
    /// pixels of frame `frame_seq`. Feedback only (the overlay flies there).
    public var target: WireCommand.Target?
    public var frame_seq: UInt32?
    /// A second `computer.safety.finished` for a line that showed a target
    /// but was not sent after all (stale target, repeat guard, declined).
    public var withdrawn: Bool?
}

public struct ConfirmRequest: Codable, Equatable, Sendable {
    public var confirm_id: String
    public var cmd_id: String?
    public var summary: String
    public var countdown_s: Double
    /// A spoken yes or no may answer it (T9.5); the brain then sends confirm.closed.
    public var voice: Bool?
    public init(confirmID: String, cmdID: String?, summary: String, countdown: Double, voice: Bool? = nil) {
        self.confirm_id = confirmID
        self.cmd_id = cmdID
        self.summary = summary
        self.countdown_s = countdown
        self.voice = voice
    }
}

/// The brain answered an open confirmation itself, from a spoken yes or no
/// (T9.5): close the prompt without sending confirm.reply.
public struct ConfirmClosed: Codable, Equatable, Sendable {
    public var confirm_id: String
    public var approved: Bool
    public var by: String
    public init(confirmID: String, approved: Bool, by: String = "voice") {
        self.confirm_id = confirmID
        self.approved = approved
        self.by = by
    }
}

public struct InkDraw: Codable, Equatable, Sendable {
    public var shape: String  // circle | rect | arrow | line | text | clear
    public var params: JSONValue
    public var color: String?
    public var ttl_ms: Int?
    public init(shape: String, params: JSONValue, color: String? = nil, ttlMs: Int? = nil) {
        self.shape = shape
        self.params = params
        self.color = color
        self.ttl_ms = ttlMs
    }
}

public struct SayEvent: Codable, Equatable, Sendable { public var text: String }

public struct RoutineStep: Codable, Equatable, Sendable {
    public var action: String
    public var role: String?
    public var label: String?
    public var word: Int?

    public init(action: String, role: String? = nil, label: String? = nil, word: Int? = nil) {
        self.action = action
        self.role = role
        self.label = label
        self.word = word
    }
}

public struct RoutinePlan: Codable, Equatable, Sendable {
    public var request: String
    public var target: String
    public var steps: [RoutineStep]

    public init(request: String, target: String, steps: [RoutineStep]) {
        self.request = request
        self.target = target
        self.steps = steps
    }
}

public struct NamedRoutine: Codable, Equatable, Sendable {
    public var name: String
    public var plan: RoutinePlan

    public init(name: String, plan: RoutinePlan) {
        self.name = name
        self.plan = plan
    }
}

/// routines.set: replaces the session's routines (opt-in: only after
/// session.created says `routines: true`). An empty list clears them; it
/// never starts a task. The client owns its saved routines.
public struct RoutinesSet: Codable, Equatable, Sendable {
    public var routines: [NamedRoutine]

    public init(routines: [NamedRoutine]) {
        self.routines = routines
    }
}

/// Hands-free (T9.8): turn on listening without a key, after the user agreed.
public struct HandsFreeStart: Codable, Equatable, Sendable {
    public var wake_word: Bool?
    /// The user accepted that room audio goes to the cloud speech service.
    public var cloud_ok: Bool?
    public init(wakeWord: Bool, cloudOK: Bool) {
        self.wake_word = wakeWord
        self.cloud_ok = cloudOK
    }
}

/// Hands-free is on, or off with why.
public struct HandsFreeState: Codable, Equatable, Sendable {
    public var on: Bool
    public var wake_word: Bool?
    public var reason: String?
    public init(on: Bool, wakeWord: Bool? = nil, reason: String? = nil) {
        self.on = on
        self.wake_word = wakeWord
        self.reason = reason
    }
}

/// Hands-free heard an utterance: started a task, or ignored it and why.
/// Never the words of ignored speech.
public struct VoiceHeard: Codable, Equatable, Sendable {
    public var started: Bool
    public var reason: String?
    public init(started: Bool, reason: String? = nil) {
        self.started = started
        self.reason = reason
    }
}

/// Push to talk: the words heard so far while they stream in (T9.9). Display only.
public struct VoiceTranscript: Codable, Equatable, Sendable {
    public var text: String
    public init(text: String) { self.text = text }
}

/// A watch ("tell me when ...", T11.4) started or ended. A watch never acts.
public struct WatchUpdated: Codable, Equatable, Identifiable, Sendable {
    public var watch_id: String
    public var condition: String
    public var state: String  // watching | seen | expired | cancelled
    public var checks: Int?
    public var id: String { watch_id }
    public init(watchID: String, condition: String, state: String, checks: Int? = nil) {
        self.watch_id = watchID
        self.condition = condition
        self.state = state
        self.checks = checks
    }
}

/// Cancel a running watch.
public struct WatchCancel: Codable, Equatable, Sendable {
    public var watch_id: String
    public init(watchID: String) { self.watch_id = watchID }
}

/// input.audio.end: the talk (or dictation) keys were released.
public struct InputAudioEnd: Codable, Equatable, Sendable {
    /// Where the pointer was, in global points: a spoken "click" lands there.
    public var pointer: ClientState.Point?
    /// The dictation keys (T9.6): the words are typed, never planned.
    public var dictation: Bool?
    public init(pointer: ClientState.Point?, dictation: Bool? = nil) {
        self.pointer = pointer
        self.dictation = dictation
    }
}

/// How a task ended (T8.2): done, asked, or one of the ways it did not
/// finish, with the brain's reason in plain words.
public struct TaskEnding: Codable, Equatable, Sendable {
    public var status: String  // done | asked | unverified | max_turns | timeout | stopped | stuck | error
    public var reason: String
    public init(status: String, reason: String) {
        self.status = status
        self.reason = reason
    }

    /// A short label for the task list; the reason says the rest.
    public var headline: String {
        switch status {
        case "done": return "Done"
        case "asked": return "Waiting for your answer"
        case "unverified": return "Not verified"
        case "max_turns": return "Out of turns"
        case "timeout": return "Timed out"
        case "stopped": return "Stopped"
        case "stuck": return "Stuck"
        case "error": return "Failed"
        default: return "Ended"
        }
    }

    /// The reason to show after `headline`, or "" when it only repeats it:
    /// the brain's bare fallbacks ("Done", "Stopped", "Failed", "Waiting
    /// for your answer") would otherwise read "Done: Done".
    public var shownReason: String {
        let r = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        let bare = r.hasSuffix(".") ? String(r.dropLast()) : r
        let repeats = [headline, status].contains { bare.caseInsensitiveCompare($0) == .orderedSame }
        return repeats ? "" : r
    }
}

public struct TaskUpdated: Codable, Equatable, Sendable {
    public var routine: RoutinePlan? = nil
    public var task_id: String
    public var state: String
    public var title: String
    public var notes: [String]?
    /// "user" when the user started it (typed, spoken, re-activated); "model"
    /// for a task the model added. Memory keeps only "user" tasks.
    public var origin: String?
    /// How a finished task ended; nil while it runs and from older brains.
    public var ending: TaskEnding?
    /// True on a queued request that waits for the user (after a failed task,
    /// or restored after a brain restart, P-30); nil otherwise and from older brains.
    public var paused: Bool?
    public init(taskID: String, state: String, title: String, notes: [String]? = nil, origin: String? = nil,
                ending: TaskEnding? = nil, paused: Bool? = nil) {
        self.task_id = taskID
        self.state = state
        self.title = title
        self.notes = notes
        self.origin = origin
        self.ending = ending
        self.paused = paused
    }

    public var startedByUser: Bool { origin == "user" }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        // Task ids may arrive as numbers (the Python task store uses ints).
        if let s = try? c.decode(String.self, forKey: .task_id) {
            task_id = s
        } else {
            task_id = String(try c.decode(Int.self, forKey: .task_id))
        }
        state = try c.decode(String.self, forKey: .state)
        title = (try? c.decode(String.self, forKey: .title)) ?? ""
        if let list = try? c.decode([String].self, forKey: .notes) {
            notes = list
        } else if let one = try? c.decode(String.self, forKey: .notes) {
            notes = [one]
        } else {
            notes = nil
        }
        origin = try? c.decode(String.self, forKey: .origin)
        routine = try? c.decode(RoutinePlan.self, forKey: .routine)
        ending = try? c.decode(TaskEnding.self, forKey: .ending)
        paused = try? c.decodeIfPresent(Bool.self, forKey: .paused)
    }
}

public struct ClockReport: Codable, Equatable, Sendable {
    public var cmd_id: String
    public var obs: Double?
    public var net: Double?
    public var inf: Double?
    public var line: Double?
    public var disp: Double?
    public var app: Double?
    public var fb: Double?
}

public struct ErrorEvent: Codable, Equatable, Sendable {
    public var code: String
    public var message: String

    public init(code: String, message: String) {
        self.code = code
        self.message = message
    }
}

public enum SkyDive {
    public static let version = "0.1.0"
    public static let clientName = "SkyDive.app/0.1"
    /// Value put in kCGEventSourceUserData on every event SkyDive posts, so the
    /// listen-only tap can tell agent input from user input. Same as the Python core.
    public static let eventTag: Int64 = 0x05C7_D1FE
    public static let defaultBrainURL = "ws://127.0.0.1:8765/v1/session"
    public static let capabilities = ["ax.query", "ax.elements", "live", "voice.out"]
    /// Instant commands that need no model or key (engine/skydive/control/quick_commands.py).
    public static let instantExamples = ["scroll down", "next tab", "zoom in", "open Safari", "again"]
}

// MARK: - Receipts (T10.2)

/// One line of a run's receipt: what the policy said and what came of it.
public struct ReceiptLine: Codable, Equatable, Sendable {
    public var turn: Int
    public var line: String
    public var verdict: String  // allow | confirm | deny | none
    public var result: String
    public var asked: Bool?
    public var approved: Bool?
    public init(turn: Int, line: String, verdict: String, result: String, asked: Bool? = nil, approved: Bool? = nil) {
        self.turn = turn
        self.line = line
        self.verdict = verdict
        self.result = result
        self.asked = asked
        self.approved = approved
    }
}

/// What a finished planned task did (T8.2), as the brain wrote it: every
/// string scrubbed, typed text masked. History shows it and exports it (T10.2).
public struct Receipt: Codable, Equatable, Sendable {
    public struct Confirmations: Codable, Equatable, Sendable {
        public var asked: Int
        public var approved: Int
    }
    public struct DoneCheck: Codable, Equatable, Sendable {
        public var p: Double
        public var threshold: Double?
        public var expected: String
    }

    public var request: String
    public var mode: String
    public var planner: String
    public var status: String
    public var reason: String
    public var turns: Int
    public var commands: Int
    public var lines: [ReceiptLine]
    public var lines_left_out: Int
    public var confirmations: Confirmations
    public var done_check: DoneCheck?
    public var evidence: [String]
    /// The before and after pictures (P-25), by id; nil when the user has
    /// receipt pictures off. Kept in History: the ids are file names.
    public var pictures: ReceiptPictures?

    /// The receipt with typed text masked again, for storage on disk.
    public var masked: Receipt {
        var r = self
        r.request = TypedText.masked(request)
        r.lines = lines.map { var l = $0; l.line = TypedText.masked(l.line); l.result = TypedText.masked(l.result); return l }
        return r
    }

    /// One self-contained Markdown file for a bug report or a record.
    public func markdown(title: String, started: Date) -> String {
        var out = ["# Receipt: \(title)", ""]
        out.append("- When: \(ISO8601DateFormatter().string(from: started))")
        out.append("- Mode: \(mode); planner: \(planner)")
        out.append("- Ended: \(status): \(reason)")
        out.append("- Turns: \(turns); commands: \(commands)")
        out.append("- Confirmations: \(confirmations.asked) asked, \(confirmations.approved) approved")
        if let d = done_check {
            out.append("- Done check: p=\(String(format: "%.2f", d.p))" + (d.threshold.map { " (threshold \($0))" } ?? ""))
        }
        out += ["", "| Turn | Line | Policy | Result |", "|---|---|---|---|"]
        for l in lines {
            let answer = l.asked == true ? (l.approved == true ? " (you approved)" : " (you declined)") : ""
            out.append("| \(l.turn) | `\(cell(l.line))` | \(l.verdict) | \(cell(l.result))\(answer) |")
        }
        if lines_left_out > 0 { out += ["", "\(lines_left_out) more lines are in the brain's run log."] }
        if !evidence.isEmpty {
            out.append("")
            out.append("Evidence (app text is untrusted):")
            out += evidence.map { "- \($0)" }
        }
        out.append("")
        out.append("Typed text is masked and secrets are redacted.")
        return out.joined(separator: "\n") + "\n"
    }

    private func cell(_ s: String) -> String {
        s.replacingOccurrences(of: "|", with: "\\|").replacingOccurrences(of: "\n", with: " ").replacingOccurrences(of: "`", with: "'")
    }
}

/// task.receipt: the receipt of one finished task.
/// A receipt's before and after pictures (P-25), as the brain names them:
/// each an id (a file name in the brain's data_dir/receipt-pictures, on the
/// brain's machine), or nil when it was not kept, with the reason in
/// `not_kept`. Never bytes or a path: the app reads the files itself
/// (SkyDiveDesktop `ReceiptPictureFile`).
public struct ReceiptPictures: Codable, Equatable, Sendable {
    public struct NotKept: Codable, Equatable, Sendable {
        public var before: String?
        public var after: String?
        public init(before: String? = nil, after: String? = nil) {
            self.before = before
            self.after = after
        }
    }
    public var before: String?
    public var after: String?
    public var not_kept: NotKept?
    public init(before: String? = nil, after: String? = nil, not_kept: NotKept? = nil) {
        self.before = before
        self.after = after
        self.not_kept = not_kept
    }
}

public struct TaskReceipt: Codable, Equatable, Sendable {
    public var task_id: String
    public var receipt: Receipt
    public init(taskID: String, receipt: Receipt) {
        self.task_id = taskID
        self.receipt = receipt
    }

    enum CodingKeys: String, CodingKey { case task_id, receipt }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        // Task ids may arrive as numbers (the Python task store uses ints).
        if let s = try? c.decode(String.self, forKey: .task_id) {
            task_id = s
        } else {
            task_id = String(try c.decode(Int.self, forKey: .task_id))
        }
        receipt = try c.decode(Receipt.self, forKey: .receipt)
    }
}
