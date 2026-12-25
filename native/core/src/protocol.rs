//! Client <-> brain wire contract, v1. The source of truth is
//! `spec/skydive-protocol.v1.json`; `native/core/tests/spec.rs` checks this file
//! against it.

use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const SESSION_PATH: &str = "/v1/session";
pub const DEFAULT_BRAIN_URL: &str = "ws://127.0.0.1:8765/v1/session";

pub mod ev {
    // client -> brain
    pub const SESSION_CREATE: &str = "session.create";
    pub const INPUT_TEXT_APPEND: &str = "input.text.append";
    pub const INPUT_AUDIO_END: &str = "input.audio.end";
    pub const COMMAND_RESULTS: &str = "computer.command.results";
    pub const INPUT_NACK: &str = "computer.input.nack";
    pub const TASK_ACTIVATE: &str = "task.activate";
    pub const TASK_DISMISS: &str = "task.dismiss";
    pub const TASK_FINISH: &str = "task.finish";
    pub const CONFIRM_REPLY: &str = "confirm.reply";
    pub const CLIENT_STATE: &str = "client.state";
    pub const FRAME_META: &str = "media.frame.meta";
    pub const LIVE_START: &str = "live.start";
    pub const LIVE_STOP: &str = "live.stop";
    pub const AX_RESULT: &str = "ax.result";
    pub const AX_ELEMENTS: &str = "ax.elements";
    /// macOS app companion events; this skeleton does not send them yet.
    pub const MEMORY_SET: &str = "memory.set";
    pub const ROUTINES_SET: &str = "routines.set";
    pub const ANSWER_INSERT: &str = "answer.insert";
    /// TODO(draw): drawing feedback (docs/draw.md); sent only by clients with
    /// the `draw` capability, which this client does not have yet.
    pub const DRAW_EVENT: &str = "draw.event";
    /// Hands-free listening (T9.8): only clients with the `hands_free`
    /// capability send these; this client does not.
    pub const HANDSFREE_START: &str = "handsfree.start";
    pub const HANDSFREE_STOP: &str = "handsfree.stop";
    /// Cancel a watch (T11.4): only clients with `watchers` send it.
    pub const WATCH_CANCEL: &str = "watch.cancel";
    // brain -> client
    pub const SESSION_CREATED: &str = "session.created";
    pub const LABEL_UPDATED: &str = "computer.label.updated";
    pub const COMMANDS: &str = "computer.commands";
    /// The brain stopped the run: a `wait` it names that is running ends now.
    pub const COMMANDS_CANCEL: &str = "computer.commands.cancel";
    pub const SAFETY_STARTED: &str = "computer.safety.started";
    pub const SAFETY_FINISHED: &str = "computer.safety.finished";
    pub const CONFIRM_REQUEST: &str = "confirm.request";
    /// The brain answered a confirmation itself (a spoken yes or no, T9.5).
    /// Sent only to clients with the `voice_confirm` capability: never to this one.
    pub const CONFIRM_CLOSED: &str = "confirm.closed";
    pub const INK_DRAW: &str = "ink.draw";
    pub const SAY: &str = "say";
    pub const TASK_UPDATED: &str = "task.updated";
    pub const CLOCK_REPORT: &str = "clock.report";
    pub const ERROR: &str = "error";
    pub const LIVE_STATE: &str = "live.state";
    pub const LIVE_TRANSCRIPT: &str = "live.transcript";
    pub const LIVE_ACTIVITY: &str = "live.activity";
    pub const AX_QUERY: &str = "ax.query";
    /// Hands-free state and what it heard (T9.8): never sent to this client.
    pub const HANDSFREE_STATE: &str = "handsfree.state";
    pub const VOICE_HEARD: &str = "voice.heard";
    /// Push-to-talk words as they stream in (T9.9): never sent to this client.
    pub const VOICE_TRANSCRIPT: &str = "voice.transcript";
    /// A finished task's receipt (T10.2): only to clients with `receipts`.
    pub const TASK_RECEIPT: &str = "task.receipt";
    /// A watch started or ended (T11.4): only to clients with `watchers`.
    pub const WATCH_UPDATED: &str = "watch.updated";
    /// Take a new picture now: only to clients with `frame.request`,
    /// never to this one. It needs none: `Client::capture_once` grabs the
    /// screen afresh for every frame, heartbeats included, so its newest
    /// frame is never an old picture repeated.
    pub const FRAME_REQUEST: &str = "media.frame.request";
}

pub const CLIENT_TO_BRAIN: [&str; 22] = [
    ev::SESSION_CREATE,
    ev::INPUT_TEXT_APPEND,
    ev::INPUT_AUDIO_END,
    ev::COMMAND_RESULTS,
    ev::INPUT_NACK,
    ev::TASK_ACTIVATE,
    ev::TASK_DISMISS,
    ev::TASK_FINISH,
    ev::CONFIRM_REPLY,
    ev::CLIENT_STATE,
    ev::FRAME_META,
    ev::LIVE_START,
    ev::LIVE_STOP,
    ev::AX_RESULT,
    ev::AX_ELEMENTS,
    ev::MEMORY_SET,
    ev::ROUTINES_SET,
    ev::ANSWER_INSERT,
    ev::DRAW_EVENT,
    ev::HANDSFREE_START,
    ev::HANDSFREE_STOP,
    ev::WATCH_CANCEL,
];
pub const BRAIN_TO_CLIENT: [&str; 23] = [
    ev::SESSION_CREATED,
    ev::LABEL_UPDATED,
    ev::COMMANDS,
    ev::COMMANDS_CANCEL,
    ev::SAFETY_STARTED,
    ev::SAFETY_FINISHED,
    ev::CONFIRM_REQUEST,
    ev::CONFIRM_CLOSED,
    ev::INK_DRAW,
    ev::SAY,
    ev::TASK_UPDATED,
    ev::CLOCK_REPORT,
    ev::ERROR,
    ev::LIVE_STATE,
    ev::LIVE_TRANSCRIPT,
    ev::LIVE_ACTIVITY,
    ev::AX_QUERY,
    ev::HANDSFREE_STATE,
    ev::VOICE_HEARD,
    ev::VOICE_TRANSCRIPT,
    ev::TASK_RECEIPT,
    ev::WATCH_UPDATED,
    ev::FRAME_REQUEST,
];

/// Capabilities this skeleton implements. `live` and `voice.out` come later.
pub const CAPABILITIES: [&str; 2] = ["ax.query", "ax.elements"];
/// Declared by a client that can `open` apps, folders and links (one whose
/// backends have an opener): the brain sends `open` lines to it. Without it
/// the brain refuses them for a Windows or Linux client.
pub const OPEN_CAPABILITY: &str = "open";
/// Declared by a client that blacks out never-touch apps in every frame and
/// refuses input that would land on one (one whose backends list windows):
/// the brain then sends it the list in `session.created` and accepts its
/// whole-screen sessions while the list is set.
pub const NEVER_TOUCH_CAPABILITY: &str = "never_touch";

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq, Default)]
#[serde(rename_all = "kebab-case")]
pub enum Mode {
    /// Plan every event, post nothing. The default.
    #[default]
    DryRun,
    /// Act on the bound target app only, without the user's pointer.
    Background,
    /// Post real input; needs explicit drive consent.
    Drive,
    /// Explain, point and draw; never act. The client refuses every
    /// input-posting command itself, whatever the brain sends.
    Guide,
}

impl Mode {
    pub fn as_str(self) -> &'static str {
        match self {
            Mode::DryRun => "dry-run",
            Mode::Background => "background",
            Mode::Drive => "drive",
            Mode::Guide => "guide",
        }
    }
    pub fn parse(s: &str) -> Option<Mode> {
        match s {
            "dry-run" => Some(Mode::DryRun),
            "background" => Some(Mode::Background),
            "drive" => Some(Mode::Drive),
            "guide" => Some(Mode::Guide),
            _ => None,
        }
    }
    /// Modes where nothing is ever posted to an app.
    pub fn posts_nothing(self) -> bool {
        matches!(self, Mode::DryRun | Mode::Guide)
    }
}

/// `platform` in session.create: which keyboard the planner writes for
/// (ctrl shortcuts on Windows and Linux, cmd on macOS).
pub const PLATFORMS: [&str; 3] = ["macos", "windows", "linux"];

/// The platform a client binary declares, from its name: "skydive-windows/…"
/// is windows, "skydive-linux/…" linux. Other names (tests) declare none and
/// the brain assumes macOS.
pub fn platform_of(client_name: &str) -> Option<&'static str> {
    let base = client_name.split('/').next().unwrap_or_default();
    match base {
        "skydive-windows" => Some("windows"),
        "skydive-linux" => Some("linux"),
        _ => None,
    }
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Envelope {
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub session: Option<String>,
    #[serde(default)]
    pub ts: f64,
    pub data: Value,
}

// ------------------------------------------------------------------ client -> brain

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct DisplayInfo {
    pub id: u32,
    pub width_pt: f64,
    pub height_pt: f64,
    pub scale: f64,
    pub origin: [f64; 2],
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct SessionCreate {
    pub client: String,
    pub displays: Vec<DisplayInfo>,
    pub modes: Vec<Mode>,
    pub mode: Mode,
    pub input_backend: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub target_app: Option<String>,
    pub capabilities: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub drive_consent: Option<bool>,
    /// macos, windows or linux; absent: the brain assumes its own OS.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub platform: Option<String>,
    /// The client's half of the session handshake (crate::auth).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub auth: Option<AuthClaim>,
}

/// session.create `auth`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct AuthClaim {
    pub nonce: String,
    pub proof: String,
}

/// session.created `auth`: the brain's proof.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct BrainProof {
    pub proof: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct FrameMeta {
    pub seq: u32,
    pub width: u32,
    pub height: u32,
    pub display: u32,
    pub scale: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub changed_rect: Option<Vec<i64>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub region: Option<[f64; 4]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub windows: Option<u32>,
    /// When the pixels were captured (session clock, never after the frame's
    /// ts). The brain counts a frame captured after a command's `at` as
    /// showing it, even when the frame arrives before the acknowledgement.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub captured: Option<f64>,
    /// Password fields in the frame, `[x, y, w, h]` in frame pixels (at most
    /// 32; the spec's `secure_rects`). The Windows and Linux clients send
    /// none; the field is here so a metadata payload with it decodes.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub secure_rects: Option<Vec<[i64; 4]>>,
    /// All displays in one frame (`--all-displays`, crate::displays): each
    /// display's place in the frame. `region` is then their bounding box in
    /// global points, and `display` the pointer's display.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub displays: Option<Vec<FrameDisplay>>,
}

/// One display inside an all-displays frame: its id, its `[x, y, w, h]` in
/// the frame's pixels, and whether the pointer is on it.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct FrameDisplay {
    pub id: u32,
    pub rect: [u32; 4],
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pointer: Option<bool>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct CommandResult {
    pub cmd_id: String,
    pub ok: bool,
    pub at: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub observed: Option<Value>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct CommandResults {
    pub results: Vec<CommandResult>,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum NackScope {
    UserInput,
    Escape,
    Permission,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct InputNack {
    pub scope: NackScope,
    pub cmd_ids: Vec<String>,
    pub released: Vec<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ConfirmReply {
    pub confirm_id: String,
    pub approved: bool,
    /// The prompt's countdown ran out with no answer (`approved` is false).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub timed_out: Option<bool>,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq)]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ClientState {
    pub held: Vec<String>,
    /// With a target (Private mode): its name when it is frontmost, else
    /// null, never another app's name. Full screen: the app in front.
    pub frontmost_app: Option<String>,
    pub pointer: Point,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub drive_consent: Option<bool>,
    /// The foreground window's title, cleaned (P-14): never a never-touch
    /// app's, and in Private mode only the target's (privacy::title_for_wire).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub window_title: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Default)]
pub struct AxElement {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub n: Option<u32>,
    pub role: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub label: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub placeholder: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub value: Option<String>,
    /// `Some(false)` for a disabled element; omitted when enabled.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub enabled: Option<bool>,
    pub x: i64,
    pub y: i64,
    pub w: i64,
    pub h: i64,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct AxElements {
    pub table: String,
    pub frame_seq: u32,
    pub frame: [u32; 2],
    #[serde(skip_serializing_if = "Option::is_none")]
    pub elements: Option<Vec<AxElement>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub truncated: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unchanged: Option<bool>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct AxResult {
    pub query_id: String,
    pub app: Option<String>,
    pub elements: Vec<AxElement>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub frame: Option<[u32; 2]>,
}

// ------------------------------------------------------------------ brain -> client

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct SessionCreated {
    pub session: String,
    pub brain: String,
    #[serde(default)]
    pub provider: Option<String>,
    #[serde(default)]
    pub decider: Option<String>,
    /// Present when session.create carried a claim (crate::auth).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub auth: Option<BrainProof>,
    /// The user's never-touch apps; the brain sends them only to a client
    /// that declares `never_touch`. `open` refuses what resolves to one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub never_touch: Option<Vec<String>>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct LabelUpdated {
    pub label: String,
    #[serde(default)]
    pub detail: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq)]
pub struct Target {
    pub x: f64,
    pub y: f64,
    #[serde(default)]
    pub display: Option<u32>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ElementRef {
    pub table: String,
    pub n: u32,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct WireCommand {
    pub cmd_id: String,
    pub line: String,
    #[serde(default)]
    pub seq: Option<u32>,
    #[serde(default)]
    pub frame_seq: Option<u32>,
    #[serde(default)]
    pub mode: Option<Mode>,
    #[serde(default)]
    pub target: Option<Target>,
    #[serde(default)]
    pub element: Option<ElementRef>,
    /// What the brain's gate decided about the line (T12.3). Descriptive only:
    /// the client parses and checks the line itself and goes by the line.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action: Option<CommandAction>,
    /// On an `open` the user asked for directly ("open Chrome"): bring the
    /// app forward, in Background too.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub front: Option<bool>,
    /// On a type line, or a press or key hold that types or pastes: the
    /// brain's gate let it into a password field (S-16). Without it the
    /// client refuses such a line into a focused password field with
    /// `secure_field` (crate::secure).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub secure_ok: Option<bool>,
}

/// A line's action and the gate's reading of it (T12.3).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct CommandAction {
    pub verb: String,
    pub kind: String,
    pub categories: Vec<String>,
    pub asked: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fast: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub risk: Option<f64>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Commands {
    pub cmds: Vec<WireCommand>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub frame_seq: Option<u32>,
}

/// The brain stopped the run these lines belong to (Stop, Esc twice, a
/// takeover, a timeout): a `wait` among them that is running ends now, so
/// the brain's release of a held button does not queue behind it.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct CommandsCancel {
    pub cmd_ids: Vec<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ConfirmRequest {
    pub confirm_id: String,
    #[serde(default)]
    pub cmd_id: Option<String>,
    pub summary: String,
    pub countdown_s: f64,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Say {
    pub text: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct ErrorEvent {
    pub code: String,
    pub message: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct AxQuery {
    pub query_id: String,
    #[serde(default)]
    pub app: Option<String>,
}

/// How a finished task ended (T8.2): its status and the brain's reason in plain words.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct TaskEnding {
    pub status: String,
    pub reason: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct TaskUpdated {
    pub task_id: Value,
    pub state: String,
    pub title: String,
    /// Absent while the task runs, and from older brains.
    #[serde(default)]
    pub ending: Option<TaskEnding>,
}

/// A decoded brain event. Events this skeleton does not act on stay `Other`.
#[derive(Debug, Clone, PartialEq)]
pub enum BrainEvent {
    SessionCreated(SessionCreated),
    Label(LabelUpdated),
    Commands(Commands),
    CommandsCancel(CommandsCancel),
    ConfirmRequest(ConfirmRequest),
    Say(Say),
    Error(ErrorEvent),
    AxQuery(AxQuery),
    TaskUpdated(TaskUpdated),
    Other(String),
}

impl BrainEvent {
    pub fn parse(text: &str) -> Result<BrainEvent, String> {
        let env: Envelope = serde_json::from_str(text).map_err(|e| format!("bad envelope: {e}"))?;
        fn data<T: serde::de::DeserializeOwned>(env: &Envelope) -> Result<T, String> {
            serde_json::from_value(env.data.clone()).map_err(|e| format!("bad {} data: {e}", env.kind))
        }
        Ok(match env.kind.as_str() {
            ev::SESSION_CREATED => BrainEvent::SessionCreated(data(&env)?),
            ev::LABEL_UPDATED => BrainEvent::Label(data(&env)?),
            ev::COMMANDS => {
                let mut batch: Commands = data(&env)?;
                // As on Swift, the batch supplies only missing frame references.
                // The session still handles legacy seq and validates the mapping.
                if let Some(seq) = batch.frame_seq {
                    for cmd in &mut batch.cmds {
                        cmd.frame_seq.get_or_insert(seq);
                    }
                }
                BrainEvent::Commands(batch)
            }
            ev::COMMANDS_CANCEL => BrainEvent::CommandsCancel(data(&env)?),
            ev::CONFIRM_REQUEST => BrainEvent::ConfirmRequest(data(&env)?),
            ev::SAY => BrainEvent::Say(data(&env)?),
            ev::ERROR => BrainEvent::Error(data(&env)?),
            ev::AX_QUERY => BrainEvent::AxQuery(data(&env)?),
            ev::TASK_UPDATED => BrainEvent::TaskUpdated(data(&env)?),
            other if BRAIN_TO_CLIENT.contains(&other) => BrainEvent::Other(other.to_string()),
            other => return Err(format!("unknown event {other}")),
        })
    }
}

/// One client envelope as JSON text.
pub fn encode(kind: &str, session: Option<&str>, ts: f64, id: u64, data: &impl Serialize) -> String {
    let env = Envelope {
        kind: kind.to_string(),
        id: Some(format!("evt_{id:016x}")),
        session: session.map(str::to_string),
        ts,
        data: serde_json::to_value(data).expect("payload serializes"),
    };
    serde_json::to_string(&env).expect("envelope serializes")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn modes_use_wire_names() {
        assert_eq!(serde_json::to_string(&Mode::DryRun).unwrap(), "\"dry-run\"");
        assert_eq!(Mode::parse("drive"), Some(Mode::Drive));
        assert_eq!(Mode::default(), Mode::DryRun);
        assert_eq!(serde_json::to_string(&Mode::Guide).unwrap(), "\"guide\"");
        assert_eq!(Mode::parse("guide"), Some(Mode::Guide));
        assert!(Mode::Guide.posts_nothing() && Mode::DryRun.posts_nothing() && !Mode::Background.posts_nothing());
    }

    #[test]
    fn platform_comes_from_the_client_binary() {
        assert_eq!(platform_of("skydive-windows/0.1"), Some("windows"));
        assert_eq!(platform_of("skydive-linux/0.1"), Some("linux"));
        assert_eq!(platform_of("skydive-test/0.1"), None);
        assert_eq!(platform_of("skydive-windows-evil/0.1"), None);
        assert!(PLATFORMS.contains(&"windows"));
    }

    #[test]
    fn parses_commands_and_rejects_unknown_events() {
        let text = r#"{"type":"computer.commands","id":"e","session":"s","ts":1,
            "data":{"cmds":[{"cmd_id":"c1","line":"click 10 20","seq":3,"frame_seq":3,"mode":"dry-run",
            "target":{"x":10,"y":20,"display":1}}]}}"#;
        match BrainEvent::parse(text).unwrap() {
            BrainEvent::Commands(c) => {
                assert_eq!(c.cmds[0].mode, Some(Mode::DryRun));
                assert_eq!(c.cmds[0].target.unwrap().display, Some(1));
            }
            other => panic!("{other:?}"),
        }
        assert!(BrainEvent::parse(r#"{"type":"nope","data":{}}"#).is_err());
        // `front` on a user's open decodes; a field this client does not
        // act on (`ax_only`) decodes without an error.
        let open = r#"{"type":"computer.commands","id":"e","session":"s","ts":1,
            "data":{"cmds":[{"cmd_id":"c2","line":"open \"Safari\"","mode":"background","front":true,"ax_only":false}]}}"#;
        match BrainEvent::parse(open).unwrap() {
            BrainEvent::Commands(c) => {
                assert_eq!(c.cmds[0].line, r#"open "Safari""#);
                assert_eq!(c.cmds[0].front, Some(true));
            }
            other => panic!("{other:?}"),
        }
        assert_eq!(
            BrainEvent::parse(r#"{"type":"clock.report","data":{"cmd_id":"c"}}"#).unwrap(),
            BrainEvent::Other("clock.report".into())
        );
    }
}
