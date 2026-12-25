//! One client session with the brain: send frames and element tables, run the
//! brain's commands through the mode gate, answer confirmations and queries.
//!
//! Defaults are the safe ones: dry-run mode (plan, post nothing), full-screen
//! capture unless the user picks Private mode, confirmations denied by a
//! client without UI, Esc twice stops everything.

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Value, json};

use crate::backend::{AxAction, Backends, FrontApp, KeysTo, Opener};
use crate::displays::{self, Layout};
use crate::frame_gate::{self, DeliveryGate};
use crate::lines::{self, Line, Mark};
use crate::media::{self, MediaKind};
use crate::never_touch::{self, AppNames, KeyTarget};
use crate::open::{self, NeverTouch, OpenTarget};
use crate::overlay;
use crate::plan::{self, Mapping, PlannedEvent, ToGlobal};
use crate::privacy::{self, AxNode, CapturePlan, CaptureScope, FrameGuard, TargetBinding};
use crate::protocol::*;
use crate::safety::{self, ConfirmPolicy, Decision, InputArbiter, UserEvent};
use crate::secure;
use crate::transport::{Incoming, Transport};

#[derive(Debug, Clone)]
pub struct ClientConfig {
    /// `client` in session.create, e.g. "skydive-windows/0.1".
    pub client_name: String,
    pub mode: Mode,
    pub scope: CaptureScope,
    /// Full screen with two or more displays: every display in one frame,
    /// as they are arranged (`--all-displays`, crate::displays). Off, the
    /// default: the scope's one display. Never in Private mode, and only
    /// with a backend that can read each display on its own.
    pub all_displays: bool,
    pub drive_consent: bool,
    pub confirm: ConfirmPolicy,
    /// `platform` in session.create (macos, windows, linux): the brain plans
    /// ctrl shortcuts on Windows and Linux. From the client name by default.
    pub platform: Option<String>,
    /// This brain run's session token (crate::auth). Set: session.create
    /// carries a proof, and nothing is acted on or streamed until the brain
    /// proves it back. None: a brain without a known token (no handshake).
    pub session_token: Option<String>,
    /// A frame that did not change still goes out this often, with
    /// `changed_rect: []` (frame_gate::HEARTBEAT, as the macOS client).
    pub heartbeat: Duration,
    /// The app in front is read at most this often for `client.state`
    /// (`Client::report_state`), and reported only when it changed.
    pub state_interval: Duration,
}

impl ClientConfig {
    pub fn new(client_name: &str) -> Self {
        ClientConfig {
            client_name: client_name.to_string(),
            mode: Mode::DryRun,
            scope: CaptureScope::FullScreen { display: 1 },
            all_displays: false,
            drive_consent: false,
            confirm: ConfirmPolicy::Deny,
            platform: platform_of(client_name).map(str::to_string),
            session_token: None,
            heartbeat: frame_gate::HEARTBEAT,
            state_interval: STATE_INTERVAL,
        }
    }
}

/// Drains the user's input since the last call (the OS monitor).
pub type UserMonitor = Box<dyn FnMut() -> Vec<UserEvent>>;

/// How often the app in front is read for `client.state` (ClientConfig).
pub const STATE_INTERVAL: Duration = Duration::from_millis(500);
const KEEP_FRAMES: usize = 16;
const KEEP_TABLES: usize = 8;
/// Capture or accessibility failures in a row a run survives. A transient
/// error (a display change, an app busy for a moment) is skipped and tried
/// again; one that keeps failing still ends the run, with the last error.
pub const RETRY_BUDGET: u32 = 5;
/// How far (points) the target's capture region may be from the one a frame
/// showed before a pointer line read from that frame is stale (Private mode).
const REGION_SLACK_PT: f64 = 1.0;

/// How one sent frame's pixels map to global points.
#[derive(Debug, Clone)]
enum FrameMap {
    /// One region scaled into the frame: a display, or the Private-mode crop.
    One(Mapping),
    /// Every display in one frame.
    All(Layout),
}

impl FrameMap {
    /// The frame as one region scaled into it.
    fn mapping(&self) -> Mapping {
        match self {
            FrameMap::One(m) => *m,
            FrameMap::All(l) => l.mapping(),
        }
    }

    fn points(&self) -> &dyn ToGlobal {
        match self {
            FrameMap::One(m) => m,
            FrameMap::All(l) => l,
        }
    }
}

/// Count one failure of `what`: Ok while the budget lasts (noted in the
/// local log), else the error that ends the run.
fn retry(failures: &mut u32, log: &mut Vec<String>, what: &str, e: String) -> Result<(), String> {
    *failures += 1;
    if *failures > RETRY_BUDGET {
        return Err(format!("{what} failed {} times in a row: {e}", *failures));
    }
    log.push(format!(
        "{what} failed ({}/{RETRY_BUDGET}), trying again: {e}",
        *failures
    ));
    Ok(())
}

pub struct Client<T: Transport> {
    pub cfg: ClientConfig,
    t: T,
    b: Backends,
    started: Instant,
    ids: u64,
    /// The nonce sent in session.create while the brain's proof is awaited.
    auth_nonce: Option<String>,
    pub session: Option<String>,
    seq: u32,
    frames: VecDeque<(u32, FrameMap)>,
    /// What the last frame showed (one display or which ones), noted in the
    /// local log when it changes.
    shown: Option<String>,
    guard: FrameGuard,
    /// Which grabbed frames go out, and their `changed_rect`.
    gate: DeliveryGate,
    /// The region and size the gate's samples are of: another starts over.
    gate_geometry: Option<([f64; 4], [u32; 2])>,
    /// When the last frame went out (the heartbeat counts from it).
    last_sent: Option<Instant>,
    tables: VecDeque<(String, Vec<AxElement>)>,
    last_table: Option<(Vec<AxElement>, [u32; 2])>,
    table_serial: u32,
    arbiter: InputArbiter,
    /// Commands not finished yet, the running one first.
    queue: VecDeque<WireCommand>,
    /// When the `wait` at the front of the queue is over.
    wake: Option<Instant>,
    /// Results not sent yet.
    finished: Vec<CommandResult>,
    stopped: bool,
    /// A Background action took the foreground (upstream #747): from then on
    /// the user's input takes over, as in Drive, because their keys may now
    /// land in the target app.
    focus_taken: bool,
    /// Capture, frame encoding and accessibility reads that failed in a row
    /// (see RETRY_BUDGET).
    capture_failures: u32,
    encode_failures: u32,
    ax_failures: u32,
    /// The OS user-input monitor (low-level hooks on Windows), polled between
    /// brain messages and before every command, so takeover and Esc twice
    /// fire while a batch runs.
    monitor: Option<UserMonitor>,
    /// The user's never-touch apps from `session.created` (sent only to a
    /// client that declares `never_touch`): blacked out of every frame,
    /// never given input (crate::never_touch), never launched by `open`.
    never_touch: NeverTouch,
    /// Where the agent's last posted events left the pointer (global points):
    /// a press or release without a point of its own acts there when the OS
    /// does not say where the pointer is.
    agent_point: Option<(f64, f64)>,
    /// When the app in front was last read, and what `client.state` last
    /// said (its `frontmost_app`, `window_title` and `held`): sent again only
    /// on a change, so a title is read and sent at most once per interval.
    state_read: Option<Instant>,
    reported: Option<(Option<String>, Option<String>, Vec<String>)>,
    pointer: Point,
    /// Why the password-field check could not run, each said once in `log`.
    secure_unknown: Vec<String>,
    /// Local-only notes (never sent to the brain or a model).
    pub log: Vec<String>,
    pub said: Vec<String>,
    pub labels: Vec<String>,
    pub results: Vec<CommandResult>,
}

impl<T: Transport> Client<T> {
    pub fn new(cfg: ClientConfig, t: T, b: Backends) -> Self {
        let guard = FrameGuard::new(&cfg.scope);
        Client {
            cfg,
            t,
            b,
            started: Instant::now(),
            ids: 0,
            auth_nonce: None,
            session: None,
            seq: 0,
            frames: VecDeque::new(),
            shown: None,
            guard,
            gate: DeliveryGate::new(),
            gate_geometry: None,
            last_sent: None,
            tables: VecDeque::new(),
            last_table: None,
            table_serial: 0,
            arbiter: InputArbiter::new(),
            queue: VecDeque::new(),
            wake: None,
            finished: Vec::new(),
            stopped: false,
            focus_taken: false,
            capture_failures: 0,
            encode_failures: 0,
            ax_failures: 0,
            monitor: None,
            never_touch: NeverTouch::default(),
            agent_point: None,
            state_read: None,
            reported: None,
            pointer: Point { x: 0.0, y: 0.0 },
            secure_unknown: Vec::new(),
            log: Vec::new(),
            said: Vec::new(),
            labels: Vec::new(),
            results: Vec::new(),
        }
    }

    pub fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    pub fn stopped(&self) -> bool {
        self.stopped
    }

    fn send(&mut self, kind: &str, data: &impl Serialize) -> Result<(), String> {
        self.ids += 1;
        let text = encode(kind, self.session.as_deref(), self.now(), self.ids, data);
        self.t.send_text(text)
    }

    fn binding(&self) -> Option<TargetBinding> {
        self.cfg.scope.binding()
    }

    /// Send `session.create` and wait for `session.created`.
    pub fn start(&mut self, timeout: Duration) -> Result<SessionCreated, String> {
        let mut modes = vec![Mode::DryRun];
        if self.cfg.mode != Mode::DryRun {
            modes.push(self.cfg.mode);
        }
        let target_app = match &self.cfg.scope {
            CaptureScope::Private { name, .. } => Some(name.clone()),
            CaptureScope::FullScreen { .. } => None,
        };
        let mut capabilities = vec![CAPABILITIES[0].to_string()];
        if target_app.is_some() {
            capabilities.push(CAPABILITIES[1].to_string()); // element tables need a bound target
        }
        if self.b.open.is_some() {
            capabilities.push(OPEN_CAPABILITY.to_string()); // the brain sends `open` lines
        }
        if self.b.windows.is_some() {
            // Only a client that can list windows blacks out and refuses
            // never-touch apps; the brain sends it the list.
            capabilities.push(NEVER_TOUCH_CAPABILITY.to_string());
        }
        // The brain uses the first display until the frame metadata arrives.
        let mut displays = self.b.capture.displays();
        if self.cfg.platform.as_deref() == Some("windows")
            && let CaptureScope::Private { display, .. } = self.cfg.scope
            && let Some(index) = displays.iter().position(|d| d.id == display)
        {
            displays[..=index].rotate_right(1);
        }
        let claim = match &self.cfg.session_token {
            Some(token) => {
                let nonce = crate::auth::new_nonce()?;
                let proof = crate::auth::proof(token, crate::auth::CLIENT_ROLE, &nonce);
                self.auth_nonce = Some(nonce.clone());
                Some(AuthClaim { nonce, proof })
            }
            None => None,
        };
        let create = SessionCreate {
            client: self.cfg.client_name.clone(),
            displays,
            modes,
            mode: self.cfg.mode,
            input_backend: if self.cfg.mode.posts_nothing() {
                "dry-run".into()
            } else {
                self.b.input.name().into()
            },
            target_app,
            capabilities,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            platform: self.cfg.platform.clone(),
            auth: claim,
        };
        self.send(ev::SESSION_CREATE, &create)?;
        let deadline = Instant::now() + timeout;
        while Instant::now() < deadline {
            if let Some(BrainEvent::SessionCreated(c)) = self.pump(deadline - Instant::now())? {
                return Ok(c);
            }
        }
        Err("no session.created from the brain".into())
    }

    pub fn send_text(&mut self, text: &str) -> Result<(), String> {
        self.send(ev::INPUT_TEXT_APPEND, &json!({ "text": text }))
    }

    /// Capture one frame if the scope allows it and send it when it changed
    /// or the heartbeat is due, then the target's element table (Private
    /// mode). Returns whether a frame was sent.
    ///
    /// As the macOS client: a changed frame goes out with the changed region
    /// (frame pixels) as `changed_rect`, an unchanged one only once the
    /// heartbeat is due, with `[]`; frames in between are not encoded. A
    /// change whose frame failed to go out is retried with the next frame and
    /// reported as the whole frame (frame_gate::DeliveryGate).
    ///
    /// Nothing goes out before `session.created` (and the brain's proof):
    /// until then the never-touch list is not known. With a list, each frame
    /// goes out with those apps' windows painted black (`CapturePlan.black`);
    /// a frame whose listed windows moved during the grab is dropped.
    pub fn capture_once(&mut self) -> Result<bool, String> {
        if self.stopped || self.guard.tripped().is_some() {
            return Ok(false);
        }
        if self.session.is_none() || self.auth_nonce.is_some() {
            return Ok(false);
        }
        // Every display in one frame, read again for each frame: a display
        // unplugged or moved since the last one is laid out as it is now.
        let all = self.all_displays_layout();
        let mut display = self.cfg.scope.display();
        let mut plan = match &all {
            Some(layout) => CapturePlan {
                region: layout.region,
                keep: None,
                windows: None,
                black: Vec::new(),
            },
            None => {
                let Some(bounds) = self.b.capture.display_bounds(display) else {
                    // A display being reconnected or rearranged is gone for a moment.
                    retry(
                        &mut self.capture_failures,
                        &mut self.log,
                        "capture",
                        format!("display {display} not found"),
                    )?;
                    return Ok(false);
                };
                let windows = self.b.capture.windows();
                match privacy::plan_capture(&self.cfg.scope, bounds, &windows) {
                    Ok(p) => p,
                    Err(why) => {
                        self.log.push(format!("no frame: {why:?}"));
                        return Ok(false);
                    }
                }
            }
        };
        let shown = match &all {
            Some(l) => format!(
                "capture: all {} displays in one frame ({:?})",
                l.displays.len(),
                l.displays.iter().map(|d| d.id).collect::<Vec<_>>()
            ),
            None => format!("capture: display {display}"),
        };
        // Said only to a user who asked for every display: whether this
        // frame showed them all, and which.
        if self.cfg.all_displays && self.shown.as_ref() != Some(&shown) {
            self.log.push(shown.clone());
            self.shown = Some(shown);
        }
        if !self.never_touch.is_empty() {
            match self.never_touch_black(plan.region)? {
                Some(black) => plan.black = black,
                None => return Ok(false),
            }
        }
        // Commands run in this same loop, so every input acknowledged so far
        // was posted before this instant and none during the grab.
        let captured = self.now();
        let grabbed = match &all {
            Some(layout) => displays::grab(self.b.capture.as_mut(), layout, &plan.black),
            None => self.b.capture.grab(display, &plan),
        };
        let frame = match grabbed {
            Ok(frame) => {
                self.capture_failures = 0;
                frame
            }
            Err(e) => {
                // One failed grab (a display change, a busy compositor) is
                // not the end of the run: the next capture tries again.
                retry(&mut self.capture_failures, &mut self.log, "capture", e)?;
                return Ok(false);
            }
        };
        if !self.guard.allow(frame.owner, self.b.probe.as_ref()) {
            self.log
                .push(format!("capture stopped: {}", self.guard.tripped().unwrap_or("guard")));
            return Ok(false);
        }
        // The window list and the pixels are read at different moments: a
        // listed window that moved or appeared meanwhile may show outside
        // what was painted. Read again; anything not covered drops the frame.
        if !self.never_touch.is_empty() {
            match self.never_touch_black(plan.region)? {
                Some(now) if never_touch::covered(&now, &plan.black) => {}
                Some(_) => {
                    self.log
                        .push("no frame: a never-touch window moved during the capture".into());
                    return Ok(false);
                }
                None => return Ok(false),
            }
        }
        let size = [frame.width, frame.height];
        // A new region or frame size starts a fresh baseline, as the macOS
        // client does on a region switch: its first frame is all change.
        if self.gate_geometry != Some((plan.region, size)) {
            self.gate.reset();
            self.gate_geometry = Some((plan.region, size));
        }
        let due = self.last_sent.is_none_or(|t| t.elapsed() >= self.cfg.heartbeat);
        let Some(offer) = self.gate.offer(&frame.grid, size[0], size[1], due) else {
            return Ok(false); // unchanged, heartbeat not due: not encoded
        };
        let jpeg = match frame.encode() {
            Ok(jpeg) => {
                self.encode_failures = 0;
                jpeg
            }
            Err(e) => {
                self.gate.delivered(&offer, false);
                retry(&mut self.encode_failures, &mut self.log, "frame encoding", e)?;
                return Ok(false);
            }
        };
        self.gate.delivered(&offer, true);
        self.last_sent = Some(Instant::now());
        self.seq += 1;
        let seq = self.seq;
        self.t
            .send_binary(media::encode(MediaKind::ScreenFrame, self.now(), seq, &jpeg))?;
        let private = plan.keep.is_some();
        // All displays: `display` is the pointer's, marked in `displays` too
        // (the spec's all-displays frame); the scope's when it is not known.
        let pointer = match &all {
            Some(layout) => {
                let at = self.b.front.as_mut().and_then(|f| f.pointer());
                at.and_then(|p| layout.display_showing(p.x, p.y)).map(|d| d.id)
            }
            None => None,
        };
        if let Some(layout) = &all {
            display = pointer
                .or_else(|| layout.displays.iter().find(|d| d.id == display).map(|d| d.id))
                .unwrap_or(layout.displays[0].id);
        }
        let meta = FrameMeta {
            seq,
            width: size[0],
            height: size[1],
            display,
            scale: size[0] as f64 / plan.region[2],
            changed_rect: Some(offer.rect),
            region: (private || all.is_some()).then_some(plan.region),
            windows: plan.windows,
            captured: Some(captured),
            secure_rects: None,
            displays: all.as_ref().map(|l| l.frame_displays(pointer)),
        };
        self.send(ev::FRAME_META, &meta)?;
        self.frames.push_back((
            seq,
            match all {
                Some(layout) => FrameMap::All(layout),
                None => FrameMap::One(Mapping {
                    region: plan.region,
                    frame: size,
                }),
            },
        ));
        while self.frames.len() > KEEP_FRAMES {
            self.frames.pop_front();
        }
        if let Some(target) = self.binding() {
            self.send_table(target, seq, plan.region, size)?;
        }
        Ok(true)
    }

    /// The layout of every display, when this frame shows them all: the user
    /// asked (`all_displays`), the scope is the full screen, the backend can
    /// read each display, and there are two or more (at most 16). Otherwise
    /// None, and the frame shows the scope's one display.
    fn all_displays_layout(&mut self) -> Option<Layout> {
        if !self.cfg.all_displays
            || !matches!(self.cfg.scope, CaptureScope::FullScreen { .. })
            || self.b.capture.all_displays().is_none()
        {
            return None;
        }
        let listed = self.b.capture.displays();
        if listed.len() < 2 {
            return None;
        }
        let layout = displays::layout(&listed, displays::MAX_EDGE);
        if layout.is_none() {
            let why = format!("capture: {} displays cannot share one frame; showing one", listed.len());
            if self.shown.as_ref() != Some(&why) {
                self.log.push(why.clone());
                self.shown = Some(why);
            }
        }
        layout
    }

    /// What of `region` to paint black for the never-touch list: None (no
    /// frame) when the windows cannot be listed, a failed read counted
    /// against the retry budget.
    fn never_touch_black(&mut self, region: [f64; 4]) -> Result<Option<Vec<[f64; 4]>>, String> {
        let Some(list) = self.b.windows.as_mut() else {
            // A list sent to a client that cannot list windows: nothing can
            // keep those apps out of a frame, so no frame goes out at all.
            self.log
                .push("no frame: never-touch apps are set and this client cannot list windows".into());
            return Ok(None);
        };
        match list.stack() {
            Ok(stack) => Ok(Some(never_touch::blackout(&stack, &self.never_touch, region))),
            Err(e) => {
                retry(&mut self.capture_failures, &mut self.log, "window list", e)?;
                Ok(None)
            }
        }
    }

    /// Whether input would reach a never-touch app (crate::never_touch):
    /// `Err(never_touch)` when the planned `events` would, or when that
    /// cannot be told (no window list, a failed read). `to_target`: the
    /// bound process everything goes to (Background input, an element
    /// action), refused whole when it is listed; keys go there too.
    /// Otherwise keys go to the focused window, and a pointer event without
    /// a point acts where the OS pointer is (else where the agent's last
    /// events left it).
    fn never_touch_check(&mut self, events: &[PlannedEvent], to_target: Option<TargetBinding>) -> Result<(), String> {
        if self.never_touch.is_empty() {
            return Ok(());
        }
        let refuse = |log: &mut Vec<String>, why: String| -> Result<(), String> {
            log.push(format!("never touch: refused ({why})"));
            Err(never_touch::REFUSAL.into())
        };
        let Some(list) = self.b.windows.as_mut() else {
            return refuse(&mut self.log, "this client cannot list windows".into());
        };
        let stack = match list.stack() {
            Ok(stack) => stack,
            Err(e) => return refuse(&mut self.log, format!("window list: {e}")),
        };
        if let Some(t) = to_target {
            let names = match &self.cfg.scope {
                CaptureScope::Private { name, .. } => vec![AppNames {
                    names: vec![name.clone()],
                    image: None,
                }],
                CaptureScope::FullScreen { .. } => Vec::new(),
            };
            if never_touch::target_listed(&stack, &self.never_touch, t.pid, &names) {
                return refuse(&mut self.log, "the bound app is listed".into());
            }
        }
        let background = to_target.is_some();
        let typing = events
            .iter()
            .any(|e| matches!(e, PlannedEvent::KeyDown { .. } | PlannedEvent::Unicode { .. }));
        let keys = if background || !typing {
            KeyTarget::Focus(None)
        } else {
            match list.focused() {
                Ok(focus) => KeyTarget::Focus(focus),
                Err(_) => KeyTarget::Unknown,
            }
        };
        let pointer = if background {
            None // a Background event carries its own point
        } else {
            self.b
                .front
                .as_mut()
                .and_then(|f| f.pointer())
                .map(|p| (p.x, p.y))
                .or(self.agent_point)
        };
        if never_touch::refuses(events, &self.never_touch, &stack, pointer, keys) {
            return refuse(&mut self.log, "the input would land on a listed app".into());
        }
        Ok(())
    }

    /// The target's accessibility tree; None after a failed read within the
    /// retry budget.
    fn read_tree(
        &mut self,
        target: TargetBinding,
        region: [f64; 4],
        size: [u32; 2],
    ) -> Result<Option<Vec<AxNode>>, String> {
        match self.b.ax.tree(target, region, size) {
            Ok(tree) => {
                self.ax_failures = 0;
                Ok(Some(tree))
            }
            Err(e) => {
                retry(&mut self.ax_failures, &mut self.log, "accessibility read", e)?;
                Ok(None)
            }
        }
    }

    fn send_table(&mut self, target: TargetBinding, seq: u32, region: [f64; 4], size: [u32; 2]) -> Result<(), String> {
        let Some(tree) = self.read_tree(target, region, size)? else {
            return Ok(()); // no table for this frame; the brain uses the screenshot alone
        };
        let (elements, truncated) = privacy::element_table(&tree, target, size);
        if self.last_table.as_ref() == Some(&(elements.clone(), size))
            && let Some((table, _)) = self.tables.back()
        {
            let table = table.clone();
            return self.send(
                ev::AX_ELEMENTS,
                &AxElements {
                    table,
                    frame_seq: seq,
                    frame: size,
                    elements: None,
                    truncated: None,
                    unchanged: Some(true),
                },
            );
        }
        self.table_serial += 1;
        let table = format!("t{}", self.table_serial);
        self.tables.push_back((table.clone(), elements.clone()));
        while self.tables.len() > KEEP_TABLES {
            self.tables.pop_front();
        }
        self.last_table = Some((elements.clone(), size));
        self.send(
            ev::AX_ELEMENTS,
            &AxElements {
                table,
                frame_seq: seq,
                frame: size,
                elements: Some(elements),
                truncated: truncated.then_some(true),
                unchanged: None,
            },
        )
    }

    /// Receive and handle at most one message, and carry on after a `wait`
    /// that is over. Returns early when a `wait` ends before `timeout`.
    pub fn pump(&mut self, timeout: Duration) -> Result<Option<BrainEvent>, String> {
        let left = |t: Instant| t.saturating_duration_since(Instant::now());
        let timeout = self.wake.map_or(timeout, |t| timeout.min(left(t)));
        let text = match self.t.recv(timeout)? {
            // Only when nothing has arrived: a stop already sent comes first.
            None => return self.run_queue().map(|_| None),
            Some(Incoming::Binary(_)) => return Ok(None), // agent voice: not in this skeleton
            Some(Incoming::Closed) => return Err("brain closed the session".into()),
            Some(Incoming::Text(t)) => t,
        };
        let event = match BrainEvent::parse(&text) {
            Ok(event) => event,
            // Until the session exists (and the brain proved the token), a
            // message that does not parse fails closed.
            Err(e) if self.session.is_none() || self.auth_nonce.is_some() => return Err(e),
            // After that, one unknown or malformed event (a newer brain) is
            // skipped and noted locally instead of ending the session.
            Err(e) => {
                self.log.push(format!("skipped a brain event: {e}"));
                return Ok(None);
            }
        };
        self.handle(&event)?;
        Ok(Some(event))
    }

    fn handle(&mut self, event: &BrainEvent) -> Result<(), String> {
        if let Some(nonce) = &self.auth_nonce {
            // Until the brain proves it knows the token, nothing it says is acted on.
            let BrainEvent::SessionCreated(c) = event else {
                return Ok(());
            };
            let token = self.cfg.session_token.as_deref().unwrap_or_default();
            let proven = c
                .auth
                .as_ref()
                .is_some_and(|a| crate::auth::verify(token, crate::auth::BRAIN_ROLE, nonce, &a.proof));
            if !proven {
                return Err(
                    "brain_unverified: the brain on this port could not prove it is the one that published the \
                     session token, so nothing was sent to it"
                        .into(),
                );
            }
            self.auth_nonce = None;
        }
        match event {
            BrainEvent::SessionCreated(c) => {
                self.session = Some(c.session.clone());
                self.never_touch = NeverTouch::new(c.never_touch.as_deref().unwrap_or_default());
            }
            BrainEvent::Label(l) => {
                if matches!(l.label.as_str(), "Paused" | "Listening") {
                    // The task ended. As on macOS, what is left never runs and
                    // nothing stays held; the brain forgets its holds here too.
                    self.queue.clear();
                    self.wake = None;
                    self.release_input();
                }
                self.labels.push(l.label.clone());
            }
            BrainEvent::Say(s) => self.said.push(s.text.clone()),
            BrainEvent::Error(e) => self.log.push(format!("brain error {}: {}", e.code, e.message)),
            BrainEvent::Commands(c) => {
                self.queue.extend(c.cmds.iter().cloned());
                self.run_queue()?;
            }
            BrainEvent::CommandsCancel(c) => self.cancel_wait(&c.cmd_ids)?,
            BrainEvent::ConfirmRequest(r) => {
                let approved = self.cfg.confirm == ConfirmPolicy::Approve && !self.stopped;
                self.log.push(format!("confirm {:?}: {}", approved, r.summary));
                self.send(
                    ev::CONFIRM_REPLY,
                    &ConfirmReply {
                        confirm_id: r.confirm_id.clone(),
                        approved,
                        timed_out: None, // a policy answer, never a time-out
                    },
                )?;
            }
            BrainEvent::AxQuery(q) => {
                // Only the bound target's elements; without one, nothing (no
                // other app is read). After Esc twice or a tripped privacy
                // guard nothing is read either: the answer is empty.
                let halted = self.stopped || self.guard.tripped().is_some();
                let target = self.binding().filter(|_| !halted);
                let (elements, frame) = match (target, self.frames.back().map(|(_, m)| m.mapping())) {
                    (Some(target), Some(m)) => match self.read_tree(target, m.region, m.frame)? {
                        Some(tree) => (privacy::element_table(&tree, target, m.frame).0, Some(m.frame)),
                        // A failed read is not "no elements": no reply, and
                        // the brain's query times out as unknown.
                        None => return Ok(()),
                    },
                    _ => (Vec::new(), None),
                };
                let app = match &self.cfg.scope {
                    CaptureScope::Private { name, .. } => Some(name.clone()),
                    CaptureScope::FullScreen { .. } => None,
                };
                self.send(
                    ev::AX_RESULT,
                    &AxResult {
                        query_id: q.query_id.clone(),
                        app,
                        elements,
                        frame,
                    },
                )?;
            }
            BrainEvent::TaskUpdated(_) | BrainEvent::Other(_) => {}
        }
        Ok(())
    }

    /// Run queued commands up to a `wait` that is not over, and send their
    /// results. It never sleeps: frames, queries and stop go on meanwhile.
    fn run_queue(&mut self) -> Result<(), String> {
        while let Some(c) = self.queue.front().cloned() {
            // The user moves first: a takeover or Esc twice since the last
            // command NACKs the rest, which then never run.
            if self.poll_user()? != Decision::Ignore {
                break;
            }
            if let Ok(Line::Wait { ms }) = lines::parse(&c.line)
                && !self.stopped
            {
                let now = Instant::now();
                if now < *self.wake.get_or_insert(now + Duration::from_millis(ms)) {
                    break;
                }
                self.wake = None;
            }
            let result = self.execute(&c);
            self.finished.push(result);
            self.queue.pop_front();
        }
        self.send_results()
    }

    /// `computer.commands.cancel`: the brain stopped the run while a `wait`
    /// of it is running (the front of the queue, its wake time set). The wait
    /// ends now and the next line runs at once: the brain moving a held
    /// button back to where it went down and letting go there, which used to
    /// queue behind the wait. A line that posts input is never cut short.
    fn cancel_wait(&mut self, ids: &[String]) -> Result<(), String> {
        let waiting = self.wake.is_some()
            && self
                .queue
                .front()
                .is_some_and(|c| ids.contains(&c.cmd_id) && matches!(lines::parse(&c.line), Ok(Line::Wait { .. })));
        if !waiting {
            return Ok(());
        }
        let Some(c) = self.queue.pop_front() else {
            return Ok(());
        };
        self.wake = None;
        let at = self.now();
        self.log.push(format!("cmd {}: wait cancelled by the brain", c.cmd_id));
        self.finished.push(CommandResult {
            cmd_id: c.cmd_id,
            ok: false,
            at,
            error: Some("bad_command: wait cancelled by the brain".into()),
            observed: None,
        });
        self.run_queue()
    }

    fn send_results(&mut self) -> Result<(), String> {
        if self.finished.is_empty() {
            return Ok(());
        }
        self.report_state_now()?;
        let results = std::mem::take(&mut self.finished);
        self.results.extend(results.iter().cloned());
        self.send(ev::COMMAND_RESULTS, &CommandResults { results })
    }

    fn execute(&mut self, c: &WireCommand) -> CommandResult {
        let outcome = self.run(c);
        let at = self.now();
        match outcome {
            Ok(observed) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: true,
                at,
                error: None,
                observed: Some(observed),
            },
            Err(error) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: false,
                at,
                error: Some(error),
                observed: None,
            },
        }
    }

    fn run(&mut self, c: &WireCommand) -> Result<Value, String> {
        if self.stopped {
            return Err("bad_command: stopped by the user".into());
        }
        let line = lines::parse(&c.line).map_err(|e| {
            // A refused link keeps its own code, as on macOS.
            if e.starts_with("open_scheme_refused") || e.starts_with("open_invalid_url") {
                e
            } else {
                format!("bad_command: {e}")
            }
        })?;
        if let Line::Show(mark) = &line {
            return self.show(c, mark);
        }
        if !line.posts_input() {
            return Ok(json!({ "via": "noop" }));
        }
        let target = self.binding();
        safety::check_mode(self.cfg.mode, c.mode, self.cfg.drive_consent, target.is_some())?;
        if line.is_element() {
            return self.run_element(c, &line);
        }
        if matches!(&line, Line::Release { key } if key == "all") {
            if self.cfg.mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": ["release all"] }));
            }
            // The brain's own `release all` ends a drag where the pointer is.
            let released = self.release(false);
            return Ok(json!({ "via": "hid-events", "released": released }));
        }
        if let Line::Open { target } = &line {
            return self.open(target, c.front == Some(true));
        }
        // Only a line with a screen point needs the frame it was read from;
        // keys and text go where the keyboard focus is.
        let mapping = match line.point() {
            Some(_) => Some(self.pointer_mapping(c)?),
            None => None,
        };
        let events = plan::plan(&line, mapping.as_ref().map(FrameMap::points))?;
        // Dry run refuses what the real run would (as on macOS).
        let to_target = target.filter(|_| self.cfg.mode == Mode::Background);
        self.never_touch_check(&events, to_target)?;
        if self.cfg.mode == Mode::DryRun {
            let planned: Vec<String> = events.iter().map(ToString::to_string).collect();
            return Ok(json!({ "via": "dry-run", "planned": planned }));
        }
        // An input that posts nothing in this mode (Linux Background) fails
        // the line here, before the password-field check: a `secure_field`
        // refusal would make the brain ask a question whose yes cannot type
        // (S-16). Nothing is posted after it, so it cannot skip the check
        // for a line that goes out; an input that posts (Windows Background)
        // returns None and keeps the check.
        if let Some(refusal) = self.b.input.never_posts(self.cfg.mode) {
            return Err(refusal);
        }
        self.check_secure(&line, c.secure_ok == Some(true), target)?;
        match self.b.input.post(&events, self.cfg.mode, target) {
            Ok(via) => {
                if let Some((x, y)) = events.iter().rev().find_map(|e| match e {
                    PlannedEvent::MouseMove { x, y } => Some((*x, *y)),
                    _ => None,
                }) {
                    self.agent_point = Some((x, y));
                }
                Ok(json!({ "via": via }))
            }
            Err(e) => {
                // Part of the events may have gone out: let go of anything
                // the agent still holds before reporting the failure.
                let released = self.release_input();
                if !released.is_empty() {
                    self.log.push(format!("released after a failed post: {released:?}"));
                }
                Err(e)
            }
        }
    }

    /// `point` and the v1 ink lines (B-R5): drawn on the overlay when this
    /// client has one that this session's frames never show, and
    /// acknowledged via `overlay`; otherwise nothing is shown and the line is
    /// acknowledged via `noop`, which the brain reads as "no overlay" and
    /// tells the planner to answer in words. Never input, in any mode.
    fn show(&mut self, c: &WireCommand, mark: &Mark) -> Result<Value, String> {
        let private = self.binding().is_some();
        if !self.b.overlay.as_ref().is_some_and(|o| o.kept_out_of_capture(private)) {
            return Ok(json!({ "via": "noop" }));
        }
        let shown = match mark {
            Mark::Clear => self.b.overlay.as_mut().map(|o| o.clear()),
            _ => {
                // The frame the line was read from, checked as a pointer
                // line's is: a target or display that moved is stale.
                let map = self.pointer_mapping(c)?;
                let size = map.mapping().frame;
                let element = match mark {
                    Mark::PointElement { n, .. } => Some(self.element_rect(c, *n)?),
                    _ => None,
                };
                let shapes = overlay::place(mark, map.points(), size, element)?;
                self.b.overlay.as_mut().map(|o| o.show(shapes))
            }
        };
        match shown {
            Some(Ok(())) => Ok(json!({ "via": "overlay" })),
            Some(Err(e)) => {
                // The overlay is gone: from now on this session shows nothing.
                self.log
                    .push(format!("overlay: {e}; points and drawings now show nothing"));
                self.b.overlay = None;
                Ok(json!({ "via": "noop" }))
            }
            None => Ok(json!({ "via": "noop" })),
        }
    }

    /// `[x, y, w, h]` (frame pixels) of element `n` of the table the line
    /// names, as that table listed it.
    fn element_rect(&self, c: &WireCommand, n: u32) -> Result<[i64; 4], String> {
        let r = c.element.as_ref().ok_or("bad_command: element line without a table")?;
        if r.n != n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let (_, table) = self.tables.iter().find(|(t, _)| *t == r.table).ok_or("stale_target")?;
        let el = table.iter().find(|e| e.n == Some(n)).ok_or("stale_target")?;
        Ok([el.x, el.y, el.w, el.h])
    }

    /// Right before keys go out (S-16): a line that enters text into a
    /// focused password field, without the brain's `secure_ok`, is refused
    /// with `secure_field` and nothing is posted. When the backend cannot
    /// tell, the line goes through and the log says why, once per reason
    /// (crate::secure::check explains why that is not a refusal).
    fn check_secure(&mut self, line: &Line, secure_ok: bool, target: Option<TargetBinding>) -> Result<(), String> {
        let to = match (self.cfg.mode, target) {
            (Mode::Background, Some(t)) => KeysTo::Target(t),
            _ => KeysTo::System { app: target },
        };
        let held = self.b.input.held();
        let ax = &mut self.b.ax;
        let mut unknown = None;
        secure::check(
            line,
            &held,
            secure_ok,
            || ax.focused_field(to),
            |why| unknown = Some(why),
        )?;
        if let Some(why) = unknown
            && !self.secure_unknown.contains(&why)
        {
            self.log.push(format!(
                "{} ({why}): typing without it; \
                 the brain still asks before typing into a password field it knows of",
                secure::UNCHECKED
            ));
            self.secure_unknown.push(why);
        }
        Ok(())
    }

    /// The mapping of the frame a pointer line was read from. In Private
    /// mode the frame shows only the target's windows: when they moved since
    /// (the pixels can be the same, so the brain does not see it), its pixels
    /// no longer point at the same place and the line is `stale_target`.
    ///
    /// The same for a frame of every display: when the displays were
    /// unplugged, added, moved or resized since, its pixels no longer point
    /// at the same place either.
    fn pointer_mapping(&self, c: &WireCommand) -> Result<FrameMap, String> {
        let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
        let map = self
            .frames
            .iter()
            .find(|(s, _)| *s == seq)
            .map(|(_, m)| m.clone())
            .ok_or("no_frame_mapping")?;
        let mapping = match &map {
            FrameMap::All(layout) => {
                if !layout.same_arrangement(&self.b.capture.displays()) {
                    return Err("stale_target".into());
                }
                return Ok(map);
            }
            FrameMap::One(m) => *m,
        };
        if let CaptureScope::Private { display, .. } = &self.cfg.scope {
            let bounds = self.b.capture.display_bounds(*display).ok_or("stale_target")?;
            let now = privacy::plan_capture(&self.cfg.scope, bounds, &self.b.capture.windows())
                .map_err(|_| "stale_target")?;
            let moved = now
                .region
                .iter()
                .zip(mapping.region)
                .any(|(a, b)| (a - b).abs() > REGION_SLACK_PT);
            if moved {
                return Err("stale_target".into());
            }
        }
        Ok(map)
    }

    /// Let go of every key and button the agent holds (drive mode), as a stop
    /// does: a held mouse button goes back to where it went down first.
    /// Returns the names released; a failure is logged, never fatal.
    pub fn release_input(&mut self) -> Vec<String> {
        self.release(true)
    }

    fn release(&mut self, back: bool) -> Vec<String> {
        if self.cfg.mode.posts_nothing() {
            return Vec::new();
        }
        let res = if back {
            self.b.input.let_go()
        } else {
            self.b.input.release_all()
        };
        match res {
            Ok(names) => names,
            Err(e) => {
                self.log.push(format!("release failed: {e}"));
                Vec::new()
            }
        }
    }

    /// The OS user-input monitor, polled between brain messages and before
    /// every command.
    pub fn set_user_monitor(&mut self, monitor: UserMonitor) {
        self.monitor = Some(monitor);
    }

    /// Feed everything the user did since the last poll to the session.
    /// Returns the strongest decision (KillAll over Interrupt over Ignore).
    pub fn poll_user(&mut self) -> Result<Decision, String> {
        let events = match self.monitor.as_mut() {
            Some(m) => m(),
            None => return Ok(Decision::Ignore),
        };
        let mut strongest = Decision::Ignore;
        for e in events {
            match self.on_user_event(e)? {
                Decision::KillAll => strongest = Decision::KillAll,
                Decision::Interrupt if strongest == Decision::Ignore => strongest = Decision::Interrupt,
                _ => {}
            }
        }
        Ok(strongest)
    }

    /// `open "name"`: no input events. As on macOS, every refusal runs on
    /// what the name resolved to before anything launches: a never-touch app
    /// (`never_touch`), SkyDive itself (`own_window`), and in Private mode
    /// anything but the target app (`off_target_app`; a folder, a mail draft,
    /// a link whose handler is not the target). Dry-run resolves and reports
    /// the kind only. Drive brings what opened forward; Background opens it
    /// without taking the user's focus, unless `front` (an open the user
    /// asked for directly) asks to bring it forward, which turns takeover
    /// on as a Background action that took the foreground does. What the
    /// brain gets back is the kind (app, folder, url, draft), never a name.
    ///
    /// A client without an opener plans it in dry-run and says it cannot.
    fn open(&mut self, name: &str, front: bool) -> Result<Value, String> {
        let private_names = match &self.cfg.scope {
            CaptureScope::Private {
                name: target, binding, ..
            } => {
                let mut names = vec![target.clone()];
                if let Some(o) = &self.b.open {
                    names.extend(o.process_names(*binding));
                }
                Some(names)
            }
            CaptureScope::FullScreen { .. } => None,
        };
        let Some(opener) = self.b.open.as_mut() else {
            let app = |s: &str| s.trim().to_lowercase().trim_end_matches(".exe").to_string();
            if let Some(names) = &private_names
                && app(name) != app(&names[0])
            {
                return Err("off_target_app".into());
            }
            if self.cfg.mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": ["open"] }));
            }
            return Err("bad_command: this client cannot open apps or folders yet".into());
        };
        if self.never_touch.matches(name) {
            return Err(open::NEVER_TOUCH.into());
        }
        let own = opener.own_program();
        let target = match open::link(name).map_err(String::from)? {
            Some(url) => {
                let handler = opener.link_handler(&url).map(|h| opener.describe(&h));
                if let Some(h) = &handler {
                    if self.never_touch.matches_any(h.all_names()) {
                        return Err(open::NEVER_TOUCH.into());
                    }
                    if open::is_own_app(h, own.as_deref()) {
                        return Err(open::OWN_APP.into());
                    }
                }
                if let Some(names) = &private_names {
                    // Only into the target, when it is the link's handler; a
                    // mail draft opens a mail app, never the target.
                    let mail = url.to_ascii_lowercase().starts_with("mailto:");
                    if mail || !handler.is_some_and(|h| open::is_target_app(&h, names)) {
                        return Err("off_target_app".into());
                    }
                }
                OpenTarget::Link(url)
            }
            None => {
                let catalog = opener.catalog();
                let o: &dyn Opener = opener.as_ref();
                let found = open::resolve(name, &catalog, &|p| o.is_folder(p), &|a| o.describe(a));
                found.ok_or("open_not_found")?
            }
        };
        match &target {
            OpenTarget::App(app) => {
                // The name did not match, but the app may be listed by another of its names.
                if self.never_touch.matches_any(app.all_names()) {
                    return Err(open::NEVER_TOUCH.into());
                }
                // Never SkyDive itself: its windows would become where keys go.
                if open::is_own_app(app, own.as_deref()) {
                    return Err(open::OWN_APP.into());
                }
                if let Some(names) = &private_names
                    && !open::is_target_app(app, names)
                {
                    return Err("off_target_app".into());
                }
            }
            OpenTarget::Folder(_) if private_names.is_some() => return Err("off_target_app".into()),
            OpenTarget::Folder(_) | OpenTarget::Link(_) => {}
        }
        let kind = target.kind();
        if self.cfg.mode == Mode::DryRun {
            return Ok(json!({ "via": "dry-run", "planned": ["open"], "open": kind }));
        }
        // check_mode refused Guide; only Background and Drive get here.
        let forward = self.cfg.mode == Mode::Drive || front;
        let via = opener.launch(&target, forward)?;
        let mut observed = json!({ "via": via, "open": kind });
        if self.cfg.mode == Mode::Background && forward {
            // The user's keys may now land in what opened (upstream #747).
            if !self.focus_taken {
                self.log
                    .push("an open brought an app forward: user input now takes over".into());
            }
            self.focus_taken = true;
            observed["foreground"] = json!("taken");
        }
        Ok(observed)
    }

    fn run_element(&mut self, c: &WireCommand, line: &Line) -> Result<Value, String> {
        let target = self.binding().ok_or("no_target_app")?;
        let r = c.element.as_ref().ok_or("bad_command: element line without a table")?;
        let n = match line {
            Line::PressElement { n } | Line::TypeElement { n, .. } | Line::FocusElement { n } => *n,
            _ => unreachable!(),
        };
        if n != r.n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let (_, table) = self.tables.iter().find(|(t, _)| *t == r.table).ok_or("stale_target")?;
        let el = table.iter().find(|e| e.n == Some(n)).cloned().ok_or("stale_target")?;
        // Re-read: the element must still be there with the same role, name and frame.
        let m = self.frames.back().map(|(_, m)| m.mapping()).ok_or("no_frame_mapping")?;
        let tree = self.b.ax.tree(target, m.region, m.frame)?;
        let (now, _) = privacy::element_table(&tree, target, m.frame);
        let same = |e: &AxElement| {
            e.role == el.role
                && (
                    e.title.as_ref(),
                    e.label.as_ref(),
                    e.placeholder.as_ref(),
                    e.id.as_ref(),
                ) == (
                    el.title.as_ref(),
                    el.label.as_ref(),
                    el.placeholder.as_ref(),
                    el.id.as_ref(),
                )
                && (e.x - el.x).abs() <= 1
                && (e.y - el.y).abs() <= 1
                && (e.w - el.w).abs() <= 1
                && (e.h - el.h).abs() <= 1
        };
        let current = now.into_iter().find(same).ok_or("stale_target")?;
        let action = match line {
            Line::PressElement { .. } => AxAction::Press,
            Line::FocusElement { .. } => AxAction::Focus,
            Line::TypeElement { text, .. } => AxAction::Insert(text.clone()),
            _ => unreachable!(),
        };
        if current.enabled == Some(false) && action != AxAction::Focus {
            return Err("element_disabled".into());
        }
        // An element action goes to the bound target, whatever is on top.
        self.never_touch_check(&[], Some(target))?;
        let read_back = json!({ "role": current.role, "title": current.title, "label": current.label });
        if self.cfg.mode == Mode::DryRun {
            let verb = match action {
                AxAction::Press => "press",
                AxAction::Focus => "focus",
                AxAction::Insert(_) => "insert",
            };
            return Ok(json!({ "via": "dry-run", "planned": [format!("ax {verb} #{n}")], "element": read_back }));
        }
        let before = self.b.ax.foreground();
        let via = self.b.ax.act(target, &current, &action)?;
        let mut observed = json!({ "via": via, "element": read_back });
        // Based on upstream #747 by @Ch1nYu: on Windows a UIA Invoke, SetValue
        // or SetFocus can activate the target's window although Background
        // mode never asks for the foreground. Takeover is on from then on.
        if self.cfg.mode == Mode::Background && before.is_some() && self.b.ax.foreground() != before {
            if !self.focus_taken {
                self.log
                    .push("a background action took the foreground: user input now takes over".into());
            }
            self.focus_taken = true;
            observed["foreground"] = json!("taken");
        }
        Ok(observed)
    }

    /// Feed one user input event from the OS monitor. Esc twice stops the
    /// session for good; other user input NACKs what is in flight.
    ///
    /// Takeover follows the macOS client: it applies while commands are in
    /// flight or the agent holds a key or button, and not in background or
    /// guide mode (the user keeps working elsewhere there), unless a
    /// background action took the foreground (`focus_taken`). Esc twice
    /// applies in every mode. Both let go of whatever the agent holds.
    pub fn on_user_event(&mut self, e: UserEvent) -> Result<Decision, String> {
        let interrupts = match self.cfg.mode {
            Mode::Guide => false,
            Mode::Background => self.focus_taken,
            _ => true,
        };
        let busy = interrupts && (!self.queue.is_empty() || !self.b.input.held().is_empty());
        let d = self.arbiter.observe(e, busy);
        let scope = match d {
            Decision::Ignore => return Ok(d),
            Decision::Interrupt => NackScope::UserInput,
            Decision::KillAll => {
                self.stopped = true;
                NackScope::Escape
            }
        };
        self.halt(scope)?;
        Ok(d)
    }

    /// Stop everything as Esc twice does, for a stop that did not come
    /// through the input monitor (Ctrl-C, the run's time running out): what
    /// is queued never runs, held input is let go of, and the brain is told
    /// with an `escape` NACK so it stops the task too.
    pub fn stop_everything(&mut self) -> Result<(), String> {
        self.stopped = true;
        self.halt(NackScope::Escape)
    }

    /// Let go of held input, NACK what is queued, and tell the brain.
    fn halt(&mut self, scope: NackScope) -> Result<(), String> {
        let released = self.release_input();
        if self.stopped
            && let Some(o) = self.b.overlay.as_mut()
        {
            // Stopped: nothing SkyDive drew stays on the screen.
            let _ = o.clear();
        }
        self.wake = None;
        let cmd_ids: Vec<String> = self.queue.drain(..).map(|c| c.cmd_id).collect();
        let at = self.now();
        self.finished.extend(cmd_ids.iter().map(|id| CommandResult {
            cmd_id: id.clone(),
            ok: false,
            at,
            error: Some("bad_command: interrupted by the user".into()),
            observed: None,
        }));
        let nack = InputNack {
            scope,
            cmd_ids,
            released,
        };
        self.send(ev::INPUT_NACK, &nack)?;
        self.send_results()
    }

    /// Report the app in front (`client.state`) when it changed: read at
    /// most every `state_interval`. Returns whether a report went out.
    pub fn report_state(&mut self) -> Result<bool, String> {
        if self.state_read.is_some_and(|t| t.elapsed() < self.cfg.state_interval) {
            return Ok(false);
        }
        self.report_state_now()
    }

    /// [`Self::report_state`] without waiting for the interval: after
    /// commands ran, before their results, so the brain checks its next line
    /// against the app that is in front now. Nothing before the session
    /// exists and the brain proved the token; nothing from a client that
    /// cannot tell the app in front.
    fn report_state_now(&mut self) -> Result<bool, String> {
        if self.session.is_none() || self.auth_nonce.is_some() {
            return Ok(false);
        }
        let Some(reader) = self.b.front.as_mut() else {
            return Ok(false);
        };
        self.state_read = Some(Instant::now());
        let front = reader.front_app();
        // The brain does not read the pointer; the last one known stands in
        // when the OS does not say (0, 0 before any).
        if let Some(p) = reader.pointer() {
            self.pointer = p;
        }
        let now = (
            privacy::frontmost_for_wire(front.as_ref(), &self.cfg.scope),
            privacy::title_for_wire(front.as_ref(), &self.cfg.scope, &self.never_touch),
            self.b.input.held(),
        );
        if self.reported.as_ref() == Some(&now) {
            return Ok(false);
        }
        self.send_state(now.2.clone(), self.pointer, front.as_ref())?;
        self.reported = Some(now);
        Ok(true)
    }

    /// `client.state` with the pointer and held keys. `frontmost` is the app
    /// in front; in Private mode only the target's name and window title are
    /// ever sent, and never a never-touch app's title
    /// (privacy::frontmost_for_wire, privacy::title_for_wire).
    pub fn send_state(
        &mut self,
        held: Vec<String>,
        pointer: Point,
        frontmost: Option<&FrontApp>,
    ) -> Result<(), String> {
        let state = ClientState {
            held,
            frontmost_app: privacy::frontmost_for_wire(frontmost, &self.cfg.scope),
            pointer,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            window_title: privacy::title_for_wire(frontmost, &self.cfg.scope, &self.never_touch),
        };
        self.send(ev::CLIENT_STATE, &state)
    }
}

/// Exit, an error or a panic: never leave a key or button down.
impl<T: Transport> Drop for Client<T> {
    fn drop(&mut self) {
        let _ = self.release_input();
    }
}
